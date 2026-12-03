"""Declared coordinator activity, kept apart from Orca runtime observations."""

from __future__ import annotations

import argparse
import hashlib
import re
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .checkpoint import discover_checkpoints, read_checkpoint
from .config import Config
from .files import destination, read_file
from .local_state import edit_record, read_record
from .metadata import label
from .modes import Scope, mode_view
from .project import HarnessError, common_dir
from .recovery import current_coordinator

STORE = "missions.json"
STATES = ("pending", "running", "blocked", "completed", "cancelled")
STRATEGIES = ("direct", "native", "external")


def _stamp() -> str:
    return datetime.now(UTC).isoformat()


def _checked_rows(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = record.setdefault("missions", {})
    if not isinstance(rows, dict) or not all(
        isinstance(row, dict) for row in rows.values()
    ):
        raise HarnessError("Registro de missões inválido.")
    return rows


def _scope(row: dict[str, Any]) -> Scope | None:
    scope = row.get("scope")
    return Scope(scope["kind"], scope["id"]) if isinstance(scope, dict) else None


def _labels(items: list[str] | None, field: str) -> list[str]:
    if not items:
        return []
    if len(items) > 20:
        raise HarnessError("Limite de referências excedido.")
    return [label(item, field, limit=260) for item in items]


def _event(row: dict[str, Any], kind: str, title: str) -> None:
    history = row.setdefault("history", [])
    history.append(
        {
            "kind": kind,
            "title": title,
            "source": "declared",
            "timestamp": row["updated_at"],
        }
    )
    row["history"] = history[-20:]


def start_mission(
    project: Path,
    config: Config,
    title: str,
    scope: Scope | None,
    *,
    owner: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    next_action: str | None = None,
    reuse: bool = False,
) -> dict[str, Any]:
    title = label(title, "título", limit=180)
    coordinator = current_coordinator()
    with edit_record(project, STORE) as record:
        rows = _checked_rows(record)
        if scope is None:
            stem = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:54]
            suffix = hashlib.sha256(title.casefold().encode()).hexdigest()[:10]
            base = f"{stem or 'missao'}-{suffix}"
            number = 1
            while True:
                scope = Scope("mission", base if number == 1 else f"{base}-{number}")
                existing = rows.get(scope.key)
                if not existing or existing.get("status") == "active":
                    break
                number += 1
        previous = rows.get(scope.key)
        if previous:
            if (
                reuse
                and previous.get("status") == "active"
                and previous.get("title") == title
            ):
                _assert_owner(previous)
                return previous
            raise HarnessError("O escopo já existe. Consulte a missão para retomar.")
        if len(rows) >= 256:
            raise HarnessError("Limite local de missões atingido.")
        row: dict[str, Any] = {
            "id": scope.name,
            "scope": scope.metadata(),
            "project": config.project,
            "title": title,
            "status": "active",
            "current_activity": None,
            "coordinator": {
                "id": coordinator,
                "name": label(owner, "responsável", limit=120)
                if owner
                else provider or "Coordenador",
                "provider": label(provider, "provedor", limit=80) if provider else None,
                "model": label(model, "modelo", limit=100) if model else None,
                "source": "declared",
            },
            "next_action": label(next_action, "próxima ação", limit=260)
            if next_action
            else None,
            "blockers": [],
            "tasks": {},
            "history": [],
            "skills": [],
            "updated_at": _stamp(),
        }
        _event(row, "mission_started", title)
        rows[scope.key] = row
        return row


def _assert_owner(row: dict[str, Any]) -> None:
    if row.get("status") != "active":
        raise HarnessError("A missão já está encerrada.")
    if row.get("coordinator", {}).get("id") != current_coordinator():
        raise HarnessError(
            "Outra sessão coordena esta missão. Reconcilie e registre o handoff."
        )


def _active_row(
    record: dict[str, Any], scope: Scope, project_id: str
) -> dict[str, Any]:
    row = _checked_rows(record).get(scope.key)
    if not row or row.get("project") != project_id or _scope(row) != scope:
        raise HarnessError("Missão ausente do registro deste projeto.")
    _assert_owner(row)
    return row


