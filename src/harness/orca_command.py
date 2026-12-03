from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from .config import GATE_NAMES, MODES, Config, read_config, text
from .delegation import STRATEGIES, choose_strategy, handoff, read_brief
from .local_state import read_record
from .metadata import label, string_field
from .modes import Scope, _minimum, mode_view
from .project import HarnessError
from .quota import provider_limits
from .recovery import UNKNOWN, recovery_record, require_local_owner
from .recovery import coordinator_guard as local_coordinator_guard


def coordinator_guard(
    project: Path,
    project_id: str,
    scope: Scope | None = None,
    *,
    run_scope: Scope | None = None,
    reconcile: bool = True,
) -> AbstractContextManager[None]:
    return local_coordinator_guard(
        project,
        project_id,
        scope,
        run_scope=run_scope,
        reconcile=reconcile,
        observe_orca=True,
    )


def capture_orchestration(
    project: Path, run_id: str | None = None, *, checkpoint: bool = False
) -> dict[str, object] | None:
    from .orca import Orca, OrcaError
    from .orchestration import Orchestration

    record = read_record(project, "orca.json")
    runs = record.get("runs", {}) if record is not None else {}
    if not isinstance(runs, dict):
        raise HarnessError("Registro local de Runs inválido.")
    if run_id is not None and run_id not in runs:
        raise HarnessError("Run ausente do registro deste projeto.")
    if not runs:
        return None
    selected = run_id or max(runs, key=lambda key: runs[key].get("created_at", ""))
    try:
        runtime = Orca(project)
        if run_id is None and (bound := runtime.current_run()) in runs:
            assert bound is not None
            selected = bound
        live = Orchestration(project, runtime).snapshot(selected)
    except (OrcaError, OSError) as error:
        return {
            "run": selected,
            "refresh": "unavailable",
            "coordinator_bound": False,
            "reason": error.code
            if isinstance(error, OrcaError)
            else "runtime_unavailable",
        }
    return {
        "run": selected,
        "refresh": "live",
        "coordinator_bound": live["coordinator_bound"],
        "tasks": [
            {
                key: row.get(key)
                for key in (
                    "id",
                    "status",
                    "updatedAt",
                    *(() if checkpoint else ("acceptance",)),
                )
            }
            for row in live["tasks"]
        ],
        "workers": [
            {
                key: row.get(key)
                for key in (
                    "dispatchId",
                    "taskId",
                    "workspace",
                    "liveness",
                    "terminalState",
                    "status",
                )
            }
            for row in live["workers"]
        ]
        if checkpoint
        else live["workers"],
        "operations": [
            {
                key: row.get(key)
                for key in (
                    "operation",
                    "task",
                    "dispatch",
                    "run",
                    "status",
                    "workspace",
                    "task_key",
                    "request_id",
                    "release_request_id",
                    "base_commit",
                    "requested",
                    "effective",
                    "started_at",
                    "released_at",
                )
            }
            for row in live["operations"]
        ],
    }


def _receipt_diagnoses(
    project: Path, orchestration: dict[str, Any]
) -> list[dict[str, object]]:
    from .orca import Orca, OrcaError

    summaries: list[dict[str, object]] = []
    for entry in orchestration.get("operations", []):
        if entry.get("status") not in UNKNOWN | {"pending"}:
            continue
        request = entry.get("release_request_id") or entry.get("request_id")
        if not isinstance(request, str):
            continue
        try:
            response = Orca(project).request_status(request)
            state = string_field(response.get("state")) or "unknown"
        except (OrcaError, OSError):
            state = "unavailable"
        summaries.append(
            {"request": request, "state": state, "operation": entry.get("operation")}
        )
    return summaries


