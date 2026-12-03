import json
import subprocess
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/phase5-pilots"


def run_pilot(
    tmp_path: Path, mode: str, variant: str, exit_code: int
) -> dict[str, Any]:
    command = subprocess.run(
        [str(SCRIPT), mode, variant],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
        timeout=180,
    )
    assert command.returncode == exit_code, (command.stdout, command.stderr)
    evidence = json.loads(command.stdout)
    assert (evidence["mode"], evidence["variant"]) == (mode, variant)
    assert evidence["workflow"] == f"# {mode.title()} Mode"
    config = evidence["config"]["result"]
    assert config["profile"] == "python" and config["mode"] == mode
    assert (
        config["harness_version"]
        == evidence["harness_version"]
        == version("engineering-harness")
    )
    assert not Path(config["root"]).exists()
    return evidence


def check_gates(
    evidence: dict[str, Any], key: str, expected: dict[str, tuple[str, int]]
) -> None:
    check = evidence[key]
    passed = all(status == "passed" for status, _ in expected.values())
    assert check["exit_code"] == int(not passed)
    assert check["result"]["passed"] == passed
    gates = {row["gate"]: row for row in check["result"]["gates"] if row["required"]}
    assert {
        name: (row["status"], row["exit_code"]) for name, row in gates.items()
    } == expected
    assert all(row["duration_seconds"] >= 0 for row in gates.values())


@pytest.mark.parametrize(
    ("variant", "code", "status"),
    [("green", 0, "passed"), ("red", 1, "test_evidence_missing")],
)
def test_quick_gate_checks_junit_even_when_pytest_exits_zero(
    tmp_path: Path, variant: str, code: int, status: str
) -> None:
    evidence = run_pilot(tmp_path, "quick", variant, code)
    assert evidence["config"]["result"]["gates"]["unit"]["evidence"] == "junit"
    check_gates(evidence, "check", {"unit": (status, 0)})


def test_feature_uses_same_validated_commit_before_and_after_integration(
    tmp_path: Path,
) -> None:
    evidence = run_pilot(tmp_path, "feature", "green", 0)
    expected = dict.fromkeys(("lint", "unit", "integration", "e2e"), ("passed", 0))
    for key in ("check", "integrated_check"):
        check_gates(evidence, key, expected)
    git = evidence["git"]
    assert git["diff_check_exit_code"] == 0
    assert git["base"] != git["candidate"] == git["integrated"]


def test_engineering_resumes_across_worktrees_and_reports_observed_gates(
    tmp_path: Path,
) -> None:
    evidence = run_pilot(tmp_path, "engineering", "green", 0)
    expected = dict.fromkeys(
        ("lint", "typecheck", "unit", "integration", "e2e", "security"), ("passed", 0)
    )
    check_gates(evidence, "check", expected)
    plan = evidence["plan"]["result"]
    assert plan["strategy"] == "native" and plan["task"]["write"] == []
    assert plan["task"]["acceptance"] and plan["task"]["evidence"]

    checkpoint = evidence["checkpoint"]["result"]
    assert checkpoint["commit"] == evidence["commit"]
    shared = evidence["shared_checkpoint"]["result"]
    assert shared["checkpoint"] == checkpoint
    assert shared["current"]["commit"] == checkpoint["commit"]
    assert shared["current"]["worktree"] != checkpoint["worktree"]

    blocked = evidence["blocked_recovery"]
    assert blocked["exit_code"] == 1 and not blocked["result"]["resume_allowed"]
    assert {row["code"] for row in blocked["result"]["blockers"]} == {
        "worktree_changed"
    }
    recovery = evidence["recovery"]["result"]
    assert recovery["resume_allowed"] and recovery["blockers"] == []
    assert recovery["checkpoint_revision"] == checkpoint["revision"]
    acknowledgment = evidence["acknowledgment"]["result"]["acknowledgment"]
    assert acknowledgment["owner"] == "phase5-pilot"
    assert acknowledgment["commit"] == checkpoint["commit"]
    assert acknowledgment["revision"] == checkpoint["revision"]

    status = evidence["status"]["result"]
    report = evidence["report"]["result"]
    assert (
        report["checkpoint"]["revision"]
        == status["checkpoint"]["revision"]
        == checkpoint["revision"]
    )
    assert report["quality_gates"] == status["quality_gates"]
    assert any(
        row["gate"] == "all" and row["status"] == "passed"
        for row in status["quality_gates"]
    )
    assert {
        row["gate"]: (row["status"], row["exit_code"])
        for row in status["quality_gates"]
        if row.get("required")
    } == expected
    events = {row["kind"] for row in status["events"]}
    assert {"validation_passed", "checkpoint_created", "recovery_completed"} <= events
    assert status["orchestration"]["status"] == "not_observed"
    assert status["orchestration"]["workers"] == []
    markdown = evidence["markdown"]["result"]
    assert f"**Missão** — {checkpoint['mission']}" in markdown
    assert "## Quality gates" in markdown


def test_engineering_gate_fails_when_stock_is_committed_before_ledger(
    tmp_path: Path,
) -> None:
    evidence = run_pilot(tmp_path, "engineering", "red", 1)
    check_gates(
        evidence,
        "check",
        {
            "lint": ("passed", 0),
            "typecheck": ("passed", 0),
            "unit": ("passed", 0),
            "integration": ("failed", 1),
            "e2e": ("passed", 0),
            "security": ("passed", 0),
        },
    )
    status = evidence["status"]["result"]
    assert "checkpoint" not in evidence
    assert any(row["kind"] == "validation_failed" for row in status["events"])
    assert any(
        row["gate"] == "integration" and row["status"] == "failed"
        for row in status["quality_gates"]
    )
    assert any(
        row["gate"] == "all" and row["status"] == "failed"
        for row in status["quality_gates"]
    )
