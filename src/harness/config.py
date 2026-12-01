from __future__ import annotations

import math
from collections.abc import Hashable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast

import yaml
from yaml.nodes import MappingNode

from .files import read_file
from .project import HarnessError

CONFIG_NAME = "harness.yaml"
SCHEMA_VERSION = 1
GATE_NAMES = (
    "setup",
    "dev",
    "lint",
    "typecheck",
    "unit",
    "integration",
    "e2e",
    "security",
    "build",
)
TEST_GATES = frozenset({"unit", "integration", "e2e"})
PROFILES = ("custom", "python", "typescript", "rust", "java")
MODES = ("quick", "feature", "engineering")
Evidence = Literal["junit", "cargo", "maven"]


class ConfigLoader(yaml.SafeLoader):
    def construct_mapping(
        self, node: MappingNode, deep: bool = False
    ) -> dict[Hashable, Any]:
        mapping: dict[Hashable, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in mapping:
                raise HarnessError("O YAML contém uma chave inválida ou repetida.")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


@dataclass(frozen=True)
class Gate:
    argv: tuple[str, ...]
    cwd: str
    timeout: float
    required: bool
    evidence: Evidence | None


@dataclass(frozen=True)
class Config:
    project: str
    harness_version: str
    profile: str
    mode: str
    gates: dict[str, Gate | None]


def load_yaml(data: bytes) -> Any:
    if len(data) > 64 * 1024:
        raise HarnessError("YAML excede 64 KiB.")
    try:
        return yaml.load(data, Loader=ConfigLoader)
    except HarnessError:
        raise
    except (yaml.YAMLError, RecursionError, ValueError) as error:
        raise HarnessError("YAML inválido.") from error


def mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise HarnessError(f"{label} deve ser um mapeamento.")
    return cast(dict[str, Any], value)


def allowed_keys(value: dict[str, Any], fields: set[str], label: str) -> None:
    if value.keys() - fields:
        raise HarnessError(f"{label} contém campos desconhecidos.")


def text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise HarnessError(f"{label} deve ser texto não vazio.")
    return value


def read_gate(name: str, value: object) -> Gate | None:
    if value is None:
        return None
    contents = mapping(value, name)
    allowed_keys(contents, {"argv", "cwd", "timeout", "required", "evidence"}, name)
    argv = contents.get("argv")
    if not isinstance(argv, list) or not argv:
        raise HarnessError(f"{name}.argv deve ser uma lista de argumentos.")
    if any(not isinstance(item, str) or "\0" in item for item in argv):
        raise HarnessError(f"{name}.argv aceita apenas texto sem caracteres NUL.")
    command = (text(argv[0], f"{name}.argv[0]"), *argv[1:])
    timeout = contents.get("timeout", 300)
    if (
        type(timeout) not in (int, float)
        or not 0 < timeout <= 86400
        or not math.isfinite(timeout)
    ):
        raise HarnessError(
            f"{name}.timeout deve estar entre 0 e 86400 segundos, excluindo zero."
        )
    cwd = text(contents.get("cwd", "."), f"{name}.cwd")
    if Path(cwd).is_absolute() or ".." in Path(cwd).parts or ".git" in Path(cwd).parts:
        raise HarnessError(f"{name}.cwd deve ficar dentro do projeto.")
    required = contents.get("required", True)
    if type(required) is not bool:
        raise HarnessError(f"{name}.required deve ser booleano.")
    evidence = contents.get("evidence")
    if name in TEST_GATES and evidence not in ("junit", "cargo", "maven"):
        raise HarnessError(f"{name} exige evidência junit, cargo ou maven.")
    if name not in TEST_GATES and evidence is not None:
        raise HarnessError(f"{name} não aceita evidence.")
    if evidence == "junit" and not any("{report}" in part for part in command[1:]):
        raise HarnessError(f"{name} com JUnit exige o argumento {{report}}.")
    return Gate(command, cwd, float(timeout), required, evidence)


def parse_config(contents: bytes, version: str) -> Config:
    raw = mapping(load_yaml(contents), CONFIG_NAME)
    allowed_keys(
        raw,
        {"schema", "project", "harness_version", "profile", "mode", "gates"},
        CONFIG_NAME,
    )
    schema = raw.get("schema")
    if type(schema) is not int or schema != SCHEMA_VERSION:
        raise HarnessError("Versão do esquema incompatível.")
    pin = text(raw.get("harness_version"), "harness_version")
    if pin != version:
        raise HarnessError(f"Pin incompatível com a versão instalada ({version}).")
    profile = text(raw.get("profile"), "profile")
    mode = text(raw.get("mode"), "mode")
    if profile not in PROFILES or mode not in MODES:
        raise HarnessError("Perfil ou modo desconhecido.")
    gates = mapping(raw.get("gates"), "gates")
    allowed_keys(gates, set(GATE_NAMES), "gates")
    return Config(
        text(raw.get("project"), "project"),
        pin,
        profile,
        mode,
        {name: read_gate(name, gate) for name, gate in gates.items()},
    )


def read_config(project: Path, version: str) -> Config:
    try:
        data = read_file(project, PurePosixPath(CONFIG_NAME), 64 * 1024 + 1)
    except OSError as error:
        raise HarnessError(
            f"Configuração local ausente ou inválida: {CONFIG_NAME}."
        ) from error
    return parse_config(data, version)
