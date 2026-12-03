from __future__ import annotations

import fcntl
import json
import math
import os
import re
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TypedDict, cast
from uuid import uuid4

from .config import allowed_keys, load_yaml, mapping
from .files import directory_fd, read_file
from .project import HarnessError, common_dir, git, project_root

_DIRECTORY = "engineering-harness"
_REGISTRY = "admission-workers.json"
_LOCK = "admission.lock"
_BUILD_LOCK = re.compile(r"admission-build-[a-f0-9]{32}\.lock")
_OPERATION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}")
_HOST_FIELDS = {"max_host_workers", "max_concurrent_builds"}


class AdmissionDenied(HarnessError):
    """A limit, missing resource measurement or pending reservation denied admission."""


@dataclass(frozen=True)
class Policy:
    max_project_workers: int = 4
    max_project_worktrees: int = 8
    max_host_workers: int = 4
    max_concurrent_builds: int = 1
    max_attempts: int = 1
    worker_timeout_seconds: float = 60
    build_timeout_seconds: float = 300
    min_disk_free_bytes: int | None = None
    min_memory_available_bytes: int | None = None
    min_swap_free_bytes: int | None = None
    max_load_1m: float | None = None

    def __post_init__(self) -> None:
        _admission_integer("max_project_workers", self.max_project_workers, 0)
        _admission_integer("max_project_worktrees", self.max_project_worktrees, 0)
        _admission_integer("max_host_workers", self.max_host_workers, 0)
        _admission_integer("max_concurrent_builds", self.max_concurrent_builds, 0)
        _admission_integer("max_attempts", self.max_attempts, 1)
        for name in ("worker_timeout_seconds", "build_timeout_seconds"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not 0 < value <= 86400:
                raise HarnessError(f"{name} deve estar acima de zero e até 86400 s.")
        for name in _MINIMUM_METRICS:
            value = getattr(self, name)
            if value is not None:
                _admission_integer(name, value, 0)
        value = self.max_load_1m
        if value is not None and (
            type(value) not in (int, float) or not 0 <= value < math.inf
        ):
            raise HarnessError("max_load_1m deve ser um número finito não negativo.")


_MINIMUM_METRICS = {
    "min_disk_free_bytes": "disk_free_bytes",
    "min_memory_available_bytes": "memory_available_bytes",
    "min_swap_free_bytes": "swap_free_bytes",
}


class WorkerReservation(TypedDict):
    operation: str
    project_key: str
    worktree: str
    reserved_at: str
    reserving_pid: int


def _admission_integer(
    name: str, value: object, minimum: int, maximum: int | None = None
) -> None:
    if (
        type(value) is not int
        or value < minimum
        or (maximum is not None and value > maximum)
    ):
        bounds = (
            f"entre {minimum} e {maximum}" if maximum is not None else f"≥ {minimum}"
        )
        raise HarnessError(f"{name} deve ser um inteiro {bounds}.")


def _admission_xdg(variable: str, fallback: str) -> Path:
    configured = Path(os.environ.get(variable, ""))
    return configured if configured.is_absolute() else Path.home() / fallback


def _admission_policy_layer(
    policy: Policy, root: Path, path: PurePosixPath, permitted: set[str]
) -> Policy:
    try:
        raw = read_file(root, path, 64 * 1024 + 1)
    except FileNotFoundError:
        return policy
    except OSError as error:
        raise HarnessError(f"Não foi possível ler {root / path}.") from error
    try:
        contents = mapping(load_yaml(raw), "policy.yaml")
        allowed_keys(contents, permitted, "policy.yaml")
        return replace(policy, **contents)
    except HarnessError as error:
        raise HarnessError(
            f"Política de admissão inválida em {root / path}. {error}"
        ) from error


def admission_policy_root(project: Path) -> Path:
    first = git(project, "worktree", "list", "--porcelain", "-z").split("\0", 1)[0]
    prefix = "worktree "
    if not first.startswith(prefix) or not Path(first[len(prefix) :]).is_absolute():
        raise HarnessError("Git não identificou o diretório principal do projeto.")
    try:
        return Path(first[len(prefix) :]).resolve(strict=True)
    except OSError as error:
        raise HarnessError(
            "O diretório principal do projeto está indisponível."
        ) from error


def load_policy(project: Path) -> Policy:
    """Read global policy, then apply the project's settings within host limits."""
    permitted = {field.name for field in fields(Policy)}
    global_policy = _admission_policy_layer(
        Policy(),
        _admission_xdg("XDG_CONFIG_HOME", ".config").resolve(),
        PurePosixPath(_DIRECTORY, "policy.yaml"),
        permitted,
    )
    policy = _admission_policy_layer(
        global_policy,
        admission_policy_root(project),
        PurePosixPath(".harness", "policy.yaml"),
        permitted - _HOST_FIELDS,
    )
    minimums = {}
    for name in _MINIMUM_METRICS:
        host_minimum = getattr(global_policy, name)
        project_minimum = getattr(policy, name)
        if host_minimum is not None:
            minimums[name] = max(host_minimum, project_minimum or 0)
    max_load = policy.max_load_1m
    if global_policy.max_load_1m is not None:
        host_max = global_policy.max_load_1m
        max_load = host_max if max_load is None else min(host_max, max_load)
    return replace(policy, max_load_1m=max_load, **minimums)


def resource_snapshot(project: Path) -> dict[str, int | float | None]:
    """Read Debian host resources, representing unavailable values as None."""
    try:
        disk = shutil.disk_usage(project)
    except OSError:
        disk = None
    try:
        load = os.getloadavg()[0]
    except OSError:
        load = None
    try:
        lines = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeError):
        lines = []
    memory = {}
    for line in lines:
        name, _, values = line.partition(":")
        parts = values.split()
        if len(parts) == 2 and parts[1] == "kB" and parts[0].isdigit():
            memory[name] = int(parts[0]) * 1024
    return {
        "disk_total_bytes": disk.total if disk is not None else None,
        "disk_free_bytes": disk.free if disk is not None else None,
        "memory_total_bytes": memory.get("MemTotal"),
        "memory_available_bytes": memory.get("MemAvailable"),
        "swap_total_bytes": memory.get("SwapTotal"),
        "swap_free_bytes": memory.get("SwapFree"),
        "load_1m": load,
    }


