import json
import os
import subprocess
from pathlib import Path

import pytest


class Registry:
    def __init__(self, executable: str, project: Path, home: Path) -> None:
        self.executable = executable
        self.project = project
        self.home = home
        self.environment = {
            **os.environ,
            "HOME": str(home),
            "CODEX_HOME": str(home / ".codex"),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "OPENCODE_CONFIG_DIR": str(home / ".config/opencode"),
        }
        self.state = home / ".local/state/engineering-harness/skill-registry"

    def command(self, *args: str, expected: int = 0, project: Path | None = None):
        result = subprocess.run(
            [
                self.executable,
                "--project",
                str(project or self.project),
                "skills",
                *args,
            ],
            env=self.environment,
            capture_output=True,
            check=False,
            text=True,
        )
        assert result.returncode == expected, (result.stdout, result.stderr)
        if result.stdout:
            return json.loads(result.stdout)
        return result.stderr

    def select(self, *args, project=None):
        return {
            item["selector"]
            for item in self.command(
                "select", "--stack", "python", *args, project=project
            )["skills"]
        }

    def approve(self, selector, *args):
        info = self.command("inspect", selector)
        self.command("enable", selector, "--sha256", info["sha256"], *args)
        return info


@pytest.fixture
def registry(harness_bin: str, git_project: Path, tmp_path: Path) -> Registry:
    home = tmp_path / "home"
    home.mkdir()
    return Registry(harness_bin, git_project, home)


def skill(
    directory: Path, text: str = "Review the fixture.", *, name=None, axes=""
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name or directory.name}\n"
        "description: >\n  Review a scoped\n  fixture skill.\nlicense: MIT\n"
        "metadata:\n  version: '1.0'\n  harness-activities: implementation\n"
        f"  harness-stacks: python\n{axes}---\n\n{text}\n",
        encoding="utf-8",
    )
    return directory


def test_discover_native_global_and_project_provider_skills_without_writing(
    registry: Registry,
):
    shared = skill(registry.home / ".agents/skills/shared-help")
    nested = registry.project / "apps/api"
    skill(nested / ".claude/skills/local-help")
    flat = registry.home / ".config/opencode/skills/flat-help.md"
    flat.parent.mkdir(parents=True)
    flat.write_text(
        (shared / "SKILL.md").read_text().replace("shared-help", "Flat help")
    )
    visible = registry.command("discover", project=nested)["skills"]
    index = {item["name"]: item for item in visible}
    assert index["engineering-harness"]["scope"] == "native"
    assert index["shared-help"]["providers"] == ["codex", "opencode"]
    assert index["local-help"]["scope"] == "project"
    assert index["flat-help"]["providers"] == ["opencode"]
    assert index["shared-help"]["description"] == "Review a scoped fixture skill."
    assert index["shared-help"]["status"] == "review_required"
    assert index["shared-help"]["selector"] not in registry.select(
        "--provider", "codex"
    )
    assert not registry.state.exists()
    assert not (registry.project / ".git/engineering-harness").exists()


