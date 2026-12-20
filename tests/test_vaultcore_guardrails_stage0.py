from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres, find_pg_bin
from benchmarks.guardrails.vaultcore_guardrails.oracle import run_stage0_oracle

ROOT = Path(__file__).resolve().parent.parent
BASE_DIR = ROOT / "benchmarks" / "guardrails" / "vaultcore_guardrails" / "base"
TSCHECK = ROOT / "tooling" / "tscheck"

pytestmark = pytest.mark.skipif(
    find_pg_bin("initdb") is None,
    reason="PostgreSQL 16 binaries (initdb/pg_ctl) not installed",
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(base_url: str, proc: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"Server exited early with code {proc.returncode}")
        try:
            with urllib.request.urlopen(f"{base_url}/readyz", timeout=1.0) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.2)
    raise AssertionError("Server did not become ready in time")


def test_python_guardrails_base_live_pg16(tmp_path: Path) -> None:
    ws = tmp_path / "py_base"
    shutil.copytree(BASE_DIR / "python", ws)
    with EphemeralPostgres() as db_url:
        port = _free_port()
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PORT": str(port)}
        t = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ws, env=env, capture_output=True, text=True)
        assert t.returncode == 0, t.stdout + t.stderr

        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ws,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)
            report = run_stage0_oracle(base_url, "stage0-secret")
            assert report["passed"] == report["total"], report
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def test_typescript_guardrails_base_live_pg16(tmp_path: Path) -> None:
    ws = tmp_path / "ts_base"
    shutil.copytree(BASE_DIR / "typescript", ws)
    nm = TSCHECK / "node_modules"
    assert nm.is_dir(), f"Run npm --prefix tooling/tscheck ci ({nm} missing)"
    ws_nm = ws / "node_modules"
    if not ws_nm.exists():
        ws_nm.symlink_to(nm, target_is_directory=True)

    node_bin = shutil.which("node")
    assert node_bin is not None
    tsc_js = ws_nm / "typescript" / "bin" / "tsc"
    chk = subprocess.run([node_bin, str(tsc_js), "--noEmit", "--strict"], cwd=ws, capture_output=True, text=True)
    assert chk.returncode == 0, chk.stdout + chk.stderr

    with EphemeralPostgres() as db_url:
        port = _free_port()
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PORT": str(port)}
        ts_node_js = ws_nm / "ts-node" / "dist" / "bin.js"
        proc = subprocess.Popen(
            [node_bin, str(ts_node_js), "--transpile-only", "src/server.ts"],
            cwd=ws,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)
            test_res = subprocess.run([node_bin, str(ws / "tests" / "test_base.cjs")], cwd=ws, env={**env, "TEST_URL": base_url}, capture_output=True, text=True)
            assert test_res.returncode == 0, test_res.stdout + test_res.stderr
            report = run_stage0_oracle(base_url, "stage0-secret")
            assert report["passed"] == report["total"], report
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def test_skylang_guardrails_base_live_pg16(tmp_path: Path) -> None:
    ws = tmp_path / "sky_base"
    shutil.copytree(BASE_DIR / "skylang", ws)
    dist = ws / "dist"

    chk = subprocess.run([sys.executable, "-m", "skylang.cli", "check", str(ws / "main.lx")], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stdout + chk.stderr

    bld = subprocess.run([sys.executable, "-m", "skylang.cli", "build", str(ws / "main.lx"), "--out", str(dist)], capture_output=True, text=True)
    assert bld.returncode == 0, bld.stdout + bld.stderr

    nm = TSCHECK / "node_modules"
    assert nm.is_dir(), f"Run npm --prefix tooling/tscheck ci ({nm} missing)"
    for nm_target in (ws / "node_modules", dist / "node_modules"):
        if not nm_target.exists():
            nm_target.symlink_to(nm, target_is_directory=True)

    node_bin = shutil.which("node")
    assert node_bin is not None
    ts_node_js = dist / "node_modules" / "ts-node" / "dist" / "bin.js"

    with EphemeralPostgres() as db_url:
        port = _free_port()
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PORT": str(port)}
        proc = subprocess.Popen(
            [node_bin, str(ts_node_js), "--transpile-only", "--project", "tsconfig.json", "server.ts"],
            cwd=dist,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)
            test_res = subprocess.run([node_bin, str(ws / "tests" / "test_base.cjs")], cwd=ws, env={**env, "TEST_URL": base_url}, capture_output=True, text=True)
            assert test_res.returncode == 0, test_res.stdout + test_res.stderr

            report = run_stage0_oracle(base_url, "stage0-secret")
            assert report["passed"] == report["total"], report
        finally:
            proc.terminate()
            proc.wait(timeout=5)
