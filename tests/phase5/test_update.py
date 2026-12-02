import json
import os
import subprocess
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path

import pytest

from harness import update
from harness.project import HarnessError, common_dir

OLD_CONFIG = (
    "# Configuração local\n"
    "schema: 1\n"
    "project: exemplo\n"
    'harness_version: "0.1.0"  # pin aprovado\n'
    "profile: custom\n"
    "mode: feature\n"
    "gates: {}\n"
)


def invoke(binary: str, project: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [binary, "--project", str(project), *flags],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def pinned(git_project: Path) -> Path:
    config = git_project / "harness.yaml"
    config.write_bytes(OLD_CONFIG.replace("\n", "\r\n").encode())
    config.chmod(0o640)
    return config


def test_update_preserves_customizations_and_rollback_bytes(
    harness_bin: str, pinned: Path
) -> None:
    project = pinned.parent
    original = pinned.read_bytes()
    customizations = (
        project / "AGENTS.md",
        project / "CLAUDE.md",
        project / "docs/ARCHITECTURE.md",
        project / ".agents/skills/testing/SKILL.md",
    )
    for path in customizations:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"custom {path.name}\n")
    dry = invoke(harness_bin, project, "update", "--dry-run")
    assert dry.returncode == 0, dry.stderr
    preview = json.loads(dry.stdout)
    installed = version("engineering-harness")
    assert preview["previous"] == "0.1.0" and preview["target"] == installed
    assert (
        preview["documents"][".agents/skills/testing/SKILL.md"]
        == "preservado_divergente"
    )
    assert pinned.read_bytes() == original
    assert not (common_dir(project) / "engineering-harness").exists()
    assert invoke(harness_bin, project, "config").returncode == 2

    applied = invoke(
        harness_bin,
        project,
        "update",
        "--apply",
        "--expect-sha256",
        preview["expected_sha256"],
    )
    assert applied.returncode == 0, applied.stderr
    assert pinned.read_bytes() == original.replace(
        b'"0.1.0"', f'"{installed}"'.encode()
    )
    assert pinned.stat().st_mode & 0o777 == 0o640
    assert invoke(harness_bin, project, "config").returncode == 0
    repeated = invoke(harness_bin, project, "update", "--dry-run")
    assert json.loads(repeated.stdout)["status"] == "unchanged"

    rollback = invoke(harness_bin, project, "update", "--rollback", "--dry-run")
    assert rollback.returncode == 0, rollback.stderr
    plan = json.loads(rollback.stdout)
    assert (
        plan["target"] == "0.1.0"
        and plan["result_sha256"] == preview["expected_sha256"]
    )
    reverted = invoke(
        harness_bin,
        project,
        "update",
        "--rollback",
        "--apply",
        "--expect-sha256",
        plan["expected_sha256"],
    )
    assert reverted.returncode == 0, reverted.stderr
    assert pinned.read_bytes() == original
    assert all(path.read_text() == f"custom {path.name}\n" for path in customizations)


def test_rejects_stale_apply_and_conflicted_rollback(
    harness_bin: str, pinned: Path
) -> None:
    project = pinned.parent
    preview = json.loads(invoke(harness_bin, project, "update", "--dry-run").stdout)
    changed = pinned.read_bytes() + b"# Alterado por fora\n"
    pinned.write_bytes(changed)
    stale = invoke(
        harness_bin,
        project,
        "update",
        "--apply",
        "--expect-sha256",
        preview["expected_sha256"],
    )
    assert stale.returncode == 2
    assert not (common_dir(project) / "engineering-harness").exists()
    assert pinned.read_bytes() == changed
    applied = invoke(
        harness_bin,
        project,
        "update",
        "--apply",
        "--expect-sha256",
        update.digest(changed),
    )
    assert applied.returncode == 0, applied.stderr
    new_config = pinned.read_bytes() + b"# Outra alteracao\n"
    pinned.write_bytes(new_config)
    rollback = invoke(harness_bin, project, "update", "--rollback", "--dry-run")
    assert rollback.returncode == 2 and "Sem backup" in rollback.stderr
    assert pinned.read_bytes() == new_config


