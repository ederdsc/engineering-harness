"""Install minimal user-level instructions without replacing native client settings."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from uuid import uuid4

import yaml

from .files import create_file, directory_fd
from .project import HarnessError
from .update import replace_file_verified

CLIENTS = ("codex", "claude", "opencode")
_ADOPTION = ("off", "preview", "auto")
_LIMIT = 1024 * 1024
_MARKER = b"<!-- engineering-harness:bootstrap:"
_BLOCK = re.compile(
    rb"^<!-- engineering-harness:bootstrap:start sha256=([0-9a-f]{64})"
    rb" clients=([a-z,]+) created=([01]) sep=([012]) -->\n"
    rb"(.*?)^<!-- engineering-harness:bootstrap:end -->\n",
    re.MULTILINE | re.DOTALL,
)
_POINTER = """## Engineering Harness

Antes da primeira edição de cada demanda de desenvolvimento, execute
`harness session discover --provider <cliente>` com seu identificador
(`codex`, `claude` ou `opencode`). Siga o campo `next` e leia o `guide`
retornado sob demanda. Preserve a autoridade de Runs e Dispatches do Orca.
Workers seguem o Dispatch existente e só operam no escopo delegado.
Consultas permanecem somente leitura. Se o Harness estiver indisponível ou
incompatível, informe o bloqueio e preserve o pin e as configurações.
""".encode()


@dataclass(frozen=True)
class Snapshot:
    data: bytes
    info: os.stat_result


@dataclass(frozen=True)
class Change:
    path: Path
    action: str
    clients: tuple[str, ...] = ()
    before: Snapshot | None = None
    after: bytes | None = None
    reason: str | None = None
    policy: dict[str, object] | None = None

    def describe(self) -> dict[str, object]:
        result: dict[str, object] = {
            "path": str(self.path),
            "action": self.action,
            "clients": self.clients,
        }
        if self.reason:
            result["reason"] = self.reason
        if self.policy is not None:
            result["policy"] = self.policy
        return result


@dataclass(frozen=True)
class ManagedBlock:
    start: int
    end: int
    clients: frozenset[str]
    created: bool
    separator: int


def _absolute(path: Path) -> Path:
    if not path.is_absolute() or ".." in path.parts or path.anchor != "/":
        raise HarnessError(f"Use um caminho absoluto sem componentes '..': {path}")
    return path


def _config_directory(variable: str, default: Path) -> Path:
    value = os.environ.get(variable)
    return _absolute(Path(value).expanduser() if value else default)


def _parts(path: Path) -> tuple[Path, PurePosixPath]:
    return Path(path.anchor), PurePosixPath(*path.parts[1:])


def _snapshot(path: Path) -> Snapshot | None:
    root, relative = _parts(path)
    try:
        with directory_fd(root, relative.parts[:-1]) as parent:
            fd = os.open(
                relative.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent,
            )
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise HarnessError("O destino precisa ser um arquivo comum.")
                data = stream.read(_LIMIT + 1)
    except FileNotFoundError:
        return None
    if len(data) > _LIMIT or b"\0" in data:
        raise HarnessError("O destino precisa ser um arquivo Markdown ou YAML legível.")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise HarnessError("O destino precisa usar UTF-8.") from None
    return Snapshot(data, info)


def _present(path: Path, *, nonempty: bool = False) -> bool:
    try:
        snapshot = _snapshot(path)
    except (HarnessError, OSError):
        # Route unsafe entries to conflict reporting without choosing a fallback.
        return True
    return bool(snapshot and (snapshot.data.strip() or not nonempty))


def _flag(name: str) -> bool:
    return os.environ.get(name, "").lower() in {"1", "true"}


def _paths() -> tuple[dict[str, Path], dict[str, tuple[Path, ...]], Path]:
    home = _absolute(Path.home())
    config = _config_directory("XDG_CONFIG_HOME", home / ".config")
    codex_home = _config_directory("CODEX_HOME", home / ".codex")
    claude_home = _config_directory("CLAUDE_CONFIG_DIR", home / ".claude")
    codex_base = codex_home / "AGENTS.md"
    override = codex_home / "AGENTS.override.md"
    claude_memory = claude_home / "CLAUDE.md"
    opencode_native = config / "opencode" / "AGENTS.md"
    opencode_fallback = home / ".claude" / "CLAUDE.md"
    fallback_enabled = not (
        _flag("OPENCODE_DISABLE_CLAUDE_CODE")
        or _flag("OPENCODE_DISABLE_CLAUDE_CODE_PROMPT")
    )
    active = {
        "codex": override if _present(override, nonempty=True) else codex_base,
        "claude": claude_memory,
        "opencode": (
            opencode_fallback
            if fallback_enabled
            and not _present(opencode_native)
            and _present(opencode_fallback)
            else opencode_native
        ),
    }
    candidates = {
        "codex": (override, codex_base),
        "claude": (claude_memory,),
        "opencode": (opencode_native, opencode_fallback),
    }
    return active, candidates, config / "engineering-harness" / "session.yaml"


def _managed(data: bytes) -> ManagedBlock | None:
    marker_count = data.count(_MARKER)
    if not marker_count:
        return None
    match = _BLOCK.search(data)
    if marker_count != 2 or match is None:
        raise HarnessError("Há marcadores gerenciados incompletos ou duplicados.")
    if hashlib.sha256(match[5]).hexdigest().encode() != match[1]:
        raise HarnessError("O bloco gerenciado foi editado. Confira o conteúdo local.")
    clients = frozenset(match[2].decode().split(","))
    if not clients.issubset(CLIENTS) or len(clients) != len(match[2].split(b",")):
        raise HarnessError("O bloco gerenciado contém clientes inválidos.")
    separator = int(match[4])
    start = match.start() - separator
    if start < 0 or data[start : match.start()] != b"\n" * separator:
        raise HarnessError("O espaçamento gerenciado foi alterado.")
    return ManagedBlock(start, match.end(), clients, match[3] == b"1", separator)


def _render(clients: frozenset[str], created: bool, separator: int) -> bytes:
    checksum = hashlib.sha256(_POINTER).hexdigest()
    owners = ",".join(sorted(clients))
    header = (
        f"<!-- engineering-harness:bootstrap:start sha256={checksum}"
        f" clients={owners} created={int(created)} sep={separator} -->\n"
    ).encode()
    return (
        b"\n" * separator
        + header
        + _POINTER
        + b"<!-- engineering-harness:bootstrap:end -->\n"
    )


def _plan_file(path: Path, clients: frozenset[str], operation: str) -> Change:
    owners = tuple(sorted(clients))
    try:
        snapshot = _snapshot(path)
        data = snapshot.data if snapshot else b""
        block = _managed(data)
    except (HarnessError, OSError) as error:
        return Change(path, "conflict", owners, reason=str(error))
    if block is None:
        if operation != "install":
            return Change(path, "unmanaged" if snapshot else "absent", owners)
        separator = 0 if not data or data.endswith(b"\n\n") else 1
        if separator and not data.endswith(b"\n"):
            separator = 2
        return Change(
            path,
            "append" if snapshot else "create",
            owners,
            snapshot,
            data + _render(clients, snapshot is None, separator),
        )

    current = block.clients & clients
    if operation == "status":
        if clients - current:
            return Change(path, "inherited", owners)
        expected = _render(block.clients, block.created, block.separator)
        action = (
            "installed" if data[block.start : block.end] == expected else "outdated"
        )
        return Change(path, action, owners)
    if operation == "uninstall" and not current:
        return Change(path, "unmanaged", owners)
    remaining = (
        block.clients - clients if operation == "uninstall" else block.clients | clients
    )
    before = data[: block.start]
    after = data[block.end :]
    if remaining:
        original_block = data[block.start : block.end]
        rendered = _render(remaining, block.created, block.separator)
        if operation == "uninstall":
            # Targeted removal retains the exact text used by clients still configured.
            old = ",".join(sorted(block.clients)).encode()
            new = ",".join(sorted(remaining)).encode()
            rendered = original_block.replace(b" clients=" + old, b" clients=" + new, 1)
        updated = before + rendered + after
        if updated == data:
            return Change(path, "unchanged", owners)
        return Change(path, "update", owners, snapshot, updated)
    updated = before + after
    action = "delete" if block.created and not updated else "remove"
    return Change(
        path, action, owners, snapshot, None if action == "delete" else updated
    )


def _same(actual: os.stat_result, expected: os.stat_result) -> bool:
    return (
        os.path.samestat(actual, expected)
        and actual.st_mode == expected.st_mode
        and actual.st_size == expected.st_size
        and actual.st_mtime_ns == expected.st_mtime_ns
    )


def _remove_verified(
    path: Path, root: Path, relative: PurePosixPath, parent: int, expected: Snapshot
) -> None:
    """Displace a managed-only file before deleting it so an editor's data survives."""
    scratch = f".harness-bootstrap-{uuid4().hex}"
    os.mkdir(scratch, mode=0o700, dir_fd=parent)
    keep_scratch = False
    try:
        with directory_fd(root, (*relative.parts[:-1], scratch)) as staging:
            os.rename(
                relative.name, relative.name, src_dir_fd=parent, dst_dir_fd=staging
            )
            keep_scratch = True
            staged = path.parent / scratch / path.name
            try:
                displaced = _snapshot(staged)
                valid = (
                    displaced is not None
                    and _same(displaced.info, expected.info)
                    and displaced.data == expected.data
                )
            except (HarnessError, OSError):
                valid = False
            if not valid:
                os.link(
                    relative.name,
                    relative.name,
                    src_dir_fd=staging,
                    dst_dir_fd=parent,
                    follow_symlinks=False,
                )
            os.unlink(relative.name, dir_fd=staging)
            keep_scratch = False
            os.fsync(parent)
            os.fsync(staging)
            if not valid:
                raise HarnessError("Edição concorrente preservada. Gere um novo plano.")
    except (HarnessError, OSError) as error:
        if keep_scratch:
            raise HarnessError(
                f"Conflito durante a remoção. Os dados preservados estão em {path.parent / scratch}."
            ) from error
        raise
    finally:
        if not keep_scratch:
            os.rmdir(scratch, dir_fd=parent)
            os.fsync(parent)


