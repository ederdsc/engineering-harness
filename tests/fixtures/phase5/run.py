"""Run the Phase 5 pilot projects against the locked Harness checkout."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import yaml

FIXTURES = Path(__file__).resolve().parent
HARNESS = FIXTURES.parents[2]
IGNORED = ("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache")


class Pilot:
    def __init__(self, directory: Path, mode: str, variant: str) -> None:
        self.directory = directory
        self.mode = mode
        self.variant = variant
        self.project = directory / mode
        self.fixture = FIXTURES / mode
        self.env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("GIT_", "ORCA_", "HARNESS_"))
        }
        self.env.update(
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            ORCA_CLI_COMMAND=str(directory / "unavailable-orca"),
            HARNESS_COORDINATOR="phase5-pilot",
            TMPDIR=str(directory),
            XDG_CONFIG_HOME=str(directory / "config"),
            XDG_STATE_HOME=str(directory / "state"),
        )
        self.evidence: dict[str, Any] = {"mode": mode, "variant": variant}

    def invoke(
        self, command: list[str], *accepted: int
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            command,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
        if result.returncode not in (accepted or (0,)):
            raise subprocess.CalledProcessError(
                result.returncode, command, result.stdout, result.stderr
            )
        return result

    def git(self, directory: Path, *args: str) -> str:
        return self.invoke(
            [
                "git",
                "-C",
                str(directory),
                "-c",
                "user.name=Harness Pilot",
                "-c",
                "user.email=pilot@example.invalid",
                *args,
            ]
        ).stdout.strip()

    def harness(
        self, directory: Path, *args: str, accepted: tuple[int, ...] = (0,)
    ) -> subprocess.CompletedProcess[str]:
        return self.invoke(["harness", "--project", str(directory), *args], *accepted)

    def record(
        self, key: str, directory: Path, *args: str, accepted: tuple[int, ...] = (0,)
    ) -> dict[str, Any]:
        command = self.harness(directory, *args, accepted=accepted)
        payload = json.loads(command.stdout)
        self.evidence[key] = {"exit_code": command.returncode, "result": payload}
        return payload

    def adopt(self) -> None:
        self.project.mkdir()
        self.git(self.project, "init", "-q", "-b", "main")
        version = (
            self.harness(self.project, "--version")
            .stdout.strip()
            .removeprefix("harness ")
        )
        options = ("--profile", "python", "--mode", self.mode)
        self.harness(self.project, "init", *options)
        path = self.project / "harness.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["gates"] = yaml.safe_load(
            (self.fixture / "gates.yaml").read_text(encoding="utf-8")
        )
        path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        (self.project / ".gitignore").write_text(
            "".join(f"{name}/\n" for name in IGNORED), encoding="utf-8"
        )
        self.evidence["harness_version"] = version
        self.evidence["harness_revision"] = self.git(HARNESS, "rev-parse", "HEAD")
        self.evidence["harness_checkout_dirty"] = bool(
            self.git(HARNESS, "status", "--porcelain")
        )
        self.record("config", self.project, "config")
        self.evidence["workflow"] = self.harness(
            self.project, "workflow"
        ).stdout.splitlines()[0]
        self.commit(self.project, "Adopt Harness")

    def commit(self, directory: Path, message: str) -> str:
        self.git(directory, "add", "--all")
        self.git(directory, "commit", "-qm", message)
        return self.git(directory, "rev-parse", "HEAD")

    def implement(self, directory: Path) -> str:
        shutil.copytree(
            self.fixture,
            directory,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(*IGNORED, "gates.yaml"),
        )
        if self.variant == "red":
            if self.mode == "quick":
                path = directory / "test_totals.py"
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(
                        '\n\npytestmark = pytest.mark.skip(reason="No tests executed")\n'
                    )
            else:
                path = directory / "inventory/service.py"
                source = path.read_text(encoding="utf-8")
                update = '        database.execute("UPDATE stock SET available = ?", (left,))\n'
                if source.count(update) != 1:
                    raise ValueError(
                        "A mutação do piloto deve atingir uma única escrita de estoque."
                    )
                path.write_text(
                    source.replace(update, update + "        database.commit()\n"),
                    encoding="utf-8",
                )
        return self.commit(directory, "Implement pilot")

    def gate(self, key: str, directory: Path, gate: str) -> int:
        self.record(key, directory, "check", gate, "--json", accepted=(0, 1, 2))
        return self.evidence[key]["exit_code"]

    def run(self) -> int:
        self.adopt()
        if self.mode == "quick":
            self.evidence["commit"] = self.implement(self.project)
            return self.gate("check", self.project, "unit")
        if self.mode == "feature":
            return self.feature()
        return self.engineering()

    def feature(self) -> int:
        candidate = self.directory / "feature-worktree"
        base = self.git(self.project, "rev-parse", "HEAD")
        self.git(self.project, "worktree", "add", "-qb", "feature", str(candidate))
        commit = self.implement(candidate)
        self.git(candidate, "diff", "--check", base, commit)
        self.evidence["git"] = {
            "base": base,
            "candidate": commit,
            "diff_check_exit_code": 0,
        }
        if code := self.gate("check", candidate, "all"):
            return code
        self.git(self.project, "merge", "--ff-only", "feature")
        self.evidence["git"]["integrated"] = self.git(self.project, "rev-parse", "HEAD")
        return self.gate("integrated_check", self.project, "all")

    def engineering(self) -> int:
        commit = self.implement(self.project)
        self.evidence["commit"] = commit
        self.record(
            "plan",
            self.project,
            "orca",
            "plan",
            "--spec",
            str(self.project / "review.yaml"),
            "--json",
        )
        code = self.gate("check", self.project, "all")
        if code:
            self.record("status", self.project, "status", "--json")
            return code

        detached = self.directory / "engineering-worktree"
        self.git(
            self.project, "worktree", "add", "-q", "--detach", str(detached), commit
        )
        checkpoint = self.record(
            "checkpoint",
            self.project,
            "checkpoint",
            "save",
            "--mission",
            "Validar reservas atômicas",
            "--next",
            "Conferir estoque após falha no registro",
            "--requirement",
            "Estoque e registro na mesma transação",
            "--decision",
            "Usar SQLite isolado e reservar em uma transação",
            "--evidence",
            "harness check all --json",
        )
        self.record("shared_checkpoint", detached, "checkpoint", "show")

        drift = detached / "pending.txt"
        drift.write_text("alteração pendente no worktree\n", encoding="utf-8")
        self.record(
            "blocked_recovery",
            self.project,
            "recover",
            "--dry-run",
            "--json",
            accepted=(1,),
        )
        drift.unlink()
        self.record("recovery", self.project, "recover", "--dry-run", "--json")
        self.record(
            "acknowledgment",
            self.project,
            "recover",
            "--apply",
            "--expect-revision",
            str(checkpoint["revision"]),
            "--json",
        )
        self.record("status", self.project, "status", "--json")
        self.record("report", self.project, "report", "--format", "json")
        markdown = self.harness(self.project, "report", "--format", "markdown")
        self.evidence["markdown"] = {
            "exit_code": markdown.returncode,
            "result": markdown.stdout,
        }
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("quick", "feature", "engineering"))
    parser.add_argument("variant", choices=("green", "red"), nargs="?", default="green")
    parser.add_argument("--prepare-orca", type=Path)
    args = parser.parse_args()
    if args.mode == "feature" and args.variant == "red":
        parser.error("O piloto Feature tem apenas a variante green.")
    if args.prepare_orca is not None:
        if (args.mode, args.variant) != ("engineering", "green"):
            parser.error("--prepare-orca exige o piloto Engineering verde.")
        root = args.prepare_orca.resolve(strict=True)
        if not root.name.startswith("harness-orca-smoke.") or any(root.iterdir()):
            parser.error("Use um diretório temporário vazio harness-orca-smoke.*.")
        pilot = Pilot(root, args.mode, args.variant)
        pilot.adopt()
        pilot.implement(pilot.project)
        code = pilot.gate("check", pilot.project, "all")
        checkout = root / "checkout"
        pilot.project.rename(checkout)
        print(
            json.dumps(
                {**pilot.evidence, "checkout": str(checkout)},
                ensure_ascii=False,
                indent=2,
            )
        )
        return code
    with TemporaryDirectory(prefix="harness-phase5-") as temporary:
        pilot = Pilot(Path(temporary).resolve(), args.mode, args.variant)
        try:
            code = pilot.run()
        except subprocess.CalledProcessError as error:
            print(error, error.stdout, error.stderr, sep="\n", file=sys.stderr)
            code = 2
        print(json.dumps(pilot.evidence, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
