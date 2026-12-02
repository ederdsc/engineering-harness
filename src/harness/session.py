"""Read-only session discovery and policy-bound adoption for development demands."""

from __future__ import annotations

import argparse
import fnmatch
import os
from pathlib import Path, PurePosixPath
from typing import Any

from .adoption import add_guided_arguments, guided_init
from .checkpoint import read_checkpoint, save_checkpoint
from .config import CONFIG_NAME, MODES, PROFILES, Config, load_yaml, read_config
from .files import existing, read_file
from .installation import resource
from .local_state import edit_record, read_record
from .metadata import label
from .missions import (
    active_missions,
    edit_mission,
    edit_task,
    handoff_mission,
    selected_activity,
    start_mission,
)
from .modes import (
    CHOICES,
    LEVELS,
    SIGNALS,
    Scope,
    _minimum,
    checkpoint_decision,
    mode_view,
    set_mode,
)
from .orca import Orca, OrcaError
from .project import HarnessError, common_dir, git, project_root
from .recovery import current_coordinator, recovery_record

PROVIDERS = ("codex", "claude", "opencode")
POLICY = PurePosixPath("engineering-harness/session.yaml")
CONFIG = PurePosixPath(CONFIG_NAME)
PROTECTED = {
    ".git",
    ".venv",
    "node_modules",
    "vendor",
    "dependencies",
    "third_party",
    "third-party",
    "production",
    "prod",
    "producao",
    "produção",
    "dist",
    "site-packages",
}


def host_policy() -> dict[str, Any]:
    where = Path(
        os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    ).absolute()
    try:
        value = load_yaml(read_file(where, POLICY, 65_537))
    except FileNotFoundError:
        return {
            "roots": [],
            "include": [],
            "exclude": [],
            "adoption": "disabled",
            "allow_write": False,
        }
    keys = {
        "schema",
        "roots",
        "include",
        "exclude",
        "adoption",
        "allow_write",
        "conflicts",
    }
    if (
        not isinstance(value, dict)
        or value.keys() - keys
        or type(value.get("schema")) is not int
        or value["schema"] != 1
    ):
        raise HarnessError("Política de sessão inválida.")
    for name in ("roots", "include", "exclude"):
        items = value.setdefault(name, [])
        if (
            not isinstance(items, list)
            or len(items) > 128
            or any(
                not isinstance(item, str) or not item or "\0" in item for item in items
            )
        ):
            raise HarnessError(f"Lista inválida na política de sessão: {name}.")
    if any(
        not Path(item).is_absolute() or Path(item).resolve() == Path("/")
        for item in value["roots"]
    ):
        raise HarnessError("Autorize diretórios absolutos específicos para o Harness.")
    if any(
        PurePosixPath(item).is_absolute() or ".." in PurePosixPath(item).parts
        for name in ("include", "exclude")
        for item in value[name]
    ):
        raise HarnessError("Filtros da política devem ser relativos às raízes.")
    if value.setdefault("adoption", "disabled") not in (
        "disabled",
        "preview",
        "auto",
        "off",
    ):
        raise HarnessError("Adoção deve ser disabled, preview ou auto.")
    if (
        type(value.setdefault("allow_write", False)) is not bool
        or value.setdefault("conflicts", "review") != "review"
    ):
        raise HarnessError(
            "A política exige permissão booleana e revisão dos conflitos."
        )
    return value


def eligibility(project: Path, policy: dict[str, Any]) -> tuple[bool, bool, str]:
    if PROTECTED.intersection(part.casefold() for part in project.parts):
        return False, False, "protected_directory"
    included = policy["include"]
    matching = [
        (root, project.relative_to(root).as_posix())
        for name in policy["roots"]
        if project.is_relative_to(root := Path(name).resolve())
    ]
    if not matching:
        return False, False, "outside_authorized_roots"
    if any(
        fnmatch.fnmatchcase(rel, glob) or fnmatch.fnmatchcase(project.name, glob)
        for _, rel in matching
        for glob in policy["exclude"]
    ):
        return False, False, "excluded_by_policy"
    eligible = not included or any(
        fnmatch.fnmatchcase(rel, glob) for _, rel in matching for glob in included
    )
    if not eligible:
        return False, False, "not_in_project_filter"
    # An arbitrary clone under a container needs an affirmative project match before adoption.
    writes = bool(policy["allow_write"]) and (
        bool(included)
        or any(root == project for root, _ in matching)
        or not bool(git(project, "remote"))
    )
    return True, writes, "authorized" if writes else "adoption_writes_not_authorized"


