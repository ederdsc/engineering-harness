import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, current_thread

import pytest

from harness import routing_catalog
from harness.checkpoint import read_checkpoint, save_checkpoint
from harness.events import read_events
from harness.local_state import edit_record, read_record
from harness.project import HarnessError, common_dir, git
from harness.quota import provider_limits, record_limit
from harness.recovery import acknowledge, coordinator_guard, diagnose, require_recovered
from harness.routing import resolve_route


def test_provider_probe_uses_generic_codex_window_only(tmp_path, monkeypatch):
    async def read(project, executable):
        assert project == tmp_path
        return {
            "rateLimitsByLimitId": {
                "codex": {
                    "primary": {"usedPercent": 100, "resetsAt": 1000},
                    "secondary": {"usedPercent": 100, "resetsAt": 2000},
                    "credits": {"account": "private@example.invalid"},
                },
                "other": {"primary": {"usedPercent": 100, "resetsAt": 9999}},
            }
        }

    monkeypatch.setattr(routing_catalog.shutil, "which", lambda _: "/bin/codex")
    monkeypatch.setattr(routing_catalog, "_codex_rate_limits", read)
    assert routing_catalog.codex_quota(tmp_path) == {
        "agent": "codex",
        "source": "runtime",
        "exhausted": True,
        "renews_at": "1970-01-01T00:33:20+00:00",
    }


def test_provider_probe_refuses_to_infer_other_buckets(tmp_path, monkeypatch):
    async def read(project, executable):
        return {"rateLimits": {"limitId": "other", "primary": {"usedPercent": 100}}}

    monkeypatch.setattr(routing_catalog.shutil, "which", lambda _: "/bin/codex")
    monkeypatch.setattr(routing_catalog, "_codex_rate_limits", read)
    with pytest.raises(HarnessError, match="indisponível"):
        routing_catalog.codex_quota(tmp_path)


