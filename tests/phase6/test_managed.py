import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from harness.cli import cli
from harness.config import Config
from harness.delegation import Brief, base_commit
from harness.local_state import edit_record
from harness.modes import Scope
from harness.orca import CONTRACT, WORKER_STOP_VERDICT, Orca, Runtime
from harness.orca_command import run_orca
from harness.orchestration import ORCA_RECORD, Orchestration, worker_provenance
from harness.project import HarnessError, git


class Native(Orca):
    environment = "local"

    def __init__(self, project: Path, worker_path: Path):
        self.project = project
        self.path = worker_path
        self.native_calls: list[tuple[str, ...]] = []
        self.rows = [
            {
                "dispatchId": "ctx_example",
                "taskId": "task_example",
                "runId": "run_example",
                "workspace": f"repo::{worker_path}",
                "state": "succeeded",
                "liveness": "live",
                "terminalState": "retained",
                "waitingOnHuman": False,
            }
        ]
        self.status = "completed"
        self.wait_verified = True

    def current_run(self) -> str:
        return "run_example"

    def probe(self) -> Runtime:
        return Runtime(
            "fixture",
            "fixture",
            True,
            True,
            "fixture",
            frozenset({CONTRACT, WORKER_STOP_VERDICT}),
        )

    def worktree(self, selector: str) -> dict[str, Any]:
        path = self.project if selector == f"path:{self.project}" else self.path
        return {
            "id": f"repo::{path}",
            "hostId": "local",
            "parentWorktreeId": f"repo::{self.project}"
            if path != self.project
            else None,
            "repoId": "repo",
            "path": str(path),
            "isMainWorktree": path == self.project,
        }

    def installed_agents(self, worktree: str) -> set[str]:
        return {"codex"}

    def tasks(self, run: str) -> list[dict[str, Any]]:
        return [{"id": row["taskId"], "status": self.status} for row in self.rows]

    def workers(self, run: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.rows]

    def worker(self, dispatch: str) -> dict[str, Any]:
        return next(dict(row) for row in self.rows if row["dispatchId"] == dispatch)

    def worker_detail(self, dispatch: str) -> dict[str, Any]:
        row = self.worker(dispatch)
        observation = {"status": row["liveness"], "exactWorker": True}
        if self.wait_verified:
            observation["agentWait"] = None
        return {
            "observation": observation,
            "terminalResource": {"ownerDispatchId": dispatch},
        }

    def read_worker(self, dispatch: str) -> dict[str, Any]:
        return {"projection": {"provider": {"id": "codex", "model": "fixture"}}}

    def call(
        self, *args: str, mutation: bool = False, timeout: float | None = None
    ) -> dict[str, Any]:
        if args[:2] == ("repo", "show"):
            return {"repo": {"id": "repo", "path": str(self.project), "kind": "git"}}
        if args[:2] == ("project", "setups"):
            return {"setups": []}
        if args[:2] == ("terminal", "show"):
            return {
                "terminal": {
                    "handle": os.environ.get("ORCA_TERMINAL_HANDLE"),
                    "worktreeId": f"repo::{self.project}",
                    "executionHostId": "local",
                }
            }
        self.native_calls.append(args)
        assert args[1] == "worker-release" and mutation
        self.rows[0].update(terminalState="released", liveness="exited")
        return {"state": "released"}


class Slots:
    def __init__(self) -> None:
        self.claimed = {"operation"}

    def reserve_worker(self, operation: str) -> None:
        self.claimed.add(operation)

    def settle_worker(self, operation: str) -> None:
        self.claimed.discard(operation)


