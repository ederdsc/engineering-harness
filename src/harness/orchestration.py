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

from .delegation import Brief, areas_overlap, base_commit
from .event_producers import record_event
from .local_state import edit_record, read_record
from .orca import (
    MODEL_SELECTION,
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
        self.orca.probe().require()
        self.project_worktree()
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
            record.setdefault("runs", {})[run] = {"created_at": now()}
        return {"run": run}

    def create_worktree(self, name: str, base: str) -> dict[str, Any]:
        self.orca.probe().require()
        tree = self.project_worktree()
        repo = identifier(tree.get("repoId"), "repo")
        name = identifier(name, "nome do worktree")
        git(self.project, "check-ref-format", "--branch", name)
        expected = base_commit(self.project, base)
        with edit_record(self.project, ORCA_RECORD) as record:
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
            }
        try:
            result = self.orca.call(
                "worktree",
                "create",
                "--repo",
                f"id:{repo}",
                "--name",
                name,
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
        workers = [self.worker_summary(worker) for worker in self.orca.workers(run)]
        return {
            "run": run,
            "coordinator_bound": self.orca.current_run() == run,
            "tasks": [
                {key: row.get(key) for key in ("id", "title", "status", "updatedAt")}
                for row in self.orca.tasks(run)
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
    ) -> dict[str, Any]:
        runtime = self.orca.probe()
        runtime.require()
        if model or effort:
            runtime.require(MODEL_SELECTION)
        if effort and not model:
            raise HarnessError("O esforço requer um modelo explícito.")
        home = self.project_worktree()
        run_id = self.authorized_run(run)
        repo = identifier(home.get("repoId"), "repo")
        task_key = identifier(brief.id, "tarefa")
        if selector is None and model is not None:
            raise HarnessError(
                "A validação de modelo explícito exige um worktree existente no host."
            )
        if agent == "opencode" and effort:
            raise HarnessError(
                "O adaptador Orca não oferece esforço de raciocínio para OpenCode."
            )
        if selector is not None:
            placement = self.project_worktree(selector)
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
            workspace = (
                identifier(placement["repoId"], "repo do worktree") + "::" + str(path)
            )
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
                task_key,
                "--base-branch",
                base_branch,
                "--setup",
                "skip",
                "--repo",
                f"id:{repo}",
            ]
        baseline = base_commit(path, "HEAD")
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
        dependencies = set(brief.depends_on)
        if dependencies:
            if not dependencies <= {row.get("id") for row in self.orca.tasks(run_id)}:
                raise HarnessError(
                    "As dependências precisam pertencer ao mesmo Run Orca."
                )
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
            operations[operation] = {
                "operation": operation,
                "status": "pending",
                "run": run_id,
                "task_key": task_key,
                "requested": {"agent": agent, "model": model, "effort": effort},
                "workspace": workspace,
                "base_commit": baseline,
                "write": brief.write,
                "integration_ref": integration_ref,
                "started_at": now(),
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
                    {**asdict(brief), "assigned_agent": agent, "selected_model": model},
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
        if workspace is None or (reported_run is not None and reported_run != run_id):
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
        self, dispatch: str, evidence: str, capacity: Capacity
    ) -> dict[str, Any]:
        entry, worker = self.scoped_worker(dispatch)
        self.authorized_run(entry["run"])
        if worker.get("terminalState") == "released":
            capacity.settle_worker(entry["operation"])
            return self.remember_start(entry["operation"], {"status": "released"})
        if entry["status"] in {"release_pending", "release_unknown"}:
            raise HarnessError(
                "Liberação anterior pendente. Consulte o recibo e o estado no Orca."
            )
        tasks = {row.get("id"): row for row in self.orca.tasks(entry["run"])}
        status = tasks.get(entry["task"], {}).get("status")
        if (
            worker.get("state") not in SETTLED
            or status not in {"completed", "failed"}
            or worker.get("liveness") not in {"live", "exited"}
            or worker.get("waitingOnHuman")
            or worker.get("terminalState") not in {"reclaimable", "retained"}
        ):
            raise HarnessError(
                "O estado da tarefa, do worker ou do terminal repousado ainda é incerto."
            )
        workspace = string_field(worker.get("workspace"))
        if workspace is None or workspace != entry["workspace"]:
            raise HarnessError(
                "Worktree do worker indisponível ou divergente do registro."
            )
        tree = self.project_worktree(f"id:{workspace}")
        path = Path(tree["path"])
        if git(path, "status", "--porcelain=v1", "--untracked-files=all"):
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
        published = self.read_results(dispatch)
        projection = published.get("projection")
        provider = projection.get("provider") if isinstance(projection, dict) else None
        observed = (
            {
                "agent": string_field(provider.get("id")),
                "model": string_field(provider.get("model")),
                "source": "orca_worker_projection",
            }
            if isinstance(provider, dict)
            else None
        )
        with edit_record(self.project, ORCA_RECORD) as record:
            current = workers_in(record)[entry["operation"]]
            if current["status"] != entry["status"]:
                raise HarnessError("O estado da liberação mudou. Inspecione no Orca.")
            current.update(
                {
                    "status": "release_pending",
                    "review": {
                        "evidence": evidence,
                        "head": head,
                        "worktree": str(path),
                        "integrated": integrated,
                        "observed_model": observed,
                        "reviewed_at": now(),
                    },
                }
            )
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
                    "status": state if error.uncertain else entry["status"],
                    "release_request_id": error.request_id,
                    "release_reason": error.code,
                },
            )
            raise
        capacity.settle_worker(entry["operation"])
        stored = self.remember_start(
            entry["operation"], {"status": "released", "released_at": now()}
        )
        details = {
            "run": entry["run"],
            "task": entry["task"],
            "dispatch": dispatch,
            "revision": head,
            "evidence": "runtime_receipt",
        }
        if status == "completed":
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

    def read_results(self, dispatch: str) -> dict[str, Any]:
        self.scoped_worker(dispatch)
        return self.orca.read_worker(dispatch)