def _admission_open(parent: int, name: str, flags: int) -> int:
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise HarnessError(f"Arquivo de admissão inválido: {name}.")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _admission_records(parent: int) -> list[WorkerReservation]:
    try:
        fd = _admission_open(parent, _REGISTRY, os.O_RDONLY)
    except FileNotFoundError:
        return []
    invalid = "Registro local de admissão inválido. Reconcilie antes de continuar."
    with os.fdopen(fd, encoding="utf-8") as stream:
        try:
            raw = json.load(stream)
        except (ValueError, RecursionError) as error:
            raise HarnessError(invalid) from error
    if (
        not isinstance(raw, dict)
        or type(raw.get("schema")) is not int
        or raw["schema"] != 1
        or not isinstance(raw.get("workers"), list)
    ):
        raise HarnessError(invalid)
    records: list[WorkerReservation] = []
    keys: set[tuple[str, str]] = set()
    for record in raw["workers"]:
        if (
            not isinstance(record, dict)
            or record.keys() != WorkerReservation.__required_keys__
            or not all(
                isinstance(record[key], str)
                for key in ("operation", "project_key", "worktree", "reserved_at")
            )
            or not _OPERATION.fullmatch(record["operation"])
            or not Path(record["project_key"]).is_absolute()
            or not Path(record["worktree"]).is_absolute()
            or type(record["reserving_pid"]) is not int
            or record["reserving_pid"] < 1
        ):
            raise HarnessError(invalid)
        key = (record["project_key"], record["operation"])
        if key in keys:
            raise HarnessError(invalid)
        keys.add(key)
        records.append(cast(WorkerReservation, record))
    return records


def _admission_write(parent: int, records: list[WorkerReservation]) -> None:
    scratch = f".admission-{uuid4().hex}.tmp"
    fd = _admission_open(parent, scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"schema": 1, "workers": records}, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(scratch, _REGISTRY, src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)
    finally:
        try:
            os.unlink(scratch, dir_fd=parent)
        except FileNotFoundError:
            pass


