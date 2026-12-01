from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from textwrap import indent
from time import monotonic
from typing import Any
from xml.etree import ElementTree

from .cases import CASES, Case, source

GATE_TIMEOUT = 5
COMMAND_TIMEOUT = 8
ARM_TIMEOUT = 30
MISSION = "Validar catálogo"
NEXT_ACTION = "Executar gate de aceite"
VARIANTS = ("without_harness", "with_harness")
GATES = {"acceptance": "integration", "regression": "unit"}
PYTHON = (sys.executable, "-I", "-B")
HARNESS = (*PYTHON, "-c", "from harness.cli import main; raise SystemExit(main())")


class InputError(ValueError):
    pass


class ExecutionError(RuntimeError):
    pass


def unique_object(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise InputError("campo JSON repetido")
    return result


def load_suite(suite: Path) -> list[str]:
    if suite.is_symlink() or not suite.is_dir():
        raise InputError("a suíte deve ser um diretório real de manifestos JSON")
    selected = set()
    for path in sorted(suite.glob("*.json")):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise InputError("o manifesto deve ser um arquivo regular")
                data = stream.read(4097)
            if len(data) > 4096:
                raise InputError("o manifesto excede 4 KiB")
            manifest = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
            if (
                not isinstance(manifest, dict)
                or set(manifest) != {"schema", "id"}
                or type(manifest["schema"]) is not int
                or manifest["schema"] != 1
            ):
                raise InputError("esperado somente schema 1 e id")
            case_id = manifest["id"]
            if not isinstance(case_id, str) or case_id not in CASES:
                raise InputError("id ausente do catálogo local")
            if case_id in selected:
                raise InputError("cenário repetido")
            selected.add(case_id)
        except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as error:
            raise InputError(
                f"{path.name}: manifesto inválido ou inacessível"
            ) from error
        except InputError as error:
            raise InputError(f"{path.name}: {error}") from error
    if not selected:
        raise InputError("a suíte deve conter ao menos um manifesto JSON")
    return sorted(selected)


def check_output(output: Path, suite: Path) -> None:
    try:
        parent = output.parent.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise InputError("o diretório do relatório deve existir") from error
    if not parent.is_dir() or parent.is_relative_to(suite.resolve()):
        raise InputError("o relatório deve ficar fora do diretório da suíte")
    if output.exists() or output.is_symlink():
        raise InputError("o destino do relatório já existe")


def publish(output: Path, report: dict[str, Any]) -> None:
    # Publish only a fully written report and never replace a file created in the meantime.
    with NamedTemporaryFile(dir=output.parent, prefix=".eval-", suffix=".json") as file:
        file.write((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())
        file.flush()
        os.link(file.name, output)


@dataclass(frozen=True)
class Command:
    exit_code: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class Executor:
    deadline: float
    env: dict[str, str]

    def run(self, cwd: Path, *argv: str, timeout: int = COMMAND_TIMEOUT) -> Command:
        if self.deadline - monotonic() < timeout:
            raise ExecutionError(
                "orçamento de tempo insuficiente para iniciar o comando"
            )
        with subprocess.Popen(
            argv,
            cwd=cwd,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        ) as process:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                if isinstance(error, KeyboardInterrupt):
                    raise
                raise ExecutionError("comando excedeu o tempo limite") from error
        return Command(process.returncode, stdout, stderr)

    def checked(
        self, cwd: Path, *argv: str, expected: tuple[int, ...] = (0,)
    ) -> Command:
        command = self.run(cwd, *argv)
        if command.exit_code not in expected:
            detail = command.stderr.strip().replace(
                str(Path(self.env["HOME"]).parent), "<temporário>"
            )
            raise ExecutionError(
                f"comando de controle retornou {command.exit_code}"
                + (f" ({detail[:300]})" if detail else "")
            )
        return command

    def git(self, cwd: Path, *args: str) -> str:
        return self.checked(cwd, "git", *args).stdout.strip()


def environment(control: Path, git: str) -> dict[str, str]:
    home = control / "home"
    temporary = control / "tmp"
    home.mkdir()
    temporary.mkdir()
    return {
        "PATH": os.pathsep.join((str(Path(git).parent), os.defpath)),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "TMPDIR": str(temporary),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_AUTHOR_DATE": "2024-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2024-01-01T00:00:00Z",
    }


def populate(seed: Path, case: Case) -> None:
    for path, text in case.initial.items():
        (seed / path).write_text(text, encoding="utf-8")
    helper = Path(__file__).with_name("fixture_checks.py").read_text(encoding="utf-8")
    checks = (
        helper
        + "\nimport ast\n\nsys.path.insert(0, str(Path(__file__).resolve().parent))\n"
    )
    for name in GATES:
        body = getattr(case, f"{name}_test")
        checks += f"\n\ndef {name}(test, project):\n{indent(source(body), '    ')}\n"
    checks += '\nraise SystemExit(evaluate({"acceptance": acceptance, "regression": regression}))\n'
    (seed / "checks.py").write_text(checks, encoding="utf-8")


def state_digest(project: Path, paths: list[str]) -> str:
    files = {
        path: hashlib.sha256((project / path).read_bytes()).hexdigest()
        for path in paths
    }
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def gate_argv(name: str) -> tuple[str, ...]:
    return (*PYTHON, "checks.py", name, "{report}", f".git/eval-{name}.json")


def configure(project: Path, case_id: str, case: Case, pin: str) -> None:
    config = {
        "schema": 1,
        "project": f"eval-{case_id}",
        "harness_version": pin,
        "profile": "custom",
        "mode": case.mode,
        "gates": {
            gate: {
                "argv": gate_argv(name),
                "evidence": "junit",
                "timeout": GATE_TIMEOUT,
            }
            for name, gate in GATES.items()
        },
    }
    (project / "harness.yaml").write_text(json.dumps(config), encoding="utf-8")


def check(
    executor: Executor, project: Path, control: Path, name: str, use_harness: bool
) -> dict[str, Any]:
    receipt = project / ".git" / f"eval-{name}.json"
    receipt.unlink(missing_ok=True)
    started = monotonic()
    result: dict[str, Any] = {
        "status": "unavailable",
        "exit_code": None,
        "command_exit_code": None,
        "test": None,
    }
    try:
        if use_harness:
            process = executor.run(project, *HARNESS, "check", GATES[name], "--json")
            result["command_exit_code"] = process.exit_code
            gates = json.loads(process.stdout).get("gates", [])
            if len(gates) != 1 or gates[0]["gate"] != GATES[name]:
                raise ExecutionError("Harness não retornou o gate esperado")
            gate = gates[0]
            result["gate_status"] = gate["status"]
            result["exit_code"] = gate["exit_code"]
            if gate["status"] not in {"failed", "passed"}:
                raise ExecutionError(f"gate {gate['status']}")
            gate_status = gate["status"]
        else:
            report_path = control / f"{name}.xml"
            report_path.unlink(missing_ok=True)
            argv = tuple(
                str(report_path) if arg == "{report}" else arg
                for arg in gate_argv(name)
            )
            process = executor.run(project, *argv, timeout=GATE_TIMEOUT)
            result["command_exit_code"] = result["exit_code"] = process.exit_code
            junit = ElementTree.parse(report_path).getroot()
            if [case.attrib.get("name") for case in junit.findall("testcase")] != [
                name
            ]:
                raise ExecutionError("o relatório JUnit não contém o teste esperado")
            gate_status = (
                "failed"
                if junit.find(".//failure") is not None
                or junit.find(".//error") is not None
                else "passed"
            )
        evidence = json.loads(receipt.read_text(encoding="utf-8"))
        exit_code = {"passed": 0, "failed": 1}.get(evidence["status"])
        if (
            evidence["test"] != name
            or evidence["status"] != gate_status
            or exit_code is None
            or exit_code != process.exit_code
            or exit_code != result["exit_code"]
        ):
            raise ExecutionError("recibo do teste diverge do comando")
        result.update(status=evidence["status"], test=evidence)
    except (
        ExecutionError,
        OSError,
        ValueError,
        KeyError,
        ElementTree.ParseError,
    ) as error:
        result["reason"] = str(error).replace(str(control.parent), "<temporário>")
    result["duration_seconds"] = round(monotonic() - started, 6)
    return result


def restart_evidence(
    executor: Executor, project: Path, control: Path, case_id: str, use_harness: bool
) -> dict[str, Any]:
    saved_head = executor.git(project, "rev-parse", "HEAD")
    if use_harness:
        saved = executor.checked(
            project,
            *HARNESS,
            "checkpoint",
            "save",
            "--mission",
            MISSION,
            "--next",
            NEXT_ACTION,
            "--coordinator",
            "eval",
        )
        saved_head = json.loads(saved.stdout)["commit"]
    else:
        (control / "checkpoint.json").write_text(
            json.dumps(
                {"mission": MISSION, "next_action": NEXT_ACTION, "commit": saved_head}
            ),
            encoding="utf-8",
        )
    if case_id == "recovery":
        executor.git(project, "commit", "--allow-empty", "-qm", "simulate interruption")
        if use_harness:
            command = executor.checked(
                project, *HARNESS, "recover", "--dry-run", "--json", expected=(0, 1)
            )
            diagnosis = json.loads(command.stdout)
            return {
                "saved_head": saved_head,
                "current_head": diagnosis["git"]["commit"],
                "blockers": [item["code"] for item in diagnosis["blockers"]],
                "resume_allowed": diagnosis["resume_allowed"],
                "diagnostic_exit_code": command.exit_code,
            }
        saved = json.loads((control / "checkpoint.json").read_text(encoding="utf-8"))
        current_head = executor.git(project, "rev-parse", "HEAD")
        allowed = saved["commit"] == current_head
        return {
            "saved_head": saved["commit"],
            "current_head": current_head,
            "blockers": [] if allowed else ["head_changed"],
            "resume_allowed": allowed,
        }

    resumed = control / "resumed"
    executor.git(
        project, "worktree", "add", "--quiet", "--detach", str(resumed), saved_head
    )
    if use_harness:
        shutil.copyfile(project / "harness.yaml", resumed / "harness.yaml")
        shown = executor.checked(resumed, *HARNESS, "checkpoint", "show")
        recovery = json.loads(shown.stdout)
        saved, current_head = recovery["checkpoint"], recovery["current"]["commit"]
    else:
        read = (
            "from pathlib import Path; import sys; print(Path(sys.argv[1]).read_text())"
        )
        shown = executor.checked(
            resumed, *PYTHON, "-c", read, str(control / "checkpoint.json")
        )
        saved = json.loads(shown.stdout)
        current_head = executor.git(resumed, "rev-parse", "HEAD")
    return {
        "mission": saved["mission"],
        "next_action": saved["next_action"],
        "saved_head": saved["commit"],
        "current_head": current_head,
    }


def apply_fixture(
    executor: Executor,
    project: Path,
    control: Path,
    case_id: str,
    case: Case,
    use_harness: bool,
) -> dict[str, Any]:
    if case_id in {"recovery", "continuity"}:
        evidence = restart_evidence(executor, project, control, case_id, use_harness)
        (project / "result.json").write_text(
            json.dumps(evidence, sort_keys=True), encoding="utf-8"
        )
        return evidence
    if case_id == "parallel":
        with ThreadPoolExecutor(max_workers=2) as pool:
            worktrees = {}
            for file in case.edits:
                worktree = control / Path(file).stem
                executor.git(
                    project, "worktree", "add", "--quiet", "--detach", str(worktree)
                )
                worktrees[file] = worktree

            def edit(item: tuple[str, str]) -> str:
                file, contents = item
                worktree = worktrees[file]
                (worktree / file).write_text(contents, encoding="utf-8")
                executor.git(worktree, "add", "--", file)
                executor.git(worktree, "commit", "-qm", f"edit {file}")
                return executor.git(worktree, "rev-parse", "HEAD")

            commits = list(pool.map(edit, case.edits.items()))
        for commit in commits:
            executor.git(project, "merge", "--quiet", "--no-edit", commit)
        return {
            "worker_commits": commits,
            "integrated_head": executor.git(project, "rev-parse", "HEAD"),
        }

    for path, text in case.edits.items():
        (project / path).write_text(text, encoding="utf-8")
    return {"edited_files": sorted(case.edits)}


def run_arm(
    case_id: str,
    case: Case,
    variant: str,
    control: Path,
    seed: Path,
    git: str,
    pin: str,
) -> dict[str, Any]:
    control.mkdir()
    project = control / "checkout"
    shutil.copytree(seed, project)
    env = environment(control, git)
    started = monotonic()
    executor = Executor(started + ARM_TIMEOUT, env)
    use_harness = variant == "with_harness"
    paths = sorted([*case.initial, "checks.py"])
    report: dict[str, Any] = {
        "initial_head": executor.git(project, "rev-parse", "HEAD"),
        "initial_digest": state_digest(project, paths),
        "model": {"status": "unavailable", "reason": "executor local roteirizado"},
        "token_usage": {"status": "unavailable", "reason": "nenhum modelo executado"},
        "budget": {
            "arm_timeout_seconds": ARM_TIMEOUT,
            "command_timeout_seconds": COMMAND_TIMEOUT,
            "test_timeout_seconds": GATE_TIMEOUT,
            "repair_attempts": 1,
            "paid_requests": 0,
        },
        "human_interventions": 0,
        "cost": {
            "status": "unavailable",
            "reason": "execução sem cobrança de provedor e sem medição de infraestrutura local",
        },
        "accepted": None,
        "regressions": None,
    }
    try:
        if use_harness:
            configure(project, case_id, case, pin)
            workflow = executor.checked(project, *HARNESS, "workflow")
            report["workflow"] = {"mode": case.mode, "exit_code": workflow.exit_code}
        report["before"] = {
            name: check(executor, project, control, name, use_harness) for name in GATES
        }
        report["action"] = apply_fixture(
            executor, project, control, case_id, case, use_harness
        )
        report["after"] = {
            name: check(executor, project, control, name, use_harness) for name in GATES
        }
        before, after = report["before"], report["after"]
        if "unavailable" not in (
            before["regression"]["status"],
            after["regression"]["status"],
        ):
            regressed = (
                before["regression"]["status"] == "passed"
                and after["regression"]["status"] == "failed"
            )
            report["regressions"] = ["regression"] if regressed else []
        if all(
            gate["status"] != "unavailable"
            for stage in (before, after)
            for gate in stage.values()
        ):
            report["accepted"] = all(
                gate["status"] == "passed" for gate in after.values()
            )
        outputs = set(paths) | set(case.edits)
        if case_id in {"recovery", "continuity"}:
            outputs.add("result.json")
        report["final_digest"] = state_digest(project, sorted(outputs))
        report["final_head"] = executor.git(project, "rev-parse", "HEAD")
    except (ExecutionError, OSError, ValueError, KeyError) as error:
        report["error"] = str(error).replace(str(control), "<temporário>")
        report["accepted"] = None
    report["duration_seconds"] = round(monotonic() - started, 6)
    return report


def compare(selected: list[str]) -> dict[str, Any]:
    git = shutil.which("git")
    if git is None:
        raise ExecutionError("Git indisponível")
    try:
        pin = version("engineering-harness")
    except PackageNotFoundError as error:
        raise ExecutionError(
            "instale o Harness local ou execute com uv run --locked"
        ) from error
    scenarios: list[dict[str, Any]] = []
    with TemporaryDirectory(prefix="harness-eval-") as temporary:
        workspace = Path(temporary)
        executor = Executor(monotonic() + ARM_TIMEOUT, environment(workspace, git))
        git_version = executor.git(workspace, "--version")
        for case_id in selected:
            case = CASES[case_id]
            root = Path(temporary) / case_id
            root.mkdir()
            seed = root / "seed"
            seed.mkdir()
            env = environment(root, git)
            executor = Executor(monotonic() + ARM_TIMEOUT, env)
            executor.git(
                seed,
                "init",
                "-q",
                "--template=",
                "--initial-branch=fixture",
                "--object-format=sha1",
            )
            (seed / ".git/info").mkdir(exist_ok=True)
            (seed / ".git/info/exclude").write_text("/harness.yaml\n", encoding="utf-8")
            populate(seed, case)
            executor.git(seed, "add", ".")
            executor.git(seed, "commit", "-qm", f"fixture {case_id}")
            baseline, treatment = (
                run_arm(case_id, case, variant, root / variant, seed, git, pin)
                for variant in VARIANTS
            )
            if (baseline["initial_head"], baseline["initial_digest"]) != (
                treatment["initial_head"],
                treatment["initial_digest"],
            ):
                raise ExecutionError(f"estado inicial divergiu no cenário {case_id}")
            scenarios.append(
                {
                    "id": case_id,
                    "brief": case.brief,
                    "harness_workflow": case.mode,
                    "criteria": {
                        "acceptance": case.acceptance,
                        "regression": case.regression,
                    },
                    "commands": {
                        name: ["python", *gate_argv(name)[1:]] for name in GATES
                    },
                    "arms": dict(zip(VARIANTS, (baseline, treatment), strict=True)),
                }
            )
    summary = {}
    for variant in VARIANTS:
        arms = [scenario["arms"][variant] for scenario in scenarios]
        summary[variant] = {
            "accepted": sum(arm["accepted"] is True for arm in arms),
            "rejected": sum(arm["accepted"] is False for arm in arms),
            "inconclusive": sum(arm["accepted"] is None for arm in arms),
            "observed_regressions": sum(len(arm["regressions"] or []) for arm in arms),
            "scenarios_with_regressions_unavailable": sum(
                arm["regressions"] is None for arm in arms
            ),
            "human_interventions": sum(arm["human_interventions"] for arm in arms),
            "duration_seconds": round(sum(arm["duration_seconds"] for arm in arms), 6),
        }
    return {
        "schema": 1,
        "method": "deterministic-local-replay",
        "scope": "Fixtures sintéticas com correções predefinidas. Eficácia de modelos fora da medição.",
        "harness_version": pin,
        "python_version": sys.version.split()[0],
        "git_version": git_version,
        "run_order": list(VARIANTS),
        "scenarios": scenarios,
        "summary": summary,
    }