def handoff_mission(
    project: Path, config: Config, scope: Scope, previous_owner: str
) -> dict[str, Any]:
    with edit_record(project, STORE) as record:
        row = _checked_rows(record).get(scope.key)
        if (
            not row
            or row.get("project") != config.project
            or row.get("status") != "active"
            or row["coordinator"]["id"] != previous_owner
        ):
            raise HarnessError("A coordenação mudou. Confira a missão para recuperar.")
        row["coordinator"].update(id=current_coordinator(), source="reconciled")
        row["updated_at"] = _stamp()
        _event(row, "mission_handoff", row["title"])
        return row


def edit_mission(
    project: Path,
    config: Config,
    scope: Scope,
    *,
    activity: str | None = None,
    next_action: str | None = None,
    blockers: list[str] | None = None,
    skills: list[str] | None = None,
) -> dict[str, Any]:
    with edit_record(project, STORE) as record:
        row = _active_row(record, scope, config.project)
        if activity is not None:
            row["current_activity"] = label(activity, "atividade", limit=180)
        if next_action is not None:
            row["next_action"] = label(next_action, "próxima ação", limit=260)
        if blockers is not None:
            row["blockers"] = _labels(blockers, "bloqueio")
        if skills:
            row["skills"] = list(
                dict.fromkeys([*row["skills"], *_labels(skills, "skill")])
            )[:20]
        row["updated_at"] = _stamp()
        _event(row, "mission_updated", row["current_activity"] or row["title"])
        return row


def edit_task(
    project: Path,
    config: Config,
    scope: Scope,
    task_id: str,
    *,
    title: str | None = None,
    state: str | None = None,
    stage: str | None = None,
    owner: str | None = None,
    dependencies: list[str] | None = None,
    criteria: list[str] | None = None,
    evidence: list[str] | None = None,
    blockers: list[str] | None = None,
    strategy: str | None = None,
    runtime_id: str | None = None,
    reviewer: str | None = None,
    review_evidence: str | None = None,
    review_artifact: str | None = None,
) -> dict[str, Any]:
    Scope("mission", task_id)
    with edit_record(project, STORE) as record:
        row = _active_row(record, scope, config.project)
        tasks = row["tasks"]
        prior = tasks.get(task_id)
        if title is not None and prior:
            raise HarnessError("Tarefa já registrada. Use mission task update.")
        if not prior and (title is None or len(tasks) >= 128):
            raise HarnessError("Tarefa ausente ou limite local de tarefas atingido.")
        task = (
            dict(prior)
            if prior
            else {
                "id": task_id,
                "mission": scope.name,
                "title": label(title, "título da tarefa", limit=180),
                "owner": row["coordinator"]["name"],
                "state": "pending",
                "stage": None,
                "dependencies": [],
                "criteria": [],
                "evidence": [],
                "blockers": [],
                "strategy": "direct",
                "source": "declared",
                "runtime_task_id": None,
            }
        )
        if task["state"] in {"completed", "cancelled"} and state not in (
            None,
            task["state"],
        ):
            raise HarnessError("Registre nova tarefa para reabrir trabalho concluído.")
        if state is not None:
            if state not in STATES:
                raise HarnessError("Estado de tarefa inválido.")
            task["state"] = state
        for field, value in (("stage", stage), ("owner", owner)):
            if value is not None:
                task[field] = label(value, field, limit=160)
        if dependencies is not None:
            if task_id in dependencies or any(dep not in tasks for dep in dependencies):
                raise HarnessError(
                    "Dependências devem identificar outras tarefas registradas na missão."
                )
            task["dependencies"] = list(dict.fromkeys(dependencies))
            pending = list(task["dependencies"])
            seen = set()
            while pending:
                dep = pending.pop()
                if dep == task_id:
                    raise HarnessError("As dependências formariam um ciclo.")
                if dep not in seen:
                    seen.add(dep)
                    pending.extend(tasks[dep]["dependencies"])
        for field, values in (
            ("criteria", criteria),
            ("evidence", evidence),
            ("blockers", blockers),
        ):
            if values is not None:
                task[field] = _labels(values, field)
        if strategy is not None:
            if strategy not in STRATEGIES:
                raise HarnessError("Estratégia de tarefa inválida.")
            task["strategy"] = strategy
        if runtime_id:
            task["runtime_task_id"] = Scope("run", runtime_id).name
        if any(
            value is not None for value in (reviewer, review_evidence, review_artifact)
        ):
            from .validation import identity

            reviewer = label(reviewer, "revisor independente", limit=160)
            review_evidence = label(
                review_evidence or review_artifact, "evidência de revisão"
            )
            if not _separate_reviewer(reviewer, row, task):
                raise HarnessError("A revisão independente exige um revisor distinto.")
            revision = identity(project, config)
            if revision is None or revision.commit is None:
                raise HarnessError("A revisão exige um estado Git verificável.")
            artifact = (
                {
                    "path": review_artifact,
                    "sha256": _review_digest(project, review_artifact),
                }
                if review_artifact is not None
                else None
            )
            task["independent_review"] = {
                "reviewer": reviewer,
                "evidence": review_evidence,
                "identity": asdict(revision),
                "source": "declared",
                **({"artifact": artifact} if artifact else {}),
            }
        if task["state"] == "completed":
            if not task["criteria"] or not task["evidence"] or task["blockers"]:
                raise HarnessError(
                    "Conclusão exige critérios, evidências e ausência de bloqueios."
                )
            if any(tasks[dep]["state"] != "completed" for dep in task["dependencies"]):
                raise HarnessError(
                    "Conclua as dependências antes de encerrar a tarefa."
                )
            _require_external_review(project, config, scope, row, task)
        if task["state"] == "blocked" and not task["blockers"]:
            raise HarnessError("Registre o motivo do bloqueio.")
        row["updated_at"] = task["updated_at"] = _stamp()
        tasks[task_id] = task
        _event(row, "mission_task_updated", f"{task['title']}")
        return task


