"""Read project metadata and render reports and explicitly generated notes."""

from __future__ import annotations

import fcntl
import hashlib
import html
import json
import math
import os
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .admission import Admission, load_policy, resource_snapshot
from .config import Config
from .files import create_file, destination, directory_fd, existing, read_file
from .git_state import worktree_inventory
from .local_state import read_record
from .metadata import SENSITIVE_TEXT
from .modes import Scope, mode_view
from .orca import SAFE_CODE, Orca, OrcaError, string_field
from .orchestration import (
    ORCA_RECORD,
    Orchestration,
    task_review_states,
    worker_provenance,
)
from .project import HarnessError, common_dir, project_root
from .update import replace_file_verified
from .validation import recent_receipts

RECENT_EVENTS = 50
NOTE_MARKER = b"<!-- engineering-harness:generated:v1:"
GATE_FIELDS = "gate status required duration_seconds exit_code reason evidence"
TASK_FIELDS = "id taskId task title status state dispatch dispatchId workspace createdAt updatedAt acceptance"
WORKER_FIELDS = (
    "id dispatchId taskId runId workspace liveness terminalState status state "
    "agent model model_source process_id processId terminal createdAt startedAt "
    "completedAt updatedAt lastActivityAt autoReleaseAt waitingOnHuman "
    "provenance review_status recommendation activity"
)
OPERATION_FIELDS = (
    "operation run task task_key dispatch status reason request_id workspace terminal "
    "base_commit integration_ref runtime_state started_at attempted_at released_at "
    "release_reason release_request_id process_id write review_status release_origin"
)


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _rows(value: object) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        value = list(value.values())
    return (
        [row for row in value if isinstance(row, dict)]
        if isinstance(value, list)
        else []
    )


def _scalar(value: object) -> bool:
    return (
        value is None
        or isinstance(value, (bool, int))
        or isinstance(value, str)
        and SENSITIVE_TEXT.search(value) is None
        or isinstance(value, float)
        and math.isfinite(value)
    )


def _pick(row: Mapping[str, object], fields: str) -> dict[str, Any]:
    """Copy named metadata only, with scalar values or lists of scalars."""
    selected: dict[str, Any] = {}
    for key in fields.split():
        if key not in row:
            continue
        value = row[key]
        if _scalar(value):
            selected[key] = value
        elif isinstance(value, list):
            selected[key] = [item for item in value if _scalar(item)]
    return selected


def _structured_list(value: object, fields: str) -> list[Any]:
    if not isinstance(value, list):
        return []
    return [
        _pick(item, fields) if isinstance(item, dict) else item
        for item in value
        if isinstance(item, (str, dict))
    ]


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value)
        return date.astimezone(UTC) if date.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _duration(start: object, end: datetime | None) -> float | None:
    date = _timestamp(start)
    return (end - date).total_seconds() if date and end and end >= date else None


