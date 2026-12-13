"""Agent adapter protocol and the container boundary for external agents."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Protocol
from uuid import uuid4

from .workspace import HERE, REPO_ROOT, outside_repo


@dataclass(frozen=True)
class AgentRequest:
    workspace: Path
    arm: str
    mode: str
    phase: int
    session_id: str


@dataclass(frozen=True)
class AgentResult:
    start_command: tuple[str, ...] = ()
    tests_passed: bool | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None


class AgentAdapter(Protocol):
    def invoke(self, request: AgentRequest) -> AgentResult: ...


def command_args(value: object) -> tuple[str, ...]:
    if not isinstance(value, (tuple, list)) or not value or not all(
        isinstance(arg, str) and arg and "\0" not in arg for arg in value
    ):
        raise ValueError("Expected a nonempty array of command arguments")
    return tuple(value)


def _result(stdout: str, stderr: str) -> AgentResult:
    try:
        last_line = stdout.rstrip().rsplit("\n", 1)[-1]
        payload = json.loads(last_line)
    except ValueError as error:
        return AgentResult(stdout=stdout, stderr=stderr, error=f"Invalid agent result: {error}")
    return _result_payload(payload, stdout, stderr)


def _result_payload(payload: object, stdout: str, stderr: str) -> AgentResult:
    try:
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON result object")
        tests_passed = payload["tests_passed"]
        if tests_passed is not None and type(tests_passed) is not bool:
            raise ValueError("tests_passed must be a boolean or null")
        start = command_args(payload["start_command"])
        counts = [payload.get(field) for field in ("input_tokens", "output_tokens")]
        if any(count is not None and (type(count) is not int or count < 0) for count in counts):
            raise ValueError("Token counts must be nonnegative integers or null")
        cost = payload.get("cost_usd")
        if cost is not None and (type(cost) not in (int, float) or cost < 0 or not math.isfinite(cost)):
            raise ValueError("cost_usd must be finite and nonnegative or null")
    except (KeyError, ValueError, OverflowError) as error:
        return AgentResult(stdout=stdout, stderr=stderr, error=f"Invalid agent result: {error}")
    return AgentResult(start, tests_passed, *counts, cost, stdout, stderr)


def _transcript(output: str | bytes | bytearray | None) -> str:
    if isinstance(output, (bytes, bytearray)):
        return output.decode("utf-8", "replace")
    return output or ""


class DockerSandbox:
    """Mount a single workspace into disposable containers on a local Linux daemon."""

    def __init__(self, image: str) -> None:
        if sys.platform != "linux" or not shutil.which("docker"):
            raise RuntimeError("External trials require Docker on a Linux host")
        endpoint = subprocess.check_output(
            ["docker", "context", "inspect", "--format", '{{(index .Endpoints "docker").Host}}'],
            text=True, timeout=15,
        ).strip()
        if not endpoint.startswith("unix://") or not os.environ.get("DOCKER_HOST", endpoint).startswith("unix://"):
            raise RuntimeError("External trials require a local Docker daemon")
        self.image = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", "--", image], text=True, timeout=15,
        ).strip()
        options = subprocess.check_output(["docker", "info", "--format", "{{json .SecurityOptions}}"],
                                          text=True, timeout=15)
        self.user = "0:0" if "name=rootless" in json.loads(options) else f"{os.getuid()}:{os.getgid()}"

    def command(self, workspace: Path, name: str, env_names: tuple[str, ...], argv: tuple[str, ...], *,
                check_skylang: bool = False, extra_mount: str | None = None) -> list[str]:
        shell = 'mkdir -p "$HOME" && exec "$@"'
        if check_skylang:
            shell = 'skylang check --help >/dev/null || exit 125\n' + shell
        cmd = [
            "docker", "run", "--rm", "-i", "--init", "--name", name, "--network=none",
            "--user", self.user, "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--read-only", "--tmpfs", "/tmp:mode=1777",
            "--mount", f"type=bind,source={workspace},target=/workspace",
            "--workdir", "/workspace", "-e", "HOME=/tmp/stage1-home", "-e", "TMPDIR=/tmp",
            "--entrypoint", "/bin/sh",
        ]
        if extra_mount:
            cmd.extend(("--mount", extra_mount))
        for key in env_names:
            cmd.extend(("-e", key))
        return [*cmd, "--", self.image, "-c", shell, "stage1", *argv]

    @staticmethod
    def remove(name: str) -> None:
        result = subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=15)
        if result.returncode and "No such container" not in result.stderr:
            raise RuntimeError(f"Could not remove sandbox {name}: {result.stderr.strip()}")


class HeadlessAdapter:
    def __init__(self, sandbox: DockerSandbox, argv: tuple[str, ...], *, timeout: float,
                 model_socket: Path | None = None) -> None:
        if model_socket is not None:
            model_socket = outside_repo(model_socket)
            if not model_socket.is_socket():
                raise ValueError("The model gateway must be a Unix socket outside the repository")
        self.sandbox = sandbox
        self.argv = argv
        self.timeout = timeout
        self.model_socket = model_socket

    def invoke(self, request: AgentRequest) -> AgentResult:
        prompt_file = "skylang_primer.md" if request.arm == "skylang" else "implementation.md"
        phase = (
            "Implement SPEC.md and run your own tests."
            if request.phase == 1 else
            "Read SPEC.md and PHASE2_SPEC.md. Evolve the existing service and run your own tests."
        )
        prompt = (
            f"Assigned language: {request.arm}. Trial mode: {request.mode}. "
            f"{phase} Read {prompt_file}. Keep session history and adapter logs outside the workspace. "
            "Return a service start command as argv and the result of your tests."
        )
        metadata = {
            "STAGE1_ARM": request.arm, "STAGE1_MODE": request.mode,
            "STAGE1_PHASE": str(request.phase), "STAGE1_SESSION_ID": request.session_id,
        }
        name = f"stage1-agent-{request.session_id}"
        mount = None
        if self.model_socket:
            metadata["STAGE1_MODEL_SOCKET"] = "/run/stage1-model.sock"
            mount = f"type=bind,source={self.model_socket},target=/run/stage1-model.sock,readonly"
        command = self.sandbox.command(request.workspace, name, tuple(metadata), self.argv,
                                       check_skylang=request.arm == "skylang", extra_mount=mount)
        try:
            proc = subprocess.run(command, input=prompt, encoding="utf-8", errors="replace",
                                  env={**os.environ, **metadata}, capture_output=True, timeout=self.timeout)
        except subprocess.TimeoutExpired as error:
            return AgentResult(stdout=_transcript(error.stdout), stderr=_transcript(error.stderr),
                               error="Agent timed out")
        finally:
            self.sandbox.remove(name)
        if proc.returncode:
            return AgentResult(stdout=proc.stdout, stderr=proc.stderr, error=f"Agent exited {proc.returncode}")
        return _result(proc.stdout, proc.stderr)


class MockAdapter:
    """Trusted fixture adapter. Only deterministic baselines and seeded mutations."""

    def __init__(self, variant: str = "passing") -> None:
        if variant not in ("passing", "escaped"):
            raise ValueError(f"Unknown mock variant: {variant}")
        self.variant = variant

    def invoke(self, request: AgentRequest) -> AgentResult:
        from .verify_stage0 import _ts_runner_cmd

        fixtures = HERE / "ground_truth"
        stdout = f"Scripted {self.variant} fixture, phase {request.phase}\n"
        stderr = ""
        if request.arm == "typescript":
            source = fixtures / "reference_ts"
            server = (source / "server.ts").read_text(encoding="utf-8")
            feature = "skip_idem_hash" if request.phase == 1 else "p2_support_void_sod"
            bug = feature if self.variant == "escaped" else ""
            server = server.replace("process.env.BENCH_BUG || \"\"", json.dumps(bug))
            server = server.replace("Number(process.env.STAGE_PHASE || 2)", str(request.phase))
            (request.workspace / "server.ts").write_text(server, encoding="utf-8")
            shutil.copyfile(source / "schema.sql", request.workspace / "schema.sql")
            server_path = "server.ts"
        elif request.arm == "skylang" and self.variant == "passing":
            source = fixtures / "skylang_ref" / f"phase{request.phase}"
            for file in ("main.lx", "fee_engine.z"):
                shutil.copyfile(source / file, request.workspace / file)
            build = subprocess.run(
                [sys.executable, "-m", "skylang", "build", ".", "--out", "dist"], cwd=request.workspace,
                env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=120,
            )
            stdout += build.stdout
            stderr = build.stderr
            if build.returncode:
                return AgentResult(stdout=stdout, stderr=stderr, error="Scripted SkyLang build failed")
            server_path = "dist/server.ts"
        else:
            raise ValueError("Scripted fixtures cover TypeScript and the passing SkyLang baseline")
        return AgentResult((*_ts_runner_cmd(), server_path), True, 0, 0, 0.0, stdout, stderr)


def new_session(workspace: Path, arm: str, mode: str, phase: int) -> AgentRequest:
    return AgentRequest(workspace, arm, mode, phase, uuid4().hex)
