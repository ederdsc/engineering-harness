"""Read and fingerprint skill packages without loading or running their contents."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory, TemporaryFile
from urllib.parse import urlsplit

from .config import load_yaml
from .files import directory_fd
from .metadata import SENSITIVE_TEXT, label
from .project import HarnessError

NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
MAX_DOCUMENT = 64 * 1024
MAX_PACKAGE = 32 * 1024 * 1024
MAX_FILES = 256
AXES = ("activities", "stacks", "complexities", "risks", "specialties", "providers")
DEP_FILES = {
    "package.json",
    "pnpm-lock.yaml",
    "requirements.txt",
    "pyproject.toml",
    "uv.lock",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
}


@dataclass(frozen=True)
class SkillMetadata:
    name: str
    description: str
    version: str | None
    compatibility: str | None
    license: str | None
    dependencies: tuple[str, ...]
    criteria: dict[str, tuple[str, ...]]


def relative_path(value: str) -> PurePosixPath:
    parts = value.split("/")
    if (
        any(
            part in ("", ".", "..", ".git", ".env")
            or "\\" in part
            or any(
                ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF
                for char in part
            )
            for part in parts
        )
        or len(parts) > 16
        or len(value) > 1024
        or SENSITIVE_TEXT.search(value)
    ):
        raise HarnessError("Caminho relativo inválido no pacote de skill.")
    return PurePosixPath(value)


def _list(value: object, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    raw = label(value, field, limit=1024)
    items = tuple(part.strip().lower() for part in raw.split(",") if part.strip())
    if len(items) > 32 or any(not NAME.fullmatch(item) for item in items):
        raise HarnessError(f"{field} exige uma lista curta de identificadores.")
    return items


def read_front(data: bytes) -> tuple[dict[str, object], str]:
    if len(data) > MAX_DOCUMENT:
        raise HarnessError("SKILL.md excede o limite de leitura.")
    try:
        lines = data.decode("utf-8").splitlines(keepends=True)
    except UnicodeError as error:
        raise HarnessError("SKILL.md exige texto UTF-8.") from error
    if not lines or lines[0].strip() != "---":
        raise HarnessError("SKILL.md precisa de frontmatter delimitado.")
    for index, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            raw = load_yaml("".join(lines[1:index]).encode())
            if isinstance(raw, dict):
                return dict(raw), "".join(lines[index + 1 :])
            break
    raise HarnessError("Frontmatter de SKILL.md inválido.")


def metadata(
    data: bytes, folder: str | None = None, *, compatible: bool = False
) -> SkillMetadata:
    front, _ = read_front(data)
    # OpenCode V2 derives its ID from the path and allows a separate display name.
    name = label(
        folder if compatible and folder is not None else front.get("name"),
        "name",
        limit=64,
    )
    if not NAME.fullmatch(name) or folder is not None and name != folder:
        raise HarnessError("O nome da skill deve corresponder ao diretório de origem.")
    custom = front.get("metadata", {})
    if not isinstance(custom, dict):
        raise HarnessError("O campo metadata da skill deve ser um objeto.")
    description = front.get("description")
    if isinstance(description, str):
        description = " ".join(description.split())
    return SkillMetadata(
        name,
        label(description, "description", limit=1024),
        label(custom["version"], "version", limit=80)
        if custom.get("version") is not None
        else None,
        label(front["compatibility"], "compatibility", limit=500)
        if front.get("compatibility") is not None
        else None,
        label(front["license"], "license", limit=240)
        if front.get("license") is not None
        else None,
        _list(custom.get("harness-dependencies"), "harness-dependencies"),
        {
            axis: _list(custom.get(f"harness-{axis}"), f"harness-{axis}")
            for axis in AXES
        },
    )


@dataclass(frozen=True)
class PackageFile:
    data: bytes
    executable: bool

    def record(self, path: str) -> dict[str, str | int | bool]:
        return {
            "path": path,
            "size": len(self.data),
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "executable": self.executable,
            "script": self.executable
            or path.startswith("scripts/")
            or self.data.startswith(b"#!"),
        }


@dataclass(frozen=True)
class Bundle:
    files: dict[str, PackageFile]
    meta: SkillMetadata

    def manifest(self) -> list[dict[str, str | int | bool]]:
        return [entry.record(path) for path, entry in sorted(self.files.items())]

    @property
    def sha256(self) -> str:
        return hashlib.sha256(
            json.dumps(self.manifest(), sort_keys=True).encode()
        ).hexdigest()

    @property
    def dependency_files(self) -> list[str]:
        return sorted(
            path for path in self.files if PurePosixPath(path).name in DEP_FILES
        )


def _directory(path: Path) -> Path:
    absolute = path.expanduser().absolute()
    with source_directory(absolute):
        return absolute


@contextmanager
def source_directory(root: Path, parts: tuple[str, ...] = ()) -> Iterator[int]:
    absolute = root.absolute()
    if ".." in (*absolute.parts, *parts):
        raise HarnessError("A origem da skill deve usar um caminho absoluto sem '..'.")
    # Start from the anchor on every open to reject aliases in all ancestors.
    with directory_fd(Path(absolute.anchor), (*absolute.parts[1:], *parts)) as parent:
        yield parent


def read_source_file(root: Path, path: PurePosixPath, limit: int) -> PackageFile:
    with source_directory(root, path.parts[:-1]) as parent:
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_size > limit
            ):
                raise HarnessError(
                    "Arquivo de skill não é regular, é vinculado ou excede o limite."
                )
            data = stream.read(limit + 1)
            after = os.fstat(stream.fileno())
            if len(data) > limit or (
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
            ) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise HarnessError("Arquivo de skill mudou durante a leitura.")
            return PackageFile(data, bool(info.st_mode & 0o111))


def read_bundle(path: Path, *, flat: bool = False, compatible: bool = False) -> Bundle:
    if flat:
        folder = _directory(path.parent)
        raw = read_source_file(folder, relative_path(path.name), MAX_DOCUMENT)
        return Bundle(
            {"SKILL.md": raw}, metadata(raw.data, path.stem, compatible=compatible)
        )
    root = _directory(path)
    files: dict[str, PackageFile] = {}
    dirs = 0

    def collect(parts: tuple[str, ...], remaining: int) -> int:
        nonlocal dirs
        dirs += 1
        if dirs > MAX_FILES:
            raise HarnessError("Pacote de skill contém diretórios demais.")
        with source_directory(root, parts) as parent:
            for item in sorted(os.listdir(parent)):
                if item == ".git" and not parts:
                    continue
                local = relative_path("/".join((*parts, item)))
                info = os.stat(item, dir_fd=parent, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    remaining = collect(local.parts, remaining)
                    continue
                if len(files) >= MAX_FILES:
                    raise HarnessError("Pacote de skill contém arquivos demais.")
                cap = (
                    min(remaining, MAX_DOCUMENT)
                    if str(local) == "SKILL.md"
                    else remaining
                )
                content = read_source_file(root, local, cap)
                files[local.as_posix()] = content
                remaining -= len(content.data)
        return remaining

    collect((), MAX_PACKAGE)
    document = files.get("SKILL.md")
    if document is None:
        raise HarnessError("Pacote de skill sem SKILL.md.")
    # Content-addressed copies have a digest as the directory name.
    folder_name = None if DIGEST.fullmatch(root.name) else root.name
    return Bundle(files, metadata(document.data, folder_name, compatible=compatible))


@dataclass(frozen=True)
class Source:
    kind: str
    location: str
    path: str | None = None
    revision: str | None = None


def resolve_source(
    location: str, revision: str | None, subdir: str | None, allow_network: bool
) -> Source:
    label(location, "origem", limit=2048)
    if revision is not None and not COMMIT.fullmatch(revision):
        raise HarnessError("Origem Git exige SHA completo de um commit.")
    safe_path = relative_path(subdir).as_posix() if subdir is not None else None
    if "://" not in location:
        if subdir is not None and revision is None:
            raise HarnessError("--path exige --revision para uma origem Git.")
        path = _directory(Path(location))
        return Source(
            "git" if revision is not None else "directory",
            str(path),
            safe_path,
            revision,
        )
    try:
        url = urlsplit(location)
        valid = (
            url.scheme == "https"
            and bool(url.hostname)
            and url.username is None
            and url.password is None
            and url.port in (None, 443)
            and not url.query
            and not url.fragment
            and url.path not in ("", "/")
        )
    except ValueError:
        valid = False
    if not valid or not allow_network or revision is None:
        raise HarnessError(
            "Importação externa exige Git HTTPS, SHA completo e --allow-network."
        )
    return Source("remote", location, safe_path, revision)


def _git(path: Path, *args: str, limit: int = 0) -> bytes:
    environment = {
        "PATH": os.environ.get("PATH", os.defpath),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
    }
    command = [
        "git",
        "--literal-pathspecs",
        "--no-optional-locks",
        "-C",
        str(path),
        "-c",
        "protocol.allow=never",
        "-c",
        "protocol.https.allow=always",
        "-c",
        "http.followRedirects=false",
        "-c",
        "credential.helper=",
        "-c",
        "core.hooksPath=" + os.devnull,
        "-c",
        "core.fsmonitor=false",
        *args,
    ]
    try:
        with TemporaryFile() as output:
            result = subprocess.run(
                command,
                stdout=output,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                env=environment,
                check=False,
                timeout=45,
            )
            if result.returncode:
                raise HarnessError("O Git recusou a origem ou revisão da skill.")
            output.seek(0)
            data = output.read(limit + 1)
            if len(data) > limit:
                raise HarnessError("A leitura Git excedeu o limite do pacote de skill.")
            return data
    except (OSError, subprocess.TimeoutExpired) as error:
        raise HarnessError("O Git não conseguiu ler a origem da skill.") from error


def _git_bundle(repo: Path, source: Source) -> Bundle:
    assert source.revision is not None
    revision = source.revision
    actual = _git(
        repo,
        "rev-parse",
        "--verify",
        "--end-of-options",
        f"{revision}^{{commit}}",
        limit=128,
    )
    if actual.decode("ascii").strip() != revision:
        raise HarnessError("A origem não corresponde ao SHA declarado de um commit.")
    path = source.path or ""
    prefix = f"{path}/" if path else ""
    args = ("--", path) if path else ()
    listing = _git(
        repo, "ls-tree", "--full-tree", "-rz", revision, *args, limit=300_000
    )
    files: dict[str, PackageFile] = {}
    remaining = MAX_PACKAGE
    try:
        for row in listing.decode("utf-8").split("\0"):
            if not row:
                continue
            if len(files) >= MAX_FILES:
                raise HarnessError("Pacote de skill contém arquivos demais.")
            entry, separator, full_path = row.partition("\t")
            mode, kind, oid = entry.split()
            if (
                not separator
                or kind != "blob"
                or mode not in {"100644", "100755"}
                or not COMMIT.fullmatch(oid)
            ):
                raise HarnessError(
                    "Pacotes Git rejeitam links, submódulos e arquivos não regulares."
                )
            if prefix and not full_path.startswith(prefix):
                raise HarnessError("Entrada Git fora do diretório da skill.")
            name = relative_path(full_path.removeprefix(prefix)).as_posix()
            cap = min(remaining, MAX_DOCUMENT) if name == "SKILL.md" else remaining
            size = int(
                _git(repo, "cat-file", "-s", oid, limit=32).decode("ascii").strip()
            )
            if size > cap:
                raise HarnessError("Arquivo Git excede o limite do pacote de skill.")
            data = _git(repo, "cat-file", "blob", oid, limit=cap)
            if len(data) != size or name in files:
                raise HarnessError(
                    "Resultado Git inconsistente para o pacote de skill."
                )
            files[name] = PackageFile(data, mode == "100755")
            remaining -= size
    except HarnessError:
        raise
    except (UnicodeError, ValueError) as error:
        raise HarnessError("Inventário Git inválido para o pacote de skill.") from error
    if "SKILL.md" not in files:
        raise HarnessError("Pacote Git sem SKILL.md na revisão fixada.")
    return Bundle(
        files,
        metadata(files["SKILL.md"].data, PurePosixPath(path).name if path else None),
    )


def acquire(source: Source) -> Bundle:
    if source.kind == "directory":
        return read_bundle(Path(source.location))
    if source.kind == "git":
        root = Path(source.location)
        git_dir = _git(root, "rev-parse", "--absolute-git-dir", limit=4096)
        if Path(os.fsdecode(git_dir.rstrip(b"\n"))) != root:
            toplevel = _git(root, "rev-parse", "--show-toplevel", limit=4096)
            if Path(os.fsdecode(toplevel.rstrip(b"\n"))) != root:
                raise HarnessError("Origem Git deve indicar a raiz do repositório.")
        return _git_bundle(root, source)
    assert source.revision is not None
    with TemporaryDirectory(prefix="harness-skill-source-") as temporary:
        bare = Path(temporary)
        template = "--template="
        options = ("--object-format=sha256",) if len(source.revision) == 64 else ()
        _git(bare, "init", "-q", "--bare", template, *options)
        _git(
            bare,
            "fetch",
            "--quiet",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-auto-maintenance",
            "--depth=1",
            source.location,
            source.revision,
        )
        return _git_bundle(bare, source)
