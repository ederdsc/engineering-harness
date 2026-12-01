"""Opt-in smoke against a disposable, registered development repository."""

import json
import os
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest
import yaml


@pytest.mark.orca_live
def test_headless_orca_dispatch_read_and_release(
    harness_bin: str, tmp_path: Path
) -> None:
    location = os.environ.get("HARNESS_ORCA_SMOKE_PROJECT")
    model = os.environ.get("HARNESS_ORCA_SMOKE_MODEL")
    assert location and model, (
        "Defina checkout descartável registrado e seletor verificado."
    )
    project = Path(location).resolve(strict=True)
    assert project.name == "checkout" and project.parent.name.startswith(
        "harness-orca-smoke."
    )
    agent = os.environ.get("HARNESS_ORCA_SMOKE_AGENT", "codex")
    unique = f"smoke-{uuid4().hex[:10]}"

    def invoke(*args: str) -> dict:
        command = [harness_bin, "--project", str(project), "orca", *args, "--json"]
        result = subprocess.run(
            command, capture_output=True, text=True, check=False, timeout=150
        )
        assert result.returncode == 0, (args, result.stdout, result.stderr)
        return json.loads(result.stdout)

    runtime = invoke("probe")
    assert runtime["headless"] is True and runtime["ready"]
    discovery = invoke("discover")
    assert discovery["project"]["path"] == str(project)
    assert discovery["project"]["kind"] == "git" and agent in discovery["agents"]
    catalog = invoke("catalog", agent)
    assert any(row["model"] == model for row in catalog["models"])
    run = invoke("run-create", "--objective", f"Harness live smoke {unique}")["run"]
    tree = invoke("worktree-create", "--name", unique, "--base", "main")
    assert tree["path"] != str(project)
    routing = project / ".harness/routing.yaml"
    routing.parent.mkdir(exist_ok=True)
    with routing.open("x", encoding="utf-8") as stream:
        yaml.safe_dump(
            {
                "schema": 1,
                "roles": {"qa": {"primary": {"agent": agent, "model": model}}},
            },
            stream,
        )
    spec = tmp_path / "smoke.yaml"
    spec.write_text(
        yaml.safe_dump(
            {
                "id": unique,
                "objective": f"Report canary {unique}",
                "role": "qa",
                "context": "Disposable read-only integration test. Follow the Orca dispatch preamble and send worker_done with the canary. "
                "Do not delegate, change files, or contact external services.",
                "acceptance": ["Report the canary through worker_done"],
                "deliverables": ["Canary in result"],
                "evidence": [unique],
            }
        ),
        encoding="utf-8",
    )
    launched = invoke(
        "delegate",
        "--strategy",
        "external",
        "--spec",
        str(spec),
        "--run",
        run,
        "--worktree",
        f"path:{tree['path']}",
    )
    assert launched["requested"]["model"] == model
    assert launched["dispatch"] and launched["task"] and launched["workspace"]
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = invoke("status", "--run", run)
        task = next(
            (row for row in status["tasks"] if row["id"] == launched["task"]), None
        )
        if task and task["status"] == "completed":
            break
        assert not task or task["status"] not in {"failed", "blocked"}, task
        time.sleep(2)
    else:
        pytest.fail(
            f"Dispatch {launched['dispatch']} sem conclusão confirmada. Inspecione o recibo."
        )
    results = invoke("read", "--dispatch", launched["dispatch"])
    assert unique in json.dumps(results)
    reviewed = invoke(
        "release",
        "--dispatch",
        launched["dispatch"],
        "--evidence",
        f"Canário confirmado: {unique}",
    )
    assert reviewed["status"] == "released"
    assert Path(tree["path"]).is_dir()
