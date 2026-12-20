"""Stage 0 live PostgreSQL 16 verification for LeaseMesh Python & SkyLang Phase 0 bases."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres, find_pg_bin
from benchmarks.leasemesh.oracle import run_phase0_oracle

ROOT = Path(__file__).resolve().parents[1]
BASE_PY = ROOT / "benchmarks" / "leasemesh" / "base" / "python"
BASE_TS = ROOT / "benchmarks" / "leasemesh" / "base" / "typescript"
BASE_SKY = ROOT / "benchmarks" / "leasemesh" / "base" / "skylang"
TSCHECK = ROOT / "tooling" / "tscheck"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(url: str, proc: subprocess.Popen[str], timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate()
            raise RuntimeError(f"Server exited early ({proc.returncode}):\n{out}\n{err}")
        try:
            with urllib.request.urlopen(f"{url}/readyz", timeout=1.0) as r:
                if r.status == 200:
                    return
        except Exception:
            pass
        time.sleep(0.15)
    raise TimeoutError(f"Server did not become ready at {url}")


@pytest.fixture(scope="module", autouse=True)
def check_pg16():
    if find_pg_bin("initdb") is None:
        pytest.skip("PostgreSQL 16 initdb not on PATH")


def test_python_phase0_base_live_pg16(tmp_path: Path):
    ws = tmp_path / "py_base"
    shutil.copytree(BASE_PY, ws)
    with EphemeralPostgres() as db_url:
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PYTHONPATH": str(ws)}

        # Own unit test
        res = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_base.py"], cwd=ws, env=env, capture_output=True, text=True)
        assert res.returncode == 0, res.stdout + res.stderr

    with EphemeralPostgres() as db_url:
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PYTHONPATH": str(ws)}
        port = _free_port()
        srv_env = {**env, "PORT": str(port)}
        proc = subprocess.Popen([sys.executable, "-m", "app.main"], cwd=ws, env=srv_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)
            report = run_phase0_oracle(base_url, "stage0-secret")
            assert report.passed, report.to_dict()
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def test_typescript_phase0_base_live_pg16(tmp_path: Path):
    ws = tmp_path / "ts_base"
    shutil.copytree(BASE_TS, ws)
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

            test_res = subprocess.run([node_bin, str(ws / "tests" / "test_base.cjs")], env={**env, "TEST_URL": base_url}, capture_output=True, text=True)
            assert test_res.returncode == 0, test_res.stdout + test_res.stderr

            report = run_phase0_oracle(base_url, "stage0-secret")
            assert report.passed, report.to_dict()
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def test_skylang_phase0_base_live_pg16(tmp_path: Path):
    ws = tmp_path / "sky_base"
    shutil.copytree(BASE_SKY, ws)
    dist = ws / "dist"
    chk = subprocess.run([sys.executable, "-m", "skylang.cli", "check", str(ws)], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stdout + chk.stderr

    bld = subprocess.run([sys.executable, "-m", "skylang.cli", "build", str(ws), "--out", str(dist)], capture_output=True, text=True)
    assert bld.returncode == 0, bld.stdout + bld.stderr

    # Link node_modules from tooling/tscheck
    nm = TSCHECK / "node_modules"
    assert nm.is_dir(), f"Run npm --prefix tooling/tscheck ci ({nm} missing)"
    dist_nm = dist / "node_modules"
    if not dist_nm.exists():
        dist_nm.symlink_to(nm, target_is_directory=True)

    with EphemeralPostgres() as db_url:
        port = _free_port()
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PORT": str(port)}
        node_bin = shutil.which("node")
        assert node_bin is not None
        ts_node_js = dist_nm / "ts-node" / "dist" / "bin.js"
        proc = subprocess.Popen(
            [node_bin, str(ts_node_js), "--transpile-only", "--project", "tsconfig.json", "server.ts"],
            cwd=dist,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)

            # Own base test
            test_res = subprocess.run(["node", str(ws / "tests" / "test_base.cjs")], env={**env, "TEST_URL": base_url}, capture_output=True, text=True)
            assert test_res.returncode == 0, test_res.stdout + test_res.stderr

            # Hidden Phase 0 oracle
            report = run_phase0_oracle(base_url, "stage0-secret")
            assert report.passed, report.to_dict()
        finally:
            proc.terminate()
            proc.wait(timeout=5)
