import multiprocessing
import os
import select
import subprocess
import sys
import time
from contextlib import ExitStack
from dataclasses import replace
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from multiprocessing.synchronize import Barrier
from pathlib import Path

import pytest

from harness import admission
from harness.admission import Admission, AdmissionDenied, Policy, load_policy
from harness.project import HarnessError


@pytest.fixture(autouse=True)
def admission_xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def admission_global_policy(contents: str) -> None:
    path = Path(os.environ["XDG_CONFIG_HOME"]) / "engineering-harness/policy.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)


def admission_other_project(tmp_path: Path) -> Path:
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    return other


def admission_linked_worktree(project: Path) -> Path:
    subprocess.run(
        [
            "git",
            "-C",
            str(project),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "--allow-empty",
            "-qm",
            "init",
        ],
        check=True,
    )
    linked = project.parent / "linked"
    subprocess.run(
        ["git", "-C", str(project), "worktree", "add", "--detach", str(linked)],
        check=True,
        capture_output=True,
    )
    return linked


def test_policy_layers_use_worktree_root_and_preserve_host_limits(
    git_project: Path,
) -> None:
    assert load_policy(git_project) == Policy()
    admission_global_policy(
        "max_host_workers: 5\nmax_concurrent_builds: 2\n"
        "min_disk_free_bytes: 100\nmin_memory_available_bytes: 200\n"
        "min_swap_free_bytes: 0\nmax_load_1m: 4\n"
    )
    (git_project / ".harness").mkdir()
    (git_project / ".harness/policy.yaml").write_text(
        "max_project_workers: 2\nmax_attempts: 3\nworker_timeout_seconds: 12.5\n"
        "build_timeout_seconds: 22\nmin_disk_free_bytes: null\n"
        "min_memory_available_bytes: 100\nmin_swap_free_bytes: 50\nmax_load_1m: 2.5\n"
    )
    expected = Policy(
        max_project_workers=2,
        max_host_workers=5,
        max_concurrent_builds=2,
        max_attempts=3,
        worker_timeout_seconds=12.5,
        build_timeout_seconds=22,
        min_disk_free_bytes=100,
        min_memory_available_bytes=200,
        min_swap_free_bytes=50,
        max_load_1m=2.5,
    )
    linked = admission_linked_worktree(git_project)
    (linked / ".harness").mkdir()
    (linked / ".harness/policy.yaml").write_text("max_project_workers: 3\n")
    assert load_policy(git_project / ".harness") == load_policy(linked) == expected


@pytest.mark.parametrize(
    "contents",
    [
        "max_project_workers: -1\n",
        "max_project_worktrees: -1\n",
        "max_project_workers: true\n",
        "max_host_workers: 99\n",
        "max_concurrent_builds: 99\n",
        "max_attempts: 0\n",
        "worker_timeout_seconds: .nan\n",
        "build_timeout_seconds: 0\n",
        "min_swap_free_bytes: -1\n",
        "max_load_1m: .inf\n",
        "max_attempts: 2\nmax_attempts: 3\n",
    ],
)
def test_invalid_project_policy_fails_explicitly(
    git_project: Path, contents: str
) -> None:
    (git_project / ".harness").mkdir()
    (git_project / ".harness/policy.yaml").write_text(contents)
    with pytest.raises(HarnessError, match=r"Política.*policy\.yaml"):
        load_policy(git_project)


def test_real_debian_resource_readings(git_project: Path) -> None:
    snapshot = admission.resource_snapshot(git_project)
    disk = os.statvfs(git_project)
    assert snapshot["disk_total_bytes"] == disk.f_blocks * disk.f_frsize
    assert isinstance(snapshot["disk_free_bytes"], int)
    memory = Path("/proc/meminfo").read_text().splitlines()
    total = next(line for line in memory if line.startswith("MemTotal:"))
    assert snapshot["memory_total_bytes"] == int(total.split()[1]) * 1024
    assert isinstance(snapshot["memory_available_bytes"], int)
    assert isinstance(snapshot["swap_total_bytes"], int)
    assert isinstance(snapshot["swap_free_bytes"], int)
    assert isinstance(snapshot["load_1m"], float)


