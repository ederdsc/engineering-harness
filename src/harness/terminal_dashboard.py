"""Projection of Harness status for split terminals and generated notes."""

from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .metadata import SENSITIVE_TEXT

_INTERNAL = re.compile(
    r"(?i)(?<![\w-])(?:"
    r"(?:run|task|term|ctx|dispatch|worker|session)_[a-z0-9_.:-]+|"
    r"local-session:\d+:\d+|"
    r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|[a-f0-9]{32,64}"
    r")(?![\w-])"
)
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_MARKDOWN = re.compile(r"([\\`*_[\]{}()!|~])")
_WORKFLOWS = {"quick": "Quick", "feature": "Feature", "engineering": "Engineering"}
_STATUS = {
    "active": "ativa",
    "recorded": "último registro",
    "planned": "planejada",
    "pending": "pendente",
    "assigned": "atribuída",
    "ready": "pronta",
    "in_progress": "em execução",
    "running": "em execução",
    "waiting": "aguardando",
    "blocked": "bloqueada",
    "reviewing": "em revisão",
    "under_review": "em revisão",
    "completed": "concluída",
    "done": "concluída",
    "finished": "finalizada",
    "passed": "aprovada",
    "succeeded": "concluída",
    "failed": "falhou",
    "interrupted": "interrompida",
    "cancelled": "cancelada",
    "canceled": "cancelada",
    "released": "liberado",
    "idle": "ocioso",
    "unknown": "estado desconhecido",
    "stale": "registro desatualizado",
    "unverified": "sem confirmação",
}
_EVENTS = {
    "mission_created": "Missão registrada",
    "mission_started": "Missão iniciada",
    "mission_updated": "Missão atualizada",
    "mission_completed": "Missão concluída",
    "mission_finished": "Missão finalizada",
    "mission_handoff": "Coordenação transferida",
    "task_created": "Tarefa registrada",
    "task_updated": "Tarefa atualizada",
    "mission_task_updated": "Tarefa atualizada",
    "task_dispatched": "Tarefa delegada",
    "task_completed": "Tarefa concluída",
    "agent_started": "Agente iniciado",
    "agent_blocked": "Agente bloqueado",
    "worker_released": "Especialista liberado",
    "checkpoint_created": "Checkpoint salvo",
    "validation_passed": "Validação passou",
    "validation_failed": "Validação falhou",
    "recovery_started": "Recuperação iniciada",
    "recovery_completed": "Recuperação concluída",
}
_TASK_STRATEGY = {"native": "subagente nativo", "external": "especialista Orca"}
_GATE_STATUS = {
    "passed": "aprovada",
    "failed": "falhou",
    "stale": "desatualizada",
    "unverified": "sem confirmação",
    "unobserved": "sem execução",
    "running": "em execução",
    "error": "erro",
    "blocked": "bloqueada",
}
_GATE_PLURAL = {
    "aprovada": "aprovadas",
    "desatualizada": "desatualizadas",
    "bloqueada": "bloqueadas",
}
_SOURCE = {
    "agent": "declarado",
    "operator": "declarado",
    "declared": "declarado",
    "runtime": "runtime",
}
_CODES = {
    "header": "\x1b[1;36m",
    "good": "\x1b[32m",
    "attention": "\x1b[33m",
    "muted": "\x1b[2m",
}

_Snapshot = Mapping[str, Any]
_Notes = dict[str, tuple[str, tuple[str, ...]]]


@dataclass(frozen=True)
class _Line:
    text: str
    tone: str = ""


@dataclass(frozen=True)
class _Block:
    priority: int
    heading: _Line
    lines: tuple[_Line, ...] = ()
    minimum: int = 0


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _rows(value: object) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [row for row in value.values() if isinstance(row, dict)]
    return (
        [row for row in value if isinstance(row, dict)]
        if isinstance(value, list)
        else []
    )


def _clean(value: object) -> str:
    if not isinstance(value, str):
        return ""
    value = _ANSI.sub("", value)
    value = SENSITIVE_TEXT.sub("…", value)
    value = _INTERNAL.sub("", value)
    visible = "".join(
        " " if char.isspace() else char
        for char in value
        if char.isspace() or not unicodedata.category(char).startswith("C")
    )
    return " ".join(visible.split()).strip(" ·/—:")


