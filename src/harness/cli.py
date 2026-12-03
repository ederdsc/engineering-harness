import argparse
import json
import shutil
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from time import monotonic

from .adoption import add_guided_arguments, guided_init, require_guided_options
from .bootstrap import add_bootstrap_parser, run_bootstrap
from .config import (
    CONFIG_NAME,
    GATE_NAMES,
    MODES,
    PROFILES,
    SCHEMA_VERSION,
    read_config,
)
from .continuity_command import add_continuity_parsers, run_continuity
from .delegation import CAPABILITIES
from .event_producers import record_event
from .files import destination, existing
from .gates import check, validated_directory
from .installation import SKILL_DIRS, bootstrap, install, resource
from .missions import add_mission_parser, run_mission
from .modes import SIGNALS, add_mode_parser, mode_view, select_scope, set_mode
from .orca_command import add_orca_parser
from .project import HarnessError, project_root
from .quota import AGENTS
from .session import add_session_parser, authority, discover, guide
from .session import start as start_session
from .skill_registry import add_registry_commands, run_registry
from .update import add_update_parser, update
from .validation import Validation


def cli(version_pin: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harness", description="Engineering Harness")
    parser.add_argument("--version", action="version", version=f"harness {version_pin}")
    parser.add_argument("--project", type=Path, default=Path.cwd(), metavar="CAMINHO")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--mission-id")
    scope.add_argument("--workflow-run")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="adota o Harness em um repositório Git")
    init.add_argument("--profile", choices=PROFILES)
    init.add_argument("--mode", choices=MODES)
    init.add_argument("--with-context", action="store_true")
    init.add_argument("--dry-run", action="store_true")
    add_guided_arguments(init)
    doctor = commands.add_parser(
        "doctor", help="inspeciona pré-requisitos sem executar gates"
    )
    doctor.add_argument("--orca", action="store_true")
    commands.add_parser(
        "config", help="mostra configuração validada sem argumentos dos gates"
    )
    gate = commands.add_parser("check", help="executa quality gates")
    gate.add_argument("gate", choices=(*GATE_NAMES, "all"), default="all", nargs="?")
    gate.add_argument("--json", action="store_true")
    workflow = commands.add_parser("workflow", help="mostra o workflow selecionado")
    workflow.add_argument("mode", choices=MODES, nargs="?")
    skills = commands.add_parser("skills", help="lista ou instala skills do pacote")
    skill_commands = skills.add_subparsers(dest="action")
    skill_install = skill_commands.add_parser("install")
    skill_install.add_argument("--agent", choices=SKILL_DIRS, required=True)
    skill_install.add_argument("--dry-run", action="store_true")
    skill_install.add_argument("names", nargs="*")
    add_registry_commands(skill_commands)
    execution = commands.add_parser(
        "execution", help="planeja com capacidades observadas"
    )
    plan = execution.add_subparsers(dest="operation", required=True).add_parser("plan")
    plan.add_argument("--spec", type=Path, required=True)
    plan.add_argument("--capability", action="append", default=[], choices=CAPABILITIES)
    plan.add_argument("--concurrent", action="store_true")
    plan.add_argument("--independent-review", action="store_true")
    for bound in ("project-workers", "host-workers"):
        plan.add_argument("--" + bound, type=int)
    plan.add_argument("--active-isolations", "--worktrees", dest="isolations", type=int)

    route = commands.add_parser(
        "route", help="avalia o roteamento sem iniciar um agente"
    )
    route.add_argument("--role", required=True)
    route.add_argument("--agent", action="append", required=True, choices=AGENTS)
    for fact in ("complexity", "risk"):
        route.add_argument(
            "--" + fact, choices=("low", "medium", "high", "critical"), default="low"
        )
    add_continuity_parsers(commands)
    add_orca_parser(commands)
    add_update_parser(commands)
    add_mode_parser(commands)
    add_bootstrap_parser(commands)
    add_mission_parser(commands)
    add_session_parser(commands)
    return parser


def print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def print_install(results: dict[str, str]) -> int:
    for path, status in results.items():
        print(f"{status}: {path}")
    return 2 if "conflito" in results.values() else 0


