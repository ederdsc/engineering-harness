import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from harness.delegation import Brief, choose_strategy
from harness.orca import CONTRACT, MODEL_SELECTION, Orca, OrcaError, Runtime
from harness.orchestration import Orchestration, worker_state
from harness.project import HarnessError


def test_missing_orca_does_not_hide_the_core(
    monkeypatch: pytest.MonkeyPatch, harness_bin: str, git_project: Path
) -> None:
    monkeypatch.setenv("ORCA_CLI_COMMAND", "/tool-does-not-exist")
    command = [harness_bin, "--project", str(git_project)]
    subprocess.run([*command, "init"], check=True)
    subprocess.run([*command, "doctor"], check=True)
    result = subprocess.run(
        [*command, "orca", "probe", "--json"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1 and json.loads(result.stdout) == {
        "ready": False,
        "reason": "cli_missing",
    }


def test_transport_keeps_mutation_uncertainty_and_request_id(
    monkeypatch: pytest.MonkeyPatch, git_project: Path
) -> None:
    monkeypatch.setenv("ORCA_CLI_COMMAND", "git")
    client = Orca(git_project)

    def result(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            argv,
            1,
            json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "operation_unknown",
                        "data": {"orchestrationRequestId": "request-1"},
                    },
                }
            ),
        )

    monkeypatch.setattr(client, "_run", result)
    with pytest.raises(OrcaError) as caught:
        client.call("orchestration", "worker-start", mutation=True)
    assert caught.value.uncertain and caught.value.request_id == "request-1"


def test_runtime_uses_explicit_capabilities_instead_of_version_guess() -> None:
    with pytest.raises(OrcaError, match="capability_unavailable"):
        Runtime("1.4.278", "1.4.278", True, True, "runtime", frozenset()).require()
    with pytest.raises(OrcaError, match="runtime_unavailable"):
        Runtime(
            "1.4.278", "unknown", False, None, None, frozenset({CONTRACT})
        ).require()


class FixtureOrca(Orca):
    def __init__(self, project: Path):
        self.project = project
        self.environment = "local"
        self.run: str | None = None
        self.calls: list[tuple[str, ...]] = []
        self.failure: OrcaError | None = None
        self.released = False
        self.selected = False
        self.mismatch = False
        self.worker_path = project

    def probe(self) -> Runtime:
        return Runtime(
            "1.4.278",
            "1.4.278",
            True,
            True,
            "runtime",
            frozenset({CONTRACT, MODEL_SELECTION}),
        )

    def worktree(self, selector: str) -> dict[str, Any]:
        path = self.project if selector == f"path:{self.project}" else self.worker_path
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

    def current_run(self) -> str | None:
        return self.run

    def installed_agents(self, worktree: str) -> set[str]:
        return {"codex"}

    def worker(self, dispatch: str) -> dict[str, Any]:
        return {
            "dispatchId": "ctx_fixture",
            "taskId": "task_fixture",
            "runId": self.run,
            "state": "succeeded",
            "liveness": "exited" if self.released else "live",
            "workspace": f"repo::{self.worker_path}",
            "terminalState": "released" if self.released else "retained",
        }

    def tasks(self, run: str) -> list[dict[str, Any]]:
        return [{"id": "task_fixture", "status": "completed"}]

    def call(
        self, *args: str, mutation: bool = False, timeout: float | None = None
    ) -> dict[str, Any]:
        self.calls.append(args)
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
        if args[:2] == ("worktree", "list"):
            return {
                "truncated": False,
                "worktrees": [
                    self.worktree(f"path:{self.project}"),
                    self.worktree("child"),
                ],
            }
        if args[1] == "run-create":
            self.run = "run_fixture"
            return {"runId": self.run}
        if args[1] == "worker-start":
            if self.failure:
                raise self.failure
            assert (
                json.loads(Path(args[args.index("--spec-file") + 1]).read_text())["id"]
                == "fixture"
            )
            model = args[args.index("--model") + 1] if "--model" in args else None
            self.selected = model is not None
            return {
                "dispatchId": "ctx_fixture",
                "taskId": "task_fixture",
                "state": "ready",
                "effects": [{"kind": "worktree", "id": f"repo::{self.worker_path}"}],
                "launch": {"effective": {"model": "other" if self.mismatch else model}},
            }
        if args[1] == "worker-release":
            self.released = True
            return {"state": "released"}
        if args[1] == "worker-list":
            rows = (
                [self.worker("ctx_fixture")]
                if any(call[1] == "worker-start" for call in self.calls)
                and not self.failure
                else []
            )
            return {"workers": rows}
        return {"entries": []}


