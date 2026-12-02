"""Versioned checkpoint storage, preserving the MVP reader and CLI options."""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .config import MODES
from .files import create_file, directory_fd, read_file
from .git_state import worktree_inventory
from .local_state import DIRECTORY as STATE_DIRECTORY
from .local_state import atomic_write
from .metadata import label
from .modes import Scope, selected_decision, validate_decision
from .project import HarnessError, common_dir, git

STATE_FILE = "checkpoint.json"
PREVIOUS_FILE = "checkpoint.previous.json"
MAX_RECORD = 1024 * 1024
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
BASE_FIELDS = {
    "schema",
    "revision",
    "project",
    "saved_at",
    "mission",
    "next_action",
    "coordinator",
    "evidence",
    "blockers",
    "worktree",
    "branch",
    "commit",
    "dirty",
}
EXTRA_FIELDS = {
    "requirements",
    "decisions",
    "git_worktrees",
    "quality_gates",
    "orchestration",
    "imported_from",
}
GIT_FIELDS = {
    "worktree",
    "branch",
    "commit",
    "dirty",
    "locked",
    "prunable",
    "detached",
    "bare",
    "state",
    "status_digest",
    "unintegrated_commits",
}
METADATA_FIELDS = {
    "timestamp",
    "passed",
    "gate",
    "gates",
    "status",
    "required",
    "duration_seconds",
    "exit_code",
    "run",
    "refresh",
    "coordinator_bound",
    "reason",
    "tasks",
    "workers",
    "operations",
    "id",
    "updatedAt",
    "dispatchId",
    "taskId",
    "workspace",
    "liveness",
    "terminalState",
    "agent",
    "model",
    "effort",
    "operation",
    "task",
    "dispatch",
    "task_key",
    "request_id",
    "release_request_id",
    "base_commit",
    "requested",
    "effective",
    "started_at",
    "released_at",
    "sha256",
    "revision",
    "worktree",
    "commit",
    "imported_at",
}


def worktree_state(project: Path) -> dict[str, object]:
    return {
        "worktree": str(project),
        "branch": git(
            project, "symbolic-ref", "--quiet", "--short", "HEAD", allow_failure=True
        )
        or None,
        "commit": git(project, "rev-parse", "--verify", "HEAD", allow_failure=True)
        or None,
        "dirty": bool(git(project, "status", "--porcelain=v1")),
    }


def _list(values: object, field: str) -> list[Any]:
    if not isinstance(values, list) or len(values) > 512:
        raise HarnessError(f"Lista inválida no checkpoint: {field}.")
    return values


def _labels(values: object, field: str) -> list[str]:
    return [label(value, field) for value in _list(values, field)]


def _git_summary(data: dict[str, Any]) -> None:
    if not Path(label(data.get("worktree"), "worktree")).is_absolute():
        raise HarnessError("Caminho Git inválido no checkpoint.")
    if data.get("branch") is not None:
        label(data["branch"], "branch")
    commit = data.get("commit")
    if commit is not None and (
        not isinstance(commit, str) or not OID.fullmatch(commit)
    ):
        raise HarnessError("Commit inválido no checkpoint.")


def _metadata(value: object, depth: int = 0) -> None:
    # Check captured projection metadata without accepting arbitrary nested payloads.
    if depth > 8:
        raise HarnessError("Metadados do checkpoint excedem a profundidade permitida.")
    if value is None or type(value) in (int, bool):
        return
    if isinstance(value, str):
        if value:
            label(value, "metadados")
        return
    if isinstance(value, float) and math.isfinite(value):
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in METADATA_FIELDS:
                raise HarnessError("Campo não autorizado nos metadados do checkpoint.")
            _metadata(item, depth + 1)
        return
    for item in _list(value, "metadados"):
        _metadata(item, depth + 1)