def legacy_authority(
    project: Path, dispatch: str | None = None, *, live: bool = False
) -> dict[str, object] | None:
    terminal = os.environ.get("ORCA_TERMINAL_HANDLE")
    registry = read_record(project, "orca.json") or {}
    operations = registry.get("operations", {})
    if not isinstance(operations, dict):
        raise HarnessError("Os registros locais do Orca precisam de reconciliação.")
    own_path = str(project)
    for operation in operations.values():
        if not isinstance(operation, dict):
            continue
        workspace = operation.get("workspace")
        on_workspace = (
            isinstance(workspace, str) and workspace.split("::", 1)[-1] == own_path
        )
        matches = (
            (terminal and operation.get("terminal") == terminal)
            or on_workspace
            and operation.get("status") not in {"released", "rejected"}
        )
        if matches:
            if dispatch and operation.get("dispatch") != dispatch:
                return {
                    "role": "unverified_worker",
                    "source": "worker_identity_unverified",
                }
            return {
                "role": "worker",
                "source": "local_dispatch",
                "dispatch": operation.get("dispatch"),
                "task": operation.get("task"),
                "run": operation.get("run"),
                "write": operation.get("write", []),
                "scope": operation.get("mission_scope"),
            }
    if live and (dispatch or terminal):
        from .orca import Orca, OrcaError

        try:
            orca = Orca(project, timeout=3)
            observed = [orca.worker(dispatch)] if dispatch else orca.workers()
        except OrcaError:
            if dispatch:
                return {"role": "unverified_worker", "source": "runtime_unavailable"}
            observed = []
        matched = next(
            (row for row in observed if terminal and row.get("terminal") == terminal),
            None,
        )
        if matched:
            worker_id = matched.get("dispatchId")
            if not matched.get("runId") and not dispatch and isinstance(worker_id, str):
                try:
                    matched = orca.worker(worker_id)
                except OrcaError:
                    return {
                        "role": "unverified_worker",
                        "source": "runtime_unavailable",
                    }
            workspace = matched.get("workspace")
            if (
                matched.get("terminal") != terminal
                or matched.get("dispatchId") != worker_id
                or not isinstance(workspace, str)
                or workspace.split("::", 1)[-1] != own_path
            ):
                return {
                    "role": "unverified_worker",
                    "source": "worker_scope_unverified",
                }
            return {
                "role": "worker",
                "source": "runtime",
                "dispatch": matched.get("dispatchId"),
                "task": matched.get("taskId"),
                "run": matched.get("runId"),
                "write": None,
            }
        if dispatch:
            return {"role": "unverified_worker", "source": "worker_identity_unverified"}
    return None


def _project_workspace(value: object, workspaces: set[str]) -> bool:
    if isinstance(value, dict):
        value = value.get("worktreeId") or value.get("id") or value.get("path")
    return isinstance(value, str) and value in workspaces


