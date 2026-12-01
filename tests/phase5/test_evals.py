import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from importlib import import_module
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / "evals" / "scenarios"
SCENARIOS = {
    "api",
    "bug",
    "continuity",
    "defensive-security",
    "frontend",
    "full-stack",
    "parallel",
    "python-automation",
    "recovery",
    "refactoring",
    "review",
}


@pytest.fixture
def evals_modules(monkeypatch):
    # evals lives in the checkout. The installed wheel and pytest launcher live elsewhere.
    monkeypatch.syspath_prepend(str(ROOT))
    return import_module("evals.__main__"), import_module("evals.compare")


def invoke(suite, output):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "compare",
            "--suite",
            suite,
            "--output",
            output,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def write_manifest(suite, case_id):
    (suite / f"{case_id}.json").write_text(
        json.dumps({"schema": 1, "id": case_id}), encoding="utf-8"
    )


def read_report(output):
    return json.loads(output.read_text(encoding="utf-8"))


def without_timings(report):
    if isinstance(report, dict):
        return {
            key: without_timings(value)
            for key, value in report.items()
            if key != "duration_seconds"
        }
    if isinstance(report, list):
        return [without_timings(item) for item in report]
    return report


def test_compare_runs_every_scenario_with_equivalent_criteria(tmp_path):
    destination = tmp_path / "report.json"
    result = invoke(SUITE, destination)
    assert result.returncode == 0, result.stderr
    report = read_report(destination)
    assert report["schema"] == 1
    assert report["method"] == "deterministic-local-replay"
    assert report["harness_version"]
    assert report["git_version"].startswith("git version")
    assert {case["id"] for case in report["scenarios"]} == SCENARIOS
    actions = {}
    for case in report["scenarios"]:
        baseline = case["arms"]["without_harness"]
        harness = case["arms"]["with_harness"]
        assert baseline["initial_head"] == harness["initial_head"]
        assert baseline["initial_digest"] == harness["initial_digest"]
        assert baseline["budget"] == harness["budget"]
        assert harness["workflow"] == {"mode": case["harness_workflow"], "exit_code": 0}
        assert "workflow" not in baseline
        assert case["brief"] and all(case["criteria"].values())
        assert case["commands"]["acceptance"][3:5] == ["checks.py", "acceptance"]
        for arm in (baseline, harness):
            assert arm["model"]["status"] == arm["cost"]["status"] == "unavailable"
            assert arm["token_usage"]["status"] == "unavailable"
            assert arm["human_interventions"] == 0
            assert arm["duration_seconds"] >= 0
            assert arm["regressions"] == []
            assert arm["accepted"] is True
            assert arm["before"]["acceptance"]["test"]["status"] == "failed"
            assert arm["before"]["acceptance"]["exit_code"] == 1
            assert arm["before"]["regression"]["exit_code"] == 0
            assert arm["after"]["regression"]["exit_code"] == 0
            assert arm["after"]["acceptance"]["test"]["status"] == "passed"
        assert harness["before"]["acceptance"]["gate_status"] == "failed"
        assert harness["after"]["acceptance"]["gate_status"] == "passed"
        assert baseline["final_head"] == harness["final_head"]
        actions[case["id"]] = (case, harness["action"])

    _, recovered = actions["recovery"]
    assert "head_changed" in recovered["blockers"]
    assert recovered["saved_head"] != recovered["current_head"]
    assert recovered["diagnostic_exit_code"] == 1
    assert recovered["resume_allowed"] is False

    continuity, resumed = actions["continuity"]
    assert resumed["current_head"] == continuity["arms"]["with_harness"]["initial_head"]
    assert resumed["next_action"] == "Executar gate de aceite"

    parallel, integrated = actions["parallel"]
    assert len(set(integrated["worker_commits"])) == 2
    assert (
        integrated["integrated_head"]
        == parallel["arms"]["without_harness"]["final_head"]
    )
    assert all(row["accepted"] == len(SCENARIOS) for row in report["summary"].values())


def test_repeatability_apart_from_observed_durations(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    for name in ("refactoring", "continuity", "parallel", "recovery"):
        write_manifest(suite, name)
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    assert invoke(suite, first).returncode == 0
    assert invoke(suite, second).returncode == 0
    assert without_timings(read_report(first)) == without_timings(read_report(second))


@pytest.mark.parametrize(
    "invalid",
    [
        b"{}",
        b'{"schema":true,"id":"bug"}',
        b'{"schema":2,"id":"bug"}',
        b'{"schema":1,"id":"/tmp/unknown.py"}',
        b'{"schema":1,"id":"bug","id":"api"}',
        b'{"schema":1,"id":"bug","argv":["sh","-c","exit 0"]}',
        b"{" + b" " * 4096,
        b"\xff",
    ],
)
def test_rejects_invalid_manifest_before_any_execution(
    tmp_path, monkeypatch, invalid, evals_modules
):
    cli, _ = evals_modules
    suite = tmp_path / "suite"
    suite.mkdir()
    write_manifest(suite, "bug")
    (suite / "invalid.json").write_bytes(invalid)
    output = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["evals", "compare", "--suite", str(suite), "--output", str(output)],
    )
    monkeypatch.setattr(
        cli,
        "compare",
        lambda _: pytest.fail("executor launched with invalid input"),
    )
    assert cli.main() == 2
    assert not output.exists()


