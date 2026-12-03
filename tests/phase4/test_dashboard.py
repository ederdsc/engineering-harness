import json
from pathlib import Path
from typing import Any

import pytest

from harness import dashboard, orca, update
from harness.admission import Admission, Policy
from harness.checkpoint import save_checkpoint
from harness.config import Config, Gate
from harness.local_state import edit_record
from harness.orca import CONTRACT, OrcaError, Runtime
from harness.project import HarnessError, git


@pytest.fixture
def config() -> Config:
    return Config(
        "fixture",
        "0.1.0",
        "custom",
        "engineering",
        {"lint": Gate(("true",), ".", 30, True, None), "build": None},
    )


@pytest.fixture(autouse=True)
def isolated_admission(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def event(kind: str, date: str, **fields: Any) -> dict[str, Any]:
    return {
        "id": f"event-{kind}-{date}",
        "timestamp": date,
        "project": "fixture",
        "kind": kind,
        "source": "harness",
        "fields": fields,
    }


def test_snapshot_without_orca_uses_mvp_git_gates_events_and_admission(
    git_project: Path,
    config: Config,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ORCA_CLI_COMMAND", str(tmp_path / "missing-orca"))
    git(
        git_project,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "--allow-empty",
        "-m",
        "Initial",
    )
    other = tmp_path / "other worktree"
    git(git_project, "worktree", "add", "-b", "other", str(other))
    (other / "pending.py").write_text("pass\n")
    checkpoint = save_checkpoint(
        git_project,
        "fixture",
        "Validar a fase",
        "Revisar gates",
        "editor",
        ["evidence.json"],
        ["Dependência pendente"],
        None,
    )
    reservation = Admission(git_project, Policy()).reserve_worker("fixture-operation")
    events = [
        event(
            "validation_failed",
            "2026-01-01T12:00:02Z",
            gate="lint",
            duration_seconds=1.2,
            transcript="transcript-canary",
        ),
        event("validation_started", "2026-01-01T12:00:01Z", gate="lint"),
        {
            **event("validation_passed", "2026-01-01T12:00:03Z", gate="lint"),
            "project": "other-project",
        },
        event(
            "agent_started",
            "2026-01-01T12:00:04Z",
            dispatch="ctx_fixture",
            process_id=123,
            agent="codex",
        ),
    ]
    snapshot = dashboard.status_snapshot(
        git_project, config, events=events, checkpoint=checkpoint
    )
    assert snapshot["checkpoint"]["revision"] == checkpoint["revision"]
    assert snapshot["checkpoint"]["commit"] == checkpoint["commit"]
    assert {row["state"] for row in snapshot["checkpoint"]["git_worktrees"]} == {
        "present"
    }
    assert snapshot["mission"] == "Validar a fase"
    assert snapshot["mode"] == "engineering"
    assert snapshot["coordinator"] == "editor"
    assert snapshot["blockers"] == ["Dependência pendente"]
    assert snapshot["orchestration"]["status"] == "not_observed"
    assert snapshot["orchestration"]["reason"] is None
    assert snapshot["orchestration"]["workers"] == []
    assert [row["kind"] for row in snapshot["events"]] == [
        "validation_started",
        "validation_failed",
        "agent_started",
    ]
    assert snapshot["events"][-1]["fields"]["process_id"] == 123
    gates = {row["gate"]: row for row in snapshot["quality_gates"]}
    assert gates["lint"]["status"] == "unverified"
    assert gates["lint"]["last_status"] == "failed"
    assert gates["lint"]["duration_seconds"] == 1.2
    assert gates["lint"]["required"] is True
    assert gates["build"]["status"] == "not_applicable"
    worktrees = {row["path"]: row for row in snapshot["git_worktrees"]}
    assert worktrees[str(git_project)]["dirty"] is False
    assert worktrees[str(other)]["branch"] == "other"
    assert worktrees[str(other)]["changes"] == [{"status": "??", "path": "pending.py"}]
    (managed,) = snapshot["managed_workers"]
    assert managed["reserving_pid"] == reservation["reserving_pid"]
    assert managed["duration_seconds"] >= 0
    assert snapshot["admission"]["outside_harness_accounted_for"] is False
    assert snapshot["resources"]["disk_free_bytes"] > 0
    assert not (git_project / ".harness").exists()

    report = dashboard.render_report(snapshot, "json")
    assert json.loads(report) == snapshot
    assert "transcript-canary" not in report
    assert "other-project" not in report
    markdown = dashboard.render_report(snapshot, "markdown")
    for item in ("Validar a fase", "Dependência pendente", "pending.py", "failed"):
        assert item in markdown
    with pytest.raises(HarnessError, match="Formato"):
        dashboard.render_report(snapshot, "xml")


class FixtureOrca:
    environment = "local"

    def __init__(self, project: Path, *, timeout: int = 20) -> None:
        self.project = project

    def probe(self) -> Runtime:
        return Runtime("fixture", "fixture", True, True, None, frozenset({CONTRACT}))

    def current_run(self) -> str:
        return "run_foreign"

    def worktree(self, selector: str) -> dict[str, str]:
        assert selector == f"path:{self.project}"
        return {"repoId": "repo", "path": str(self.project)}

    def workers(self, run: str) -> list[dict[str, Any]]:
        assert run == "run_local"
        return [
            {
                "dispatchId": "ctx_local",
                "taskId": "task_local",
                "workspace": f"repo::{self.project}",
                "liveness": "live",
                "state": "ready",
                "startedAt": "2026-01-01T00:00:00Z",
                "processId": 123,
                "transcript": "worker-transcript",
            },
            {
                "dispatchId": "ctx_foreign",
                "taskId": "task_foreign",
                "state": "ready",
                "workspace": f"other-repo::{self.project}",
            },
        ]

    def tasks(self, run: str) -> list[dict[str, Any]]:
        assert run == "run_local"
        return [
            {
                "id": "task_local",
                "title": "Executar gates",
                "dispatchId": "ctx_local",
                "status": "dispatched",
                "body": "task-description",
            },
            {"id": "task_pending", "title": "Revisar", "status": "pending"},
            {"id": "task_foreign", "title": "foreign-task"},
        ]

    def worker(self, dispatch: str) -> dict[str, Any]:
        return next(
            row for row in self.workers("run_local") if row["dispatchId"] == dispatch
        )

    def call(self, *args: str) -> dict[str, Any]:
        assert args == ("orchestration", "run-show", "--id", "run_local", "--full")
        return {
            "run": {
                "id": "run_local",
                "coordinator_handle": "terminal-fixture",
                "created_at": "2026-01-01T00:00:00Z",
                "objective": "run-description",
            }
        }


def test_snapshot_scopes_live_orca_and_falls_back_to_enhanced_checkpoint(
    git_project: Path,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with edit_record(git_project, "orca.json") as record:
        record["runs"] = {"run_local": {"created_at": "2026-01-01T00:00:00Z"}}
        record["operations"] = {
            "operation": {
                "operation": "fixture-operation",
                "run": "run_local",
                "task": "task_local",
                "dispatch": "ctx_local",
                "status": "assigned",
                "started_at": "2026-01-01T00:00:01Z",
                "requested": {
                    "agent": "codex",
                    "model": "fixture/model",
                    "token": "key",
                },
            },
        }
    checkpoint = {
        "project": "fixture",
        "revision": 2,
        "saved_at": "2026-01-01T00:00:00Z",
        "requirements": ["Preservar a revisão"],
        "decisions": [
            {"id": "adr-01", "decision": "Manter Git", "raw": "decision-raw"}
        ],
        "git_worktrees": [{"path": str(git_project), "commit": "abcd"}],
        "quality_gates": [
            {"gate": "lint", "status": "passed", "duration_seconds": 0.6}
        ],
        "orchestration": {
            "run": "run_local",
            "tasks": [{"id": "task_local", "status": "pending"}],
            "workers": [{"dispatchId": "ctx_local", "status": "assigned"}],
            "operations": [],
        },
    }
    monkeypatch.setattr(orca, "Orca", FixtureOrca)
    snapshot = dashboard.status_snapshot(
        git_project, config, events=[], checkpoint=checkpoint, observe_orca=True
    )
    assert snapshot["checkpoint"]["orchestration"]["tasks"][0]["status"] == "pending"
    assert snapshot["checkpoint"]["requirements"] == ["Preservar a revisão"]
    assert snapshot["checkpoint"]["git_worktrees"][0]["commit"] == "abcd"
    assert snapshot["quality_gates"][0]["status"] == "unverified"
    assert snapshot["quality_gates"][0]["last_status"] == "passed"
    orchestration = snapshot["orchestration"]
    assert orchestration["run"] == "run_local"
    assert orchestration["status"] == "live"
    assert orchestration["coordinator_bound"] is False
    assert snapshot["coordinator"] == "terminal-fixture"
    assert snapshot["duration_seconds"] > 0
    assert [row["id"] for row in orchestration["tasks"]] == [
        "task_local",
        "task_pending",
    ]
    (worker,) = orchestration["workers"]
    assert worker["dispatchId"] == "ctx_local"
    assert worker["processId"] == 123
    assert worker["duration_seconds"] > 0
    assert snapshot["progress"]["workers"] == {"running": 1}
    assert orchestration["operations"][0]["requested"] == {
        "agent": "codex",
        "model": "fixture/model",
    }
    report = dashboard.render_report(snapshot, "json")
    for text in (
        "foreign",
        "transcript",
        "task-description",
        "run-description",
        "decision-raw",
    ):
        assert text not in report

    def unavailable(_self: FixtureOrca) -> Runtime:
        raise OrcaError("runtime_unavailable")

    monkeypatch.setattr(FixtureOrca, "probe", unavailable)
    fallback = dashboard.status_snapshot(
        git_project, config, events=[], checkpoint=checkpoint, observe_orca=True
    )
    assert fallback["orchestration"]["status"] == "unavailable"
    assert fallback["orchestration"]["reason"] == "runtime_unavailable"
    assert fallback["orchestration"]["source"] == "checkpoint"
    assert fallback["orchestration"]["workers"] == [
        {"dispatchId": "ctx_local", "status": "assigned"}
    ]


def test_project_counts_verified_workers_when_mission_selection_is_ambiguous(
    git_project: Path,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with edit_record(git_project, "orca.json") as record:
        record["runs"] = {"run_local": {}}
        record["operations"] = {
            "local": {
                "run": "run_local",
                "task": "task_local",
                "dispatch": "ctx_local",
                "workspace": f"repo::{git_project}",
                "status": "assigned",
            }
        }
    monkeypatch.setattr(orca, "Orca", FixtureOrca)
    snapshot = dashboard.status_snapshot(
        git_project,
        config,
        events=[],
        checkpoint=None,
        select_run=False,
        observe_orca=True,
    )
    assert snapshot["orchestration"]["status"] == "selection_required"
    assert not snapshot["orchestration"]["workers"]
    assert snapshot["worktree_summary"]["workers_running"] == 1


def test_imported_run_reference_does_not_query_unknown_run(
    git_project: Path,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(orca, "Orca", FixtureOrca)
    monkeypatch.setattr(FixtureOrca, "current_run", lambda _: None)
    checkpoint = {"project": "fixture", "orchestration": {"run": "run_imported"}}
    snapshot = dashboard.status_snapshot(
        git_project, config, events=[], checkpoint=checkpoint, observe_orca=True
    )
    assert snapshot["orchestration"]["status"] == "unverified"
    assert snapshot["orchestration"]["run"] == "run_imported"
    assert snapshot["orchestration"]["coordinator_bound"] is None


def test_snapshot_accepts_flat_events_from_git_project_log(
    git_project: Path,
    config: Config,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ORCA_CLI_COMMAND", str(tmp_path / "missing-orca"))
    events = [
        {
            "id": "validated",
            "project": git_project.name,
            "timestamp": "2026-01-01T00:00:00.000000+00:00",
            "kind": "validation_passed",
            "source": "harness",
            "gate": "all",
            "gates": [{"gate": "lint", "status": "passed", "duration_seconds": 0.5}],
        },
        {
            "id": "claimed",
            "project": git_project.name,
            "timestamp": "2026-01-01T00:00:01.000000+00:00",
            "kind": "validation_failed",
            "source": "agent",
            "gate": "lint",
        },
    ]
    snapshot = dashboard.status_snapshot(
        git_project, config, events=events, checkpoint=None
    )
    first, second = snapshot["events"]
    assert first["fields"]["gates"] == events[0]["gates"]
    assert second["source"] == "agent"
    assert snapshot["quality_gates"][0]["status"] == "unverified"
    assert snapshot["quality_gates"][0]["last_status"] == "passed"
    assert snapshot["quality_gates"][0]["source"] == "harness"


def test_notes_update_only_untouched_generated_files(git_project: Path) -> None:
    state = git_project / "PROJECT_STATE.md"
    state.write_bytes(b"Human plan\n")
    directory = git_project / "doc space" / "notes"
    directory.mkdir(parents=True)
    manual = directory / "CHECKPOINT.md"
    manual.write_bytes(b"Manual checkpoint\n")
    snapshot = {
        "mission": "Primeira missão",
        "checkpoint": {"decisions": ["Decisão original"]},
        "events": [{"kind": "worker_released", "fields": {"reason": "<img src=x>"}}],
    }
    written = dashboard.write_notes(git_project, snapshot, directory)
    assert [path.name for path in written] == [
        "CURRENT_MISSION.md",
        "DECISIONS.md",
        "COMMUNICATION_LOG.md",
    ]
    mission, decisions, communication = written
    assert mission.read_bytes().startswith(dashboard.NOTE_MARKER)
    assert "../../PROJECT_STATE.md" in mission.read_text()
    assert "&lt;img src=x&gt;" in communication.read_text()
    assert dashboard.write_notes(git_project, snapshot, Path("doc space/notes")) == []
    changed = decisions.read_bytes() + b"Human edit\n"
    decisions.write_bytes(changed)
    assert dashboard.write_notes(
        git_project, {**snapshot, "mission": "Nova missão", "checkpoint": {}}, directory
    ) == [mission]
    assert "Nova missão" in mission.read_text()
    assert decisions.read_bytes() == changed
    assert manual.read_bytes() == b"Manual checkpoint\n"
    assert state.read_bytes() == b"Human plan\n"


def test_generated_note_preserves_concurrent_manual_edit(git_project, monkeypatch):
    notes = git_project / "notes"
    mission = notes / "CURRENT_MISSION.md"
    dashboard.write_notes(git_project, {"mission": "Original"}, notes)
    exchange = update._exchange
    edited = False

    def concurrent_edit(*args):
        nonlocal edited
        if not edited:
            edited = True
            mission.write_text("manual edit\n")
        exchange(*args)

    monkeypatch.setattr(update, "_exchange", concurrent_edit)
    with pytest.raises(HarnessError, match="Edição concorrente preservada"):
        dashboard.write_notes(git_project, {"mission": "Changed"}, notes)
    assert mission.read_text() == "manual edit\n"


def test_notes_reject_escape_links_and_nonregular_targets(
    git_project: Path,
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "sentinel"
    sentinel.write_text("intact")
    (git_project / "escaped").symlink_to(outside, target_is_directory=True)
    for path in (
        outside,
        Path("../outside"),
        Path("escaped/notes"),
        Path(".git/notes"),
    ):
        with pytest.raises(HarnessError):
            dashboard.write_notes(git_project, {}, path)
    notes = git_project / "notes"
    notes.mkdir()
    target = notes / "DECISIONS.md"
    target.symlink_to(sentinel)
    with pytest.raises(HarnessError):
        dashboard.write_notes(git_project, {}, notes)
    assert list(notes.iterdir()) == [target]
    assert list(outside.iterdir()) == [sentinel]
    assert sentinel.read_text() == "intact"
    target.unlink()
    target.mkdir()
    with pytest.raises(HarnessError):
        dashboard.write_notes(git_project, {}, notes)
    assert list(notes.iterdir()) == [target]