def _apply(change: Change) -> None:
    if change.action not in {"create", "append", "update", "remove", "delete"}:
        return
    path = change.path
    root, relative = _parts(path)
    with directory_fd(root, relative.parts[:-1], create=True, durable=True) as parent:
        fcntl.flock(parent, fcntl.LOCK_EX)
        current = _snapshot(path)
        if change.before is None:
            if (
                current is not None
                or change.after is None
                or not create_file(root, relative, change.after, mode=0o600)
            ):
                raise HarnessError(f"O destino mudou. Gere um novo plano: {path}")
            os.fsync(parent)
            return
        if (
            current is None
            or not _same(current.info, change.before.info)
            or current.data != change.before.data
        ):
            raise HarnessError(f"O destino mudou. Gere um novo plano: {path}")
        if change.after is None:
            _remove_verified(path, root, relative, parent, current)
            return
        replace_file_verified(
            path.parent,
            parent,
            current.data,
            change.after,
            current.info,
            target=path.name,
        )


def _plan_policy(path: Path, args: argparse.Namespace) -> Change:
    try:
        existing = _snapshot(path)
        if not any(
            (
                args.allow_root,
                args.adoption,
                args.allow_write,
                args.include,
                args.exclude,
            )
        ):
            return Change(path, "preserved" if existing else "absent")
        try:
            roots = sorted(
                {
                    str(_absolute(root.expanduser()).resolve())
                    for root in args.allow_root
                }
            )
        except RuntimeError:
            raise HarnessError(
                "Não foi possível resolver os diretórios autorizados."
            ) from None
        if not roots or "/" in roots:
            raise HarnessError(
                "Informe diretórios de projetos explícitos com --allow-root."
            )
        adoption = args.adoption or "preview"
        if adoption == "auto" and not args.allow_write:
            raise HarnessError("A adoção automática exige --allow-write.")
        if args.allow_write and adoption != "auto":
            raise HarnessError("--allow-write exige --adoption auto.")
        includes = sorted(set(args.include))
        excludes = sorted(set(args.exclude))
        if any(len(items) > 128 for items in (roots, includes, excludes)):
            raise HarnessError("Use até 128 entradas por lista da política do host.")
        for pattern in (*includes, *excludes):
            parts = PurePosixPath(pattern)
            if not parts.parts or parts.is_absolute() or ".." in parts.parts:
                raise HarnessError("Use padrões relativos aos diretórios autorizados.")
        policy: dict[str, object] = {
            "schema": 1,
            "roots": roots,
            "include": includes,
            "exclude": excludes,
            "adoption": adoption,
            "allow_write": args.allow_write,
            "conflicts": "review",
        }
        content = yaml.safe_dump(policy, sort_keys=False).encode()
        if len(content) > 65_536:
            raise HarnessError("A política do host ultrapassa 64 KiB.")
        if existing is not None:
            if existing.data == content:
                return Change(path, "unchanged", policy=policy)
            raise HarnessError("A política do host já existe. Edite-a explicitamente.")
        return Change(path, "create", after=content, policy=policy)
    except (HarnessError, OSError) as error:
        return Change(path, "conflict", reason=str(error))


