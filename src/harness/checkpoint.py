import fcntl
import json
import os
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from uuid import uuid4

from .files import directory_fd, read_file
from .project import HarnessError, common_dir, git

STATE_DIRECTORY = "engineering-harness"
STATE_FILE = "checkpoint.json"
MAX_RECORD = 32 * 1024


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


def read_checkpoint(directory: Path, project_id: str) -> dict[str, object] | None:
    try:
        raw = read_file(
            directory, PurePosixPath(STATE_DIRECTORY, STATE_FILE), MAX_RECORD + 1
        )
    except FileNotFoundError:
        return None
    if len(raw) > MAX_RECORD:
        raise HarnessError("Checkpoint excede o limite do formato local.")
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise HarnessError("Checkpoint local inválido.") from error
    if (
        not isinstance(record, dict)
        or type(record.get("schema")) is not int
        or record["schema"] != 1
        or type(record.get("revision")) is not int
        or record["revision"] < 1
        or record.get("project") != project_id
    ):
        raise HarnessError("Checkpoint local inválido ou de outro projeto.")
    return dict(record)


def save_checkpoint(
    project: Path,
    project_id: str,
    mission: str,
    next_action: str,
    coordinator: str | None,
    evidence: list[str],
    blockers: list[str],
    expected: int | None,
) -> dict[str, object]:
    directory = common_dir(project)
    with directory_fd(directory, (STATE_DIRECTORY,), create=True) as parent:
        lock = os.open(
            "checkpoint.lock",
            os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR,
            0o600,
            dir_fd=parent,
        )
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = read_checkpoint(directory, project_id)
            revision = previous["revision"] if previous is not None else 0
            assert isinstance(revision, int)
            if expected is not None and expected != revision:
                raise HarnessError(
                    "A revisão do checkpoint mudou. Consulte o estado atual antes de salvar."
                )
            record = {
                "schema": 1,
                "revision": revision + 1,
                "project": project_id,
                "saved_at": datetime.now(UTC).isoformat(),
                "mission": mission,
                "next_action": next_action,
                "coordinator": coordinator,
                "evidence": evidence,
                "blockers": blockers,
                **worktree_state(project),
            }
            data = (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode()
            if len(data) > MAX_RECORD:
                raise HarnessError("Checkpoint excede o limite do formato local.")
            scratch = f".checkpoint-{uuid4().hex}.tmp"
            fd = os.open(
                scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent
            )
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(scratch, STATE_FILE, src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
            finally:
                try:
                    os.unlink(scratch, dir_fd=parent)
                except FileNotFoundError:
                    pass
            return record
        finally:
            os.close(lock)
