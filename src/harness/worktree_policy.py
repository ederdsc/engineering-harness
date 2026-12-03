"""Identity, capacity and evidence for Orca worktrees belonging to one Git repo."""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .admission import admission_policy_root
from .git_state import worktree_inventory
from .local_state import read_record
from .orca import (
    SAFE_CODE,
    Orca,
    OrcaError,
    Runtime,
    list_field,
    object_field,
    string_field,
)
from .project import HarnessError, common_dir, git, project_root

PENDING = {"pending", "unknown"}
ROLE_NAMES = {
    "backend": "back",
    "frontend": "front",
    "security": "sec",
    "code-review": "review",
    "ui-ux": "ux",
}


def visual_name(project: str, demand: str, role: str) -> str:
    def slug(value: str, length: int, fallback: str) -> str:
        ascii_name = (
            unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
        )
        return (
            re.sub(r"[^a-z0-9]+", "-", ascii_name.casefold())
            .strip("-")[:length]
            .rstrip("-")
            or fallback
        )

    return "-".join(
        (
            slug(project, 12, "repo"),
            slug(demand, 20, "task"),
            slug(ROLE_NAMES.get(role, role), 10, "worker"),
        )
    )


def assert_local(tree: dict[str, Any]) -> None:
    environment = object_field(tree.get("environment") or {}, "worktree_environment")
    if tree.get("hostId") != "local" or environment.get("id", "local") != "local":
        raise HarnessError(
            "Worktree em outro host ou runtime. Execute o Harness no host dono."
        )


def identity(
    project: Path,
    orca: Orca,
    runtime: Runtime,
    coordinator: dict[str, Any],
    *,
    check_terminal: bool = True,
) -> dict[str, str | None]:
    if orca.environment != "local" or not runtime.runtime_id:
        raise HarnessError("O runtime local do Orca precisa ser identificado.")
    assert_local(coordinator)
    canonical = admission_policy_root(project)
    primary = (
        coordinator if canonical == project else orca.worktree(f"path:{canonical}")
    )
    assert_local(primary)
    repo_id = string_field(primary.get("repoId"))
    parent_id = string_field(coordinator.get("id"))
    if (
        not repo_id
        or not parent_id
        or coordinator.get("repoId") != repo_id
        or primary.get("path") != str(canonical)
        or primary.get("isMainWorktree") is not True
    ):
        raise HarnessError(
            "O coordenador e o checkout principal precisam compartilhar o repoId."
        )
    registered = object_field(
        orca.call("repo", "show", "--repo", f"id:{repo_id}").get("repo"),
        "canonical_repo",
    )
    if (
        registered.get("id") != repo_id
        or registered.get("kind") != "git"
        or registered.get("path") != str(canonical)
    ):
        raise HarnessError("Use o repositório Git canônico já cadastrado no Orca.")
    terminal = os.environ.get("ORCA_TERMINAL_HANDLE") if check_terminal else None
    if terminal:
        observed = object_field(
            orca.call("terminal", "show", "--terminal", terminal).get("terminal"),
            "coordinator_terminal",
        )
        if (
            observed.get("handle") != terminal
            or observed.get("worktreeId") != parent_id
            or observed.get("executionHostId") != "local"
        ):
            raise HarnessError(
                "O terminal ativo do Orca pertence a outro workspace ou host."
            )
    setups = list_field(orca.call("project", "setups"), "setups")
    matching_setups = [
        row
        for row in setups
        if row.get("repoId") == repo_id and row.get("hostId") == "local"
    ]
    locations = {
        value
        for row in matching_setups
        if (value := string_field(row.get("worktreeBasePath")))
    }
    if len(locations) > 1:
        raise HarnessError("O Orca apresentou destinos divergentes para os worktrees.")
    worktree_base = next(iter(locations), None)
    if worktree_base is not None and not Path(worktree_base).is_absolute():
        raise HarnessError("Destino de worktrees inválido no Orca.")
    projects = {
        value
        for row in matching_setups
        if (value := string_field(row.get("projectId")))
    }
    for item in (coordinator, primary, registered):
        if value := string_field(item.get("projectId")):
            projects.add(value)
    if len(projects) > 1:
        raise HarnessError(
            "O Orca apresentou projectIds divergentes para o repositório."
        )
    return {
        "repo_id": repo_id,
        "project_id": next(iter(projects), None),
        "runtime_id": runtime.runtime_id,
        "host": "local",
        "git_common_dir": str(common_dir(project)),
        "canonical_path": str(canonical),
        "worktree_base": worktree_base,
        "coordinator_worktree": parent_id,
        "coordinator_path": str(project),
        "terminal": terminal,
    }


