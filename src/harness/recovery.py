"""Conservative, read-only reconciliation with explicit local handoff acceptance."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .checkpoint import read_checkpoint, worktree_state
from .git_state import worktree_inventory
from .local_state import edit_record, read_record
from .metadata import label, string_field
from .modes import Scope
from .project import HarnessError, common_dir
from .quota import provider_limits

RECOVERY = "recovery.json"
UNKNOWN = {
    "unknown",
    "release_pending",
    "release_unknown",
    "interrupted",
    "model_mismatch",
}


def current_coordinator() -> str:
    session = os.environ.get("HARNESS_COORDINATOR")
    return label(
        session or f"local-session:{os.geteuid()}:{os.getsid(0)}",
        "coordenador",
        limit=160,
    )


def recovery_record(scope: Scope | None) -> str:
    return f"recovery-{scope.key}.json" if scope else RECOVERY


def diagnose(
    project: Path,
    project_id: str,
    scope: Scope | None = None,
    *,
    observe_orca: bool = False,
) -> dict[str, Any]:
    directory = common_dir(project)
    blockers: list[dict[str, str]] = []

    def block(code: str, detail: str) -> None:
        blockers.append({"code": code, "detail": detail})

    try:
        saved = read_checkpoint(directory, project_id, scope=scope)
    except HarnessError:
        saved = read_checkpoint(directory, project_id, previous=True, scope=scope)
        block(
            "corrupt_checkpoint",
            "O checkpoint atual é inválido. A revisão anterior é somente evidência.",
        )
    git_state = worktree_state(project)
    trees = worktree_inventory(project)
    run = None
    imported = False
    if saved is None:
        block("missing_checkpoint", "Salve um checkpoint verificável antes de retomar.")
    else:
        imported = saved.get("imported_from") is not None
        expected_trees = saved.get("git_worktrees", [])
        if not isinstance(expected_trees, list):
            raise HarnessError("Inventário salvo inválido.")
        if git_state["commit"] != saved["commit"]:
            block(
                "head_changed",
                "HEAD difere do checkpoint. Confira o trabalho preservado.",
            )
        if git_state["commit"] is None:
            block("unborn_head", "O checkout ainda não tem revisão Git comprovável.")
        if git_state["branch"] != saved["branch"]:
            block("branch_changed", "A branch atual difere da branch salva.")
        if git_state["dirty"] or saved["dirty"]:
            block(
                "unintegrated_files",
                "Há arquivos não integrados no checkout atual ou salvo.",
            )
        live_index = {tree["worktree"]: tree for tree in trees}
        for expected in expected_trees:
            if imported:
                matches = [
                    tree
                    for tree in trees
                    if tree.get("commit") == expected.get("commit")
                    and tree.get("branch") == expected.get("branch")
                ]
                actual = matches[0] if len(matches) == 1 else None
            else:
                actual = live_index.get(expected["worktree"])
            if actual is None or actual.get("state") != "present":
                block(
                    "missing_worktree",
                    f"Worktree salvo sem correspondência confiável: {expected['worktree']}.",
                )
            elif any(
                actual.get(key) != expected.get(key)
                for key in ("commit", "branch", "dirty", "status_digest")
            ):
                block(
                    "worktree_changed",
                    f"O estado Git do worktree mudou: {actual['worktree']}.",
                )
            if (
                expected.get("dirty") is True
                and expected["worktree"] != saved["worktree"]
            ):
                block(
                    "unintegrated_worker_files",
                    f"O checkpoint registra alterações não commitadas em {expected['worktree']}.",
                )
        if not imported and saved["worktree"] not in live_index:
            block("missing_worktree", "O worktree de origem saiu do inventário Git.")
        saved_runtime = saved.get("orchestration")
        run = (
            string_field(saved_runtime.get("run"))
            if isinstance(saved_runtime, dict)
            else None
        )
    runtime = None
    if observe_orca:
        from .orca_command import _receipt_diagnoses, capture_orchestration

        if scope is not None and scope.kind == "run":
            run = scope.name
        try:
            if scope is None or run is not None:
                runtime = capture_orchestration(project, run)
        except (HarnessError, OSError):
            block(
                "missing_authority",
                "O vínculo externo salvo precisa de autoridade comprovada neste checkout.",
            )
    elif run is not None or (
        scope is not None
        and scope.kind == "run"
        and scope.name in (read_record(project, "orca.json") or {}).get("runs", {})
    ):
        block(
            "external_reconciliation_required",
            "Reconcilie as referências externas salvas pela integração apropriada antes de retomar.",
        )
    receipts: list[dict[str, object]] = []
    if runtime is not None:
        if runtime["refresh"] != "live":
            block(
                "runtime_unavailable",
                "O Orca não pôde confirmar Run, tarefas e workers.",
            )
        elif not runtime.get("coordinator_bound"):
            block(
                "coordinator_unbound",
                "Use a operação autorizada do Orca para vincular o Run antes de retomar.",
            )
        operations = runtime.get("operations", [])
        workers = runtime.get("workers", [])
        assert isinstance(operations, list) and isinstance(workers, list)
        for entry in operations:
            if entry.get("status") in UNKNOWN | {"pending"}:
                block(
                    "uncertain_operation",
                    f"Operação gerenciada ainda incerta: {entry.get('operation')}.",
                )
        for worker in workers:
            if worker.get("provenance") == "unverified" or (
                worker.get("status") == "released"
                and worker.get("review_status") in {"pending", "required", "unverified"}
            ):
                block(
                    "unverified_worker_review",
                    "Um Dispatch do Run exige verificação de origem ou revisão de liberação.",
                )
            if worker.get("status") != "released":
                block(
                    "worker_present",
                    f"Worker exige reconciliação: {worker.get('dispatchId')} ({worker.get('status')}).",
                )
        receipts = _receipt_diagnoses(project, runtime)
    tasks = runtime.get("tasks", []) if runtime else []
    assert isinstance(tasks, list)
    completed = [
        row
        for row in tasks
        if row.get("status") == "completed"
        and row.get("acceptance") in {None, "reviewed"}
    ]
    return {
        "project": project_id,
        "mode": "assisted",
        "checkpoint_revision": saved.get("revision") if saved else None,
        "imported": imported,
        "git": git_state,
        "worktrees": trees,
        "orchestration": runtime or (saved.get("orchestration") if saved else None),
        "tasks_completed": completed,
        "tasks_pending": [row for row in tasks if row not in completed],
        "provider_limits": provider_limits(project),
        "receipts": receipts,
        "blockers": blockers,
        "recorded_next": saved.get("next_action") if saved else None,
        "quality_gates": saved.get("quality_gates") if saved else None,
        "resume_allowed": not blockers,
        "automatic_restart": False,
        "workflow": saved.get("workflow") if saved else None,
    }


def acknowledge(
    project: Path,
    project_id: str,
    expected: int,
    previous_owner: str | None = None,
    *,
    scope: Scope | None = None,
    observe_orca: bool = False,
) -> dict[str, Any]:
    owner = current_coordinator()
    with edit_record(project, recovery_record(scope)) as record:
        result = diagnose(project, project_id, scope, observe_orca=observe_orca)
        if result["checkpoint_revision"] != expected or result["blockers"]:
            raise HarnessError(
                "A evidência mudou ou ainda há bloqueios de recuperação."
            )
        existing = record.get("owner")
        if existing and existing != owner and existing != previous_owner:
            raise HarnessError(
                "Outro coordenador confirmou esta missão. Use handoff explícito com o dono anterior."
            )
        if previous_owner is not None and existing != previous_owner:
            raise HarnessError("O coordenador anterior diverge do registro local.")
        runtime = result["orchestration"]
        record.update(
            owner=owner,
            revision=expected,
            run=runtime.get("run") if runtime else None,
            commit=result["git"]["commit"],
            worktree=result["git"]["worktree"],
            branch=result["git"]["branch"],
            acknowledged_at=datetime.now(UTC).isoformat(),
        )
        return {**result, "acknowledgment": dict(record)}


def require_recovered(
    project: Path,
    project_id: str,
    scope: Scope | None = None,
    *,
    observe_orca: bool = False,
) -> None:
    directory = common_dir(project)
    saved = read_checkpoint(directory, project_id, scope=scope)
    receipt = read_record(project, recovery_record(scope))
    require_local_owner(receipt)
    if saved:
        plan = diagnose(project, project_id, scope, observe_orca=observe_orca)
        # Known, live disjoint workers can coexist under the admission and scope fences.
        blocking = [row for row in plan["blockers"] if row["code"] != "worker_present"]
        runtime = plan.get("orchestration") or {}
        if any(
            row.get("status") in {"unknown", "interrupted"}
            for row in runtime.get("workers", [])
        ):
            blocking.append({"code": "unknown_worker"})
        if blocking:
            raise HarnessError(
                f"Estado precisa de reconciliação antes de delegar ({blocking[0]['code']}). Use recover."
            )
    if saved and saved.get("imported_from") is not None:
        current = worktree_state(project)
        if (
            not receipt
            or receipt.get("revision") != saved["revision"]
            or receipt.get("commit") != current["commit"]
            or receipt.get("branch") != current["branch"]
            or receipt.get("worktree") != str(project)
            or current["dirty"]
        ):
            raise HarnessError(
                "Checkpoint importado ainda não reconciliado. Use recover antes de delegar."
            )


def require_local_owner(receipt: dict[str, Any] | None) -> None:
    if receipt and receipt.get("owner") not in (None, current_coordinator()):
        raise HarnessError(
            "Há um coordenador local diferente. Reconcilie o handoff primeiro."
        )


@contextmanager
def coordinator_guard(
    project: Path,
    project_id: str,
    scope: Scope | None = None,
    *,
    run_scope: Scope | None = None,
    reconcile: bool = True,
    observe_orca: bool = False,
) -> Iterator[None]:
    scopes = {scope}
    if run_scope is not None:
        scopes.add(run_scope)
    ordered = sorted(scopes, key=recovery_record)
    with ExitStack() as locks:
        for selected in ordered:
            locks.enter_context(edit_record(project, recovery_record(selected)))
        for selected in ordered:
            if reconcile:
                require_recovered(
                    project, project_id, selected, observe_orca=observe_orca
                )
            else:
                require_local_owner(read_record(project, recovery_record(selected)))
        yield