def _live_orchestration(
    project: Path,
    worktrees: list[dict[str, Any]],
    record: dict[str, Any],
    fallback: dict[str, Any],
    now: datetime,
    *,
    scoped: bool = False,
) -> None:
    from .dashboard import (
        TASK_FIELDS,
        _duration,
        _mapping,
        _operation_metadata,
        _pick,
        _rows,
        _run_id,
        _run_metadata,
        _timestamp,
        _worker_metadata,
    )
    from .orca import SAFE_CODE, Orca, OrcaError
    from .orchestration import Orchestration, task_review_states, worker_provenance

    orca = Orca(project)
    orca.probe().require()
    current = _run_id(orca.current_run())
    registered = _mapping(record.get("runs"))
    candidate = fallback["run"]
    if scoped:
        run = candidate if candidate in registered else None
    else:
        run = current if current in registered else None
        if run is None:
            run = candidate if candidate in registered else current
    if run is None:
        if candidate:
            fallback.update(status="unverified", reason="run_scope_unverified")
        else:
            fallback.update(status="no_project_run", reason=None)
        return

    tree = Orchestration(project, orca).project_worktree()
    repo = tree.get("repoId")
    if not isinstance(repo, str) or not SAFE_CODE.fullmatch(repo):
        raise OrcaError("unexpected_response_repo")
    paths = {row["path"] for row in worktrees if row["changes"] is not None}
    workspaces = paths | {f"{repo}::{path}" for path in paths}
    operations = [
        _operation_metadata(row, now)
        for row in _rows(record.get("operations"))
        if row.get("run") == run
    ]
    operation_by_dispatch = {
        dispatch: row
        for row in operations
        if (dispatch := string_field(row.get("dispatch")))
    }

    workers = []
    foreign_tasks = set()
    for worker in orca.workers(run):
        dispatch = string_field(worker.get("dispatchId"))
        workspace = worker.get("workspace")
        if worker.get("runId") not in (None, run) or not (
            _project_workspace(workspace, workspaces)
            or (
                workspace is None
                and (run in registered or dispatch in operation_by_dispatch)
            )
        ):
            task_id = string_field(worker.get("taskId"))
            if task_id:
                foreign_tasks.add(task_id)
            continue
        row = _worker_metadata(worker)
        row["status"] = Orchestration.worker_summary(worker)["status"]
        row.update(
            worker_provenance(
                worker,
                run,
                operation_by_dispatch.get(dispatch or ""),
                managed_run=run in registered,
            )
        )
        if row.get("model"):
            row["model_source"] = "orca"
        else:
            operation = operation_by_dispatch.get(dispatch or "", {})
            effective = _mapping(operation.get("effective"))
            if effective.get("model"):
                row.update(
                    _pick(effective, "agent model"), model_source="launch_receipt"
                )
        activity = row.get("lastActivityAt") or row.get("updatedAt")
        row["seconds_since_last_observation"] = _duration(activity, now)
        end = _timestamp(row.get("completedAt"))
        if end is None and row["status"] in (
            "pending",
            "assigned",
            "running",
            "waiting",
            "blocked",
        ):
            end = now
        row["duration_seconds"] = _duration(
            row.get("startedAt") or row.get("createdAt"), end
        )
        workers.append(row)
    dispatched_tasks = {
        task_id
        for row in workers + operations
        if (task_id := string_field(row.get("taskId") or row.get("task")))
    }
    if run not in registered and not workers:
        fallback.update(status="unverified", reason="run_scope_unverified")
        return

    tasks = []
    task_reviews = task_review_states(workers)
    for task in orca.tasks(run):
        if task.get("runId") not in (None, run):
            continue
        task_id = string_field(task.get("id"))
        workspace = task.get("workspace")
        if workspace is not None:
            scoped = _project_workspace(workspace, workspaces)
        else:
            scoped = task_id in dispatched_tasks or (
                run in registered
                and task_id not in foreign_tasks
                and not task.get("dispatchId")
            )
        if task_id is not None and scoped:
            row = _pick(task, TASK_FIELDS)
            row["acceptance"] = task_reviews.get(task_id, "unverified")
            tasks.append(row)
    run_metadata = _run_metadata(_mapping(registered.get(run)))
    try:
        reply = orca.call("orchestration", "run-show", "--id", run, "--full")
        details = _mapping(reply.get("run")) or reply
        if details.get("id", details.get("runId")) == run:
            run_metadata.update(_run_metadata(details))
    except OrcaError:
        # Older runtimes may still expose the tasks and workers of this Run.
        pass
    fallback.update(
        status="live",
        reason=None,
        source="orca",
        run=run,
        run_metadata=run_metadata,
        coordinator_bound=run == current,
        tasks=tasks,
        workers=workers,
        operations=operations,
    )


def native_worktree_summary(
    project: Path, worktrees: list[dict[str, Any]], orchestration: dict[str, Any]
) -> dict[str, Any] | None:
    from .dashboard import _rows
    from .orca import Orca
    from .orchestration import ORCA_RECORD, Orchestration, worker_provenance
    from .worktree_policy import project_summary

    try:
        record = read_record(project, ORCA_RECORD) or {}
        workers = list(orchestration["workers"])
        visible = {worker.get("dispatchId") for worker in workers}
        outstanding = [
            operation
            for operation in _rows(record.get("operations"))
            if operation.get("dispatch")
            and operation.get("dispatch") not in visible
            and operation.get("status") not in {"released", "rejected"}
        ]
        if outstanding:
            paths = {row["path"] for row in worktrees if row.get("state") == "present"}
            for index, operation in enumerate(outstanding):
                status = "unknown"
                if index < 4:
                    try:
                        reply = Orca(project, timeout=1).worker(operation["dispatch"])
                        workspace = operation.get("workspace")
                        if (
                            isinstance(workspace, str)
                            and workspace.split("::", 1)[-1] in paths
                            and worker_provenance(
                                reply, operation["run"], operation, managed_run=True
                            )["provenance"]
                            == "managed"
                        ):
                            status = Orchestration.worker_summary(reply)["status"]
                    except (HarnessError, OSError):
                        pass
                workers.append({"status": status})
        worktree_summary = project_summary(worktrees, workers, record)
    except (HarnessError, OSError):
        worktree_summary = None
    return worktree_summary


