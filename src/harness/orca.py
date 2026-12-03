"""Adapter for the documented Orca CLI. The core has no dependency on Orca."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .project import HarnessError

CONTRACT = "orchestration.contract.v1"
MODEL_SELECTION = "orchestration.worker-launch-preferences.v1"
WORKER_STOP_VERDICT = "orchestration.worker-stop-verdict.v1"
SAFE_CODE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}\Z")


class OrcaError(HarnessError):
    def __init__(
        self,
        code: str,
        *,
        request_id: str | None = None,
        uncertain: bool = False,
        receipt: dict[str, Any] | None = None,
    ):
        code = code if SAFE_CODE.fullmatch(code) else "unexpected_error"
        request_id = (
            request_id if request_id and SAFE_CODE.fullmatch(request_id) else None
        )
        self.code = code
        self.request_id = request_id
        self.uncertain = uncertain
        self.receipt = receipt or {}
        detail = f". Recibo Orca {request_id}" if request_id else ""
        hint = ". Confira o estado no Orca antes de repetir" if uncertain else ""
        super().__init__(f"Orca: {code}{detail}{hint}.")


@dataclass(frozen=True)
class Runtime:
    cli_version: str
    server_version: str
    ready: bool
    headless: bool | None
    runtime_id: str | None
    capabilities: frozenset[str]

    def require(self, capability: str = CONTRACT) -> None:
        if not self.ready:
            raise OrcaError("runtime_unavailable")
        if capability not in self.capabilities:
            raise OrcaError("capability_unavailable")

    def json(self) -> dict[str, Any]:
        return {
            "cli_version": self.cli_version,
            "server_version": self.server_version,
            "ready": self.ready,
            "headless": self.headless,
            "runtime_id": self.runtime_id,
            "capabilities": sorted(self.capabilities),
        }


def binary() -> str:
    requested = os.environ.get("ORCA_CLI_COMMAND")
    if not requested:
        requested = "orca-dev" if os.environ.get("ORCA_DEV_REPO_ROOT") else "orca-ide"
    resolved = shutil.which(requested)
    if resolved is None:
        raise OrcaError("cli_missing")
    return resolved


def object_field(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise OrcaError(f"unexpected_response_{label}")
    return value


def list_field(result: dict[str, Any], label: str) -> list[dict[str, Any]]:
    entries = result.get(label)
    if not isinstance(entries, list):
        raise OrcaError(f"unexpected_response_{label}")
    return [object_field(entry, label) for entry in entries]


def string_field(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def receipt_effect(
    receipt: dict[str, Any], kind: str, role: str | None = None
) -> str | None:
    effects = receipt.get("effects")
    if not isinstance(effects, list):
        return None
    for item in effects:
        if (
            isinstance(item, dict)
            and item.get("kind") == kind
            and (role is None or role == item.get("role"))
        ):
            return string_field(item.get("id"))
    return None


class Orca:
    def __init__(
        self, project: Path, *, environment: str = "local", timeout: float = 20
    ):
        self.project = project
        self.environment = environment
        self.timeout = timeout
        self.executable = binary()

    def _run(
        self, argv: list[str], *, mutation: bool = False, timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [self.executable, *argv],
                cwd=self.project,
                text=True,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                timeout=self.timeout if timeout is None else timeout,
            )
        except subprocess.TimeoutExpired as error:
            raise OrcaError("cli_timeout", uncertain=mutation) from error
        except (OSError, UnicodeError) as error:
            raise OrcaError("cli_failed", uncertain=mutation) from error

    def call(
        self, *args: str, mutation: bool = False, timeout: float | None = None
    ) -> dict[str, Any]:
        result = self._run(
            [*args, "--environment", self.environment, "--json"],
            mutation=mutation,
            timeout=timeout,
        )
        try:
            envelope = object_field(json.loads(result.stdout), "envelope")
        except (ValueError, RecursionError) as error:
            raise OrcaError("invalid_cli_reply", uncertain=mutation) from error
        if result.returncode == 0 and envelope.get("ok") is True:
            try:
                return object_field(envelope.get("result"), "result")
            except OrcaError as error:
                raise OrcaError(error.code, uncertain=mutation) from error
        failure = envelope.get("error")
        receipt = envelope.get("result")
        if not isinstance(receipt, dict):
            receipt = {}
        if not isinstance(failure, dict):
            raise OrcaError(
                string_field(receipt.get("state")) or "cli_failed",
                request_id=string_field(receipt.get("orchestrationRequestId")),
                uncertain=mutation,
                receipt=receipt,
            )
        data = failure.get("data")
        request_id = (
            string_field(data.get("orchestrationRequestId"))
            if isinstance(data, dict)
            else None
        )
        code = string_field(failure.get("code")) or "cli_failed"
        # A rejected validation cannot have started a worker. Other failures require inspection.
        rejected = code in {"invalid_argument", "capability_unavailable"} and not (
            isinstance(data, dict) and data.get("failedStage")
        )
        if not request_id:
            request_id = string_field(receipt.get("orchestrationRequestId"))
        raise OrcaError(
            code,
            request_id=request_id,
            uncertain=mutation and not rejected,
            receipt=receipt,
        )

    def probe(self) -> Runtime:
        version = self._run(["--version"])
        if version.returncode or not version.stdout.strip():
            raise OrcaError("cli_version_unknown")
        status = object_field(self.call("status").get("runtime"), "runtime")
        capabilities = status.get("capabilities")
        if not isinstance(capabilities, list):
            capabilities = []
        update = status.get("remoteUpdateSupport")
        headless = (
            isinstance(update, dict)
            and update.get("installMode") == "unsupported-headless-serve"
        )
        return Runtime(
            version.stdout.strip(),
            string_field(status.get("appVersion")) or "unknown",
            status.get("state") == "ready" and status.get("reachable") is True,
            True if headless else None,
            string_field(status.get("runtimeId")),
            frozenset(value for value in capabilities if isinstance(value, str)),
        )

    def current_worktree(self) -> dict[str, Any]:
        return object_field(
            self.call("worktree", "current").get("worktree"), "worktree"
        )

    def worktree(self, selector: str) -> dict[str, Any]:
        return object_field(
            self.call("worktree", "show", "--worktree", selector).get("worktree"),
            "worktree",
        )

    def projects(self) -> list[dict[str, Any]]:
        return list_field(self.call("repo", "list"), "repos")

    def worktrees(self, repo: str) -> list[dict[str, Any]]:
        return list_field(
            self.call("worktree", "list", "--repo", f"id:{repo}"), "worktrees"
        )

    def installed_agents(self, worktree: str) -> set[str]:
        entries = list_field(
            self.call("agent", "installed", "--worktree", worktree), "agents"
        )
        return {agent for entry in entries if (agent := string_field(entry.get("id")))}

    def sessions(self, worktrees: set[str]) -> list[dict[str, Any]]:
        entries = list_field(self.call("agent", "list"), "agents")
        fields = ("orcaSessionId", "kind", "agent", "state", "worktreeId", "updatedAt")
        return [
            {key: row.get(key) for key in fields}
            for row in entries
            if string_field(row.get("worktreeId")) in worktrees
        ]

    def current_run(self) -> str | None:
        try:
            return string_field(self.call("orchestration", "run-current").get("runId"))
        except OrcaError as error:
            if error.code == "no_active_sender_terminal":
                return None
            raise

    def tasks(self, run: str) -> list[dict[str, Any]]:
        return list_field(
            self.call("orchestration", "task-list", "--run", run), "tasks"
        )

    def workers(self, run: str | None = None) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        cursor: str | None = None
        seen = set()
        for _ in range(100):
            args = ["--run", run] if run is not None else []
            if cursor is not None:
                args.extend(("--cursor", cursor))
            page = self.call("orchestration", "worker-list", *args)
            records.extend(list_field(page, "workers"))
            cursor = string_field(page.get("nextCursor"))
            if cursor is None:
                return records
            if cursor in seen:
                break
            seen.add(cursor)
        raise OrcaError("invalid_worker_pagination")

    def worker(self, dispatch: str) -> dict[str, Any]:
        return self.call("orchestration", "worker-show", "--dispatch", dispatch)

    def worker_detail(self, dispatch: str) -> dict[str, Any]:
        return self.call(
            "orchestration", "worker-show", "--dispatch", dispatch, "--full"
        )

    def read_worker(self, dispatch: str) -> dict[str, Any]:
        return self.call(
            "orchestration", "worker-read", "--dispatch", dispatch, "--limit", "50"
        )

    def request_status(self, request: str) -> dict[str, Any]:
        return self.call("orchestration", "request-show", "--request", request)
