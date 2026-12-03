import hashlib
import json
import select
import signal
import subprocess

import pytest
import yaml

from harness.local_state import edit_record
from harness.orca import Orca, OrcaError
from harness.orca_command import legacy_authority
from harness.session import authority


@pytest.fixture
def context(harness_bin, tmp_path, monkeypatch):
    for name in ("HARNESS_MISSION", "HARNESS_RUN", "ORCA_TERMINAL_HANDLE"):
        monkeypatch.delenv(name, raising=False)
    settings = tmp_path / "settings"
    policy = settings / "engineering-harness/session.yaml"
    policy.parent.mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    projects = tmp_path / "projects"
    projects.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(settings))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("ORCA_CLI_COMMAND", str(tmp_path / "absent-orca"))
    monkeypatch.setenv("HARNESS_COORDINATOR", "first")
    policy.write_text(
        yaml.safe_dump(
            {
                "schema": 1,
                "roots": [str(projects)],
                "exclude": ["excluded"],
                "adoption": "auto",
                "allow_write": True,
            }
        )
    )
    return harness_bin, projects, policy


def git(root, *args):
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
            *args,
        ],
        text=True,
        capture_output=True,
        check=True,
    ).stdout


def repo(context, name):
    target = context[1] / name
    target.mkdir()
    git(target, "init", "-q")
    return target


