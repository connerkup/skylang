"""Run submitted services against a private database and collect process output."""

from contextlib import ExitStack
from pathlib import Path
import os
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
import time
from urllib.error import URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4

from .agents import DockerSandbox
from .toolchain import host_command, host_environment
from .workspace import HERE, outside_repo, snapshot_submission

HTTP = build_opener(ProxyHandler({}))


def _port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _wait_ready(base_url: str, proc: subprocess.Popen, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Service exited before readiness ({proc.returncode})")
        try:
            with HTTP.open(f"{base_url}/readyz", timeout=1) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(0.1)
    raise RuntimeError("Service readiness timed out")


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


class Service:
    def __init__(self, sandbox: DockerSandbox | None = None, *, ready_timeout: float = 60,
                 host_tools: dict[str, str] | None = None) -> None:
        if sandbox is not None and host_tools is not None:
            raise ValueError("Choose a Docker sandbox or a host toolchain")
        self.sandbox = sandbox
        self.ready_timeout = ready_timeout
        self.host_tools = host_tools

    def evaluate(self, workspace: Path, start_command: tuple[str, ...], database: str, check) -> dict:
        """Run a hidden check in a disposable snapshot of the agent's submission."""
        secret = secrets.token_hex(32)
        report: dict = {"stdout": "", "stderr": "", "startup_error": None}
        with ExitStack() as stack:
            snapshot = outside_repo(Path(stack.enter_context(TemporaryDirectory(prefix="stage1-service-"))))
            snapshot_submission(workspace, snapshot)
            env = {"DATABASE_URL": database, "JWT_SECRET": secret, "PORT": str(_port())}
            command = list(start_command)
            name = None
            if self.sandbox is None:
                if self.host_tools is not None:
                    env = {**host_environment(self.host_tools), **env}
                else:
                    from .verify_stage0 import _node_env

                    env = _node_env(env)
                base_url = f"http://127.0.0.1:{env['PORT']}"
            else:
                from .transport import relay

                bridge = outside_repo(Path(stack.enter_context(TemporaryDirectory(prefix="stage1-relay-"))))
                (bridge / "transport.py").write_bytes((HERE / "transport.py").read_bytes())
                parsed = urlsplit(database)
                target = (parsed.hostname, parsed.port)
                stack.enter_context(relay(str(bridge / "pg.sock"), target))
                address = stack.enter_context(relay(("127.0.0.1", 0), str(bridge / "http.sock")))
                base_url = f"http://127.0.0.1:{address[1]}"
                pg_port = "15432"
                credentials = parsed.netloc.rsplit("@", 1)[0]
                env["DATABASE_URL"] = urlunsplit(parsed._replace(netloc=f"{credentials}@127.0.0.1:{pg_port}"))
                env["PORT"] = "3000"
                name = f"stage1-service-{uuid4().hex}"
                command = self.sandbox.command(
                    snapshot, name, tuple(env),
                    ("python3", "-I", "/run/stage1-bridge/transport.py", env["PORT"], pg_port, *start_command),
                    extra_mount=f"type=bind,source={bridge},target=/run/stage1-bridge",
                )
                env = {**os.environ, **env}

            stdout = stack.enter_context(TemporaryFile(mode="w+b"))
            stderr = stack.enter_context(TemporaryFile(mode="w+b"))
            proc = None
            try:
                try:
                    if self.host_tools is not None:
                        command = host_command(command, env["PATH"], cwd=snapshot)
                    proc = subprocess.Popen(command, cwd=snapshot, env=env, stdin=subprocess.DEVNULL,
                                            stdout=stdout, stderr=stderr)
                    _wait_ready(base_url, proc, self.ready_timeout)
                except (OSError, RuntimeError, ValueError) as error:
                    report["startup_error"] = str(error)
                else:
                    report["result"] = check(base_url, secret)
            finally:
                if name is not None:
                    self.sandbox.remove(name)
                if proc is not None:
                    _stop(proc)
                for key, stream in (("stdout", stdout), ("stderr", stderr)):
                    stream.seek(0)
                    report[key] = stream.read().decode("utf-8", "replace")
        return report
