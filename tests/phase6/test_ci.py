import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def security_command(
    project: Path, tools: Path, **settings: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "verify-security.py")],
        cwd=project,
        env={**os.environ, "PATH": str(tools), **settings},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def ci_tools(tmp_path: Path) -> Path:
    tools = tmp_path / "bin"
    tools.mkdir()
    git = shutil.which("git")
    assert git is not None
    (tools / "git").symlink_to(git)
    return tools


def install_fixture(tools: Path, name: str, commands: str) -> None:
    tool = tools / name
    tool.write_text("#!/bin/sh\nset -eu\n" + commands, encoding="utf-8")
    tool.chmod(0o755)


def test_security_fails_when_gitleaks_is_missing(
    git_project: Path, ci_tools: Path
) -> None:
    result = security_command(git_project, ci_tools)
    assert result.returncode == 1
    assert "Gitleaks obrigatório" in result.stderr


@pytest.fixture
def security_tools(ci_tools: Path) -> Path:
    install_fixture(
        ci_tools,
        "gitleaks",
        """
if [ "$1" = version ]; then
    printf '%s\n' 8.30.1
    exit
fi
redacted=false
mode=history
for arg in "$@"; do
    case "$arg" in
        --redact=100) redacted=true ;;
        --staged) mode=index ;;
        dir) mode=worktree ;;
    esac
    scan_root=$arg
done
if [ "$redacted" != true ]; then
    exit 9
fi
if [ "$mode" != worktree ] || [ ! -f "$scan_root/sample.txt" ]; then
    exit 0
fi
printf '%s\n' 'synthetic finding details' >&2
exit 3
""",
    )
    install_fixture(
        ci_tools,
        "uv",
        """
case "$1" in
    export)
        [ "$2" = --locked ]
        [ "$3" = --all-groups ]
        for output_file in "$@"; do :; done
        printf '%s\n' 'example-package==1.2.3' > "$output_file"
        ;;
    tool)
        for requirements in "$@"; do :; done
        IFS= read -r dependency < "$requirements"
        [ "$dependency" = 'example-package==1.2.3' ]
        exit "${AUDIT_EXIT_CODE:-0}"
        ;;
    *)
        exit 2
        ;;
esac
""",
    )
    return ci_tools


def test_security_reports_uncommitted_finding_without_raw_output(
    git_project: Path, security_tools: Path
) -> None:
    (git_project / "sample.txt").write_text("synthetic fixture\n", encoding="utf-8")
    result = security_command(git_project, security_tools)
    assert result.returncode == 1
    assert "Gitleaks (árvore): segredo em potencial" in result.stderr
    assert "synthetic finding details" not in result.stdout + result.stderr


@pytest.mark.parametrize("audit_code", [0, 1, 2])
def test_dependency_audit_uses_locked_input_and_fails_closed(
    git_project: Path, security_tools: Path, audit_code: int
) -> None:
    result = security_command(
        git_project, security_tools, AUDIT_EXIT_CODE=str(audit_code)
    )
    assert result.returncode == (1 if audit_code else 0)
    assert ("pip-audit reprovou" in result.stderr) == bool(audit_code)


def test_unit_gate_isolates_admission_across_local_runs(ci_tools: Path) -> None:
    install_fixture(
        ci_tools, "uv", 'printf "%s\n" "$XDG_STATE_HOME" "$XDG_CONFIG_HOME"'
    )

    def run_unit_gate() -> list[Path]:
        result = subprocess.run(
            ["bash", str(SCRIPTS / "verify-tests")],
            env={**os.environ, "PATH": f"{ci_tools}{os.pathsep}{os.environ['PATH']}"},
            capture_output=True,
            text=True,
            check=True,
        )
        return [Path(path) for path in result.stdout.splitlines()]

    with ThreadPoolExecutor(max_workers=2) as threads:
        first, second = threads.map(lambda _: run_unit_gate(), range(2))
    assert len(first) == len(second) == 2
    assert first[0].parent != second[0].parent
    assert not first[0].parent.exists()
    assert not second[0].parent.exists()