class Slots:
    def __init__(self) -> None:
        self.reservations: set[str] = set()

    def reserve_worker(self, operation: str) -> None:
        self.reservations.add(operation)

    def settle_worker(self, operation: str) -> None:
        self.reservations.remove(operation)


def commit(project: Path) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(project),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "--allow-empty",
            "-qm",
            "base",
        ],
        check=True,
    )


def brief(write: list[str] | None = None) -> Brief:
    return Brief(
        "fixture",
        "Verify",
        "Fixture only",
        "qa",
        "low",
        "low",
        write or [],
        [],
        ["pass"],
        ["review"],
        ["proof"],
        [],
    )


def start(
    service: Orchestration,
    capacity: Slots,
    *,
    work: Brief | None = None,
    selector: str | None = None,
) -> dict[str, Any]:
    return service.start(
        work or brief(),
        agent="codex",
        model="fixture/model" if selector else None,
        effort="low" if selector else None,
        run=None,
        selector=selector,
        capacity=capacity,
        timeout=5,
        max_attempts=1,
        validate_route=lambda *_: None,
    )


def test_unknown_start_blocks_duplicate_and_holds_capacity(git_project: Path) -> None:
    commit(git_project)
    client = FixtureOrca(git_project)
    service = Orchestration(git_project, client)
    service.create_run("fixture")
    capacity = Slots()
    client.failure = OrcaError("unknown", uncertain=True)
    with pytest.raises(OrcaError):
        start(service, capacity)
    with pytest.raises(HarnessError, match="reconciliação"):
        start(service, capacity)
    assert len(capacity.reservations) == 1
    assert sum(call[1] == "worker-start" for call in client.calls) == 1
    assert worker_state({"state": "ready", "liveness": "unverifiable"}) == "unknown"


def test_lifecycle_checks_ownership_and_preserves_artifact(git_project: Path) -> None:
    commit(git_project)
    child = git_project.parent / "feature"
    subprocess.run(
        ["git", "-C", str(git_project), "worktree", "add", "-b", "feature", str(child)],
        check=True,
    )
    client = FixtureOrca(git_project)
    client.worker_path = child
    service = Orchestration(git_project, client)
    service.create_run("fixture")
    capacity = Slots()
    result = start(service, capacity, selector=f"path:{child}")
    assert (
        result["requested"]["model"] == result["effective"]["model"] == "fixture/model"
    )
    assert client.selected
    start_call = next(call for call in client.calls if call[1] == "worker-start")
    assert "--repo" not in start_call
    with pytest.raises(HarnessError, match="ausente"):
        service.release("unowned", "verified", capacity)
    output = child / "untracked"
    output.write_text("work in progress")
    with pytest.raises(HarnessError, match="não commitado"):
        service.release(result["dispatch"], "verified", capacity)
    assert output.exists() and not client.released and capacity.reservations
    output.unlink()
    released = service.release(result["dispatch"], "verified", capacity)
    assert (
        released["status"] == "released"
        and released["review"]["evidence"] == "verified"
    )
    assert not capacity.reservations and child.is_dir()


def test_delegation_prefers_direct_and_native_before_external() -> None:
    assert choose_strategy(brief(), "auto", "quick") == "direct"
    assert choose_strategy(brief(), "auto", "feature") == "native"
    assert choose_strategy(brief(["src"]), "auto", "feature") == "external"
    with pytest.raises(HarnessError, match="somente de leitura"):
        choose_strategy(brief(["src"]), "native", "engineering")


def test_validated_rejection_releases_capacity_but_enforces_attempt_limit(
    git_project: Path,
) -> None:
    commit(git_project)
    client = FixtureOrca(git_project)
    service = Orchestration(git_project, client)
    service.create_run("fixture")
    capacity = Slots()
    client.failure = OrcaError("invalid_argument")
    with pytest.raises(OrcaError, match="invalid_argument"):
        start(service, capacity)
    assert not capacity.reservations
    with pytest.raises(HarnessError, match="Limite de tentativas"):
        start(service, capacity)
    assert sum(call[1] == "worker-start" for call in client.calls) == 1