def _texts(values: object) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(
        text
        for row in values
        if (
            text := _clean(
                row
                if isinstance(row, str)
                else _mapping(row).get("title") or _mapping(row).get("reason")
            )
        )
    )


def _joined(*values: str) -> str:
    return " · ".join(dict.fromkeys(value for value in values if value))


def _known_status(value: object) -> str:
    return (
        _STATUS.get(value, "estado desconhecido")
        if isinstance(value, str)
        else "estado desconhecido"
    )


def _owner(value: object) -> str:
    if not isinstance(value, dict):
        return _clean(value)
    return _joined(
        _clean(value.get("name") or value.get("label")),
        _clean(value.get("agent") or value.get("provider") or value.get("client")),
        _clean(value.get("model") or value.get("effective_model")),
    )


def _matching_task(local: _Snapshot, runtime: _Snapshot) -> bool:
    ref = runtime.get("id")
    return bool(
        ref and ref in (local.get("runtime_task_id"), local.get("orca_task_id"))
    )


def _task_state(row: _Snapshot, *, observed: bool) -> tuple[str, bool, str]:
    state = row.get("state", row.get("status"))
    complete = state in ("completed", "done", "finished", "succeeded")
    if observed and complete and row.get("acceptance") != "reviewed":
        return "aguarda revisão", False, "attention"
    if state in ("blocked", "failed", "stale", "unknown", "unverified"):
        return _known_status(state), False, "attention"
    return _known_status(state), complete, "good" if complete else ""


def _mission_tasks(
    snapshot: _Snapshot, *, selected: bool
) -> tuple[_Line, tuple[_Line, ...]]:
    if not selected:
        return _Line("Tarefas sem missão selecionada", "muted"), ()
    orca = _mapping(snapshot.get("orchestration"))
    local = _rows(snapshot.get("mission_tasks"))
    runtime = _rows(orca.get("tasks"))
    historical = orca.get("status") != "live"
    linked = {
        index: row
        for index, task in enumerate(local)
        if (row := next((row for row in runtime if _matching_task(task, row)), None))
        is not None
    }
    merged = [(task, linked.get(index)) for index, task in enumerate(local)] + [
        ({}, row) for row in runtime if row not in linked.values()
    ]
    completed = 0
    lines: list[_Line] = []
    for task, observed in merged:
        details = {**(observed or {}), **task}
        subject = _clean(details.get("title")) or "Tarefa sem título"
        resolver = (observed or task) if not historical else task
        inferred = bool(observed and not historical)
        status, complete, tone = _task_state(resolver, observed=inferred)
        if not task and historical:
            status, complete, tone = "último registro", False, "muted"
        elif details.get("stale") is True:
            status, complete, tone = "registro desatualizado", False, "attention"
        completed += int(complete)
        provenance = (
            "runtime"
            if inferred
            else "declarada"
            if task.get("source") in ("agent", "operator", "declared")
            else ""
        )
        mark = "✓" if complete else "!" if tone == "attention" else "·"
        strategy = details.get("strategy")
        lines.append(
            _Line(
                f"{mark} "
                + _joined(
                    status,
                    subject,
                    "" if complete else _clean(details.get("stage")),
                    _owner(details.get("owner") or details.get("responsible")),
                    _TASK_STRATEGY.get(strategy, "")
                    if isinstance(strategy, str)
                    else "",
                    provenance,
                ),
                tone,
            )
        )
    summary = (
        _Line(f"Tarefas  {completed}/{len(lines)} concluídas", "header")
        if lines
        else _Line("Tarefas sem registro", "muted")
    )
    return summary, tuple(lines)