def _separate_reviewer(
    reviewer: str, mission: dict[str, Any], task: dict[str, Any]
) -> bool:
    return reviewer.strip().casefold() not in {
        str(candidate).strip().casefold()
        for candidate in (
            mission["coordinator"]["id"],
            mission["coordinator"]["name"],
            task["owner"],
        )
    }


def _review_digest(project: Path, reference: object) -> str:
    path = destination(label(reference, "artefato de revisão", limit=260))
    maximum = 256 * 1024
    data = read_file(project, path, maximum + 1)
    if not data.strip() or len(data) > maximum:
        raise HarnessError("O artefato de revisão deve ter conteúdo e até 256 KiB.")
    return hashlib.sha256(data).hexdigest()


def review_classification(
    project: Path, config: Config, mission: dict[str, Any], task: dict[str, Any]
) -> str:
    from .validation import identity

    review = task.get("independent_review")
    if not isinstance(review, dict):
        return "unavailable"
    artifact = review.get("artifact")
    if not isinstance(artifact, dict):
        return "declared"
    reviewer = review.get("reviewer")
    revision = identity(project, config)
    if (
        not isinstance(reviewer, str)
        or not _separate_reviewer(reviewer, mission, task)
        or revision is None
        or review.get("identity") != asdict(revision)
    ):
        return "unavailable"
    try:
        matches = _review_digest(project, artifact.get("path")) == artifact.get(
            "sha256"
        )
    except (HarnessError, OSError):
        matches = False
    return "verified_evidence" if matches else "unavailable"