def observe_orchestration(
    project: Path,
    worktrees: list[dict[str, Any]],
    result: dict[str, Any],
    now: datetime,
    scope: Scope | None,
) -> None:
    from .dashboard import _mapping, _operation_metadata, _rows, _run_metadata
    from .orca import OrcaError
    from .orchestration import ORCA_RECORD

    if scope:
        if scope.kind == "run":
            result["run"] = scope.name
        elif result["run"] is None:
            result.update(status="no_project_run")
            return
    try:
        record = read_record(project, ORCA_RECORD) or {}
    except (HarnessError, OSError):
        result["reason"] = "local_orchestration_unavailable"
        return
    runs = _mapping(record.get("runs"))
    # Prefer the checkpoint reference. Without one, use the latest local registration.
    run = result["run"]
    if run is None and runs:
        run = max(runs, key=lambda key: str(_mapping(runs[key]).get("created_at", "")))
        result.update(
            run=run, run_metadata=_run_metadata(_mapping(runs[run])), source="local"
        )
    if run in runs:
        operations = [
            _operation_metadata(row, now)
            for row in _rows(record.get("operations"))
            if row.get("run") == run
        ]
        if operations:
            result["operations"] = operations
    try:
        _live_orchestration(
            project, worktrees, record, result, now, scoped=scope is not None
        )
    except OrcaError as error:
        result["reason"] = error.code
    except (HarnessError, OSError, UnicodeError):
        result["reason"] = "project_worktree_unavailable"


def add_orca_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "orca", help="opera Runs e workers autorizados no Orca"
    )
    actions = parser.add_subparsers(dest="orca_action", required=True)
    for name in ("probe", "discover", "status", "messages", "limits", "worktree-audit"):
        action = actions.add_parser(name)
        if name in {"status", "messages"}:
            action.add_argument("--run")
    run = actions.add_parser("run-create")
    run.add_argument("--objective", required=True)
    tree = actions.add_parser("worktree-create")
    tree.add_argument("--name", required=True)
    tree.add_argument("--base", required=True)
    tree.add_argument("--role", default="work")
    archive = actions.add_parser("worktree-archive")
    archive.add_argument("--worktree", required=True)
    archive.add_argument("--preserve-ref")
    archive_mode = archive.add_mutually_exclusive_group()
    archive_mode.add_argument("--apply", action="store_true")
    archive_mode.add_argument("--dry-run", action="store_true")
    catalog = actions.add_parser("catalog")
    catalog.add_argument("agent", choices=("codex", "claude", "opencode"))
    catalog.add_argument("--worktree")
    for name in ("plan", "delegate"):
        launch = actions.add_parser(name)
        launch.add_argument("--spec", required=True, type=Path)
        launch.add_argument("--strategy", choices=STRATEGIES, default="auto")
        launch.add_argument("--run")
        launch.add_argument("--worktree")
    for name in ("worker", "read", "send", "release"):
        worker = actions.add_parser(name)
        worker.add_argument("--dispatch", required=True)
        if name == "send":
            worker.add_argument("--subject", required=True)
            worker.add_argument("--message", required=True)
        if name == "release":
            worker.add_argument("--evidence")
            worker.add_argument("--dry-run", action="store_true")
            worker.add_argument("--review-released", action="store_true")
            worker.add_argument("--gate", choices=(*GATE_NAMES, "all"))
    for action in actions.choices.values():
        action.add_argument("--json", action="store_true")


