import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
import yaml

from harness import bootstrap
from harness.project import HarnessError


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    for name in (
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "XDG_CONFIG_HOME",
        "OPENCODE_DISABLE_CLAUDE_CODE",
        "OPENCODE_DISABLE_CLAUDE_CODE_PROMPT",
        "OPENCODE_TEST_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        bootstrap, "_client_version", lambda _client: {"binary": None, "version": None}
    )
    return home


def invoke(
    capsys: pytest.CaptureFixture[str], *options: str, expected: int = 0
) -> dict[str, Any]:
    parser = argparse.ArgumentParser()
    bootstrap.add_bootstrap_parser(parser.add_subparsers(required=True))
    assert (
        bootstrap.run_bootstrap(parser.parse_args(["bootstrap", *options])) == expected
    )
    return json.loads(capsys.readouterr().out)


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_fresh_bootstrap_preview_install_uninstall(
    host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result = invoke(capsys, "--dry-run")
    assert result["dry_run"] is True
    assert not list(host.iterdir())
    assert [item["action"] for item in result["actions"]] == [
        "create",
        "create",
        "create",
        "absent",
    ]

    invoke(capsys)
    instructions = [
        host / ".codex/AGENTS.md",
        host / ".claude/CLAUDE.md",
        host / ".config/opencode/AGENTS.md",
    ]
    files = {path: path.stat().st_ino for path in instructions}
    result = invoke(capsys)
    assert [item["action"] for item in result["actions"]] == ["unchanged"] * 3 + [
        "absent"
    ]
    assert all(path.stat().st_ino == inode for path, inode in files.items())
    result = invoke(capsys, "status")
    assert all(
        item["action"] == "installed" for item in result["actions"] if item["clients"]
    )
    assert "token" not in json.dumps(result).lower()
    invoke(capsys, "--uninstall", "--dry-run")
    assert all(path.exists() for path in files)
    invoke(capsys, "--uninstall")
    assert all(not path.exists() for path in files)
    invoke(capsys, "--uninstall")


@pytest.mark.parametrize("original", [b"", b"A local instruction", b"# Existing\r\n"])
def test_preserves_custom_bytes_mode_and_native_credentials(
    host: Path, capsys: pytest.CaptureFixture[str], original: bytes
) -> None:
    config = host / ".codex"
    path = config / "AGENTS.md"
    write(path, original)
    path.chmod(0o640)
    write(config / "auth.json", b"never inspect or disclose this secret fixture")
    result = invoke(capsys, "--client", "codex")
    assert "secret fixture" not in json.dumps(result)
    assert path.read_bytes().startswith(original)
    assert path.stat().st_mode & 0o777 == 0o640
    assert b"harness session discover" in path.read_bytes()
    invoke(capsys, "--client", "codex", "--uninstall")
    assert path.read_bytes() == original
    assert path.stat().st_mode & 0o777 == 0o640
    assert (
        config / "auth.json"
    ).read_bytes() == b"never inspect or disclose this secret fixture"


def test_codex_override_and_environment(
    host: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    custom = host / "settings/codex"
    monkeypatch.setenv("CODEX_HOME", str(custom))
    original = b"# Current rules\n"
    override = custom / "AGENTS.override.md"
    base = custom / "AGENTS.md"
    write(override, original)
    write(base, b"# Fallback\n")
    invoke(capsys, "--client", "codex")
    assert (host / ".codex").exists() is False
    assert override.read_bytes().startswith(original)
    assert b"harness session discover" in override.read_bytes()
    assert base.read_bytes() == b"# Fallback\n"
    invoke(capsys, "--uninstall", "--client", "codex")
    assert override.read_bytes() == original


def test_opencode_preserves_active_claude_fallback(
    host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    memory = host / ".claude/CLAUDE.md"
    original = b"# Existing Claude and OpenCode rules\n"
    write(memory, original)
    result = invoke(capsys, "--client", "claude", "--client", "opencode")
    assert result["clients"]["opencode"]["instructions"] == str(memory)
    assert len(result["actions"]) == 2
    assert memory.read_bytes().count(b"harness session discover") == 1
    assert b"clients=claude,opencode" in memory.read_bytes()
    assert not (host / ".config/opencode/AGENTS.md").exists()
    invoke(capsys, "--uninstall", "--client", "opencode")
    assert b"clients=claude" in memory.read_bytes()
    status = invoke(capsys, "status", "--client", "claude", "--client", "opencode")
    assert [action["action"] for action in status["actions"][:2]] == [
        "installed",
        "inherited",
    ]
    invoke(capsys, "--uninstall", "--client", "claude")
    assert memory.read_bytes() == original


def test_native_opencode_with_explicitly_disabled_fallback(
    host: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENCODE_DISABLE_CLAUDE_CODE_PROMPT", "1")
    memory = host / ".claude/CLAUDE.md"
    write(memory, b"custom instructions")
    invoke(capsys, "--client", "opencode")
    assert (host / ".config/opencode/AGENTS.md").exists()
    assert memory.read_bytes() == b"custom instructions"


def test_keeps_custom_edits_after_managed_block(
    host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = host / ".codex/AGENTS.md"
    invoke(capsys, "--client", "codex")
    with path.open("ab") as stream:
        stream.write(b"\n# Added after setup\n")
    invoke(capsys, "--uninstall", "--client", "codex")
    assert path.read_bytes() == b"\n# Added after setup\n"


def test_safe_upgrade_and_conflict_on_unrecognized_edit(
    host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = host / ".codex/AGENTS.md"
    write(path, b"Personal rules\n")
    invoke(capsys, "--client", "codex")
    data = path.read_bytes()
    legacy = b"## Instructions from an older bootstrap\n"
    current_hash = hashlib.sha256(bootstrap._POINTER).hexdigest().encode()
    legacy_hash = hashlib.sha256(legacy).hexdigest().encode()
    path.write_bytes(
        data.replace(bootstrap._POINTER, legacy).replace(current_hash, legacy_hash)
    )
    result = invoke(capsys, "status", "--client", "codex")
    assert result["actions"][0]["action"] == "outdated"
    invoke(capsys, "--client", "codex")
    assert path.read_bytes() == data

    edited = data.replace(b"harness session discover", b"my own procedure")
    path.write_bytes(edited)
    assert (
        invoke(capsys, "--client", "codex", expected=2)["actions"][0]["action"]
        == "conflict"
    )
    invoke(capsys, "--client", "codex", "--uninstall", expected=2)
    assert path.read_bytes() == edited


def test_refuses_symlink_destinations_and_preflights_all_clients(
    host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    victim = host / "untouched.txt"
    write(victim, b"outside protected file")
    codex = host / ".codex"
    codex.mkdir()
    (codex / "AGENTS.md").symlink_to(victim)
    invoke(capsys, expected=2)
    assert victim.read_bytes() == b"outside protected file"
    assert not (host / ".claude").exists()
    assert not (host / ".config").exists()
    (codex / "AGENTS.md").unlink()
    codex.rmdir()
    codex.symlink_to(host, target_is_directory=True)
    invoke(capsys, expected=2)
    assert not (host / "AGENTS.md").exists()


def test_policy_preview_creation_and_existing_policy_protection(
    host: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = host / "custom-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    policy = config / "engineering-harness/session.yaml"
    project_root = host / "work"
    options = (
        "--client",
        "codex",
        "--allow-root",
        str(project_root),
        "--include",
        "team/*",
        "--exclude",
        "team/vendor",
        "--adoption",
        "auto",
        "--allow-write",
    )
    preview = invoke(capsys, *options, "--dry-run")
    assert preview["actions"][-1]["policy"]["roots"] == [str(project_root)]
    assert not policy.exists()
    invoke(capsys, *options)
    original = policy.read_bytes()
    assert policy.stat().st_mode & 0o777 == 0o600
    assert yaml.safe_load(original) == {
        "schema": 1,
        "roots": [str(project_root)],
        "include": ["team/*"],
        "exclude": ["team/vendor"],
        "adoption": "auto",
        "allow_write": True,
        "conflicts": "review",
    }
    result = invoke(capsys, *options)
    assert result["actions"][-1]["action"] == "unchanged"
    invoke(capsys, *options, "--exclude", "another/*", expected=2)
    assert policy.read_bytes() == original
    invoke(capsys, "--uninstall", "--client", "codex")
    assert policy.read_bytes() == original


def test_auto_requires_explicit_write_authority(
    host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    invoke(
        capsys,
        "--allow-root",
        str(host / "projects"),
        "--adoption",
        "auto",
        expected=2,
    )
    assert not list(host.iterdir())


def test_concurrent_edit_after_preview_is_preserved(
    host: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = host / ".codex/AGENTS.md"
    write(path, b"original")
    plan = bootstrap._plan_file(path, frozenset({"codex"}), "install")
    path.write_bytes(b"edited after preview")
    with pytest.raises(HarnessError, match="mudou"):
        bootstrap._apply(plan)
    assert path.read_bytes() == b"edited after preview"


def test_interactive_can_cancel(
    host: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = iter([str(host / "work"), "", "auto", "s", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    invoke(capsys, "--interactive", "--client", "codex")
    assert not list(host.iterdir())


def test_provider_version_is_read_without_printing_other_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with TemporaryDirectory() as directory:
        client = Path(directory) / "codex"
        client.write_text(
            "#!/bin/sh\nprintf '%s\\n' 'codex-cli 0.172.0' 'EXTRA_SECRET'\n"
        )
        client.chmod(0o700)
        monkeypatch.setenv("PATH", directory)
        assert bootstrap._client_version("codex") == {
            "binary": os.fspath(client),
            "version": "0.172.0",
        }