def test_full_package_import_update_enable_and_disable(
    registry: Registry, tmp_path: Path
):
    source = skill(
        tmp_path / "toolkit",
        "First instructions.",
        axes="  harness-dependencies: python, git\n",
    )
    canary = tmp_path / "script-ran"
    script = source / "scripts/inspect.sh"
    script.parent.mkdir()
    script.write_text(f"#!/bin/sh\ntouch '{canary}'\n")
    script.chmod(0o755)
    (source / "references").mkdir()
    (source / "references/protocol.md").write_text("# A reference\n")
    (source / "assets").mkdir()
    (source / "assets/icon.bin").write_bytes(b"\x00\xff")
    (source / "requirements.txt").write_text("pytest\n")
    preview = registry.command("add", str(source), "--dry-run")
    assert preview["dry_run"] and not registry.state.exists()
    assert preview["dependency_files"] == ["requirements.txt"]
    assert preview["metadata"]["dependencies"] == ["python", "git"]
    staged = registry.command("add", str(source))
    selector = staged["selector"]
    assert staged["sha256"] == preview["sha256"]
    assert registry.command("add", str(source))["sha256"] == staged["sha256"]
    records = {record["path"]: record for record in staged["files"]}
    assert (
        records["scripts/inspect.sh"]["executable"]
        and records["scripts/inspect.sh"]["script"]
    )
    assert records["assets/icon.bin"]["size"] == 2
    assert selector not in registry.select()
    registry.command("inspect", selector, "--instructions", expected=2)
    assert (
        registry.command("inspect", selector, "--read", "references/protocol.md")[
            "review_text"
        ]
        == "# A reference\n"
    )
    assert (
        str(canary)
        in registry.command("inspect", selector, "--read", "scripts/inspect.sh")[
            "review_text"
        ]
    )
    registry.command("inspect", selector, "--read", "../script-ran", expected=2)
    registry.command("enable", selector, "--sha256", "0" * 64, expected=2)
    first = registry.approve(selector)
    assert selector in registry.select()
    package = Path(first["directory"])
    assert package != source and (package / "scripts/inspect.sh").stat().st_mode & 0o100
    assert (package / "assets/icon.bin").read_bytes() == b"\x00\xff"
    assert (
        "First instructions"
        in registry.command("inspect", selector, "--instructions")["instructions"]
    )

    skill(source, "Second instructions.")
    registry.command("add", str(source), expected=2)
    updated = registry.command("update", selector, "--dry-run")
    assert registry.command("inspect", selector)["sha256"] == first["sha256"]
    assert registry.command("update", selector)["sha256"] == updated["sha256"]
    candidate = registry.command("inspect", selector)
    assert candidate["status"] == "update_pending"
    assert candidate["active_sha256"] == first["sha256"]
    assert (
        "First instructions"
        in registry.command("inspect", selector, "--instructions")["instructions"]
    )
    registry.approve(selector)
    assert (
        "Second instructions"
        in registry.command("inspect", selector, "--instructions")["instructions"]
    )
    registry.command("disable", selector, "--scope", "project")
    assert selector not in registry.select()
    registry.approve(selector, "--scope", "project")
    assert selector in registry.select()
    registry.command("disable", selector)
    assert selector not in registry.select()
    assert not canary.exists()


def test_provider_drift_requires_reapproval_and_respects_provider(registry: Registry):
    path = skill(
        registry.home / ".agents/skills/python-helper", "Initial provider instructions."
    )
    discovered = registry.command("discover", "--scope", "global")["skills"][0]
    selector = discovered["selector"]
    first = registry.approve(selector)
    assert Path(first["directory"]) == path
    assert not (registry.state / "packages").exists()
    assert selector in registry.select("--provider", "codex")
    assert selector not in registry.select("--provider", "claude")
    skill(path, "New provider instructions.")
    assert (
        registry.command("list", "--scope", "global")["skills"][0]["status"]
        == "drifted"
    )
    registry.command("doctor", "--scope", "global", expected=1)
    assert selector not in registry.select("--provider", "codex")
    registry.command("inspect", selector, "--instructions", expected=2)
    assert registry.approve(selector)["sha256"] != first["sha256"]
    assert selector in registry.select("--provider", "codex")


