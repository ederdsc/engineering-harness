import argparse
import subprocess
import sys
from pathlib import Path

from .compare import (
    ExecutionError,
    InputError,
    check_output,
    compare,
    load_suite,
    publish,
)
from .real import configure_commands, run_real


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m evals")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser(
        "compare", help="compara cenários locais com e sem Harness"
    )
    command.add_argument("--suite", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    configure_commands(commands)
    args = parser.parse_args()
    try:
        if args.command != "compare":
            return run_real(args)
        selected = load_suite(args.suite)
        check_output(args.output, args.suite)
        report = compare(selected)
        publish(args.output, report)
    except InputError as error:
        print(f"evals: {error}", file=sys.stderr)
        return 2
    except (ExecutionError, OSError, subprocess.TimeoutExpired) as error:
        print(f"evals: {error}", file=sys.stderr)
        return 1
    return int(any(arm["inconclusive"] for arm in report["summary"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
