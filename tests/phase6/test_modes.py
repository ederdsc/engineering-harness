import json
import signal
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from harness.local_state import edit_record
from harness.modes import Scope
from harness.project import common_dir


@pytest.fixture
def demo(harness_bin, git_project, monkeypatch):
    for name in ("HARNESS_MISSION", "HARNESS_RUN", "ORCA_TERMINAL_HANDLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ORCA_CLI_COMMAND", str(git_project / "missing-orca"))
    subprocess.run(
        [harness_bin, "--project", str(git_project), "init", "--mode", "quick"],
        check=True,
    )
    subprocess.run(["git", "-C", str(git_project), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(git_project),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    return harness_bin, git_project


def invoke(demo, *args, code=0, cwd=None):
    binary, project = demo
    result = subprocess.run(
        [binary, "--project", str(cwd or project), *args],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    return result.stdout


def read(demo, *args, **kwargs):
    return json.loads(invoke(demo, *args, **kwargs))


def test_default_override_precedence_and_workflow(demo, monkeypatch):
    _, project = demo
    original = (project / "harness.yaml").read_bytes()
    assert read(demo, "mode", "show")["effective"] == "quick"
    read(demo, "mode", "set", "feature", "--mission", "api")
    read(demo, "mode", "set", "engineering", "--run", "run_checks")
    monkeypatch.setenv("HARNESS_MISSION", "api")
    assert read(demo, "mode", "show")["effective"] == "feature"
    assert (
        read(demo, "mode", "show", "--run", "run_checks")["effective"] == "engineering"
    )
    assert read(demo, "--mission-id", "another", "mode", "show")["effective"] == "quick"
    assert "Feature" in invoke(demo, "workflow")
    assert "Quick" in invoke(demo, "workflow", "quick")
    assert read(demo, "status", "--json")["mode"] == "feature"
    assert read(demo, "config")["mode"] == "quick"
    assert (project / "harness.yaml").read_bytes() == original


def test_auto_escalates_and_refuses_downgrade(demo):
    def mode(value, *facts, code=0):
        return read(
            demo,
            "mode",
            "set",
            value,
            "--mission",
            "shared",
            "--json",
            *facts,
            code=code,
        )

    assert mode("auto", "--complexity", "low", "--risk", "low")["effective"] == "quick"
    assert (
        mode("auto", "--complexity", "low", "--risk", "low", "--independent-review")[
            "effective"
        ]
        == "feature"
    )
    assert mode("quick", code=2)["passed"] is False
    assert (
        mode("auto", "--complexity", "low", "--risk", "low", "--critical")["effective"]
        == "engineering"
    )
    assert (
        mode("auto", "--complexity", "low", "--risk", "low")["effective"]
        == "engineering"
    )
    assert mode("feature", code=2)["passed"] is False
    assert (
        read(demo, "mode", "set", "quick", "--mission", "fresh")["effective"] == "quick"
    )


def test_simultaneous_modes_and_checkpoint_transfer(demo, tmp_path):
    _, project = demo

    def create(name, mode):
        read(demo, "mode", "set", mode, "--mission", name)
        return read(
            demo,
            "--mission-id",
            name,
            "checkpoint",
            "save",
            "--mission",
            name,
            "--next",
            "Review",
        )

    with ThreadPoolExecutor(max_workers=2) as workers:
        one = workers.submit(create, "one", "quick")
        two = workers.submit(create, "two", "engineering")
        a, b = one.result(), two.result()
    assert a["revision"] == b["revision"] == 1 and a["schema"] == b["schema"] == 3
    assert (
        a["workflow"]["effective"] == "quick"
        and b["workflow"]["effective"] == "engineering"
    )
    transferred = tmp_path / "handoff.json"
    read(
        demo,
        "--mission-id",
        "two",
        "checkpoint",
        "export",
        "--output",
        str(transferred),
    )
    dest = tmp_path / "target"
    subprocess.run(["git", "clone", "-q", str(project), str(dest)], check=True)
    invoke(
        demo,
        "--mission-id",
        "other",
        "checkpoint",
        "import",
        "--input",
        str(transferred),
        cwd=dest,
        code=2,
    )
    read(
        demo,
        "--mission-id",
        "two",
        "checkpoint",
        "import",
        "--input",
        str(transferred),
        cwd=dest,
    )
    diagnostic = read(
        demo, "--mission-id", "two", "recover", "--dry-run", "--json", cwd=dest
    )
    assert (
        diagnostic["resume_allowed"]
        and diagnostic["workflow"]["effective"] == "engineering"
    )
    assert (
        read(demo, "mode", "show", "--mission", "two", cwd=dest)["effective"]
        == "engineering"
    )
    assert (
        read(
            demo, "mode", "set", "quick", "--mission", "two", "--json", cwd=dest, code=2
        )["passed"]
        is False
    )


def test_watch_ndjson_and_mission_notes(demo, tmp_path):
    binary, project = demo
    notes = project / ".harness/generated"
    manual = notes / "mission-watch" / "DECISIONS.md"
    manual.parent.mkdir(parents=True)
    manual.write_text("conteúdo da equipe\n")
    with subprocess.Popen(
        [
            binary,
            "--project",
            str(project),
            "--mission-id",
            "watch",
            "status",
            "--watch",
            "--interval",
            "1",
            "--json",
            "--notes",
            str(notes),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as watch:
        assert watch.stdout is not None
        try:
            initial = json.loads(watch.stdout.readline())
            assert initial["mode"] == "quick"
            read(demo, "mode", "set", "engineering", "--mission", "watch")
            observed = json.loads(watch.stdout.readline())
            if observed["mode"] != "engineering":
                observed = json.loads(watch.stdout.readline())
            assert observed["mode"] == "engineering"
        finally:
            watch.send_signal(signal.SIGINT)
            assert watch.wait(timeout=10) == 130
    assert manual.read_text() == "conteúdo da equipe\n"
    assert (
        "engineering" in (manual.parent / "CURRENT_MISSION.md").read_text().casefold()
    )


def test_export_requests_checkpoint_after_escalation_and_recovery_uses_previous(demo):
    _, project = demo
    name = "escalate"
    read(demo, "mode", "set", "quick", "--mission", name)
    prefix = ("--mission-id", name, "checkpoint")
    save = ("save", "--mission", "Test", "--next", "Verify")
    assert read(demo, *prefix, *save)["workflow"]["effective"] == "quick"
    read(demo, "mode", "set", "engineering", "--mission", name)
    invoke(demo, *prefix, "export", code=2)
    assert read(demo, *prefix, *save)["workflow"]["effective"] == "engineering"
    assert read(demo, *prefix, "export")["workflow"]["effective"] == "engineering"
    checkpoint = (
        common_dir(project)
        / "engineering-harness"
        / f"checkpoint-{Scope('mission', name).key}.json"
    )
    checkpoint.write_text("broken")
    diagnostic = read(
        demo, "--mission-id", name, "recover", "--dry-run", "--json", code=1
    )
    assert diagnostic["effective_workflow"]["source"] == "unverified"
    assert "corrupt_checkpoint" in {row["code"] for row in diagnostic["blockers"]}


def test_mission_checkpoint_keeps_registered_run(demo):
    _, project = demo
    with edit_record(project, "orca.json") as registry:
        registry["runs"] = {"run_review": {"created_at": "2026-01-01"}, "run_other": {}}
    prefix = (
        "--mission-id",
        "review",
        "checkpoint",
        "save",
        "--mission",
        "Test",
        "--next",
        "Verify",
    )
    first = read(demo, *prefix, "--run", "run_review")
    assert first["orchestration"]["run"] == "run_review"
    assert read(demo, *prefix)["orchestration"]["run"] == "run_review"
    invoke(demo, *prefix, "--run", "run_other", code=2)
    diagnostic = read(
        demo, "--mission-id", "review", "recover", "--dry-run", "--json", code=1
    )
    assert "external_reconciliation_required" in {
        row["code"] for row in diagnostic["blockers"]
    }
    explicit = read(
        demo,
        "--mission-id",
        "review",
        "recover",
        "--dry-run",
        "--observe-orca",
        "--json",
        code=1,
    )
    assert "runtime_unavailable" in {row["code"] for row in explicit["blockers"]}