def test_competing_updates_apply_the_pin_once(harness_bin: str, pinned: Path) -> None:
    project = pinned.parent
    digest = update.digest(pinned.read_bytes())
    flags = ("update", "--apply", "--expect-sha256", digest)
    with ThreadPoolExecutor() as workers:
        calls = [workers.submit(invoke, harness_bin, project, *flags) for _ in range(2)]
    assert sorted(call.result().returncode for call in calls) == [0, 2]


def test_backup_survives_interrupted_config_replacement(
    monkeypatch: pytest.MonkeyPatch, pinned: Path
) -> None:
    args = Namespace(
        apply=True, expect_sha256=update.digest(pinned.read_bytes()), rollback=False
    )
    original = pinned.read_bytes()
    actual = os.replace

    def interrupt(src, dst, **kwargs):
        if dst == "harness.yaml":
            raise OSError("simulated interruption")
        return actual(src, dst, **kwargs)

    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(OSError, match="interruption"):
        update.update(pinned.parent, "0.2.0", args)
    assert pinned.read_bytes() == original
    assert (
        len(
            list(
                (common_dir(pinned.parent) / "engineering-harness/versions").glob(
                    "*/*.json"
                )
            )
        )
        == 1
    )
    monkeypatch.setattr(os, "replace", actual)
    assert update.update(pinned.parent, "0.2.0", args)["status"] == "applied"


def test_editor_write_at_atomic_exchange_is_restored(pinned: Path, monkeypatch) -> None:
    original = pinned.read_bytes()
    edited = original + b"# gravado por um editor concorrente\n"
    apply = Namespace(apply=True, expect_sha256=update.digest(original), rollback=False)
    original_exchange = update._exchange
    staging_edit = pinned.with_name("editor.tmp")
    staging_edit.write_bytes(edited)
    expected_calls = iter((True, False))

    def change_before_exchange(*args):
        if next(expected_calls):
            staging_edit.replace(pinned)
        original_exchange(*args)

    monkeypatch.setattr(update, "_exchange", change_before_exchange)
    with pytest.raises(HarnessError, match="Edição concorrente preservada"):
        update.update(pinned.parent, "0.2.0", apply)
    assert pinned.read_bytes() == edited
    assert not list(pinned.parent.glob(".harness-update-*"))


def test_two_editor_writes_preserve_both_files(pinned: Path, monkeypatch) -> None:
    original = pinned.read_bytes()
    first = original + b"# primeira edicao\n"
    second = original + b"# segunda edicao\n"
    apply = Namespace(apply=True, expect_sha256=update.digest(original), rollback=False)
    original_exchange = update._exchange
    versions = iter((first, second))

    def competing_edit(*args):
        editor_tmp = pinned.with_name("editor.tmp")
        editor_tmp.write_bytes(next(versions))
        editor_tmp.replace(pinned)
        original_exchange(*args)

    monkeypatch.setattr(update, "_exchange", competing_edit)
    with pytest.raises(HarnessError, match="Preserve .harness-update-"):
        update.update(pinned.parent, "0.2.0", apply)
    assert pinned.read_bytes() == first
    (alternate,) = pinned.parent.glob(".harness-update-*/harness.yaml")
    assert alternate.read_bytes() == second
    assert alternate.parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("pin", ["'9.9.9'", "&p 0.1.0", "0.1.0 # comment"])
def test_restricts_migration_to_a_supported_scalar(
    harness_bin: str, pinned: Path, pin: str
) -> None:
    text = OLD_CONFIG.replace('"0.1.0"  # pin aprovado', pin)
    pinned.write_text(text)
    result = invoke(harness_bin, pinned.parent, "update", "--dry-run")
    assert result.returncode == (0 if pin.startswith("0.1.0 #") else 2)
    assert pinned.read_text() == text


def test_does_not_follow_configuration_symlink(harness_bin: str, pinned: Path) -> None:
    outside = pinned.parent.parent / "original.yaml"
    pinned.rename(outside)
    pinned.symlink_to(outside)
    result = invoke(harness_bin, pinned.parent, "update", "--dry-run")
    assert result.returncode == 2
    assert (
        pinned.is_symlink()
        and outside.read_bytes() == OLD_CONFIG.replace("\n", "\r\n").encode()
    )
