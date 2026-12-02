from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from .config import GATE_NAMES, MODES, Config, read_config, text
from .delegation import STRATEGIES, choose_strategy, handoff, read_brief
from .local_state import read_record
from .metadata import label
from .modes import _minimum
from .orca import MODEL_SELECTION, Orca, OrcaError, list_field
from .orchestration import Orchestration, worker_provenance
from .project import HarnessError
from .quota import provider_limits
from .recovery import coordinator_guard, recovery_record, require_local_owner


def add_orca_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "orca", help="opera Runs e workers autorizados no Orca"
    )
    actions = parser.add_subparsers(dest="orca_action", required=True)
    for name in ("probe", "discover", "status", "messages", "limits"):
        action = actions.add_parser(name)
        if name in {"status", "messages"}:
            action.add_argument("--run")
    run = actions.add_parser("run-create")
    run.add_argument("--objective", required=True)
    tree = actions.add_parser("worktree-create")
    tree.add_argument("--name", required=True)
    tree.add_argument("--base", required=True)
    catalog = actions.add_parser("catalog")
    catalog.add_argument("agent", choices=("codex", "claude", "opencode"))
    catalog.add_argument("--worktree")
    for name in ("plan", "delegate"):
        launch = actions.add_parser(name)
        launch.add_argument("--spec", required=True, type=Path)
        launch.add_argument("--strategy", choices=STRATEGIES, default="auto")
        launch.add_argument("--run")
        launch.add_argument("--worktree")
    for name in ("worker", "read", "send", "release"):
        worker = actions.add_parser(name)
        worker.add_argument("--dispatch", required=True)
        if name == "send":
            worker.add_argument("--subject", required=True)
            worker.add_argument("--message", required=True)
        if name == "release":
            worker.add_argument("--evidence")
            worker.add_argument("--dry-run", action="store_true")
            worker.add_argument("--review-released", action="store_true")
            worker.add_argument("--gate", choices=(*GATE_NAMES, "all"))
    for action in actions.choices.values():
        action.add_argument("--json", action="store_true")


