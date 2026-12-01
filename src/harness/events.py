"""Project-local events shared by Git worktrees."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .config import GATE_NAMES
from .files import directory_fd
from .local_state import DIRECTORY, atomic_write
from .project import HarnessError, common_dir

EVENT_FILE = "events.jsonl"
MAX_EVENTS = 2_000
MAX_LOG_BYTES = 2 * 1024 * 1024
MAX_EVENT_BYTES = 8 * 1024
EVENT_KINDS = frozenset(
    {
        "task_created",
        "agent_started",
        "task_dispatched",
        "agent_blocked",
        "task_completed",
        "validation_started",
        "validation_failed",
        "validation_passed",
        "checkpoint_created",
        "worker_released",
        "recovery_started",
        "recovery_completed",
    }
)
EVENT_SOURCES = frozenset({"git", "runtime", "harness", "operator", "agent"})

_IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}")
_MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]*(?:/[a-zA-Z0-9][a-zA-Z0-9_.:-]*)?")
_CODE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_SECRET = re.compile(r"(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|eyJ[^.]+\.)")
_REVISION = re.compile(r"[a-f0-9]{7,64}")
_EVENT_ID = re.compile(r"[a-f0-9]{32}")
_MAX_INTEGER = 2**63 - 1
_METADATA = frozenset({"id", "timestamp", "project", "kind", "source"})
_IDENTIFIERS = frozenset({"task", "agent", "run", "dispatch"})
_CODES = frozenset({"status", "reason"})
_FIELDS = (
    _IDENTIFIERS
    | _CODES
    | {
        "model",
        "gate",
        "duration_seconds",
        "process_id",
        "revision",
        "evidence",
        "gates",
    }
)
_GATE_FIELDS = frozenset(
    {"gate", "status", "duration_seconds", "required", "exit_code"}
)


def _token(value: object, pattern: re.Pattern[str]) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= 128
        and pattern.fullmatch(value) is not None
        and _SECRET.match(value) is None
    )


def _project_label(directory: Path) -> str:
    name = directory.parent.name if directory.name == ".git" else directory.stem
    if _token(name, _IDENTIFIER):
        return name
    return "git-" + hashlib.sha256(os.fsencode(name)).hexdigest()[:24]


def _integer(value: object, minimum: int = 1) -> bool:
    return type(value) is int and minimum <= value <= _MAX_INTEGER


def _duration(value: object) -> bool:
    return _integer(value, 0) or (type(value) is float and 0 <= value <= _MAX_INTEGER)


def _checked(value: object, valid: bool, field: str) -> Any:
    if not valid:
        raise HarnessError(f"Campo de evento inválido: {field}.")
    return value


def _gate_results(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > len(GATE_NAMES):
        raise HarnessError("Resumo de gates do evento inválido.")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in value:
        if not isinstance(row, dict) or row.keys() - _GATE_FIELDS:
            raise HarnessError("Resumo de gates do evento inválido.")
        name, status = row.get("gate"), row.get("status")
        if name not in GATE_NAMES or name in seen or not _token(status, _CODE):
            raise HarnessError("Resumo de gates do evento inválido.")
        seen.add(name)
        summary = {"gate": name, "status": status}
        if "duration_seconds" in row:
            duration = row["duration_seconds"]
            summary["duration_seconds"] = _checked(
                duration, _duration(duration), "duration_seconds"
            )
        if "required" in row:
            required = row["required"]
            summary["required"] = _checked(required, type(required) is bool, "required")
        if "exit_code" in row:
            code = row["exit_code"]
            summary["exit_code"] = _checked(
                code, code is None or _integer(code, -_MAX_INTEGER), "exit_code"
            )
        rows.append(summary)
    return rows


def _normalize(fields: dict[str, Any]) -> dict[str, Any]:
    if fields.keys() - _FIELDS:
        raise HarnessError("Evento contém campos desconhecidos.")
    normalized: dict[str, Any] = {}
    for key, value in fields.items():
        if value is None:
            continue
        if key in _IDENTIFIERS:
            valid = _token(value, _IDENTIFIER)
        elif key in _CODES:
            valid = _token(value, _CODE)
        elif key == "model":
            valid = _token(value, _MODEL) and not any(
                _SECRET.match(part) for part in value.split("/")
            )
        elif key == "gate":
            valid = value in (*GATE_NAMES, "all")
        elif key == "duration_seconds":
            valid = _duration(value)
        elif key == "process_id":
            valid = _integer(value)
        elif key == "revision":
            valid = _integer(value) or _token(value, _REVISION)
        elif key == "evidence":
            if isinstance(value, list) and len(value) <= 8:
                value = list(value)
                valid = all(_token(item, _IDENTIFIER) for item in value)
            else:
                valid = _token(value, _IDENTIFIER)
        else:
            value = _gate_results(value)
            valid = True
        normalized[key] = _checked(value, valid, key)
    return normalized


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("chave repetida")
    return result


def _valid_timestamp(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 32 or not value.endswith("+00:00"):
        return False
    return datetime.fromisoformat(value).isoformat(timespec="microseconds") == value


def _parse_line(line: bytes, number: int) -> dict[str, Any]:
    try:
        if len(line) + 1 > MAX_EVENT_BYTES:
            raise ValueError("limite por evento")
        event = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_keys)
        if (
            not isinstance(event, dict)
            or not _METADATA <= event.keys()
            or not _token(event["id"], _EVENT_ID)
            or not _token(event["project"], _IDENTIFIER)
            or not _valid_timestamp(event["timestamp"])
            or event["kind"] not in EVENT_KINDS
            or event["source"] not in EVENT_SOURCES
        ):
            raise ValueError("metadados inválidos")
        fields = {key: value for key, value in event.items() if key not in _METADATA}
        if _normalize(fields) != fields:
            raise ValueError("campos fora do formato")
    except (TypeError, ValueError, RecursionError):
        raise HarnessError(f"Log de eventos inválido na linha {number}.") from None
    return dict(event)


def _read_snapshot(parent: int) -> list[tuple[bytes, dict[str, Any]]]:
    try:
        fd = os.open(
            EVENT_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise HarnessError("O log de eventos precisa ser um arquivo comum.")
        raw = stream.read(MAX_LOG_BYTES + 1)
    if len(raw) > MAX_LOG_BYTES:
        raise HarnessError("Log de eventos excede o limite de tamanho.")
    # Only newline-terminated records have a complete JSONL boundary.
    lines = raw.split(b"\n")[:-1]
    if len(lines) > MAX_EVENTS:
        raise HarnessError("Log de eventos excede o limite de registros.")
    return [
        (line + b"\n", _parse_line(line, number))
        for number, line in enumerate(lines, 1)
    ]


def emit_event(
    project: Path, kind: str, *, source: str, **fields: object
) -> dict[str, Any]:
    """Validate and publish a single event under the process-shared writer lock."""
    if not isinstance(kind, str) or kind not in EVENT_KINDS:
        raise HarnessError("Tipo de evento desconhecido.")
    if not isinstance(source, str) or source not in EVENT_SOURCES:
        raise HarnessError("Fonte de evento desconhecida.")
    normalized = _normalize(fields)
    directory = common_dir(project)
    try:
        with directory_fd(directory, (DIRECTORY,), create=True) as parent:
            lock = os.open(
                f"{EVENT_FILE}.lock",
                os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CREAT | os.O_RDWR,
                0o600,
                dir_fd=parent,
            )
            try:
                if not stat.S_ISREG(os.fstat(lock).st_mode):
                    raise HarnessError(
                        "O lock de eventos precisa ser um arquivo comum."
                    )
                fcntl.flock(lock, fcntl.LOCK_EX)
                snapshot = _read_snapshot(parent)
                event = {
                    "id": uuid4().hex,
                    "timestamp": datetime.now(UTC).isoformat(timespec="microseconds"),
                    "project": _project_label(directory),
                    "kind": kind,
                    "source": source,
                    **normalized,
                }
                line = (
                    json.dumps(event, separators=(",", ":"), allow_nan=False) + "\n"
                ).encode()
                if len(line) > min(MAX_EVENT_BYTES, MAX_LOG_BYTES):
                    raise HarnessError("Evento excede o limite de tamanho.")
                retained = deque((line for line, _ in snapshot), maxlen=MAX_EVENTS)
                retained.append(line)
                size = sum(map(len, retained))
                while size > MAX_LOG_BYTES:
                    size -= len(retained.popleft())
                atomic_write(parent, EVENT_FILE, b"".join(retained))
            finally:
                os.close(lock)
    except OSError as error:
        raise HarnessError("Não foi possível publicar no log de eventos.") from error
    return event


def read_events(project: Path, limit: int = 200) -> list[dict[str, Any]]:
    """Return the most recent events in publication order, without creating state."""
    if type(limit) is not int or limit < 0:
        raise HarnessError("O limite de eventos deve ser um inteiro não negativo.")
    if not limit:
        return []
    directory = common_dir(project)
    try:
        with directory_fd(directory, (DIRECTORY,)) as parent:
            return [event for _, event in _read_snapshot(parent)[-limit:]]
    except FileNotFoundError:
        return []
    except OSError as error:
        raise HarnessError("Não foi possível ler o log de eventos.") from error