def _workers(snapshot: _Snapshot) -> tuple[_Line, ...]:
    orca = _mapping(snapshot.get("orchestration"))
    runtime = _rows(orca.get("workers"))
    declared = _rows(snapshot.get("mission_workers"))
    recorded = [(worker, True) for worker in runtime] + [
        (worker, False) for worker in declared
    ]
    rows: list[_Line] = []
    seen = set()
    historical = orca.get("status") != "live"
    for worker, native in recorded:
        state = worker.get("status", worker.get("state"))
        key = worker.get("dispatchId") or worker.get("dispatch_id")
        if isinstance(key, str):
            if key in seen:
                continue
            seen.add(key)
        # A released worker belongs to the event history, not the active roster.
        if state == "released":
            continue
        status = _known_status(state)
        activity = worker.get("activity")
        if historical and native:
            status = "último registro"
        signal = (
            (
                "aguarda ação humana"
                if activity == "waiting_operator"
                else "ocioso"
                if activity == "idle"
                else "revisar antes de liberar"
                if worker.get("recommendation") == "inspect_release"
                else ""
            )
            if not historical or not native
            else ""
        )
        rows.append(
            _Line(
                "· "
                + _joined(
                    _owner(worker) or "Especialista sem nome",
                    status,
                    signal,
                )
            )
        )
    return tuple(rows)


def _gate_blocks(snapshot: _Snapshot) -> tuple[_Line, tuple[_Line, ...]]:
    items = [
        row
        for row in _rows(snapshot.get("quality_gates"))
        if row.get("gate") not in ("all", "setup", "dev")
        and row.get("status") not in ("not_applicable", "not_configured")
    ]
    if not items:
        return _Line("Validações sem registro", "muted"), ()
    outcomes: Counter[str] = Counter()
    notes = []
    for gate in items:
        state = gate.get("status")
        validity = gate.get("validity")
        if validity in ("historical", "unverified"):
            state = "unverified"
        elif validity == "stale":
            state = "stale"
        if state in ("passed", "failed") and validity != "current":
            state = "unverified"
        label = (
            _GATE_STATUS.get(state, "sem confirmação")
            if isinstance(state, str)
            else "sem confirmação"
        )
        outcomes[label] += 1
        tone = "good" if label == "aprovada" else "attention"
        notes.append(
            _Line(
                f"{'✓' if label == 'aprovada' else '!'} "
                + _joined(_clean(gate.get("gate")), label),
                tone,
            )
        )
    groups = ", ".join(
        f"{count} {_GATE_PLURAL.get(label, label) if count > 1 else label}"
        for label, count in outcomes.items()
    )
    return _Line(f"Validações  {groups}", "header"), tuple(notes)


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp.astimezone(UTC) if stamp.tzinfo is not None else None


def _clock(value: object) -> str:
    date = _timestamp(value)
    return date.strftime("%H:%M") if date else ""


def _recent_events(snapshot: _Snapshot, *, selected: bool) -> tuple[_Line, ...]:
    scoped = [
        (row, True)
        for row in _rows(
            snapshot.get("operational_events", snapshot.get("mission_events"))
        )
    ]
    orchestration = _mapping(snapshot.get("orchestration"))
    run = orchestration.get("run")
    tasks = {
        ref
        for item in _rows(snapshot.get("mission_tasks"))
        for key in ("id", "runtime_task_id", "orca_task_id")
        if isinstance(ref := item.get(key), str)
    }
    activity = _mapping(snapshot.get("mission_activity"))
    mission = activity.get("id") or _mapping(activity.get("scope")).get("id")
    events = scoped + [(row, False) for row in _rows(snapshot.get("events"))]
    checkpoint = _mapping(snapshot.get("checkpoint"))
    if date := _timestamp(checkpoint.get("saved_at")):
        events.append(
            ({"kind": "checkpoint_created", "timestamp": date.isoformat()}, True)
        )
    ordered = sorted(
        events,
        key=lambda pair: (
            _timestamp(pair[0].get("timestamp")) or datetime.min.replace(tzinfo=UTC)
        ),
        reverse=True,
    )
    rendered: list[_Line] = []
    for event, mission_event in ordered:
        kind = event.get("kind")
        if not isinstance(kind, str) or kind not in _EVENTS:
            continue
        fields = _mapping(event.get("fields")) or event
        label = _EVENTS[kind]
        if (
            selected
            and not mission_event
            and not kind.startswith("validation")
            and not (
                (run and fields.get("run") == run)
                or (isinstance(fields.get("task"), str) and fields["task"] in tasks)
                or (
                    mission
                    and (event.get("mission") or fields.get("mission")) == mission
                )
            )
        ):
            continue
        if kind.startswith("validation") and not mission_event and selected:
            # Gates belong to the worktree unless the projection has a scoped event.
            label += " no projeto"
        detail = _clean(fields.get("title") or event.get("title")) or _clean(
            fields.get("gate")
        )
        if detail == "all":
            detail = ""
        origin = event.get("source")
        source = _SOURCE.get(origin, "") if isinstance(origin, str) else ""
        clock = _clock(event.get("timestamp"))
        line = _joined(label, detail, source)
        rendered_event = _Line(f"{clock + '  ' if clock else '· '}{line}", "muted")
        if rendered_event not in rendered:
            rendered.append(rendered_event)
        if len(rendered) >= 5:
            break
    return tuple(rendered)


