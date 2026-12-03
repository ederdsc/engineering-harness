"""Project ownership and worker lifecycle above the Orca transport."""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from . import worktree_policy as placement_policy
from .admission import Admission, load_policy
from .delegation import Brief, areas_overlap, base_commit
from .event_producers import record_event
from .local_state import edit_record, read_record
from .orca import (
    MODEL_SELECTION,
    WORKER_STOP_VERDICT,
    Orca,
    OrcaError,
    object_field,
    receipt_effect,
    string_field,
)
from .project import HarnessError, common_dir, git, project_root

ORCA_RECORD = "orca.json"
INACTIVE = frozenset({"released", "rejected"})
SETTLED = frozenset({"succeeded", "failed"})
UNCERTAIN_LAUNCH = frozenset({"pending", "unknown", "rejected", "model_mismatch"})
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}\Z")


class Capacity(Protocol):
    def reserve_worker(self, operation: str) -> object: ...
    def settle_worker(self, operation: str) -> object: ...


def now() -> str:
    return datetime.now(UTC).isoformat()


def identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise HarnessError(f"Identificador inválido: {label}.")
    return value


def workers_in(record: dict[str, Any]) -> dict[str, Any]:
    return object_field(record.setdefault("operations", {}), "local_operations")


def worker_state(worker: dict[str, Any]) -> str:
    if worker.get("terminalState") == "released":
        return "released"
    raw = string_field(worker.get("state"))
    if raw in {"failed"}:
        return "failed"
    if raw in {"succeeded"}:
        return "reviewing"
    if worker.get("waitingOnHuman") == "unknown":
        return "unknown"
    if worker.get("waitingOnHuman") or raw in {"waiting", "blocked"}:
        return "waiting" if raw != "blocked" else "blocked"
    if worker.get("liveness") == "unverifiable":
        return "unknown"
    if worker.get("liveness") == "exited" or raw in {"stopped", "lost", "abandoned"}:
        return "interrupted"
    return {
        "pending": "pending",
        "launching": "assigned",
        "ready": "running",
        "running": "running",
        "dispatched": "assigned",
        "assigned": "assigned",
    }.get(raw or "", "unknown")


def _reviewed(operation: dict[str, Any]) -> bool:
    review = operation.get("review")
    return bool(
        isinstance(review, dict)
        and string_field(review.get("evidence"))
        and string_field(review.get("head"))
        and operation.get("status") == "released"
        and operation.get("review_status") != "pending"
    )


def verified_task_delivery(operation: dict[str, Any]) -> bool:
    return (
        _reviewed(operation) and operation["review"].get("task_status") == "completed"
    )


def worker_provenance(
    worker: dict[str, Any],
    run: str,
    operation: dict[str, Any] | None,
    *,
    managed_run: bool,
) -> dict[str, str]:
    """Explain observable ownership separately from the native lifecycle."""
    status = worker_state(worker)
    if not managed_run:
        provenance, review, action = "external", "unverified", "inspect_external"
    elif (
        operation is None
        or operation.get("run") != run
        or worker.get("runId", run) != run
        or worker.get("dispatchId") != operation.get("dispatch")
        or not string_field(worker.get("taskId"))
        or worker.get("taskId") != operation.get("task")
        or not _same_workspace(worker.get("workspace"), operation.get("workspace"))
        or operation.get("status") in UNCERTAIN_LAUNCH
        or operation.get("launch_provenance") == "unverified"
    ):
        provenance, review, action = "unverified", "unverified", "reconcile_provenance"
    elif status == "released":
        if _reviewed(operation):
            provenance, review, action = "managed", "reviewed", "none"
        else:
            provenance, review, action = "managed", "pending", "review_external_release"
    elif operation.get("status") in {"release_pending", "release_unknown"}:
        provenance, review, action = "managed", "pending", "reconcile_release"
    elif worker.get("waitingOnHuman") not in (None, False, "unknown"):
        provenance, review, action = "managed", "pending", "respond_to_worker"
    elif status in {"reviewing", "failed"}:
        provenance, review, action = "managed", "required", "inspect_release"
    else:
        provenance, review, action = "managed", "pending", "observe"
    activity = (
        "waiting_operator"
        if action == "respond_to_worker"
        else "released"
        if status == "released"
        else "idle"
        if worker.get("activity") == "idle"
        or worker.get("terminalState") == "reclaimable"
        and string_field(worker.get("autoReleaseAt"))
        else "unknown"
    )
    return {
        "provenance": provenance,
        "review_status": review,
        "recommendation": action,
        "activity": activity,
    }


def _workspace(value: object) -> str | None:
    if isinstance(value, dict):
        return string_field(value.get("id")) or string_field(value.get("path"))
    return string_field(value)


def task_review_states(workers: list[dict[str, Any]]) -> dict[str, str]:
    states: dict[str, str] = {}
    rank = {"unverified": 0, "pending": 1, "required": 2, "reviewed": 3}
    for worker in workers:
        task = string_field(worker.get("taskId"))
        state = string_field(worker.get("review_status")) or "unverified"
        if task and rank.get(state, 0) < rank.get(states.get(task, ""), 4):
            states[task] = state
    return states