def validate_checkpoint(value: object, project_id: str) -> dict[str, object]:
    if (
        not isinstance(value, dict)
        or type(value.get("schema")) is not int
        or value["schema"] not in (1, 2, 3)
    ):
        raise HarnessError("Esquema de checkpoint inválido ou incompatível.")
    expected = BASE_FIELDS if value["schema"] == 1 else BASE_FIELDS | EXTRA_FIELDS
    if value["schema"] == 3:
        expected = expected | {"workflow"}
    if (
        value.keys() != expected
        or type(value["revision"]) is not int
        or value["revision"] < 1
    ):
        raise HarnessError("Checkpoint incompleto ou inválido.")
    if value["project"] != project_id or type(value["dirty"]) is not bool:
        raise HarnessError("Checkpoint inválido ou de outro projeto.")
    for key in ("mission", "next_action"):
        label(value[key], key)
    if value["coordinator"] is not None:
        label(value["coordinator"], "coordinator")
    try:
        stamp = datetime.fromisoformat(label(value["saved_at"], "saved_at"))
    except ValueError as error:
        raise HarnessError("Data inválida no checkpoint.") from error
    if stamp.utcoffset() is None:
        raise HarnessError("O checkpoint exige data com fuso horário.")
    _git_summary(value)
    for key in ("evidence", "blockers"):
        _labels(value[key], key)
    if value["schema"] in (2, 3):
        for key in ("requirements", "decisions"):
            _labels(value[key], key)
        for tree in _list(value["git_worktrees"], "git_worktrees"):
            if (
                not isinstance(tree, dict)
                or tree.keys() - GIT_FIELDS
                or not {"worktree", "commit", "branch", "dirty", "state"} <= tree.keys()
            ):
                raise HarnessError("Metadados Git inválidos no checkpoint.")
            _git_summary(tree)
            if tree["state"] not in ("present", "foreign", "unavailable") or (
                tree["dirty"] is not None and type(tree["dirty"]) is not bool
            ):
                raise HarnessError("Estado de worktree inválido no checkpoint.")
        for key in ("quality_gates", "orchestration", "imported_from"):
            if value[key] is not None and not isinstance(value[key], dict):
                raise HarnessError(f"Metadados inválidos no checkpoint: {key}.")
            _metadata(value[key])
    if value["schema"] == 3:
        validate_decision(value["workflow"])
    return dict(value)


def _decode(raw: bytes, project_id: str) -> dict[str, object]:
    if len(raw) > MAX_RECORD:
        raise HarnessError("Checkpoint excede o limite do formato local.")
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise HarnessError("Checkpoint contém JSON inválido.") from error
    return validate_checkpoint(record, project_id)


def _name(scope: Scope | None, *, previous: bool = False) -> str:
    if scope is None:
        return PREVIOUS_FILE if previous else STATE_FILE
    suffix = ".previous" if previous else ""
    return f"checkpoint-{scope.key}{suffix}.json"


def _verify_scope(record: dict[str, object], scope: Scope | None) -> None:
    workflow = record.get("workflow")
    if scope is None and workflow is None:
        return
    if (
        not isinstance(workflow, dict)
        or scope is None
        or workflow.get("scope") != scope.metadata()
    ):
        raise HarnessError(
            "Informe o mesmo identificador de missão ou Run do checkpoint."
        )


def read_checkpoint(
    directory: Path,
    project_id: str,
    *,
    previous: bool = False,
    scope: Scope | None = None,
) -> dict[str, object] | None:
    try:
        raw = read_file(
            directory,
            PurePosixPath(STATE_DIRECTORY, _name(scope, previous=previous)),
            MAX_RECORD + 1,
        )
    except FileNotFoundError:
        return None
    record = _decode(raw, project_id)
    _verify_scope(record, scope)
    return record


def discover_checkpoints(directory: Path, project_id: str) -> list[dict[str, object]]:
    """Read current checkpoint headers, including 0.3.0 scoped files without an index."""
    try:
        with directory_fd(directory, (STATE_DIRECTORY,)) as parent:
            names = [
                name
                for name in os.listdir(parent)
                if name == STATE_FILE
                or re.fullmatch(r"checkpoint-[0-9a-f]{64}\.json", name)
            ]
    except FileNotFoundError:
        return []
    if len(names) > 512:
        raise HarnessError(
            "Há checkpoints demais para descoberta automática. Selecione um escopo."
        )
    observed = []
    for name in names:
        try:
            raw = read_file(
                directory, PurePosixPath(STATE_DIRECTORY, name), MAX_RECORD + 1
            )
            record = _decode(raw, project_id)
            workflow = record.get("workflow")
            scope = None
            if isinstance(workflow, dict):
                scope = Scope(workflow["scope"]["kind"], workflow["scope"]["id"])
            if name == _name(scope):
                observed.append(record)
        except (HarnessError, OSError):
            continue
    return sorted(observed, key=lambda row: str(row["saved_at"]), reverse=True)


def encode(record: dict[str, object]) -> bytes:
    data = (
        json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    ).encode()
    if len(data) > MAX_RECORD:
        raise HarnessError("Checkpoint excede o limite do formato local.")
    return data


