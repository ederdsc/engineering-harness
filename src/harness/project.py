import os
import subprocess
from pathlib import Path


class HarnessError(ValueError):
    """Error that can be reported without a traceback."""


def git(project: Path, *args: str, allow_failure: bool = False) -> str:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(project), *args],
            capture_output=True,
            check=False,
            text=True,
            timeout=15,
            env=environment,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise HarnessError("Não foi possível consultar o Git.") from error
    if result.returncode and not allow_failure:
        raise HarnessError(f"Git não pôde executar {args[0]} no diretório indicado.")
    return result.stdout.rstrip("\n") if result.returncode == 0 else ""


def project_root(path: Path) -> Path:
    return Path(git(path, "rev-parse", "--show-toplevel")).resolve(strict=True)


def common_dir(project: Path) -> Path:
    return Path(
        git(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
    ).resolve(strict=True)
