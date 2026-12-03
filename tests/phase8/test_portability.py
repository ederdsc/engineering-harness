import json
import sys
from importlib.metadata import version

import pytest
import yaml

from harness import routing, terminal_dashboard
from harness.cli import cli, run
from harness.local_state import edit_record
from harness.orca import Orca
from harness.project import HarnessError, git
from harness.routing import Model


@pytest.fixture
def project(git_project, tmp_path, monkeypatch, capsys):
    settings = tmp_path / "config"
    policy = settings / "engineering-harness/session.yaml"
    policy.parent.mkdir(parents=True)
    policy.write_text(
        yaml.safe_dump(
            {
                "schema": 1,
                "roots": [str(tmp_path)],
                "adoption": "auto",
                "allow_write": True,
            }
        )
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(settings))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("HARNESS_COORDINATOR", "first-coordinator")
    monkeypatch.setenv("ORCA_TERMINAL_HANDLE", "foreign-terminal")
    monkeypatch.setenv("ORCA_CLI_COMMAND", "/unavailable")
    for name in (
        "HARNESS_RUN",
        "HARNESS_MISSION",
        "HARNESS_ROLE",
        "HARNESS_ASSIGNMENT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        Orca, "__init__", lambda *_args, **_kwargs: pytest.fail("implicit runtime call")
    )
    pin = version("engineering-harness")
    parser = cli(pin)

    def invoke(*args):
        code = run(parser.parse_args(["--project", str(git_project), *args]), pin)
        return code, capsys.readouterr().out

    (git_project / "harness.yaml").write_text(
        yaml.safe_dump(
            {
                "schema": 1,
                "project": "portable",
                "harness_version": pin,
                "profile": "custom",
                "mode": "feature",
                "gates": {
                    "lint": {
                        "argv": [
                            sys.executable,
                            "-c",
                            "from pathlib import Path; assert not Path('bad').exists()",
                        ]
                    }
                },
            }
        )
    )
    git(git_project, "add", ".")
    git(
        git_project,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgSign=false",
        "commit",
        "-qm",
        "Initial",
    )
    return git_project, invoke


def start(invoke, scope, complexity="low", risk="low", *facts):
    return invoke(
        "--mission-id",
        scope,
        "session",
        "start",
        "--intent",
        "development",
        "--title",
        scope,
        "--criterion",
        "Preserve behavior",
        "--complexity",
        complexity,
        "--risk",
        risk,
        *facts,
    )


def test_end_to_end_single_agent_changes_context_and_escalates(
    project, monkeypatch, tmp_path
):
    root, invoke = project
    _, discovery = invoke("session", "discover", "--provider", "codex")
    assert json.loads(discovery)["authority"]["id"] == "first-coordinator"
    start(invoke, "small")
    start(invoke, "feature", "medium")
    start(invoke, "large", "high", "high")
    _, status = invoke("status", "--json")
    assert {
        row["id"]: row["mode"] for row in json.loads(status)["active_missions"]
    } == {
        "small": "quick",
        "feature": "feature",
        "large": "engineering",
    }
    first = ("--mission-id", "small")
    invoke(*first, "mode", "set", "feature", "--risk", "medium")
    with pytest.raises(HarnessError, match="feature"):
        invoke(*first, "mode", "set", "quick")
    invoke(
        *first,
        "checkpoint",
        "save",
        "--mission",
        "small",
        "--evidence",
        "test report",
        "--next",
        "Run validation",
    )
    monkeypatch.setenv("HARNESS_COORDINATOR", "second-coordinator")
    monkeypatch.delenv("ORCA_TERMINAL_HANDLE")
    _, resume = invoke(
        *first,
        "session",
        "start",
        "--intent",
        "development",
        "--resume",
        "--provider",
        "claude",
    )
    assert json.loads(resume)["status"] == "reconcile_owner"
    _, plan = invoke(*first, "recover", "--dry-run")
    assert json.loads(plan)["resume_allowed"]
    invoke(*first, "recover", "--apply", "--expect-revision", "2")
    _, resume = invoke(
        *first,
        "session",
        "start",
        "--intent",
        "development",
        "--resume",
        "--provider",
        "claude",
    )
    assert json.loads(resume)["status"] == "resumed"
    invoke(
        *first,
        "mission",
        "task",
        "update",
        "implementation",
        "--state",
        "completed",
        "--evidence",
        "test report",
    )
    (root / "bad").touch()
    assert invoke("check", "lint", "--json")[0] == 1
    with pytest.raises(HarnessError, match="gates obrigatórios"):
        invoke(*first, "mission", "finish")
    (root / "bad").unlink()
    assert invoke("check", "lint", "--json")[0] == 0
    _, report = invoke(*first, "report", "--format", "json")
    assert json.loads(report)["orchestration"]["status"] == "not_observed"
    assert invoke(*first, "mission", "finish")[0] == 0


