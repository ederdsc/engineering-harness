import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def harness_bin() -> str:
    executable = shutil.which("harness")
    assert executable is not None, "Execute a suíte com uv run --locked pytest."
    return executable


@pytest.fixture
def git_project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    return project