@pytest.fixture
def setup(git_project: Path) -> tuple[Orchestration, Native, Slots]:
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
        "-m",
        "fixture",
    )
    worker = git_project.parent / "worker"
    git(git_project, "worktree", "add", "-b", "worker", str(worker))
    with edit_record(git_project, ORCA_RECORD) as record:
        record["runs"] = {"run_example": {}}
        record["operations"] = {
            "operation": {
                "operation": "operation",
                "run": "run_example",
                "task": "task_example",
                "task_key": "example",
                "dispatch": "ctx_example",
                "workspace": f"repo::{worker}",
                "status": "assigned",
                "write": ["src"],
                "base_commit": base_commit(worker, "HEAD"),
            }
        }
    native = Native(git_project, worker)
    return Orchestration(git_project, native), native, Slots()


def launch(service: Orchestration, slots: Slots, brief: Brief) -> dict[str, Any]:
    return service.start(
        brief,
        agent="codex",
        model=None,
        effort=None,
        run=None,
        selector=None,
        capacity=slots,
        timeout=3,
        max_attempts=1,
        validate_route=lambda *_: None,
    )


def test_native_bypass_is_visible_and_fenced(setup) -> None:
    service, native, slots = setup
    brief = Brief(
        "new",
        "Verify",
        "Fixture",
        "qa",
        "medium",
        "medium",
        ["docs"],
        [],
        ["pass"],
        ["review"],
        ["proof"],
        [],
    )
    with pytest.raises(HarnessError, match="dependência sem aceite"):
        launch(service, slots, replace(brief, depends_on=["task_example"]))
    native.rows.append(
        {
            "dispatchId": "ctx_direct",
            "taskId": "task_direct",
            "runId": "run_example",
            "workspace": str(native.path),
            "state": "ready",
            "liveness": "live",
            "terminalState": "active",
        }
    )
    view = service.snapshot()
    assert view["workers"][1]["provenance"] == "unverified"
    assert view["tasks"][1]["acceptance"] == "unverified"
    with pytest.raises(HarnessError, match="escopo conflitante"):
        launch(service, slots, brief)
    native.rows[1].update(terminalState="released", liveness="exited")
    with pytest.raises(HarnessError, match="dependência sem aceite"):
        launch(service, slots, replace(brief, depends_on=["task_direct"]))
    assert not native.native_calls and slots.claimed == {"operation"}


def test_release_dry_run_and_explicit_process_checks(setup) -> None:
    service, native, slots = setup
    native.wait_verified = False
    blocked = service.inspect_release("ctx_example")
    assert blocked["ready"] is False and "espera" in blocked["reason"]
    native.wait_verified = True
    (native.path / "local.txt").write_text("pending")
    assert service.inspect_release("ctx_example")["ready"] is False
    (native.path / "local.txt").unlink()
    plan = service.inspect_release("ctx_example", verify_gate=lambda *_: "receipt")
    assert plan["action"] == "release" and plan["requires_evidence"] is True
    assert plan["gate_receipt"] == "receipt"
    assert not native.native_calls and slots.claimed == {"operation"}
    released = service.release(
        "ctx_example", "verified", slots, verify_gate=lambda *_: "receipt"
    )
    assert released["review"]["gate_receipt"] == "receipt"
    assert (
        released["release_origin"] == "harness"
        and released["review_status"] == "reviewed"
    )
    assert not slots.claimed and native.path.is_dir()


def test_external_release_preserves_review_pending_until_verified(setup) -> None:
    service, native, slots = setup
    native.rows[0].update(terminalState="released", liveness="exited")
    assert service.snapshot()["tasks"][0]["acceptance"] == "pending"
    plan = service.inspect_release("ctx_example")
    assert plan["action"] == "record_external_release" and not plan["requires_evidence"]
    recorded = service.release("ctx_example", "Observed only", slots)
    assert (
        recorded["release_origin"] == "external"
        and recorded["review_status"] == "pending"
    )
    assert "review" not in recorded and not slots.claimed and not native.native_calls
    (native.path / "unsaved.txt").write_text("keep")
    with pytest.raises(HarnessError, match="não commitado"):
        service.release("ctx_example", "reviewed", slots, review_released=True)
    (native.path / "unsaved.txt").unlink()
    reviewed = service.release("ctx_example", "reviewed", slots, review_released=True)
    assert (
        reviewed["release_origin"] == "external"
        and reviewed["review"]["evidence"] == "reviewed"
    )
    assert service.snapshot()["tasks"][0]["acceptance"] == "reviewed"
    assert not native.native_calls