@pytest.mark.parametrize(
    ("policy_key", "metric", "blocked", "boundary"),
    [
        ("min_disk_free_bytes", "disk_free_bytes", 99, 100),
        ("min_memory_available_bytes", "memory_available_bytes", 99, 100),
        ("min_swap_free_bytes", "swap_free_bytes", 99, 100),
        ("max_load_1m", "load_1m", 101, 100),
    ],
)
def test_resource_limits_fail_closed_and_allow_boundary(
    git_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy_key: str,
    metric: str,
    blocked: int,
    boundary: int,
) -> None:
    gate = Admission(git_project, replace(Policy(), **{policy_key: boundary}))
    snapshot: dict[str, int | float | None] = {metric: blocked}
    monkeypatch.setattr(admission, "resource_snapshot", lambda project: snapshot)
    for unavailable in (blocked, None):
        snapshot[metric] = unavailable
        with pytest.raises(AdmissionDenied, match=metric):
            gate.reserve_worker("one")
        with pytest.raises(AdmissionDenied, match=metric), gate.build_slot():
            pytest.fail("build admitido")
    assert gate.active_workers() == []
    snapshot[metric] = boundary
    assert gate.reserve_worker("one")["operation"] == "one"
    with gate.build_slot() as fd:
        os.fstat(fd)


def admission_racer(
    project: Path, operation: str, ready: Barrier, pipe: Connection
) -> None:
    with pipe:
        gate = Admission(project, load_policy(project))
        ready.wait(timeout=15)
        try:
            gate.reserve_worker(operation)
        except AdmissionDenied as error:
            pipe.send(str(error))
        else:
            pipe.send("reserved")


def admission_close_child(process: BaseProcess) -> None:
    if process.is_alive():
        process.kill()
    process.join(5)
    process.close()


def admission_race(projects: list[Path], *, duplicate: bool = False) -> list[str]:
    context = multiprocessing.get_context("spawn")
    ready = context.Barrier(len(projects))
    with ExitStack() as cleanup:
        children = []
        for index, project in enumerate(projects):
            receiver, sender = context.Pipe(duplex=False)
            cleanup.enter_context(receiver)
            with sender:
                process = context.Process(
                    target=admission_racer,
                    args=(
                        project,
                        "same" if duplicate else f"race-{index}",
                        ready,
                        sender,
                    ),
                )
                process.start()
            cleanup.callback(admission_close_child, process)
            children.append((process, receiver))
        results = []
        for process, receiver in children:
            process.join(20)
            assert process.exitcode == 0 and receiver.poll(1)
            results.append(receiver.recv())
        return results


def test_project_race_across_worktrees(git_project: Path) -> None:
    linked = admission_linked_worktree(git_project)
    admission_global_policy("max_host_workers: 8\n")
    alias = git_project.parent / "alias"
    alias.symlink_to(git_project, target_is_directory=True)
    results = admission_race([git_project, linked, alias, linked, git_project, alias])
    assert results.count("reserved") == 4
    assert all("projeto" in message for message in results if message != "reserved")
    original = Admission(git_project, load_policy(git_project))
    alternative = Admission(linked, load_policy(linked))
    assert original.project_key == alternative.project_key == str(git_project / ".git")
    assert original.active_workers() == alternative.active_workers()
    assert len(alternative.active_workers()) == 4


def test_host_race_and_scoped_settlement(git_project: Path, tmp_path: Path) -> None:
    other = admission_other_project(tmp_path)
    admission_global_policy("max_project_workers: 1\nmax_host_workers: 2\n")
    assert admission_race([git_project, other], duplicate=True) == [
        "reserved",
        "reserved",
    ]
    third = tmp_path / "third"
    subprocess.run(["git", "init", "-q", str(third)], check=True)
    waiting = Admission(third, load_policy(third))
    with pytest.raises(AdmissionDenied, match="host"):
        waiting.reserve_worker("new")
    original = Admission(git_project, load_policy(git_project))
    assert len(original.active_workers()) == 1
    assert len(original.active_workers(host=True)) == 2
    assert waiting.settle_worker("same") is False
    assert original.settle_worker("same") is True
    assert original.settle_worker("same") is False
    assert waiting.reserve_worker("new")["project_key"] == waiting.project_key
    assert {entry["operation"] for entry in waiting.active_workers(host=True)} == {
        "same",
        "new",
    }


def test_host_race_enforces_aggregate_capacity(
    git_project: Path, tmp_path: Path
) -> None:
    other = admission_other_project(tmp_path)
    admission_global_policy("max_host_workers: 2\n")
    results = admission_race([git_project, other] * 3)
    assert results.count("reserved") == 2
    assert all("host" in message for message in results if message != "reserved")


