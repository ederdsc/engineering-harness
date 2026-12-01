"""Durable provider backoff. Scheduling and account changes remain explicit."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .local_state import edit_record, read_record
from .metadata import label
from .project import HarnessError

FILENAME = "provider-limits.json"
AGENTS = ("codex", "claude", "opencode")


def parse_timestamp(value: object, field: str) -> datetime:
    try:
        stamp = datetime.fromisoformat(label(value, field, limit=50))
    except ValueError as error:
        raise HarnessError(f"{field} deve seguir ISO 8601 com fuso horário.") from error
    if stamp.utcoffset() is None:
        raise HarnessError(f"{field} deve incluir fuso horário.")
    return stamp.astimezone(UTC)


def record_limit(
    project: Path,
    agent: str,
    *,
    renews_at: str | None,
    task: str | None,
    dispatch: str | None,
    source: str = "operator",
    moment: datetime | None = None,
) -> dict[str, Any]:
    if agent not in AGENTS or source not in {"operator", "runtime"}:
        raise HarnessError("Agente ou origem do limite inválidos.")
    now = moment or datetime.now(UTC)
    renew = parse_timestamp(renews_at, "renovação") if renews_at is not None else None
    task_ref = label(task, "tarefa", limit=128) if task is not None else None
    dispatch_ref = (
        label(dispatch, "dispatch", limit=128) if dispatch is not None else None
    )
    with edit_record(project, FILENAME) as record:
        limits = record.setdefault("limits", {})
        previous = limits.get(agent)
        if (
            previous
            and task_ref == previous["task"]
            and dispatch_ref == previous["dispatch"]
            and dispatch_ref is not None
            and (renew.isoformat() if renew else None) == previous["renews_at"]
        ):
            return dict(previous)
        retries = (
            min(previous["observations"] + 1, 6)
            if previous and now < parse_timestamp(previous["retry_at"], "backoff")
            else 1
        )
        earliest = now + timedelta(minutes=min(60, 5 * 2 ** (retries - 1)))
        if (
            previous
            and (prior := parse_timestamp(previous["retry_at"], "backoff")) > earliest
        ):
            earliest = prior
        limit = {
            "agent": agent,
            "source": source,
            "task": task_ref,
            "dispatch": dispatch_ref,
            "observed_at": now.isoformat(),
            "renews_at": renew.isoformat() if renew else None,
            "retry_at": max(earliest, renew).isoformat()
            if renew
            else earliest.isoformat(),
            "observations": retries,
        }
        limits[agent] = limit
        return limit


def provider_limits(
    project: Path, moment: datetime | None = None
) -> list[dict[str, Any]]:
    payload = read_record(project, FILENAME)
    if not payload:
        return []
    limits = payload.get("limits")
    if not isinstance(limits, dict):
        raise HarnessError("Registro de limites inválido.")
    now = moment or datetime.now(UTC)
    result = []
    for agent, entry in limits.items():
        if (
            agent not in AGENTS
            or not isinstance(entry, dict)
            or entry.get("agent") != agent
        ):
            raise HarnessError("Registro de limites inválido.")
        result.append(
            {
                **entry,
                "blocked": now < parse_timestamp(entry.get("retry_at"), "backoff"),
            }
        )
    return result
