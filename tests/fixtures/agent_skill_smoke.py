"""Exercise an installed client's native skill path against a local fixture transport."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

CANARY = "engineering-harness-native-skill-a4d71e"
SKILL = "session-recovery"
DEMAND = "Corrija o filtro de usuários inativos."
BOOTSTRAP_POINTER = "harness session discover"


def claude_stream(model: str) -> bytes:
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 0},
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "fixture acknowledged"},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": 2},
        },
        {"type": "message_stop"},
    ]
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
    ).encode()


def openai_stream(model: str, delta: dict[str, Any], reason: str) -> bytes:
    choices = [
        {"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None},
        {"index": 0, "delta": {}, "finish_reason": reason},
    ]
    chunks = [
        {
            "id": "chatcmpl_fixture",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": model,
            "choices": [choice],
        }
        for choice in choices
    ]
    return (
        "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
        + "data: [DONE]\n\n"
    ).encode()


def verify(agent: str, executable: str, harness: str, bootstrap: bool = False) -> None:
    observed: set[str] = set()

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            observed.add(f"request:{self.path.split('?')[0]}")
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            model = request.get("model", "fixture")
            messages = request.get("messages", [])
            if bootstrap and BOOTSTRAP_POINTER in json.dumps(request):
                observed.add("global-pointer")
            if self.path.startswith("/v1/messages"):
                if CANARY in json.dumps(messages):
                    observed.add("native-content")
                response = claude_stream(model)
            elif self.path == "/v1/chat/completions":
                if bootstrap or any(
                    message.get("role") == "tool" and CANARY in json.dumps(message)
                    for message in messages
                ):
                    observed.add("native-content")
                    response = openai_stream(
                        model, {"content": "fixture acknowledged"}, "stop"
                    )
                else:
                    skill = next(
                        (
                            tool["function"]
                            for tool in request.get("tools", [])
                            if tool.get("function", {}).get("name") == "skill"
                        ),
                        None,
                    )
                    if skill is None:
                        response = openai_stream(
                            model, {"content": "native tool missing"}, "stop"
                        )
                    else:
                        observed.add("native-tool")
                        properties = skill.get("parameters", {}).get("properties", {})
                        key = "id" if "id" in properties else "name"
                        call = {
                            "index": 0,
                            "id": "call_fixture",
                            "type": "function",
                            "function": {
                                "name": "skill",
                                "arguments": json.dumps({key: SKILL}),
                            },
                        }
                        response = openai_stream(
                            model, {"tool_calls": [call]}, "tool_calls"
                        )
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with (
        tempfile.TemporaryDirectory(prefix=f"harness-{agent}-skill-") as directory,
        ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server,
    ):
        root = Path(directory)
        project = root / "project"
        project.mkdir()
        home = root / "home"
        home.mkdir()
        host = f"http://127.0.0.1:{server.server_port}"
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        environment = {"PATH": os.environ["PATH"], "HOME": str(home), "LANG": "C.UTF-8"}
        if bootstrap:
            subprocess.run(
                [harness, "bootstrap", "--client", agent, "--allow-root", str(project)],
                check=True,
                env=environment,
                stdout=subprocess.DEVNULL,
            )
        else:
            subprocess.run(
                [
                    harness,
                    "--project",
                    str(project),
                    "skills",
                    "install",
                    "--agent",
                    agent,
                    SKILL,
                ],
                check=True,
                env=environment,
            )
            skill_file = project / f".{agent}/skills/{SKILL}/SKILL.md"
            with skill_file.open("a") as stream:
                stream.write(f"\nFixture canary: {CANARY}.\n")
        if agent == "codex":
            environment.update(
                HTTP_PROXY="http://127.0.0.1:1",
                HTTPS_PROXY="http://127.0.0.1:1",
                ALL_PROXY="http://127.0.0.1:1",
            )
            result = subprocess.check_output(
                [executable, "debug", "prompt-input", DEMAND],
                cwd=project,
                env=environment,
                text=True,
                timeout=30,
            )
            if BOOTSTRAP_POINTER not in result:
                raise RuntimeError("Codex did not include the global bootstrap pointer")
            print("codex: global bootstrap pointer verified in native prompt context")
            return
        if agent == "claude":
            environment.update(
                ANTHROPIC_BASE_URL=host,
                ANTHROPIC_API_KEY="fixture-only",
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
            )
            command = [
                executable,
                "--print",
                "--no-session-persistence",
                "--verbose",
                "--output-format",
                "stream-json",
                "--tools",
                "Skill,Read",
                "--",
                DEMAND if bootstrap else f"/{SKILL}",
            ]
        else:
            subprocess.run(
                [
                    "git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "commit",
                    "--allow-empty",
                    "-qm",
                    "fixture",
                ],
                cwd=project,
                env=environment,
                check=True,
            )
            config = {
                "share": "disabled",
                "snapshot": False,
                "permission": {"*": "deny", "skill": "allow"},
                "provider": {
                    "harness-fixture": {
                        "npm": "@ai-sdk/openai-compatible",
                        "name": "Harness fixture",
                        "options": {"baseURL": f"{host}/v1", "apiKey": "fixture-only"},
                        "models": {
                            "test": {"name": "Skill fixture", "tool_call": True}
                        },
                    }
                },
            }
            (project / "opencode.json").write_text(json.dumps(config))
            environment.update(
                OPENCODE_DISABLE_MODELS_FETCH="true",
                OPENCODE_DISABLE_FFF="true",
                OPENCODE_EXPERIMENTAL_DISABLE_FILEWATCHER="true",
                npm_config_fetch_retries="0",
            )
            command = [
                executable,
                "run",
                "--pure",
                "--print-logs",
                "--log-level",
                "DEBUG",
                "--format",
                "json",
                "--model",
                "harness-fixture/test",
                DEMAND if bootstrap else f"Load the native project skill {SKILL}.",
            ]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = subprocess.run(
                command,
                cwd=project,
                env=environment,
                timeout=45,
                capture_output=True,
                text=True,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            diagnostic = (error.stderr or b"").decode(errors="replace")
            raise RuntimeError(
                f"{agent}: timeout, native events={sorted(observed)}\n{diagnostic[-2500:]}"
            ) from None
        finally:
            server.shutdown()
            thread.join()
        expected = "global-pointer" if bootstrap else "native-content"
        if result.returncode or expected not in observed:
            raise RuntimeError(
                f"{agent}: exit={result.returncode}, native events={sorted(observed)}\n"
                f"{result.stdout[-1200:]}\n{result.stderr[-1200:]}"
            )
        version = subprocess.check_output(
            [executable, "--version"], env=environment, cwd=project, text=True
        )
        verified = "global bootstrap pointer" if bootstrap else "native skill"
        print(f"{agent} {version.strip()}: {verified} verified in native client")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("agent", choices=["codex", "claude", "opencode"])
    parser.add_argument("executable", type=lambda value: str(Path(value).resolve()))
    parser.add_argument("--bootstrap", action="store_true")
    args = parser.parse_args()
    harness_executable = shutil.which("harness")
    if harness_executable is None:
        parser.error("Run this script with uv run --locked python.")
    if args.agent == "codex" and not args.bootstrap:
        parser.error(
            "Codex requires --bootstrap for its local prompt-input diagnostic."
        )
    verify(args.agent, args.executable, harness_executable, args.bootstrap)
