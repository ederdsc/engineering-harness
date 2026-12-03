import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from harness import adoption, orca
from harness.orca import CONTRACT, MODEL_SELECTION, Runtime
from harness.project import HarnessError, git
from harness.routing import CatalogUnavailable, Model


@pytest.fixture(autouse=True)
def isolate_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ORCA_CLI_COMMAND", str(tmp_path / "missing-orca"))


def run_adoption(root: Path, *flags: str) -> dict:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=adoption.PROFILES)
    parser.add_argument("--mode", choices=adoption.MODES)
    parser.add_argument("--with-context", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    adoption.add_guided_arguments(parser)
    args = parser.parse_args(["--guided", *flags])
    return adoption.guided_init(root, args, "0.3.0")


def inventory(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize(
    ("file", "contents", "profile"),
    [
        ("pyproject.toml", "[project]\nname='demo'\n", "python"),
        ("package.json", '{"devDependencies":{"typescript":"^5.0.0"}}', "typescript"),
        ("Cargo.toml", "[package]\nname='demo'\n", "rust"),
        ("pom.xml", "<project/>", "java"),
    ],
)
def test_detects_profile_without_writing(
    git_project: Path, file: str, contents: str, profile: str
) -> None:
    (git_project / file).write_text(contents)
    baseline = inventory(git_project)
    actual = run_adoption(git_project, "--dry-run", "--mode", "engineering")
    assert actual["profile"] == profile
    assert actual["mode"] == "engineering"
    assert actual["files"]["harness.yaml"] == "criar"
    assert actual["gates"]["unit"]["required"]
    assert actual["detected_stacks"] == {profile: ["."]}
    assert inventory(git_project) == baseline


def test_guided_init_reuses_project_documents_and_is_idempotent(
    git_project: Path,
) -> None:
    architecture = git_project / "docs/ARCHITECTURE.md"
    architecture.parent.mkdir()
    architecture.write_text("Arquitetura particular\n")
    (git_project / "AGENTS.md").write_text("Instruções locais\n")
    (git_project / "Cargo.toml").write_text("[package]\nname='demo'\n")
    choices = (
        "--with-context",
        "--mode",
        "feature",
        "--agent",
        "codex",
        "--agent",
        "claude",
        "--routing-agent",
        "codex",
        "--max-project-workers",
        "2",
        "--min-disk-free-mib",
        "100",
    )
    baseline = inventory(git_project)
    preview = run_adoption(git_project, *choices, "--dry-run")
    assert inventory(git_project) == baseline
    assert preview["conflicts"] == []
    assert preview["routing"]["selected"] == "codex"
    assert preview["routing"]["verification"] == "deferred"
    result = run_adoption(git_project, *choices)
    assert result["applied"] is True
    assert result["existing_documents"] == ["AGENTS.md", "docs/ARCHITECTURE.md"]
    assert result["files"]["AGENTS.md"] == "preservado"
    assert all(
        inventory(git_project)[path] == contents for path, contents in baseline.items()
    )
    assert (git_project / ".gitignore").read_text() == "/.harness/generated/\n"
    for client in (".agents", ".claude"):
        skill = git_project / client / "skills/engineering-harness/SKILL.md"
        assert "harness --mission-id ID workflow" in skill.read_text()
        assert "harness orca" not in skill.read_text()
    assert yaml.safe_load((git_project / ".harness/routing.yaml").read_text()) == {
        "schema": 1,
        "default_agent": "codex",
    }
    assert yaml.safe_load((git_project / ".harness/policy.yaml").read_text()) == {
        "max_project_workers": 2,
        "min_disk_free_bytes": 100 * 1024**2,
    }
    after = inventory(git_project)
    repeated = run_adoption(git_project, *choices)
    assert repeated["files"]["harness.yaml"] == "preservado"
    assert inventory(git_project) == after


def test_monorepo_requires_profile_or_unambiguous_component(git_project: Path) -> None:
    for folder, marker in (
        ("apps/backend", "pyproject.toml"),
        ("apps/worker", "pyproject.toml"),
        ("apps/web", "tsconfig.json"),
    ):
        path = git_project / folder / marker
        path.parent.mkdir(parents=True)
        path.write_text("{}")
    preview = run_adoption(git_project)
    assert preview["conflicts"] == ["select_profile"]
    assert not (git_project / "harness.yaml").exists()
    preview = run_adoption(git_project, "--profile", "python")
    assert preview["conflicts"] == ["select_component"]
    applied = run_adoption(git_project, "--component", "apps/worker")
    assert applied["profile"] == "python"
    assert applied["gates"]["lint"]["cwd"] == "apps/worker"
    preview = run_adoption(git_project, "--component", "apps/backend", "--dry-run")
    assert preview["conflicts"] == ["existing_gate_component"]


def test_generated_ignore_never_updates_existing_ignore(git_project: Path) -> None:
    ignore = git_project / ".gitignore"
    ignore.write_bytes(b"/project-private/\n")
    preview = run_adoption(git_project, "--dry-run")
    assert "review_generated_ignore" in preview["diagnostics"]
    result = run_adoption(git_project)
    assert result["applied"]
    assert ignore.read_bytes() == b"/project-private/\n"


def test_empty_legacy_init_and_guided_cli(harness_bin: str, git_project: Path) -> None:
    def invoke(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [harness_bin, "--project", str(git_project), "init", *args],
            text=True,
            capture_output=True,
            check=False,
        )

    legacy = invoke("--dry-run")
    assert legacy.returncode == 0, legacy.stderr
    assert "criar: harness.yaml" in legacy.stdout
    assert invoke("--max-project-workers", "0").returncode == 2
    guided = invoke("--guided", "--dry-run")
    assert guided.returncode == 0, guided.stderr
    plan = json.loads(guided.stdout)
    assert (
        plan["profile"] == "custom"
        and "configure_required_gates" in plan["diagnostics"]
    )
    assert not (git_project / "harness.yaml").exists()


def test_custom_gate_plan_does_not_execute_scripts_or_replace_existing_yaml(
    git_project: Path,
) -> None:
    gate_file = git_project / "gates.yml"
    gate_file.write_text(
        'lint:\n  argv: ["python3", "-c", "open(\'marker\', \'w\').close()"]\n'
    )
    plan = run_adoption(git_project, "--gate-config", "gates.yml")
    assert plan["applied"] and plan["gates"]["lint"]["required"]
    assert not (git_project / "marker").exists()
    config_bytes = (git_project / "harness.yaml").read_bytes()
    gate_file.write_text("lint: null\n")
    plan = run_adoption(git_project, "--gate-config", "gates.yml")
    assert plan["conflicts"] == ["existing_gate_config"]
    assert (git_project / "harness.yaml").read_bytes() == config_bytes


def test_adoption_canary_runs_a_project_gate(
    harness_bin: str, git_project: Path
) -> None:
    (git_project / "canary").write_text("valid\n")
    gate_file = git_project / "gates.yml"
    gate_file.write_text(
        yaml.safe_dump(
            {
                "lint": {
                    "argv": [
                        sys.executable,
                        "-c",
                        "from pathlib import Path; assert Path('canary').read_text() == 'valid\\n'",
                    ]
                }
            }
        )
    )

    def invoke(*flags: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [harness_bin, "--project", str(git_project), *flags],
            text=True,
            capture_output=True,
            check=False,
        )

    adoption = invoke(
        "init",
        "--guided",
        "--mode",
        "feature",
        "--agent",
        "claude",
        "--gate-config",
        "gates.yml",
    )
    assert adoption.returncode == 0, adoption.stderr
    assert json.loads(adoption.stdout)["applied"] is True
    assert "@AGENTS.md" in (git_project / "CLAUDE.md").read_text()
    assert "Feature Mode" in invoke("workflow").stdout
    checked = invoke("check", "all", "--json")
    assert checked.returncode == 0, (checked.stdout, checked.stderr)
    assert json.loads(checked.stdout)["passed"] is True


def test_custom_skill_conflict_stops_preflight(git_project: Path) -> None:
    installed = git_project / ".agents/skills/testing/SKILL.md"
    installed.parent.mkdir(parents=True)
    installed.write_text("Skill interna customizada\n")
    baseline = inventory(git_project)
    result = run_adoption(git_project, "--agent", "codex")
    assert result["conflicts"] == [".agents/skills/testing/SKILL.md"]
    assert inventory(git_project) == baseline


def test_guided_limits_only_publish_in_primary_worktree(git_project: Path) -> None:
    git(
        git_project,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgSign=false",
        "commit",
        "--allow-empty",
        "-qm",
        "Base",
    )
    sibling = git_project.parent / "sibling"
    git(git_project, "worktree", "add", "-q", "--detach", str(sibling))
    result = run_adoption(sibling, "--max-project-workers", "1")
    assert result["conflicts"] == ["admission_requires_primary_worktree"]
    assert not (sibling / "harness.yaml").exists()
    assert not (git_project / ".harness").exists()


def test_orca_unavailable_is_reported_without_blocking_local_adoption(
    git_project: Path,
) -> None:
    result = run_adoption(git_project, "--verify-orca", "--dry-run")
    assert result["orca"] == {"status": "unavailable", "reason": "cli_missing"}
    assert not result["conflicts"]


def test_catalog_is_read_only_and_fails_closed_for_unknown_explicit_model(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class LocalOrca:
        environment = "local"

        def __init__(self, project: Path) -> None:
            assert project == git_project

        def probe(self) -> Runtime:
            return Runtime(
                "test",
                "test",
                True,
                True,
                "runtime",
                frozenset({CONTRACT, MODEL_SELECTION}),
            )

        def worktree(self, selector: str) -> dict:
            assert selector == f"path:{git_project}"
            return {"path": str(git_project)}

        def installed_agents(self, selector: str) -> set[str]:
            assert selector == f"path:{git_project}"
            return {"codex"}

    def catalogue(project: Path, agent: str) -> list[Model]:
        assert project == git_project and agent == "codex"
        return [Model("authorized-model", frozenset({"low"}))]

    monkeypatch.setattr(orca, "Orca", LocalOrca)
    monkeypatch.setattr(adoption, "provider_catalog", catalogue)
    choices = ("--verify-orca", "--routing-agent", "codex", "--routing-role", "backend")
    missing = run_adoption(git_project, *choices, "--routing-model", "missing")
    assert missing["conflicts"] == ["routing_model_unavailable"]
    assert missing["orca"]["worktree"] == "verified"
    assert not (git_project / "harness.yaml").exists()
    ready = run_adoption(
        git_project,
        *choices,
        "--routing-model",
        "authorized-model",
        "--routing-effort",
        "low",
    )
    assert ready["routing"]["verification"] == "verified"
    assert not ready["conflicts"]
    assert (git_project / ".harness/routing.yaml").is_file()

    def unavailable(*args: object) -> list[Model]:
        raise CatalogUnavailable("sem acesso")

    monkeypatch.setattr(adoption, "provider_catalog", unavailable)
    preview = run_adoption(
        git_project,
        *choices,
        "--routing-model",
        "authorized-model",
        "--routing-effort",
        "low",
        "--dry-run",
    )
    assert preview["conflicts"] == ["routing_catalog_unavailable"]


def test_symlink_component_cannot_escape_project(git_project: Path) -> None:
    outside = git_project.parent / "elsewhere"
    outside.mkdir()
    (git_project / "external").symlink_to(outside, target_is_directory=True)
    with pytest.raises(HarnessError, match="componente"):
        run_adoption(git_project, "--profile", "python", "--component", "external")
    assert not (git_project / "harness.yaml").exists()
    assert list(outside.iterdir()) == []


def test_interactive_can_decline_after_complete_preview(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    choices = iter(("custom", "engineering", "nenhum", "herdar", "herdar", "não"))
    monkeypatch.setattr("builtins.input", lambda: next(choices))
    result = run_adoption(git_project, "--interactive")
    assert result["mode"] == "engineering"
    assert result["files"]["harness.yaml"] == "criar"
    assert result["applied"] is False
    assert not (git_project / "harness.yaml").exists()


def test_universal_route_validates_opencode_effort_without_orca(
    git_project, monkeypatch
):
    monkeypatch.setattr(orca, "Orca", lambda *_: pytest.fail("unexpected Orca probe"))
    monkeypatch.setattr(
        adoption,
        "provider_catalog",
        lambda *_: [Model("opencode-go/fixture", frozenset({"high"}))],
    )
    route = (
        "--profile",
        "custom",
        "--routing-agent",
        "opencode",
        "--routing-model",
        "opencode-go/fixture",
    )
    rejected = run_adoption(git_project, *route, "--routing-effort", "low")
    assert rejected["conflicts"] == ["routing_effort_unavailable"]
    assert not (git_project / "harness.yaml").exists()
    accepted = run_adoption(git_project, *route, "--routing-effort", "high")
    assert accepted["routing"]["verification"] == "verified"
    assert accepted["orca"]["status"] == "not_requested"
    assert "effort: high" in (git_project / ".harness/routing.yaml").read_text()
