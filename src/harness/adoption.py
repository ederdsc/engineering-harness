"""Plan and apply opt-in adoption using the existing project installer."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tomllib
from dataclasses import asdict
from pathlib import Path, PurePosixPath

import yaml

from .admission import Policy, admission_policy_root, load_policy
from .config import (
    CONFIG_NAME,
    MODES,
    PROFILES,
    Config,
    load_yaml,
    mapping,
    parse_config,
)
from .files import destination, existing, read_file
from .installation import CONTEXT_DOCS, SKILL_DIRS, bootstrap_files, install, resource
from .metadata import label
from .project import HarnessError, git
from .routing import CatalogUnavailable, provider_catalog, validate_routing_policy

CONFIG_PATH = PurePosixPath(CONFIG_NAME)
ROUTING_PATH = PurePosixPath(".harness/routing.yaml")
POLICY_PATH = PurePosixPath(".harness/policy.yaml")
IGNORE_PATH = PurePosixPath(".gitignore")
GENERATED_IGNORE = b"/.harness/generated/\n"
ADOPTION_OPTIONS = (
    "interactive",
    "component",
    "agent",
    "skill",
    "routing_agent",
    "routing_role",
    "routing_model",
    "routing_effort",
    "max_project_workers",
    "max_project_worktrees",
    "min_disk_free_mib",
    "min_memory_available_mib",
    "min_swap_free_mib",
    "max_load_1m",
    "max_attempts",
    "worker_timeout_seconds",
    "build_timeout_seconds",
    "gate_config",
    "verify_orca",
)
DOCUMENTS = (
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "CONTRIBUTING.md",
    *(path for path, _ in CONTEXT_DOCS),
)
MARKERS = {
    "pyproject.toml": "python",
    "requirements.txt": "python",
    "setup.py": "python",
    "setup.cfg": "python",
    "package.json": "typescript",
    "Cargo.toml": "rust",
    "pom.xml": "java",
    "build.gradle": "java",
    "build.gradle.kts": "java",
}
SPECIALISTS = {
    "python": ("backend",),
    "typescript": ("frontend", "ui-ux"),
    "rust": ("backend",),
    "java": ("backend",),
    "custom": (),
}


def add_guided_arguments(parser: argparse.ArgumentParser) -> None:
    guided = parser.add_argument_group("adoção guiada")
    guided.add_argument(
        "--guided", action="store_true", help="monta o plano do projeto"
    )
    guided.add_argument(
        "--interactive", action="store_true", help="seleciona opções com perguntas"
    )
    guided.add_argument(
        "--component", metavar="DIRETÓRIO", help="seleciona componente do monorepo"
    )
    guided.add_argument("--agent", choices=tuple(SKILL_DIRS), action="append")
    guided.add_argument("--skill", action="append")
    guided.add_argument("--routing-agent", choices=tuple(SKILL_DIRS))
    guided.add_argument("--routing-role")
    guided.add_argument("--routing-model")
    guided.add_argument("--routing-effort")
    guided.add_argument("--max-project-workers", type=int)
    guided.add_argument("--max-project-worktrees", type=int)
    for name in ("min-disk-free-mib", "min-memory-available-mib", "min-swap-free-mib"):
        guided.add_argument(f"--{name}", type=int)
    guided.add_argument("--max-load-1m", type=float)
    guided.add_argument("--max-attempts", type=int)
    guided.add_argument("--worker-timeout-seconds", type=float)
    guided.add_argument("--build-timeout-seconds", type=float)
    guided.add_argument(
        "--gate-config", metavar="YAML", help="mapeamento de gates relativo ao projeto"
    )
    guided.add_argument(
        "--verify-orca", action="store_true", help="consulta o Orca sem lançar agentes"
    )


def require_guided_options(args: argparse.Namespace) -> None:
    if not args.guided and any(
        getattr(args, name) is not None and getattr(args, name) is not False
        for name in ADOPTION_OPTIONS
    ):
        raise HarnessError("As opções de adoção guiada exigem --guided.")


def _package(root: Path, path: PurePosixPath) -> dict[str, object]:
    try:
        data = read_file(root, path, 256 * 1024 + 1)
        raw = json.loads(data) if len(data) <= 256 * 1024 else {}
    except (OSError, HarnessError, ValueError, RecursionError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _typescript(root: Path, path: PurePosixPath) -> bool:
    package = _package(root, path)
    for field in ("dependencies", "devDependencies", "peerDependencies"):
        dependencies = package.get(field)
        if isinstance(dependencies, dict) and "typescript" in dependencies:
            return True
    scripts = package.get("scripts")
    return isinstance(scripts, dict) and "typecheck" in scripts


def _detect(root: Path) -> dict[str, list[str]]:
    # Include files from new repositories and respect standard ignore rules.
    patterns = [f":(glob)**/{marker}" for marker in (*MARKERS, "tsconfig*.json")]
    files = git(
        root,
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
        "--",
        *patterns,
    )
    profiles: dict[str, set[str]] = {}
    for name in files.split("\0"):
        path = PurePosixPath(name)
        if (
            not name
            or len(path.parts) > 4
            or set(path.parts[:-1])
            & {
                "test",
                "tests",
                "fixtures",
                "examples",
                "docs",
                "vendor",
                "node_modules",
            }
        ):
            continue
        stack = (
            "typescript"
            if path.name.startswith("tsconfig") and path.suffix == ".json"
            else MARKERS.get(path.name)
        )
        if stack is None:
            continue
        try:
            if not existing(root, path):
                continue
        except HarnessError:
            continue
        if path.name == "package.json" and not _typescript(root, path):
            continue
        profiles.setdefault(stack, set()).add(str(path.parent))
    return {profile: sorted(paths) for profile, paths in sorted(profiles.items())}


def _select(label: str, options: tuple[str, ...], default: str | None) -> str:
    hint = f" [{default}]" if default is not None else ""
    print(f"{label} ({', '.join(options)}){hint}", file=sys.stderr, flush=True)
    try:
        value = input().strip()
    except EOFError:
        raise HarnessError(
            "Adoção guiada interrompida antes de aplicar o plano."
        ) from None
    if not value and default is not None:
        return default
    if value not in options:
        raise HarnessError(f"Opção inválida para {label}.")
    return value


def _registered_config(root: Path, version: str) -> Config | None:
    if not existing(root, CONFIG_PATH):
        return None
    return parse_config(read_file(root, CONFIG_PATH, 64 * 1024 + 1), version)


def _component(
    root: Path, args: argparse.Namespace, candidates: list[str]
) -> str | None:
    if args.component:
        part = "." if args.component == "." else str(destination(args.component))
        path = root / part
        if not path.is_dir() or path.resolve() != path:
            raise HarnessError(
                "O componente deve ser um diretório real dentro do projeto."
            )
        return part
    return candidates[0] if len(candidates) == 1 else "." if not candidates else None


def _gates(
    root: Path, profile: str, component: str, override: str | None
) -> dict[str, object] | None:
    if override is not None:
        data = read_file(root, destination(override), 64 * 1024 + 1)
        return mapping(load_yaml(data), "arquivo de gates")
    if profile == "custom" or component == ".":
        return None
    defaults = mapping(
        load_yaml(resource("profiles", f"{profile}.yaml").read_bytes()), "perfil"
    )
    return {
        name: {**mapping(gate, name), "cwd": component}
        for name, gate in defaults.items()
    }


def _available_gates(root: Path, profile: str, component: str) -> dict[str, object]:
    """Infer only commands evidenced by a supported manifest and local toolchain."""
    if profile == "custom":
        return {}
    defaults = mapping(
        load_yaml(resource("profiles", f"{profile}.yaml").read_bytes()), "perfil"
    )
    cwd = root / component
    selected: set[str] = set()
    overrides: dict[str, dict[str, object]] = {}
    if profile == "typescript" and shutil.which("npm"):
        try:
            package = json.loads(read_file(cwd, PurePosixPath("package.json"), 65_537))
        except (OSError, ValueError, RecursionError):
            return {}
        scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
        if isinstance(scripts, dict):
            selected.update(
                name
                for name in ("lint", "typecheck", "build")
                if isinstance(scripts.get(name), str)
            )
            test = scripts.get("test")
            if isinstance(test, str):
                command = test.split()
                files = command[2:]
                if command == ["node", "--test"]:
                    selected.add("unit")
                elif (
                    command[:2] == ["node", "--test"]
                    and files
                    and not {"pretest", "posttest"}.intersection(scripts)
                    and all(
                        re.fullmatch(r"[a-zA-Z0-9_./][a-zA-Z0-9_./-]*", name)
                        and not Path(name).is_absolute()
                        and ".." not in Path(name).parts
                        for name in files
                    )
                ):
                    # Node treats flags after a positional test file as script arguments.
                    selected.add("unit")
                    unit = mapping(defaults["unit"], "unit")
                    args = [part for part in unit["argv"] if part.startswith("--test-")]
                    overrides["unit"] = {
                        **unit,
                        "argv": ["node", "--test", *args, *files],
                    }
        if (cwd / "package-lock.json").is_file():
            selected.add("setup")
    elif profile == "python" and shutil.which("uv"):
        try:
            locked = tomllib.loads(
                read_file(cwd, PurePosixPath("uv.lock"), 1024 * 1024).decode()
            )
            manifest = tomllib.loads(
                read_file(cwd, PurePosixPath("pyproject.toml"), 65_537).decode()
            )
        except (OSError, ValueError, RecursionError):
            return {}
        names = {
            row.get("name")
            for row in locked.get("package", [])
            if isinstance(row, dict)
        }
        selected.add("setup")
        selected.update(
            name
            for name, tool in (
                ("lint", "ruff"),
                ("typecheck", "mypy"),
                ("unit", "pytest"),
            )
            if tool in names
        )
        if isinstance(manifest.get("build-system"), dict):
            selected.add("build")
    elif profile == "rust" and shutil.which("cargo") and (cwd / "Cargo.lock").is_file():
        selected.update(("setup", "typecheck", "unit", "build"))
        if shutil.which("cargo-clippy"):
            selected.add("lint")
    elif profile == "java" and shutil.which("mvn") and (cwd / "pom.xml").is_file():
        selected.update(("setup", "typecheck", "build"))
        if (cwd / "src/test").is_dir():
            selected.add("unit")
    return {
        name: {**(overrides.get(name) or mapping(value, name)), "cwd": component}
        for name, value in defaults.items()
        if name in selected
    }


def _skill_choices(
    profile: str, mode: str, requested: list[str] | None
) -> tuple[str, ...]:
    inferred = ("engineering-harness", "testing", *SPECIALISTS[profile])
    if mode == "engineering":
        inferred += ("architecture", "security", "session-recovery")
    names = tuple(dict.fromkeys(requested or inferred))
    catalogue = {entry.name for entry in resource("skills").iterdir() if entry.is_dir()}
    if set(names) - catalogue:
        raise HarnessError("A seleção contém skills ausentes do catálogo interno.")
    return names


def _routing(args: argparse.Namespace) -> bytes | None:
    if not args.routing_agent:
        if any((args.routing_model, args.routing_effort, args.routing_role)):
            raise HarnessError("Roteamento explícito exige --routing-agent.")
        return None
    if args.routing_effort and not args.routing_model:
        raise HarnessError("--routing-effort exige --routing-model.")
    for field in ("routing_role", "routing_model", "routing_effort"):
        value = getattr(args, field)
        if value is not None:
            label(value, field, limit=256)
    if args.routing_model or args.routing_role:
        primary = {"agent": args.routing_agent}
        if args.routing_model:
            primary["model"] = args.routing_model
        if args.routing_effort:
            primary["effort"] = args.routing_effort
        policy = {
            "schema": 1,
            "roles": {args.routing_role or "backend": {"primary": primary}},
        }
    else:
        policy = {"schema": 1, "default_agent": args.routing_agent}
    data = yaml.safe_dump(policy, sort_keys=False).encode()
    validate_routing_policy(data)
    return data


def _limits(args: argparse.Namespace) -> dict[str, int | float]:
    scalar = (
        "max_project_workers",
        "max_project_worktrees",
        "max_load_1m",
        "max_attempts",
        "worker_timeout_seconds",
        "build_timeout_seconds",
    )
    limits = {
        name: getattr(args, name) for name in scalar if getattr(args, name) is not None
    }
    for resource_name in ("disk_free", "memory_available", "swap_free"):
        mib = getattr(args, f"min_{resource_name}_mib")
        if mib is not None:
            limits[f"min_{resource_name}_bytes"] = mib * 1024**2
    return limits


def _routing_verification(
    root: Path, args: argparse.Namespace
) -> tuple[str, str | None]:
    if args.routing_model is None:
        return "deferred", None
    try:
        catalog = provider_catalog(root, args.routing_agent)
    except CatalogUnavailable:
        return "catalog_unavailable", "routing_catalog_unavailable"
    matches = [model for model in catalog if model.model == args.routing_model]
    if not matches:
        return "model_unavailable", "routing_model_unavailable"
    if args.routing_effort is not None and not all(
        args.routing_effort in model.efforts for model in matches
    ):
        return "effort_unavailable", "routing_effort_unavailable"
    return "verified", None


def _orca_verification(
    root: Path, args: argparse.Namespace
) -> tuple[dict[str, object], str | None]:
    if not args.verify_orca:
        return {"status": "not_requested"}, None
    from .orca import MODEL_SELECTION, Orca, OrcaError
    from .orchestration import Orchestration

    try:
        orca = Orca(root)
        runtime = orca.probe()
        runtime.require()
    except OrcaError as error:
        return {"status": "unavailable", "reason": error.code}, None

    result: dict[str, object] = {
        "status": "ready",
        "server_version": runtime.server_version,
    }
    try:
        tree = Orchestration(root, orca).project_worktree()
        if Path(tree["path"]).resolve(strict=True) != root:
            raise OrcaError("worktree_scope_mismatch")
    except (HarnessError, OSError, RuntimeError) as error:
        return {
            **result,
            "worktree": "unverified",
            "reason": error.code
            if isinstance(error, OrcaError)
            else "worktree_scope_unverified",
        }, "orca_worktree_unverified" if args.routing_agent else None
    result["worktree"] = "verified"
    if args.routing_agent is None:
        return result, None
    try:
        agents = orca.installed_agents(f"path:{root}")
        if args.routing_agent not in agents:
            return {
                **result,
                "routing": "agent_unavailable",
            }, "routing_agent_unavailable"
        if args.routing_model is not None:
            runtime.require(MODEL_SELECTION)
            if args.routing_agent == "opencode" and args.routing_effort:
                return {
                    **result,
                    "routing": "effort_unsupported",
                }, "orca_effort_unsupported"
        return {**result, "routing": "verified"}, None
    except OrcaError as error:
        return {
            **result,
            "routing": "unavailable",
            "reason": error.code,
        }, "routing_unverified"


def _describe_gates(config: Config, root: Path) -> dict[str, object]:
    gates: dict[str, object] = {}
    for name, gate in config.gates.items():
        if gate is None:
            gates[name] = {"status": "not_applicable"}
            continue
        tool = gate.argv[0]
        path = str(root / gate.cwd / tool) if "/" in tool else tool
        gates[name] = {
            "cwd": gate.cwd,
            "required": gate.required,
            "evidence": gate.evidence,
            "tool_available": shutil.which(path) is not None,
        }
    return gates


def _existing_documents(root: Path) -> list[str]:
    known = []
    for name in DOCUMENTS:
        try:
            if existing(root, destination(name)):
                known.append(name)
        except HarnessError:
            continue
    return known


def _plan_generated_ignore(
    root: Path, resources: dict[PurePosixPath, bytes], diagnostics: list[str]
) -> None:
    try:
        if not existing(root, IGNORE_PATH):
            resources[IGNORE_PATH] = GENERATED_IGNORE
            return
        current = read_file(root, IGNORE_PATH, 64 * 1024)
        if GENERATED_IGNORE.strip() in current.splitlines():
            return
    except (HarnessError, OSError):
        pass
    diagnostics.append("review_generated_ignore")


def guided_init(
    root: Path, args: argparse.Namespace, version: str, *, automatic: bool = False
) -> dict[str, object]:
    registered = _registered_config(root, version)
    stacks = _detect(root)
    conflicts: list[str] = []
    diagnostics: list[str] = []
    plan: dict[str, object] = {
        "schema": 1,
        "dry_run": args.dry_run,
        "detected_stacks": stacks,
        "existing_documents": _existing_documents(root),
        "conflicts": conflicts,
        "diagnostics": diagnostics,
    }
    profile = registered.profile if registered else args.profile
    mode = registered.mode if registered else args.mode
    requested_component = _component(root, args, []) if args.component else None
    matching_stacks = {
        name
        for name, paths in stacks.items()
        if requested_component is None or requested_component in paths
    }
    profile_hint = (
        next(iter(matching_stacks))
        if len(matching_stacks) == 1
        else "custom"
        if not matching_stacks
        else None
    )
    if args.interactive and registered is None:
        profile = profile or _select("Perfil", PROFILES, profile_hint)
        mode = mode or _select("Workflow", MODES, "quick")
    profile = profile or profile_hint
    mode = mode or "quick"
    if profile is None:
        conflicts.append("select_profile")
        return plan
    if registered and (
        args.profile not in (None, profile) or args.mode not in (None, mode)
    ):
        conflicts.append("existing_profile_or_mode")
        return plan
    component: str | None
    if registered and args.gate_config is None:
        cwd = {gate.cwd for gate in registered.gates.values() if gate is not None}
        component = next(iter(cwd)) if len(cwd) == 1 else "."
        if requested_component is not None and requested_component != component:
            conflicts.append("existing_gate_component")
            return plan
    else:
        component = requested_component or _component(
            root, args, stacks.get(profile, [])
        )
    if component is None and args.interactive:
        component = _select("Componente", tuple(stacks[profile]), None)
    if component is None and args.gate_config is None:
        conflicts.append("select_component")
        return plan
    component = component or "."
    if args.interactive and args.agent is None:
        selected = _select("Instalar skills", (*SKILL_DIRS, "nenhum"), "nenhum")
        args.agent = [] if selected == "nenhum" else [selected]
    if args.skill and not args.agent:
        conflicts.append("select_skill_client")
        return plan
    if (
        args.interactive
        and args.routing_agent is None
        and not existing(root, ROUTING_PATH)
    ):
        route = _select(
            "Agente padrão do roteamento", (*SKILL_DIRS, "herdar"), "herdar"
        )
        args.routing_agent = None if route == "herdar" else route
    if (
        args.interactive
        and args.max_project_workers is None
        and not existing(root, POLICY_PATH)
    ):
        cap = _select(
            "Limite local de workers", ("0", "1", "2", "3", "4", "herdar"), "herdar"
        )
        args.max_project_workers = None if cap == "herdar" else int(cap)

    gates = (
        _available_gates(root, profile, component)
        if automatic and registered is None
        else _gates(root, profile, component, args.gate_config)
    )
    resources = bootstrap_files(
        root, profile, mode, args.with_context, version, gate_override=gates
    )
    _plan_generated_ignore(root, resources, diagnostics)
    planned_config = parse_config(resources[CONFIG_PATH], version)
    if registered and args.gate_config and registered.gates != planned_config.gates:
        conflicts.append("existing_gate_config")
        return plan
    route_data = _routing(args)
    requested_limits = _limits(args)
    current_limits = load_policy(root)
    if requested_limits:
        Policy(**(asdict(current_limits) | requested_limits))
    if requested_limits and root != admission_policy_root(root):
        conflicts.append("admission_requires_primary_worktree")
    skills = _skill_choices(profile, mode, args.skill)
    compare_paths = set()
    if route_data is not None:
        resources[ROUTING_PATH] = route_data
        compare_paths.add(ROUTING_PATH)
    if requested_limits:
        resources[POLICY_PATH] = yaml.safe_dump(
            requested_limits, sort_keys=False
        ).encode()
        compare_paths.add(POLICY_PATH)
    for client in dict.fromkeys(args.agent or ()):
        for skill in skills:
            path = destination(f"{SKILL_DIRS[client]}/{skill}/SKILL.md")
            resources[path] = resource("skills", skill, "SKILL.md").read_bytes()
            compare_paths.add(path)

    def verify_existing(path: PurePosixPath) -> None:
        if path == CONFIG_PATH:
            current = _registered_config(root, version)
            if current is None or current.profile != profile or current.mode != mode:
                raise HarnessError("Perfil ou workflow mudou durante a adoção.")
            if args.gate_config and current.gates != planned_config.gates:
                raise HarnessError(
                    "Os gates existentes divergem do mapeamento solicitado."
                )

    preview = install(
        root,
        resources,
        True,
        compare_paths=compare_paths,
        verify_existing=verify_existing,
    )
    conflicts += [name for name, status in preview.items() if status == "conflito"]
    routing, routing_conflict = _routing_verification(root, args)
    orca, legacy_conflict = _orca_verification(root, args)
    conflicts.extend(item for item in (routing_conflict, legacy_conflict) if item)
    if routing == "deferred":
        routing = str(orca.get("routing", routing))
    if (
        profile == "java"
        and args.gate_config is None
        and not (root / component / "pom.xml").is_file()
    ):
        diagnostics.append("java_profile_uses_maven_review_gates")
    if not any(
        gate is not None and gate.required
        for gate in (registered or planned_config).gates.values()
    ):
        diagnostics.append("configure_required_gates")
    plan.update(
        profile=profile,
        mode=mode,
        component=component,
        skills={
            "suggested": _skill_choices(profile, mode, None),
            "selected": skills if args.agent else [],
            "agents": list(dict.fromkeys(args.agent or ())),
        },
        routing={
            "path": str(ROUTING_PATH),
            "selected": args.routing_agent,
            "verification": routing if args.routing_agent else None,
            "exists": existing(root, ROUTING_PATH),
        },
        admission={
            "path": str(POLICY_PATH),
            "current": asdict(current_limits),
            "requested": requested_limits,
        },
        gates=_describe_gates(registered or planned_config, root),
        orca=orca,
        files=preview,
    )
    if args.dry_run or conflicts:
        return plan
    if args.interactive:
        print(json.dumps(plan, ensure_ascii=False, indent=2), file=sys.stderr)
        if _select("Aplicar plano", ("sim", "não"), "não") != "sim":
            plan["applied"] = False
            return plan
    applied_files = install(
        root,
        resources,
        False,
        compare_paths=compare_paths,
        verify_existing=verify_existing,
    )
    plan["files"] = applied_files
    conflicts += [
        name for name, status in applied_files.items() if status == "conflito"
    ]
    plan["applied"] = not conflicts
    return plan