def _quantity(value: float) -> str:
    value /= 1024
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return ""


def _resource_alerts(snapshot: _Snapshot) -> tuple[_Line, ...]:
    policy = _mapping(_mapping(snapshot.get("admission")).get("policy"))
    observed = _mapping(snapshot.get("resources"))
    limits = (
        ("Disco", "min_disk_free_bytes", "disk_free_bytes"),
        ("Memória", "min_memory_available_bytes", "memory_available_bytes"),
        ("Swap", "min_swap_free_bytes", "swap_free_bytes"),
    )
    alerts = []
    for name, threshold, key in limits:
        boundary, amount = policy.get(threshold), observed.get(key)
        if not isinstance(boundary, (int, float)) or isinstance(boundary, bool):
            continue
        if not isinstance(amount, (int, float)) or isinstance(amount, bool):
            alerts.append(_Line(f"! {name} sem leitura", "attention"))
        elif amount < boundary:
            alerts.append(
                _Line(
                    f"! {name} abaixo do limite · {_quantity(amount)} livres",
                    "attention",
                )
            )
    limit, load = policy.get("max_load_1m"), observed.get("load_1m")
    if isinstance(limit, (float, int)) and not isinstance(limit, bool):
        if not isinstance(load, (float, int)) or isinstance(load, bool):
            alerts.append(_Line("! Carga sem leitura", "attention"))
        elif load > limit:
            alerts.append(
                _Line(f"! Carga acima do limite · {load:.1f} em 1 min", "attention")
            )
    return tuple(alerts)


def _short_text(value: object) -> str:
    if isinstance(value, dict):
        return _clean(
            value.get("title") or value.get("description") or value.get("label")
        )
    return _clean(value)