def test_duplicate_race_and_abrupt_exit_keep_reservations(git_project: Path) -> None:
    results = admission_race([git_project] * 3, duplicate=True)
    assert results.count("reserved") == 1
    assert all("pendente" in message for message in results if message != "reserved")
    script = """\
import os, sys
from pathlib import Path
from harness.admission import Admission, Policy
Admission(Path(sys.argv[1]), Policy()).reserve_worker('abrupt')
os._exit(91)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(git_project)], check=False, timeout=10
    )
    assert result.returncode == 91
    gate = Admission(git_project, Policy(worker_timeout_seconds=0.001))
    assert {entry["operation"] for entry in gate.active_workers()} == {"same", "abrupt"}
    interrupted = next(
        entry for entry in gate.active_workers() if entry["operation"] == "abrupt"
    )
    assert interrupted["reserving_pid"] != os.getpid()
    with pytest.raises(AdmissionDenied, match="pendente"):
        gate.reserve_worker("abrupt")
    assert gate.settle_worker("abrupt")


def test_invalid_worker_registry_fails_closed(git_project: Path) -> None:
    state = Path(os.environ["XDG_STATE_HOME"]) / "engineering-harness"
    gate = Admission(git_project, Policy())
    assert gate.active_workers() == []
    assert not state.exists()
    gate.reserve_worker("one")
    registry = state / "admission-workers.json"
    registry.write_text('{"schema": 1, "workers": [null]}')
    with pytest.raises(HarnessError, match="Registro local.*inválido"):
        gate.reserve_worker("two")
    with pytest.raises(HarnessError, match="Registro local.*inválido"):
        gate.settle_worker("one")
    assert registry.read_text() == '{"schema": 1, "workers": [null]}'


def test_failed_registry_replace_preserves_previous_reservation(
    git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = Admission(git_project, Policy())
    record = gate.reserve_worker("persisted")

    def fail_replace(*args: object, **kwargs: object) -> None:
        raise OSError("synthetic failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_replace)
        with pytest.raises(HarnessError, match="acessar o estado"):
            gate.reserve_worker("interrupted")
        assert gate.active_workers() == [record]
    assert gate.settle_worker("persisted")
    assert gate.reserve_worker("interrupted")["operation"] == "interrupted"


def test_build_limit_counts_existing_slots_after_policy_reduction(
    git_project: Path,
) -> None:
    gate = Admission(git_project, Policy(max_concurrent_builds=2))
    reduced = Admission(git_project, Policy(max_concurrent_builds=1))
    with ExitStack() as first:
        first.enter_context(gate.build_slot())
        with gate.build_slot():
            with pytest.raises(AdmissionDenied, match="builds"), gate.build_slot():
                pytest.fail("terceiro build admitido")
            first.close()
            with pytest.raises(AdmissionDenied, match="builds"), reduced.build_slot():
                pytest.fail("build admitido com o limite reduzido")
    with pytest.raises(RuntimeError, match="test"), reduced.build_slot():
        raise RuntimeError("test")
    with reduced.build_slot() as fd:
        os.fstat(fd)


@pytest.mark.parametrize("inherit", [False, True])
def test_build_slot_releases_only_after_last_process_exits(
    git_project: Path, tmp_path: Path, inherit: bool
) -> None:
    script = """\
import subprocess, sys, time
from pathlib import Path
from harness.admission import Admission, Policy
with Admission(Path(sys.argv[1]), Policy()).build_slot() as fd:
    if sys.argv[2] == 'True':
        subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], pass_fds=(fd,))
    print('ready', flush=True)
    time.sleep(30)
"""
    gate = Admission(admission_other_project(tmp_path), Policy())
    with subprocess.Popen(
        [sys.executable, "-c", script, str(git_project), str(inherit)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as owner:
        assert owner.stdin is not None and owner.stdout is not None
        try:
            assert select.select([owner.stdout], [], [], 10)[0]
            assert owner.stdout.readline() == b"ready\n"
            with pytest.raises(AdmissionDenied, match="builds"), gate.build_slot():
                pytest.fail("build admitido durante execução em outro projeto")
            owner.kill()
            assert owner.wait(timeout=10) < 0
            if inherit:
                with pytest.raises(AdmissionDenied, match="builds"), gate.build_slot():
                    pytest.fail("build admitido com processo filho em execução")
        finally:
            if owner.poll() is None:
                owner.kill()
            owner.stdin.close()
        assert select.select([owner.stdout], [], [], 10)[0]
        assert owner.stdout.read() == b""
    deadline = time.monotonic() + 5
    while True:
        try:
            with gate.build_slot() as fd:
                os.fstat(fd)
        except AdmissionDenied:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)
        else:
            break