def _admission_claim_build(parent: int, limit: int) -> int:
    denied = "Limite de builds simultâneos no host atingido."
    if limit == 0:
        raise AdmissionDenied(denied)
    candidate = None
    busy = 0
    try:
        for name in os.listdir(parent):
            if not _BUILD_LOCK.fullmatch(name):
                continue
            fd = _admission_open(parent, name, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                busy += 1
                if busy >= limit:
                    raise AdmissionDenied(denied) from None
            else:
                if candidate is None:
                    candidate = fd
            finally:
                if candidate != fd:
                    os.close(fd)
        if candidate is None:
            name = f"admission-build-{uuid4().hex}.lock"
            candidate = _admission_open(
                parent, name, os.O_RDWR | os.O_CREAT | os.O_EXCL
            )
            fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        selected, candidate = candidate, None
        return selected
    finally:
        if candidate is not None:
            os.close(candidate)


class Admission:
    def __init__(self, project: Path, policy: Policy) -> None:
        self.project = project_root(project)
        self.project_key = str(common_dir(self.project))
        self.policy = policy
        self._state_root = _admission_xdg("XDG_STATE_HOME", ".local/state").resolve()

    @contextmanager
    def _admission_state(self, *, create: bool = False) -> Iterator[int]:
        if create:
            self._state_root.mkdir(parents=True, exist_ok=True)
            with directory_fd(self._state_root, ()) as root:
                try:
                    os.mkdir(_DIRECTORY, 0o700, dir_fd=root)
                except FileExistsError:
                    pass
        with directory_fd(self._state_root, (_DIRECTORY,)) as parent:
            directory = os.fstat(parent)
            if directory.st_uid != os.geteuid() or directory.st_mode & 0o022:
                raise HarnessError("Diretório de admissão com permissões inválidas.")
            yield parent

    @contextmanager
    def _admission_lock(self) -> Iterator[int]:
        try:
            with self._admission_state(create=True) as parent:
                lock = _admission_open(parent, _LOCK, os.O_RDWR | os.O_CREAT)
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    yield parent
                finally:
                    os.close(lock)
        except OSError as error:
            raise HarnessError(
                "Não foi possível acessar o estado de admissão."
            ) from error

    def check_resources(self, location: Path | None = None) -> None:
        minimums = {
            metric: getattr(self.policy, name)
            for name, metric in _MINIMUM_METRICS.items()
            if getattr(self.policy, name) is not None
        }
        max_load = self.policy.max_load_1m
        if not minimums and max_load is None:
            return
        snapshot = resource_snapshot(location or self.project)
        for metric, limit in minimums.items():
            value = snapshot.get(metric)
            if value is None or value < limit:
                raise AdmissionDenied(
                    f"Admissão bloqueada por {metric}: {value} (mínimo {limit})."
                )
        if max_load is not None:
            load = snapshot.get("load_1m")
            if load is None or load > max_load:
                raise AdmissionDenied(
                    f"Admissão bloqueada por load_1m: {load} (máximo {max_load})."
                )

    def reserve_worker(self, operation: str) -> WorkerReservation:
        """Claim capacity before attempting an external operation."""
        if not isinstance(operation, str) or not _OPERATION.fullmatch(operation):
            raise HarnessError("Operação de admissão deve ser um identificador válido.")
        with self._admission_lock() as parent:
            records = _admission_records(parent)
            project_records = [
                r for r in records if r["project_key"] == self.project_key
            ]
            if any(record["operation"] == operation for record in project_records):
                raise AdmissionDenied(
                    "Operação com reserva pendente. Reconcilie antes de repetir."
                )
            if len(project_records) >= self.policy.max_project_workers:
                raise AdmissionDenied("Limite de workers do projeto atingido.")
            if len(records) >= self.policy.max_host_workers:
                raise AdmissionDenied("Limite de workers do host atingido.")
            self.check_resources()
            if len(project_records) >= 4 or len(records) >= 4:
                snapshot = resource_snapshot(self.project)
                for metric, limit in {
                    "memory_available_bytes": 512 * 1024**2,
                    "disk_free_bytes": 512 * 1024**2,
                }.items():
                    if (snapshot.get(metric) or 0) < limit:
                        raise AdmissionDenied(
                            "Recursos insuficientes para ampliar a concorrência."
                        )
                if self.policy.min_swap_free_bytes is None and (
                    (snapshot.get("memory_available_bytes") or 0) < 1024**3
                    and (snapshot.get("swap_free_bytes") or 0) < 256 * 1024**2
                ):
                    raise AdmissionDenied(
                        "Memória e swap insuficientes para ampliar a concorrência."
                    )
            record: WorkerReservation = {
                "operation": operation,
                "project_key": self.project_key,
                "worktree": str(self.project),
                "reserved_at": datetime.now(UTC).isoformat(),
                "reserving_pid": os.getpid(),
            }
            _admission_write(parent, [*records, record])
            return record

    def settle_worker(self, operation: str) -> bool:
        """Release capacity after the caller verifies that the worker cannot be active."""
        with self._admission_lock() as parent:
            records = _admission_records(parent)
            remaining = [
                record
                for record in records
                if (record["project_key"], record["operation"])
                != (self.project_key, operation)
            ]
            if len(remaining) == len(records):
                return False
            _admission_write(parent, remaining)
            return True

    @contextmanager
    def build_slot(self) -> Iterator[int]:
        """Claim a host build slot and yield its descriptor for optional pass_fds."""
        fd = None
        try:
            with self._admission_lock() as parent:
                self.check_resources()
                fd = _admission_claim_build(parent, self.policy.max_concurrent_builds)
            yield fd
        finally:
            if fd is not None:
                os.close(fd)

    def active_workers(self, *, host: bool = False) -> list[WorkerReservation]:
        """Read an atomic snapshot of pending reservations, scoped to this project by default."""
        try:
            with self._admission_state() as parent:
                records = _admission_records(parent)
        except FileNotFoundError:
            return []
        except OSError as error:
            raise HarnessError("Não foi possível ler o estado de admissão.") from error
        return [
            record
            for record in records
            if host or record["project_key"] == self.project_key
        ]