def test_idleness_requires_native_evidence() -> None:
    worker = {
        "dispatchId": "dispatch",
        "taskId": "task",
        "runId": "run",
        "workspace": "repo::/worktree",
        "state": "succeeded",
        "terminalState": "reclaimable",
        "liveness": "live",
    }
    entry = {
        "dispatch": "dispatch",
        "task": "task",
        "run": "run",
        "workspace": "repo::/worktree",
        "status": "assigned",
    }
    assert (
        worker_provenance(worker, "run", entry, managed_run=True)["activity"]
        == "unknown"
    )
    worker["autoReleaseAt"] = "2026-12-01T17:00:00Z"
    assert (
        worker_provenance(worker, "run", entry, managed_run=True)["activity"] == "idle"
    )


def test_release_cli_requires_current_worker_receipt(setup, monkeypatch) -> None:
    service, native, _ = setup
    config = Config("project", "0.3.0", "custom", "quick", {})
    monkeypatch.setattr("harness.orca.Orca", lambda *_: native)
    monkeypatch.setattr("harness.orca_command.read_config", lambda *_: config)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(native.path.parent / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(native.path.parent / "state"))
    receipt = {
        "receipt_id": "gate-receipt",
        "status": "passed",
        "validity": "stale",
        "commit": base_commit(native.path, "HEAD"),
    }

    def worker_receipts(path, _):
        assert path == native.path
        return {"integration": receipt}

    monkeypatch.setattr("harness.validation.recent_receipts", worker_receipts)
    args = cli("0.3.0").parse_args(
        [
            "orca",
            "release",
            "--dispatch",
            "ctx_example",
            "--gate",
            "integration",
            "--dry-run",
        ]
    )
    reports = []
    assert run_orca(args, service.project, config, reports.append) == 1
    assert reports[-1]["ready"] is False
    receipt["validity"] = "current"
    assert run_orca(args, service.project, config, reports.append) == 0
    assert reports[-1]["gate_receipt"] == "gate-receipt"
    assert not native.native_calls


@pytest.mark.parametrize(
    ("criteria", "minimum"),
    [
        ("risk: high\n", "engineering"),
        ("complexity: medium\n", "feature"),
        ("depends_on: [task_required]\n", "feature"),
    ],
)
def test_scoped_plan_checks_workflow_floor_read_only(
    git_project, criteria, minimum
) -> None:
    spec = git_project.parent / "brief.yaml"
    spec.write_text(
        "id: review\nobjective: Verify\ncontext: Fixture\nrole: qa\n"
        "acceptance: [pass]\ndeliverables: [review]\nevidence: [proof]\n" + criteria
    )
    config = Config("project", "0.3.0", "custom", "quick", {})
    args = cli("0.3.0").parse_args(
        ["orca", "plan", "--spec", str(spec), "--strategy", "direct"]
    )
    reports = []
    assert run_orca(args, git_project, config, reports.append) == 0
    assert "workflow" not in reports[-1]
    args.workflow_scope = Scope("mission", "example")
    args.effective_mode = "quick"
    with pytest.raises(HarnessError, match=rf"exige {minimum}.*harness mode set auto"):
        run_orca(args, git_project, config, reports.append)
    args.effective_mode = minimum
    assert run_orca(args, git_project, config, reports.append) == 0
    assert reports[-1]["workflow"] == {
        "scope": {"kind": "mission", "id": "example"},
        "effective": minimum,
    }
    assert not (git_project / ".git" / "engineering-harness").exists()
