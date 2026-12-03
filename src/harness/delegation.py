"""Validate the brief used by direct, native, and independent delegation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from .config import MODES, allowed_keys, load_yaml, mapping, text
from .files import destination
from .project import HarnessError, git

LEVELS = ("low", "medium", "high", "critical")
STRATEGIES = ("auto", "direct", "native", "external")


@dataclass(frozen=True)
class Brief:
    id: str
    objective: str
    context: str
    role: str
    complexity: str
    risk: str
    write: list[str]
    depends_on: list[str]
    acceptance: list[str]
    deliverables: list[str]
    evidence: list[str]
    blockers: list[str]


def string_list(value: object, key: str, *, required: bool = False) -> list[str]:
    if not isinstance(value, list) or (required and not value):
        raise HarnessError(f"{key} deve ser uma lista de textos.")
    return [text(entry, key) for entry in value]


def read_brief(path: Path) -> Brief:
    with path.open("rb") as stream:
        data = mapping(load_yaml(stream.read(64 * 1024 + 1)), "delegação")
    allowed_keys(data, set(Brief.__dataclass_fields__), "delegação")
    complexity = data.get("complexity", "low")
    risk = data.get("risk", "low")
    if complexity not in LEVELS or risk not in LEVELS:
        raise HarnessError("complexity e risk devem ser low, medium, high ou critical.")
    areas = [
        str(destination(entry)) for entry in string_list(data.get("write", []), "write")
    ]
    return Brief(
        text(data.get("id"), "id"),
        text(data.get("objective"), "objective"),
        text(data.get("context"), "context"),
        text(data.get("role"), "role"),
        complexity,
        risk,
        areas,
        string_list(data.get("depends_on", []), "depends_on"),
        string_list(data.get("acceptance"), "acceptance", required=True),
        string_list(data.get("deliverables"), "deliverables", required=True),
        string_list(data.get("evidence"), "evidence", required=True),
        string_list(data.get("blockers", []), "blockers"),
    )


def choose_strategy(brief: Brief, requested: str, mode: str) -> str:
    if requested != "auto":
        if requested == "native" and brief.write:
            raise HarnessError(
                "Delegação nativa pelo Harness aceita tarefas somente de leitura."
            )
        return requested
    if brief.complexity == brief.risk == "low" and mode == "quick":
        return "direct"
    if (
        not brief.write
        and brief.risk in {"low", "medium"}
        and brief.complexity in {"low", "medium"}
    ):
        return "native"
    return "external"


def handoff(brief: Brief, strategy: str) -> dict[str, object]:
    return {
        "strategy": strategy,
        "task": asdict(brief),
        "execution": "caller" if strategy == "direct" else "provider_native_agent",
    }


def areas_overlap(left: list[str], right: list[str]) -> bool:
    return any(
        Path(first).is_relative_to(second) or Path(second).is_relative_to(first)
        for first in left
        for second in right
    )


def base_commit(project: Path, ref: str) -> str:
    # End option parsing even for a repository with a malicious-looking ref name.
    return git(
        project, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"
    )


CAPABILITIES = (
    "delegation",
    "parallel",
    "isolation",
    "communication",
    "independent_review",
)


def execution_plan(
    project: Path,
    brief: Brief,
    mode: str,
    capabilities: set[str],
    *,
    independent: bool,
    concurrent: bool,
    project_workers: int | None,
    host_workers: int | None,
    isolations: int | None,
) -> dict[str, object]:
    """Plan against coordinator observations. The native executor still owns admission."""
    from .admission import Admission, AdmissionDenied, load_policy
    from .modes import _minimum

    result: dict[str, object] = {
        "task": asdict(brief),
        "strategy": "direct",
        "schedule": "sequential",
        "isolation_required": False,
        "independent_review_required": independent,
        "reason": None,
    }
    if brief.blockers:
        return {**result, "strategy": None, "reason": "task_blocked"}
    minimum = MODES[
        _minimum(
            {
                "risk": brief.risk,
                "complexity": brief.complexity,
                "independent_review": independent,
            }
        )
    ]
    if MODES.index(mode) < MODES.index(minimum):
        return {
            **result,
            "strategy": None,
            "minimum_mode": minimum,
            "reason": "workflow_escalation_required",
        }
    if not independent and brief.complexity == brief.risk == "low" and mode == "quick":
        return result
    reason = None
    if independent and "independent_review" not in capabilities:
        reason = "independent_review_unavailable"
    elif not {"delegation", "communication"} <= capabilities:
        reason = "delegation_or_communication_unavailable"
    elif project_workers is None or host_workers is None:
        reason = "worker_usage_unknown"
    else:
        policy = load_policy(project)
        if (
            project_workers >= policy.max_project_workers
            or host_workers >= policy.max_host_workers
        ):
            reason = "worker_limit"
        else:
            try:
                Admission(project, policy).check_resources()
            except AdmissionDenied:
                reason = "resource_limit"
    if reason:
        return {
            **result,
            "strategy": None if independent else "direct",
            "reason": reason,
        }

    parallel = concurrent and "parallel" in capabilities
    isolated = bool(parallel and brief.write)
    if isolated and (
        "isolation" not in capabilities
        or isolations is None
        or isolations >= policy.max_project_worktrees
    ):
        parallel = isolated = False
        reason = "isolation_unavailable_or_at_limit"
    return {
        **result,
        "strategy": "native",
        "schedule": "parallel" if parallel else "sequential",
        "isolation_required": isolated,
        "reason": reason,
    }
