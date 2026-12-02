import fcntl
import os
import pty
import select
import signal
import struct
import subprocess
import termios
from copy import deepcopy
from time import monotonic
from typing import Any
from unicodedata import east_asian_width

import pytest

from harness.terminal_dashboard import operational_notes, render_operational


@pytest.fixture
def snapshot() -> dict[str, Any]:
    return {
        "project": "Contas",
        "mode": "engineering",
        "mission_activity": {
            "id": "mission-1",
            "title": "Permissões de acesso",
            "status": "active",
            "mode": "feature",
            "coordinator": {
                "name": "Coordenação API",
                "provider": "codex",
                "model": "gpt",
            },
            "current_activity": "Revisar integração com o catálogo",
            "next_action": "Validar o acesso de leitura",
        },
        "mission_tasks": [
            {
                "id": "task_hidden",
                "title": "Modelar papéis",
                "state": "completed",
                "source": "declared",
            },
            {
                "id": "task_pending",
                "title": "Validar permissões de projetos compartilhados 広域検証",
                "state": "running",
                "stage": "Integração com o catálogo",
                "owner": "API",
                "source": "declared",
            },
        ],
        "quality_gates": [
            {
                "gate": "test",
                "status": "passed",
                "validity": "current",
                "receipt": "secret receipt",
            },
            {
                "gate": "lint",
                "status": "stale",
                "validity": "stale",
                "last_status": "passed",
            },
            {"gate": "security", "status": "unobserved"},
        ],
        "resources": {"disk_free_bytes": 536870912, "memory_available_bytes": 1048576},
        "admission": {"policy": {"min_memory_available_bytes": 1048576}},
        "worktrees": [{"path": "/tmp/internal-path", "branch": "private-branch"}],
    }


def test_dashboard_previews_real_work_and_fits_orca_panes(snapshot):
    original = deepcopy(snapshot)
    narrow = render_operational(snapshot, width=36, height=9)
    wide = render_operational(snapshot, width=145, height=30)

    assert snapshot == original
    assert len(narrow.splitlines()) <= 9
    for line in narrow.splitlines():
        assert (
            sum(2 if east_asian_width(char) in ("F", "W") else 1 for char in line) <= 36
        )
    assert "Permissões de acesso" in narrow
    assert "Tarefas  1/2 concluídas" in narrow
    assert "em execução" in narrow
    assert "…" in narrow
    assert "Contas · Feature" in wide
    assert "Coordenação API · codex · gpt" in wide
    assert "Revisar integração com o catálogo" in wide
    assert "Validar permissões de projetos compartilhados 広域検証" in wide
    assert "Integração com o catálogo · API · declarada" in wide
    assert "✓ concluída · Modelar papéis" in wide
    assert "1 aprovada, 1 desatualizada, 1 sem execução" in wide
    assert "Validar o acesso de leitura" in wide
    assert "Engineering" not in wide
    for internal in (
        "_bytes",
        "task_",
        "secret receipt",
        "internal-path",
        "private-branch",
        "\x1b",
    ):
        assert internal not in wide
    assert "\x1b[1;36m" in render_operational(snapshot, width=36, height=9, color=True)


def test_ambiguous_missions_are_listed_without_reusing_a_task_or_workflow(snapshot):
    snapshot.pop("mission_activity")
    snapshot["active_missions"] = [
        {
            "id": "one",
            "title": "Auditar permissões",
            "mode": "engineering",
            "status": "active",
        },
        {
            "id": "two",
            "title": "Ajustar serialização",
            "mode": "quick",
            "status": "active",
        },
    ]

    view = render_operational(snapshot, width=85, height=25)

    assert view.startswith("Contas\n2 missões ativas")
    assert "Auditar permissões · Engineering · ativa" in view
    assert "Ajustar serialização · Quick · ativa" in view
    assert "Escolha uma missão" in view
    assert "Validar permissões de projetos" not in view


def test_runtime_tasks_count_only_reviewed_completion_and_unreleased_workers(snapshot):
    snapshot["mission_tasks"][1].update(
        runtime_task_id="task_runtime", strategy="external"
    )
    snapshot["orchestration"] = {
        "run": "run_0773324",
        "status": "live",
        "tasks": [
            {
                "id": "task_runtime",
                "title": "Etapa remota",
                "status": "completed",
                "acceptance": "required",
            },
        ],
        "workers": [
            {
                "dispatchId": "dispatch_current",
                "agent": "claude",
                "model": "sonnet",
                "status": "waiting",
            },
            {
                "dispatchId": "dispatch_closed",
                "agent": "old-agent",
                "status": "released",
            },
        ],
    }

    before = render_operational(snapshot, width=145, height=30)

    assert "Tarefas  1/2 concluídas" in before
    assert "aguarda revisão" in before
    assert "especialista Orca · runtime" in before
    assert "claude · sonnet · aguardando" in before
    assert "Etapa remota" not in before
    assert "old-agent" not in before
    assert "dispatch_" not in before

    snapshot["orchestration"]["tasks"][0]["acceptance"] = "reviewed"
    assert "Tarefas  2/2 concluídas" in render_operational(
        snapshot, width=120, height=30
    )

    snapshot["orchestration"]["status"] = "unverified"
    after = render_operational(snapshot, width=120, height=30)
    assert "Tarefas  1/2 concluídas" in after
    assert "claude · sonnet · último registro" in after