def test_collisions_project_policy_context_and_protected_names(
    registry: Registry, tmp_path: Path
):
    global_source = skill(
        tmp_path / "global/stack-helper", axes="  harness-risks: high\n"
    )
    local_source = skill(
        tmp_path / "local/stack-helper", axes="  harness-risks: high\n"
    )
    global_id = registry.command("add", str(global_source))["selector"]
    project_id = registry.command("add", str(local_source), "--scope", "project")[
        "selector"
    ]
    registry.approve(global_id)
    registry.approve(project_id)
    assert not registry.select().intersection({global_id, project_id})
    assert project_id in registry.select("--risk", "high")
    assert global_id not in registry.select("--risk", "high")

    skill(
        registry.project / ".agents/skills/stack-helper", axes="  harness-risks: high\n"
    )
    collision = registry.command("list")["collisions"]["stack-helper"]
    (provider_id,) = set(collision) - {global_id, project_id}
    registry.approve(provider_id)
    assert not registry.select("--risk", "high").intersection(collision)
    policy = registry.project / ".harness/skills.yaml"
    policy.parent.mkdir()
    policy.write_text(
        f"schema: 1\nprefer:\n  stack-helper: '{project_id}'\n  testing: bogus\n"
    )
    assert project_id in registry.select("--risk", "high")
    assert "native:testing" in registry.select()
    policy.write_text("schema: 1\ndeny: [stack-helper]\n")
    assert not registry.select("--risk", "high").intersection(collision)

    reserved = skill(tmp_path / "security")
    registry.command("add", str(reserved), expected=2)
    skill(registry.home / ".agents/skills/security")
    provider_rows = registry.command("list", "--scope", "global")["skills"]
    (reserved_id,) = [
        row["selector"] for row in provider_rows if row["name"] == "security"
    ]
    digest = registry.command("inspect", reserved_id)["sha256"]
    registry.command("enable", reserved_id, "--sha256", digest, expected=2)
    assert "native:security" in registry.select("--risk", "high")


def test_links_reserved_paths_and_corrupted_snapshots_fail_closed(
    registry: Registry, tmp_path: Path
):
    source = skill(tmp_path / "linked-help")
    secret = tmp_path / "private"
    secret.write_text("never disclose")
    link = source / "reference.md"
    link.symlink_to(secret)
    assert "never disclose" not in registry.command("add", str(source), expected=2)
    link.unlink()
    os.link(secret, link)
    registry.command("add", str(source), expected=2)
    link.unlink()
    (source / ".env").write_text("secret=value")
    registry.command("add", str(source), expected=2)
    (source / ".env").unlink()
    parent_alias = tmp_path / "alias"
    parent_alias.symlink_to(tmp_path, target_is_directory=True)
    registry.command("add", str(parent_alias / source.name), expected=2)
    assert not registry.state.exists()

    staged = registry.command("add", str(source))
    selector = staged["selector"]
    approved = registry.approve(selector)
    snapshot = Path(approved["directory"])
    (snapshot / "extra.md").write_text("Different package.")
    assert registry.command("doctor", "--scope", "global", expected=1)["diagnostics"]
    assert selector not in registry.select()
    registry.command("inspect", selector, "--instructions", expected=2)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()


def test_git_import_reads_pinned_committed_package_without_checkout(
    registry: Registry, tmp_path: Path
):
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q")
    source = skill(origin / "tools/pinned-help", "Pinned instructions.")
    _git(origin, "add", ".")
    _git(origin, "commit", "-qm", "fixture")
    revision = _git(origin, "rev-parse", "HEAD")
    skill(source, "Uncommitted instructions.")
    added = registry.command(
        "add", str(origin), "--path", "tools/pinned-help", "--revision", revision
    )
    assert added["source"]["revision"] == revision
    selector = added["selector"]
    registry.approve(selector)
    assert (
        "Pinned instructions"
        in registry.command("inspect", selector, "--instructions")["instructions"]
    )
    assert "Uncommitted instructions" in (source / "SKILL.md").read_text()
    (source / "link").symlink_to("SKILL.md")
    _git(origin, "add", ".")
    _git(origin, "commit", "-qm", "fixture symlink")
    registry.command(
        "update", selector, "--revision", _git(origin, "rev-parse", "HEAD"), expected=2
    )
    registry.command("add", str(origin), "--revision", "HEAD", expected=2)
    registry.command(
        "add",
        str(origin),
        "--path",
        "../pinned-help",
        "--revision",
        revision,
        expected=2,
    )
    registry.command(
        "add", "https://example.invalid/source.git", "--revision", revision, expected=2
    )
    registry.command(
        "add",
        "ssh://example.invalid/source.git",
        "--revision",
        revision,
        "--allow-network",
        expected=2,
    )
    registry.command(
        "add",
        "https://user@example.invalid/source.git",
        "--revision",
        revision,
        "--allow-network",
        expected=2,
    )
