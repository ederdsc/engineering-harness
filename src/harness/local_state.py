"""Atomic project-local records shared by Git worktrees."""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from .files import directory_fd, read_file
from .project import HarnessError, common_dir

DIRECTORY = "engineering-harness"
MAX_STATE = 2 * 1024 * 1024


def read_record(project: Path, filename: str) -> dict[str, Any] | None:
    try:
        raw = read_file(
            common_dir(project), PurePosixPath(DIRECTORY, filename), MAX_STATE + 1
        )
    except FileNotFoundError:
        return None
    if len(raw) > MAX_STATE:
        raise HarnessError("Registro local excede o limite do formato.")
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise HarnessError(f"Registro local inválido: {filename}.") from error
    if (
        not isinstance(record, dict)
        or type(record.get("schema")) is not int
        or record["schema"] != 1
    ):
        raise HarnessError(f"Esquema de registro local incompatível: {filename}.")
    return record


def atomic_write(
    parent: int, filename: str, data: bytes, *, mode: int | None = None
) -> None:
    scratch = f".harness-{uuid4().hex}.tmp"
    fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            if mode is not None:
                os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.replace(scratch, filename, src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)
    finally:
        try:
            os.unlink(scratch, dir_fd=parent)
        except FileNotFoundError:
            pass


@contextmanager
def edit_record(project: Path, filename: str) -> Iterator[dict[str, Any]]:
    with directory_fd(common_dir(project), (DIRECTORY,), create=True) as parent:
        lock = os.open(
            f"{filename}.lock",
            os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR,
            0o600,
            dir_fd=parent,
        )
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            record = read_record(project, filename) or {"schema": 1}
            old = json.dumps(record, sort_keys=True)
            yield record
            new = json.dumps(record, sort_keys=True)
            if new != old:
                data = (new + "\n").encode()
                if len(data) > MAX_STATE:
                    raise HarnessError("Registro local excede o limite do formato.")
                atomic_write(parent, filename, data)
        finally:
            os.close(lock)
