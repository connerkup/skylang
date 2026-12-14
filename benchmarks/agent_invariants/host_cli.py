"""Run a fresh headless session with an installed subscription CLI."""

from dataclasses import replace
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

from .agents import AgentRequest, AgentResult, _result_payload, _transcript
from .toolchain import host_command, host_environment
from .workspace import IsolationError, outside_repo

DRIVERS = ("codex", "claude", "agy")
RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "start_command": {"type": "array", "items": {"type": "string"}},
        "tests_passed": {"type": ["boolean", "null"]},
    },
    "required": ["start_command", "tests_passed"],
    "additionalProperties": False,
}
_EXTRA_ARGS = {
    "codex": r"--config=model_reasoning_effort=(minimal|low|medium|high|xhigh)",
    "claude": r"--effort=(low|medium|high|xhigh|max)",
    "agy": r"--effort=(none|low|medium|high|xhigh|max)",
}


def _check_ci(binary: Path | None) -> None:
    if ("CI" in os.environ or "GITHUB_ACTIONS" in os.environ) and binary is None:
        raise ValueError("CI may not execute a subscription CLI; test with an explicit Python shim")


def _prompt(request: AgentRequest) -> str:
    primer = "skylang_primer.md" if request.arm == "skylang" else "implementation.md"
    task = ("Implement SPEC.md." if request.phase == 1 else
            "Read SPEC.md and PHASE2_SPEC.md and evolve the existing service.")
    return (
        f"Assigned language: {request.arm}. Trial mode: {request.mode}. {task} Read {primer}. "
        "Run your own tests. Use only the workspace and installed tools. Keep session history and "
        "logs out of the workspace. Return your final response as a JSON object with "
        'a nonempty argv array "start_command" and "tests_passed" set to true, false, or null.'
    )


def _driver_args(driver: str, workspace: Path, temporary: Path, model: str | None,
                 extra_args: tuple[str, ...], prompt: str) -> tuple[list[str], str]:
    schema = json.dumps(RESULT_SCHEMA, separators=(",", ":"))
    if driver in {"codex", "agy"}:
        schema_file = temporary / "result.schema.json"
        schema_file.write_text(schema, encoding="utf-8")
    if driver == "codex":
        args = [
            "exec", "--cd", str(workspace), "--skip-git-repo-check", "--sandbox", "workspace-write",
            "--ephemeral", "--ignore-user-config", "--ignore-rules", "--json",
            "-c", 'web_search="disabled"', "--output-schema", str(schema_file),
            "--output-last-message", str(temporary / "last-message.json"),
        ]
        if sys.platform == "win32":
            args.extend(["-c", 'windows.sandbox="unelevated"'])
        model_args = ["-m", model] if model else []
        return [*args, *model_args, *extra_args, "-"], prompt
    if driver == "claude":
        mcp = temporary / "mcp.json"
        mcp.write_text('{"mcpServers":{}}', encoding="utf-8")
        args = [
            "-p", "--output-format", "json", "--no-session-persistence", "--no-chrome",
            "--disable-slash-commands", "--disallowedTools", "WebFetch", "WebSearch",
            "--strict-mcp-config", "--mcp-config", str(mcp), "--setting-sources=",
            "--permission-mode", "acceptEdits", "--json-schema", schema,
        ]
        if sys.platform == "linux":
            settings = temporary / "settings.json"
            settings.write_text(json.dumps({"sandbox": {"enabled": True, "allowUnsandboxedCommands": False,
                                                        "failIfUnavailable": True}}), encoding="utf-8")
            args.extend(["--settings", str(settings)])
        model_args = ["--model", model] if model else []
        return [*args, *model_args, *extra_args], prompt
    settings = temporary / "settings.json"
    settings.write_text(json.dumps({"permissions": {"deny": ["read_url(*)", "execute_url(*)", "mcp(*)"]}}),
                        encoding="utf-8")
    args = [
        "--output-format", "json", "--json-schema", str(schema_file), "--disable-slash-commands",
        "--sandbox", "--mode", "auto", "--log-file", str(temporary / "agy.log"), "--settings", str(settings),
    ]
    model_args = ["--model", model] if model else []
    return [*args, *model_args, *extra_args, "-p", prompt], ""


