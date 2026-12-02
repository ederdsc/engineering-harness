"""Project-local receipts for validating the current Git checkout."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import time_ns
from typing import Any
from uuid import uuid4

from .config import Config, read_config
from .files import directory_fd
from .gates import GateResult
from .local_state import edit_record, read_record
from .project import HarnessError, git

MAX_FILES = 25_000
MAX_BYTES = 256 * 1024 * 1024


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _config_digest(config: Config) -> str:
    return _digest(json.dumps(asdict(config), sort_keys=True).encode())


def _worktree(project: Path) -> str:
    directory = Path(git(project, "rev-parse", "--absolute-git-dir")).resolve(
        strict=True
    )
    marker = directory / "gitdir"
    if marker.is_file():
        info = marker.stat()
        generation = f"{info.st_dev}:{info.st_ino}:{info.st_mtime_ns}"
    else:
        info = directory.stat()
        generation = f"{info.st_dev}:{info.st_ino}"
    return _digest(
        b"\x00".join(
            (os.fsencode(directory), os.fsencode(project), generation.encode())
        )
    )


def _head(project: Path) -> str | None:
    head = git(project, "rev-parse", "--verify", "HEAD", allow_failure=True)
    if head:
        return head
    if not git(project, "symbolic-ref", "-q", "HEAD", allow_failure=True):
        raise HarnessError("HEAD do worktree indisponível.")
    return None


def _tree_manifest(project: Path) -> tuple[str, list[str]]:
    index = git(project, "ls-files", "--stage", "-z")
    for row in index.split("\0"):
        if row.startswith("160000 "):
            raise HarnessError("Submódulo requer validação de conteúdo separada.")
    paths = git(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    unique = sorted(set(paths.split("\0")) - {""})
    if len(unique) > MAX_FILES:
        raise HarnessError("Inventário de validação excede o limite.")
    return index, unique


def _content(
    project: Path, name: str, visible: set[str], budget: int
) -> tuple[str, int]:
    relative = Path(name)
    if (
        not relative.parts
        or relative.is_absolute()
        or any(part in {".git", ".."} for part in relative.parts)
    ):
        raise HarnessError("Caminho inválido nos insumos de validação.")
    try:
        with directory_fd(project, relative.parts[:-1]) as parent:
            try:
                item = os.stat(relative.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return "missing", 0
            if stat.S_ISLNK(item.st_mode):
                target = os.readlink(relative.name, dir_fd=parent)
                # The target's bytes are covered only when it is another visible file.
                resolved = (project / relative.parent / target).resolve()
                if (
                    not resolved.is_relative_to(project)
                    or str(resolved.relative_to(project)) not in visible
                ):
                    raise HarnessError("Link aponta para insumo fora do inventário.")
                return "link:" + _digest(os.fsencode(target)), 0
            if not stat.S_ISREG(item.st_mode) or item.st_size > budget:
                raise HarnessError("Insumo de validação fora dos limites.")
            fd = os.open(
                relative.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent,
            )
            with os.fdopen(fd, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(
                    item, opened
                ):
                    raise HarnessError("Insumo mudou durante a coleta.")
                digest = hashlib.sha256()
                size = 0
                while chunk := stream.read(1024 * 1024):
                    size += len(chunk)
                    if size > budget:
                        raise HarnessError("Insumos de validação excedem o limite.")
                    digest.update(chunk)
                finished = os.fstat(stream.fileno())
                if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (
                    finished.st_size,
                    finished.st_mtime_ns,
                    finished.st_ctime_ns,
                ) or not os.path.samestat(
                    finished,
                    os.stat(relative.name, dir_fd=parent, follow_symlinks=False),
                ):
                    raise HarnessError("Insumo mudou durante a coleta.")
                return f"{stat.S_IMODE(opened.st_mode):o}:{digest.hexdigest()}", size
    except FileNotFoundError:
        return "missing", 0


@dataclass(frozen=True)
class Identity:
    project: str
    worktree: str
    commit: str | None
    config: str
    tree: str


def identity(project: Path, config: Config) -> Identity | None:
    try:
        current = read_config(project, config.harness_version)
        if current != config:
            return None
        worktree = _worktree(project)
        head = _head(project)
        index, paths = _tree_manifest(project)
        digest = hashlib.sha256(os.fsencode(index))
        budget = MAX_BYTES
        visible = set(paths)
        for name in paths:
            content, size = _content(project, name, visible, budget)
            budget -= size
            digest.update(
                json.dumps([name, content], ensure_ascii=True).encode() + b"\n"
            )
        if (index, paths) != _tree_manifest(project) or head != _head(project):
            return None
        if current != read_config(project, config.harness_version):
            return None
        return Identity(
            config.project, worktree, head, _config_digest(config), digest.hexdigest()
        )
    except (HarnessError, OSError, UnicodeError, RuntimeError):
        return None


def _filename(project: Path) -> str:
    return f"validation-v1-{_worktree(project)}.json"


class Validation:
    def __init__(self, project: Path, config: Config) -> None:
        self.project = project
        self.config = config
        self.id = uuid4().hex
        self.started = time_ns()
        self.finished: dict[str, dict[str, Any]] = {}
        self.before = identity(project, config)

    def observe(self, result: GateResult) -> None:
        after = identity(self.project, self.config)
        self.finished[result.gate] = self._row(asdict(result), self.before, after)
        self.before = after

    def _row(
        self, result: dict[str, Any], before: Identity | None, after: Identity | None
    ) -> dict[str, Any]:
        return {
            **result,
            "timestamp": datetime.now(UTC).isoformat(),
            "started": self.started,
            "receipt_id": self.id,
            "identity": asdict(after)
            if after is not None and before == after
            else None,
        }

    def save(self, selection: str, exit_code: int) -> None:
        if not self.finished:
            return
        if selection == "all":
            self.finished["all"] = self._row(
                {
                    "gate": "all",
                    "status": "failed" if exit_code else "passed",
                    "exit_code": exit_code,
                },
                self.before,
                self.before,
            )
        with edit_record(self.project, _filename(self.project)) as record:
            rows = record.setdefault("gates", {})
            for name, row in self.finished.items():
                if rows.get(name, {}).get("started", 0) <= self.started:
                    rows[name] = row


def _project_row(row: dict[str, Any], current: dict[str, Any] | None) -> dict[str, Any]:
    result: dict[str, Any] = {
        key: row[key]
        for key in (
            "gate",
            "status",
            "duration_seconds",
            "exit_code",
            "timestamp",
            "receipt_id",
        )
        if key in row
    }
    provenance = row.get("identity")
    validity = (
        "unverified"
        if current is None or not isinstance(provenance, dict)
        else "current"
        if current == provenance
        else "stale"
    )
    if validity != "current" and result.get("status") not in {
        "not_configured",
        "not_applicable",
    }:
        result.update(status=validity, last_status=result.get("status"))
    if isinstance(provenance, dict):
        result["commit"] = provenance.get("commit")
    return {**result, "source": "harness", "validity": validity}


def recent_receipts(project: Path, config: Config) -> dict[str, dict[str, Any]]:
    try:
        rows = (read_record(project, _filename(project)) or {}).get("gates", {})
    except (HarnessError, OSError):
        return {}
    if not isinstance(rows, dict) or not rows:
        return {}
    observed = identity(project, config)
    current = asdict(observed) if observed is not None else None
    receipts = {
        name: _project_row(row, current)
        for name, row in rows.items()
        if isinstance(row, dict) and row.get("gate") == name
    }
    aggregate = receipts.get("all", {})
    if aggregate.get("validity") == "current":
        required = [receipts.get(name, {}) for name in _required(config)]
        verified = [row for row in required if row.get("validity") == "current"]
        if any(row["status"] != "passed" for row in verified):
            aggregate.update(status="failed", exit_code=1)
        elif not required or len(verified) != len(required):
            aggregate.update(
                status="unverified",
                validity="unverified",
                reason="required_gate_without_current_receipt",
            )
        else:
            aggregate.update(status="passed", exit_code=0)
    return receipts


def _required(config: Config) -> set[str]:
    return {
        name
        for name, gate in config.gates.items()
        if gate is not None and gate.required and name not in {"setup", "dev"}
    }


def checkpoint_gates(project: Path, config: Config) -> dict[str, object] | None:
    verified = {
        name: row
        for name, row in recent_receipts(project, config).items()
        if row.get("validity") == "current"
        and name in config.gates
        and config.gates[name] is not None
    }
    required = _required(config)
    if not verified:
        return None
    return {
        "timestamp": max(row["timestamp"] for row in verified.values()),
        "passed": bool(required)
        and required <= verified.keys()
        and all(verified[name]["status"] == "passed" for name in required),
        "gate": "all" if required <= verified.keys() else next(iter(verified)),
        "gates": [
            {
                **{
                    key: row[key]
                    for key in (
                        "gate",
                        "status",
                        "duration_seconds",
                        "exit_code",
                        "timestamp",
                    )
                },
                "required": name in required,
            }
            for name, row in verified.items()
        ],
    }
