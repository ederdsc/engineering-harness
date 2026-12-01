from __future__ import annotations

import asyncio
import importlib
import json
import re
import shutil
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from .project import HarnessError

_TIMEOUT = 20
_MAX_RESPONSE = 2 * 1024 * 1024
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_GO_AUTH = re.compile(r"\s*●\s+OpenCode Go\s+api\s*")
_GO_MODEL = re.compile(r"opencode-go/[a-zA-Z0-9][a-zA-Z0-9_./:@+-]{0,242}")


@dataclass(frozen=True)
class Model:
    model: str
    efforts: frozenset[str]


class CatalogUnavailable(HarnessError):
    """The local provider could not attest to selectable models."""


def _run(
    project: Path, command: list[str], agent: str
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            cwd=project,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            check=False,
            timeout=_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise CatalogUnavailable(f"catálogo de {agent} indisponível no host") from None
    if result.returncode or len(result.stdout) + len(result.stderr) > _MAX_RESPONSE:
        raise CatalogUnavailable(f"consulta ao catálogo de {agent} falhou no host")
    return result


_CodexRequest = Callable[[str, dict[str, object]], Awaitable[dict[str, Any]]]


@asynccontextmanager
async def _codex_rpc(project: Path, executable: str) -> AsyncIterator[_CodexRequest]:
    process = await asyncio.create_subprocess_exec(
        executable,
        "app-server",
        cwd=project,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        limit=_MAX_RESPONSE,
    )
    stdin, stdout = process.stdin, process.stdout
    assert stdin is not None and stdout is not None
    request_id = 0

    async def send(message: dict[str, object]) -> None:
        stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        await stdin.drain()

    async def request(method: str, params: dict[str, object]) -> dict[str, Any]:
        nonlocal request_id
        request_id += 1
        await send({"method": method, "id": request_id, "params": params})
        while line := await stdout.readline():
            message = json.loads(line)
            if (
                isinstance(message, dict)
                and message.get("id") == request_id
                and "method" not in message
            ):
                result = message.get("result")
                if "error" not in message and isinstance(result, dict):
                    return dict(result)
                break
        raise CatalogUnavailable(f"app-server do Codex não confirmou {method}")

    try:
        await request(
            "initialize",
            {
                "clientInfo": {
                    "name": "engineering_harness",
                    "version": version("engineering-harness"),
                }
            },
        )
        await send({"method": "initialized"})
        account = (await request("account/read", {"refreshToken": False})).get(
            "account"
        )
        if not isinstance(account, dict) or account.get("type") not in (
            "chatgpt",
            "apiKey",
        ):
            raise CatalogUnavailable(
                "Codex sem conta OpenAI verificável neste contexto"
            )

        yield request
    finally:
        stdin.close()
        try:
            await asyncio.wait_for(process.communicate(), timeout=1)
        except TimeoutError:
            if process.returncode is None:
                process.kill()
            await process.communicate()


async def _codex_catalog(project: Path, executable: str) -> list[Model]:
    async with _codex_rpc(project, executable) as request:
        models: list[Model] = []
        cursors: set[str] = set()
        params: dict[str, object] = {"limit": 20, "includeHidden": False}
        while True:
            page = await request("model/list", params)
            if not isinstance(page.get("data"), list) or "nextCursor" not in page:
                raise CatalogUnavailable("resposta model/list do Codex inválida")
            for item in page["data"]:
                if not isinstance(item, dict) or not isinstance(item.get("model"), str):
                    raise CatalogUnavailable("resposta model/list do Codex inválida")
                # The native picker can fall back to bundled data. Rows with account
                # access-program metadata carry evidence from the provider catalog.
                program = item.get("availableAccessPrograms")
                if (
                    item.get("hidden") is not False
                    or not isinstance(program, dict)
                    or not isinstance(program.get("cyber"), list)
                ):
                    continue
                levels = item.get("supportedReasoningEfforts", [])
                if not isinstance(levels, list):
                    raise CatalogUnavailable("níveis model/list do Codex inválidos")
                efforts = frozenset(
                    effort["reasoningEffort"]
                    for effort in levels
                    if isinstance(effort, dict)
                    and isinstance(effort.get("reasoningEffort"), str)
                )
                models.append(Model(item["model"], efforts))

            cursor = page["nextCursor"]
            if cursor is None:
                if models:
                    return models
                raise CatalogUnavailable(
                    "model/list do Codex sem evidência de acesso da conta"
                )
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise CatalogUnavailable(
                    "cursor model/list do Codex inválido ou repetido"
                )
            cursors.add(cursor)
            params["cursor"] = cursor


async def _codex_rate_limits(project: Path, executable: str) -> dict[str, Any]:
    async with asyncio.timeout(_TIMEOUT), _codex_rpc(project, executable) as request:
        return await request("account/rateLimits/read", {})


def codex_quota(project: Path) -> dict[str, object]:
    """Report only the generic launch bucket, without account or credit metadata."""
    executable = shutil.which("codex")
    if executable is None:
        raise CatalogUnavailable("CLI codex ausente do PATH no host")
    try:
        response = asyncio.run(
            _codex_rate_limits(project, str(Path(executable).resolve()))
        )
        buckets = response.get("rateLimitsByLimitId")
        bucket = buckets.get("codex") if isinstance(buckets, dict) else None
        if bucket is None:
            candidate = response.get("rateLimits")
            if isinstance(candidate, dict) and candidate.get("limitId") in (
                None,
                "codex",
            ):
                bucket = candidate
        windows = []
        if isinstance(bucket, dict):
            for field in ("primary", "secondary"):
                window = bucket.get(field)
                if window is None:
                    continue
                if not isinstance(window, dict) or type(
                    window.get("usedPercent")
                ) not in (
                    int,
                    float,
                ):
                    raise ValueError
                windows.append(window)
        if not windows:
            raise ValueError
        exhausted = [window for window in windows if window["usedPercent"] >= 100]
        resets = [
            datetime.fromtimestamp(window["resetsAt"], UTC)
            for window in exhausted
            if type(window.get("resetsAt")) is int
        ]
    except (OSError, ValueError, OverflowError, RecursionError, TimeoutError):
        raise CatalogUnavailable(
            "limite padrão do Codex indisponível ou incompatível"
        ) from None
    return {
        "agent": "codex",
        "source": "runtime",
        "exhausted": bool(exhausted),
        "renews_at": max(resets).isoformat() if resets else None,
    }


def _opencode_catalog(project: Path, executable: str) -> list[Model]:
    # The tested OpenCode CLI lists local credential kinds without returning secrets.
    # A public Go catalog (including free models) cannot establish a connection.
    auth = _run(project, [executable, "auth", "list", "--pure"], "OpenCode Go")
    auth_lines = _ANSI.sub("", auth.stdout + "\n" + auth.stderr).splitlines()
    if not any(_GO_AUTH.fullmatch(line) for line in auth_lines):
        raise CatalogUnavailable(
            "conexão OpenCode Go não verificada pela CLI instalada"
        )
    result = _run(
        project,
        [executable, "models", "opencode-go", "--verbose", "--pure"],
        "OpenCode Go",
    )
    models: list[Model] = []
    decoder = json.JSONDecoder()
    remaining = result.stdout.strip()
    while remaining:
        selector, _, body = remaining.partition("\n")
        selector = selector.strip()
        item, end = decoder.raw_decode(body.lstrip())
        if (
            not _GO_MODEL.fullmatch(selector)
            or not isinstance(item, dict)
            or item.get("id") != selector.removeprefix("opencode-go/")
            or item.get("providerID") != "opencode-go"
        ):
            raise CatalogUnavailable("formato do catálogo OpenCode Go incompatível")
        variants = item.get("variants", {})
        if not isinstance(variants, dict):
            raise CatalogUnavailable("variantes do catálogo OpenCode Go inválidas")
        models.append(Model(selector, frozenset(variants)))
        remaining = body.lstrip()[end:].strip()
    return models


async def _claude_catalog(project: Path, executable: str) -> list[Model]:
    try:
        sdk = importlib.import_module("claude_agent_sdk")
    except ImportError:
        raise CatalogUnavailable(
            "Claude Agent SDK ausente ou incompatível. Catálogo público do Claude Code sem prova de acesso"
        ) from None

    status = _run(project, [executable, "auth", "status", "--json"], "Claude Code")
    auth = json.loads(status.stdout)
    if not isinstance(auth, dict) or auth.get("loggedIn") is not True:
        raise CatalogUnavailable("Claude Code sem conta verificável neste contexto")

    try:
        options = sdk.ClaudeAgentOptions(
            cwd=project,
            cli_path=executable,
            setting_sources=["user", "project", "local"],
            settings='{"disableAllHooks":true}',
            tools=[],
            extra_args={"strict-mcp-config": None, "no-session-persistence": None},
        )
        async with sdk.ClaudeSDKClient(options) as client:
            result = await client.get_server_info()
    except (AttributeError, TypeError):
        raise CatalogUnavailable("versão do Claude Agent SDK incompatível") from None
    except sdk.ClaudeSDKError:
        raise CatalogUnavailable(
            "Claude Agent SDK não confirmou o catálogo da conta"
        ) from None

    if (
        not isinstance(result, dict)
        or not result.get("account")
        or not isinstance(result.get("models"), list)
    ):
        raise CatalogUnavailable("Claude Agent SDK sem evidência de conta ou catálogo")
    models: list[Model] = []
    for item in result["models"]:
        if (
            isinstance(item, dict)
            and isinstance(item.get("value"), str)
            and item["value"] != "default"
        ):
            levels = item.get("supportedEffortLevels", [])
            if not isinstance(levels, list):
                raise CatalogUnavailable("níveis do Claude Agent SDK inválidos")
            efforts = frozenset(level for level in levels if isinstance(level, str))
            models.append(Model(item["value"], efforts))
    return models


async def _query_sdk(project: Path, executable: str, agent: str) -> list[Model]:
    async with asyncio.timeout(_TIMEOUT):
        if agent == "codex":
            return await _codex_catalog(project, executable)
        return await _claude_catalog(project, executable)


def provider_catalog(project: Path, agent: str) -> list[Model]:
    """Ask the installed provider in the launch cwd and current account context."""
    if agent not in {"codex", "claude", "opencode"}:
        raise CatalogUnavailable("agente sem integração de catálogo")
    resolved = shutil.which(agent)
    if resolved is None:
        raise CatalogUnavailable(f"CLI {agent} ausente do PATH no host")
    executable = str(Path(resolved).resolve())
    try:
        if agent == "opencode":
            models = _opencode_catalog(project, executable)
        else:
            models = asyncio.run(_query_sdk(project, executable, agent))
    except CatalogUnavailable:
        raise
    except (OSError, ValueError, RecursionError, TimeoutError):
        raise CatalogUnavailable(
            f"catálogo de {agent} indisponível ou incompatível"
        ) from None
    if not models:
        raise CatalogUnavailable(f"catálogo de {agent} sem modelos verificáveis")
    return models