def _orca_run_scope(args: argparse.Namespace, root: Path) -> Scope | None:
    from .orca import Orca, OrcaError

    if explicit := getattr(args, "run", None):
        return Scope("run", explicit)
    if args.orca_action not in {"plan", "delegate", "release", "send"}:
        return None
    registry = read_record(root, "orca.json") or {}
    runs = registry.get("runs", {})
    if not runs:
        return None
    if dispatch := getattr(args, "dispatch", None):
        rows = registry.get("operations", {}).values()
        match = {row.get("run") for row in rows if row.get("dispatch") == dispatch}
        selected = next(iter(match)) if len(match) == 1 else None
    else:
        try:
            selected = Orca(root).current_run()
        except OrcaError:
            return None
    return (
        Scope("run", selected)
        if isinstance(selected, str) and selected in runs
        else None
    )


def run_compatibility(
    args: argparse.Namespace,
    root: Path,
    config: Config,
    scope: Scope | None,
    output: Callable[[object], None],
) -> int:
    from .session import authority

    managed_writes = args.orca_action in {
        "run-create",
        "worktree-create",
        "delegate",
    } or (args.orca_action == "worktree-archive" and args.apply)
    if managed_writes and (
        authority(root)["role"] != "coordinator"
        or legacy_authority(root, live=True) is not None
    ):
        raise HarnessError(
            "O worker deve entregar pelo Dispatch. Só o coordenador pode recrutar."
        )
    if scope is None and args.orca_action in {
        "worktree-create",
        "delegate",
        "plan",
    }:
        from .missions import selected_activity

        selected, choices, activity = selected_activity(root, config, None)
        active = [row for row in choices if row.get("status") == "active"]
        if len(active) > 1:
            raise HarnessError("Selecione a demanda antes de posicionar o worker.")
        if activity and activity.get("status") == "active":
            scope = selected
    if hasattr(args, "run") and scope is not None and scope.kind == "run":
        if args.run is not None and args.run != scope.name:
            raise HarnessError("O Run do Orca diverge do escopo de workflow.")
        args.run = scope.name
    run_scope = _orca_run_scope(args, root)
    effective_scope = scope or run_scope
    workflow = mode_view(root, config.project, config.mode, effective_scope)
    args.orca_run_scope = None
    if scope is not None and scope.kind == "mission" and run_scope is not None:
        run_mode = mode_view(root, config.project, config.mode, run_scope)
        if run_mode["source"] == "scoped":
            args.orca_run_scope = run_scope
            if MODES.index(run_mode["effective"]) > MODES.index(workflow["effective"]):
                raise HarnessError(
                    "O Run exige um workflow mais rigoroso. Reclassifique a missão."
                )
    if scope is None and workflow["source"] == "scoped":
        scope = effective_scope
    if scope is not None and scope.kind == "run" and args.orca_action == "run-create":
        raise HarnessError("Selecione o identificador do novo Run depois de criá-lo.")
    args.workflow_scope = scope
    args.effective_mode = workflow["effective"]
    return run_orca(args, root, config, output)