def _require_external_review(
    project: Path,
    config: Config,
    scope: Scope,
    mission: dict[str, Any],
    task: dict[str, Any],
) -> None:
    if not task["runtime_task_id"]:
        if (
            task["strategy"] == "external"
            and review_classification(project, config, mission, task)
            != "verified_evidence"
        ):
            raise HarnessError(
                "Registre revisão independente com --review-artifact no estado atual."
            )
        return

    from .orchestration import ORCA_RECORD, verified_task_delivery, workers_in

    run: str | None
    if scope.kind == "run":
        run = scope.name
    else:
        saved = read_checkpoint(common_dir(project), config.project, scope=scope) or {}
        runtime = saved.get("orchestration")
        run = runtime.get("run") if isinstance(runtime, dict) else None
    operations = workers_in(read_record(project, ORCA_RECORD) or {})
    if (
        not run
        or not task["runtime_task_id"]
        or not any(
            operation.get("run") == run
            and operation.get("task") == task["runtime_task_id"]
            and operation.get("mission_scope") in (None, scope.metadata())
            and verified_task_delivery(operation)
            for operation in operations.values()
        )
    ):
        raise HarnessError(
            "Vincule a tarefa ao Run e confirme a entrega e a liberação revisada no Orca."
        )


def finish_mission(project: Path, config: Config, scope: Scope) -> dict[str, Any]:
    from .validation import recent_receipts

    with edit_record(project, STORE) as record:
        row = _active_row(record, scope, config.project)
        if (
            row["blockers"]
            or not row["tasks"]
            or any(
                task["state"] not in {"completed", "cancelled"}
                for task in row["tasks"].values()
            )
            or not any(task["state"] == "completed" for task in row["tasks"].values())
        ):
            raise HarnessError(
                "Finalize as tarefas com evidências e reconcilie os bloqueios."
            )
        required = [
            name
            for name, gate in config.gates.items()
            if gate is not None and gate.required and name not in {"setup", "dev"}
        ]
        receipts = recent_receipts(project, config) if required else {}
        if any(
            receipts.get(name, {}).get("validity") != "current"
            or receipts.get(name, {}).get("status") != "passed"
            for name in required
        ):
            raise HarnessError(
                "Execute os gates obrigatórios no estado atual antes de concluir."
            )
        for task in row["tasks"].values():
            if task["state"] == "completed":
                _require_external_review(project, config, scope, row, task)
        if mode_view(project, config.project, config.mode, scope)["facts"].get(
            "independent_review"
        ) and not any(
            review_classification(project, config, row, task) == "verified_evidence"
            for task in row["tasks"].values()
            if task["state"] == "completed"
        ):
            raise HarnessError(
                "A missão exige revisão independente com --review-artifact no estado atual. Registre o bloqueio se não houver revisor."
            )
        row.update(
            status="completed",
            current_activity=None,
            next_action=None,
            updated_at=_stamp(),
        )
        _event(row, "mission_completed", row["title"])
        return row


def _legacy_activity(saved: dict[str, Any], default_mode: str) -> dict[str, Any]:
    workflow = saved.get("workflow")
    scope = workflow["scope"] if isinstance(workflow, dict) else None
    return {
        "id": scope["id"] if scope else None,
        "scope": scope,
        "title": saved["mission"],
        "status": "recorded",
        "mode": workflow["effective"] if isinstance(workflow, dict) else default_mode,
        "next_action": saved["next_action"],
        "blockers": saved["blockers"],
        "updated_at": saved["saved_at"],
        "source": "checkpoint",
    }


def active_missions(project: Path, config: Config) -> list[dict[str, Any]]:
    rows = _checked_rows(read_record(project, STORE) or {})
    active = [
        dict(row)
        for row in rows.values()
        if row.get("project") == config.project and row.get("status") == "active"
    ]
    has_active_mission = bool(active)
    for saved in discover_checkpoints(common_dir(project), config.project):
        entry = _legacy_activity(saved, config.mode)
        scope = _scope(entry)
        if (scope and scope.key in rows) or (not scope and has_active_mission):
            continue
        active.append(entry)
    for row in active:
        scope_arg = _scope(row)
        row["mode"] = mode_view(project, config.project, config.mode, scope_arg)[
            "effective"
        ]
    return sorted(active, key=lambda row: row["updated_at"], reverse=True)