def inventory(orca: Orca, repo: str) -> list[dict[str, Any]]:
    result = orca.call("worktree", "list", "--repo", f"id:{repo}", "--limit", "1000")
    if result.get("truncated") is not False:
        raise HarnessError(
            "Inventário Orca incompleto. Confira os worktrees antes de operar."
        )
    return list_field(result, "worktrees")


def check_child(
    tree: dict[str, Any],
    binding: dict[str, str | None],
    rows: list[dict[str, Any]],
    *,
    direct: bool = False,
    allow_current: bool = False,
) -> None:
    assert_local(tree)
    parent = binding["coordinator_worktree"]
    if tree.get("repoId") != binding["repo_id"]:
        raise HarnessError("O worktree pertence a outro repoId do Orca.")
    if tree.get("projectId") not in (None, binding["project_id"]):
        raise HarnessError("O worktree pertence a outro projectId do Orca.")
    if allow_current and tree.get("id") == parent:
        return
    by_id = {
        row.get("id"): row
        for row in rows
        if row.get("repoId") == binding["repo_id"] and row.get("hostId") == "local"
    }
    seen = {tree.get("id")}
    current = tree.get("parentWorktreeId")
    while isinstance(current, str) and current not in seen:
        if current == parent:
            return
        if direct or current not in by_id:
            break
        seen.add(current)
        current = by_id[current].get("parentWorktreeId")
    raise HarnessError("O worktree precisa estar abaixo do workspace do coordenador.")


def reserve_worktree(
    project: Path,
    record: dict[str, Any],
    limit: int,
    archived: set[str],
) -> None:
    # Call with the shared Git ledger locked, before either native creation path.
    linked = {
        field.removeprefix("worktree ")
        for field in git(project, "worktree", "list", "--porcelain", "-z").split("\0")
        if field.startswith("worktree ")
    }
    linked.discard(str(admission_policy_root(project)))
    linked -= {
        path
        for path in archived
        if path in linked
        and record["archived_worktrees"][path].get("head")
        == git(Path(path), "rev-parse", "--verify", "HEAD", allow_failure=True)
        and clean(Path(path))
    }
    pending = sum(
        row.get("status") in PENDING for row in record.get("worktrees", {}).values()
    ) + sum(
        row.get("status") in PENDING and row.get("creates_worktree") is True
        for row in record.get("operations", {}).values()
    )
    if len(linked) + pending >= limit:
        raise HarnessError("Limite de worktrees ativas do projeto atingido.")


def clean(path: Path) -> bool:
    return not git(
        path,
        "-c",
        "core.fsmonitor=false",
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
    )


def archived_paths(record: dict[str, Any]) -> set[str]:
    return set(record.get("archived_worktrees", {}))