def invoke(
    harness_bin: str, project: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [harness_bin, "--project", str(project), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def json_run(harness_bin: str, project: Path, *args: str) -> dict:
    result = invoke(harness_bin, project, *args)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def commit(project: Path) -> None:
    git(project, "add", ".")
    git(
        project,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgSign=false",
        "commit",
        "--allow-empty",
        "-m",
        "fixture",
    )


@pytest.fixture
def configured(
    harness_bin: str, git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    monkeypatch.setenv("ORCA_CLI_COMMAND", "/no-orca-in-fixture")
    monkeypatch.delenv("ORCA_TERMINAL_HANDLE", raising=False)
    result = invoke(harness_bin, git_project, "init", "--mode", "engineering")
    assert result.returncode == 0, result.stderr
    commit(git_project)
    return git_project


def save(harness_bin: str, project: Path, *flags: str) -> dict:
    return json_run(
        harness_bin,
        project,
        "checkpoint",
        "save",
        "--mission",
        "Continuar missão",
        "--next",
        "Validar entregáveis pendentes",
        "--coordinator",
        "Operador local",
        "--requirement",
        "SPEC.md#recuperação",
        "--decision",
        "ADR-001",
        *flags,
    )


def test_cross_checkout_import_requires_dry_run_and_explicit_handoff(
    harness_bin: str, configured: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = save(harness_bin, configured)
    assert saved["schema"] == 2 and saved["requirements"] == ["SPEC.md#recuperação"]
    transfer = tmp_path / "transfer.json"
    json_run(harness_bin, configured, "checkpoint", "export", "--output", str(transfer))
    assert (
        invoke(
            harness_bin, configured, "checkpoint", "export", "--output", str(transfer)
        ).returncode
        == 2
    )
    destination = tmp_path / "another-host-checkout"
    subprocess.run(
        ["git", "clone", "-q", str(configured), str(destination)], check=True
    )
    imported = json_run(
        harness_bin, destination, "checkpoint", "import", "--input", str(transfer)
    )
    assert imported["imported_from"]["commit"] == saved["commit"]
    assert read_record(destination, "orca.json") is None
    assert (
        invoke(
            harness_bin, destination, "checkpoint", "import", "--input", str(transfer)
        ).returncode
        == 2
    )
    with pytest.raises(HarnessError, match="não reconciliado"):
        require_recovered(destination, "project")
    events = read_events(destination)
    plan = json_run(harness_bin, destination, "recover", "--dry-run", "--json")
    assert plan["imported"] and plan["resume_allowed"] and not plan["automatic_restart"]
    assert (
        read_events(destination) == events
        and read_record(destination, "recovery.json") is None
    )
    monkeypatch.setenv("HARNESS_COORDINATOR", "coord-first")
    applied = json_run(
        harness_bin,
        destination,
        "recover",
        "--apply",
        "--expect-revision",
        "1",
        "--json",
    )
    assert applied["acknowledgment"]["owner"] == "coord-first"
    require_recovered(destination, "project")
    monkeypatch.setenv("HARNESS_COORDINATOR", "coord-second")
    assert (
        invoke(
            harness_bin, destination, "recover", "--apply", "--expect-revision", "1"
        ).returncode
        == 2
    )
    with pytest.raises(HarnessError, match="coordenador local diferente"):
        require_recovered(destination, "project")
    assert (
        invoke(
            harness_bin,
            destination,
            "checkpoint",
            "save",
            "--mission",
            "Continue",
            "--next",
            "Review",
        ).returncode
        == 2
    )
    granted = json_run(
        harness_bin,
        destination,
        "recover",
        "--apply",
        "--expect-revision",
        "1",
        "--previous-owner",
        "coord-first",
    )
    assert granted["acknowledgment"]["owner"] == "coord-second"
    assert read_record(destination, "orca.json") is None


def test_corruption_reports_previous_backup_without_overwriting(
    harness_bin: str, configured: Path
) -> None:
    save(harness_bin, configured)
    save(harness_bin, configured, "--expect-revision", "1")
    current = common_dir(configured) / "engineering-harness/checkpoint.json"
    current.write_text('{"truncated":')
    assert invoke(harness_bin, configured, "checkpoint", "show").returncode == 2
    result = invoke(harness_bin, configured, "recover", "--dry-run", "--json")
    assert result.returncode == 1
    plan = json.loads(result.stdout)
    assert plan["checkpoint_revision"] == 1
    assert plan["blockers"][0]["code"] == "corrupt_checkpoint"
    assert current.read_text() == '{"truncated":'


def test_interrupted_atomic_write_preserves_last_complete_checkpoint(
    configured: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = save_checkpoint(
        configured, "project", "Old mission", "Test", None, [], [], None
    )
    rename = __import__("os").replace

    def fail_current(src: str, dst: str, **args: int) -> None:
        if dst == "checkpoint.json":
            raise OSError("simulated interruption before publish")
        rename(src, dst, **args)

    monkeypatch.setattr("harness.local_state.os.replace", fail_current)
    with pytest.raises(OSError, match="simulated interruption"):
        save_checkpoint(
            configured, "project", "New mission", "Observe", None, [], [], 1
        )
    assert read_checkpoint(common_dir(configured), "project") == saved


def test_legacy_schema_reads_and_import_rejects_untrusted_metadata(
    harness_bin: str, configured: Path, tmp_path: Path
) -> None:
    snapshot = save(harness_bin, configured)
    state_file = common_dir(configured) / "engineering-harness/checkpoint.json"
    legacy = {
        key: snapshot[key]
        for key in (
            "schema",
            "revision",
            "project",
            "saved_at",
            "mission",
            "next_action",
            "coordinator",
            "evidence",
            "blockers",
            "worktree",
            "branch",
            "commit",
            "dirty",
        )
    }
    legacy["schema"] = 1
    state_file.write_text(json.dumps(legacy))
    assert (
        json_run(harness_bin, configured, "checkpoint", "show")["checkpoint"]["schema"]
        == 1
    )
    untrusted = tmp_path / "bad-checkpoint.json"
    snapshot["orchestration"] = {
        "run": "run_forged",
        "private": {"Authorization": "not needed"},
    }
    untrusted.write_text(json.dumps(snapshot))
    outcome = invoke(
        harness_bin,
        configured,
        "checkpoint",
        "import",
        "--input",
        str(untrusted),
        "--expect-revision",
        "1",
    )
    assert outcome.returncode == 2 and "não autorizado" in outcome.stderr
    assert "not needed" not in outcome.stderr
    assert (
        invoke(
            harness_bin,
            configured,
            "checkpoint",
            "save",
            "--mission",
            "API_KEY=abcdef0123",
            "--next",
            "Test",
        ).returncode
        == 2
    )


def test_recover_compares_heads_and_missing_worktrees(
    harness_bin: str, configured: Path, tmp_path: Path
) -> None:
    child = tmp_path / "feature"
    git(configured, "worktree", "add", "-b", "feature", str(child))
    save(harness_bin, configured)
    git(configured, "worktree", "remove", str(child))
    commit(configured)
    codes = {group["code"] for group in diagnose(configured, "project")["blockers"]}
    assert {"head_changed", "missing_worktree"} <= codes
    with pytest.raises(HarnessError, match="head_changed"):
        require_recovered(configured, "project")


def test_handoff_waits_for_inflight_launch_fence(
    configured: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_checkpoint(configured, "project", "Mission", "Validate", None, [], [], None)
    monkeypatch.setattr(
        "harness.recovery.current_coordinator",
        lambda: current_thread().name.split("_")[0],
    )
    acknowledged = acknowledge(configured, "project", 1)
    owner = acknowledged["acknowledgment"]["owner"]
    handoff_started = Event()

    def handoff() -> str:
        handoff_started.set()
        return acknowledge(configured, "project", 1, owner)["acknowledgment"]["owner"]

    with ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="NextCoordinator"
    ) as pool:
        with coordinator_guard(configured, "project"):
            future = pool.submit(handoff)
            assert handoff_started.wait(2)
            with pytest.raises(FutureTimeout):
                future.result(timeout=0.15)
        assert future.result(timeout=2) == "NextCoordinator"


def test_recover_blocks_unreachable_or_uncertain_authority(
    harness_bin: str, configured: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with edit_record(configured, "orca.json") as record:
        record["runs"] = {"run_fixture": {"created_at": "2026-01-01T00:00:00+00:00"}}
    saved = save(harness_bin, configured, "--run", "run_fixture")
    assert saved["orchestration"]["refresh"] == "unavailable"
    assert "external_reconciliation_required" in {
        row["code"] for row in diagnose(configured, "project")["blockers"]
    }
    assert "runtime_unavailable" in {
        row["code"]
        for row in diagnose(configured, "project", observe_orca=True)["blockers"]
    }
    monkeypatch.setattr(
        "harness.orca_command.capture_orchestration",
        lambda *_: {
            "run": "run_fixture",
            "refresh": "live",
            "coordinator_bound": False,
            "tasks": [
                {"id": "finished", "status": "completed"},
                {"id": "waiting", "status": "dispatched"},
            ],
            "workers": [{"dispatchId": "ctx_lost", "status": "unknown"}],
            "operations": [{"operation": "new-operation", "status": "unknown"}],
        },
    )
    plan = diagnose(configured, "project", observe_orca=True)
    assert not plan["resume_allowed"]
    assert {row["code"] for row in plan["blockers"]} >= {
        "worker_present",
        "coordinator_unbound",
        "uncertain_operation",
    }
    assert (
        plan["tasks_completed"][0]["id"] == "finished"
        and plan["tasks_pending"][0]["id"] == "waiting"
    )


def test_provider_limit_keeps_quota_and_allows_only_policy_alternative(
    configured: Path,
) -> None:
    start = datetime(2026, 3, 2, 10, 0, tzinfo=UTC)
    notice = record_limit(
        configured,
        "codex",
        renews_at=None,
        task="task_fixture",
        dispatch="ctx_fixture",
        moment=start,
    )
    assert notice["retry_at"] == (start + timedelta(minutes=5)).isoformat()
    duplicate = record_limit(
        configured,
        "codex",
        renews_at=None,
        task="task_fixture",
        dispatch="ctx_fixture",
        moment=start + timedelta(minutes=1),
    )
    assert duplicate == notice
    explicit = record_limit(
        configured,
        "codex",
        renews_at="2026-03-02T11:00:00+00:00",
        task="task_fixture",
        dispatch="ctx_fixture",
        moment=start + timedelta(minutes=2),
    )
    assert explicit["retry_at"] == "2026-03-02T11:00:00+00:00"
    assert provider_limits(configured, start + timedelta(minutes=10))[0]["blocked"]
    assert not provider_limits(configured, start + timedelta(minutes=61))[0]["blocked"]
    path = configured / ".harness/routing.yaml"
    path.parent.mkdir()
    path.write_text(
        "schema: 1\nroles:\n  qa:\n    primary: {agent: codex}\n    alternatives: [{agent: claude}]\n"
    )
    route = resolve_route(
        configured,
        role="qa",
        complexity="low",
        risk="low",
        available_agents={"codex", "claude", "opencode"},
        catalog=lambda _: [],
        unavailable={"codex": "backoff observado"},
    )
    assert (
        route.agent == "claude" and route.alternatives[0].reason == "backoff observado"
    )


def test_cli_status_and_notes_use_observed_gates(
    harness_bin: str, configured: Path
) -> None:
    config_file = configured / "harness.yaml"
    config_file.write_text(
        config_file.read_text().replace("gates: {}", "gates:\n  lint: {argv: ['true']}")
    )
    json_run(harness_bin, configured, "check", "all", "--json")
    save(harness_bin, configured)
    state = json_run(harness_bin, configured, "status", "--json")
    assert state["mission"] == "Continuar missão"
    assert {row["gate"]: row["status"] for row in state["quality_gates"]}[
        "lint"
    ] == "passed"
    text = invoke(harness_bin, configured, "report", "--format", "markdown")
    assert text.returncode == 0 and "Quality gates" in text.stdout
    result = json_run(
        harness_bin, configured, "report", "--notes", Path(".harness/notes").as_posix()
    )
    assert len(result["notes"]) == 4
    assert [entry["kind"] for entry in read_events(configured)] == [
        "validation_started",
        "validation_passed",
        "checkpoint_created",
    ]
