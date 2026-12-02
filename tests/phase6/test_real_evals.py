import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

METRICS = (
    "acceptance_passed",
    "tests_passed",
    "tests_total",
    "regressions",
    "rework_cycles",
    "human_interventions",
    "wall_ms",
    "cpu_ms",
    "peak_rss_bytes",
    "tokens_total",
    "cost_microusd",
)


def invoke(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "evals", *args],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        check=False,
    )


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def frozen_plan(tmp_path: Path, git_project: Path) -> Path:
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
            "--allow-empty",
            "-qm",
            "initial",
        ],
        check=True,
    )
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=git_project, text=True
    ).strip()
    task, acceptance, path = (
        tmp_path / "task.md",
        tmp_path / "acceptance.md",
        tmp_path / "plan.json",
    )
    task.write_text("# Descrição\n", encoding="utf-8")
    acceptance.write_text("# Verificadores independentes\n", encoding="utf-8")
    result = invoke(
        "plan-real",
        "--project",
        str(git_project),
        "--commit",
        revision,
        "--task",
        str(task),
        "--acceptance",
        str(acceptance),
        "--criteria-total",
        "3",
        "--provider",
        "synthetic-provider",
        "--model",
        "synthetic-model",
        "--effort",
        "medium",
        "--environment",
        "fixture-image-v1",
        "--runtime",
        "fixture-runtime-v1",
        "--pairs",
        "2",
        "--max-wall-seconds",
        "180",
        "--max-tokens",
        "5000",
        "--max-cost-microusd",
        "1000000",
        "--output",
        str(path),
    )
    assert result.returncode == 0, result.stderr
    assert (
        subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=git_project, text=True
        )
        == ""
    )
    return path


def measured(value: int, source: str) -> dict[str, Any]:
    return {"value": value, "source": source, "reference": "evidence-123"}


def unavailable() -> dict[str, Any]:
    return {"value": None, "source": "unavailable", "reason": "counter_not_reported"}


@pytest.fixture
def observations(frozen_plan: Path) -> dict[str, Any]:
    plan = json.loads(frozen_plan.read_text())
    arms = []
    for entry in plan["schedule"]:
        for position, arm in enumerate(entry["order"], 1):
            treatment = arm == "with_harness"
            evidence = {metric: unavailable() for metric in METRICS}
            evidence.update(
                acceptance_passed=measured(3 if treatment else 2, "reviewer"),
                tests_passed=measured(3, "test_report"),
                tests_total=measured(3, "test_report"),
                wall_ms=measured(25_000 if treatment else 35_000, "clock"),
                tokens_total=measured(4_000, "provider"),
                cost_microusd=measured(250_000, "provider"),
            )
            arms.append(
                {
                    "pair": entry["pair"],
                    "position": position,
                    "variant": arm,
                    "context": dict(plan["context"]),
                    "execution_ref": f"fixture-session-{len(arms) + 1}",
                    "budget_control_ref": "fixture-cap-123",
                    "harness_version": plan["harness_version"] if treatment else None,
                    "measurements": evidence,
                }
            )
    return {"schema": 1, "plan_sha256": sha(frozen_plan), "arms": arms}


def compare(
    plan: Path, observations: dict[str, Any], **env: str
) -> tuple[subprocess.CompletedProcess[str], Path]:
    input_path = plan.with_name("observations.json")
    output = plan.with_name("report.json")
    input_path.write_text(json.dumps(observations))
    return invoke(
        "compare-real",
        "--plan",
        str(plan),
        "--observations",
        str(input_path),
        "--authorization",
        "APPROVAL-123",
        "--output",
        str(output),
        **env,
    ), output


def test_real_plan_freezes_inputs_and_alternates_order(frozen_plan: Path) -> None:
    plan = json.loads(frozen_plan.read_text())
    assert plan["context"]["task_sha256"] == sha(frozen_plan.with_name("task.md"))
    assert plan["context"]["acceptance_sha256"] == sha(
        frozen_plan.with_name("acceptance.md")
    )
    assert plan["schedule"] == [
        {"pair": 1, "order": ["without_harness", "with_harness"]},
        {"pair": 2, "order": ["with_harness", "without_harness"]},
    ]
    assert plan["budget_per_arm"] == {
        "wall_ms": 180_000,
        "tokens_total": 5000,
        "cost_microusd": 1_000_000,
    }


