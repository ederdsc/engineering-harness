import json
import os
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harness import events
from harness.project import HarnessError, common_dir


def log_path(project: Path) -> Path:
    return common_dir(project) / "engineering-harness" / "events.jsonl"


def test_record_contract(git_project: Path) -> None:
    emitted = events.emit_event(
        git_project,
        "validation_passed",
        source="harness",
        task="task_01",
        agent="opencode",
        model="openai/gpt-5.6",
        run="run_01",
        dispatch="ctx_01",
        status="passed",
        gate="all",
        duration_seconds=1.25,
        process_id=321,
        revision="51f7fb3",
        reason=None,
        evidence=["gate_result", "junit"],
        gates=[
            {
                "gate": "unit",
                "status": "passed",
                "required": True,
                "duration_seconds": 1.25,
                "exit_code": 0,
            },
            {"gate": "integration", "status": "not_configured", "exit_code": None},
        ],
    )
    assert len(emitted["id"]) == 32
    assert datetime.fromisoformat(emitted["timestamp"]).tzinfo == UTC
    assert emitted["project"] == git_project.name
    assert emitted["kind"] == "validation_passed"
    assert emitted["source"] == "harness"
    assert emitted["model"] == "openai/gpt-5.6"
    assert emitted["revision"] == "51f7fb3"
    assert emitted["evidence"] == ["gate_result", "junit"]
    assert emitted["gates"][0]["duration_seconds"] == 1.25
    assert "reason" not in emitted
    path = log_path(git_project)
    assert path.read_bytes().endswith(b"\n")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert events.read_events(git_project) == [emitted]


def test_supported_kinds_with_distinct_provenance(git_project: Path) -> None:
    cases = {
        "task_created": "runtime",
        "agent_started": "runtime",
        "task_dispatched": "runtime",
        "agent_blocked": "agent",
        "task_completed": "operator",
        "validation_started": "harness",
        "validation_failed": "harness",
        "validation_passed": "harness",
        "checkpoint_created": "harness",
        "worker_released": "runtime",
        "recovery_started": "operator",
        "recovery_completed": "git",
    }
    emitted = [
        events.emit_event(git_project, kind, source=source)
        for kind, source in cases.items()
    ]
    assert events.read_events(git_project) == emitted
    assert len({event["id"] for event in emitted}) == len(cases)


def test_concurrent_publication_across_worktrees(git_project: Path) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(git_project),
            "-c",
            "user.name=Harness Test",
            "-c",
            "user.email=harness@example.test",
            "commit",
            "-qm",
            "fixture",
            "--allow-empty",
        ],
        check=True,
    )
    other = git_project.parent / "linked"
    subprocess.run(
        [
            "git",
            "-C",
            str(git_project),
            "worktree",
            "add",
            "-q",
            "--detach",
            str(other),
        ],
        check=True,
    )
    script = """\
import sys
from pathlib import Path
from harness.events import emit_event, read_events

assert sys.stdin.read() == "start"
project = Path(sys.argv[1])
for index in range(10):
    emit_event(project, "task_created", source="runtime", task=f"task_{sys.argv[2]}_{index}")
    assert read_events(project, 1)
"""
    workers = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                script,
                str(other if index % 2 else git_project),
                str(index),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for index in range(6)
    ]
    results = []
    try:
        for worker in workers:
            assert worker.stdin is not None
            worker.stdin.write("start")
            worker.stdin.close()
        for worker in workers:
            worker.stdin = None
            results.append(worker.communicate(timeout=30))
        assert all(worker.returncode == 0 for worker in workers), results
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
            worker.communicate()

    rows = events.read_events(git_project)
    assert rows == events.read_events(other)
    assert {row["project"] for row in rows} == {git_project.name}
    assert len({row["id"] for row in rows}) == len(rows) == 60
    assert {row["task"] for row in rows} == {
        f"task_{worker}_{index}" for worker in range(6) for index in range(10)
    }


def test_retention_uses_count_and_size(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events, "MAX_EVENTS", 3)
    monkeypatch.setattr(events, "MAX_LOG_BYTES", 800)
    small = [
        events.emit_event(
            git_project, "task_created", source="runtime", task=f"task_{index}"
        )
        for index in range(4)
    ]
    assert events.read_events(git_project, limit=50) == small[-3:]
    assert events.read_events(git_project, limit=2) == small[-2:]
    large = events.emit_event(
        git_project, "task_completed", source="operator", evidence=["e" * 100] * 5
    )
    assert events.read_events(git_project) == [large]
    path = log_path(git_project)
    original = path.read_bytes()
    assert len(original) <= events.MAX_LOG_BYTES
    with pytest.raises(HarnessError, match="limite de tamanho"):
        events.emit_event(
            git_project, "task_completed", source="operator", evidence=["e" * 100] * 8
        )
    assert path.read_bytes() == original


def test_read_only_changes_no_files(git_project: Path) -> None:
    path = log_path(git_project)
    assert events.read_events(git_project) == []
    assert not path.parent.exists()
    first = events.emit_event(git_project, "task_created", source="harness")
    path.with_name("events.jsonl.lock").unlink()
    info = path.stat()
    assert events.read_events(git_project) == [first]
    assert events.read_events(git_project, limit=0) == []
    assert list(path.parent.iterdir()) == [path]
    assert (path.stat().st_ino, path.stat().st_mtime_ns) == (
        info.st_ino,
        info.st_mtime_ns,
    )


