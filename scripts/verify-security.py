"""Audit changes and exact locked project dependencies without logging secrets."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from harness.files import destination, directory_fd
from harness.project import HarnessError

GITLEAKS_VERSION = "8.30.1"
AUDIT_VERSION = "2.10.1"
LEAK_EXIT = 3


def list_source(root: Path) -> list[bytes]:
    names = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=root,
        stderr=subprocess.DEVNULL,
    )
    return sorted(set(names.split(b"\0")) - {b""})


def snapshot_source(root: Path, snapshot: Path) -> None:
    for name in list_source(root):
        path = destination(os.fsdecode(name))
        target = snapshot.joinpath(*path.parts)
        try:
            with directory_fd(root, path.parts[:-1]) as parent:
                info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                target.parent.mkdir(parents=True, exist_ok=True)
                if stat.S_ISLNK(info.st_mode):
                    target.write_bytes(
                        os.fsencode(os.readlink(path.name, dir_fd=parent))
                    )
                    continue
                if not stat.S_ISREG(info.st_mode):
                    raise OSError("non-regular source file")
                fd = os.open(
                    path.name,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=parent,
                )
                with os.fdopen(fd, "rb") as source, target.open("wb") as copy:
                    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                        raise OSError("source file changed type during inspection")
                    shutil.copyfileobj(source, copy)
        except FileNotFoundError:
            # Deleted files are represented by the history and index scans.
            continue


def scan_secrets(root: Path, evidence: Path) -> bool:
    scanner = shutil.which("gitleaks")
    if scanner is None:
        print(
            "Gitleaks obrigatório. Execute bash scripts/install-gitleaks DIRETORIO.",
            file=sys.stderr,
        )
        return False

    version = subprocess.check_output(
        [scanner, "version"], text=True, stderr=subprocess.DEVNULL
    ).strip()
    if version.removeprefix("v") != GITLEAKS_VERSION:
        print(f"A validação exige Gitleaks {GITLEAKS_VERSION}.", file=sys.stderr)
        return False

    config = evidence / "gitleaks.toml"
    config.write_text("[extend]\nuseDefault = true\n", encoding="utf-8")
    scan = [
        scanner,
        "--config",
        str(config),
        "--gitleaks-ignore-path",
        os.devnull,
        "--ignore-gitleaks-allow",
        "--redact=100",
        "--no-banner",
        "--exit-code",
        str(LEAK_EXIT),
    ]
    # Keep the current file names for findings and omit ignored build products.
    sources = evidence / "worktree"
    sources.mkdir()
    snapshot_source(root, sources)
    processes = (
        ("histórico", ["git", "--log-opts=--all HEAD", str(root)]),
        ("índice", ["git", "--staged", str(root)]),
        ("árvore", ["dir", str(sources)]),
    )
    passed = True
    for label, args in processes:
        result = subprocess.run(
            [*scan, *args],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode:
            message = (
                "segredo em potencial"
                if result.returncode == LEAK_EXIT
                else "falha ao executar scanner"
            )
            print(f"Gitleaks ({label}): {message}.", file=sys.stderr)
            passed = False
    return passed


def audit_dependencies(root: Path, evidence: Path) -> bool:
    requirements = evidence / "requirements.txt"
    exported = subprocess.run(
        [
            "uv",
            "export",
            "--locked",
            "--all-groups",
            "--no-emit-local",
            "--no-header",
            "--quiet",
            "--output-file",
            str(requirements),
        ],
        cwd=root,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if exported.returncode:
        print("Não foi possível exportar a resolução de uv.lock.", file=sys.stderr)
        return False
    audited = subprocess.run(
        [
            "uv",
            "tool",
            "run",
            "--python",
            sys.executable,
            "--from",
            f"pip-audit=={AUDIT_VERSION}",
            "pip-audit",
            "--strict",
            "--require-hashes",
            "--disable-pip",
            "--progress-spinner",
            "off",
            "--timeout",
            "10",
            "--cache-dir",
            str(evidence / "advisories"),
            "--requirement",
            str(requirements),
        ],
        cwd=root,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if audited.returncode:
        print("pip-audit reprovou ou a auditoria ficou indisponível.", file=sys.stderr)
        return False
    return True


def main() -> int:
    try:
        with TemporaryDirectory(prefix="harness-security-") as temporary:
            evidence = Path(temporary)
            root = Path.cwd()
            if not scan_secrets(root, evidence) or not audit_dependencies(
                root, evidence
            ):
                return 1
    except (OSError, HarnessError, subprocess.CalledProcessError):
        print(
            "Falha durante a leitura ou execução dos verificadores de segurança.",
            file=sys.stderr,
        )
        return 1
    print("Histórico, índice, árvore e dependências bloqueadas aprovados.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
