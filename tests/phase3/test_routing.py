import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from harness import routing_catalog
from harness.project import HarnessError
from harness.routing import (
    Model,
    Route,
    RouteAlternative,
    RouteNotConfigured,
    RouteUnavailable,
    provider_catalog,
    resolve_route,
)
from harness.routing_catalog import CatalogUnavailable


@pytest.fixture
def policy(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    def write(*, local=True, **data):
        path = (
            tmp_path / ".harness" / "routing.yaml"
            if local
            else tmp_path / "xdg" / "engineering-harness" / "routing.yaml"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump({"schema": 1, **data}))
        return path

    return write


def resolve(project, catalog, *, role="backend", complexity="medium", risk="medium"):
    return resolve_route(
        project,
        role=role,
        complexity=complexity,
        risk=risk,
        available_agents={"codex", "claude", "opencode"},
        catalog=catalog,
    )


def unexpected_catalog(agent):
    pytest.fail(f"Consulta inesperada para {agent}")


def test_project_replaces_entire_specialty_and_inherits_other_roles(tmp_path, policy):
    policy(
        local=False,
        default_agent="claude",
        roles={
            "backend": {
                "primary": {"agent": "codex", "model": "global"},
                "alternatives": [{"agent": "claude"}],
            },
            "frontend": {"primary": {"agent": "claude"}},
        },
    )
    policy(
        roles={
            "backend": {
                "primary": {"agent": "codex", "model": "local", "effort": "high"}
            }
        }
    )
    route = resolve(tmp_path, lambda agent: [Model("local", frozenset({"high"}))])
    assert route == Route("codex", "local", "high")
    assert resolve(tmp_path, unexpected_catalog, role="frontend") == Route(
        "claude", None, None
    )
    with pytest.raises(RouteUnavailable) as error:
        resolve(tmp_path, lambda agent: [Model("global", frozenset({"high"}))])
    assert [candidate.model for candidate in error.value.alternatives] == ["local"]


def test_default_requires_explicit_authority_and_project_can_remove_global_default(
    tmp_path, policy
):
    with pytest.raises(RouteNotConfigured):
        resolve(tmp_path, unexpected_catalog)
    policy(local=False, default_agent="codex")
    assert resolve(tmp_path, unexpected_catalog) == Route("codex", None, None)
    policy(default_agent=None)
    with pytest.raises(RouteNotConfigured):
        resolve(tmp_path, unexpected_catalog)


def test_unavailable_explicit_default_is_not_policy_absence(tmp_path, policy):
    policy(default_agent="not-installed")
    with pytest.raises(RouteUnavailable, match="agente indisponível"):
        resolve(tmp_path, unexpected_catalog)


@pytest.mark.parametrize(
    ("catalog", "diagnostic"),
    [
        (lambda _: [], "catálogo sem modelos"),
        (lambda _: [Model("different", frozenset({"high"}))], "modelo indisponível"),
        (lambda _: [Model("exact", frozenset({"medium"}))], "esforço incompatível"),
        (lambda _: [Model("exact", frozenset())], "esforço incompatível"),
    ],
)
def test_explicit_selector_fails_closed(tmp_path, policy, catalog, diagnostic):
    policy(
        default_agent="claude",
        roles={
            "backend": {
                "primary": {"agent": "codex", "model": "exact", "effort": "high"}
            }
        },
    )
    with pytest.raises(RouteUnavailable, match=diagnostic):
        resolve(tmp_path, catalog)


def test_catalog_failure_can_try_only_configured_alternatives(tmp_path, policy):
    policy(
        roles={
            "backend": {
                "primary": {"agent": "codex", "model": "first"},
                "alternatives": [
                    {"agent": "codex", "model": "second"},
                    {"agent": "claude", "model": "authorized"},
                    {"agent": "opencode", "model": "opencode-go/skipped"},
                ],
            }
        }
    )
    calls = []

    def catalog(agent):
        calls.append(agent)
        if agent == "codex":
            raise TimeoutError("never include raw provider errors")
        return [Model("authorized", frozenset())]

    route = resolve(tmp_path, catalog)
    assert route == Route(
        "claude",
        "authorized",
        None,
        (
            RouteAlternative("codex", "first", None, "catálogo indisponível"),
            RouteAlternative("codex", "second", None, "catálogo indisponível"),
            RouteAlternative(
                "opencode",
                "opencode-go/skipped",
                None,
                "rota anterior selecionada por custo e ordem",
            ),
        ),
    )
    assert calls == ["codex", "claude"]


@pytest.mark.parametrize(
    ("complexity", "risk", "selected"),
    [
        ("low", "low", "opencode"),
        ("high", "low", "codex"),
        ("low", "high", "codex"),
        ("critical", "critical", "codex"),
    ],
)
def test_cost_applies_only_within_complexity_and_risk_limits(
    tmp_path, policy, complexity, risk, selected
):
    policy(
        roles={
            "backend": {
                "primary": {"agent": "codex", "cost": 10},
                "alternatives": [
                    {
                        "agent": "opencode",
                        "cost": 1,
                        "max_complexity": "medium",
                        "max_risk": "low",
                    },
                    {"agent": "claude", "cost": 10},
                ],
            }
        }
    )
    route = resolve(tmp_path, unexpected_catalog, complexity=complexity, risk=risk)
    assert route.agent == selected
    assert len(route.alternatives) == 2


@pytest.mark.parametrize(
    "candidate",
    [
        {"agent": "codex", "model": "--help"},
        {"agent": "opencode", "model": "opencode-go/model#high"},
        {"agent": "codex", "effort": "high"},
        {"agent": "codex", "max_risk": "invalid"},
        {"agent": "codex", "cost": False},
        {"agent": "codex", "cost": -1},
    ],
)
def test_invalid_policy_is_never_a_cli_default(tmp_path, policy, candidate):
    policy(roles={"backend": {"primary": candidate}})
    with pytest.raises(HarnessError) as error:
        resolve(tmp_path, unexpected_catalog)
    assert not isinstance(error.value, RouteNotConfigured)


def test_project_policy_rejects_symlink(tmp_path, policy):
    outside = policy(local=False, default_agent="claude")
    path = policy(default_agent="codex")
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(HarnessError, match="Não foi possível ler"):
        resolve(tmp_path, unexpected_catalog)


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    cli = tmp_path / "codex"
    cli.write_text(
        f"#!{sys.executable}\n"
        + """import json
import os
import sys

assert sys.argv[1:] == ["app-server"]
assert os.getcwd() == os.environ["HARNESS_FIXTURE_CWD"]
mode = os.environ.get("HARNESS_FIXTURE_MODE", "ok")
for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    if method == "initialize":
        result = {}
    elif method == "initialized":
        continue
    elif method == "account/read":
        assert request["params"] == {"refreshToken": False}
        result = {"account": None if mode == "signed-out" else {"type": "chatgpt"}}
    else:
        assert method == "model/list"
        assert request["params"]["includeHidden"] is False
        cursor = request["params"].get("cursor")
        assert cursor in (None, "second-page")
        model = {
            "model": "account-model" if cursor else "public-model",
            "hidden": False,
            "availableAccessPrograms": {"cyber": []} if cursor and mode != "bundled" else None,
            "supportedReasoningEfforts": [
                {"reasoningEffort": "high", "description": "untrusted provider text"}
            ],
        }
        result = {
            "data": [model],
            "nextCursor": "second-page" if not cursor or mode == "cycle" else None,
        }
    print(json.dumps({"method": "ignored/notification", "params": {}}), flush=True)
    print(json.dumps({"id": request["id"], "result": result}), flush=True)
"""
    )
    cli.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HARNESS_FIXTURE_CWD", str(tmp_path))
    return cli


def test_codex_paginates_and_uses_only_account_models(tmp_path, fake_codex):
    assert provider_catalog(tmp_path, "codex") == [
        Model("account-model", frozenset({"high"}))
    ]


@pytest.mark.parametrize(
    ("mode", "diagnostic"),
    [
        ("signed-out", "sem conta"),
        ("bundled", "sem evidência"),
        ("cycle", "cursor .* repetido"),
    ],
)
def test_codex_rejects_unverified_or_incomplete_catalog(
    tmp_path, fake_codex, monkeypatch, mode, diagnostic
):
    monkeypatch.setenv("HARNESS_FIXTURE_MODE", mode)
    with pytest.raises(CatalogUnavailable, match=diagnostic):
        provider_catalog(tmp_path, "codex")


@pytest.mark.parametrize("authorized", [False, True])
def test_opencode_requires_local_go_connection(tmp_path, monkeypatch, authorized):
    cli = str(tmp_path / "opencode")
    monkeypatch.setattr(routing_catalog.shutil, "which", lambda agent: cli)
    queried_models = False

    def run(command, *, cwd, **kwargs):
        nonlocal queried_models
        assert cwd == tmp_path
        assert command[0] == cli
        if command[1:] == ["auth", "list", "--pure"]:
            auth = "\x1b[32m●\x1b[0m  OpenCode Go api\n" if authorized else ""
            return subprocess.CompletedProcess(command, 0, "", auth)
        assert command[1:] == ["models", "opencode-go", "--verbose", "--pure"]
        queried_models = True
        model = {
            "id": "example",
            "providerID": "opencode-go",
            "variants": {"high": {"text": "untrusted provider data"}},
        }
        output = "opencode-go/example\n" + json.dumps(model, indent=2)
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(routing_catalog.subprocess, "run", run)
    if authorized:
        assert provider_catalog(tmp_path, "opencode") == [
            Model("opencode-go/example", frozenset({"high"}))
        ]
    else:
        with pytest.raises(CatalogUnavailable, match="conexão OpenCode Go"):
            provider_catalog(tmp_path, "opencode")
    assert queried_models == authorized


def test_claude_without_sdk_blocks_public_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(
        routing_catalog.shutil, "which", lambda agent: str(tmp_path / "claude")
    )

    def missing_sdk(name):
        assert name == "claude_agent_sdk"
        raise ModuleNotFoundError(name)

    def no_process(*args, **kwargs):
        pytest.fail("SDK ausente dispensa iniciar processo")

    monkeypatch.setattr(routing_catalog.importlib, "import_module", missing_sdk)
    monkeypatch.setattr(routing_catalog.subprocess, "run", no_process)
    with pytest.raises(CatalogUnavailable, match="SDK ausente.*sem prova de acesso"):
        provider_catalog(tmp_path, "claude")


def test_claude_uses_installed_cli_and_runtime_model_efforts(tmp_path, monkeypatch):
    cli = str(tmp_path / "claude")
    monkeypatch.setattr(routing_catalog.shutil, "which", lambda agent: cli)

    def run(command, *, cwd, **kwargs):
        assert cwd == tmp_path
        assert command == [cli, "auth", "status", "--json"]
        return subprocess.CompletedProcess(command, 0, '{"loggedIn": true}', "")

    class Client:
        def __init__(self, options):
            assert options.cwd == tmp_path
            assert options.cli_path == cli
            assert options.tools == []
            assert "no-session-persistence" in options.extra_args

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get_server_info(self):
            return {
                "account": {"subscriptionType": "example"},
                "models": [
                    {"value": "default", "supportedEffortLevels": ["medium"]},
                    {"value": "sonnet", "supportedEffortLevels": ["high"]},
                    {"value": "custom-without-effort"},
                ],
            }

    sdk = SimpleNamespace(ClaudeAgentOptions=SimpleNamespace, ClaudeSDKClient=Client)
    monkeypatch.setattr(routing_catalog.importlib, "import_module", lambda name: sdk)
    monkeypatch.setattr(routing_catalog.subprocess, "run", run)
    assert provider_catalog(tmp_path, "claude") == [
        Model("sonnet", frozenset({"high"})),
        Model("custom-without-effort", frozenset()),
    ]