def archive_plan(
    project: Path,
    orca: Orca,
    binding: dict[str, str | None],
    tree: dict[str, Any],
    record: dict[str, Any],
    preserve_ref: str | None,
) -> dict[str, Any]:
    repo = binding["repo_id"]
    assert repo is not None
    rows = inventory(orca, repo)
    check_child(tree, binding, rows)
    path = Path(tree["path"])
    if tree.get("isMainWorktree") is not False or not clean(path):
        raise HarnessError(
            "Arquivamento exige worktree vinculada e sem mudanças pendentes."
        )
    related = [
        row
        for row in record.get("operations", {}).values()
        if (string_field(row.get("workspace")) or "").split("::", 1)[-1] == str(path)
    ]
    created = [
        row
        for row in record.get("worktrees", {}).values()
        if (row.get("worktree") or {}).get("path") == str(path)
    ]
    if not related and not created:
        raise HarnessError("A worktree não tem associação gerenciada pelo Harness.")
    if any(row.get("status") not in {"released", "rejected"} for row in related):
        raise HarnessError("Há um worker ou uma operação pendente na worktree.")
    if any(
        row.get("status") == "released"
        and not (row.get("review") or {}).get("evidence")
        for row in related
    ):
        raise HarnessError("Confirme a revisão e a evidência dos workers liberados.")
    mission_record = read_record(project, "missions.json") or {}
    active_scopes = [
        row.get("scope")
        for row in mission_record.get("missions", {}).values()
        if row.get("status") == "active"
    ]
    tasks = {row.get("task") for row in related if row.get("task")}
    if any(
        row.get("mission_scope") in active_scopes for row in [*related, *created]
    ) or any(
        row.get("status") not in {"released", "rejected"}
        and tasks.intersection(row.get("dependencies", []))
        for row in record.get("operations", {}).values()
    ):
        raise HarnessError("Ainda há uma missão ou dependência ativa.")
    if any(
        row.get("parentWorktreeId") == tree.get("id")
        and not row.get("isArchived")
        and row.get("path") not in archived_paths(record)
        for row in rows
    ):
        raise HarnessError("Ainda há worktrees filhas ativas.")
    terminals = orca.call(
        "terminal", "list", "--worktree", f"id:{tree['id']}", "--limit", "100"
    )
    if terminals.get("truncated") is not False or list_field(terminals, "terminals"):
        raise HarnessError("Confirme que os terminais da worktree foram liberados.")
    sessions = orca.call("agent", "list", "--worktree", f"id:{tree['id']}")
    if any(
        row.get("state") not in {"done", "completed", "exited", "closed", "archived"}
        for row in list_field(sessions, "agents")
    ):
        raise HarnessError("Ainda há sessões que precisam ser preservadas.")
    canonical = Path(str(binding["canonical_path"]))
    ref = preserve_ref or git(
        canonical, "symbolic-ref", "--quiet", "HEAD", allow_failure=True
    )
    if not ref.startswith(("refs/heads/", "refs/tags/", "refs/remotes/")):
        raise HarnessError("Informe uma referência Git completa que preserve o commit.")
    git(canonical, "check-ref-format", ref)
    head = git(path, "rev-parse", "--verify", "HEAD")
    preserved_by = git(
        canonical, "for-each-ref", "--contains", head, "--format=%(refname)", ref
    ).splitlines()
    if ref not in preserved_by:
        raise HarnessError(
            "O commit ainda não foi integrado nem preservado pela referência indicada."
        )
    return {
        "worktree": str(path),
        "head": head,
        "preserved_by": ref,
        "state": "archived",
        "checkout_retained": True,
    }


def lifecycle(
    git_row: dict[str, Any],
    worktree: dict[str, Any],
    operation: dict[str, Any],
    observed: dict[str, Any],
    archive: dict[str, Any],
) -> str:
    if worktree.get("isArchived") is True or (
        archive
        and archive.get("head") == git_row.get("commit")
        and git_row.get("dirty") is False
    ):
        return "archived"
    if git_row.get("state") != "present" or operation.get("status") in {
        "unknown",
        "model_mismatch",
    }:
        return "blocked"
    worker = observed.get("state")
    if observed.get("terminalState") != "released":
        if worker in {"failed", "blocked", "waiting"} or observed.get(
            "waitingOnHuman"
        ) not in (None, False):
            return "blocked"
        if worker == "succeeded":
            return "reviewing"
        if worker in {"running", "ready", "assigned", "dispatched"}:
            return "running"
    review = operation.get("review") or {}
    if (
        operation.get("status") == "released"
        and review.get("head") == git_row.get("commit")
        and git_row.get("dirty") is False
    ):
        return (
            "integrated"
            if review.get("integrated") or git_row.get("unintegrated_commits") == 0
            else "validated"
        )
    return "created"