def selected_activity(
    project: Path, config: Config, scope: Scope | None
) -> tuple[Scope | None, list[dict[str, Any]], dict[str, Any] | None]:
    choices = active_missions(project, config)
    if scope is None:
        if len(choices) == 1:
            activity = choices[0]
            return _scope(activity), choices, activity
        if not choices:
            rows = _checked_rows(read_record(project, STORE) or {})
            recent = max(
                (
                    row
                    for row in rows.values()
                    if row.get("project") == config.project
                    and row.get("status") == "completed"
                ),
                key=lambda row: row["updated_at"],
                default=None,
            )
            if recent:
                return _scope(recent), choices, recent
        return None, choices, None
    selected = _checked_rows(read_record(project, STORE) or {}).get(scope.key)
    if selected and selected.get("project") == config.project:
        return scope, choices, selected
    recorded = next((row for row in choices if _scope(row) == scope), None)
    if recorded is None:
        saved = read_checkpoint(common_dir(project), config.project, scope=scope)
        if saved:
            recorded = _legacy_activity(saved, config.mode)
    return scope, choices, recorded


def add_mission_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    mission = commands.add_parser("mission", help="registra e acompanha a demanda")
    actions = mission.add_subparsers(dest="mission_action", required=True)
    actions.add_parser("list")
    start = actions.add_parser("start")
    start.add_argument("--title", required=True)
    start.add_argument("--owner")
    start.add_argument("--next", dest="next_action")
    update = actions.add_parser("update")
    update.add_argument("--activity")
    update.add_argument("--next", dest="next_action")
    update.add_argument("--blocker", action="append")
    update.add_argument("--clear-blockers", action="store_true")
    update.add_argument("--used-skill", action="append")
    actions.add_parser("finish")
    task = actions.add_parser("task")
    mutations = task.add_subparsers(dest="task_action", required=True)
    for name in ("add", "update"):
        action = mutations.add_parser(name)
        action.add_argument("task_id")
        if name == "add":
            action.add_argument("--title", required=True)
        action.add_argument("--state", choices=STATES)
        action.add_argument("--stage")
        action.add_argument("--owner")
        action.add_argument("--strategy", choices=STRATEGIES)
        action.add_argument(
            "--runtime-task", help="vínculo com recibo de execução do Orca"
        )
        action.add_argument("--reviewer")
        action.add_argument("--review-evidence")
        action.add_argument(
            "--review-artifact", help="arquivo de revisão relativo ao checkout"
        )
        for field in ("dependency", "criterion", "evidence", "blocker"):
            action.add_argument("--" + field, action="append")
        action.add_argument("--clear-blockers", action="store_true")


def run_mission(
    args: argparse.Namespace, project: Path, config: Config, scope: Scope | None
) -> object:
    if args.mission_action == "list":
        return {"missions": active_missions(project, config)}
    if args.mission_action == "start":
        return start_mission(
            project,
            config,
            args.title,
            scope,
            owner=args.owner,
            next_action=args.next_action,
        )
    scope, _, _ = selected_activity(project, config, scope)
    if scope is None:
        raise HarnessError("Selecione a missão ou o Run antes de atualizar.")
    if args.mission_action == "finish":
        return finish_mission(project, config, scope)
    blockers = [] if args.clear_blockers else args.blocker
    if args.mission_action == "update":
        return edit_mission(
            project,
            config,
            scope,
            activity=args.activity,
            next_action=args.next_action,
            blockers=blockers,
            skills=args.used_skill,
        )
    return edit_task(
        project,
        config,
        scope,
        args.task_id,
        title=getattr(args, "title", None),
        state=args.state,
        stage=args.stage,
        owner=args.owner,
        strategy=args.strategy,
        dependencies=args.dependency,
        criteria=args.criterion,
        evidence=args.evidence,
        blockers=blockers,
        runtime_id=args.runtime_task,
        reviewer=args.reviewer,
        review_evidence=args.review_evidence,
        review_artifact=args.review_artifact,
    )
