from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import BinaryIO
from xml.etree import ElementTree

from .config import GATE_NAMES, Config, Gate
from .files import directory_fd
from .project import HarnessError

ENV_NAMES = {
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "TERM",
    "TMPDIR",
    "CI",
    "JAVA_HOME",
    "VIRTUAL_ENV",
    "CARGO_HOME",
    "RUSTUP_HOME",
    "SYSTEMROOT",
}
CARGO_COUNT = re.compile(
    rb"^test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed;", re.MULTILINE
)
MAVEN_COUNT = re.compile(
    rb"^\s*(?:\[INFO\]\s*)?Tests run: (\d+), Failures: (\d+), Errors: (\d+), Skipped: (\d+)",
    re.MULTILINE,
)
ANSI = re.compile(rb"\x1b\[[0-9;]*m")
MAX_EVIDENCE = 16 * 1024 * 1024


@dataclass(frozen=True)
class GateResult:
    gate: str
    status: str
    required: bool
    duration_seconds: float = 0
    exit_code: int | None = None


def environment() -> dict[str, str]:
    return {
        name: value
        for name, value in os.environ.items()
        if name in ENV_NAMES or name.startswith("LC_")
    }


def junit_executed(report: Path) -> bool:
    if (
        report.is_symlink()
        or not report.is_file()
        or report.stat().st_size > MAX_EVIDENCE
    ):
        return False
    root = ElementTree.parse(report).getroot()
    if root.tag not in {"testsuites", "testsuite"}:
        return False
    cases = list(root.iter("testcase"))
    return any(case.find("skipped") is None for case in cases) and all(
        case.find("failure") is None and case.find("error") is None for case in cases
    )


def has_evidence(gate: Gate, report: Path, log: BinaryIO) -> bool:
    if gate.evidence is None:
        return True
    if gate.evidence == "junit":
        try:
            return junit_executed(report)
        except (OSError, LookupError, ElementTree.ParseError):
            return False
    log.seek(0)
    output = log.read(MAX_EVIDENCE + 1)
    if len(output) > MAX_EVIDENCE:
        return False
    output = ANSI.sub(b"", output)
    if gate.evidence == "cargo":
        counts = CARGO_COUNT.findall(output)
        return any(int(passed) > 0 for passed, _ in counts) and all(
            int(failed) == 0 for _, failed in counts
        )
    runs = MAVEN_COUNT.findall(output)
    return any(int(total) > int(skipped) for total, _, _, skipped in runs) and all(
        int(failures) == int(errors) == 0 for _, failures, errors, _ in runs
    )


def validated_directory(project: Path, gate: Gate, name: str) -> Path:
    try:
        cwd = (project / gate.cwd).resolve()
        if not cwd.is_relative_to(project) or ".git" in cwd.relative_to(project).parts:
            raise HarnessError(f"{name}.cwd escapa do diretório de trabalho Git.")
        return cwd
    except (OSError, RuntimeError) as error:
        raise HarnessError(f"{name}.cwd é inválido.") from error


def run_gate(
    project: Path,
    name: str,
    gate: Gate,
    interactive: bool,
    *,
    build_fd: int | None = None,
) -> GateResult:
    cwd = validated_directory(project, gate, name)
    started = monotonic()
    status = "failed"
    exit_code = None
    with (
        tempfile.TemporaryDirectory(prefix="harness-gate-") as temporary,
        tempfile.TemporaryFile() as log,
    ):
        report_path = Path(temporary) / "results.xml"
        argv = [
            gate.argv[0],
            *(part.replace("{report}", str(report_path)) for part in gate.argv[1:]),
        ]
        try:
            # The development server keeps its terminal attached. Batch gates capture output.
            with (
                directory_fd(
                    project, cwd.relative_to(project).parts
                ) as working_directory,
                subprocess.Popen(
                    argv,
                    cwd=f"/proc/self/fd/{working_directory}"
                    if Path("/proc/self/fd").is_dir()
                    else cwd,
                    pass_fds=(working_directory,)
                    if build_fd is None
                    else (working_directory, build_fd),
                    env=environment(),
                    stdin=None if interactive else subprocess.DEVNULL,
                    stdout=None if interactive else log,
                    stderr=None if interactive else subprocess.STDOUT,
                    start_new_session=not interactive,
                ) as process,
            ):
                try:
                    exit_code = process.wait(timeout=gate.timeout)
                except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                    try:
                        if interactive:
                            process.kill()
                        else:
                            os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                    if isinstance(error, KeyboardInterrupt):
                        raise
                    status = "timed_out"
                else:
                    if exit_code == 0:
                        status = (
                            "passed"
                            if has_evidence(gate, report_path, log)
                            else "test_evidence_missing"
                        )
        except FileNotFoundError:
            status = "tool_missing" if cwd.is_dir() else "directory_missing"
        except OSError:
            status = "tool_unavailable"
    return GateResult(
        name, status, gate.required, round(monotonic() - started, 4), exit_code
    )


def check(
    project: Path,
    config: Config,
    selection: str,
    machine_readable: bool,
    *,
    observe: Callable[[GateResult], None] | None = None,
) -> tuple[int, list[GateResult]]:
    names = (
        [name for name in GATE_NAMES if name not in {"setup", "dev"}]
        if selection == "all"
        else [selection]
    )
    gates = [(name, config.gates.get(name)) for name in names]
    if selection == "all" and not any(
        gate is not None and gate.required for _, gate in gates
    ):
        raise HarnessError("all exige pelo menos um gate obrigatório configurado.")
    for name, gate in gates:
        if gate is not None:
            validated_directory(project, gate, name)
    results = []
    for name, gate in gates:
        if gate is None:
            status = "not_applicable" if name in config.gates else "not_configured"
            result = GateResult(name, status, False)
        elif name == "build":
            result = run_admitted_build(project, gate)
        else:
            result = run_gate(
                project,
                name,
                gate,
                name == "dev" and not machine_readable,
            )
        results.append(result)
        if observe is not None and gate is not None:
            observe(result)
    failed = any(
        result.status != "passed" and (result.required or selection != "all")
        for result in results
    )
    return int(failed), results


def run_admitted_build(project: Path, gate: Gate) -> GateResult:
    from .admission import Admission, AdmissionDenied, load_policy

    policy = load_policy(project)
    started = monotonic()
    try:
        with Admission(project, policy).build_slot() as descriptor:
            return run_gate(
                project,
                "build",
                replace(gate, timeout=min(gate.timeout, policy.build_timeout_seconds)),
                False,
                build_fd=descriptor,
            )
    except AdmissionDenied:
        return GateResult(
            "build", "admission_denied", gate.required, round(monotonic() - started, 4)
        )