def _write_checkpoint(
    project: Path,
    project_id: str,
    expected: int | None,
    make: Callable[[dict[str, object] | None], dict[str, object]],
    scope: Scope | None = None,
) -> dict[str, object]:
    directory = common_dir(project)
    with directory_fd(directory, (STATE_DIRECTORY,), create=True) as parent:
        lock = os.open(
            f"{_name(scope)}.lock" if scope else "checkpoint.lock",
            os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR,
            0o600,
            dir_fd=parent,
        )
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = read_checkpoint(directory, project_id, scope=scope)
            revision = previous["revision"] if previous else 0
            assert isinstance(revision, int)
            if expected is not None and expected != revision:
                raise HarnessError(
                    "A revisão do checkpoint mudou. Consulte o estado atual antes de salvar."
                )
            record = validate_checkpoint(
                {**make(previous), "revision": revision + 1}, project_id
            )
            _verify_scope(record, scope)
            if scope is not None and previous is not None:
                before = validate_decision(previous["workflow"])["effective"]
                after = validate_decision(record["workflow"])["effective"]
                if MODES.index(after) < MODES.index(before):
                    raise HarnessError("O novo checkpoint reduziria o rigor do escopo.")
            data = encode(record)
            if previous is not None:
                atomic_write(parent, _name(scope, previous=True), encode(previous))
            atomic_write(parent, _name(scope), data)
            return record
        finally:
            os.close(lock)


def save_checkpoint(
    project: Path,
    project_id: str,
    mission: str,
    next_action: str,
    coordinator: str | None,
    evidence: list[str],
    blockers: list[str],
    expected: int | None,
    *,
    requirements: list[str] | None = None,
    decisions: list[str] | None = None,
    quality_gates: dict[str, object] | None = None,
    orchestration: dict[str, object] | None = None,
    scope: Scope | None = None,
    workflow: dict[str, Any] | None = None,
) -> dict[str, object]:
    def make(previous: dict[str, object] | None) -> dict[str, object]:
        return {
            "schema": 3 if scope else 2,
            "project": project_id,
            "saved_at": datetime.now(UTC).isoformat(),
            "mission": mission,
            "next_action": next_action,
            "coordinator": coordinator,
            "evidence": evidence,
            "blockers": blockers,
            **worktree_state(project),
            "requirements": requirements or [],
            "decisions": decisions or [],
            "git_worktrees": worktree_inventory(project),
            "quality_gates": quality_gates,
            "orchestration": orchestration,
            "imported_from": previous.get("imported_from")
            if previous is not None
            else None,
            **({"workflow": workflow} if scope else {}),
        }

    return _write_checkpoint(project, project_id, expected, make, scope)


def export_checkpoint(
    project: Path, project_id: str, output: Path | None, *, scope: Scope | None = None
) -> dict[str, object]:
    record = read_checkpoint(common_dir(project), project_id, scope=scope)
    if record is None or record["commit"] is None:
        raise HarnessError("A exportação exige checkpoint com commit Git verificável.")
    if (
        scope is not None
        and selected_decision(project, project_id, scope) != record["workflow"]
    ):
        raise HarnessError(
            "O workflow mudou. Salve um novo checkpoint antes de exportar."
        )
    if output is not None and not create_file(
        output.parent.resolve(strict=True), PurePosixPath(output.name), encode(record)
    ):
        raise HarnessError("Já existe um arquivo no destino da exportação.")
    return record


def import_checkpoint(
    project: Path,
    project_id: str,
    source: Path,
    expected: int = 0,
    *,
    scope: Scope | None = None,
) -> dict[str, object]:
    raw = read_file(
        source.parent.resolve(strict=True), PurePosixPath(source.name), MAX_RECORD + 1
    )
    record = _decode(raw, project_id)
    _verify_scope(record, scope)
    commit = record["commit"]
    if (
        not isinstance(commit, str)
        or git(project, "cat-file", "-t", commit, allow_failure=True) != "commit"
    ):
        raise HarnessError(
            "O commit de origem não pertence aos objetos Git disponíveis neste checkout."
        )

    def make(previous: dict[str, object] | None) -> dict[str, object]:
        provenance = {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "revision": record["revision"],
            "worktree": record["worktree"],
            "commit": commit,
            "imported_at": datetime.now(UTC).isoformat(),
        }
        return {
            "requirements": [],
            "decisions": [],
            "git_worktrees": [],
            "quality_gates": None,
            "orchestration": None,
            **record,
            "schema": 3 if scope else 2,
            "imported_from": provenance,
        }

    return _write_checkpoint(project, project_id, expected, make, scope)