def test_real_comparison_reports_only_observed_paired_differences(
    frozen_plan: Path, observations: dict[str, Any]
) -> None:
    result, report_path = compare(frozen_plan, observations, PATH="")
    assert result.returncode == 0, result.stderr
    report = json.loads(report_path.read_text())
    assert report["plan_sha256"] == sha(frozen_plan)
    assert report["observations_sha256"] == sha(
        frozen_plan.with_name("observations.json")
    )
    assert report["authorization"] == "APPROVAL-123"
    assert report["evidence_origin"] == "operator_recording"
    assert report["summary"] == {"eligible_pairs": 2, "excluded_pairs": 0}
    for pair in report["pairs"]:
        delta = pair["with_minus_without"]
        assert delta["acceptance_passed"] == {"value": 1}
        assert delta["wall_ms"] == {"value": -10_000}
        assert delta["peak_rss_bytes"] == {
            "value": None,
            "reason": "measurement_unavailable",
        }


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("provider", "different-fixture"),
        ("model", "different-fixture"),
        ("runtime", "different-fixture"),
        ("environment", "different-fixture"),
        ("effort", "high"),
        ("revision", "0" * 40),
        ("task_sha256", "0" * 64),
        ("acceptance_sha256", "0" * 64),
    ],
)
def test_real_comparison_rejects_mismatched_arm_context(
    frozen_plan: Path, observations: dict[str, Any], field: str, replacement: str
) -> None:
    observations["arms"][1]["context"][field] = replacement
    result, report_path = compare(frozen_plan, observations)
    assert result.returncode == 2
    assert "contexto observado diverge" in result.stderr
    assert not report_path.exists()


def test_real_comparison_rejects_modified_plan_and_reordered_arms(
    frozen_plan: Path, observations: dict[str, Any]
) -> None:
    plan = json.loads(frozen_plan.read_text())
    plan["budget_per_arm"]["tokens_total"] += 100
    frozen_plan.write_text(json.dumps(plan))
    result, report_path = compare(frozen_plan, observations)
    assert result.returncode == 2 and "outro plano" in result.stderr
    assert not report_path.exists()
    observations["plan_sha256"] = sha(frozen_plan)
    observations["arms"][:2] = reversed(observations["arms"][:2])
    result, report_path = compare(frozen_plan, observations)
    assert result.returncode == 2 and "ordem observada" in result.stderr
    assert not report_path.exists()


def test_real_comparison_excludes_budget_excess_and_unmeasured_budget(
    frozen_plan: Path, observations: dict[str, Any]
) -> None:
    observations["arms"][0]["measurements"]["tokens_total"] = measured(
        6_000, "provider"
    )
    observations["arms"][2]["measurements"]["cost_microusd"] = unavailable()
    result, report_path = compare(frozen_plan, observations)
    assert result.returncode == 1
    report = json.loads(report_path.read_text())
    assert report["summary"] == {"eligible_pairs": 0, "excluded_pairs": 2}
    assert report["pairs"][0]["arms"][0]["budget_status"]["tokens_total"] == "exceeded"
    assert (
        report["pairs"][1]["arms"][0]["budget_status"]["cost_microusd"] == "unverified"
    )
    assert report["pairs"][0]["with_minus_without"]["acceptance_passed"] == {
        "value": None,
        "reason": "budget_not_verified",
    }


def test_real_comparison_preserves_output_and_requires_authorization(
    frozen_plan: Path, observations: dict[str, Any]
) -> None:
    result, report_path = compare(frozen_plan, observations)
    assert result.returncode == 0
    original = report_path.read_bytes()
    second, _ = compare(frozen_plan, observations)
    assert second.returncode == 2 and report_path.read_bytes() == original
    result = invoke(
        "compare-real",
        "--plan",
        str(frozen_plan),
        "--observations",
        str(frozen_plan.with_name("observations.json")),
        "--output",
        str(frozen_plan.with_name("unauthorized.json")),
    )
    assert result.returncode == 2
    assert "--authorization" in result.stderr
