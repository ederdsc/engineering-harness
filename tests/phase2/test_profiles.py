import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("stack", ["python", "typescript", "rust", "java"])
def test_profile_executes_real_toolchain(
    stack: str, git_project: Path, harness_bin: str
) -> None:
    shutil.copytree(
        FIXTURES / stack,
        git_project,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    subprocess.run(
        [harness_bin, "--project", str(git_project), "init", "--profile", stack],
        check=True,
    )
    env = {**os.environ, "CI": "true"}
    entrypoint = [harness_bin, "--project", str(git_project), "check"]
    setup = subprocess.run(
        [*entrypoint, "setup", "--json"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert setup.returncode == 0, (stack, setup.stdout, setup.stderr)
    result = subprocess.run(
        [*entrypoint, "all", "--json"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, (stack, result.stdout, result.stderr)
    statuses = {
        gate["gate"]: gate["status"] for gate in json.loads(result.stdout)["gates"]
    }
    assert statuses["typecheck"] == statuses["unit"] == statuses["build"] == "passed"
    if stack in {"python", "typescript", "rust"}:
        assert statuses["lint"] == "passed"
    if stack == "python":
        test_file = git_project / "test_calculations.py"
        test_file.write_text(test_file.read_text().replace("== 5", "== 6"))
        regression = subprocess.run(
            [*entrypoint, "all", "--json"],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        assert regression.returncode == 1
        statuses = {
            gate["gate"]: gate["status"]
            for gate in json.loads(regression.stdout)["gates"]
        }
        assert statuses["unit"] == "failed"
