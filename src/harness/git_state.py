"""Git evidence collected only from registered worktrees of the selected repository."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .metadata import SENSITIVE_TEXT
from .project import HarnessError, common_dir, git, project_root


def _changed_paths(raw: str) -> list[dict[str, str]]:
    entries = iter(raw.split("\0"))
    changes = []
    for entry in entries:
        if not entry:
            continue
        status, path = entry[:2], entry[3:]
        change = {
            "status": status,
            "path": "<redacted>" if SENSITIVE_TEXT.search(path) else path,
        }
        if any(flag in status for flag in "RC"):
            original = next(entries, "")
            change["previous_path"] = (
                "<redacted>" if SENSITIVE_TEXT.search(original) else original
            )
        changes.append(change)
    return changes


def worktree_inventory(
    project: Path, *, include_changes: bool = False
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for field in git(project, "worktree", "list", "--porcelain", "-z").split("\0"):
        if not field:
            if current:
                records.append(current)
                current = {}
            continue
        key, _, value = field.partition(" ")
        if key == "worktree":
            current = {
                "worktree": value,
                "commit": None,
                "branch": None,
                "locked": False,
                "prunable": False,
                "detached": False,
                "bare": False,
            }
        elif current and key == "HEAD" and value.strip("0"):
            current["commit"] = value
        elif current and key == "branch":
            current["branch"] = value.removeprefix("refs/heads/")
        elif current and key in {"locked", "prunable", "detached", "bare"}:
            current[key] = True
    if current:
        records.append(current)
    directory = common_dir(project)
    baseline = git(project, "rev-parse", "--verify", "HEAD", allow_failure=True)
    for entry in records:
        path = Path(entry["worktree"])
        if entry["prunable"] or entry["bare"]:
            entry.update(state="unavailable", dirty=None)
            continue
        try:
            if project_root(path) != path.resolve() or common_dir(path) != directory:
                entry.update(state="foreign", dirty=None)
                continue
            porcelain = git(
                path,
                "-c",
                "core.fsmonitor=false",
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
            )
            ahead = (
                git(path, "rev-list", "--count", f"{baseline}..HEAD")
                if baseline and entry["commit"]
                else None
            )
        except (HarnessError, OSError, UnicodeError):
            entry.update(state="unavailable", dirty=None)
            continue
        entry.update(
            state="present",
            dirty=bool(porcelain),
            unintegrated_commits=int(ahead) if ahead else None,
            status_digest=hashlib.sha256(porcelain.encode()).hexdigest()
            if porcelain
            else None,
        )
        if include_changes:
            entry["changes"] = _changed_paths(porcelain)
    return records