def project_summary(
    git_rows: list[dict[str, Any]],
    workers: list[dict[str, Any]],
    record: dict[str, Any],
) -> dict[str, Any]:
    archived = record.get("archived_worktrees", {})
    archives = {
        row["path"]
        for row in git_rows
        if row.get("orca_archived")
        or (
            row["path"] in archived
            and row.get("dirty") is False
            and row.get("commit") == archived[row["path"]].get("head")
        )
    }
    return {
        "worktrees_active": sum(
            row.get("state") == "present" and row["path"] not in archives
            for row in git_rows[1:]
        ),
        "worktrees_archived": len(archives),
        "workers_running": sum(
            row.get("status") in {"pending", "assigned", "running"} for row in workers
        ),
        "workers_blocked": sum(
            row.get("status") in {"blocked", "waiting", "unknown", "interrupted"}
            for row in workers
        ),
        "workers_completed": sum(
            row.get("status") in {"reviewing", "released"} for row in workers
        ),
        "next_action": "Validar e liberar especialistas concluídos"
        if any(
            row.get("recommendation") in {"inspect_release", "review_external_release"}
            for row in workers
        )
        else None,
    }


def remote_key(path: Path) -> str | None:
    remote = git(path, "remote", "get-url", "origin", allow_failure=True)
    if "://" in remote:
        try:
            url = urlsplit(remote)
            host, repository = url.hostname or "", url.path
        except ValueError:
            return None
    else:
        match = re.fullmatch(r"(?:[^@/]+@)?([^:/]+):(.+)", remote)
        if not match:
            return None
        host, repository = match.groups()
    name = repository.strip("/").removesuffix(".git")
    return f"{host.casefold()}/{name}" if host and name else None