def run_orca(
    args: argparse.Namespace,
    project: Path,
    config: Config,
    output: Callable[[object], None],
) -> int:
    from .admission import Admission, load_policy, resource_snapshot
    from .orca import MODEL_SELECTION, Orca, OrcaError, list_field
    from .orchestration import Orchestration, worker_provenance
    from .routing import Model, provider_catalog, resolve_route
    from .routing_catalog import CatalogUnavailable

    action = args.orca_action
    scope = getattr(args, "workflow_scope", None)
    run_scope = getattr(args, "orca_run_scope", None)
    workflow: dict[str, object] = {}
    if action in {"plan", "delegate"}:
        brief = read_brief(args.spec)
        effective_mode = getattr(args, "effective_mode", None) or config.mode
        if scope is not None:
            minimum = _minimum(
                {
                    "risk": brief.risk,
                    "complexity": brief.complexity,
                    "dependencies": bool(brief.depends_on),
                }
            )
            if MODES.index(effective_mode) < minimum:
                signal = " --dependencies" if brief.depends_on else ""
                raise HarnessError(
                    f"O brief exige {MODES[minimum]}. Use harness mode set auto "
                    f"--{scope.kind} {scope.name} --complexity {brief.complexity} "
                    f"--risk {brief.risk}{signal}."
                )
            workflow["workflow"] = {
                "scope": scope.metadata(),
                "effective": effective_mode,
            }
        strategy = choose_strategy(brief, args.strategy, effective_mode)
        if strategy != "external":
            output({**handoff(brief, strategy), **workflow})
            return 0
    policy = load_policy(project)
    admission = Admission(project, policy)
    if action == "limits":
        output(
            {
                "policy": asdict(policy),
                "resources": resource_snapshot(project),
                "managed_workers": admission.active_workers(),
                "outside_harness_accounted_for": False,
            }
        )
        return 0
    try:
        orca = Orca(project)
        service = Orchestration(project, orca)
        if action == "probe":
            result = orca.probe().json()
            output(result)
            return int(not result["ready"])
        if action == "discover":
            output(service.discovery())
        elif action == "run-create":
            with coordinator_guard(
                project, config.project, scope=scope, run_scope=run_scope
            ):
                output(service.create_run(text(args.objective, "objective")))
        elif action == "worktree-create":
            with coordinator_guard(
                project, config.project, scope=scope, run_scope=run_scope
            ):
                output(
                    service.create_worktree(
                        args.name,
                        args.base,
                        scope=scope.metadata() if scope else None,
                        project_name=config.project,
                        role=text(args.role, "papel"),
                    )
                )
        elif action == "worktree-audit":
            output(service.audit_worktrees())
        elif action == "worktree-archive":
            if args.apply:
                with coordinator_guard(
                    project, config.project, scope=scope, run_scope=run_scope
                ):
                    output(
                        service.archive_worktree(
                            args.worktree, preserve_ref=args.preserve_ref, apply=True
                        )
                    )
            else:
                output(
                    service.archive_worktree(
                        args.worktree, preserve_ref=args.preserve_ref, apply=False
                    )
                )
        elif action == "status":
            output(service.snapshot(args.run))
        elif action == "catalog":
            tree = service.project_worktree(args.worktree)
            path = Path(tree["path"])
            if args.agent not in orca.installed_agents(f"path:{path}"):
                raise HarnessError("O agente não está instalado no host de execução.")
            output(
                {
                    "agent": args.agent,
                    "models": [
                        {"model": model.model, "efforts": sorted(model.efforts)}
                        for model in provider_catalog(path, args.agent)
                    ],
                }
            )
        elif action in {"plan", "delegate"}:
            runtime = orca.probe()
            runtime.require()
            tree = service.project_worktree(args.worktree)
            path = Path(tree["path"])
            catalogs: dict[tuple[Path, str], list[Model]] = {}

            def catalog_at(location: Path, agent: str) -> list[Model]:
                key = (location.resolve(), agent)
                if key not in catalogs:
                    if MODEL_SELECTION not in runtime.capabilities:
                        raise CatalogUnavailable(
                            "runtime Orca sem seleção explícita de modelo"
                        )
                    if args.worktree is None:
                        raise CatalogUnavailable(
                            "modelo explícito exige worktree existente no Orca"
                        )
                    models = provider_catalog(key[0], agent)
                    catalogs[key] = (
                        [Model(item.model, frozenset()) for item in models]
                        if agent == "opencode"
                        else models
                    )
                return catalogs[key]

            route = resolve_route(
                project,
                role=brief.role,
                complexity=brief.complexity,
                risk=brief.risk,
                available_agents=orca.installed_agents(f"path:{path}"),
                catalog=lambda agent: catalog_at(path, agent),
                unavailable={
                    entry["agent"]: f"backoff até {entry['retry_at']}"
                    for entry in provider_limits(project)
                    if entry["blocked"]
                },
            )
            if action == "plan":
                output(
                    {
                        **handoff(brief, "external"),
                        "execution": "orca_worker",
                        "route": asdict(route),
                        **workflow,
                    }
                )
                return 0

            def verify(
                agent: str, model: str | None, effort: str | None, location: Path
            ) -> None:
                if model is None:
                    return
                if not any(
                    item.model == model and (effort is None or effort in item.efforts)
                    for item in catalog_at(location, agent)
                ):
                    raise HarnessError(
                        "O seletor deixou de estar disponível no contexto de execução."
                    )

            with coordinator_guard(
                project, config.project, scope=scope, run_scope=run_scope
            ):
                if any(
                    entry["agent"] == route.agent and entry["blocked"]
                    for entry in provider_limits(project)
                ):
                    raise HarnessError(
                        "O provedor entrou em backoff. Consulte a política antes de delegar."
                    )
                result = service.start(
                    brief,
                    agent=route.agent,
                    model=route.model,
                    effort=route.effort,
                    run=args.run,
                    selector=args.worktree,
                    capacity=admission,
                    timeout=policy.worker_timeout_seconds,
                    max_attempts=policy.max_attempts,
                    validate_route=verify,
                    mission_scope=scope.metadata() if scope is not None else None,
                    project_name=config.project,
                )
            output({**result, "route": asdict(route), **workflow})
            return int(result["status"] != "assigned")
        elif action == "messages":
            run = service.authorized_run(args.run)
            result = orca.call(
                "orchestration",
                "inbox",
                "--run",
                run,
                "--terminal",
                f"run:{run}",
                "--limit",
                "50",
            )
            output(
                {
                    "run": run,
                    "messages": [
                        {
                            key: message.get(key)
                            for key in ("id", "type", "from", "subject")
                        }
                        for message in list_field(result, "messages")
                    ],
                }
            )
        elif action == "worker":
            entry, worker = service.scoped_worker(args.dispatch)
            output(
                {
                    "registration": entry,
                    "runtime": {
                        **service.worker_summary(worker),
                        **worker_provenance(
                            worker, entry["run"], entry, managed_run=True
                        ),
                    },
                }
            )
        elif action == "read":
            output(service.read_results(args.dispatch))
        elif action == "send":
            with coordinator_guard(
                project,
                config.project,
                scope=scope,
                run_scope=run_scope,
                reconcile=False,
            ):
                output(
                    service.send(
                        args.dispatch,
                        text(args.subject, "subject"),
                        text(args.message, "message"),
                    )
                )
        else:
            verify_receipt: Callable[[Path, str], str] | None = None
            if args.gate is not None:
                from .validation import recent_receipts

                def checked_gate(path: Path, head: str) -> str:
                    config_at_worker = read_config(path, version("engineering-harness"))
                    receipt = recent_receipts(path, config_at_worker).get(args.gate, {})
                    receipt_id = receipt.get("receipt_id")
                    if (
                        receipt.get("validity") != "current"
                        or receipt.get("status") != "passed"
                        or receipt.get("commit") != head
                        or not isinstance(receipt_id, str)
                    ):
                        raise HarnessError(
                            "O gate informado exige recibo aprovado e atual no worktree do worker."
                        )
                    return receipt_id

                verify_receipt = checked_gate
            if args.dry_run:
                try:
                    require_local_owner(read_record(project, recovery_record(scope)))
                    if run_scope is not None:
                        require_local_owner(
                            read_record(project, recovery_record(run_scope))
                        )
                except HarnessError as error:
                    output(
                        {
                            "dispatch": args.dispatch,
                            "ready": False,
                            "reason": str(error),
                        }
                    )
                    return 1
                plan = service.inspect_release(
                    args.dispatch,
                    review_released=args.review_released,
                    verify_gate=verify_receipt,
                )
                output(plan)
                return int(not plan["ready"])
            if args.evidence is None:
                raise HarnessError(
                    "Informe --evidence para liberar ou revisar o worker."
                )
            with coordinator_guard(
                project,
                config.project,
                scope=scope,
                run_scope=run_scope,
                reconcile=False,
            ):
                output(
                    service.release(
                        args.dispatch,
                        label(args.evidence, "evidence"),
                        admission,
                        review_released=args.review_released,
                        verify_gate=verify_receipt,
                    )
                )
    except OrcaError as error:
        if action in {"probe", "discover"}:
            output({"ready": False, "reason": error.code})
            return 1
        raise
    return 0
