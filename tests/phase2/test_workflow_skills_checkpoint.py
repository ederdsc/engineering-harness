import concurrent.futures
import json
import subprocess
from pathlib import Path


def invoke(
    executable: str, project: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [executable, "--project", str(project), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_workflow_and_skill_installation(harness_bin: str, git_project: Path) -> None:
    for mode, keywords in {
        "quick": ("teste pertinente", "diretamente"),
        "feature": ("critérios observáveis", "revisão", "integração"),
        "engineering": ("riscos", "arquitetura", "autorização humana", "checkpoint"),
    }.items():
        result = invoke(harness_bin, git_project, "workflow", mode)
        assert result.returncode == 0 and all(
            term in result.stdout for term in keywords
        )
    assert (
        invoke(harness_bin, git_project, "init", "--mode", "engineering").returncode
        == 0
    )
    assert "Engineering Mode" in invoke(harness_bin, git_project, "workflow").stdout
    catalog = invoke(harness_bin, git_project, "skills")
    assert catalog.returncode == 0
    assert set(catalog.stdout.splitlines()) == {
        "engineering-harness",
        "orchestration",
        "architecture",
        "backend",
        "frontend",
        "ui-ux",
        "testing",
        "security",
        "code-review",
        "debugging",
        "docker",
        "postgresql",
        "observability",
        "session-recovery",
    }
    for agent, directory in [
        ("codex", ".agents"),
        ("claude", ".claude"),
        ("opencode", ".opencode"),
    ]:
        preview = invoke(
            harness_bin,
            git_project,
            "skills",
            "install",
            "--agent",
            agent,
            "--dry-run",
            "testing",
        )
        assert preview.returncode == 0 and not (git_project / directory).exists()
        install = invoke(
            harness_bin, git_project, "skills", "install", "--agent", agent, "testing"
        )
        assert install.returncode == 0, install.stderr
        path = git_project / directory / "skills/testing/SKILL.md"
        assert "name: testing" in path.read_text()
        assert (
            invoke(
                harness_bin,
                git_project,
                "skills",
                "install",
                "--agent",
                agent,
                "testing",
            ).returncode
            == 0
        )
        path.write_text("local edit")
        conflict = invoke(
            harness_bin,
            git_project,
            "skills",
            "install",
            "--agent",
            agent,
            "docker",
            "testing",
        )
        assert conflict.returncode == 2 and path.read_text() == "local edit"
        assert not (git_project / directory / "skills/docker").exists()


def test_checkpoint_persists_across_processes_and_worktrees(
    harness_bin: str, git_project: Path
) -> None:
    assert invoke(harness_bin, git_project, "init").returncode == 0
    assert invoke(harness_bin, git_project, "checkpoint", "show").returncode == 1
    subprocess.run(["git", "-C", str(git_project), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(git_project),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "-qm",
            "init",
        ],
        check=True,
    )
    alternate = git_project.parent / "linked"
    subprocess.run(
        ["git", "-C", str(git_project), "worktree", "add", "--detach", str(alternate)],
        check=True,
    )
    arguments = (
        "checkpoint",
        "save",
        "--mission",
        "MVP",
        "--next",
        "Testar",
        "--evidence",
        "unit passed",
        "--expect-revision",
        "0",
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(invoke, harness_bin, project, *arguments)
            for project in (git_project, alternate)
        ]
        assert sorted(call.result().returncode for call in calls) == [0, 2]
    original = json.loads(invoke(harness_bin, git_project, "checkpoint", "show").stdout)
    linked = json.loads(invoke(harness_bin, alternate, "checkpoint", "show").stdout)
    assert original["checkpoint"] == linked["checkpoint"]
    assert linked["checkpoint"]["revision"] == 1 and linked["checkpoint"][
        "evidence"
    ] == ["unit passed"]
    assert original["same_git_summary"] != linked["same_git_summary"]
    assert not subprocess.check_output(
        ["git", "-C", str(git_project), "status", "--porcelain"], text=True
    )


def test_init_independently_in_a_linked_worktree(
    harness_bin: str, git_project: Path
) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(git_project),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "--allow-empty",
            "-qm",
            "init",
        ],
        check=True,
    )
    linked = git_project.parent / "a-different-directory-name"
    subprocess.run(
        ["git", "-C", str(git_project), "worktree", "add", "--detach", str(linked)],
        check=True,
    )
    assert invoke(harness_bin, git_project, "init").returncode == 0
    assert invoke(harness_bin, linked, "init").returncode == 0
    assert (
        invoke(
            harness_bin,
            git_project,
            "checkpoint",
            "save",
            "--mission",
            "MVP",
            "--next",
            "Testar",
        ).returncode
        == 0
    )
    result = invoke(harness_bin, linked, "checkpoint", "show")
    assert (
        result.returncode == 0
        and json.loads(result.stdout)["checkpoint"]["revision"] == 1
    )
