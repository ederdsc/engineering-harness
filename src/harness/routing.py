from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .config import allowed_keys, load_yaml, mapping
from .files import read_file
from .project import HarnessError
from .routing_catalog import CatalogUnavailable, Model, provider_catalog

__all__ = (
    "CatalogUnavailable",
    "Model",
    "Route",
    "RouteAlternative",
    "RouteNotConfigured",
    "RouteUnavailable",
    "provider_catalog",
    "resolve_route",
    "validate_routing_policy",
)

_LEVELS = ("low", "medium", "high", "critical")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:@+\[\]-]{0,255}")


@dataclass(frozen=True)
class RouteAlternative:
    agent: str
    model: str | None
    effort: str | None
    reason: str


@dataclass(frozen=True)
class Route:
    agent: str
    model: str | None
    effort: str | None
    alternatives: tuple[RouteAlternative, ...] = ()


class RouteNotConfigured(HarnessError):
    """Only an explicitly supplied CLI default may handle this absence."""


class RouteUnavailable(HarnessError):
    def __init__(self, alternatives: tuple[RouteAlternative, ...]) -> None:
        self.alternatives = alternatives
        reasons = " | ".join(
            f"{candidate.agent}/{candidate.model or 'default'}"
            f"{'/' + candidate.effort if candidate.effort else ''} ({candidate.reason})"
            for candidate in alternatives
        )
        super().__init__(f"Nenhuma rota autorizada disponível. {reasons}")


@dataclass(frozen=True)
class _Candidate:
    agent: str
    model: str | None
    effort: str | None
    max_complexity: int
    max_risk: int
    cost: int

    def diagnostic(self, reason: str) -> RouteAlternative:
        return RouteAlternative(self.agent, self.model, self.effort, reason)


@dataclass(frozen=True)
class _Policy:
    roles: dict[str, tuple[_Candidate, ...]]
    default_agent: str | None


