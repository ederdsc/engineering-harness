from collections.abc import Callable
from collections.abc import Set as AbstractSet
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path, PurePosixPath

import yaml

from .config import CONFIG_NAME, SCHEMA_VERSION, load_yaml, parse_config, read_config
from .files import create_file, destination, existing, read_file
from .project import HarnessError, common_dir

RESOURCES = files("harness").joinpath("resources")
SKILL_DIRS = {
    "codex": ".agents/skills",
    "claude": ".claude/skills",
    "opencode": ".opencode/skills",
}
CONTEXT_DOCS = (
    ("docs/REQUIREMENTS.md", "Requisitos"),
    ("docs/ARCHITECTURE.md", "Arquitetura"),
    ("PROJECT_STATE.md", "Estado do projeto"),
    ("docs/adr/0000-template.md", "Decisões arquiteturais"),
    ("docs/SECURITY.md", "Segurança"),
    ("docs/TEST_STRATEGY.md", "Estratégia de testes"),
    ("docs/CHECKPOINT.md", "Checkpoint de continuidade"),
)


def resource(*parts: str) -> Traversable:
    return RESOURCES.joinpath(*parts)


def install(
    root: Path,
    contents: dict[PurePosixPath, bytes],
    dry_run: bool,
    *,
    compare: bool = False,
    compare_paths: AbstractSet[PurePosixPath] = frozenset(),
    verify_existing: Callable[[PurePosixPath], None] | None = None,
) -> dict[str, str]:
    planned: dict[str, str] = {}
    for path, data in contents.items():
        if existing(root, path):
            if verify_existing is not None:
                verify_existing(path)
            if (compare or path in compare_paths) and read_file(
                root, path, len(data) + 1
            ) != data:
                planned[str(path)] = "conflito"
            else:
                planned[str(path)] = "preservado"
        else:
            planned[str(path)] = "criar"
    if dry_run or "conflito" in planned.values():
        return planned
    for path, data in contents.items():
        if planned[str(path)] != "criar":
            continue
        if create_file(root, path, data):
            planned[str(path)] = "criado"
        else:
            existing(root, path)
            if verify_existing is not None:
                verify_existing(path)
            if (compare or path in compare_paths) and read_file(
                root, path, len(data) + 1
            ) != data:
                planned[str(path)] = "conflito"
                return planned
            planned[str(path)] = "preservado (criado por outra operação)"
    return planned


def verify_profile(
    root: Path,
    version: str,
    profile: str | None,
    mode: str | None,
) -> None:
    config = read_config(root, version)
    if (profile is not None and profile != config.profile) or (
        mode is not None and mode != config.mode
    ):
        raise HarnessError(
            "O perfil ou modo solicitado diverge da configuração existente."
        )


def bootstrap_files(
    root: Path,
    profile: str,
    mode: str,
    with_context: bool,
    version: str,
    *,
    gate_override: dict[str, object] | None = None,
) -> dict[PurePosixPath, bytes]:
    profile_doc = resource("profiles", f"{profile}.yaml")
    gates = {} if profile == "custom" else load_yaml(profile_doc.read_bytes())
    if gate_override is not None:
        gates = gate_override
    git_directory = common_dir(root)
    config_bytes = yaml.safe_dump(
        {
            "schema": SCHEMA_VERSION,
            "project": git_directory.parent.name
            if git_directory.name == ".git"
            else git_directory.stem,
            "harness_version": version,
            "profile": profile,
            "mode": mode,
            "gates": gates,
        },
        sort_keys=False,
        allow_unicode=True,
    ).encode()
    parse_config(config_bytes, version)
    resources = {destination(CONFIG_NAME): config_bytes}
    context = [
        (path, title)
        for path, title in CONTEXT_DOCS
        if with_context or (root / path).is_file()
    ]
    links = "\n".join(f"- [{title}]({path})" for path, title in context)
    agents = resource("templates", "AGENTS.md").read_text(encoding="utf-8")
    resources[destination("AGENTS.md")] = agents.replace(
        "{context_links}", links
    ).encode()
    resources[destination("CLAUDE.md")] = resource(
        "templates", "CLAUDE.md"
    ).read_bytes()
    if with_context:
        for path, _ in CONTEXT_DOCS:
            resources[destination(path)] = resource(
                "templates", Path(path).name
            ).read_bytes()
    return resources


def bootstrap(
    root: Path,
    profile: str | None,
    mode: str | None,
    with_context: bool,
    dry_run: bool,
    version: str,
) -> dict[str, str]:
    def verify_existing(path: PurePosixPath) -> None:
        if path == PurePosixPath(CONFIG_NAME):
            verify_profile(root, version, profile, mode)

    resources = bootstrap_files(
        root, profile or "custom", mode or "quick", with_context, version
    )
    return install(root, resources, dry_run, verify_existing=verify_existing)
