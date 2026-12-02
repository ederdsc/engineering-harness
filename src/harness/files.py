import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from uuid import uuid4

from .project import HarnessError


@contextmanager
def directory_fd(
    root: Path, parts: tuple[str, ...], create: bool = False, *, durable: bool = False
) -> Iterator[int]:
    """Walk beneath an open root without following symlinks, including on races."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
                if durable:
                    os.fsync(fd)
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def destination(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or not path.parts
        or ".." in path.parts
        or ".git" in path.parts
    ):
        raise HarnessError(f"Destino fora do projeto ou reservado: {value}")
    return path


def existing(root: Path, path: PurePosixPath) -> bool:
    try:
        with directory_fd(root, path.parts[:-1]) as parent:
            info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise HarnessError(f"Destino não é um arquivo comum: {path}")
            return True
    except FileNotFoundError:
        return False
    except OSError as error:
        raise HarnessError(f"Diretório de destino inválido: {path}") from error


def read_file(root: Path, path: PurePosixPath, limit: int) -> bytes:
    with directory_fd(root, path.parts[:-1]) as parent:
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise HarnessError(f"Destino não é um arquivo comum: {path}")
            return stream.read(limit)


def create_file(
    root: Path, path: PurePosixPath, content: bytes, *, mode: int = 0o666
) -> bool:
    """Publish a completed file without replacing an existing entry."""
    with directory_fd(root, path.parts[:-1], create=True) as parent:
        scratch = f".harness-{uuid4().hex}.tmp"
        fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
            try:
                os.link(scratch, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            except FileExistsError:
                return False
            return True
        finally:
            os.unlink(scratch, dir_fd=parent)
