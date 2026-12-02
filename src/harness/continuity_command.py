from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from time import sleep
from typing import Any

from .checkpoint import (
    export_checkpoint,
    import_checkpoint,
    read_checkpoint,
    save_checkpoint,
    worktree_state,
)
from .config import Config, read_config
from .event_producers import record_event
from .events import read_events
from .local_state import edit_record, read_record
from .metadata import label
from .modes import Scope, checkpoint_decision, mode_view
from .project import HarnessError, common_dir
from .quota import AGENTS, provider_limits, record_limit
from .recovery import (
    acknowledge,
    capture_orchestration,
    current_coordinator,
    diagnose,
    recovery_record,
    require_local_owner,
)
from .routing_catalog import codex_quota
from .validation import checkpoint_gates


def add_continuity_parsers(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    status = commands.add_parser("status", help="mostra estado observado do projeto")
    status.add_argument("--json", action="store_true")
    status.add_argument("--watch", action="store_true")
    status.add_argument(
        "--interval", type=int, choices=range(1, 301), metavar="SEGUNDOS"
    )
    status.add_argument("--notes", type=Path)
    report = commands.add_parser("report", help="gera relatório ou notas Markdown")
    report.add_argument("--format", choices=("json", "markdown"), default="markdown")
    report.add_argument("--notes", type=Path)
    recover = commands.add_parser("recover", help="reconcilia Git, checkpoints e Orca")
    mode = recover.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    recover.add_argument("--expect-revision", type=int)
    recover.add_argument("--previous-owner")
    recover.add_argument("--json", action="store_true")
    quota = commands.add_parser(
        "provider-limit", help="registra ou lê o backoff do provedor"
    )
    usage = quota.add_subparsers(dest="usage_action", required=True)
    usage.add_parser("show")
    probe = usage.add_parser("probe", help="consulta o limite padrão da CLI Codex")
    probe.add_argument("--record", action="store_true")
    probe.add_argument("--task")
    probe.add_argument("--dispatch")
    notice = usage.add_parser("record")
    notice.add_argument("--agent", choices=AGENTS, required=True)
    notice.add_argument("--renews-at")
    notice.add_argument("--task")
    notice.add_argument("--dispatch")
    checkpoint = commands.add_parser(
        "checkpoint", help="salva, consulta e transfere checkpoints"
    )
    actions = checkpoint.add_subparsers(dest="action", required=True)
    actions.add_parser("show")
    save = actions.add_parser("save")
    save.add_argument("--mission", required=True)
    save.add_argument("--next", dest="next_action", required=True)
    save.add_argument("--coordinator")
    save.add_argument("--evidence", action="append", default=[])
    save.add_argument("--blocker", action="append", default=[])
    save.add_argument("--requirement", action="append", default=[])
    save.add_argument("--decision", action="append", default=[])
    save.add_argument("--run")
    save.add_argument("--expect-revision", type=int)
    export = actions.add_parser("export")
    export.add_argument("--output", type=Path)
    imported = actions.add_parser("import")
    imported.add_argument("--input", type=Path, required=True)
    imported.add_argument("--expect-revision", type=int, default=0)


def _snapshot(project: Path, config: Config, scope: Scope | None) -> dict[str, Any]:
    from .dashboard import status_snapshot

    result = status_snapshot(
        project,
        config,
        events=read_events(project),
        checkpoint=read_checkpoint(common_dir(project), config.project, scope=scope),
        scope=scope,
    )
    result["provider_limits"] = provider_limits(project)
    return result


def _milestone(snapshot: dict[str, Any]) -> tuple[object, ...]:
    orchestration = snapshot["orchestration"]
    return (
        (snapshot["checkpoint"] or {}).get("revision"),
        snapshot["mode"],
        tuple(
            event.get("id")
            for event in snapshot["events"]
            if event["kind"]
            in {
                "validation_failed",
                "validation_passed",
                "checkpoint_created",
                "worker_released",
                "task_completed",
                "recovery_completed",
            }
        ),
        tuple((row.get("id"), row.get("status")) for row in orchestration["tasks"]),
        tuple(
            (row.get("dispatchId"), row.get("status"), row.get("review_status"))
            for row in orchestration["workers"]
        ),
        tuple((row["gate"], row["status"]) for row in snapshot["quality_gates"]),
    )


def _notes_directory(path: Path, scope: Scope | None) -> Path:
    return path / f"{scope.kind}-{scope.name}" if scope else path


def _watch(
    args: argparse.Namespace, project: Path, config: Config, scope: Scope | None
) -> int:
    from .dashboard import render_report, write_notes

    previous = None
    while True:
        try:
            live = read_config(project, config.harness_version)
            snapshot = _snapshot(project, live, scope)
            milestone = _milestone(snapshot)
            if args.notes is not None and milestone != previous:
                write_notes(project, snapshot, _notes_directory(args.notes, scope))
            previous = milestone
            if args.json:
                print(
                    json.dumps(snapshot, ensure_ascii=False, allow_nan=False),
                    flush=True,
                )
            else:
                if sys.stdout.isatty():
                    print("\x1b[H\x1b[2J", end="")
                print(render_report(snapshot, "markdown"), end="", flush=True)
        except (HarnessError, OSError) as error:
            print(
                json.dumps({"schema": 1, "watch_error": str(error)}, ensure_ascii=False)
                if args.json
                else f"harness: {error}",
                flush=True,
            )
        sleep(args.interval or 5)


def run_continuity(
    args: argparse.Namespace,
    project: Path,
    config: Config,
    output: Callable[[object], None],
    *,
    scope: Scope | None = None,
) -> int:
    if args.command in {"status", "report"}:
        from .dashboard import render_report, write_notes

        if args.command == "status":
            if args.watch:
                return _watch(args, project, config, scope)
            if args.notes is not None or args.interval is not None:
                raise HarnessError("--notes e --interval exigem --watch em status.")
        snapshot = _snapshot(project, config, scope)
        if args.command == "status":
            if args.json:
                output(snapshot)
            else:
                print(render_report(snapshot, "markdown"), end="")
        elif args.notes is not None:
            paths = write_notes(project, snapshot, _notes_directory(args.notes, scope))
            output({"notes": [str(path) for path in paths]})
        else:
            print(render_report(snapshot, args.format), end="")
        return 0
    if args.command == "recover":
        if not args.apply:
            if args.previous_owner is not None or args.expect_revision is not None:
                raise HarnessError(
                    "--previous-owner e --expect-revision exigem --apply."
                )
            result = diagnose(project, config.project, scope)
            if any(item["code"] == "corrupt_checkpoint" for item in result["blockers"]):
                result["effective_workflow"] = {
                    "source": "unverified",
                    "reason": "corrupt_checkpoint",
                    "effective": None,
                }
            else:
                result["effective_workflow"] = mode_view(
                    project, config.project, config.mode, scope
                )
            output(result)
            return int(not result["resume_allowed"])
        if args.expect_revision is None or args.expect_revision < 1:
            raise HarnessError(
                "--apply exige --expect-revision com a revisão verificada no dry-run."
            )
        record_event(
            project,
            "recovery_started",
            source="operator",
            revision=args.expect_revision,
        )
        result = acknowledge(
            project,
            config.project,
            args.expect_revision,
            args.previous_owner,
            scope=scope,
        )
        result["effective_workflow"] = mode_view(
            project, config.project, config.mode, scope
        )
        record_event(
            project,
            "recovery_completed",
            source="harness",
            revision=args.expect_revision,
            status="acknowledged",
        )
        output(result)
        return 0
    if args.command == "provider-limit":
        if args.usage_action == "show":
            output({"provider_limits": provider_limits(project)})
            return 0
        source = "operator"
        if args.usage_action == "probe":
            if not args.record and (args.task or args.dispatch):
                raise HarnessError("--task e --dispatch exigem --record no probe.")
            observation = codex_quota(project)
            if not args.record or not observation["exhausted"]:
                output(observation)
                return 0
            source = "runtime"
            agent = "codex"
            renewal = observation["renews_at"]
            renews_at = renewal if isinstance(renewal, str) else None
        else:
            agent, renews_at = args.agent, args.renews_at
        notice = record_limit(
            project,
            agent,
            renews_at=renews_at,
            task=args.task,
            dispatch=args.dispatch,
            source=source,
        )
        record_event(
            project,
            "agent_blocked",
            source=source,
            agent=agent,
            task=args.task,
            dispatch=args.dispatch,
            reason="provider_limit",
            status="blocked",
        )
        output(notice)
        return 0
    if args.action == "show":
        checkpoint = read_checkpoint(common_dir(project), config.project, scope=scope)
        if checkpoint is None:
            output({"checkpoint": None})
            return 1
        current = worktree_state(project)
        output(
            {
                "checkpoint": checkpoint,
                "current": current,
                "same_git_summary": all(
                    value == checkpoint.get(key) for key, value in current.items()
                ),
            }
        )
        return 0
    if args.action == "export":
        checkpoint = export_checkpoint(
            project, config.project, args.output, scope=scope
        )
        output(
            checkpoint
            if args.output is None
            else {"output": str(args.output), "revision": checkpoint["revision"]}
        )
        return 0
    with edit_record(project, recovery_record(scope)) as receipt:
        require_local_owner(receipt)
        if args.action == "import":
            checkpoint = import_checkpoint(
                project, config.project, args.input, args.expect_revision, scope=scope
            )
            status, source = "imported", "operator"
        else:
            run = args.run
            if scope is not None and scope.kind == "mission":
                previous = (
                    read_checkpoint(common_dir(project), config.project, scope=scope)
                    or {}
                )
                saved_runtime = previous.get("orchestration")
                previous_run = (
                    saved_runtime.get("run")
                    if isinstance(saved_runtime, dict)
                    else None
                )
                if isinstance(previous_run, str):
                    if run is not None and run != previous_run:
                        raise HarnessError("A missão já está vinculada a outro Run.")
                    run = previous_run
            if scope and scope.kind == "run":
                if run is not None and run != scope.name:
                    raise HarnessError("O Run do Orca diverge do escopo do checkpoint.")
                run = scope.name
            if (
                args.run is not None
                or scope is None
                or (scope.kind == "mission" and run is not None)
            ):
                orchestration = capture_orchestration(project, run, checkpoint=True)
            elif run is not None:
                registry = read_record(project, "orca.json") or {}
                orchestration = (
                    capture_orchestration(project, run, checkpoint=True)
                    if run in registry.get("runs", {})
                    else None
                )
            else:
                orchestration = None
            checkpoint = save_checkpoint(
                project,
                config.project,
                label(args.mission, "mission"),
                label(args.next_action, "next"),
                args.coordinator or current_coordinator(),
                args.evidence,
                args.blocker,
                args.expect_revision,
                requirements=args.requirement,
                decisions=args.decision,
                quality_gates=checkpoint_gates(project, config),
                orchestration=orchestration,
                scope=scope,
                workflow=checkpoint_decision(
                    project, config.project, config.mode, scope
                ),
            )
            status, source = "saved", "harness"
    record_event(
        project,
        "checkpoint_created",
        source=source,
        revision=checkpoint["revision"],
        status=status,
    )
    output(checkpoint)
    return 0