def run_orca(
    args: argparse.Namespace,
    project: Path,
    config: Config,
    output: Callable[[object], None],
) -> int:
    from .admission import Admission, load_policy, resource_snapshot
    from .routing import Model, provider_catalog, resolve_route
    from .routing_catalog import CatalogUnavailable

    action = args.orca_action
    scope = getattr(args, "workflow_scope", None)
    run_scope = getattr(args, "orca_run_scope", None)
    workflow: dict[str, object] = {}
    if action in {"plan", "delegate"}:
        brief = read_brief(args.spec)
        effective_mode = getattr(args, "effective_mode", None) or config.mode
        if scope is not None:
            minimum = _minimum(
                {
                    "risk": brief.risk,
                    "complexity": brief.complexity,
                    "dependencies": bool(brief.depends_on),
                }
            )
            if MODES.index(effective_mode) < minimum:
                signal = " --dependencies" if brief.depends_on else ""
                raise HarnessError(
                    f"O brief exige {MODES[minimum]}. Use harness mode set auto "
                    f"--{scope.kind} {scope.name} --complexity {brief.complexity} "
                    f"--risk {brief.risk}{signal}."
                )
            workflow["workflow"] = {
                "scope": scope.metadata(),
                "effective": effective_mode,
            }
        strategy = choose_strategy(brief, args.strategy, effective_mode)
        if strategy != "external":
            output({**handoff(brief, strategy), **workflow})
            return 0
    policy = load_policy(project)
    admission = Admission(project, policy)
    if action == "limits":
        output(
            {
                "policy": asdict(policy),
                "resources": resource_snapshot(project),
                "managed_workers": admission.active_workers(),
                "outside_harness_accounted_for": False,
            }
        )
        return 0
    try:
        orca = Orca(project)
        service = Orchestration(project, orca)
        if action == "probe":
            result = orca.probe().json()
            output(result)
            return int(not result["ready"])
        if action == "discover":
            output(service.discovery())
        elif action == "run-create":
            with coordinator_guard(
                project, config.project, scope=scope, run_scope=run_scope
            ):
                output(service.create_run(text(args.objective, "objective")))
        elif action == "worktree-create":
            with coordinator_guard(
                project, config.project, scope=scope, run_scope=run_scope
            ):
                output(service.create_worktree(args.name, args.base))
        elif action == "status":
            output(service.snapshot(args.run))
        elif action == "catalog":
            tree = service.project_worktree(args.worktree)
            path = Path(tree["path"])
            if args.agent not in orca.installed_agents(f"path:{path}"):
                raise HarnessError("O agente não está instalado no host de execução.")
            output(
                {
                    "agent": args.agent,
                    "models": [
                        {"model": model.model, "efforts": sorted(model.efforts)}
                        for model in provider_catalog(path, args.agent)
                    ],
                }
            )
        elif action in {"plan", "delegate"}:
            runtime = orca.probe()
            runtime.require()
            tree = service.project_worktree(args.worktree)
            path = Path(tree["path"])
            catalogs: dict[tuple[Path, str], list[Model]] = {}

            def catalog_at(location: Path, agent: str) -> list[Model]:
                key = (location.resolve(), agent)
                if key not in catalogs:
                    if MODEL_SELECTION not in runtime.capabilities:
                        raise CatalogUnavailable(
                            "runtime Orca sem seleção explícita de modelo"
                        )
                    if args.worktree is None:
                        raise CatalogUnavailable(
                            "modelo explícito exige worktree existente no Orca"
                        )
                    models = provider_catalog(key[0], agent)
                    catalogs[key] = (
                        [Model(item.model, frozenset()) for item in models]
                        if agent == "opencode"
                        else models
                    )
                return catalogs[key]

            route = resolve_route(
                project,
                role=brief.role,
                complexity=brief.complexity,
                risk=brief.risk,
                available_agents=orca.installed_agents(f"path:{path}"),
                catalog=lambda agent: catalog_at(path, agent),
                unavailable={
                    entry["agent"]: f"backoff até {entry['retry_at']}"
                    for entry in provider_limits(project)
                    if entry["blocked"]
                },
            )
            if action == "plan":
                output(
                    {
                        **handoff(brief, "external"),
                        "execution": "orca_worker",
                        "route": asdict(route),
                        **workflow,
                    }
                )
                return 0

            def verify(
                agent: str, model: str | None, effort: str | None, location: Path
            ) -> None:
                if model is None:
                    return
                if not any(
                    item.model == model and (effort is None or effort in item.efforts)
                    for item in catalog_at(location, agent)
                ):
                    raise HarnessError(
                        "O seletor deixou de estar disponível no contexto de execução."
                    )

            with coordinator_guard(
                project, config.project, scope=scope, run_scope=run_scope
            ):
                if any(
                    entry["agent"] == route.agent and entry["blocked"]
                    for entry in provider_limits(project)
                ):
                    raise HarnessError(
                        "O provedor entrou em backoff. Consulte a política antes de delegar."
                    )
                result = service.start(
                    brief,
                    agent=route.agent,
                    model=route.model,
                    effort=route.effort,
                    run=args.run,
                    selector=args.worktree,
                    capacity=admission,
                    timeout=policy.worker_timeout_seconds,
                    max_attempts=policy.max_attempts,
                    validate_route=verify,
                    mission_scope=scope.metadata() if scope is not None else None,
                )
            output({**result, "route": asdict(route), **workflow})
            return int(result["status"] == "model_mismatch")
        elif action == "messages":
            run = service.authorized_run(args.run)
            result = orca.call(
                "orchestration",
                "inbox",
                "--run",
                run,
                "--terminal",
                f"run:{run}",
                "--limit",
                "50",
            )
            output(
                {
                    "run": run,
                    "messages": [
                        {
                            key: message.get(key)
                            for key in ("id", "type", "from", "subject")
                        }
                        for message in list_field(result, "messages")
                    ],
                }
            )
        elif action == "worker":
            entry, worker = service.scoped_worker(args.dispatch)
            output(
                {
                    "registration": entry,
                    "runtime": {
                        **service.worker_summary(worker),
                        **worker_provenance(
                            worker, entry["run"], entry, managed_run=True
                        ),
                    },
                }
            )
        elif action == "read":
            output(service.read_results(args.dispatch))
        elif action == "send":
            with coordinator_guard(
                project,
                config.project,
                scope=scope,
                run_scope=run_scope,
                reconcile=False,
            ):
                output(
                    service.send(
                        args.dispatch,
                        text(args.subject, "subject"),
                        text(args.message, "message"),
                    )
                )
        else:
            verify_receipt: Callable[[Path, str], str] | None = None
            if args.gate is not None:
                from .validation import recent_receipts

                def checked_gate(path: Path, head: str) -> str:
                    config_at_worker = read_config(path, version("engineering-harness"))
                    receipt = recent_receipts(path, config_at_worker).get(args.gate, {})
                    receipt_id = receipt.get("receipt_id")
                    if (
                        receipt.get("validity") != "current"
                        or receipt.get("status") != "passed"
                        or receipt.get("commit") != head
                        or not isinstance(receipt_id, str)
                    ):
                        raise HarnessError(
                            "O gate informado exige recibo aprovado e atual no worktree do worker."
                        )
                    return receipt_id

                verify_receipt = checked_gate
            if args.dry_run:
                try:
                    require_local_owner(read_record(project, recovery_record(scope)))
                    if run_scope is not None:
                        require_local_owner(
                            read_record(project, recovery_record(run_scope))
                        )
                except HarnessError as error:
                    output(
                        {
                            "dispatch": args.dispatch,
                            "ready": False,
                            "reason": str(error),
                        }
                    )
                    return 1
                plan = service.inspect_release(
                    args.dispatch,
                    review_released=args.review_released,
                    verify_gate=verify_receipt,
                )
                output(plan)
                return int(not plan["ready"])
            if args.evidence is None:
                raise HarnessError(
                    "Informe --evidence para liberar ou revisar o worker."
                )
            with coordinator_guard(
                project,
                config.project,
                scope=scope,
                run_scope=run_scope,
                reconcile=False,
            ):
                output(
                    service.release(
                        args.dispatch,
                        label(args.evidence, "evidence"),
                        admission,
                        review_released=args.review_released,
                        verify_gate=verify_receipt,
                    )
                )
    except OrcaError as error:
        if action in {"probe", "discover"}:
            output({"ready": False, "reason": error.code})
            return 1
        raise
    return 0
