import argparse
import json
import shutil
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from .checkpoint import read_checkpoint, save_checkpoint, worktree_state
from .config import (
    CONFIG_NAME,
    GATE_NAMES,
    MODES,
    PROFILES,
    SCHEMA_VERSION,
    read_config,
    text,
)
from .files import destination, existing
from .gates import check, validated_directory
from .installation import bootstrap, install, resource
from .orca_command import add_orca_parser, run_orca
from .project import HarnessError, common_dir, project_root

SKILL_DIRS = {
    "codex": ".agents/skills",
    "claude": ".claude/skills",
    "opencode": ".opencode/skills",
}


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
    commands.add_parser("doctor", help="inspeciona pré-requisitos sem executar gates")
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
    checkpoint = commands.add_parser(
        "checkpoint", help="lê ou salva o checkpoint local"
    )
    checkpoint_commands = checkpoint.add_subparsers(dest="action", required=True)
    checkpoint_commands.add_parser("show")
    save = checkpoint_commands.add_parser("save")
    save.add_argument("--mission", required=True)
    save.add_argument("--next", dest="next_action", required=True)
    save.add_argument("--coordinator")
    save.add_argument("--evidence", action="append", default=[])
    save.add_argument("--blocker", action="append", default=[])
    save.add_argument("--expect-revision", type=int)
    add_orca_parser(commands)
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
            print_json(data)
            return int(bool(missing))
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
        code, results = check(root, config, args.gate, args.json)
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
    if args.action == "show":
        checkpoint = read_checkpoint(common_dir(root), config.project)
        if checkpoint is None:
            print_json({"checkpoint": None})
            return 1
        current = worktree_state(root)
        print_json(
            {
                "checkpoint": checkpoint,
                "current": current,
                "same_git_summary": all(
                    value == checkpoint.get(key) for key, value in current.items()
                ),
            }
        )
        return 0
    print_json(
        save_checkpoint(
            root,
            config.project,
            text(args.mission, "mission"),
            text(args.next_action, "next"),
            args.coordinator,
            args.evidence,
            args.blocker,
            args.expect_revision,
        )
    )
    return 0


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