def authority(project: Path, dispatch: str | None = None) -> dict[str, object]:
    terminal = os.environ.get("ORCA_TERMINAL_HANDLE")
    registry = read_record(project, "orca.json") or {}
    operations = registry.get("operations", {})
    if not isinstance(operations, dict):
        raise HarnessError("Os registros locais do Orca precisam de reconciliação.")
    own_path = str(project)
    for operation in operations.values():
        if not isinstance(operation, dict):
            continue
        workspace = operation.get("workspace")
        on_workspace = (
            isinstance(workspace, str) and workspace.split("::", 1)[-1] == own_path
        )
        matches = (
            (terminal and operation.get("terminal") == terminal)
            or on_workspace
            and operation.get("status") not in {"released", "rejected"}
        )
        if matches:
            if dispatch and operation.get("dispatch") != dispatch:
                return {
                    "role": "unverified_worker",
                    "source": "worker_identity_unverified",
                }
            return {
                "role": "worker",
                "source": "local_dispatch",
                "dispatch": operation.get("dispatch"),
                "task": operation.get("task"),
                "run": operation.get("run"),
                "write": operation.get("write", []),
                "scope": operation.get("mission_scope"),
            }
    if dispatch or terminal:
        try:
            orca = Orca(project, timeout=3)
            observed = [orca.worker(dispatch)] if dispatch else orca.workers()
        except OrcaError:
            if dispatch:
                return {"role": "unverified_worker", "source": "runtime_unavailable"}
            observed = []
        matched = next(
            (row for row in observed if terminal and row.get("terminal") == terminal),
            None,
        )
        if matched:
            worker_id = matched.get("dispatchId")
            if not matched.get("runId") and not dispatch and isinstance(worker_id, str):
                try:
                    matched = orca.worker(worker_id)
                except OrcaError:
                    return {
                        "role": "unverified_worker",
                        "source": "runtime_unavailable",
                    }
            workspace = matched.get("workspace")
            if (
                matched.get("terminal") != terminal
                or matched.get("dispatchId") != worker_id
                or not isinstance(workspace, str)
                or workspace.split("::", 1)[-1] != own_path
            ):
                return {
                    "role": "unverified_worker",
                    "source": "worker_scope_unverified",
                }
            return {
                "role": "worker",
                "source": "runtime",
                "dispatch": matched.get("dispatchId"),
                "task": matched.get("taskId"),
                "run": matched.get("runId"),
                "write": None,
            }
        if dispatch:
            return {"role": "unverified_worker", "source": "worker_identity_unverified"}
    return {
        "role": "coordinator",
        "source": "local_session",
        "id": current_coordinator(),
    }


def _inspect_pin(project: Path, pin: str) -> tuple[str | None, Config | None, str]:
    try:
        if not existing(project, CONFIG):
            return None, None, "unconfigured"
        data = load_yaml(read_file(project, CONFIG, 65_537))
        requested = data.get("harness_version") if isinstance(data, dict) else None
        if not isinstance(requested, str):
            return None, None, "invalid"
        requested = label(requested, "versão", limit=40)
        if requested != pin:
            return requested, None, "pin_mismatch"
        return requested, read_config(project, pin), "configured"
    except (HarnessError, OSError):
        return None, None, "invalid"


def discover(
    directory: Path, pin: str, provider: str | None, dispatch: str | None
) -> dict[str, Any]:
    try:
        project = project_root(directory)
    except (HarnessError, OSError):
        return {
            "status": "no_git_project",
            "available_version": pin,
            "next": "continue",
        }
    policy = host_policy()
    permitted, writes, reason = eligibility(project, policy)
    requested, config, status = (
        _inspect_pin(project, pin) if permitted else (None, None, "excluded")
    )
    role = authority(project, dispatch) if permitted else {"role": "outside_policy"}
    rows = active_missions(project, config) if config else []
    if role["role"] in {"worker", "unverified_worker"}:
        following = "worker"
    elif status == "pin_mismatch":
        following = "resolve_pin"
    elif status == "configured":
        following = "start_or_resume" if policy["allow_write"] else "continue"
    elif status == "unconfigured" and policy["adoption"] in {"preview", "auto"}:
        following = "start" if policy["adoption"] == "auto" and writes else "preview"
    else:
        following = "continue" if status != "invalid" else "review_configuration"
    return {
        "project_root": str(project),
        "project": config.project if config else project.name,
        "status": status,
        "available_version": pin,
        "project_version": requested,
        "provider": provider,
        "execution": {
            "worktree": "linked" if (project / ".git").is_file() else "main",
            "terminal": "orca" if os.environ.get("ORCA_TERMINAL_HANDLE") else "local",
        },
        "authorization": {"allowed": permitted, "write": writes, "reason": reason},
        "instructions": [
            name
            for name in ("AGENTS.md", "CLAUDE.md", "README.md", "PROJECT_STATE.md")
            if permitted
            and (project / name).is_file()
            and not (project / name).is_symlink()
        ],
        "missions": [
            {
                key: row.get(key)
                for key in ("scope", "title", "status", "mode", "next_action")
            }
            for row in rows
        ],
        "authority": role,
        "next": following,
        "guide": "harness session guide"
        if following in {"start_or_resume", "start", "preview", "worker"}
        else None,
    }