def _client_version(client: str) -> dict[str, str | None]:
    binary = shutil.which(client)
    if not binary and client == "opencode":
        candidate = Path.home() / ".opencode" / "bin" / client
        if candidate.is_file() and os.access(candidate, os.X_OK):
            binary = str(candidate)
    version = None
    if binary:
        try:
            process = subprocess.run(
                (binary, "--version"), capture_output=True, timeout=2, check=False
            )
            if process.returncode == 0:
                match = re.search(
                    rb"(?<![\w.])\d+\.\d+\.\d+(?:[-+][\w.-]+)?",
                    process.stdout[:4096],
                )
                if match is not None:
                    version = match[0].decode("ascii")
        except (OSError, subprocess.TimeoutExpired):
            pass
    return {"binary": binary, "version": version}


def add_bootstrap_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "bootstrap", help="configura a descoberta nativa nos clientes deste host"
    )
    parser.add_argument("--client", choices=CLIENTS, action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--interactive", action="store_true")
    operation.add_argument("--uninstall", action="store_true")
    parser.add_argument("--allow-root", type=Path, action="append", default=[])
    parser.add_argument("--include", action="append", default=[])
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--adoption", choices=_ADOPTION)
    parser.add_argument("--allow-write", action="store_true")
    status = parser.add_subparsers(dest="bootstrap_action")
    inspect = status.add_parser("status", help="inspeciona a integração sem gravar")
    inspect.add_argument(
        "--client", choices=CLIENTS, action="append", default=argparse.SUPPRESS
    )
    inspect.add_argument("--json", action="store_true", default=argparse.SUPPRESS)


def _question(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        raise HarnessError(
            "Use um terminal interativo ou informe opções explícitas."
        ) from None


def _interactive(args: argparse.Namespace) -> None:
    if args.allow_root or args.adoption or args.allow_write:
        return
    while root := _question("Diretório autorizado (Enter conclui): "):
        args.allow_root.append(Path(root))
    if args.allow_root:
        args.adoption = (
            _question("Adoção off, preview ou auto [preview]: ") or "preview"
        )
        if args.adoption not in _ADOPTION:
            raise HarnessError("Escolha off, preview ou auto.")
        if args.adoption == "auto":
            args.allow_write = (
                _question("Autoriza escrita para adoção? [s/N]: ").lower() == "s"
            )


def run_bootstrap(args: argparse.Namespace) -> int:
    status = args.bootstrap_action == "status"
    if (status or args.uninstall) and any(
        (
            args.interactive,
            args.allow_root,
            args.include,
            args.exclude,
            args.adoption,
            args.allow_write,
        )
    ):
        raise HarnessError(
            "Opções de instalação e política não se aplicam a esta operação."
        )
    if args.interactive and not args.dry_run:
        _interactive(args)

    operation = "status" if status else "uninstall" if args.uninstall else "install"
    selected = sorted(set(args.client) or set(CLIENTS))
    active, candidates, policy_path = _paths()
    targets: dict[Path, set[str]] = {}
    for client in selected:
        paths = candidates[client] if args.uninstall else (active[client],)
        for path in paths:
            targets.setdefault(path, set()).add(client)
    if status:
        changes = [
            _plan_file(active[client], frozenset({client}), operation)
            for client in selected
        ]
    else:
        changes = [
            _plan_file(path, frozenset(clients), operation)
            for path, clients in targets.items()
        ]
    changes.append(_plan_policy(policy_path, args))
    conflict = any(change.action == "conflict" for change in changes)
    result = {
        "operation": operation,
        "dry_run": args.dry_run or status,
        "clients": {
            client: {"instructions": str(active[client]), **_client_version(client)}
            for client in selected
        },
        "actions": [change.describe() for change in changes],
    }
    if conflict or args.dry_run or status or args.interactive:
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    if conflict:
        return 2
    if args.dry_run or status:
        return 0
    if args.interactive and _question("Aplicar o plano? [s/N]: ").lower() != "s":
        return 0
    try:
        for change in changes:
            _apply(change)
    except OSError as error:
        raise HarnessError(
            f"Falha ao aplicar a configuração do host: {error}"
        ) from None
    if not args.interactive:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