def skills_command(args: argparse.Namespace) -> int:
    if args.action not in (None, "install"):
        return run_registry(args, print_json)
    catalog = {
        entry.name: entry for entry in resource("skills").iterdir() if entry.is_dir()
    }
    if args.action is None:
        print("\n".join(sorted(catalog)))
        return 0
    root = project_root(args.project)
    names = args.names or sorted(catalog)
    if set(names) - catalog.keys():
        raise HarnessError("A seleção contém skills ausentes do catálogo interno.")
    base = SKILL_DIRS[args.agent]
    contents = {
        destination(f"{base}/{name}/SKILL.md"): catalog[name]
        .joinpath("SKILL.md")
        .read_bytes()
        for name in names
    }
    return print_install(install(root, contents, args.dry_run, compare=True))


def run(args: argparse.Namespace, pin: str) -> int:
    if args.command == "bootstrap":
        return run_bootstrap(args)
    if args.command == "skills":
        return skills_command(args)
    if args.command == "session":
        if args.session_action == "guide":
            print(guide(), end="")
            return 0
        if args.session_action == "discover":
            print_json(discover(args.project, pin, args.provider, args.dispatch))
            return 0
        scope = select_scope(args.mission_id, args.workflow_run)
        print_json(start_session(args, args.project, pin, scope))
        return 0
    if args.command == "workflow" and args.mode:
        print(
            resource("workflows", f"{args.mode}.md").read_text(encoding="utf-8"), end=""
        )
        return 0
    root = project_root(args.project)
    if args.command == "update":
        print_json(update(root, pin, args))
        return 0
    if args.command == "init":
        require_guided_options(args)
        if args.guided:
            plan = guided_init(root, args, pin)
            print_json(plan)
            return 2 if plan["conflicts"] else 0
        return print_install(
            bootstrap(
                root, args.profile, args.mode, args.with_context, args.dry_run, pin
            )
        )
    if args.command == "doctor" and not existing(root, destination(CONFIG_NAME)):
        print_json({"root": str(root), "harness_version": pin, "configured": False})
        return 0
    if args.command == "status" and args.watch:
        from .continuity_command import watch_status

        scope = select_scope(args.mission_id, args.workflow_run)
        return watch_status(args, root, pin, scope)
    config = read_config(root, pin)
    if args.command == "mode":
        explicit = select_scope(
            args.mode_mission, args.mode_run_id, use_environment=False
        )
        scope = explicit or select_scope(args.mission_id, args.workflow_run)
        if args.mode_action == "set":
            if scope is None:
                raise HarnessError(
                    "Informe --mission ou --run para ajustar o workflow."
                )
            if authority(root)["role"] != "coordinator":
                raise HarnessError("A classificação da missão pertence ao coordenador.")
            facts = {
                key: value
                for key in ("complexity", "risk", *SIGNALS)
                if (value := getattr(args, key)) is not None
            }
            set_mode(root, config.project, scope, args.requested_mode, facts)
        print_json(mode_view(root, config.project, config.mode, scope))
        return 0
    scope = select_scope(args.mission_id, args.workflow_run)
    if args.command == "execution":
        from .delegation import execution_plan, read_brief

        counts = (args.project_workers, args.host_workers, args.isolations)
        if any(value is not None and value < 0 for value in counts):
            raise HarnessError(
                "Os totais observados devem ser iguais ou maiores que zero."
            )
        workflow = mode_view(root, config.project, config.mode, scope)
        plan = execution_plan(
            root,
            read_brief(args.spec),
            workflow["effective"],
            set(args.capability),
            independent=args.independent_review
            or workflow["facts"].get("independent_review", False),
            concurrent=args.concurrent,
            project_workers=args.project_workers,
            host_workers=args.host_workers,
            isolations=args.isolations,
        )
        print_json(plan)
        return int(plan["strategy"] is None)
    if args.command == "route":
        from .quota import provider_limits
        from .routing import RouteUnavailable, provider_catalog, resolve_route

        try:
            route_plan = resolve_route(
                root,
                role=args.role,
                complexity=args.complexity,
                risk=args.risk,
                available_agents=set(args.agent),
                catalog=lambda agent: provider_catalog(root, agent),
                unavailable={
                    row["agent"]: "backoff ativo do provedor"
                    for row in provider_limits(root)
                    if row["blocked"]
                },
            )
        except RouteUnavailable as error:
            print_json(
                {
                    "selection": None,
                    "alternatives": [asdict(row) for row in error.alternatives],
                }
            )
            return 1
        print_json(asdict(route_plan))
        return 0
    writes_continuity = (
        args.command == "checkpoint" and args.action in {"save", "import"}
    ) or (args.command == "recover" and args.apply)
    if writes_continuity and authority(root)["role"] != "coordinator":
        raise HarnessError(
            "Entregue as evidências ao coordenador pelo canal autorizado."
        )
    if args.command == "mission":
        if args.mission_action != "list" and authority(root)["role"] != "coordinator":
            raise HarnessError(
                "Devolva as evidências ao coordenador pelo canal autorizado."
            )
        print_json(run_mission(args, root, config, scope))
        return 0
    if args.command == "orca":
        from .orca_command import run_compatibility

        return run_compatibility(args, root, config, scope, print_json)
    if args.command in {"doctor", "config"}:
        data: dict[str, object] = {
            "root": str(root),
            "schema": SCHEMA_VERSION,
            "harness_version": pin,
            "profile": config.profile,
            "mode": config.mode,
            "configured": True,
        }
        if args.command == "doctor":
            from .admission import resource_snapshot

            missing = []
            for name, gate in config.gates.items():
                if gate is None or not gate.required:
                    continue
                cwd = validated_directory(root, gate, name)
                executable = (
                    str(cwd / gate.argv[0]) if "/" in gate.argv[0] else gate.argv[0]
                )
                if not cwd.is_dir() or not shutil.which(executable):
                    missing.append(name)
            data["missing_required_tools"] = missing
            data["resources"] = resource_snapshot(root)
            orca_ready = True
            if args.orca:
                from .orca import Orca, OrcaError

                try:
                    runtime = Orca(root).probe()
                    orca_ready = runtime.ready
                    data["orca"] = runtime.json()
                except OrcaError as error:
                    orca_ready = False
                    data["orca"] = {"ready": False, "reason": error.code}
            print_json(data)
            return int(bool(missing) or not orca_ready)
        data["gates"] = {
            name: {
                "required": gate.required,
                "timeout": gate.timeout,
                "evidence": gate.evidence,
            }
            if gate
            else None
            for name, gate in config.gates.items()
        }
        print_json(data)
        return 0
    if args.command == "workflow":
        effective = mode_view(root, config.project, config.mode, scope)["effective"]
        print(
            resource("workflows", f"{effective}.md").read_text(encoding="utf-8"),
            end="",
        )
        return 0
    if args.command == "check":
        started = monotonic()
        validation = Validation(root, config)
        record_event(root, "validation_started", source="harness", gate=args.gate)
        try:
            code, results = check(
                root, config, args.gate, args.json, observe=validation.observe
            )
        except (HarnessError, OSError):
            record_event(
                root,
                "validation_failed",
                source="harness",
                gate=args.gate,
                status="invalid_configuration",
                duration_seconds=monotonic() - started,
            )
            raise
        try:
            validation.save(args.gate, code)
        except (HarnessError, OSError):
            print("harness: recibo de validação indisponível.", file=sys.stderr)
        record_event(
            root,
            "validation_failed" if code else "validation_passed",
            source="harness",
            gate=args.gate,
            status="failed" if code else "passed",
            duration_seconds=monotonic() - started,
            gates=[asdict(result) for result in results],
        )
        if args.json:
            print_json(
                {
                    "schema": SCHEMA_VERSION,
                    "passed": not code,
                    "gates": [asdict(result) for result in results],
                }
            )
        else:
            for result in results:
                print(
                    f"{result.gate}: {result.status} ({result.duration_seconds:.4f}s)"
                )
        return code
    return run_continuity(args, root, config, print_json, scope=scope)


def main() -> int:
    pin = version("engineering-harness")
    args = cli(pin).parse_args()
    try:
        return run(args, pin)
    except (HarnessError, OSError) as error:
        message = (
            str(error)
            if isinstance(error, HarnessError)
            else "Falha de acesso a arquivo ou recurso."
        )
        if getattr(args, "json", False):
            print_json({"schema": SCHEMA_VERSION, "passed": False, "error": message})
        else:
            print(f"harness: {message}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