@pytest.mark.parametrize(
    ("capabilities", "concurrent", "independent", "write", "expected"),
    [
        ((), False, False, False, ("direct", "sequential", False)),
        (("delegation",), True, False, False, ("direct", "sequential", False)),
        (
            ("delegation", "communication"),
            True,
            False,
            True,
            ("native", "sequential", False),
        ),
        (
            ("delegation", "communication", "parallel"),
            True,
            False,
            False,
            ("native", "parallel", False),
        ),
        (
            ("delegation", "communication", "parallel"),
            True,
            False,
            True,
            ("native", "sequential", False),
        ),
        (
            ("delegation", "communication", "parallel", "isolation"),
            True,
            False,
            True,
            ("native", "parallel", True),
        ),
        (
            ("delegation", "communication"),
            False,
            True,
            False,
            (None, "sequential", False),
        ),
        (
            ("delegation", "communication", "independent_review"),
            False,
            True,
            False,
            ("native", "sequential", False),
        ),
    ],
)
def test_plans_using_only_observed_capabilities(
    project, tmp_path, capabilities, concurrent, independent, write, expected
):
    _, invoke = project
    spec = tmp_path / "brief.yaml"
    spec.write_text(
        yaml.safe_dump(
            {
                "id": "review",
                "objective": "Compare",
                "context": "Project",
                "role": "qa",
                "acceptance": ["Check tests"],
                "deliverables": ["Result"],
                "evidence": ["Report"],
                "write": ["src"] if write else [],
            }
        )
    )
    args = [
        "execution",
        "plan",
        "--spec",
        str(spec),
        "--host-workers",
        "0",
        "--project-workers",
        "0",
        "--active-isolations",
        "0",
    ]
    for capability in capabilities:
        args.extend(["--capability", capability])
    if concurrent:
        args.append("--concurrent")
    if independent:
        args.append("--independent-review")
    code, output = invoke(*args)
    plan = json.loads(output)
    assert (plan["strategy"], plan["schedule"], plan["isolation_required"]) == expected
    assert code == int(expected[0] is None)


def test_independent_review_missing_self_reported_and_stale(project):
    root, invoke = project
    start(invoke, "review", "medium", "medium", "--independent-review")
    args = ("--mission-id", "review")
    __, output = invoke(*args, "status", "--json")
    snapshot = json.loads(output)
    assert snapshot["review"]["status"] == "unavailable"
    assert snapshot["review"]["independent_required"]
    assert "Revisão independente pendente" in terminal_dashboard.render_operational(
        snapshot, width=110, height=35, color=False
    )
    task = (*args, "mission", "task", "update", "implementation")
    invoke(*task, "--state", "completed", "--evidence", "diff review")
    invoke("check", "lint", "--json")
    with pytest.raises(HarnessError, match="revisão independente"):
        invoke(*args, "mission", "finish")
    with pytest.raises(HarnessError, match="revisor distinto"):
        invoke(
            *task, "--reviewer", "first-coordinator", "--review-evidence", "feedback"
        )
    invoke(
        *task,
        "--reviewer",
        "authorized-peer",
        "--review-evidence",
        "reviews/approved.md",
    )
    assert (
        json.loads(invoke(*args, "status", "--json")[1])["review"]["status"]
        == "declared"
    )
    with pytest.raises(HarnessError, match="revisão independente"):
        invoke(*args, "mission", "finish")
    artifact = ".harness/generated/review.md"
    (root / ".git/info/exclude").write_text("/.harness/generated/\n")
    (root / artifact).parent.mkdir(parents=True)
    (root / artifact).write_text("Verified by a separate reviewer.\n")
    invoke(*task, "--reviewer", "authorized-peer", "--review-artifact", artifact)
    assert (
        json.loads(invoke(*args, "status", "--json")[1])["review"]["status"]
        == "verified_evidence"
    )
    (root / artifact).write_text("Modified artifact.\n")
    assert (
        json.loads(invoke(*args, "status", "--json")[1])["review"]["status"]
        == "unavailable"
    )
    with pytest.raises(HarnessError, match="revisão independente"):
        invoke(*args, "mission", "finish")
    (root / artifact).write_text("Verified by a separate reviewer.\n")
    with pytest.raises(HarnessError, match="Destino fora do projeto"):
        invoke(
            *task, "--reviewer", "authorized-peer", "--review-artifact", "../review.md"
        )
    (root / "changed").touch()
    invoke("check", "lint", "--json")
    with pytest.raises(HarnessError, match="revisão independente"):
        invoke(*args, "mission", "finish")
    (root / "changed").unlink()
    invoke("check", "lint", "--json")
    invoke(*args, "mission", "finish")