def _operation_metadata(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    result = _pick(row, OPERATION_FIELDS)
    for key in ("requested", "effective"):
        if isinstance(row.get(key), dict):
            result[key] = _pick(row[key], "agent model effort")
    review = _mapping(row.get("review"))
    if review:
        result["review"] = _pick(
            review, "head worktree integrated reviewed_at evidence"
        )
        if isinstance(review.get("observed_model"), dict):
            result["review"]["observed_model"] = _pick(
                review["observed_model"], "agent model source"
            )
    end = _timestamp(row.get("released_at"))
    if row.get("status") not in ("released", "rejected"):
        end = now
    result["duration_seconds"] = _duration(row.get("started_at"), end)
    return result


def _run_id(value: object) -> str | None:
    candidate = _mapping(value).get("id") if isinstance(value, dict) else value
    return (
        candidate
        if isinstance(candidate, str) and SAFE_CODE.fullmatch(candidate)
        else None
    )


def _run_metadata(row: dict[str, Any]) -> dict[str, Any]:
    return _pick(
        row,
        "id runId status state coordinator_handle created_at updated_at createdAt updatedAt",
    )


def _worker_metadata(row: dict[str, Any]) -> dict[str, Any]:
    result = _pick(row, WORKER_FIELDS)
    if isinstance(row.get("workspace"), dict):
        result["workspace"] = _pick(row["workspace"], "id worktreeId path branch")
    return result


def _checkpoint(
    checkpoint: dict[str, object] | None,
    project: str,
    now: datetime,
) -> dict[str, Any] | None:
    if checkpoint is None or checkpoint.get("project") != project:
        return None
    result = _pick(
        checkpoint,
        "schema revision project saved_at mission next_action coordinator "
        "evidence blockers worktree branch commit dirty",
    )
    for key in ("requirements", "decisions"):
        if key in checkpoint:
            result[key] = _structured_list(
                checkpoint[key],
                "id title summary description status decision reason evidence path",
            )
    if "git_worktrees" in checkpoint:
        result["git_worktrees"] = [
            _pick(
                tree,
                "path worktree branch commit head dirty detached bare locked prunable state status_digest unintegrated_commits",
            )
            for tree in _rows(checkpoint["git_worktrees"])
        ]
    if "quality_gates" in checkpoint:
        gate_snapshot = checkpoint["quality_gates"]
        gate_rows = (
            gate_snapshot.get("gates")
            if isinstance(gate_snapshot, dict)
            else gate_snapshot
        )
        result["quality_gates"] = [
            {**_pick(gate, GATE_FIELDS + " timestamp source"), "validity": "historical"}
            for gate in _rows(gate_rows)
        ]
    if isinstance(checkpoint.get("workflow"), dict):
        result["workflow"] = checkpoint["workflow"]
    if isinstance(checkpoint.get("orchestration"), dict):
        saved = _mapping(checkpoint["orchestration"])
        run = saved.get("run")
        result["orchestration"] = {
            "run": _run_id(run),
            "run_metadata": _run_metadata(
                _mapping(run) or _mapping(saved.get("run_metadata"))
            ),
            "tasks": [_pick(task, TASK_FIELDS) for task in _rows(saved.get("tasks"))],
            "workers": [_worker_metadata(row) for row in _rows(saved.get("workers"))],
            "operations": [
                _operation_metadata(row, now) for row in _rows(saved.get("operations"))
            ],
        }
    return result


def _git_worktrees(project: Path) -> list[dict[str, Any]]:
    worktrees = worktree_inventory(project, include_changes=True)
    for tree in worktrees:
        path = tree.pop("worktree")
        tree.update(path=path, current=path == str(project))
        if tree["state"] != "present":
            tree.update(changes=None, diagnostic="git_status_unavailable")
    return worktrees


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


def _orchestration(
    project: Path,
    worktrees: list[dict[str, Any]],
    saved: dict[str, Any],
    now: datetime,
    scope: Scope | None = None,
    *,
    select_run: bool = True,
) -> dict[str, Any]:
    result = {
        "status": "unavailable",
        "reason": None,
        "source": "checkpoint" if saved else None,
        "run": None,
        "run_metadata": {},
        "tasks": [],
        "workers": [],
        "operations": [],
        "coordinator_bound": None,
        **saved,
    }
    if not select_run:
        result.update(status="selection_required", reason="multiple_missions")
        return result
    if scope:
        if scope.kind == "run":
            result["run"] = scope.name
        elif result["run"] is None:
            result.update(status="no_project_run")
            return result
    try:
        record = read_record(project, ORCA_RECORD) or {}
    except (HarnessError, OSError):
        result["reason"] = "local_orchestration_unavailable"
        return result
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
    return result


def _events(
    events: list[dict[str, Any]], project: Path, config_name: str
) -> list[dict[str, Any]]:
    directory = common_dir(project)
    name = directory.parent.name if directory.name == ".git" else directory.stem
    opaque_name = "git-" + hashlib.sha256(os.fsencode(name)).hexdigest()[:24]
    labels = (config_name, name, opaque_name)
    scoped: list[tuple[datetime, dict[str, Any]]] = []
    for event in events:
        date = _timestamp(event.get("timestamp"))
        if event.get("project") not in labels or date is None:
            continue
        row = _pick(event, "id timestamp project kind source")
        raw_fields = {**_mapping(event.get("fields")), **event}
        row["fields"] = _pick(
            raw_fields,
            GATE_FIELDS + " task run dispatch agent model revision process_id",
        )
        if isinstance(raw_fields.get("gates"), list):
            row["fields"]["gates"] = [
                _pick(gate, GATE_FIELDS) for gate in _rows(raw_fields["gates"])
            ]
        scoped.append((date, row))
    return [row for _, row in sorted(scoped, key=lambda item: item[0])]


def _quality_gates(
    project: Path,
    config: Config,
    checkpoint: dict[str, Any],
    events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    gates = {
        name: {
            "gate": name,
            "required": gate.required if gate is not None else False,
            "status": "unobserved" if gate is not None else "not_applicable",
        }
        for name, gate in config.gates.items()
    }
    observations = [
        {"source": "checkpoint", "timestamp": checkpoint.get("saved_at"), **gate}
        for gate in checkpoint.get("quality_gates", [])
    ]
    states = {
        "validation_started": "running",
        "validation_passed": "passed",
        "validation_failed": "failed",
        "validation_finished": "finished",
    }
    for event in events:
        state = states.get(string_field(event.get("kind")) or "")
        if state is None or event.get("source") not in ("harness", "runtime"):
            continue
        fields = event["fields"]
        details = fields.get("gates", [])
        gate_name = fields.get("gate")
        if gate_name and all(row.get("gate") != gate_name for row in details):
            details = [*details, _pick(fields, GATE_FIELDS)]
        observations.extend(
            {
                "timestamp": event["timestamp"],
                "source": event.get("source"),
                "event_id": event.get("id"),
                "status": state,
                **gate,
            }
            for gate in details
        )
    for gate in sorted(
        observations,
        key=lambda row: (
            _timestamp(row.get("timestamp")) or datetime.min.replace(tzinfo=UTC)
        ),
    ):
        name = string_field(gate.get("gate"))
        if name is not None and (name == "all" or name in config.gates):
            previous = gates.get(name, {})
            if previous.get("status") == "not_applicable":
                continue
            gates[name] = {
                **gate,
                **_pick(previous, "required"),
                "last_status": gate["status"],
                "status": "unverified",
                "validity": "unverified",
                "reason": "no_matching_receipt",
            }
    for name, receipt in recent_receipts(project, config).items():
        if name == "all" or (name in config.gates and config.gates[name] is not None):
            gates[name] = {**_pick(gates.get(name, {}), "required"), **receipt}
    return list(gates.values())


def status_snapshot(
    project: Path,
    config: Config,
    *,
    events: list[dict[str, Any]],
    checkpoint: dict[str, object] | None,
    scope: Scope | None = None,
    select_run: bool = True,
) -> dict[str, Any]:
    project = project_root(project)
    now = datetime.now(UTC)
    saved = _checkpoint(checkpoint, config.project, now)
    recorded = saved or {}
    worktrees = _git_worktrees(project)
    orchestration = _orchestration(
        project,
        worktrees,
        recorded.get("orchestration", {}),
        now,
        scope,
        select_run=select_run,
    )
    workflow = mode_view(project, config.project, config.mode, scope)
    history = _events(events, project, config.project)
    resources = resource_snapshot(project)
    managed_workers: list[dict[str, Any]] = []
    admission: dict[str, Any] = {"outside_harness_accounted_for": False}
    try:
        policy = load_policy(project)
        reservations = Admission(project, policy).active_workers()
        managed_workers = [
            {
                **_pick(entry, "operation worktree reserved_at reserving_pid"),
                "duration_seconds": _duration(entry["reserved_at"], now),
            }
            for entry in reservations
        ]
        admission.update(status="available", policy=asdict(policy))
    except (HarnessError, OSError):
        admission.update(status="unavailable", reason="admission_unavailable")
    run = orchestration["run_metadata"]
    activity = [
        date
        for value in (
            recorded.get("saved_at"),
            run.get("updatedAt"),
            run.get("updated_at"),
            *(row.get("timestamp") for row in history),
            *(row.get("updatedAt") for row in orchestration["tasks"]),
            *(
                row.get("lastActivityAt") or row.get("updatedAt")
                for row in orchestration["workers"]
            ),
        )
        if (date := _timestamp(value)) is not None
    ]
    return {
        "schema": 1,
        "project": config.project,
        "project_root": str(project),
        "generated_at": now.isoformat(),
        "mission": recorded.get("mission"),
        "mode": workflow["effective"],
        "workflow": workflow,
        "coordinator": run.get("coordinator_handle") or recorded.get("coordinator"),
        "blockers": recorded.get("blockers", []),
        "next_action": recorded.get("next_action"),
        "checkpoint": saved,
        "orchestration": orchestration,
        "last_activity_at": max(activity).isoformat() if activity else None,
        "duration_seconds": _duration(
            run.get("created_at") or run.get("createdAt"), now
        ),
        "progress": {
            key: dict(
                Counter(
                    string_field(row.get("status")) or "unknown"
                    for row in orchestration[key]
                )
            )
            for key in ("tasks", "workers", "operations")
        },
        "git_worktrees": worktrees,
        "quality_gates": _quality_gates(project, config, recorded, history),
        "events": history[-RECENT_EVENTS:],
        "managed_workers": managed_workers,
        "resources": resources,
        "admission": admission,
    }


def _markdown_value(value: object) -> str:
    if value is None:
        return "indisponível"
    if isinstance(value, bool):
        return "sim" if value else "não"
    if isinstance(value, float):
        return f"{value:.3f}"
    clean = " ".join(str(value).split())
    clean = "".join(character for character in clean if character.isprintable())
    return re.sub(r"([\\`*_{}\[\]()!|~])", r"\\\1", html.escape(clean, quote=False))


def _markdown_list(value: object, depth: int = 0) -> list[str]:
    indent = "  " * depth
    if isinstance(value, dict) and value:
        lines: list[str] = []
        for key, item in value.items():
            label = _markdown_value(str(key).replace("_", " "))
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{indent}- **{label}**")
                lines.extend(_markdown_list(item, depth + 1))
            else:
                rendered = (
                    "nenhum registro"
                    if item == [] or item == {}
                    else _markdown_value(item)
                )
                lines.append(f"{indent}- **{label}** — {rendered}")
        return lines
    if isinstance(value, list) and value:
        lines = []
        for item in value:
            if isinstance(item, dict) and item:
                first, *rest = _markdown_list(item, depth + 1)
                lines.append(indent + "- " + first[len(indent) + 4 :])
                lines.extend(rest)
            else:
                lines.append(f"{indent}- {_markdown_value(item)}")
        return lines
    return [f"{indent}- Nenhum registro."]


def _section(title: str, value: object) -> str:
    return "\n".join((f"## {title}", "", *_markdown_list(value), ""))


def _mission(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "Projeto": snapshot.get("project"),
        "Missão": snapshot.get("mission"),
        "Modo": snapshot.get("mode"),
        "Coordenador": snapshot.get("coordinator"),
        "Próxima ação": snapshot.get("next_action"),
        "Bloqueios": snapshot.get("blockers", []),
    }


def render_report(snapshot: dict[str, Any], format: str) -> str:
    if format == "json":
        return (
            json.dumps(snapshot, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        )
    if format != "markdown":
        raise HarnessError("Formato de relatório inválido. Use json ou markdown.")
    title = "# Relatório do Engineering Harness"
    return "\n".join(
        (
            title,
            "",
            _section(
                "Missão",
                {**_mission(snapshot), "Gerado em": snapshot.get("generated_at")},
            ),
            _section(
                "Progresso",
                {
                    **snapshot.get("progress", {}),
                    "Duração do Run (s)": snapshot.get("duration_seconds"),
                    "Última atividade conhecida": snapshot.get("last_activity_at"),
                },
            ),
            _section("Orquestração", snapshot.get("orchestration")),
            _section("Git e alterações", snapshot.get("git_worktrees")),
            _section("Quality gates", snapshot.get("quality_gates")),
            _section("Eventos recentes", snapshot.get("events")),
            _section("Workers gerenciados", snapshot.get("managed_workers")),
            _section("Recursos locais", snapshot.get("resources")),
            _section("Admissão", snapshot.get("admission")),
            _section("Limites de provedor", snapshot.get("provider_limits")),
            _section("Último checkpoint", snapshot.get("checkpoint")),
        )
    )


def _generated_note(body: bytes) -> bytes:
    digest = hashlib.sha256(body).hexdigest().encode("ascii")
    return NOTE_MARKER + digest + b" -->\n" + body


def _is_generated_note(contents: bytes) -> bool:
    marker, separator, body = contents.partition(b"\n")
    return bool(
        separator
        and marker.startswith(NOTE_MARKER)
        and contents == _generated_note(body)
    )


def _notes(snapshot: dict[str, Any], reference: str | None) -> dict[str, bytes]:
    if "mission_activity" in snapshot:
        from .terminal_dashboard import operational_notes

        state_link = f"[Estado do projeto]({reference})\n\n" if reference else ""
        return {
            name: _generated_note(
                (f"# {title}\n\n{state_link}" + "\n".join(lines) + "\n").encode()
            )
            for name, (title, lines) in operational_notes(snapshot).items()
        }
    checkpoint = snapshot.get("checkpoint") or {}
    notes = {
        "CURRENT_MISSION.md": ("Missão atual", _mission(snapshot)),
        "CHECKPOINT.md": ("Último checkpoint", checkpoint),
        "DECISIONS.md": ("Decisões registradas", checkpoint.get("decisions", [])),
        "COMMUNICATION_LOG.md": ("Eventos recentes", snapshot.get("events", [])),
    }
    state_link = (
        f"Plano mantido pela equipe em [PROJECT_STATE.md]({reference}).\n\n"
        if reference
        else ""
    )
    return {
        name: _generated_note(
            f"# {title}\n\n{state_link}".encode()
            + ("\n".join(_markdown_list(value)) + "\n").encode(
                "utf-8", "backslashreplace"
            )
        )
        for name, (title, value) in notes.items()
    }


def write_notes(project: Path, snapshot: dict[str, Any], directory: Path) -> list[Path]:
    """Refresh generated notes and preserve manual content at the same paths."""
    root = project_root(project)
    try:
        relative = directory.relative_to(root) if directory.is_absolute() else directory
    except ValueError as error:
        raise HarnessError("Diretório das notas fora do projeto.") from error
    parts = relative.parts
    state_file = root / "PROJECT_STATE.md"
    reference = (
        "../" * len(parts) + state_file.name
        if not state_file.is_symlink() and state_file.is_file()
        else None
    )
    notes = _notes(snapshot, reference)
    paths = {name: destination(str(relative / name)) for name in notes}
    try:
        # File preflight also verifies the directory components without following links.
        for path in paths.values():
            existing(root, path)
        updated = []
        with directory_fd(root, parts, create=True) as parent:
            fcntl.flock(parent, fcntl.LOCK_EX)
            for name, path in paths.items():
                content = notes[name]
                # Limit inspection of existing notes. Oversized files are left untouched.
                try:
                    previous = read_file(root, path, 2 * 1024 * 1024 + 1)
                except FileNotFoundError:
                    if create_file(root, path, content):
                        updated.append(root / path)
                    continue
                if (
                    len(previous) <= 2 * 1024 * 1024
                    and previous != content
                    and _is_generated_note(previous)
                ):
                    original = os.stat(name, dir_fd=parent, follow_symlinks=False)
                    replace_file_verified(
                        root.joinpath(*parts),
                        parent,
                        previous,
                        content,
                        original,
                        target=name,
                    )
                    updated.append(root / path)
        return updated
    except OSError as error:
        raise HarnessError("Não foi possível escrever as notas do projeto.") from error