def _operational(snapshot: _Snapshot) -> tuple[_Block, ...]:
    activity = _mapping(snapshot.get("mission_activity"))
    active = _rows(snapshot.get("active_missions"))
    title = _clean(activity.get("title") or snapshot.get("mission"))
    ambiguous = snapshot.get("mission_selection") == "ambiguous" or (
        len(active) > 1 and not title
    )
    if ambiguous:
        title = ""
    selected = bool(
        title
        or (
            not ambiguous
            and any(
                (
                    snapshot.get("mission_tasks"),
                    _mapping(snapshot.get("orchestration")).get("run"),
                )
            )
        )
    )
    project = _clean(snapshot.get("project")) or "Projeto"
    mode = activity.get("mode") or snapshot.get("mode")
    workflow = (
        (_WORKFLOWS.get(mode, "") if isinstance(mode, str) else "")
        if not ambiguous
        else ""
    )
    header = _Block(0, _Line(_joined(project, workflow), "header"))
    missions: tuple[_Line, ...] = ()
    if ambiguous:
        state = (
            "ativas"
            if any(row.get("status") == "active" for row in active)
            else "registradas"
        )
        heading = _Line(f"{len(active)} missões {state}", "header")
        missions = tuple(
            _Line(
                "· "
                + _joined(
                    _clean(row.get("title") or row.get("mission"))
                    or "Missão sem título",
                    _WORKFLOWS.get(row_mode, "")
                    if isinstance(row_mode := row.get("mode"), str)
                    else "",
                    _known_status(row.get("status", row.get("state"))),
                )
            )
            for row in active
        )
    else:
        heading = _Line(
            f"Missão  {title}" if title else "Sem missão registrada", "header"
        )
    blocks = [header, _Block(1, heading, missions, minimum=min(len(missions), 2))]
    worktrees = _mapping(snapshot.get("worktree_summary"))
    if worktrees.get("worktrees_active") or worktrees.get("worktrees_archived"):
        blocks.append(
            _Block(
                8,
                _Line(
                    f"Worktrees  {worktrees.get('worktrees_active', 0)} ativas · "
                    f"{worktrees.get('worktrees_archived', 0)} arquivadas",
                    "muted",
                ),
            )
        )
    if ambiguous and any(
        worktrees.get(key)
        for key in ("workers_running", "workers_blocked", "workers_completed")
    ):
        blocks.append(
            _Block(
                8,
                _Line(
                    f"Especialistas  {worktrees.get('workers_running', 0)} em execução · "
                    f"{worktrees.get('workers_blocked', 0)} bloqueados · "
                    f"{worktrees.get('workers_completed', 0)} concluídos",
                    "muted",
                ),
            )
        )
    if selected:
        action = _short_text(
            activity.get("current_activity") or activity.get("activity")
        )
        if not action:
            action = next(
                (
                    _clean(task.get("stage"))
                    for task in _rows(snapshot.get("mission_tasks"))
                    if task.get("state", task.get("status"))
                    in ("running", "in_progress")
                    and _clean(task.get("stage"))
                ),
                "",
            )
        coordinator = _owner(activity.get("coordinator") or snapshot.get("coordinator"))
        if not coordinator and snapshot.get("coordinator"):
            coordinator = "sessão registrada"
        blocks.append(_Block(6, _Line(f"Coordenação  {coordinator or 'sem registro'}")))
        if action:
            blocks.append(_Block(5, _Line("Agora  " + action)))
        elif activity.get("status") or activity.get("state"):
            blocks.append(
                _Block(
                    5,
                    _Line(
                        "Estado  "
                        + _known_status(activity.get("status", activity.get("state"))),
                        "muted",
                    ),
                )
            )
        summary, tasks = _mission_tasks(snapshot, selected=selected)
        # Prefer work and blockers over already completed rows when a pane is short.
        tasks = tuple(sorted(tasks, key=lambda line: line.tone == "good"))
        blocks.append(_Block(4, summary, tasks, minimum=bool(tasks)))
        workers = _workers(snapshot)
        if workers:
            running = worktrees.get("workers_running", 0)
            blocked = worktrees.get("workers_blocked", 0)
            completed = worktrees.get("workers_completed", 0)
            worker_heading = (
                f"Especialistas  {running} em execução · {blocked} bloqueados · {completed} concluídos"
                if worktrees
                else "Especialistas"
            )
            blocks.append(
                _Block(8, _Line(worker_heading, "header"), workers, minimum=1)
            )
        else:
            orca = _mapping(snapshot.get("orchestration"))
            if orca.get("run") and orca.get("status") != "live":
                blocks.append(
                    _Block(8, _Line("Execução externa sem confirmação", "muted"))
                )
    gate_heading, gates = _gate_blocks(snapshot)
    blocks.append(_Block(7, gate_heading, gates))
    events = _recent_events(snapshot, selected=selected)
    if events:
        blocks.append(
            _Block(
                9,
                _Line("Eventos recentes · UTC", "header"),
                events,
                minimum=min(3, len(events)),
            )
        )
    blockers = _texts(activity.get("blockers")) + _texts(snapshot.get("blockers"))
    blockers += (
        tuple(
            text
            for row in _rows(snapshot.get("mission_tasks"))
            for text in _texts(row.get("blockers"))
        )
        if selected
        else ()
    )
    review = _mapping(snapshot.get("review"))
    if selected and (review.get("independent_required") or review.get("evidence")):
        review_state = _clean(review.get("status"))
        label, tone = {
            "verified_evidence": ("Evidência de revisão verificada", "good"),
            "declared": ("Revisão declarada · evidência não verificada", "attention"),
        }.get(review_state, ("Revisão independente pendente", "attention"))
        blocks.append(_Block(5, _Line(label, tone)))
    alerts = _resource_alerts(snapshot)
    if blockers or alerts:
        blocks.append(
            _Block(
                3,
                _Line("Bloqueios", "attention")
                if blockers
                else _Line("Alertas", "attention"),
                tuple(
                    _Line("! " + text, "attention") for text in dict.fromkeys(blockers)
                )
                + alerts,
                minimum=1,
            )
        )
    next_action = _short_text(
        activity.get("next_action")
        or snapshot.get("next_action")
        or worktrees.get("next_action")
    )
    if next_action and selected:
        blocks.append(_Block(2, _Line("Próxima  " + next_action, "header")))
    elif ambiguous:
        blocks.append(
            _Block(2, _Line("Escolha uma missão para ver as tarefas", "muted"))
        )
    return tuple(blocks)


