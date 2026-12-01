import concurrent.futures
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest


def invoke(
    executable: str, project: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [executable, "--project", str(project), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def inventory(project: Path) -> dict[str, str]:
    return {
        str(file.relative_to(project)): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in project.rglob("*")
        if file.is_file()
    }


@pytest.mark.parametrize("adopted", [False, True])
def test_init_preview_idempotence_and_context(
    harness_bin: str, git_project: Path, adopted: bool
) -> None:
    if adopted:
        for file in ["AGENTS.md", "CLAUDE.md", "PROJECT_STATE.md"]:
            (git_project / file).write_bytes(b"existing document\n")
    baseline = inventory(git_project)
    arguments = ("init", "--profile", "python", "--with-context")
    preview = invoke(harness_bin, git_project, *arguments, "--dry-run")
    assert preview.returncode == 0 and "criar: harness.yaml" in preview.stdout
    assert inventory(git_project) == baseline
    initialized = invoke(harness_bin, git_project, *arguments)
    assert initialized.returncode == 0, initialized.stderr
    updated = inventory(git_project)
    assert all(updated[entry] == digest for entry, digest in baseline.items())
    assert {
        "AGENTS.md",
        "CLAUDE.md",
        "PROJECT_STATE.md",
        "docs/REQUIREMENTS.md",
        "docs/ARCHITECTURE.md",
        "docs/adr/0000-template.md",
        "docs/SECURITY.md",
        "docs/TEST_STRATEGY.md",
        "docs/CHECKPOINT.md",
    } <= updated.keys()
    if not adopted:
        assert "(docs/ARCHITECTURE.md)" in (git_project / "AGENTS.md").read_text()
    assert invoke(harness_bin, git_project, *arguments).returncode == 0
    assert inventory(git_project) == updated


def test_refuse_links_and_existing_incompatible_config(
    harness_bin: str, git_project: Path
) -> None:
    outside = git_project.parent / "outside"
    outside.mkdir()
    (git_project / "docs").symlink_to(outside, target_is_directory=True)
    assert invoke(harness_bin, git_project, "init", "--with-context").returncode == 2
    assert list(outside.iterdir()) == []
    assert not (git_project / "harness.yaml").exists()
    config = git_project / "harness.yaml"
    config.write_text("schema: 999\n")
    snapshot = inventory(git_project)
    assert invoke(harness_bin, git_project, "init").returncode == 2
    assert inventory(git_project) == snapshot


def test_inspections_from_subdirectory_never_execute_gates(
    harness_bin: str, git_project: Path
) -> None:
    assert invoke(harness_bin, git_project, "init").returncode == 0
    config = git_project / "harness.yaml"
    config.write_text(
        config.read_text().replace(
            "gates: {}",
            f"gates:\n  lint:\n    argv: [{sys.executable}, -c, \"open('marker', 'w').close()\"]",
        )
    )
    subdir = git_project / "nested"
    subdir.mkdir()
    snapshot = inventory(git_project)
    for command in ("doctor", "config"):
        result = invoke(harness_bin, subdir, command)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["root"] == str(git_project)
        assert "marker" not in result.stdout
    assert inventory(git_project) == snapshot
    config.write_text(config.read_text() + "schema: 1\n")
    assert invoke(harness_bin, subdir, "config").returncode == 2
    config.write_text("gates: [\n")
    assert invoke(harness_bin, subdir, "doctor").returncode == 2


def test_competing_init_cannot_silently_choose_another_profile(
    harness_bin: str, git_project: Path
) -> None:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(invoke, harness_bin, git_project, "init", "--profile", profile)
            for profile in ("python", "rust")
        ]
        results = [call.result().returncode for call in calls]
    assert sorted(results) == [0, 2]
