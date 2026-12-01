import json
import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest
import yaml


def invoke(project: Path, executable: str, gate: str) -> tuple[int, dict]:
    result = subprocess.run(
        [executable, "--project", str(project), "check", gate, "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, json.loads(result.stdout)


def configure(project: Path, gates: dict) -> None:
    (project / "harness.yaml").write_text(
        yaml.safe_dump(
            {
                "schema": 1,
                "harness_version": version("engineering-harness"),
                "project": "tests",
                "profile": "custom",
                "mode": "quick",
                "gates": gates,
            }
        )
    )


def command(code: str, **settings: object) -> dict:
    return {"argv": [sys.executable, "-c", code], **settings}


@pytest.mark.parametrize(
    ("gate", "status"),
    [
        (command("raise SystemExit(4)"), "failed"),
        ({"argv": ["harness-tool-not-present"]}, "tool_missing"),
        (command("import time; time.sleep(5)", timeout=0.05), "timed_out"),
        (command("pass", cwd="absent"), "directory_missing"),
    ],
)
def test_error_codes_and_evidence(
    harness_bin: str, git_project: Path, gate: dict, status: str
) -> None:
    configure(git_project, {"lint": gate})
    code, data = invoke(git_project, harness_bin, "all")
    assert code == 1 and not data["passed"]
    assert data["gates"][0]["status"] == status


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        ("", 1),
        ("<testsuite/>", 1),
        ("<testsuite><testcase><skipped/></testcase></testsuite>", 1),
        ("<testsuite><testcase><failure/></testcase></testsuite>", 1),
        ("<testsuites><testsuite><testcase/></testsuite></testsuites>", 0),
    ],
)
def test_required_junit_demands_executed_passing_tests(
    harness_bin: str, git_project: Path, report: str, expected: int
) -> None:
    argv = [
        sys.executable,
        "-c",
        "from pathlib import Path; import sys; Path(sys.argv[1]).write_text(sys.argv[2])",
        "{report}",
        report,
    ]
    configure(git_project, {"unit": {"argv": argv, "evidence": "junit"}})
    assert invoke(git_project, harness_bin, "unit")[0] == expected


def test_integration_e2e_and_security_execute_configured_commands(
    harness_bin: str, git_project: Path
) -> None:
    report = command(
        "from pathlib import Path; import sys; "
        "Path(sys.argv[1]).write_text('<testsuite><testcase/></testsuite>')",
        evidence="junit",
    )
    report["argv"].append("{report}")
    configure(
        git_project,
        {
            "integration": report,
            "e2e": report,
            "security": command("open('audit-ran', 'w').close()"),
        },
    )
    code, payload = invoke(git_project, harness_bin, "all")
    assert code == 0
    assert {
        item["gate"] for item in payload["gates"] if item["status"] == "passed"
    } == {
        "integration",
        "e2e",
        "security",
    }
    assert (git_project / "audit-ran").is_file()


def test_all_excludes_setup_dev_and_environment_secrets(
    harness_bin: str, git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HARNESS_DEMO_SECRET", "fake-value")
    configure(
        git_project,
        {
            "setup": command("open('setup-ran', 'w').close()"),
            "dev": command("open('dev-ran', 'w').close()"),
            "lint": command(
                "import os; assert 'HARNESS_DEMO_SECRET' not in os.environ"
            ),
            "security": None,
        },
    )
    code, data = invoke(git_project, harness_bin, "all")
    assert code == 0 and data["passed"]
    statuses = {item["gate"]: item["status"] for item in data["gates"]}
    assert statuses["security"] == "not_applicable"
    assert statuses["integration"] == "not_configured"
    assert invoke(git_project, harness_bin, "security")[0] == 1
    assert {item["gate"] for item in data["gates"]} == {
        "lint",
        "typecheck",
        "unit",
        "integration",
        "e2e",
        "security",
        "build",
    }
    assert all(item["duration_seconds"] >= 0 for item in data["gates"])
    assert (
        not (git_project / "setup-ran").exists()
        and not (git_project / "dev-ran").exists()
    )
    assert (
        invoke(git_project, harness_bin, "setup")[0]
        == invoke(git_project, harness_bin, "dev")[0]
        == 0
    )
    assert (git_project / "setup-ran").exists() and (git_project / "dev-ran").exists()


def test_escape_and_empty_config_are_errors(
    harness_bin: str, git_project: Path
) -> None:
    configure(git_project, {})
    assert invoke(git_project, harness_bin, "all")[0] == 2
    (git_project / "inside").symlink_to(git_project.parent, target_is_directory=True)
    configure(git_project, {"lint": command("pass", cwd="inside")})
    assert invoke(git_project, harness_bin, "all")[0] == 2


def test_invalid_timeout_gets_structured_configuration_error(
    harness_bin: str, git_project: Path
) -> None:
    configure(git_project, {"lint": command("pass", timeout=300)})
    path = git_project / "harness.yaml"
    path.write_text(path.read_text().replace("300", "9" * 4500))
    code, result = invoke(git_project, harness_bin, "all")
    assert code == 2 and result["passed"] is False and result["error"]


def test_malformed_optional_report_does_not_hide_required_result(
    harness_bin: str, git_project: Path
) -> None:
    optional = command(
        "from pathlib import Path; import sys; "
        'Path(sys.argv[1]).write_text(\'<?xml version="1.0" encoding="unknown"?><testsuite/>\')',
        evidence="junit",
        required=False,
    )
    optional["argv"].append("{report}")
    configure(git_project, {"unit": optional, "build": command("pass")})
    code, result = invoke(git_project, harness_bin, "all")
    assert code == 0
    gates = {item["gate"]: item["status"] for item in result["gates"]}
    assert gates["unit"] == "test_evidence_missing" and gates["build"] == "passed"


def test_cwd_is_revalidated_after_previous_gate(
    harness_bin: str, git_project: Path
) -> None:
    (git_project / "inside").mkdir()
    configure(
        git_project,
        {
            "lint": command(
                "from pathlib import Path; p=Path('inside'); p.rmdir(); p.symlink_to('..', target_is_directory=True)"
            ),
            "typecheck": command("open('unexpected-write', 'w').close()", cwd="inside"),
        },
    )
    assert invoke(git_project, harness_bin, "all")[0] == 2
    assert not (git_project.parent / "unexpected-write").exists()
    assert "HARNESS_DEMO_SECRET" not in os.environ