@pytest.mark.parametrize(
    ("kind", "source", "fields"),
    [
        ("unrecognized", "git", {}),
        ("agent_started", "orca", {}),
        ("task_completed", "agent", {"timestamp": "fabricated"}),
        ("task_completed", "agent", {"transcript": "private"}),
        ("task_completed", "agent", {"message": "private"}),
        ("task_completed", "harness", {"argv": ["pytest"]}),
        ("task_completed", "harness", {"config": {"api_key": "private"}}),
        ("task_completed", "harness", {"token": "private"}),
        ("agent_blocked", "agent", {"reason": "token=private"}),
        ("agent_blocked", "agent", {"reason": "line one\nline two"}),
        ("agent_started", "runtime", {"model": "vendor/sk-fakecredential"}),
        ("agent_started", "runtime", {"model": "https://example.test/model"}),
        ("agent_started", "runtime", {"model": "vendor/../model"}),
        ("agent_started", "runtime", {"process_id": True}),
        ("checkpoint_created", "harness", {"revision": 0}),
        ("validation_passed", "harness", {"duration_seconds": float("nan")}),
        ("validation_passed", "harness", {"duration_seconds": float("inf")}),
        ("validation_passed", "harness", {"duration_seconds": -1}),
        ("validation_passed", "harness", {"gate": "arbitrary"}),
        ("validation_passed", "harness", {"evidence": {"message": "private"}}),
        ("validation_passed", "harness", {"evidence": ["ghp_fakecredential"]}),
        (
            "validation_passed",
            "harness",
            {"gates": [{"gate": "unit", "status": "passed", "argv": ["pytest"]}]},
        ),
        (
            "validation_passed",
            "harness",
            {"gates": [{"gate": "unit", "status": "passed"}] * 2},
        ),
    ],
)
def test_rejects_content_before_creating_state(
    git_project: Path, kind: str, source: str, fields: dict[str, object]
) -> None:
    with pytest.raises(HarnessError) as rejected:
        events.emit_event(git_project, kind, source=source, **fields)
    assert "private" not in str(rejected.value)
    assert not log_path(git_project).parent.exists()


@pytest.mark.parametrize("limit", [-1, 1.5, True])
def test_rejects_invalid_read_limit(git_project: Path, limit: int) -> None:
    with pytest.raises(HarnessError, match="não negativo"):
        events.read_events(git_project, limit=limit)


def test_recovers_only_unterminated_tail(git_project: Path) -> None:
    first = events.emit_event(git_project, "agent_started", source="runtime")
    path = log_path(git_project)
    original = path.read_bytes()
    interrupted = original + b'{"kind":"task_compl'
    path.write_bytes(interrupted)
    assert events.read_events(git_project) == [first]
    assert path.read_bytes() == interrupted
    second = events.emit_event(git_project, "worker_released", source="runtime")
    assert events.read_events(git_project) == [first, second]
    suffix = path.read_bytes().removeprefix(original)
    assert json.loads(suffix) == second


def test_complete_invalid_record_blocks_read_and_append(git_project: Path) -> None:
    first = events.emit_event(git_project, "task_created", source="runtime")
    path = log_path(git_project)
    corrupt = (
        path.read_bytes() + json.dumps({**first, "argv": ["secret"]}).encode() + b"\n"
    )
    path.write_bytes(corrupt)
    for operation in (
        events.read_events,
        lambda project: events.emit_event(project, "task_created", source="runtime"),
    ):
        with pytest.raises(HarnessError, match="linha 2"):
            operation(git_project)
    assert path.read_bytes() == corrupt


def test_interrupted_replace_preserves_previous_snapshot(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = events.emit_event(
        git_project, "checkpoint_created", source="harness", revision=1
    )
    path = log_path(git_project)
    original = path.read_bytes()

    def interrupt(*args: object, **kwargs: object) -> None:
        raise OSError("interrupção antes da publicação")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(HarnessError, match="publicar"):
            events.emit_event(
                git_project, "checkpoint_created", source="harness", revision=2
            )
    assert path.read_bytes() == original
    second = events.emit_event(
        git_project, "checkpoint_created", source="harness", revision=2
    )
    assert events.read_events(git_project) == [first, second]


@pytest.mark.parametrize("name", ["events.jsonl", "events.jsonl.lock"])
def test_never_follows_log_or_lock_symlink(git_project: Path, name: str) -> None:
    path = log_path(git_project)
    target = git_project.parent / "preserved.txt"
    target.write_bytes(b"preserve")
    path.parent.mkdir()
    path.with_name(name).symlink_to(target)
    if name == "events.jsonl":
        with pytest.raises(HarnessError, match="ler"):
            events.read_events(git_project)
    with pytest.raises(HarnessError, match="publicar"):
        events.emit_event(git_project, "agent_started", source="runtime")
    assert target.read_bytes() == b"preserve"