def _cell(char: str) -> int:
    if char == "\ufe0f":
        return 1
    if unicodedata.category(char).startswith("M"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("F", "W") else 1


def _fit(text: str, width: int) -> str:
    if sum(map(_cell, text)) <= width:
        return text
    cursor = 0
    for index, char in enumerate(text):
        cursor += _cell(char)
        if cursor >= width:
            return text[:index].rstrip() + "…"
    return text


def render_operational(
    snapshot: _Snapshot, *, width: int, height: int, color: bool = False
) -> str:
    """Fit observed operational data to the current terminal viewport."""
    if width <= 0 or height <= 0:
        return ""
    blocks = _operational(snapshot)
    used: dict[int, int] = {}
    remaining = height
    ordered = sorted(enumerate(blocks), key=lambda row: row[1].priority)
    for index, block in ordered:
        required = 1 + block.minimum
        if remaining >= required:
            used[index] = required
            remaining -= required
    for index, block in ordered:
        if index not in used or remaining <= 0:
            continue
        extra = min(len(block.lines) + 1 - used[index], remaining)
        used[index] += extra
        remaining -= extra
    rendered = []
    for index, block in enumerate(blocks):
        for line in (block.heading, *block.lines)[: used.get(index, 0)]:
            text = _fit(line.text, width)
            tone = _CODES.get(line.tone, "") if color else ""
            rendered.append(f"{tone}{text}\x1b[0m" if tone else text)
    return "\n".join(rendered)


def _md(line: str) -> str:
    return _MARKDOWN.sub(r"\\\1", html.escape(line, quote=False))


def operational_notes(snapshot: _Snapshot) -> _Notes:
    """Render stable Markdown bodies without access to the filesystem."""
    checkpoint = _mapping(snapshot.get("checkpoint"))
    activity = _mapping(snapshot.get("mission_activity"))
    selected = bool(activity.get("title") or snapshot.get("mission"))
    events = _recent_events(snapshot, selected=selected)
    panel = tuple(
        f"- {_md(line.text)}"
        for block in _operational(snapshot)
        if block.priority != 9
        for line in (block.heading, *block.lines)
    )
    state = [
        _Line(_clean(checkpoint.get("mission"))),
        _Line(_short_text(checkpoint.get("next_action"))),
        _Line(
            f"Salvo em {date:%Y-%m-%d %H:%M} UTC"
            if (date := _timestamp(checkpoint.get("saved_at")))
            else ""
        ),
        *(_Line(text) for text in _texts(checkpoint.get("blockers"))),
    ]
    decisions = tuple(
        _short_text(
            row
            if not isinstance(row, dict)
            else row.get("decision") or row.get("summary") or row.get("title")
        )
        for row in checkpoint.get("decisions", []) or []
    )
    return {
        "CURRENT_MISSION.md": ("Missão atual", panel),
        "CHECKPOINT.md": (
            "Último checkpoint",
            tuple(f"- {_md(line.text)}" for line in state if line.text)
            or ("- Sem checkpoint registrado.",),
        ),
        "DECISIONS.md": (
            "Decisões registradas",
            tuple(f"- {_md(text)}" for text in decisions if text)
            or ("- Sem decisões registradas.",),
        ),
        "COMMUNICATION_LOG.md": (
            "Eventos recentes",
            tuple(f"- {_md(line.text)}" for line in events)
            or ("- Sem eventos relevantes.",),
        ),
    }