def call(context, target, *args, code=0, raw=False):
    result = subprocess.run(
        [context[0], "--project", str(target), *args],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    return result.stdout if raw else json.loads(result.stdout)


def begin(context, project, title="Corrigir alertas"):
    return call(
        context,
        project,
        "session",
        "start",
        "--intent",
        "development",
        "--provider",
        "codex",
        "--title",
        title,
        "--complexity",
        "low",
        "--risk",
        "low",
        "--task",
        title,
        "--criterion",
        "Caso de regressão observado",
    )


def test_zero_friction_adopts_only_development_and_resumes(context):
    project = repo(context, "alerts")
    initial = call(context, project, "session", "discover", "--provider", "codex")
    assert initial["next"] == "start" and initial["status"] == "unconfigured"
    call(context, project, "session", "start", "--intent", "read")
    assert not (project / "harness.yaml").exists()
    first = begin(context, project)
    assert first["workflow"]["effective"] == "quick"
    assert first["checkpoint_revision"] == 1
    assert first["skills_suggested"]
    before = (project / "harness.yaml").read_bytes()
    assert yaml.safe_load(before)["profile"] == "custom"
    state = call(context, project, "status", "--json")
    assert state["mission"] == "Corrigir alertas"
    assert state["checkpoint"]["revision"] == 1
    assert [task["title"] for task in state["mission_tasks"]] == ["Corrigir alertas"]
    assert state["orchestration"]["workers"] == []
    resumed = call(
        context,
        project,
        "--mission-id",
        first["scope"]["id"],
        "session",
        "start",
        "--intent",
        "development",
        "--resume",
    )
    assert resumed["status"] == "resumed" and resumed["checkpoint_revision"] == 1
    assert (project / "harness.yaml").read_bytes() == before


def test_independent_watch_sees_first_demand_without_restarting(context):
    project = repo(context, "first-demand")
    observer = [
        context[0],
        "--project",
        str(project),
        "status",
        "--watch",
        "--json",
        "--interval",
        "1",
        "--notes",
        ".harness/generated",
    ]
    with subprocess.Popen(observer, stdout=subprocess.PIPE, text=True) as watch:
        try:
            assert watch.stdout is not None
            assert select.select([watch.stdout], [], [], 10)[0]
            pending = json.loads(watch.stdout.readline())
            assert pending["status"] == "awaiting_adoption"
            assert not (project / ".harness/generated").exists()
            begin(context, project, "Primeira demanda")
            for _ in range(10):
                assert select.select([watch.stdout], [], [], 10)[0]
                frame = json.loads(watch.stdout.readline())
                if frame.get("mission_tasks") and frame.get("checkpoint"):
                    break
            assert frame.get("mission") == "Primeira demanda"
            assert frame["mission_tasks"][0]["state"] == "pending"
            assert frame["next_action"] == frame["checkpoint"]["next_action"]
            note = project / ".harness/generated/CURRENT_MISSION.md"
            note_contents = note.read_text()
            assert "Primeira demanda" in note_contents
            assert "PROJECT_STATE.md" not in note_contents
        finally:
            watch.send_signal(signal.SIGINT)
            assert watch.wait(timeout=10) == 130


def test_existing_instructions_and_real_gate_are_preserved(context):
    project = repo(context, "existing")
    own = "# Instruções próprias\n".encode()
    (project / "AGENTS.md").write_bytes(own)
    (project / "tsconfig.json").write_text("{}\n")
    (project / "package.json").write_text(
        json.dumps(
            {
                "name": "fixture",
                "version": "1.0.0",
                "scripts": {
                    "lint": "node --version",
                    "test": "node --test checks.test.mjs",
                },
            }
        )
    )
    (project / "checks.test.mjs").write_text(
        "import { test } from 'node:test';\ntest('existing test', () => {});\n"
    )
    git(project, "add", ".")
    git(project, "commit", "-qm", "Existing project")
    first = begin(context, project)
    assert first["status"] == "started" and (project / "AGENTS.md").read_bytes() == own
    config = yaml.safe_load((project / "harness.yaml").read_text())
    assert config["profile"] == "typescript"
    assert set(config["gates"]) == {"lint", "unit"}
    assert call(context, project, "check", "lint", "--json")["passed"] is True
    assert call(context, project, "check", "unit", "--json")["passed"] is True
    assert call(context, project, "session", "discover")["status"] == "configured"


def test_policy_exclusions_preview_and_pin_fail_closed(context):
    excluded = repo(context, "excluded")
    assert begin(context, excluded)["status"] == "excluded"
    assert not (excluded / "harness.yaml").exists()
    project = repo(context, "pin")
    (project / "harness.yaml").write_text("harness_version: 9.9.0\n")
    view = begin(context, project)
    assert view["next"] == "resolve_pin" and view["project_version"] == "9.9.0"
    assert (project / "harness.yaml").read_text() == "harness_version: 9.9.0\n"
    policy = context[2]
    settings = yaml.safe_load(policy.read_text())
    settings["adoption"] = "preview"
    policy.write_text(yaml.safe_dump(settings))
    prospect = repo(context, "preview")
    assert begin(context, prospect)["status"] == "preview"
    assert not (prospect / "harness.yaml").exists()
    assert not (prospect / ".git/engineering-harness").exists()


def test_adoption_refuses_pending_changes_and_concurrent_git_operations(context):
    project = repo(context, "needs-review")
    source = project / "README.md"
    source.write_text("# Existing project\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "Baseline")
    start = (
        "session",
        "start",
        "--intent",
        "development",
        "--title",
        "Demanda",
        "--criterion",
        "Caso confirmado",
        "--complexity",
        "low",
        "--risk",
        "low",
    )
    source.write_text("# Existing uncommitted change\n")
    call(context, project, *start, code=2, raw=True)
    assert not (project / "harness.yaml").exists()
    assert "uncommitted" in source.read_text()
    git(project, "restore", "README.md")
    lock = project / ".git/index.lock"
    lock.touch()
    call(context, project, *start, code=2, raw=True)
    assert lock.is_file() and not (project / "harness.yaml").exists()
    lock.unlink()
    assert call(context, project, *start)["status"] == "started"


def test_worker_authority_does_not_create_a_mission(context, monkeypatch):
    project = repo(context, "worker")
    call(context, project, "init", raw=True)
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_worker")
    with edit_record(project, "orca.json") as record:
        record["operations"] = {
            "operation": {
                "dispatch": "ctx_worker",
                "task": "task_worker",
                "run": "run_worker",
                "workspace": f"repo::{project}",
                "terminal": "term_worker",
                "status": "assigned",
                "write": ["src"],
            }
        }
    assert begin(context, project)["authority"]["role"] == "worker"
    assert call(context, project, "status", "--json")["active_missions"] == []
    call(
        context,
        project,
        "mission",
        "start",
        "--title",
        "Recursive mission",
        code=2,
        raw=True,
    )
    call(
        context,
        project,
        "orca",
        "run-create",
        "--objective",
        "Recursive run",
        code=2,
        raw=True,
    )
    call(
        context,
        project,
        "mode",
        "set",
        "engineering",
        "--mission",
        "coordinator",
        code=2,
        raw=True,
    )
    call(
        context,
        project,
        "--mission-id",
        "coordinator",
        "checkpoint",
        "save",
        "--mission",
        "Conflicting step",
        "--next",
        "Unapproved",
        code=2,
        raw=True,
    )


def test_native_worker_is_found_without_a_coordinator_binding(context, monkeypatch):
    project = repo(context, "runtime-worker")
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_native")
    brief = {
        "terminal": "term_native",
        "dispatchId": "ctx_native",
        "taskId": "task_native",
        "workspace": f"runtime-repo::{project}",
    }
    monkeypatch.setattr(Orca, "__init__", lambda *_, **__: None)
    monkeypatch.setattr(Orca, "workers", lambda _: [brief])
    monkeypatch.setattr(
        Orca, "worker", lambda _, dispatch: {**brief, "runId": "run_native"}
    )
    assert authority(project)["role"] == "coordinator"
    assert legacy_authority(project, live=True) == {
        "role": "worker",
        "source": "runtime",
        "dispatch": "ctx_native",
        "task": "task_native",
        "run": "run_native",
        "write": None,
    }

    def unavailable(_, __):
        raise OrcaError("cli_timeout")

    monkeypatch.setattr(Orca, "worker", unavailable)
    rejected = legacy_authority(project, live=True)
    assert rejected is not None and rejected["role"] == "unverified_worker"


def test_watch_follows_real_declared_activity_and_rejects_ambiguous_scope(context):
    project = repo(context, "project")
    first = begin(context, project, "Primeira demanda")
    scope = first["scope"]["id"]
    git(project, "add", ".")
    git(project, "commit", "-qm", "Adopt")
    adjacent = context[1] / "linked"
    git(project, "worktree", "add", "-q", "--detach", str(adjacent))
    state = call(context, adjacent, "status", "--json")
    assert (
        state["mission"] == "Primeira demanda" and state["checkpoint"]["revision"] == 1
    )
    prefix = ("--mission-id", scope)
    call(
        context,
        project,
        *prefix,
        "mission",
        "task",
        "update",
        "implementation",
        "--state",
        "running",
        "--stage",
        "Implementar",
    )
    call(
        context,
        project,
        *prefix,
        "mission",
        "update",
        "--activity",
        "Alterando o filtro",
        "--next",
        "Verificar o caso",
        "--blocker",
        "Dados pendentes",
    )
    state = call(context, project, "status", "--json")
    assert state["mission_tasks"][0]["stage"] == "Implementar"
    assert state["mission_activity"]["current_activity"] == "Alterando o filtro"
    assert state["mission_tasks"][0]["source"] == "declared"
    assert state["blockers"] == ["Dados pendentes"]
    digest = hashlib.sha256((project / "harness.yaml").read_bytes()).hexdigest()
    second = begin(context, project, "Segunda demanda")
    state = call(context, project, "status", "--json")
    assert state["mission_selection"] == "ambiguous" and state["mission"] is None
    assert {row["id"] for row in state["active_missions"]} == {
        scope,
        second["scope"]["id"],
    }
    call(context, project, "mode", "set", "engineering", "--mission", scope)
    state = call(context, project, *prefix, "status", "--json")
    assert state["mode"] == "engineering" and state["mission"] == "Primeira demanda"
    assert hashlib.sha256((project / "harness.yaml").read_bytes()).hexdigest() == digest


def test_legacy_checkpoint_needs_reconciliation_before_registration(context):
    project = repo(context, "legacy")
    call(context, project, "init", raw=True)
    git(project, "add", ".")
    git(project, "commit", "-qm", "Baseline")
    args = ("--mission-id", "legacy-patch")
    call(
        context,
        project,
        *args,
        "checkpoint",
        "save",
        "--mission",
        "Correção legada",
        "--next",
        "Validar comportamento",
    )
    legacy = call(context, project, "status", "--json")
    assert legacy["mission"] == "Correção legada"
    assert legacy["mission_activity"]["status"] == "recorded"
    resume = (*args, "session", "start", "--intent", "development", "--resume")
    assert call(context, project, *resume)["status"] == "reconcile_checkpoint"
    call(
        context,
        project,
        *args,
        "recover",
        "--apply",
        "--expect-revision",
        "1",
        "--json",
    )
    assert call(context, project, *resume)["status"] == "resumed"
    assert (
        call(context, project, "status", "--json")["mission_activity"]["status"]
        == "active"
    )


def test_external_task_requires_same_run_with_a_reviewed_successful_delivery(context):
    project = repo(context, "delegated")
    call(context, project, "init", "--profile", "custom", raw=True)
    scope = ("--workflow-run", "run_pilot")
    call(context, project, *scope, "mission", "start", "--title", "Revisar mudança")
    call(
        context,
        project,
        *scope,
        "mission",
        "task",
        "add",
        "review",
        "--title",
        "Revisão",
        "--criterion",
        "Diff inspecionado",
        "--strategy",
        "external",
        "--runtime-task",
        "task_review",
    )
    complete = (
        *scope,
        "mission",
        "task",
        "update",
        "review",
        "--state",
        "completed",
        "--evidence",
        "Revisão assinada",
    )
    call(context, project, *complete, code=2, raw=True)
    operation = {
        "run": "wrong_run",
        "task": "task_review",
        "dispatch": "ctx_review",
        "status": "released",
        "review": {"evidence": "Git diff", "head": "cafe", "task_status": "completed"},
        "review_status": "reviewed",
    }
    with edit_record(project, "orca.json") as record:
        record["operations"] = {"fixture": operation}
    call(context, project, *complete, code=2, raw=True)
    with edit_record(project, "orca.json") as record:
        record["operations"]["fixture"]["run"] = "run_pilot"
    assert call(context, project, *complete)["state"] == "completed"
    assert call(context, project, *scope, "mission", "finish")["status"] == "completed"
    summary = call(context, project, "status", "--json")
    assert not summary["active_missions"]
    assert summary["mission_activity"]["status"] == "completed"