def test_explicit_model_substitution_is_reported_and_fenced(git_project: Path) -> None:
    commit(git_project)
    client = FixtureOrca(git_project)
    client.mismatch = True
    service = Orchestration(git_project, client)
    service.create_run("fixture")
    capacity = Slots()
    selector = f"path:{git_project}"
    result = start(service, capacity, selector=selector)
    assert result["status"] == "model_mismatch"
    assert result["effective"]["model"] == "other" and capacity.reservations
    with pytest.raises(HarnessError, match="reconciliação"):
        start(service, capacity, selector=selector)


def test_worker_writes_require_independent_target_and_git_scope(
    git_project: Path,
) -> None:
    commit(git_project)
    client = FixtureOrca(git_project)
    service = Orchestration(git_project, client)
    service.create_run("fixture")
    capacity = Slots()
    scope = brief(["src"])
    with pytest.raises(HarnessError, match="dedicado"):
        start(service, capacity, work=scope, selector=f"path:{git_project}")

    feature = git_project.parent / "feature"
    subprocess.run(
        [
            "git",
            "-C",
            str(git_project),
            "worktree",
            "add",
            "-b",
            "feature",
            str(feature),
        ],
        check=True,
    )
    client.worker_path = feature
    result = start(service, capacity, work=scope, selector=f"path:{feature}")
    unexpected = feature / "outside.txt"
    unexpected.write_text("keep me")
    subprocess.run(["git", "-C", str(feature), "add", unexpected.name], check=True)
    commit(feature)
    with pytest.raises(HarnessError, match="fora do escopo"):
        service.release(result["dispatch"], "verified", capacity)
    assert unexpected.read_text() == "keep me" and not client.released