def test_activity_and_notes_publish_only_safe_operational_changes(snapshot):
    snapshot["mission_activity"]["blockers"] = ["Aguardar catálogo <img src=x>"]
    snapshot["mission_tasks"][1].update(
        owner="@API [time](https://example.invalid)\x1b[2J",
        stage="Integração token=unittest-canary",
    )
    snapshot["quality_gates"][0]["validity"] = "historical"
    snapshot["admission"]["policy"]["min_disk_free_bytes"] = 1073741824
    snapshot["checkpoint"] = {
        "mission": "Permissões de acesso",
        "saved_at": "2026-12-02T14:05:00+00:00",
        "next_action": "Validar o acesso",
        "decisions": [{"decision": "Reutilizar os papéis existentes"}],
    }
    snapshot["operational_events"] = [
        {
            "kind": "mission_task_updated",
            "source": "declared",
            "timestamp": f"2026-12-02T14:0{index}:00+00:00",
            "fields": {"title": f"Etapa {index} <img src=x>"},
        }
        for index in range(7)
    ]

    view = render_operational(snapshot, width=120, height=35)
    notes = operational_notes(snapshot)

    assert "test · sem confirmação" in view
    assert "Disco abaixo do limite · 512.0 MiB livres" in view
    assert "536870912" not in view
    assert "unittest-canary" not in view
    assert "\x1b" not in view
    events = notes["COMMUNICATION_LOG.md"][1]
    assert len(events) == 5
    assert "14:06" in events[0] and "Etapa 6 &lt;img src=x&gt; · declarado" in events[0]
    assert "Etapa 3" in events[-1]
    assert any("Checkpoint salvo" in line for line in events)
    mission = "\n".join(notes["CURRENT_MISSION.md"][1])
    assert "Aguardar catálogo &lt;img src=x&gt;" in mission
    assert r"\[time\]\(https://example.invalid\)" in mission
    assert any("14:05 UTC" in line for line in notes["CHECKPOINT.md"][1])
    assert "- Reutilizar os papéis existentes" in notes["DECISIONS.md"][1]

    snapshot["mission_activity"].update(
        blockers=[], next_action="Revisar as permissões"
    )
    snapshot["mission_tasks"][1].update(owner="Revisora", stage="Revisão")
    snapshot["quality_gates"][0]["validity"] = "current"
    updated = operational_notes(snapshot)
    current = "\n".join(updated["CURRENT_MISSION.md"][1])
    assert "Revisar as permissões" in current and "Revisão · Revisora" in current
    assert "test · aprovada" in current
    assert "Aguardar catálogo" not in current
    assert updated["CHECKPOINT.md"] == notes["CHECKPOINT.md"]


def _watch_frame(master: int, contains: str) -> str:
    deadline = monotonic() + 10
    output = b""
    while (remaining := deadline - monotonic()) > 0:
        readable, _, _ = select.select([master], [], [], remaining)
        if not readable:
            break
        output += os.read(master, 16384)
        for frame in reversed(output.decode(errors="replace").split("\x1b[H\x1b[2J")):
            if contains in frame and "Próxima  Revisar o contrato" in frame:
                return frame
    pytest.fail(f"O terminal não apresentou a próxima atualização: {output!r}")


def test_watch_rechecks_dimensions_on_a_real_resized_terminal(
    harness_bin, git_project, monkeypatch
):
    for name in (
        "ORCA_TERMINAL_HANDLE",
        "HARNESS_MISSION",
        "HARNESS_RUN",
        "COLUMNS",
        "LINES",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("HARNESS_COORDINATOR", "resize-fixture")
    monkeypatch.setenv("ORCA_CLI_COMMAND", str(git_project / "missing-orca"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(git_project / "isolated-config"))
    command = [harness_bin, "--project", str(git_project)]
    task = "Validar permissões de todos os projetos compartilhados"
    for args in (
        ["init", "--profile", "custom", "--mode", "quick"],
        [
            "mission",
            "start",
            "--title",
            "Acesso por projeto",
            "--next",
            "Revisar o contrato",
        ],
        ["mission", "task", "add", "contract", "--title", task, "--state", "running"],
    ):
        subprocess.run([*command, *args], check=True, capture_output=True)

    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 9, 36, 0, 0))
        with subprocess.Popen(
            [*command, "status", "--watch", "--interval", "1"],
            stdout=slave,
            stderr=subprocess.PIPE,
        ) as watch:
            try:
                before = _watch_frame(master, "Acesso por projeto")
                assert len(before.splitlines()) <= 9
                assert all(len(line) <= 36 for line in before.splitlines())
                assert "em execução" in before and task not in before
                fcntl.ioctl(
                    slave, termios.TIOCSWINSZ, struct.pack("HHHH", 28, 96, 0, 0)
                )
                after = _watch_frame(master, task)
                assert "Eventos recentes" in after
                assert len(after.splitlines()) > len(before.splitlines())
                assert all(len(line) <= 96 for line in after.splitlines())
                assert "bytes" not in after and "git_worktrees" not in after
            finally:
                watch.send_signal(signal.SIGINT)
                assert watch.wait(timeout=10) == 130
    finally:
        os.close(slave)
        os.close(master)