def _selector(value: object, pattern: re.Pattern[str], field: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise HarnessError(f"Seletor inválido em {field}.")
    return value


def _level(value: object, field: str) -> int:
    if not isinstance(value, str) or value not in _LEVELS:
        raise HarnessError(f"{field} deve ser low, medium, high ou critical.")
    return _LEVELS.index(value)


def _candidate(value: object) -> _Candidate:
    label = "candidata de roteamento"
    raw = mapping(value, label)
    allowed_keys(
        raw,
        {"agent", "model", "effort", "max_complexity", "max_risk", "cost"},
        label,
    )
    agent = _selector(raw.get("agent"), _IDENTIFIER, "agent")
    model = _selector(raw["model"], _MODEL, "model") if "model" in raw else None
    effort = (
        _selector(raw["effort"], _IDENTIFIER, "effort") if "effort" in raw else None
    )
    if effort is not None and model is None:
        raise HarnessError("Uma rota com effort exige um model explícito.")
    cost = raw.get("cost", 0)
    if type(cost) is not int or cost < 0:
        raise HarnessError("O custo relativo da rota deve ser um inteiro não negativo.")
    return _Candidate(
        agent,
        model,
        effort,
        _level(raw.get("max_complexity", "critical"), "max_complexity"),
        _level(raw.get("max_risk", "critical"), "max_risk"),
        cost,
    )


def _parse_policy(data: bytes, label: str, inherited: _Policy) -> _Policy:
    raw = mapping(load_yaml(data), label)
    allowed_keys(raw, {"schema", "default_agent", "roles"}, label)
    if type(raw.get("schema")) is not int or raw["schema"] != 1:
        raise HarnessError(f"Versão do esquema incompatível em {label}.")

    default = raw.get("default_agent", inherited.default_agent)
    default_agent = (
        _selector(default, _IDENTIFIER, "default_agent")
        if default is not None
        else None
    )
    roles = inherited.roles.copy()
    for name, value in mapping(raw.get("roles", {}), "roles").items():
        _selector(name, _IDENTIFIER, "especialidade")
        role = mapping(value, "especialidade de roteamento")
        allowed_keys(role, {"primary", "alternatives"}, "especialidade de roteamento")
        alternatives = role.get("alternatives", [])
        if not isinstance(alternatives, list):
            raise HarnessError("alternatives deve ser uma lista de candidatas.")
        roles[name] = (_candidate(role.get("primary")), *map(_candidate, alternatives))
    return _Policy(roles, default_agent)


def validate_routing_policy(data: bytes) -> None:
    """Validate a project policy before publishing it."""
    _parse_policy(data, "routing.yaml", _Policy({}, None))


def _read_policy(root: Path, path: PurePosixPath, inherited: _Policy) -> _Policy:
    try:
        data = read_file(root, path, 64 * 1024 + 1)
    except FileNotFoundError:
        return inherited
    except OSError:
        raise HarnessError(f"Não foi possível ler a política {path}.") from None
    return _parse_policy(data, str(path), inherited)


def _load_policy(project: Path) -> _Policy:
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    config_home = xdg if xdg.is_absolute() else Path.home() / ".config"
    global_policy = _read_policy(
        config_home,
        PurePosixPath("engineering-harness", "routing.yaml"),
        _Policy({}, None),
    )
    return _read_policy(
        project, PurePosixPath(".harness", "routing.yaml"), global_policy
    )


def resolve_route(
    project: Path,
    *,
    role: str,
    complexity: str,
    risk: str,
    available_agents: set[str],
    catalog: Callable[[str], list[Model]],
    unavailable: Mapping[str, str] | None = None,
) -> Route:
    """Select the cheapest permitted and verifiable candidate in the role policy."""
    if not project.is_dir():
        raise HarnessError("Diretório do projeto inválido para roteamento.")
    _selector(role, _IDENTIFIER, "especialidade")
    complexity_level = _level(complexity, "complexity")
    risk_level = _level(risk, "risk")
    policy = _load_policy(project)
    paused = unavailable or {}
    candidates = policy.roles.get(role)
    if candidates is None:
        if policy.default_agent is None:
            raise RouteNotConfigured(
                "Nenhuma rota nem agente padrão configurado para a especialidade."
            )
        if (
            policy.default_agent not in available_agents
            or policy.default_agent in paused
        ):
            raise RouteUnavailable(
                (
                    RouteAlternative(
                        policy.default_agent,
                        None,
                        None,
                        paused.get(policy.default_agent, "agente indisponível no host"),
                    ),
                )
            )
        return Route(policy.default_agent, None, None)

    diagnostics: list[RouteAlternative] = []
    selected: _Candidate | None = None
    catalogs: dict[str, list[Model] | str] = {}
    for candidate in sorted(candidates, key=lambda route: route.cost):
        if (
            complexity_level > candidate.max_complexity
            or risk_level > candidate.max_risk
        ):
            reason = "fora dos limites de complexidade ou risco"
        elif candidate.agent not in available_agents:
            reason = "agente indisponível no host"
        elif candidate.agent in paused:
            reason = paused[candidate.agent]
        elif selected is not None:
            reason = "rota anterior selecionada por custo e ordem"
        elif candidate.model is None:
            selected = candidate
            continue
        else:
            if candidate.agent not in catalogs:
                try:
                    catalogs[candidate.agent] = catalog(candidate.agent)
                except CatalogUnavailable as error:
                    catalogs[candidate.agent] = str(error)
                except (HarnessError, OSError):
                    catalogs[candidate.agent] = "catálogo indisponível"
            models = catalogs[candidate.agent]
            if isinstance(models, str):
                reason = models
            elif not models:
                reason = "catálogo sem modelos verificáveis"
            elif not (
                matches := [model for model in models if model.model == candidate.model]
            ):
                reason = "modelo indisponível ou impossível de verificar"
            elif candidate.effort is not None and not all(
                candidate.effort in model.efforts for model in matches
            ):
                reason = "nível de esforço incompatível ou impossível de verificar"
            else:
                selected = candidate
                continue
        diagnostics.append(candidate.diagnostic(reason))

    if selected is None:
        raise RouteUnavailable(tuple(diagnostics))
    return Route(selected.agent, selected.model, selected.effort, tuple(diagnostics))
