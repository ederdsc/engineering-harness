"""Project and host catalogues with explicit, digest-bound skill approval."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import stat
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from importlib.metadata import version
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any

from .config import load_yaml
from .files import directory_fd, read_file
from .installation import resource
from .local_state import atomic_write
from .metadata import SENSITIVE_TEXT, label
from .project import HarnessError, common_dir, project_root
from .skill_package import (
    AXES,
    COMMIT,
    DIGEST,
    MAX_DOCUMENT,
    Bundle,
    SkillMetadata,
    acquire,
    metadata,
    read_bundle,
    read_front,
    read_source_file,
    relative_path,
    resolve_source,
    source_directory,
)

PROVIDERS = ("codex", "claude", "opencode")
PROTECTED = {
    "engineering-harness",
    "security",
    "testing",
    "orchestration",
    "session-recovery",
}
SCOPES = ("global", "project")
REGISTRY = "skill-registry"
RECORD = "catalog.json"
RECORD_CAP = 512 * 1024


def _global() -> Path:
    state = _configured_dir("XDG_STATE_HOME", Path.home() / ".local/state")
    return state / "engineering-harness" / REGISTRY


def _configured_dir(variable: str, fallback: Path) -> Path:
    configured = Path(os.environ.get(variable, ""))
    return configured if configured.is_absolute() else fallback


def _location(scope: str, project: Path | None) -> Path:
    if scope == "global":
        return _global()
    if project is None:
        raise HarnessError("O escopo project exige um repositório Git.")
    return common_dir(project) / "engineering-harness" / REGISTRY


@contextmanager
def _safe_tree(path: Path, *, create: bool = False) -> Iterator[int]:
    absolute = path.absolute()
    if ".." in absolute.parts:
        raise HarnessError(
            "O caminho do registro de skills deve ser absoluto e sem '..'."
        )
    with directory_fd(
        Path(absolute.anchor), absolute.parts[1:-1], create=create
    ) as parent:
        if create:
            try:
                os.mkdir(absolute.name, 0o700, dir_fd=parent)
            except FileExistsError:
                pass
        descriptor = os.open(
            absolute.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
        )
        try:
            info = os.fstat(descriptor)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise HarnessError(
                    "O diretório do registro de skills deve ter acesso privado ao proprietário."
                )
            yield descriptor
        finally:
            os.close(descriptor)


def _empty() -> dict[str, Any]:
    return {"schema": 1, "packages": {}, "approvals": {}, "disabled": []}


def _state(path: Path) -> dict[str, Any]:
    try:
        with _safe_tree(path):
            data = read_source_file(path, PurePosixPath(RECORD), RECORD_CAP).data
    except FileNotFoundError:
        return _empty()
    try:
        state = json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        raise HarnessError("Registro local de skills contém JSON inválido.") from None
    if (
        len(data) > RECORD_CAP
        or not isinstance(state, dict)
        or state.keys() != _empty().keys()
        or type(state["schema"]) is not int
        or state["schema"] != 1
        or not isinstance(state["packages"], dict)
        or not isinstance(state["approvals"], dict)
        or any(
            not isinstance(value, str) or not DIGEST.fullmatch(value)
            for value in state["approvals"].values()
        )
        or not isinstance(state["disabled"], list)
        or any(not isinstance(item, str) for item in state["disabled"])
    ):
        raise HarnessError("Schema desconhecido no registro local de skills.")
    return state


@contextmanager
def _edit(path: Path) -> Iterator[dict[str, Any]]:
    with _safe_tree(path, create=True) as parent:
        lock = os.open(
            "catalog.lock",
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
            dir_fd=parent,
        )
        try:
            info = os.fstat(lock)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
            ):
                raise HarnessError("Arquivo de lock inválido no registro de skills.")
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = _state(path)
            original = json.dumps(state, sort_keys=True)
            yield state
            encoded = (
                json.dumps(state, sort_keys=True, ensure_ascii=True) + "\n"
            ).encode()
            if len(encoded) > RECORD_CAP:
                raise HarnessError("Registro local de skills excede o limite.")
            if json.dumps(state, sort_keys=True) != original:
                atomic_write(parent, RECORD, encoded)
        finally:
            os.close(lock)


def _digest(value: object) -> str:
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise HarnessError("SHA-256 de pacote inválido.")
    return value


def _package(root: Path, value: object) -> Path:
    return root / "packages" / _digest(value)


def _publish(root: Path, bundle: Bundle) -> None:
    target = _package(root, bundle.sha256)
    with _safe_tree(target.parent, create=True):
        if target.exists() or target.is_symlink():
            if read_bundle(target).sha256 != bundle.sha256:
                raise HarnessError(
                    "Colisão no armazenamento de skills. A revisão existente foi preservada."
                )
            return
        with TemporaryDirectory(prefix=".stage-", dir=target.parent) as temp:
            package = Path(temp) / "package"
            package.mkdir(mode=0o700)
            for name, entry in bundle.files.items():
                path = package.joinpath(*relative_path(name).parts)
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with path.open("xb") as handle:
                    handle.write(entry.data)
                    os.fchmod(handle.fileno(), 0o700 if entry.executable else 0o600)
                    handle.flush()
                    os.fsync(handle.fileno())
            package.rename(target)
        with _safe_tree(target.parent) as parent:
            os.fsync(parent)


@dataclass(frozen=True)
class Entry:
    selector: str
    scope: str
    kind: str
    source: str
    path: Path
    meta: SkillMetadata
    providers: tuple[str, ...]
    flat: bool = False
    sha256: str | None = None
    active_sha256: str | None = None
    revision: str | None = None
    status: str = "review_required"

    def bundle(self) -> Bundle:
        value = read_bundle(
            self.path, flat=self.flat, compatible=self.kind == "provider"
        )
        if self.sha256 is not None and value.sha256 != self.sha256:
            raise HarnessError("O pacote armazenado diverge do SHA-256 registrado.")
        return value

    def record(self) -> dict[str, object]:
        result = asdict(self.meta)
        return {
            **result,
            "selector": self.selector,
            "scope": self.scope,
            "origin": self.kind,
            "source": self.source,
            "providers": self.providers,
            "compatibility_status": "discovered"
            if self.kind == "provider"
            else "unverified",
            "sha256": self.sha256,
            "active_sha256": self.active_sha256,
            "revision": self.revision,
            "status": self.status,
        }


def _provider_roots(
    project: Path | None, cwd: Path | None
) -> list[tuple[str, str, Path, tuple[str, ...]]]:
    account = Path.home()
    codex = _configured_dir("CODEX_HOME", account / ".codex")
    claude = _configured_dir("CLAUDE_CONFIG_DIR", account / ".claude")
    xdg = _configured_dir("XDG_CONFIG_HOME", account / ".config")
    opencode = _configured_dir("OPENCODE_CONFIG_DIR", xdg / "opencode")
    roots = [
        ("global", "agents-user", account / ".agents/skills", ("codex", "opencode")),
        ("global", "codex-user", codex / "skills", ("codex",)),
        ("global", "codex-admin", Path("/etc/codex/skills"), ("codex",)),
        ("global", "claude-user", claude / "skills", ("claude",)),
        ("global", "opencode-user", opencode / "skills", ("opencode",)),
    ]
    compatibility = account / ".claude/skills"
    if compatibility == claude / "skills":
        roots[3] = ("global", "claude-user", compatibility, ("claude", "opencode"))
    else:
        roots.append(("global", "claude-compat", compatibility, ("opencode",)))
    if project is not None:
        start = cwd if cwd is not None and cwd.is_relative_to(project) else project
        for base in (p for p in (start, *start.parents) if p.is_relative_to(project)):
            folder = base.relative_to(project).as_posix()
            suffix = (
                ""
                if folder == "."
                else "-" + hashlib.sha256(folder.encode()).hexdigest()[:10]
            )
            roots.extend(
                ("project", source + suffix, base / relative, providers)
                for source, relative, providers in (
                    ("agents", ".agents/skills", ("codex", "opencode")),
                    ("claude", ".claude/skills", ("claude", "opencode")),
                    ("opencode", ".opencode/skills", ("opencode",)),
                )
            )
    return roots


def _documents(anchor: Path, *, allow_flat: bool) -> Iterator[tuple[Path, Path, bool]]:
    # Keep supported nested directory discovery local to the provider roots.
    absolute = anchor.absolute()
    count = 0

    def walk(parts: tuple[str, ...]) -> Iterator[tuple[Path, Path, bool]]:
        nonlocal count
        with source_directory(absolute, parts) as parent:
            count += 1
            if count > 512:
                raise HarnessError("Fonte de descoberta excede o limite de diretórios.")
            listing = sorted(os.listdir(parent))
            if parts and "SKILL.md" in listing:
                root = absolute.joinpath(*parts)
                yield root, root / "SKILL.md", False
                return
            for name in listing:
                if name.startswith(".") or name == "node_modules":
                    continue
                info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if (
                    not parts
                    and allow_flat
                    and name.endswith(".md")
                    and stat.S_ISREG(info.st_mode)
                ):
                    yield absolute / name, absolute / name, True
                elif len(parts) < 6 and stat.S_ISDIR(info.st_mode):
                    yield from walk((*parts, name))
                elif stat.S_ISLNK(info.st_mode):
                    # Surface an unreadable candidate without following the link.
                    yield (
                        absolute.joinpath(*parts, name),
                        absolute.joinpath(*parts, name, "SKILL.md"),
                        False,
                    )

    yield from walk(())


def _opaque_suffix(anchor: Path, item: Path) -> str:
    return hashlib.sha256(item.relative_to(anchor).as_posix().encode()).hexdigest()[:12]


def _native(disabled: set[str]) -> list[Entry]:
    result = []
    for folder in sorted(resource("skills").iterdir(), key=lambda item: item.name):
        if not folder.is_dir():
            continue
        meta = metadata(folder.joinpath("SKILL.md").read_bytes(), folder.name)
        selector = f"native:{meta.name}"
        result.append(
            Entry(
                selector,
                "native",
                "native",
                "engineering-harness",
                Path(str(folder)),
                meta,
                (),
                revision=version("engineering-harness"),
                status="disabled" if selector in disabled else "enabled",
            )
        )
    return result


def _provider_catalog(
    project: Path | None,
    cwd: Path | None,
    approvals: dict[str, str],
    disabled: set[str],
    diagnostics: list[dict[str, str]],
    *,
    verify: bool,
) -> list[Entry]:
    entries = []
    for scope, source, anchor, providers in _provider_roots(project, cwd):
        try:
            for location, front, flat in _documents(
                anchor, allow_flat="opencode" in providers
            ):
                selector_base = f"{scope}:{source}:{_opaque_suffix(anchor, location)}"
                try:
                    document = read_source_file(
                        front.parent, relative_path(front.name), MAX_DOCUMENT
                    )
                    meta = metadata(
                        document.data,
                        location.stem if flat else location.name,
                        compatible="opencode" in providers,
                    )
                    selector = f"{scope}:{meta.name}:{source}-{_opaque_suffix(anchor, location)}"
                    known_providers = ("opencode",) if flat else providers
                    entry = Entry(
                        selector,
                        scope,
                        "provider",
                        source,
                        location,
                        meta,
                        known_providers,
                        flat,
                    )
                    if selector in disabled:
                        entry = replace(entry, status="disabled")
                    elif saved := approvals.get(selector):
                        if verify:
                            bundle = entry.bundle()
                            actual = bundle.sha256
                            entry = replace(
                                entry,
                                meta=bundle.meta,
                                sha256=actual,
                                status="enabled" if actual == saved else "drifted",
                            )
                        else:
                            # Contextual routing verifies the chosen package against this pin.
                            entry = replace(entry, sha256=saved, status="enabled")
                    entries.append(entry)
                except (HarnessError, OSError, UnicodeError) as error:
                    detail = (
                        str(error)
                        if isinstance(error, HarnessError)
                        else "Caminho ou arquivo inseguro ou indisponível."
                    )
                    issue = {
                        "source": selector_base,
                        "code": "invalid_package",
                        "detail": detail,
                    }
                    try:
                        issue["path"] = relative_path(
                            location.relative_to(anchor).as_posix()
                        ).as_posix()
                    except HarnessError:
                        pass
                    diagnostics.append(issue)
        except FileNotFoundError:
            continue
        except (HarnessError, OSError):
            diagnostics.append({"source": f"{scope}:{source}", "code": "unsafe_source"})
    return entries


def _registered_entry(
    selector: str,
    scope: str,
    root: Path,
    entry: Any,
    disabled: set[str],
    *,
    active: bool,
) -> Entry:
    if not isinstance(entry, dict) or not isinstance(entry.get("source"), dict):
        raise HarnessError("Registro de pacote inválido.")
    recorded = entry.get("active")
    candidate = entry.get("candidate")
    if (
        not isinstance(candidate, dict)
        or recorded is not None
        and not isinstance(recorded, dict)
    ):
        raise HarnessError("Revisão de skill inválida.")
    chosen = recorded if active and recorded is not None else candidate
    digest = _digest(chosen.get("sha256"))
    recorded_digest = _digest(recorded.get("sha256")) if recorded is not None else None
    path = _package(root, digest)
    document = read_source_file(path, PurePosixPath("SKILL.md"), MAX_DOCUMENT)
    meta = metadata(document.data)
    if selector != f"{scope}:{meta.name}:managed":
        raise HarnessError("Nome do pacote diverge do registro.")
    state = "review_required"
    if selector in disabled:
        state = "disabled"
    elif digest == recorded_digest:
        state = "enabled"
    elif recorded_digest:
        state = "update_pending"
    source = label(entry["source"].get("location"), "origem", limit=2048)
    revision = chosen.get("revision")
    if revision is not None and (
        not isinstance(revision, str) or not COMMIT.fullmatch(revision)
    ):
        raise HarnessError("Revisão Git inválida no registro local de skills.")
    return Entry(
        selector,
        scope,
        "managed",
        source,
        path,
        meta,
        (),
        sha256=digest,
        active_sha256=recorded_digest,
        revision=revision,
        status=state,
    )


def _catalog(
    project: Path | None,
    cwd: Path | None = None,
    *,
    active: bool = False,
    validate: bool = False,
    verify: bool = True,
) -> tuple[list[Entry], list[dict[str, str]]]:
    stores = [
        (scope, _location(scope, project))
        for scope in SCOPES
        if scope == "global" or project is not None
    ]
    states = [(scope, root, _state(root)) for scope, root in stores]
    disabled = {item for _, _, state in states for item in state["disabled"]}
    approvals = {
        selector: digest
        for _, _, state in states
        for selector, digest in state["approvals"].items()
    }
    diagnostics: list[dict[str, str]] = []
    entries = _native(disabled) + _provider_catalog(
        project,
        cwd,
        approvals,
        disabled,
        diagnostics,
        verify=verify,
    )
    for scope, root, state in states:
        for selector, registered in state["packages"].items():
            try:
                entry = _registered_entry(
                    selector, scope, root, registered, disabled, active=active
                )
                if validate or verify and active and entry.status == "enabled":
                    entry = replace(entry, meta=entry.bundle().meta)
                if (
                    validate
                    and entry.active_sha256 is not None
                    and entry.sha256 != entry.active_sha256
                ):
                    _registered_entry(
                        selector, scope, root, registered, disabled, active=True
                    ).bundle()
                entries.append(entry)
            except (HarnessError, OSError, UnicodeError):
                diagnostics.append(
                    {"source": selector, "code": "invalid_registered_package"}
                )
    return sorted(entries, key=lambda item: item.selector), diagnostics


def _lookup(entries: list[Entry], selector: str) -> Entry:
    matches = [entry for entry in entries if entry.selector == selector]
    if not matches:
        matches = [entry for entry in entries if entry.meta.name == selector]
    if len(matches) != 1:
        raise HarnessError(
            "Skill ausente ou ambígua. Use o selector completo exibido em skills list."
        )
    return matches[0]


def _optional_project(value: Path) -> Path | None:
    try:
        return project_root(value)
    except (HarnessError, OSError):
        return None


def _policy(project: Path) -> dict[str, Any]:
    try:
        raw = load_yaml(
            read_file(project, PurePosixPath(".harness/skills.yaml"), MAX_DOCUMENT + 1)
        )
    except FileNotFoundError:
        return {}
    if (
        not isinstance(raw, dict)
        or raw.keys() - {"schema", "allow", "deny", "prefer"}
        or type(raw.get("schema")) is not int
        or raw["schema"] != 1
    ):
        raise HarnessError("Schema inválido em .harness/skills.yaml.")
    for key in ("allow", "deny"):
        if key in raw and (
            not isinstance(raw[key], list)
            or any(
                not isinstance(item, str) or not item or len(item) > 192
                for item in raw[key]
            )
        ):
            raise HarnessError(f"{key} exige uma lista de nomes ou selectors.")
    prefer = raw.get("prefer", {})
    if not isinstance(prefer, dict) or any(
        not isinstance(value, str) for value in prefer.values()
    ):
        raise HarnessError("prefer exige um mapa de nome para selector.")
    return raw


def _permitted(entry: Entry, policy: dict[str, Any]) -> bool:
    aliases = {entry.selector, entry.meta.name}
    if entry.scope != "native" and entry.meta.name in PROTECTED:
        return False
    if "allow" in policy and aliases.isdisjoint(policy["allow"]):
        return False
    return aliases.isdisjoint(policy.get("deny", []))


def _routing_priority(entry: Entry, context: dict[str, str]) -> int:
    name = entry.meta.name
    activity = context.get("activities")
    specialty = context.get("specialties")
    stack = context.get("stacks")
    risk = context.get("risks")
    complexity = context.get("complexities")
    if name == "engineering-harness":
        return 10
    if name == "testing":
        return 5
    if name == "architecture" and (
        activity == "architecture" or complexity in {"medium", "high", "critical"}
    ):
        return 8
    if name == "security" and (activity == "security" or risk in {"high", "critical"}):
        return 9
    if name == "code-review" and activity in {"review", "code-review"}:
        return 9
    if (
        name == "backend"
        and activity == "implementation"
        and specialty != "frontend"
        and stack != "typescript"
    ):
        return 5
    if (
        name == "frontend"
        and activity == "implementation"
        and (specialty == "frontend" or stack == "typescript")
    ):
        return 6
    return 7 if name in (activity, specialty) else 0


def select_skills(
    project: Path,
    *,
    activity: str,
    stack: str,
    complexity: str,
    risk: str,
    specialty: str | None = None,
    provider: str | None = None,
    limit: int = 4,
    cwd: Path | None = None,
) -> list[dict[str, object]]:
    """Return the bounded, trusted selection. Call inspect to load an instruction body."""
    if not 1 <= limit <= 16 or provider is not None and provider not in PROVIDERS:
        raise HarnessError("Limite ou provedor inválido para seleção de skills.")
    context = {
        axis: value
        for axis, value in zip(
            AXES,
            (
                activity,
                stack,
                complexity,
                risk,
                specialty,
                provider,
            ),
            strict=True,
        )
        if value is not None
    }
    policy = _policy(project)
    entries, _ = _catalog(project, cwd, active=True, verify=False)
    by_name: dict[str, list[tuple[int, Entry]]] = {}
    for entry in entries:
        if entry.status != "enabled" or not _permitted(entry, policy):
            continue
        if entry.providers and provider and provider not in entry.providers:
            continue
        criteria = {
            axis: matches for axis, matches in entry.meta.criteria.items() if matches
        }
        if any(context.get(axis) not in matches for axis, matches in criteria.items()):
            continue
        score = 7 + len(criteria) if criteria else _routing_priority(entry, context)
        preferred = (
            policy.get("prefer", {}).get(entry.meta.name)
            if entry.meta.name not in PROTECTED
            else None
        )
        if preferred is not None and preferred != entry.selector:
            continue
        if not score:
            continue
        if entry.kind != "native":
            try:
                verified = entry.bundle().meta
            except (HarnessError, OSError):
                continue
            if verified != entry.meta:
                continue
        by_name.setdefault(entry.meta.name, []).append((score, entry))
    order = {"project": 0, "global": 1, "native": 2}
    selected = []
    for candidates in by_name.values():
        precedence = min(order[entry.scope] for _, entry in candidates)
        eligible = [
            (score, entry)
            for score, entry in candidates
            if order[entry.scope] == precedence
        ]
        # An ambiguous same-scope name remains unselected until the operator chooses a selector.
        if len(eligible) == 1:
            selected.extend(eligible)
    return [
        entry.record()
        for _, entry in sorted(selected, key=lambda item: (-item[0], item[1].selector))[
            :limit
        ]
    ]


def _source_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--revision")
    parser.add_argument("--allow-network", action="store_true")
    parser.add_argument("--dry-run", action="store_true")


def add_registry_commands(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    for action in ("list", "discover", "doctor"):
        command = commands.add_parser(action)
        command.add_argument(
            "--scope", choices=(*SCOPES, "native", "all"), default="all"
        )
    details = commands.add_parser("inspect")
    details.add_argument("selector")
    display = details.add_mutually_exclusive_group()
    display.add_argument("--instructions", action="store_true")
    display.add_argument("--read", metavar="ARQUIVO")
    add = commands.add_parser("add")
    add.add_argument("source")
    add.add_argument("--scope", choices=SCOPES, default="global")
    add.add_argument("--path")
    _source_args(add)
    update = commands.add_parser("update")
    update.add_argument("selector")
    _source_args(update)
    for action in ("enable", "disable"):
        change = commands.add_parser(action)
        change.add_argument("selector")
        change.add_argument("--scope", choices=SCOPES)
        change.add_argument("--dry-run", action="store_true")
        if action == "enable":
            change.add_argument("--sha256")
    selection = commands.add_parser("select")
    selection.add_argument("--activity", default="implementation")
    selection.add_argument("--stack", required=True)
    selection.add_argument("--complexity", default="low")
    selection.add_argument("--risk", default="low")
    selection.add_argument("--specialty")
    selection.add_argument("--provider", choices=PROVIDERS)
    selection.add_argument("--limit", type=int, default=4)


def _inventory(
    entries: list[Entry],
    diagnostics: list[dict[str, str]],
    scope: str,
) -> dict[str, object]:
    visible = [item for item in entries if scope == "all" or item.scope == scope]
    counts = Counter(item.meta.name for item in visible)
    return {
        "skills": [item.record() for item in visible],
        "collisions": {
            name: [item.selector for item in visible if item.meta.name == name]
            for name, count in sorted(counts.items())
            if count > 1
        },
        "diagnostics": diagnostics
        if scope == "all"
        else [row for row in diagnostics if row["source"].startswith(f"{scope}:")],
    }


def _inspect(
    args: argparse.Namespace, entry: Entry, project: Path | None
) -> dict[str, object]:
    if args.instructions and (
        entry.status != "enabled"
        or not _permitted(entry, _policy(project) if project else {})
    ):
        raise HarnessError(
            "O carregamento exige revisão e permissão para este projeto."
        )
    bundle = entry.bundle()
    result = {
        **entry.record(),
        "sha256": bundle.sha256,
        "directory": str(entry.path.parent if entry.flat else entry.path),
        "files": bundle.manifest(),
        "dependency_files": bundle.dependency_files,
    }
    if args.instructions:
        _, contents = read_front(bundle.files["SKILL.md"].data)
        result["instructions"] = _review_text(contents)
    elif args.read is not None:
        relative = relative_path(args.read).as_posix()
        item = bundle.files.get(relative)
        if item is None or len(item.data) > MAX_DOCUMENT:
            raise HarnessError("Arquivo de revisão ausente ou acima do limite.")
        try:
            result["review_text"] = _review_text(item.data.decode("utf-8"))
        except UnicodeError:
            raise HarnessError("A revisão pelo terminal exige UTF-8.") from None
    return result


def _review_text(contents: str) -> str:
    if SENSITIVE_TEXT.search(contents):
        raise HarnessError(
            "O arquivo exige revisão local. O conteúdo pode conter credenciais."
        )
    return contents


def _stage(
    args: argparse.Namespace, project: Path | None, entry: Entry | None
) -> dict[str, object]:
    scope = args.scope if entry is None else entry.scope
    path = _location(scope, project)
    observed = None
    if entry is None:
        source = resolve_source(
            args.source, args.revision, args.path, args.allow_network
        )
    else:
        if entry.kind != "managed":
            raise HarnessError(
                "Atualize skills descobertas na origem e revise o novo SHA-256."
            )
        observed = _state(path)["packages"][entry.selector]
        saved = observed["source"]
        source = resolve_source(
            saved["location"], args.revision, saved.get("path"), args.allow_network
        )
        if source.kind != saved["kind"]:
            raise HarnessError(
                "A atualização deve preservar o tipo da origem e fixar a revisão Git."
            )
    bundle = acquire(source)
    selector = f"{scope}:{bundle.meta.name}:managed"
    if entry is not None and entry.selector != selector:
        raise HarnessError(
            "A atualização não pode trocar o nome de uma skill registrada."
        )
    if bundle.meta.name in PROTECTED:
        raise HarnessError("Esta skill é reservada pelas políticas do Harness.")
    digest = bundle.sha256
    plan: dict[str, object] = {
        "selector": selector,
        "scope": scope,
        "source": asdict(source),
        "metadata": asdict(bundle.meta),
        "sha256": digest,
        "files": bundle.manifest(),
        "dependency_files": bundle.dependency_files,
        "status": "review_required",
        "dry_run": args.dry_run,
    }
    snapshot = observed if entry is not None else _state(path)["packages"].get(selector)
    if (
        entry is None
        and snapshot is not None
        and (
            snapshot.get("candidate", {}).get("sha256") != digest
            or snapshot.get("source") != asdict(source)
        )
    ):
        raise HarnessError(
            "Colisão no registro. Use skills update ou preserve um nome diferente."
        )
    if args.dry_run:
        return plan
    with _edit(path) as state:
        current = state["packages"].get(selector)
        if current != snapshot:
            raise HarnessError(
                "Registro alterado durante a operação. Refaça a inspeção."
            )
        _publish(path, bundle)
        state["packages"][selector] = {
            "source": asdict(source),
            "candidate": {"sha256": digest, "revision": source.revision},
            "active": current.get("active") if current else None,
        }
    return plan


def _toggle(
    args: argparse.Namespace, project: Path | None, entry: Entry
) -> dict[str, object]:
    enabled = args.action == "enable"
    scope = args.scope or (
        ("project" if project is not None else "global")
        if entry.scope == "native"
        else entry.scope
    )
    if entry.scope == "project" and scope == "global":
        raise HarnessError("Skills do projeto exigem aprovação no registro do projeto.")
    path = _location(scope, project)
    digest = None
    override = (
        entry.kind == "managed" and entry.scope == "global" and scope == "project"
    )
    if (
        enabled
        and scope == "project"
        and entry.selector in _state(_global())["disabled"]
    ):
        raise HarnessError(
            "Reative a skill no registro global antes de alterar o projeto."
        )
    if enabled and entry.scope != "native":
        if entry.meta.name in PROTECTED:
            raise HarnessError("Esta skill é reservada pelas políticas do Harness.")
        if override:
            if entry.active_sha256 is None:
                raise HarnessError(
                    "Revise e ative o pacote no registro global primeiro."
                )
            digest = entry.active_sha256
            replace(entry, path=_package(_global(), digest), sha256=digest).bundle()
        else:
            digest = entry.bundle().sha256
        if args.sha256 != digest:
            raise HarnessError(
                "Revise a origem, os scripts e a licença e use enable --sha256 com o valor inspecionado."
            )
    result = {
        "selector": entry.selector,
        "scope": scope,
        "state": args.action,
        "sha256": digest,
        "dry_run": args.dry_run,
    }
    if args.dry_run:
        return result
    with _edit(path) as state:
        disabled = set(state["disabled"])
        if enabled:
            disabled.discard(entry.selector)
            if entry.kind == "managed" and not override:
                package = state["packages"].get(entry.selector)
                if not package or package["candidate"]["sha256"] != digest:
                    raise HarnessError(
                        "A revisão mudou desde a inspeção. Revise novamente."
                    )
                package["active"] = package["candidate"]
            elif entry.kind == "provider" and digest:
                state["approvals"][entry.selector] = digest
        else:
            disabled.add(entry.selector)
        state["disabled"] = sorted(disabled)
    return result


def run_registry(args: argparse.Namespace, output: Callable[[object], None]) -> int:
    project = _optional_project(args.project)
    cwd = args.project.resolve()
    if args.action == "add":
        output(_stage(args, project, None))
        return 0
    if args.action == "select":
        if project is None:
            raise HarnessError("A seleção contextual exige um repositório Git.")
        output(
            {
                "skills": select_skills(
                    project,
                    activity=args.activity,
                    stack=args.stack,
                    complexity=args.complexity,
                    risk=args.risk,
                    specialty=args.specialty,
                    provider=args.provider,
                    limit=args.limit,
                    cwd=cwd,
                )
            }
        )
        return 0
    entries, diagnostics = _catalog(
        project,
        cwd,
        active=args.action == "inspect" and args.instructions,
        validate=args.action == "doctor",
    )
    if args.action in ("list", "discover", "doctor"):
        view = _inventory(entries, diagnostics, args.scope)
        output(view)
        if args.action == "doctor":
            return int(
                bool(view["diagnostics"])
                or any(
                    entry.status == "drifted"
                    for entry in entries
                    if args.scope in ("all", entry.scope)
                )
            )
        return 0
    entry = _lookup(entries, args.selector)
    if args.action == "inspect":
        output(_inspect(args, entry, project))
    elif args.action == "update":
        output(_stage(args, project, entry))
    else:
        output(_toggle(args, project, entry))
    return 0
