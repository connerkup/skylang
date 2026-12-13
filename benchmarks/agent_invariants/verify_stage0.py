#!/usr/bin/env python3
"""Stage 0 validator for the LedgerGuard benchmark (`#15`, zero LLM spend).

Verifies end-to-end against live PostgreSQL 16:
1. `ground_truth/reference_ts/` Phase 1 passes Phase 1 oracle (100%).
2. `ground_truth/reference_ts/` Phase 2 passes Phase 1 + Phase 2 oracle (100%).
3. `ground_truth/skylang_ref/phase1` (`skylang check` + `skylang build` + `verify-cert`) unmodified output passes Phase 1 oracle (100%).
4. `ground_truth/skylang_ref/phase2` (`skylang check` + `skylang build` + `verify-cert`) unmodified output passes Phase 1 + Phase 2 oracle (100%).
5. Negative sanity check (`BENCH_BUG=skip_sod`) MUST fail the oracle on separation of duties.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
SRC_DIR = REPO_ROOT / "src"
TSCHECK = REPO_ROOT / "tooling" / "tscheck"

for p in (str(HERE), str(SRC_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from oracle.suite import run_oracle  # noqa: E402
from pg_harness import EphemeralPostgres  # noqa: E402
from skylang.build import build_project  # noqa: E402
from skylang.kernel_e3.certificate import verify_proof_certificate  # noqa: E402
from skylang.loom.ir.contract_ir import contract_ir  # noqa: E402
from skylang.project import compile_project, load_project  # noqa: E402


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _ts_runner_cmd() -> List[str]:
    node_bin = shutil.which("node")
    ts_node_bin = TSCHECK / "node_modules" / "ts-node" / "dist" / "bin.js"
    ts_compiler = TSCHECK / "node_modules" / "typescript"
    if not node_bin or not ts_node_bin.is_file() or not ts_compiler.is_dir():
        raise RuntimeError(
            "node and tooling/tscheck ts-node + typescript are required; run `npm --prefix tooling/tscheck ci`"
        )
    return [
        node_bin,
        str(ts_node_bin),
        "--transpile-only",
        "--skip-project",
        "--compiler",
        str(ts_compiler.resolve()),
        "--compiler-options",
        '{"module":"commonjs","esModuleInterop":true,"target":"ES2022","moduleResolution":"node"}',
    ]


def _node_env(extra: Dict[str, str]) -> Dict[str, str]:
    env = os.environ.copy()
    nm = str((TSCHECK / "node_modules").resolve())
    prev = env.get("NODE_PATH", "")
    env["NODE_PATH"] = f"{nm}{os.pathsep}{prev}" if prev else nm
    env.update(extra)
    return env


def _wait_ready(base_url: str, proc: subprocess.Popen[str], timeout_s: float = 20.0) -> None:
    deadline = time.time() + timeout_s
    last_err = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            err = proc.stderr.read() if proc.stderr else ""
            raise RuntimeError(f"server exited early ({proc.returncode}):\n{out}\n{err}")
        try:
            with urllib.request.urlopen(f"{base_url}/readyz", timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(0.15)
    raise RuntimeError(f"server did not become ready at {base_url}/readyz: {last_err}")


def _run_ts_server_and_oracle(
    label: str,
    server_ts: Path,
    *,
    db_url: str,
    max_phase: int,
    migrate_ts: Path | None = None,
    extra_env: Dict[str, str] | None = None,
) -> Dict[str, Any]:
    port = _pick_free_port()
    base_url = f"http://127.0.0.1:{port}"
    secret = "stage0-jwt-secret"
    env = _node_env(
        {
            "PORT": str(port),
            "DATABASE_URL": db_url,
            "JWT_SECRET": secret,
            "STAGE_PHASE": str(max_phase),
            **(extra_env or {}),
        }
    )
    ts_runner = _ts_runner_cmd()
    if migrate_ts is not None:
        mproc = subprocess.run(
            [*ts_runner, str(migrate_ts)],
            env=env,
            cwd=str(migrate_ts.parent),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if mproc.returncode != 0:
            raise RuntimeError(f"[{label}] migrate.ts failed:\n{mproc.stdout}\n{mproc.stderr}")

    proc = subprocess.Popen(
        [*ts_runner, str(server_ts)],
        env=env,
        cwd=str(server_ts.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_ready(base_url, proc)
        report = run_oracle(base_url, secret, max_phase=max_phase)
        return {"label": label, **report}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            proc.wait(timeout=5)
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()


def run_stage0_verification() -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    ref_server = HERE / "ground_truth" / "reference_ts" / "server.ts"

    pg = EphemeralPostgres()
    with pg:
        # 1. Reference TS Phase 1 & Phase 2 + Negative bug sanity check
        for phase in (1, 2):
            with pg.fresh_database() as db_url:
                rep = _run_ts_server_and_oracle(f"reference_ts_phase{phase}", ref_server, db_url=db_url, max_phase=phase)
                results.append(rep)

        with pg.fresh_database() as db_url:
            neg = _run_ts_server_and_oracle(
                "negative_bug_skip_sod",
                ref_server,
                db_url=db_url,
                max_phase=1,
                extra_env={"BENCH_BUG": "skip_sod"},
            )
            results.append(neg)

        # 2. SkyLang Ground-Truth Phase 1 & Phase 2 (`skylang check` + `skylang build` + `verify-cert` -> live PG16)
        with tempfile.TemporaryDirectory(prefix="skylang_stage0_build_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            for phase in (1, 2):
                proj_dir = HERE / "ground_truth" / "skylang_ref" / f"phase{phase}"
                chk_res, _ = compile_project(proj_dir, run_surfaces=False, use_cache=False)
                if chk_res.halted:
                    raise RuntimeError(f"skylang check failed on phase{phase}: {chk_res.diagnostics}")
                out_dir = tmp_path / f"dist_phase{phase}"
                bld = build_project(proj_dir, out_dir)
                if bld.halted:
                    raise RuntimeError(f"skylang build failed on phase{phase}: {bld.diagnostics}")
                cert_data = json.loads((out_dir / "proof_cert.json").read_text(encoding="utf-8"))
                expected_ir = contract_ir(load_project(proj_dir).program)
                cert_chk = verify_proof_certificate(cert_data, require_no_oracle=False, expected_ir=expected_ir)
                if not cert_chk.ok:
                    raise RuntimeError(f"verify-cert failed on phase{phase}: {cert_chk.reason}")

                with pg.fresh_database() as db_url:
                    rep = _run_ts_server_and_oracle(
                        f"skylang_ref_phase{phase}",
                        out_dir / "server.ts",
                        migrate_ts=out_dir / "migrate.ts",
                        db_url=db_url,
                        max_phase=phase,
                    )
                    rep["obligations_checked"] = cert_chk.checked_count
                    rep["oracle_obligations"] = cert_chk.oracle_count
                    results.append(rep)

    positive_ok = all(r["passed"] for r in results if not r["label"].startswith("negative_"))
    negative_caught = any(
        r["label"] == "negative_bug_skip_sod"
        and not r["passed"]
        and any(f["probe"] == "sod_privileged_initiator_blocked" for f in r["failures"])
        for r in results
    )
    overall = positive_ok and negative_caught
    return {"ok": overall, "results": results}


def main() -> int:
    summary = run_stage0_verification()
    print(json.dumps(summary, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