def _adoption_options(dry_run: bool, profile: str | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    add_guided_arguments(parser)
    options = parser.parse_args(["--guided"])
    options.dry_run = dry_run
    options.with_context = False
    options.profile = profile
    options.mode = None
    return options


def _adopt(
    project: Path, flags: argparse.Namespace, pin: str, view: dict[str, Any]
) -> dict[str, object]:
    git_dir = Path(git(project, "rev-parse", "--path-format=absolute", "--git-dir"))
    if any(
        (git_dir / name).exists()
        for name in (
            "index.lock",
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-merge",
            "rebase-apply",
            "sequencer",
            "BISECT_LOG",
        )
    ):
        raise HarnessError("Conclua ou reconcilie a operação Git em andamento.")
    committed = git(project, "rev-parse", "--verify", "HEAD", allow_failure=True)
    if committed and git(
        project,
        "-c",
        "core.fsmonitor=false",
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
    ):
        raise HarnessError(
            "A adoção exige revisão das alterações pendentes do projeto."
        )
    if (project / ".git").is_file():
        raise HarnessError(
            "Prepare o checkout principal antes de adotar um worktree vinculado."
        )
    dry_run = flags.dry_run or view["next"] == "preview"
    options = _adoption_options(dry_run, flags.profile)
    planned = guided_init(project, options, pin, automatic=True)
    if (
        planned.get("conflicts") in (["select_profile"], ["select_component"])
        and flags.profile is None
    ):
        planned = guided_init(
            project, _adoption_options(dry_run, "custom"), pin, automatic=True
        )
    return planned


def start(
    flags: argparse.Namespace, directory: Path, pin: str, scope: Scope | None
) -> dict[str, Any]:
    if flags.intent == "read":
        return discover(directory, pin, flags.provider, flags.dispatch)
    facts = {
        name: value
        for name in ("complexity", "risk", *SIGNALS)
        if (value := getattr(flags, name)) is not None
    }
    classify = not flags.resume or bool(facts) or flags.mode != "auto"
    if flags.mode == "auto" and classify and not {"risk", "complexity"} <= facts.keys():
        raise HarnessError("Auto requer risco e complexidade classificados.")
    if flags.mode in MODES and MODES.index(flags.mode) < _minimum(facts):
        raise HarnessError(
            "O modo selecionado é inferior ao risco ou à complexidade registrados."
        )
    view = discover(directory, pin, flags.provider, flags.dispatch)
    if view["next"] not in {"start", "start_or_resume", "preview"}:
        return view
    title = None
    task_title = None
    criteria = None
    if not flags.resume:
        if not flags.title or not flags.criterion or len(flags.criterion) > 20:
            raise HarnessError(
                "Informe um título curto e de um a vinte critérios para a nova demanda."
            )
        title = label(flags.title, "título", limit=180)
    if flags.task or title:
        task_title = label(flags.task or title, "título da tarefa", limit=180)
    if flags.criterion:
        criteria = [label(item, "critério", limit=260) for item in flags.criterion]
    project = Path(view["project_root"])
    if flags.dry_run or view["next"] == "preview":
        return {
            **view,
            "adoption": _adopt(project, flags, pin, view)
            if view["status"] == "unconfigured"
            else None,
            "status": "preview",
        }
    with edit_record(project, "session-adoption.json"):
        view = discover(project, pin, flags.provider, flags.dispatch)
        if view["next"] not in {"start", "start_or_resume", "preview"}:
            return view
        if view["status"] == "unconfigured":
            adoption = _adopt(project, flags, pin, view)
            if adoption.get("conflicts") or view["next"] == "preview":
                return {**view, "adoption": adoption, "status": "review_adoption"}
        config = read_config(project, pin)
        if flags.resume:
            resolved, choices, activity = selected_activity(project, config, scope)
            if activity is None or activity.get("status") == "completed":
                return {**view, "status": "choose_mission", "missions": choices}
            if activity.get("status") == "recorded":
                receipt = read_record(project, recovery_record(resolved)) or {}
                previous = (
                    read_checkpoint(common_dir(project), config.project, scope=resolved)
                    or {}
                )
                if (
                    receipt.get("owner") != current_coordinator()
                    or not previous
                    or receipt.get("revision") != previous["revision"]
                ):
                    return {
                        **view,
                        "status": "reconcile_checkpoint",
                        "scope": resolved.metadata() if resolved else None,
                    }
                activity = start_mission(
                    project,
                    config,
                    activity["title"],
                    resolved,
                    provider=flags.provider,
                    next_action=activity["next_action"],
                    reuse=True,
                )
                metadata = activity["scope"]
                resolved = Scope(metadata["kind"], metadata["id"])
                saved_blockers = previous["blockers"]
                if isinstance(saved_blockers, list) and saved_blockers:
                    edit_mission(project, config, resolved, blockers=saved_blockers)
            assert resolved is not None
            owner = activity["coordinator"]["id"]
            if owner != current_coordinator():
                receipt = read_record(project, recovery_record(resolved)) or {}
                previous = (
                    read_checkpoint(common_dir(project), config.project, scope=resolved)
                    or {}
                )
                if receipt.get("owner") != current_coordinator() or receipt.get(
                    "revision"
                ) != previous.get("revision"):
                    return {
                        **view,
                        "status": "reconcile_owner",
                        "scope": resolved.metadata(),
                    }
                activity = handoff_mission(project, config, resolved, owner)
            scope = resolved
        else:
            assert title is not None
            activity = start_mission(
                project,
                config,
                title,
                scope,
                provider=flags.provider,
                model=flags.model,
                next_action=flags.next_action
                or "Confirmar critérios e iniciar a implementação.",
                reuse=True,
            )
            metadata = activity["scope"]
            scope = Scope(metadata["kind"], metadata["id"])
        if classify:
            set_mode(project, config.project, scope, flags.mode, facts)
        if task_title and "implementation" not in activity.get("tasks", {}):
            edit_task(
                project,
                config,
                scope,
                "implementation",
                title=task_title,
                criteria=criteria,
                strategy="direct",
            )
        workflow = mode_view(project, config.project, config.mode, scope)
        saved = read_checkpoint(common_dir(project), config.project, scope=scope)
        if not saved:
            saved = save_checkpoint(
                project,
                config.project,
                activity["title"],
                activity.get("next_action")
                or "Confirmar critérios e iniciar a implementação.",
                current_coordinator(),
                [],
                [],
                0,
                scope=scope,
                workflow=checkpoint_decision(
                    project, config.project, config.mode, scope
                ),
            )
        from .skill_registry import select_skills

        related = select_skills(
            project,
            activity=flags.activity,
            stack=config.profile,
            complexity=workflow["facts"].get("complexity", "low"),
            risk=workflow["facts"].get("risk", "low"),
            specialty=flags.specialty,
            provider=flags.provider,
            cwd=directory.resolve(),
        )
        return {
            "status": "resumed" if flags.resume else "started",
            "project": config.project,
            "scope": scope.metadata(),
            "mission": activity["title"],
            "workflow": workflow,
            "skills_suggested": related,
            "checkpoint_revision": saved["revision"],
            "guide": "harness session guide",
        }


def add_session_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    command = commands.add_parser("session", help="descobre e prepara uma demanda")
    actions = command.add_subparsers(dest="session_action", required=True)
    actions.add_parser("guide")
    discovery = actions.add_parser("discover")
    begin = actions.add_parser("start")
    for action in (discovery, begin):
        action.add_argument("--provider", choices=PROVIDERS)
        action.add_argument("--dispatch")
    begin.add_argument("--intent", choices=("read", "development"), required=True)
    begin.add_argument("--title")
    begin.add_argument("--task")
    begin.add_argument("--criterion", action="append")
    begin.add_argument("--next", dest="next_action")
    begin.add_argument("--resume", action="store_true")
    begin.add_argument("--dry-run", action="store_true")
    begin.add_argument("--profile", choices=PROFILES)
    begin.add_argument("--mode", choices=CHOICES, default="auto")
    begin.add_argument("--risk", choices=LEVELS)
    begin.add_argument("--complexity", choices=LEVELS)
    begin.add_argument("--activity", default="implementation")
    begin.add_argument("--specialty")
    begin.add_argument("--model")
    for name in SIGNALS:
        begin.add_argument(
            "--" + name.replace("_", "-"), action="store_true", default=None
        )


def guide() -> str:
    return resource("session", "GUIDE.md").read_text(encoding="utf-8")
