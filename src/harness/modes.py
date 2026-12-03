"""Workflow decisions scoped to a mission or execution run."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import MODES
from .local_state import edit_record, read_record
from .metadata import label
from .project import HarnessError, common_dir

LEVELS = ("low", "medium", "high", "critical")
SIGNALS = ("architecture", "critical", "dependencies", "independent_review", "parallel")
CHOICES = (*MODES, "auto")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,100}\Z")


@dataclass(frozen=True)
class Scope:
    kind: str
    name: str

    def __post_init__(self) -> None:
        if (
            self.kind not in ("mission", "run")
            or not isinstance(self.name, str)
            or not SAFE_ID.fullmatch(self.name)
        ):
            raise HarnessError("Identificador de missão ou Run inválido.")
        label(self.name, "missão ou Run")

    @property
    def key(self) -> str:
        return hashlib.sha256(f"{self.kind}:{self.name}".encode()).hexdigest()

    def metadata(self) -> dict[str, str]:
        return {"kind": self.kind, "id": self.name}


def select_scope(
    mission: str | None, run: str | None, *, use_environment: bool = True
) -> Scope | None:
    if mission is None and run is None and use_environment:
        mission, run = os.getenv("HARNESS_MISSION"), os.getenv("HARNESS_RUN")
    if mission is not None and run is not None:
        raise HarnessError("Selecione uma missão ou um Run.")
    if mission is not None:
        return Scope("mission", mission)
    return Scope("run", run) if run is not None else None


def validate_decision(value: object) -> dict[str, Any]:
    keys = {"scope", "requested", "effective", "facts", "updated_at"}
    if not isinstance(value, dict) or value.keys() != keys:
        raise HarnessError("Decisão de workflow inválida.")
    raw = value["scope"]
    if not isinstance(raw, dict) or raw.keys() != {"kind", "id"}:
        raise HarnessError("Escopo de workflow inválido.")
    Scope(raw["kind"], raw["id"])
    if value["requested"] not in CHOICES or value["effective"] not in MODES:
        raise HarnessError("Modo de workflow inválido.")
    facts = _facts(value["facts"])
    if _minimum(facts) > MODES.index(value["effective"]):
        raise HarnessError("O modo salvo é inferior ao rigor dos critérios informados.")
    if value["requested"] != "auto" and value["requested"] != value["effective"]:
        raise HarnessError("O modo solicitado diverge do modo efetivo salvo.")
    try:
        stamp = datetime.fromisoformat(label(value["updated_at"], "data do workflow"))
    except ValueError:
        raise HarnessError("Data de decisão de workflow inválida.") from None
    if stamp.utcoffset() is None:
        raise HarnessError("Data de decisão de workflow exige fuso horário.")
    return value


def _facts(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or value.keys() - {"risk", "complexity", *SIGNALS}:
        raise HarnessError("Critérios de workflow inválidos.")
    for key, fact in value.items():
        if key in SIGNALS:
            if type(fact) is not bool:
                raise HarnessError("Critério de workflow deve ser booleano.")
        elif fact not in LEVELS:
            raise HarnessError(
                "Risco e complexidade devem ser low, medium, high ou critical."
            )
    return value


def _minimum(facts: dict[str, Any]) -> int:
    if (
        facts.get("critical")
        or facts.get("architecture")
        or any(facts.get(key) in {"high", "critical"} for key in ("risk", "complexity"))
    ):
        return 2
    if any(facts.get(key) for key in SIGNALS) or any(
        facts.get(key) == "medium" for key in ("risk", "complexity")
    ):
        return 1
    return 0


def _from_checkpoint(
    project: Path, project_id: str, scope: Scope
) -> dict[str, Any] | None:
    from .checkpoint import read_checkpoint

    saved = read_checkpoint(common_dir(project), project_id, scope=scope)
    value = saved.get("workflow") if saved is not None else None
    return validate_decision(value) if value is not None else None


def _higher(
    local: dict[str, Any] | None, saved: dict[str, Any] | None, scope: Scope
) -> dict[str, Any] | None:
    choices = [
        validate_decision(value) for value in (local, saved) if value is not None
    ]
    if any(value["scope"] != scope.metadata() for value in choices):
        raise HarnessError("A decisão de workflow pertence a outro escopo.")
    return max(choices, key=lambda value: MODES.index(value["effective"]), default=None)


def selected_decision(
    project: Path, project_id: str, scope: Scope
) -> dict[str, Any] | None:
    record = read_record(project, f"mode-{scope.key}.json") or {}
    return _higher(
        record.get("decision"), _from_checkpoint(project, project_id, scope), scope
    )


def mode_view(
    project: Path, project_id: str, default: str, scope: Scope | None
) -> dict[str, Any]:
    decision = selected_decision(project, project_id, scope) if scope else None
    return {
        "project": project_id,
        "default": default,
        "scope": scope.metadata() if scope else None,
        "requested": decision["requested"] if decision else default,
        "effective": decision["effective"] if decision else default,
        "source": "scoped" if decision else "project",
        "facts": decision["facts"] if decision else {},
    }


def set_mode(
    project: Path, project_id: str, scope: Scope, requested: str, facts: dict[str, Any]
) -> None:
    if requested not in CHOICES:
        raise HarnessError("Modo de workflow inválido.")
    _facts(facts)
    if requested == "auto" and not {"complexity", "risk"} <= facts.keys():
        raise HarnessError("Auto requer --complexity e --risk.")
    with edit_record(project, f"mode-{scope.key}.json") as record:
        previous = _higher(
            record.get("decision"), _from_checkpoint(project, project_id, scope), scope
        )
        merged = dict(previous["facts"]) if previous else {}
        for key, fact in facts.items():
            if key in SIGNALS:
                merged[key] = bool(merged.get(key) or fact)
            else:
                merged[key] = max(merged.get(key, "low"), fact, key=LEVELS.index)
        minimum = max(
            _minimum(merged), MODES.index(previous["effective"]) if previous else 0
        )
        effective = MODES[minimum] if requested == "auto" else requested
        if MODES.index(effective) < minimum:
            raise HarnessError(
                f"O recorte exige {MODES[minimum]}. Use outro escopo para uma missão distinta."
            )
        if (
            previous
            and previous["requested"] == requested
            and previous["effective"] == effective
            and previous["facts"] == merged
        ):
            return
        record["decision"] = {
            "scope": scope.metadata(),
            "requested": requested,
            "effective": effective,
            "facts": merged,
            "updated_at": datetime.now(UTC).isoformat(),
        }


def checkpoint_decision(
    project: Path, project_id: str, default: str, scope: Scope | None
) -> dict[str, Any] | None:
    if scope is None:
        return None
    return selected_decision(project, project_id, scope) or {
        "scope": scope.metadata(),
        "requested": default,
        "effective": default,
        "facts": {},
        "updated_at": datetime.now(UTC).isoformat(),
    }


def add_mode_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser("mode", help="seleciona o workflow por missão ou Run")
    actions = parser.add_subparsers(dest="mode_action", required=True)
    show = actions.add_parser("show")
    setting = actions.add_parser("set")
    for action in (show, setting):
        selectors = action.add_mutually_exclusive_group()
        selectors.add_argument("--mission", dest="mode_mission")
        selectors.add_argument("--run", dest="mode_run_id")
        action.add_argument("--json", action="store_true")
    setting.add_argument("requested_mode", choices=CHOICES)
    setting.add_argument("--complexity", choices=LEVELS)
    setting.add_argument("--risk", choices=LEVELS)
    for signal in SIGNALS:
        setting.add_argument(
            "--" + signal.replace("_", "-"), action="store_true", default=None
        )