def audit(
    project: Path,
    orca: Orca,
    binding: dict[str, str | None],
    record: dict[str, Any],
) -> dict[str, Any]:
    repo = binding["repo_id"]
    assert repo is not None
    native = inventory(orca, repo)
    git_rows = worktree_inventory(Path(str(binding["canonical_path"])))
    git_paths = {row["worktree"] for row in git_rows if row.get("state") == "present"}
    local_native = {
        path: row
        for row in native
        if row.get("hostId") == "local"
        if (path := string_field(row.get("path")))
    }
    associations: dict[str, Any] = {}
    findings = []

    def finding(code: str, location: object, suggestion: str) -> None:
        findings.append({"code": code, "location": location, "suggestion": suggestion})

    for row in [
        *record.get("worktrees", {}).values(),
        *record.get("operations", {}).values(),
    ]:
        saved = row.get("workspace") or (row.get("worktree") or {}).get("id")
        if isinstance(saved, str):
            path = saved.split("::", 1)[-1]
            if (row.get("started_at") or "") >= (
                associations.get(path, {}).get("started_at") or ""
            ):
                associations[path] = row
        if row.get("status") in PENDING:
            finding(
                "unsettled_operation",
                saved,
                "Consultar recibo e reconciliar a operação.",
            )
    for path in sorted(git_paths - local_native.keys()):
        finding(
            "git_only_worktree",
            path,
            "Verificar o inventário do Orca no repositório cadastrado.",
        )
    for path, tree in local_native.items():
        if path not in git_paths:
            finding(
                "orca_only_worktree",
                path,
                "Conferir o checkout e o Git common directory.",
            )
        elif path not in (
            binding["canonical_path"],
            binding["coordinator_path"],
        ) and path not in archived_paths(record):
            if not tree.get("parentWorktreeId"):
                finding(
                    "orphan_worktree", path, "Revisar o vínculo de parentesco no Orca."
                )
            if not associations.get(path, {}).get("mission_scope"):
                finding(
                    "unassociated_worktree",
                    path,
                    "Vincular a worktree a uma demanda no Harness.",
                )
        if owner := associations.get(path, {}).get("identity"):
            try:
                check_child(tree, owner, native, allow_current=True)
            except HarnessError:
                finding(
                    "lineage_drift",
                    path,
                    "Conferir o pai e o cadastro com o recibo do Harness.",
                )
    for row in git_rows:
        if row.get("state") != "present":
            finding(
                "unavailable_git_worktree",
                row["worktree"],
                "Inspecionar o registro do Git sem remover a worktree.",
            )
    primary_remote = remote_key(Path(str(binding["canonical_path"])))
    for registered in orca.projects():
        path = registered.get("path")
        if (
            registered.get("id") == repo
            or registered.get("hostId") not in (None, "local")
            or not isinstance(path, str)
        ):
            continue
        location = Path(path)
        try:
            if (
                not location.is_absolute()
                or not location.is_dir()
                or project_root(location) != location.resolve()
            ):
                continue
            if common_dir(location) == common_dir(project):
                finding(
                    "duplicate_registration",
                    path,
                    "Manter o cadastro do repositório canônico.",
                )
            elif primary_remote and remote_key(location) == primary_remote:
                finding(
                    "possible_independent_clone",
                    path,
                    "Confirmar a necessidade do clone antes de consolidar.",
                )
        except (HarnessError, OSError):
            continue
    workers: dict[str, Any] = {}
    managed_runs = set(record.get("runs", {}))
    runs = set(managed_runs)
    cursor: str | None = None
    for _ in range(2):
        options = ["--cursor", cursor] if cursor else []
        page = orca.call("orchestration", "run-list", "--limit", "50", *options)
        runs.update(
            run
            for row in list_field(page, "runs")
            if (run := string_field(row.get("id"))) and SAFE_CODE.fullmatch(run)
        )
        cursor = string_field(page.get("nextCursor"))
        if not cursor:
            break
    if cursor:
        finding(
            "incomplete_run_inventory",
            None,
            "Consultar as páginas restantes de Runs no Orca.",
        )
    for run in sorted(runs):
        try:
            observed_workers = orca.workers(run)
        except OrcaError as error:
            finding(
                "worker_inventory_unavailable",
                run,
                f"Revisar disponibilidade do inventário: {error.code}.",
            )
            continue
        for worker in observed_workers:
            workspace = worker.get("workspace")
            if isinstance(workspace, dict):
                workspace = workspace.get("id") or workspace.get("path")
            if not (
                isinstance(workspace, str)
                and (workspace in git_paths or workspace.startswith(f"{repo}::"))
                or workspace is None
                and run in managed_runs
            ):
                continue
            if dispatch := string_field(worker.get("dispatchId")):
                workers[dispatch] = worker
            if (
                worker.get("state") in {"succeeded", "failed"}
                and worker.get("terminalState") != "released"
            ):
                finding(
                    "settled_worker_retained",
                    worker.get("dispatchId"),
                    "Usar o dry-run de liberação antes de encerrar o terminal.",
                )
    worktrees = []
    for row in git_rows:
        path = row["worktree"]
        if path == binding["canonical_path"]:
            continue
        native_tree = local_native.get(path, {})
        operation = associations.get(path, {})
        archive = record.get("archived_worktrees", {}).get(path, {})
        review = operation.get("review") or {}
        if (
            review.get("head")
            and isinstance(ref := operation.get("integration_ref"), str)
            and ref.startswith("refs/heads/")
        ):
            refs = git(
                project,
                "for-each-ref",
                "--contains",
                review["head"],
                "--format=%(refname)",
                ref,
                allow_failure=True,
            )
            operation = {
                **operation,
                "review": {**review, "integrated": ref in refs.splitlines()},
            }
        state = lifecycle(
            row,
            native_tree,
            operation,
            workers.get(operation.get("dispatch"), {}),
            archive,
        )
        if archive and state != "archived":
            finding(
                "archive_drift",
                path,
                "Revalidar o commit e as alterações da worktree arquivada.",
            )
        worktrees.append(
            {
                "path": path,
                "name": native_tree.get("displayName"),
                "parent": native_tree.get("parentWorktreeId"),
                "state": state,
                "demand": operation.get("mission_scope"),
            }
        )
    return {
        "identity": binding,
        "worktrees": worktrees,
        "findings": findings,
        "automatic_deletion": False,
    }