def _same_workspace(first: object, second: object) -> bool:
    left, right = _workspace(first), _workspace(second)
    if left is None or right is None:
        return False
    if "::" in left and "::" in right:
        return left == right
    return left.split("::", 1)[-1] == right.split("::", 1)[-1]


class Orchestration:
    def __init__(self, project: Path, orca: Orca):
        self.project = project
        self.orca = orca

    def local(self) -> dict[str, Any]:
        return read_record(self.project, ORCA_RECORD) or {"schema": 1}

    def project_worktree(self, selector: str | None = None) -> dict[str, Any]:
        tree = self.orca.worktree(selector or f"path:{self.project}")
        if not isinstance(tree.get("path"), str):
            raise HarnessError("O Orca não informou o caminho do worktree.")
        path = Path(tree["path"]).resolve(strict=True)
        if (
            self.orca.environment != "local"
            or project_root(path) != path
            or common_dir(path) != common_dir(self.project)
        ):
            raise HarnessError("Worktree fora do repositório local autorizado.")
        return tree

    def repository_binding(self, *, mutation: bool = True) -> dict[str, str | None]:
        runtime = self.orca.probe()
        runtime.require()
        return placement_policy.identity(
            self.project,
            self.orca,
            runtime,
            self.project_worktree(),
            check_terminal=mutation,
        )

    def audit_worktrees(self) -> dict[str, Any]:
        return placement_policy.audit(
            self.project,
            self.orca,
            self.repository_binding(mutation=False),
            self.local(),
        )

    def archive_worktree(
        self,
        selector: str,
        *,
        preserve_ref: str | None,
        apply: bool,
    ) -> dict[str, Any]:
        binding = self.repository_binding(mutation=apply)
        tree = self.project_worktree(selector)
        if not apply:
            plan = placement_policy.archive_plan(
                self.project,
                self.orca,
                binding,
                tree,
                self.local(),
                preserve_ref,
            )
            return {**plan, "applied": False}
        with edit_record(self.project, ORCA_RECORD) as record:
            plan = placement_policy.archive_plan(
                self.project,
                self.orca,
                binding,
                tree,
                record,
                preserve_ref,
            )
            record.setdefault("archived_worktrees", {})[plan["worktree"]] = {
                **plan,
                "identity": binding,
                "archived_at": now(),
            }
        return {**plan, "applied": True}

    def discovery(self) -> dict[str, Any]:
        runtime = self.orca.probe()
        if not runtime.ready:
            return {
                "runtime": runtime.json(),
                "project": None,
                "worktrees": [],
                "agents": [],
                "sessions": [],
            }
        tree = self.project_worktree()
        repo_id = identifier(tree.get("repoId"), "repo")
        project = object_field(
            self.orca.call("repo", "show", "--repo", f"id:{repo_id}").get("repo"),
            "repo",
        )
        trees = self.orca.worktrees(repo_id)
        scopes = {key for item in trees if (key := string_field(item.get("id")))}
        return {
            "runtime": runtime.json(),
            "project": {
                key: project.get(key) for key in ("id", "displayName", "path", "kind")
            },
            "worktrees": [self.tree_summary(item) for item in trees],
            "agents": sorted(self.orca.installed_agents(f"path:{self.project}")),
            "sessions": self.orca.sessions(scopes),
        }

    @staticmethod
    def tree_summary(tree: dict[str, Any]) -> dict[str, Any]:
        return {key: tree.get(key) for key in ("id", "path", "branch", "displayName")}

    def authorized_run(self, run: str | None = None) -> str:
        record = self.local()
        runs = object_field(record.get("runs", {}), "local_runs")
        active = self.orca.current_run()
        target = run or active
        if target is None or target not in runs or target != active:
            raise HarnessError(
                "O Run precisa pertencer ao projeto e estar vinculado ao coordenador atual."
            )
        return target

    def create_run(self, objective: str) -> dict[str, Any]:
        binding = self.repository_binding()
        operation = uuid4().hex
        with edit_record(self.project, ORCA_RECORD) as record:
            if record.get("run_creation"):
                raise HarnessError(
                    "Criação anterior de Run incerta. Confira o vínculo atual no Orca."
                )
            bound = self.orca.current_run()
            if any(
                entry.get("status") not in INACTIVE
                for entry in workers_in(record).values()
            ) or (
                bound
                and any(
                    row.get("terminalState") != "released"
                    for row in self.orca.workers(bound)
                )
            ):
                raise HarnessError(
                    "Reconcilie os workers do Run atual antes de vincular outro Run."
                )
            record["run_creation"] = operation
        try:
            result = self.orca.call(
                "orchestration", "run-create", "--objective", objective, mutation=True
            )
            run = identifier(result.get("runId"), "Run")
        except OrcaError as error:
            if not error.uncertain:
                with edit_record(self.project, ORCA_RECORD) as record:
                    record.pop("run_creation", None)
            raise
        with edit_record(self.project, ORCA_RECORD) as record:
            record.pop("run_creation", None)
            record.setdefault("runs", {})[run] = {
                "created_at": now(),
                "identity": binding,
            }
        return {"run": run}

    def create_worktree(
        self,
        name: str,
        base: str,
        *,
        scope: dict[str, str] | None = None,
        project_name: str | None = None,
        role: str = "work",
    ) -> dict[str, Any]:
        binding = self.repository_binding()
        repo = identifier(binding["repo_id"], "repo")
        name = identifier(name, "nome do worktree")
        git(self.project, "check-ref-format", "--branch", name)
        expected = base_commit(self.project, base)
        policy = load_policy(self.project)
        destination = binding["worktree_base"]
        Admission(self.project, policy).check_resources(
            Path(destination) if destination else None
        )
        display = placement_policy.visual_name(
            project_name or self.project.name,
            scope["id"] if scope else name,
            role,
        )
        with edit_record(self.project, ORCA_RECORD) as record:
            placement_policy.reserve_worktree(
                self.project,
                record,
                policy.max_project_worktrees,
                placement_policy.archived_paths(record),
            )
            worktrees = object_field(
                record.setdefault("worktrees", {}), "local_worktrees"
            )
            if name in worktrees and worktrees[name].get("status") != "rejected":
                raise HarnessError(
                    "Nome de worktree já registrado. Inspecione a criação anterior no Orca."
                )
            worktrees[name] = {
                "status": "pending",
                "base_commit": expected,
                "repo": repo,
                "identity": binding,
                "mission_scope": scope,
            }
        try:
            result = self.orca.call(
                "worktree",
                "create",
                "--repo",
                f"id:{repo}",
                "--name",
                display,
                "--branch",
                name,
                "--parent-worktree",
                "active"
                if binding["terminal"]
                else f"id:{binding['coordinator_worktree']}",
                "--base-branch",
                base,
                "--setup",
                "skip",
                mutation=True,
            )
            created = object_field(result.get("worktree"), "worktree")
            location = string_field(created.get("path"))
            if location is None:
                raise OrcaError("worktree_path_unconfirmed", uncertain=True)
            path = Path(location)
            tree = self.project_worktree(f"path:{path}")
            placement_policy.check_child(tree, binding, [], direct=True)
            if tree.get("repoId") != repo or base_commit(path, "HEAD") != expected:
                raise OrcaError("worktree_receipt_mismatch", uncertain=True)
        except (HarnessError, OSError) as error:
            rejected = (
                isinstance(error, OrcaError)
                and not error.uncertain
                and error.code == "invalid_argument"
            )
            with edit_record(self.project, ORCA_RECORD) as record:
                record["worktrees"][name].update(
                    {
                        "status": "rejected" if rejected else "unknown",
                        "request_id": error.request_id
                        if isinstance(error, OrcaError)
                        else None,
                    }
                )
            raise
        summary = self.tree_summary(tree)
        with edit_record(self.project, ORCA_RECORD) as record:
            record["worktrees"][name].update({"status": "created", "worktree": summary})
        return summary

    def snapshot(self, run: str | None = None) -> dict[str, Any]:
        record = self.local()
        runs = object_field(record.get("runs", {}), "local_runs")
        run = run or self.orca.current_run()
        if run is None or run not in runs:
            raise HarnessError("Run ausente do registro deste projeto.")
        operations = [
            entry for entry in workers_in(record).values() if entry.get("run") == run
        ]
        operations_by_dispatch = {
            entry["dispatch"]: entry
            for entry in operations
            if string_field(entry.get("dispatch"))
        }
        repo = identifier(self.project_worktree().get("repoId"), "repo")
        paths = self._local_worktree_paths()
        observed = self.orca.workers(run)
        workers = [
            {
                **self.worker_summary(worker),
                **worker_provenance(
                    worker,
                    run,
                    operations_by_dispatch.get(worker.get("dispatchId")),
                    managed_run=True,
                ),
            }
            for worker in observed
            if worker.get("dispatchId") in operations_by_dispatch
            or _workspace(worker.get("workspace")) is None
            or self._project_workspace(worker.get("workspace"), repo, paths)
        ]
        task_states = task_review_states(workers)
        foreign_tasks = {
            worker.get("taskId") for worker in observed
        } - task_states.keys()
        return {
            "run": run,
            "coordinator_bound": self.orca.current_run() == run,
            "tasks": [
                {
                    **{
                        key: row.get(key)
                        for key in ("id", "title", "status", "updatedAt")
                    },
                    "acceptance": task_states.get(
                        string_field(row.get("id")) or "", "unverified"
                    ),
                }
                for row in self.orca.tasks(run)
                if row.get("id") not in foreign_tasks
            ],
            "workers": workers,
            "operations": operations,
            "worktree_creations": record.get("worktrees", {}),
        }

    @staticmethod
    def worker_summary(worker: dict[str, Any]) -> dict[str, Any]:
        return {
            **{
                key: worker.get(key)
                for key in (
                    "dispatchId",
                    "taskId",
                    "workspace",
                    "liveness",
                    "terminalState",
                )
            },
            "status": worker_state(worker),
        }

    def remember_start(self, operation: str, update: dict[str, Any]) -> dict[str, Any]:
        with edit_record(self.project, ORCA_RECORD) as record:
            entry = object_field(workers_in(record)[operation], "local_operation")
            entry.update(update)
            return dict(entry)

    def _local_worktree_paths(self) -> set[str]:
        return {
            field.removeprefix("worktree ")
            for field in git(
                self.project, "worktree", "list", "--porcelain", "-z"
            ).split("\0")
            if field.startswith("worktree ")
        }

    @staticmethod
    def _project_workspace(value: object, repo: str, paths: set[str]) -> bool:
        workspace = _workspace(value)
        return bool(
            workspace and (workspace in paths or workspace.startswith(f"{repo}::"))
        )

    def _check_native_workers(
        self,
        run: str,
        repo: str,
        workspace: str | None,
        brief: Brief,
        operations: list[dict[str, Any]],
    ) -> None:
        by_dispatch = {
            row.get("dispatch"): row for row in operations if row.get("dispatch")
        }
        local_tasks = {
            row.get("task"): row
            for row in operations
            if row.get("run") == run and row.get("task")
        }
        verified_dependencies = set()
        dependencies = set(brief.depends_on)
        dependency_status = (
            {
                row.get("id"): row.get("status")
                for row in self.orca.tasks(run)
                if row.get("id") in dependencies
            }
            if dependencies
            else {}
        )
        native_paths = self._local_worktree_paths()
        for worker in self.orca.workers(run):
            task = string_field(worker.get("taskId"))
            observed_workspace = _workspace(worker.get("workspace"))
            operation = by_dispatch.get(worker.get("dispatchId"))
            state = worker_provenance(worker, run, operation, managed_run=True)
            if state["provenance"] == "managed" and (
                worker_state(worker) != "released"
                and state["recommendation"] != "reconcile_release"
                or state["review_status"] == "reviewed"
            ):
                if task not in dependencies:
                    continue
                if task in dependency_status and (
                    dependency_status[task] != "completed"
                    or state["review_status"] == "reviewed"
                ):
                    verified_dependencies.add(task)
                    continue
            if task in dependencies or (
                task in local_tasks and local_tasks[task].get("task_key") == brief.id
            ):
                raise HarnessError(
                    "Tarefa ou dependência sem aceite verificável. Reconcilie o Dispatch no Orca."
                )
            if (
                self._project_workspace(observed_workspace, repo, native_paths)
                or _same_workspace(observed_workspace, workspace)
                or observed_workspace is None
                and worker.get("runId", run) == run
            ) and (
                _same_workspace(observed_workspace, workspace)
                or worker_state(worker) != "released"
                and brief.write
            ):
                raise HarnessError(
                    "Worker do Orca sem controle comprovado em escopo conflitante. "
                    "Inspecione o Run antes de delegar."
                )
        if not dependencies <= verified_dependencies:
            raise HarnessError(
                "As dependências precisam ter Dispatch gerenciado e verificável no mesmo Run Orca."
            )

    def start(
        self,
        brief: Brief,
        *,
        agent: str,
        model: str | None,
        effort: str | None,
        run: str | None,
        selector: str | None,
        capacity: Capacity,
        timeout: float,
        max_attempts: int,
        validate_route: Callable[[str, str | None, str | None, Path], None],
        mission_scope: dict[str, str] | None = None,
        project_name: str | None = None,
    ) -> dict[str, Any]:
        runtime = self.orca.probe()
        runtime.require()
        if model or effort:
            runtime.require(MODEL_SELECTION)
        if effort and not model:
            raise HarnessError("O esforço requer um modelo explícito.")
        home = self.project_worktree()
        binding = placement_policy.identity(self.project, self.orca, runtime, home)
        run_id = self.authorized_run(run)
        mission_scope = mission_scope or {"kind": "run", "id": run_id}
        repo = identifier(home.get("repoId"), "repo")
        task_key = identifier(brief.id, "tarefa")
        prior_identity = self.local().get("runs", {}).get(run_id, {}).get("identity")
        if prior_identity and any(
            prior_identity.get(key) != binding[key]
            for key in (
                "repo_id",
                "project_id",
                "runtime_id",
                "host",
                "git_common_dir",
                "coordinator_worktree",
            )
        ):
            raise HarnessError(
                "A identidade ou o workspace do Run mudou. Reconcilie no Orca."
            )
        if selector is None and model is not None:
            raise HarnessError(
                "A validação de modelo explícito exige um worktree existente no host."
            )
        if agent == "opencode" and effort:
            raise HarnessError(
                "O adaptador Orca não oferece esforço de raciocínio para OpenCode."
            )
        if selector is None and brief.write:
            for previous in self.local().get("operations", {}).values():
                candidate = string_field(previous.get("workspace"))
                if not (
                    candidate
                    and previous.get("mission_scope") == mission_scope
                    and previous.get("write") == brief.write
                    and _reviewed(previous)
                ):
                    continue
                try:
                    existing = self.project_worktree(f"id:{candidate}")
                    placement_policy.check_child(existing, binding, [], direct=True)
                    candidate_path = Path(existing["path"])
                    if (
                        existing.get("isArchived") is not True
                        and str(candidate_path)
                        not in placement_policy.archived_paths(self.local())
                        and placement_policy.clean(candidate_path)
                        and base_commit(candidate_path, "HEAD")
                        == base_commit(self.project, "HEAD")
                    ):
                        selector = f"id:{candidate}"
                        break
                except (HarnessError, OSError):
                    continue
        if selector is not None or (
            not brief.write and placement_policy.clean(self.project)
        ):
            placement = self.project_worktree(selector) if selector else home
            if brief.write and (
                placement.get("id") == home.get("id")
                or placement.get("isMainWorktree") is not False
            ):
                raise HarnessError(
                    "O worker requer worktree dedicado e limpo para a tarefa."
                )
            placement_policy.check_child(
                placement,
                binding,
                placement_policy.inventory(self.orca, repo)
                if selector and placement.get("id") != home.get("id")
                else [],
                allow_current=not brief.write,
            )
            if placement.get("isArchived") is True:
                raise HarnessError("Worktree arquivada no Orca.")
            path = Path(placement["path"])
            if (
                brief.write
                and (
                    path == self.project or placement.get("isMainWorktree") is not False
                )
            ) or git(path, "status", "--porcelain=v1"):
                raise HarnessError(
                    "O worker requer worktree dedicado e limpo para a tarefa."
                )
            workspace = f"{repo}::{path}"
            args = ["--worktree", f"id:{workspace}"]
        else:
            workspace = None
            path = self.project
            base_branch = git(
                path, "symbolic-ref", "--quiet", "--short", "HEAD", allow_failure=True
            )
            if not base_branch:
                raise HarnessError(
                    "Selecione um branch local como base do novo worktree."
                )
            args = [
                "--worktree",
                "new-child",
                "--name",
                placement_policy.visual_name(
                    project_name or self.project.name,
                    mission_scope["id"] if mission_scope else task_key,
                    brief.role,
                ),
                "--base-branch",
                base_branch,
                "--setup",
                "skip",
                "--repo",
                f"id:{repo}",
            ]
        if binding["terminal"]:
            args += ["--from", binding["terminal"]]
        baseline = base_commit(path, "HEAD")
        if isinstance(capacity, Admission):
            destination = binding["worktree_base"] if workspace is None else str(path)
            capacity.check_resources(Path(destination) if destination else None)
        integration_ref = git(
            self.project, "symbolic-ref", "--quiet", "HEAD", allow_failure=True
        )
        if agent not in self.orca.installed_agents(f"path:{path}"):
            raise HarnessError("O agente não está instalado no host de execução.")
        validate_route(agent, model, effort, path)
        if model:
            args += ["--model", model]
        if effort:
            args += ["--effort", effort]
        if brief.depends_on:
            args += ["--deps", json.dumps(brief.depends_on)]
        operation = uuid4().hex
        with edit_record(self.project, ORCA_RECORD) as record:
            operations = workers_in(record)
            attempts = 0
            for entry in operations.values():
                if entry.get("run") == run_id and entry.get("task_key") == task_key:
                    if entry.get("status") != "rejected":
                        raise HarnessError(
                            "Tarefa já iniciada ou aguardando reconciliação."
                        )
                    attempts += int(bool(entry.get("attempted_at")))
                if entry.get("status") in INACTIVE:
                    continue
                if (workspace and entry.get("workspace") == workspace) or areas_overlap(
                    entry["write"], brief.write
                ):
                    raise HarnessError(
                        "Worktree ou área de escrita sob responsabilidade de outro worker."
                    )
            if attempts >= max_attempts:
                raise HarnessError("Limite de tentativas atingido para a tarefa.")
            if str(path) in placement_policy.archived_paths(record):
                raise HarnessError("Worktree arquivada. Escolha uma worktree ativa.")
            if workspace is None:
                placement_policy.reserve_worktree(
                    self.project,
                    record,
                    load_policy(self.project).max_project_worktrees,
                    placement_policy.archived_paths(record),
                )
            self._check_native_workers(
                run_id, repo, workspace, brief, list(operations.values())
            )
            operations[operation] = {
                "operation": operation,
                "status": "pending",
                "run": run_id,
                "task_key": task_key,
                "requested": {"agent": agent, "model": model, "effort": effort},
                "workspace": workspace,
                "creates_worktree": workspace is None,
                "identity": binding,
                "base_commit": baseline,
                "write": brief.write,
                "dependencies": brief.depends_on,
                "integration_ref": integration_ref,
                "started_at": now(),
                **({"mission_scope": mission_scope} if mission_scope else {}),
            }
        try:
            capacity.reserve_worker(operation)
        except (HarnessError, OSError):
            self.remember_start(operation, {"status": "rejected"})
            record_event(
                self.project,
                "agent_blocked",
                source="harness",
                run=run_id,
                task=task_key,
                agent=agent,
                reason="admission_denied",
                status="blocked",
            )
            raise
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", prefix="harness-brief-"
            ) as spec:
                json.dump(
                    {
                        **asdict(brief),
                        "assigned_agent": agent,
                        "selected_model": model,
                        **(
                            {
                                "mission_scope": mission_scope,
                                "worker_instruction": (
                                    "Use somente o escopo delegado. Identifique sua autoridade "
                                    "com HARNESS_ROLE=worker harness session discover --assignment DISPATCH usando o "
                                    "Dispatch fornecido pelo Orca. Devolva evidências ao coordenador "
                                    "pelo Dispatch. Preserve os limites de escrita e recrutamento."
                                ),
                            }
                            if mission_scope
                            else {}
                        ),
                    },
                    spec,
                    ensure_ascii=False,
                )
                spec.flush()
                self.remember_start(operation, {"attempted_at": now()})
                result = self.orca.call(
                    "orchestration",
                    "worker-start",
                    "--spec-file",
                    spec.name,
                    "--task-title",
                    f"{task_key}: {brief.objective}",
                    "--run",
                    run_id,
                    "--agent",
                    agent,
                    "--keep-open",
                    "--full",
                    "--timeout-ms",
                    str(int(timeout * 1000)),
                    *args,
                    mutation=True,
                    timeout=timeout + 10,
                )
            try:
                dispatch = identifier(result.get("dispatchId"), "Dispatch")
                task = identifier(result.get("taskId"), "tarefa Orca")
            except HarnessError as error:
                raise OrcaError("incomplete_worker_receipt", uncertain=True) from error
        except OrcaError as error:
            self.remember_start(
                operation,
                {
                    "status": "unknown" if error.uncertain else "rejected",
                    "request_id": error.request_id,
                    "reason": error.code,
                    "dispatch": string_field(error.receipt.get("dispatchId")),
                    "task": string_field(error.receipt.get("taskId")),
                    "workspace": receipt_effect(error.receipt, "worktree"),
                },
            )
            if not error.uncertain:
                capacity.settle_worker(operation)
            record_event(
                self.project,
                "agent_blocked",
                source="harness",
                run=run_id,
                task=task_key,
                agent=agent,
                reason="dispatch_unconfirmed"
                if error.uncertain
                else "dispatch_rejected",
                status="blocked",
            )
            raise
        launch = result.get("launch")
        effective = launch.get("effective") if isinstance(launch, dict) else None
        if isinstance(effective, dict):
            effective = {
                key: string_field(effective.get(key))
                for key in ("model", "effort", "agent")
            }
        else:
            effective = None
        mismatch = effective is not None and any(
            requested is not None and effective.get(key) not in (None, requested)
            for key, requested in {
                "agent": agent,
                "model": model,
                "effort": effort,
            }.items()
        )
        state = string_field(result.get("state"))
        status = {"ready": "assigned", "starting": "pending"}.get(
            state or "", "unknown"
        )
        expected_workspace = workspace
        workspace = (
            receipt_effect(result, "worktree")
            or string_field(result.get("workspace"))
            or workspace
        )
        observed_run = result.get("run")
        reported_run = string_field(result.get("runId")) or (
            string_field(observed_run.get("id"))
            if isinstance(observed_run, dict)
            else None
        )
        try:
            if not workspace or (reported_run is not None and reported_run != run_id):
                raise HarnessError("O Orca devolveu um workspace ou Run divergente.")
            if expected_workspace:
                if not _same_workspace(workspace, expected_workspace):
                    raise HarnessError(
                        "O Orca devolveu um workspace diferente do solicitado."
                    )
            else:
                observed = self.project_worktree(
                    f"id:{workspace}" if "::" in workspace else f"path:{workspace}"
                )
                placement_policy.check_child(observed, binding, [], direct=True)
                if observed.get("id") == binding["coordinator_worktree"]:
                    raise HarnessError("O isolamento do worker não foi confirmado.")
        except (HarnessError, OSError):
            status = "unknown"
        stored = self.remember_start(
            operation,
            {
                "status": "model_mismatch" if mismatch else status,
                "dispatch": dispatch,
                "task": task,
                "workspace": workspace,
                "effective": effective,
                "runtime_state": state,
                "launch_provenance": "unverified"
                if status == "unknown"
                else "verified",
                "terminal": receipt_effect(result, "terminal", "agent"),
            },
        )
        details = {
            "run": run_id,
            "task": task,
            "dispatch": dispatch,
            "agent": agent,
            "model": effective.get("model") if effective else None,
            "evidence": "runtime_receipt",
        }
        record_event(
            self.project, "task_created", source="runtime", status="created", **details
        )
        if state == "ready":
            record_event(
                self.project,
                "agent_started",
                source="runtime",
                status="ready",
                **details,
            )
            record_event(
                self.project,
                "task_dispatched",
                source="runtime",
                status="dispatched",
                **details,
            )
        else:
            record_event(
                self.project,
                "agent_blocked",
                source="harness",
                status="pending",
                reason="dispatch_unconfirmed",
                **details,
            )
        return stored

    def scoped_worker(self, dispatch: str) -> tuple[dict[str, Any], dict[str, Any]]:
        matches = [
            entry
            for entry in workers_in(self.local()).values()
            if entry.get("dispatch") == dispatch
        ]
        if len(matches) != 1:
            raise HarnessError("Dispatch ausente do registro deste projeto.")
        entry = matches[0]
        worker = self.orca.worker(dispatch)
        if worker.get("runId") != entry["run"] or worker.get("taskId") != entry["task"]:
            raise HarnessError(
                "As referências do Dispatch divergem do estado real do Orca."
            )
        return entry, worker

    def send(self, dispatch: str, subject: str, message: str) -> dict[str, Any]:
        entry, worker = self.scoped_worker(dispatch)
        self.authorized_run(entry["run"])
        if (
            worker.get("state") not in {"ready", "running"}
            or worker.get("liveness") != "live"
        ):
            raise HarnessError(
                "Envio permitido apenas para workers ativos com processo conhecido."
            )
        receipt = self.orca.call(
            "orchestration",
            "send",
            "--run",
            entry["run"],
            "--to",
            f"dispatch:{dispatch}",
            "--subject",
            subject,
            "--body",
            message,
            mutation=True,
        )
        return {"dispatch": dispatch, "message": receipt.get("messageId")}

    def release(
        self,
        dispatch: str,
        evidence: str,
        capacity: Capacity,
        *,
        review_released: bool = False,
        verify_gate: Callable[[Path, str], str] | None = None,
    ) -> dict[str, Any]:
        entry, worker, action, review = self._release_check(dispatch, review_released)
        if action in {"already_reviewed", "external_review_pending"}:
            capacity.settle_worker(entry["operation"])
            return entry
        if action == "record_external_release":
            stored = self.remember_start(
                entry["operation"],
                {
                    "status": "released",
                    "release_origin": "external",
                    "review_status": "pending",
                    "launch_provenance": worker_provenance(
                        worker, entry["run"], entry, managed_run=True
                    )["provenance"],
                },
            )
            capacity.settle_worker(entry["operation"])
            record_event(
                self.project,
                "worker_released",
                source="runtime",
                run=entry["run"],
                task=entry["task"],
                dispatch=dispatch,
                status="review_pending",
                reason="external_release",
            )
            return stored
        assert review is not None
        head = review["head"]
        gate_receipt = (
            verify_gate(Path(review["worktree"]), head)
            if verify_gate is not None
            else None
        )
        published = self.read_results(dispatch)
        projection = published.get("projection")
        provider = projection.get("provider") if isinstance(projection, dict) else None
        review.update(
            {
                "evidence": evidence,
                "observed_model": {
                    "agent": string_field(provider.get("id")),
                    "model": string_field(provider.get("model")),
                    "source": "orca_worker_projection",
                }
                if isinstance(provider, dict)
                else None,
                "reviewed_at": now(),
            }
        )
        if gate_receipt is not None:
            review["gate_receipt"] = gate_receipt
        prior_status = entry["status"]
        with edit_record(self.project, ORCA_RECORD) as record:
            current = workers_in(record)[entry["operation"]]
            if current["status"] != prior_status:
                raise HarnessError("O estado da liberação mudou. Inspecione no Orca.")
            path = Path(review["worktree"])
            if base_commit(path, "HEAD") != head or git(
                path,
                "-c",
                "core.fsmonitor=false",
                "status",
                "--porcelain=v1",
                "--untracked-files=all",
            ):
                raise HarnessError("O estado do Git mudou depois da revisão.")
            observed_now = self.orca.worker(dispatch)
            if any(
                observed_now.get(field) != worker.get(field)
                for field in (
                    "dispatchId",
                    "runId",
                    "taskId",
                    "workspace",
                    "state",
                    "terminalState",
                    "liveness",
                    "waitingOnHuman",
                )
            ):
                raise HarnessError("O estado do worker mudou depois da revisão.")
            current.update(
                status="release_pending" if action == "release" else "released",
                review=review,
                review_status="pending" if action == "release" else "reviewed",
            )
            if action == "review_external_release":
                current["release_origin"] = "external"
        if action == "review_external_release":
            capacity.settle_worker(entry["operation"])
            return {
                **entry,
                "status": "released",
                "review": review,
                "release_origin": "external",
                "review_status": "reviewed",
            }
        try:
            receipt = self.orca.call(
                "orchestration", "worker-release", "--dispatch", dispatch, mutation=True
            )
            state = receipt.get("state")
            if state != "released" and not (
                state == "already_released"
                and self.orca.worker(dispatch).get("terminalState") == "released"
            ):
                raise OrcaError(str(state or "release_unconfirmed"), uncertain=True)
        except OrcaError as error:
            state = (
                "release_pending"
                if error.code == "release_pending"
                else "release_unknown"
            )
            self.remember_start(
                entry["operation"],
                {
                    "status": state if error.uncertain else prior_status,
                    "release_request_id": error.request_id,
                    "release_reason": error.code,
                },
            )
            raise
        capacity.settle_worker(entry["operation"])
        stored = self.remember_start(
            entry["operation"],
            {
                "status": "released",
                "released_at": now(),
                "release_origin": "harness" if state == "released" else "external",
                "review_status": "reviewed",
            },
        )
        details = {
            "run": entry["run"],
            "task": entry["task"],
            "dispatch": dispatch,
            "revision": head,
            "evidence": "runtime_receipt",
        }
        if review["task_status"] == "completed":
            record_event(
                self.project,
                "task_completed",
                source="runtime",
                status="completed",
                **details,
            )
        record_event(
            self.project,
            "worker_released",
            source="runtime",
            status="released",
            **details,
        )
        return stored

    def inspect_release(
        self,
        dispatch: str,
        *,
        review_released: bool = False,
        verify_gate: Callable[[Path, str], str] | None = None,
    ) -> dict[str, Any]:
        try:
            entry, worker, action, review = self._release_check(
                dispatch, review_released
            )
            receipt = (
                verify_gate(Path(review["worktree"]), review["head"])
                if review is not None and verify_gate is not None
                else None
            )
        except (HarnessError, OSError) as error:
            return {"dispatch": dispatch, "ready": False, "reason": str(error)}
        return {
            "dispatch": dispatch,
            **worker_provenance(worker, entry["run"], entry, managed_run=True),
            "ready": True,
            "action": action,
            "requires_evidence": review is not None,
            "git": review,
            "gate_receipt": receipt,
        }

    def _release_check(
        self, dispatch: str, review_released: bool
    ) -> tuple[dict[str, Any], dict[str, Any], str, dict[str, Any] | None]:
        entry, worker = self.scoped_worker(dispatch)
        self.authorized_run(entry["run"])
        workspace = _workspace(worker.get("workspace"))
        if workspace is None or not _same_workspace(workspace, entry.get("workspace")):
            raise HarnessError(
                "Worktree do worker indisponível ou divergente do registro."
            )
        released = worker.get("terminalState") == "released"
        if released and worker.get("liveness") != "exited":
            raise HarnessError("O processo do worker liberado continua incerto.")
        if released and entry.get("status") == "released" and _reviewed(entry):
            return entry, worker, "already_reviewed", None
        if released and not review_released:
            if (
                entry.get("status") == "released"
                and entry.get("release_origin") == "external"
                and entry.get("review_status") == "pending"
            ):
                return entry, worker, "external_review_pending", None
            return entry, worker, "record_external_release", None
        if review_released and not released:
            raise HarnessError(
                "A revisão externa exige um terminal já liberado no Orca."
            )
        if not released and entry["status"] in {"release_pending", "release_unknown"}:
            raise HarnessError(
                "Liberação anterior pendente. Consulte o recibo e o estado no Orca."
            )
        if (
            worker_provenance(worker, entry["run"], entry, managed_run=True)[
                "provenance"
            ]
            != "managed"
        ):
            raise HarnessError(
                "Launch sem proveniência comprovada. Reconcilie o Dispatch."
            )
        tasks = {row.get("id"): row for row in self.orca.tasks(entry["run"])}
        status = tasks.get(entry["task"], {}).get("status")
        if (
            worker.get("state") not in SETTLED
            or status not in {"completed", "failed"}
            or (worker.get("state"), status)
            not in {("succeeded", "completed"), ("failed", "failed")}
            or not released
            and (
                worker.get("liveness") not in {"live", "exited"}
                or worker.get("waitingOnHuman")
                or worker.get("terminalState") not in {"reclaimable", "retained"}
            )
        ):
            raise HarnessError(
                "O estado da tarefa, do worker ou do terminal repousado ainda é incerto."
            )
        if not released and WORKER_STOP_VERDICT in self.orca.probe().capabilities:
            detail = self.orca.worker_detail(dispatch)
            observation = object_field(detail.get("observation"), "worker_observation")
            resource = object_field(detail.get("terminalResource"), "worker_terminal")
            if (
                resource.get("ownerDispatchId") != dispatch
                or observation.get("exactWorker") is not True
                or observation.get("status") != worker["liveness"]
                or worker.get("activity") == "working"
                or worker["liveness"] == "live"
                and (
                    "agentWait" not in observation
                    or observation["agentWait"] is not None
                )
            ):
                raise HarnessError(
                    "O processo ou a espera do worker não foi confirmado pelo Orca."
                )
        recorded_workspace = _workspace(entry.get("workspace"))
        assert recorded_workspace is not None
        tree = self.project_worktree(
            f"id:{recorded_workspace}"
            if "::" in recorded_workspace
            else f"path:{recorded_workspace}"
        )
        path = Path(tree["path"])
        if git(
            path,
            "-c",
            "core.fsmonitor=false",
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
        ):
            raise HarnessError(
                "Preserve e revise o trabalho não commitado antes de liberar o worker."
            )
        head = base_commit(path, "HEAD")
        ancestry = git(path, "merge-base", entry["base_commit"], head)
        if ancestry != entry["base_commit"]:
            raise HarnessError(
                "A revisão atual não descende da base registrada do worker."
            )
        changed = git(
            path,
            "diff",
            "--no-renames",
            "--name-only",
            "-z",
            entry["base_commit"],
            head,
        ).split("\0")
        if any(
            name
            and not any(Path(name).is_relative_to(scope) for scope in entry["write"])
            for name in changed
        ):
            raise HarnessError("O Git registra mudanças fora do escopo revisado.")
        integration_ref = entry.get("integration_ref")
        integrated = (
            bool(
                git(
                    self.project,
                    "for-each-ref",
                    "--contains",
                    head,
                    "--format=%(refname)",
                    integration_ref,
                )
            )
            if isinstance(integration_ref, str)
            and integration_ref.startswith("refs/heads/")
            else None
        )
        return (
            entry,
            worker,
            "review_external_release" if released else "release",
            {
                "head": head,
                "worktree": str(path),
                "integrated": integrated,
                "task_status": status,
            },
        )

    def read_results(self, dispatch: str) -> dict[str, Any]:
        self.scoped_worker(dispatch)
        return self.orca.read_worker(dispatch)