def test_direct_creation_pins_parent_and_separates_display_from_branch(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.admission import Admission

    commit(git_project)
    child = git_project.parent / "allocated"
    subprocess.run(
        [
            "git",
            "-C",
            str(git_project),
            "worktree",
            "add",
            "-b",
            "technical-branch",
            str(child),
        ],
        check=True,
    )
    client = FixtureOrca(git_project)
    client.worker_path = child
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_coordinator")
    monkeypatch.setattr(Admission, "check_resources", lambda *_: None)
    original = client.call

    def native(*args: str, **kwargs: Any) -> dict[str, Any]:
        if args[:2] == ("worktree", "create"):
            assert args[args.index("--parent-worktree") + 1] == "active"
            assert args[args.index("--name") + 1] == "ct-sync-back"
            assert args[args.index("--branch") + 1] == "technical-branch"
            assert "--no-parent" not in args
            return {"worktree": {"path": str(child)}}
        return original(*args, **kwargs)

    monkeypatch.setattr(client, "call", native)
    service = Orchestration(git_project, client)
    result = service.create_worktree(
        "technical-branch",
        "HEAD",
        project_name="CT",
        scope={"id": "sync"},
        role="backend",
    )
    assert result["path"] == str(child)


def test_readonly_reuses_coordinator_and_foreign_terminal_is_rejected(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit(git_project)
    client = FixtureOrca(git_project)
    service = Orchestration(git_project, client)
    service.create_run("fixture")
    assert start(service, Slots())["workspace"] == f"repo::{git_project}"
    native = next(
        call for call in client.calls if call[:2] == ("orchestration", "worker-start")
    )
    assert native[native.index("--worktree") + 1] == f"id:repo::{git_project}"
    original = client.call
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "term_foreign")

    def foreign(*args: str, **kwargs: Any) -> dict[str, Any]:
        if args[:2] == ("terminal", "show"):
            return {
                "terminal": {
                    "handle": "term_foreign",
                    "executionHostId": "ssh:other",
                    "worktreeId": f"repo::{git_project}",
                }
            }
        return original(*args, **kwargs)

    monkeypatch.setattr(client, "call", foreign)
    with pytest.raises(HarnessError, match="outro workspace ou host"):
        service.repository_binding()


def test_archive_checks_uncommitted_files_and_preserves_checkout(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.local_state import edit_record
    from harness.orchestration import ORCA_RECORD

    commit(git_project)
    child = git_project.parent / "reviewed"
    subprocess.run(
        [
            "git",
            "-C",
            str(git_project),
            "worktree",
            "add",
            "-b",
            "reviewed",
            str(child),
        ],
        check=True,
    )
    client = FixtureOrca(git_project)
    client.worker_path = child
    service = Orchestration(git_project, client)
    original = client.call

    def native(*args: str, **kwargs: Any) -> dict[str, Any]:
        if args[:2] == ("terminal", "list"):
            return {"truncated": False, "terminals": []}
        if args[:2] == ("agent", "list"):
            return {"agents": []}
        return original(*args, **kwargs)

    monkeypatch.setattr(client, "call", native)
    with edit_record(git_project, ORCA_RECORD) as record:
        record["worktrees"] = {
            "reviewed": {
                "status": "created",
                "worktree": {"path": str(child), "id": f"repo::{child}"},
            }
        }
    (child / "pending").write_text("protect")
    with pytest.raises(HarnessError, match="mudanças pendentes"):
        service.archive_worktree(f"path:{child}", preserve_ref=None, apply=True)
    (child / "pending").unlink()
    assert not service.archive_worktree(
        f"path:{child}", preserve_ref=None, apply=False
    )["applied"]
    assert "archived_worktrees" not in service.local()
    assert service.archive_worktree(f"path:{child}", preserve_ref=None, apply=True)[
        "applied"
    ]
    assert child.exists() and str(child) in service.local()["archived_worktrees"]


def test_worktree_reservation_counts_git_links_and_pending_operations(
    git_project: Path,
) -> None:
    from harness.worktree_policy import reserve_worktree

    commit(git_project)
    child = git_project.parent / "occupied"
    subprocess.run(
        ["git", "-C", str(git_project), "worktree", "add", "--detach", str(child)],
        check=True,
    )
    pending = {
        "operations": {"worker": {"status": "unknown", "creates_worktree": True}}
    }
    with pytest.raises(HarnessError, match="Limite de worktrees"):
        reserve_worktree(git_project, pending, 2, set())
    reserve_worktree(git_project, pending, 3, set())


def test_unbound_observer_can_read_registered_runs(
    git_project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ORCA_CLI_COMMAND", "git")
    orca = Orca(git_project)

    def unbound(*_args: str) -> dict[str, Any]:
        raise OrcaError("no_active_sender_terminal")

    monkeypatch.setattr(orca, "call", unbound)
    assert orca.current_run() is None


def test_audit_finds_orphan_duplicate_and_unmanaged_settled_worker(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit(git_project)
    child = git_project.parent / "orphan"
    subprocess.run(
        ["git", "-C", str(git_project), "worktree", "add", "-b", "orphan", str(child)],
        check=True,
    )
    client = FixtureOrca(git_project)
    client.worker_path = child
    original = client.call

    def native(*args: str, **kwargs: Any) -> dict[str, Any]:
        assert not kwargs.get("mutation")
        if args[:2] == ("worktree", "list"):
            orphan = {**client.worktree("child"), "parentWorktreeId": None}
            return {
                "truncated": False,
                "worktrees": [client.worktree(f"path:{git_project}"), orphan],
            }
        if args[:2] == ("repo", "list"):
            return {
                "repos": [
                    {"id": "repo", "path": str(git_project)},
                    {"id": "duplicate", "path": str(child)},
                ]
            }
        if args[:2] == ("orchestration", "run-list"):
            return {"runs": [{"id": "raw-run"}]}
        if args[:2] == ("orchestration", "worker-list"):
            return {"workers": [{**client.worker("ctx_fixture"), "runId": "raw-run"}]}
        return original(*args, **kwargs)

    monkeypatch.setattr(client, "call", native)
    findings = Orchestration(git_project, client).audit_worktrees()["findings"]
    assert {row["code"] for row in findings} == {
        "duplicate_registration",
        "orphan_worktree",
        "unassociated_worktree",
        "settled_worker_retained",
    }
    assert child.exists()
    assert not (git_project / ".git" / "engineering-harness").exists()