def test_refuses_empty_duplicate_and_linked_suite_inputs(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    output = tmp_path / "report.json"
    assert invoke(tmp_path / "missing", output).returncode == 2
    assert invoke(suite, output).returncode == 2
    write_manifest(suite, "bug")
    duplicate = suite / "duplicate.json"
    shutil.copyfile(suite / "bug.json", duplicate)
    assert invoke(suite, output).returncode == 2
    duplicate.unlink()
    duplicate.symlink_to(tmp_path / "external.json")
    assert invoke(suite, output).returncode == 2
    duplicate.unlink()
    os.mkfifo(duplicate)
    assert invoke(suite, output).returncode == 2
    assert not output.exists()


def test_refuses_existing_report_and_any_output_inside_suite(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    write_manifest(suite, "bug")
    report = tmp_path / "report.json"
    report.write_text("preserve", encoding="utf-8")
    linked = tmp_path / "linked.json"
    linked.symlink_to(report)
    assert invoke(suite, report).returncode == 2
    assert invoke(suite, linked).returncode == 2
    assert invoke(suite, suite / "report.json").returncode == 2
    assert report.read_text(encoding="utf-8") == "preserve"
    assert sorted(path.name for path in suite.iterdir()) == ["bug.json"]


def test_arm_isolation_and_child_environment(tmp_path, monkeypatch, evals_modules):
    _, compare = evals_modules
    projects = []
    homes = []
    original = compare.apply_fixture
    marker = tmp_path / "startup-ran"
    (tmp_path / "sitecustomize.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).touch()\n", encoding="utf-8"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic")
    monkeypatch.setenv("ORCA_CLI_COMMAND", str(tmp_path / "orca"))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "external-git"))

    def record(executor, project, control, case_id, case, use_harness):
        if projects:
            assert not (projects[0] / "harness.yaml").exists()
        projects.append(project)
        homes.append(executor.env["HOME"])
        assert set(executor.env).isdisjoint(
            {"PYTHONPATH", "GITHUB_TOKEN", "ORCA_CLI_COMMAND", "GIT_DIR"}
        )
        assert not (project / "canary").exists()
        (project / "canary").touch()
        return original(executor, project, control, case_id, case, use_harness)

    monkeypatch.setattr(compare, "apply_fixture", record)
    result = compare.compare(["continuity"])
    assert all(row["accepted"] == 1 for row in result["summary"].values())
    assert len(set(projects)) == len(set(homes)) == 2
    assert not any(path.exists() for path in projects)
    assert not marker.exists()
    assert not (tmp_path / "external-git").exists()


def test_reports_regression_from_same_passing_initial_verification(
    monkeypatch, evals_modules
):
    _, compare = evals_modules
    case = compare.CASES["bug"]
    monkeypatch.setitem(
        compare.CASES,
        "bug",
        replace(case, edits={"project.py": "def total(price, qty):\n    return 0\n"}),
    )
    result = compare.compare(["bug"])
    for arm in result["scenarios"][0]["arms"].values():
        assert arm["after"]["acceptance"]["status"] == "passed"
        assert arm["after"]["regression"]["status"] == "failed"
        assert arm["regressions"] == ["regression"]
        assert arm["accepted"] is False


def test_unavailable_verifier_is_visible_and_cli_fails(
    tmp_path, monkeypatch, evals_modules
):
    cli, compare = evals_modules
    original = compare.Executor.run

    def unavailable(self, cwd, *argv, **kwargs):
        if (
            "checks.py" in argv
            and "regression" in argv
            or tuple(argv[-3:]) == ("check", "unit", "--json")
        ):
            raise compare.ExecutionError("tempo de verificação esgotado")
        return original(self, cwd, *argv, **kwargs)

    suite = tmp_path / "suite"
    suite.mkdir()
    write_manifest(suite, "bug")
    output = tmp_path / "report.json"
    monkeypatch.setattr(compare.Executor, "run", unavailable)
    monkeypatch.setattr(
        sys,
        "argv",
        ["evals", "compare", "--suite", str(suite), "--output", str(output)],
    )
    assert cli.main() == 1
    result = read_report(output)
    for arm in result["scenarios"][0]["arms"].values():
        assert arm["after"]["acceptance"]["status"] == "passed"
        assert arm["after"]["regression"]["status"] == "unavailable"
        assert arm["after"]["regression"]["reason"] == "tempo de verificação esgotado"
        assert arm["regressions"] is None
        assert arm["accepted"] is None
