from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from .checkpoint import (
    export_checkpoint,
    import_checkpoint,
    read_checkpoint,
    save_checkpoint,
    worktree_state,
)
from .config import Config
from .event_producers import latest_gates, record_event
from .events import read_events
from .local_state import edit_record
from .metadata import label
from .project import HarnessError, common_dir
from .quota import AGENTS, provider_limits, record_limit
from .recovery import (
    RECOVERY,
    acknowledge,
    capture_orchestration,
    current_coordinator,
    diagnose,
    require_local_owner,
)
from .routing_catalog import codex_quota


def add_continuity_parsers(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    status = commands.add_parser("status", help="mostra estado observado do projeto")
    status.add_argument("--json", action="store_true")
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


def run_continuity(
    args: argparse.Namespace,
    project: Path,
    config: Config,
    output: Callable[[object], None],
) -> int:
    if args.command in {"status", "report"}:
        from .dashboard import render_report, status_snapshot, write_notes

        snapshot = status_snapshot(
            project,
            config,
            events=read_events(project),
            checkpoint=read_checkpoint(common_dir(project), config.project),
        )
        snapshot["provider_limits"] = provider_limits(project)
        if args.command == "status":
            if args.json:
                output(snapshot)
            else:
                print(render_report(snapshot, "markdown"), end="")
        elif args.notes is not None:
            paths = write_notes(project, snapshot, args.notes)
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
            result = diagnose(project, config.project)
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
            project, config.project, args.expect_revision, args.previous_owner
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
        checkpoint = read_checkpoint(common_dir(project), config.project)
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
        checkpoint = export_checkpoint(project, config.project, args.output)
        output(
            checkpoint
            if args.output is None
            else {"output": str(args.output), "revision": checkpoint["revision"]}
        )
        return 0
    with edit_record(project, RECOVERY) as receipt:
        require_local_owner(receipt)
        if args.action == "import":
            checkpoint = import_checkpoint(
                project, config.project, args.input, args.expect_revision
            )
            status, source = "imported", "operator"
        else:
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
                quality_gates=latest_gates(project),
                orchestration=capture_orchestration(project, args.run),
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