def test_native_worker_uses_portable_role_and_legacy_receipts_stay_historical(
    project, monkeypatch
):
    root, invoke = project
    monkeypatch.setenv("HARNESS_ROLE", "worker")
    monkeypatch.setenv("HARNESS_ASSIGNMENT", "assigned-by-runtime")
    _, discovery = invoke("session", "discover")
    assert json.loads(discovery)["authority"]["assignment"] == "assigned-by-runtime"
    with pytest.raises(HarnessError, match="coordenador"):
        invoke("mission", "start", "--title", "Nested mission")
    monkeypatch.delenv("HARNESS_ROLE")
    monkeypatch.delenv("HARNESS_ASSIGNMENT")
    with edit_record(root, "orca.json") as record:
        record["runs"] = {"historical": {}}
    _, output = invoke("status", "--json")
    assert json.loads(output)["orchestration"]["status"] == "not_observed"
    start(invoke, "continuation")
    invoke(
        "--mission-id",
        "continuation",
        "checkpoint",
        "save",
        "--mission",
        "continuation",
        "--next",
        "Resume",
    )
    assert invoke("--mission-id", "continuation", "recover", "--dry-run")[0] == 0


def test_route_respects_catalog_and_quota_without_launching(project, monkeypatch):
    root, invoke = project
    routing_file = root / ".harness/routing.yaml"
    routing_file.parent.mkdir()
    routing_file.write_text(
        yaml.safe_dump(
            {
                "schema": 1,
                "roles": {
                    "qa": {
                        "primary": {"agent": "codex", "model": "available-in-fixture"},
                        "alternatives": [{"agent": "claude"}],
                    }
                },
            }
        )
    )
    command = ("route", "--role", "qa", "--agent", "codex", "--agent", "claude")
    monkeypatch.setattr(routing, "provider_catalog", lambda root, agent: [])
    assert json.loads(invoke(*command)[1])["agent"] == "claude"
    monkeypatch.setattr(
        routing,
        "provider_catalog",
        lambda root, agent: [Model("available-in-fixture", frozenset())],
    )
    assert json.loads(invoke(*command)[1])["agent"] == "codex"
    invoke("provider-limit", "record", "--agent", "codex")
    assert json.loads(invoke(*command)[1])["agent"] == "claude"
    code, out = invoke("route", "--role", "qa", "--agent", "codex")
    assert code == 1
    assert json.loads(out)["selection"] is None


def test_plan_escalates_workflow_before_admitting_high_risk_work(project, tmp_path):
    _, invoke = project
    start(invoke, "originally-small")
    spec = tmp_path / "reclassified.yaml"
    spec.write_text(
        yaml.safe_dump(
            {
                "id": "implementation",
                "objective": "Change production configuration in review",
                "context": "Local test",
                "role": "qa",
                "risk": "high",
                "acceptance": ["Verify safeguards"],
                "deliverables": ["Report"],
                "evidence": ["Report"],
            }
        )
    )
    code, output = invoke(
        "--mission-id", "originally-small", "execution", "plan", "--spec", str(spec)
    )
    assert code == 1
    plan = json.loads(output)
    assert plan["strategy"] is None and plan["minimum_mode"] == "engineering"