def _object(value: object) -> dict:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def _parse(driver: str, stdout: str, stderr: str, temporary: Path) -> AgentResult:
    try:
        if driver == "codex":
            terminal = {}
            for line in stdout.splitlines():
                if line.strip():
                    event = _object(line)
                    if event.get("type") in {"turn.completed", "turn.failed"}:
                        terminal = event
            if terminal.get("type") != "turn.completed":
                raise ValueError("Missing successful Codex turn.completed event")
            envelope = terminal
            result = (temporary / "last-message.json").read_text(encoding="utf-8")
        else:
            envelope = _object(stdout)
            if envelope.get("is_error") or (envelope.get("subtype") not in (None, "success")
                                           or envelope.get("status") not in (None, "SUCCESS")):
                raise ValueError(f"{driver} reported an unsuccessful session")
            result = envelope.get("structured_output")
            if result is None:
                result = envelope.get("result" if driver == "claude" else "response")
        payload = _object(result)
        usage = _object(envelope["usage"]) if envelope.get("usage") is not None else {}
        payload = {
            "start_command": payload["start_command"],
            "tests_passed": payload["tests_passed"],
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cost_usd": envelope.get("total_cost_usd", envelope.get("cost_usd", usage.get("cost_usd"))),
        }
    except (KeyError, ValueError, OSError) as error:
        return AgentResult(stdout=stdout, stderr=stderr, error=f"Invalid {driver} result: {error}")
    return _result_payload(payload, stdout, stderr)


class HostCliAdapter:
    def __init__(self, driver: str, tools: dict[str, str], *, model: str | None = None, timeout: float = 1800,
                 extra_args: tuple[str, ...] = (), cli_binary: Path | None = None) -> None:
        if driver not in DRIVERS:
            raise ValueError(f"Unknown host CLI: {driver}")
        if timeout <= 0 or not math.isfinite(timeout):
            raise ValueError("--agent-timeout must be positive and finite")
        if model and (model.startswith("-") or "\0" in model):
            raise ValueError("Invalid model name")
        if any(not re.fullmatch(_EXTRA_ARGS[driver], arg) for arg in extra_args):
            raise ValueError(f"Unsupported --cli-extra-arg for {driver}; only the reasoning effort can be overridden")
        _check_ci(cli_binary)
        self.driver = driver
        self.model = model
        self.timeout = timeout
        self.extra_args = extra_args
        self.tools = tools.copy()
        self.cli_binary = None
        if cli_binary is not None:
            shim = outside_repo(cli_binary)
            if shim.suffix.lower() != ".py" or not shim.is_file():
                raise ValueError("--cli-binary is test-only and must point to an external Python shim (.py)")
            self.cli_binary = shim

    def invoke(self, request: AgentRequest) -> AgentResult:
        _check_ci(self.cli_binary)
        workspace = outside_repo(request.workspace)
        env = host_environment(self.tools, cli=True)
        temp_root = outside_repo(Path(gettempdir()))
        if temp_root.is_relative_to(workspace):
            raise IsolationError("CLI metadata must be outside the agent workspace")
        with TemporaryDirectory(prefix="stage1-cli-", dir=temp_root) as directory:
            temporary = outside_repo(Path(directory))
            if temporary.is_relative_to(workspace) or workspace.is_relative_to(temporary):
                raise IsolationError("CLI metadata must be outside the agent workspace")
            args, stdin = _driver_args(self.driver, workspace, temporary, self.model, self.extra_args, _prompt(request))
            try:
                if self.cli_binary is None:
                    command = host_command([self.driver], env["PATH"])
                else:
                    if self.cli_binary.is_relative_to(workspace):
                        raise IsolationError("The CLI shim must be outside the agent workspace")
                    python = outside_repo(Path(sys._base_executable))
                    command = [str(python), "-I", str(self.cli_binary)]
                proc = subprocess.run([*command, *args], cwd=workspace, env=env,
                                      input=stdin.encode("utf-8"), capture_output=True, timeout=self.timeout)
            except subprocess.TimeoutExpired as error:
                result = _parse(self.driver, _transcript(error.stdout), _transcript(error.stderr), temporary)
                return replace(result, error="Agent timed out")
            except OSError as error:
                return AgentResult(error=f"Could not launch {self.driver}: {error}")
            result = _parse(self.driver, _transcript(proc.stdout), _transcript(proc.stderr), temporary)
            return replace(result, error=f"Agent exited {proc.returncode}") if proc.returncode else result
