import argparse
import json
import shutil
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from time import monotonic

from .config import (
    CONFIG_NAME,
    GATE_NAMES,
    MODES,
    PROFILES,
    SCHEMA_VERSION,
    read_config,
)
from .continuity_command import add_continuity_parsers, run_continuity
from .event_producers import record_event
from .files import destination, existing
from .gates import check, validated_directory
from .installation import SKILL_DIRS, bootstrap, install, resource
from .orca import Orca, OrcaError
from .orca_command import add_orca_parser, run_orca
from .project import HarnessError, project_root
from .update import add_update_parser, update


def cli(version_pin: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harness", description="Engineering Harness")
    parser.add_argument("--version", action="version", version=f"harness {version_pin}")
    parser.add_argument("--project", type=Path, default=Path.cwd(), metavar="CAMINHO")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="adota o Harness em um repositório Git")
    init.add_argument("--profile", choices=PROFILES)
    init.add_argument("--mode", choices=MODES)
    init.add_argument("--with-context", action="store_true")
    init.add_argument("--dry-run", action="store_true")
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
    add_continuity_parsers(commands)
    add_orca_parser(commands)
    add_update_parser(commands)
    return parser


def print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def print_install(results: dict[str, str]) -> int:
    for path, status in results.items():
        print(f"{status}: {path}")
    return 2 if "conflito" in results.values() else 0


def skills_command(args: argparse.Namespace) -> int:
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
    if args.command == "skills":
        return skills_command(args)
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
        return print_install(
            bootstrap(
                root, args.profile, args.mode, args.with_context, args.dry_run, pin
            )
        )
    if args.command == "doctor" and not existing(root, destination(CONFIG_NAME)):
        print_json({"root": str(root), "harness_version": pin, "configured": False})
        return 0
    config = read_config(root, pin)
    if args.command == "orca":
        return run_orca(args, root, config, print_json)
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
        print(
            resource("workflows", f"{config.mode}.md").read_text(encoding="utf-8"),
            end="",
        )
        return 0
    if args.command == "check":
        started = monotonic()
        record_event(root, "validation_started", source="harness", gate=args.gate)
        try:
            code, results = check(root, config, args.gate, args.json)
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
    return run_continuity(args, root, config, print_json)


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
