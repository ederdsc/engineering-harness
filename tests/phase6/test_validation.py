import json
import subprocess

import yaml


def test_gate_receipts_follow_checkout_content_and_configuration(
    harness_bin, git_project, monkeypatch
):
    monkeypatch.setenv("ORCA_CLI_COMMAND", str(git_project / "missing-orca"))

    def call(*args, code=0, project=git_project):
        result = subprocess.run(
            [harness_bin, "--project", str(project), *args],
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == code, (result.stdout, result.stderr)
        return result.stdout

    def git(*args):
        subprocess.run(
            [
                "git",
                "-C",
                str(git_project),
                "-c",
                "user.name=Audit",
                "-c",
                "user.email=audit@example.invalid",
                "-c",
                "commit.gpgSign=false",
                *args,
            ],
            check=True,
        )

    def gate(project=git_project, command=("status", "--json")):
        output = json.loads(call(*command, project=project))
        return next(item for item in output["quality_gates"] if item["gate"] == "lint")

    call("init")
    config = git_project / "harness.yaml"
    settings = yaml.safe_load(config.read_text())
    settings["gates"]["lint"] = {
        "argv": [
            "python3",
            "-c",
            "from pathlib import Path; raise SystemExit(Path('sample.txt').read_text() != 'ok')",
        ]
    }
    config.write_text(yaml.safe_dump(settings))
    sample = git_project / "sample.txt"
    sample.write_text("baseline")
    git("add", ".")
    git("commit", "-qm", "fixture")

    # Two distinct working files retain the same porcelain entry.
    sample.write_text("ok")
    run = json.loads(call("check", "lint", "--json"))
    assert run["passed"] and gate()["validity"] == "current"
    sample.write_text("invalid")
    stale = gate()
    assert stale["status"] == "stale" and stale["last_status"] == "passed"
    assert gate(command=("report", "--format", "json")) == stale
    saved = json.loads(
        call("checkpoint", "save", "--mission", "Evidence", "--next", "Review")
    )
    assert saved["quality_gates"] is None

    sibling = git_project.parent / "alternate"
    git("worktree", "add", "-q", "--detach", str(sibling))
    assert gate(project=sibling)["status"] == "unverified"
    (sibling / "sample.txt").write_text("ok")
    call("check", "lint", "--json", project=sibling)
    assert gate(project=sibling)["validity"] == "current"
    git("worktree", "remove", "--force", str(sibling))
    git("worktree", "add", "-q", "--detach", str(sibling))
    (sibling / "sample.txt").write_text("ok")
    assert gate(project=sibling)["status"] == "unverified"
    sample.write_text("ok")
    assert gate()["status"] == "passed"
    settings["gates"]["lint"]["argv"] = ["python3", "-c", "raise SystemExit(1)"]
    config.write_text(yaml.safe_dump(settings))
    assert gate()["status"] == "stale"
    call("check", "lint", "--json", code=1)
    assert gate()["status"] == "failed" and gate()["validity"] == "current"

    settings["gates"]["lint"]["argv"] = [
        "python3",
        "-c",
        "from pathlib import Path; Path('sample.txt').write_text('changed')",
    ]
    config.write_text(yaml.safe_dump(settings))
    assert json.loads(call("check", "all", "--json"))["passed"]
    assert gate()["status"] == "unverified"
    status = json.loads(call("status", "--json"))
    assert (
        next(row for row in status["quality_gates"] if row["gate"] == "all")["status"]
        == "unverified"
    )
