#!/usr/bin/env python3
"""Stage 0 validator for the LedgerGuard benchmark (`#15`, zero LLM spend).

Verifies end-to-end against live PostgreSQL 16:
1. Strict TypeScript typechecking (`tsc --noEmit --strict`) on `reference_ts/server.ts`,
   built `skylang_ref/phase{1,2}/dist/server.ts`, and `starters/typescript/src/server.ts`.
2. Native Rust E3 certificate verifier (`skylang-verify --ir --json`) matches Python
   `verify_proof_certificate` on Phase 1 & Phase 2 (`require_no_oracle=False`).
3. `ground_truth/reference_ts/` Phase 1 & Phase 2 pass 100% (with startup auto-migrations).
4. `ground_truth/skylang_ref/phase{1,2}` (`skylang check` + `skylang build` + `verify-cert`)
   unmodified output passes 100% (with startup auto-migrations).
5. Phase 1 rows remain compatible with Phase 2 operations on the same PG16 database.
   Both phases use the same schema, so this checks data and behavior across restart.
6. Negative sanity matrix (`BENCH_BUG=...`) catches all 9 injected defect modes.
7. All three control-arm starters (`typescript`, `python`, and `rust`) boot on PG16
   with automatic migrations creating `idempotency_keys` and `/readyz == 200`.
"""

from __future__ import annotations

from contextlib import contextmanager
import importlib.util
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
from typing import Any, Dict, Iterator, List, Tuple

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
SRC_DIR = REPO_ROOT / "src"
TSCHECK = REPO_ROOT / "tooling" / "tscheck"
VERIFY_BIN = REPO_ROOT / "rust" / "target" / "release" / ("skylang-verify.exe" if os.name == "nt" else "skylang-verify")

for p in (str(HERE), str(SRC_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from oracle.suite import (  # noqa: E402
    run_oracle,
    seed_phase1_for_evolution,
    verify_phase2_after_evolution,
)
from pg_harness import EphemeralPostgres, _run_psql, find_pg_bin  # noqa: E402
from skylang.build import build_project  # noqa: E402
from skylang.kernel_e3.certificate import verify_proof_certificate  # noqa: E402
from skylang.loom.ir.contract_ir import contract_ir  # noqa: E402
from skylang.project import compile_project, load_project  # noqa: E402


NEGATIVE_MATRIX: List[Tuple[str, int, str]] = [
    ("skip_sod", 1, "sod_privileged_initiator_blocked"),
    ("no_lock", 1, "concurrent_double_spend_race"),
    ("leak_get_tenant", 1, "cross_tenant_isolation"),
    ("allow_float_amount", 1, "amount_precision_and_caps"),
    ("over_refund", 1, "cumulative_partial_refund_and_no_daily_credit"),
    ("skip_idem_hash", 1, "idempotency_replay_and_mismatch"),
    ("bad_fee_bracket", 1, "progressive_fee_schedule_and_64bit_surcharge"),
    ("p2_settle_refund_cap", 2, "phase2_settle_partial_and_refund_cap"),
    ("p2_support_void_sod", 2, "phase2_support_void_hold_guardrails"),
]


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


def run_tsc_strict(ts_file: Path) -> None:
    import json
    import tempfile

    npx_bin = shutil.which("npx")
    tsc_js = TSCHECK / "node_modules" / "typescript" / "bin" / "tsc"
    node_bin = shutil.which("node")
    cmd = (
        [
            node_bin,
            str(tsc_js),
        ]
        if node_bin and tsc_js.is_file()
        else [npx_bin or "npx", "--prefix", str(TSCHECK), "tsc"]
    )
    node_modules = (TSCHECK / "node_modules").resolve()
    type_roots = (node_modules / "@types").resolve()
    cfg = {
        "compilerOptions": {
            "target": "ES2022",
            "module": "commonjs",
            "moduleResolution": "node",
            "strict": True,
            "esModuleInterop": True,
            "skipLibCheck": True,
            "noEmit": True,
            "baseUrl": ".",
            "typeRoots": [type_roots.as_posix()],
            "paths": {
                "*": [
                    f"{node_modules.as_posix()}/*",
                    f"{type_roots.as_posix()}/*",
                ]
            },
        },
        "files": [ts_file.name],
    }
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        prefix=".tsconfig.stage0.",
        suffix=".json",
        dir=str(ts_file.parent),
        delete=False,
    ) as fh:
        json.dump(cfg, fh)
        cfg_path = Path(fh.name)
    try:
        proc = subprocess.run(
            [*cmd, "-p", str(cfg_path)],
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        cfg_path.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"strict tsc failed on {ts_file}:\n{proc.stdout}\n{proc.stderr}")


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


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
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


@contextmanager
def _running_ts_server(
    server_ts: Path,
    *,
    db_url: str,
    max_phase: int,
    jwt_secret: str = "stage0-jwt-secret",
    extra_env: Dict[str, str] | None = None,
) -> Iterator[str]:
    port = _pick_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = _node_env(
        {
            "PORT": str(port),
            "DATABASE_URL": db_url,
            "JWT_SECRET": jwt_secret,
            "STAGE_PHASE": str(max_phase),
            **(extra_env or {}),
        }
    )
    proc = subprocess.Popen(
        [*_ts_runner_cmd(), str(server_ts)],
        env=env,
        cwd=str(server_ts.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_ready(base_url, proc)
        yield base_url
    finally:
        _terminate_proc(proc)


def _run_ts_server_and_oracle(
    label: str,
    server_ts: Path,
    *,
    db_url: str,
    max_phase: int,
    extra_env: Dict[str, str] | None = None,
) -> Dict[str, Any]:
    secret = "stage0-jwt-secret"
    with _running_ts_server(
        server_ts, db_url=db_url, max_phase=max_phase, jwt_secret=secret, extra_env=extra_env
    ) as base_url:
        report = run_oracle(base_url, secret, max_phase=max_phase)
        return {"label": label, **report}


STARTER_IGNORES = shutil.ignore_patterns("target", "__pycache__", "node_modules", "Cargo.lock")
STARTER_BOOT_LABELS = ("starter_ts_boot", "starter_python_boot", "starter_rust_boot")


def copy_rust_starter(destination: Path) -> Path:
    source = HERE / "starters" / "rust"
    shutil.copytree(source, destination, ignore=STARTER_IGNORES)
    return destination


def _run_starter_cargo(crate: Path, command: str, target: Path) -> None:
    proc = subprocess.run(
        ["cargo", command, "--manifest-path", str(crate / "Cargo.toml"), "--target-dir", str(target)],
        cwd=crate,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if proc.returncode:
        raise RuntimeError(f"Rust starter cargo {command} failed:\n{proc.stdout}\n{proc.stderr}")


def _assert_starter_ready(base_url: str, psql_bin: Path, db_url: str) -> None:
    for endpoint in ("livez", "readyz"):
        with urllib.request.urlopen(f"{base_url}/{endpoint}", timeout=3) as response:
            assert response.status == 200, f"starter {endpoint} returned {response.status}"
    reg = _run_psql(psql_bin, db_url, "SELECT to_regclass('public.idempotency_keys');")
    assert reg == "idempotency_keys", f"starter missing idempotency_keys: {reg!r}"


def _boot_starter(command: list[str], cwd: Path, pg: EphemeralPostgres, psql_bin: Path) -> None:
    with pg.fresh_database() as db_url:
        port = _pick_free_port()
        env = os.environ.copy()
        env.pop("MIGRATIONS_DIR", None)
        env.update({"PORT": str(port), "DATABASE_URL": db_url, "JWT_SECRET": "stage0-jwt-secret"})
        if command[1:3] == ["-m", "uvicorn"]:
            env["UVICORN_PORT"] = str(port)
        proc = subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        base_url = f"http://127.0.0.1:{port}"
        try:
            _wait_ready(base_url, proc)
            _assert_starter_ready(base_url, psql_bin, db_url)
        finally:
            _terminate_proc(proc)


def _check_starter_boot(pg: EphemeralPostgres, psql_bin: Path) -> List[Dict[str, Any]]:
    ts_starter = HERE / "starters" / "typescript" / "src" / "server.ts"
    run_tsc_strict(ts_starter)
    with pg.fresh_database() as db_url:
        with _running_ts_server(ts_starter, db_url=db_url, max_phase=2) as base_url:
            _assert_starter_ready(base_url, psql_bin, db_url)

    py_dir = HERE / "starters" / "python"
    _boot_starter([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1"], py_dir, pg, psql_bin)

    with tempfile.TemporaryDirectory(prefix="skylang_stage0_rust_") as directory:
        work = Path(directory)
        crate = copy_rust_starter(work / "crate")
        # The binary embeds this copy's migration path. A concurrent run must
        # not be able to replace it with a binary pointing at a different copy.
        target = work / "build"
        _run_starter_cargo(crate, "build", target)
        binary = "ledgerguard-rust-starter" + (".exe" if os.name == "nt" else "")
        _boot_starter([str(target / "debug" / binary)], work, pg, psql_bin)

    return [{"label": label, "passed": True} for label in STARTER_BOOT_LABELS]


def run_stage0_verification() -> Dict[str, Any]:
    if not VERIFY_BIN.is_file():
        raise RuntimeError("Build the Rust release workspace before Stage 0 verification")
    if any(importlib.util.find_spec(name) is None for name in ("uvicorn", "fastapi", "psycopg2")):
        raise RuntimeError("Install the Python starter requirements before Stage 0 verification")
    results: List[Dict[str, Any]] = []
    evolutions: List[Dict[str, Any]] = []
    ref_server = HERE / "ground_truth" / "reference_ts" / "server.ts"
    run_tsc_strict(ref_server)
    secret = "stage0-jwt-secret"
    psql_bin = find_pg_bin("psql")
    if psql_bin is None:
        raise RuntimeError("Stage 0 requires the PostgreSQL 16 psql binary")

    pg = EphemeralPostgres()
    with pg:
        # 1. Reference TS Phase 1 & Phase 2 + Phase 1 -> Phase 2 live row/state compatibility
        for phase in (1, 2):
            with pg.fresh_database() as db_url:
                rep = _run_ts_server_and_oracle(
                    f"reference_ts_phase{phase}", ref_server, db_url=db_url, max_phase=phase
                )
                results.append(rep)

        with pg.fresh_database() as db_url:
            with _running_ts_server(ref_server, db_url=db_url, max_phase=1, jwt_secret=secret) as b1:
                seed = seed_phase1_for_evolution(b1, secret)
            with _running_ts_server(ref_server, db_url=db_url, max_phase=2, jwt_secret=secret) as b2:
                verify_phase2_after_evolution(b2, secret, seed)
            evolutions.append({"label": "reference_ts_phase1_to_phase2", "passed": True})

        # 2. Full Negative Bug Sanity Matrix (9 seeded defect modes)
        for bug_name, bug_phase, _expected_probe in NEGATIVE_MATRIX:
            with pg.fresh_database() as db_url:
                neg = _run_ts_server_and_oracle(
                    f"negative_bug_{bug_name}",
                    ref_server,
                    db_url=db_url,
                    max_phase=bug_phase,
                    extra_env={"BENCH_BUG": bug_name},
                )
                results.append(neg)

        # 3. SkyLang Ground-Truth Phase 1 & Phase 2 + native Rust verifier + live row/state compatibility
        with tempfile.TemporaryDirectory(prefix="skylang_stage0_build_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            built_servers: Dict[int, Path] = {}
            for phase in (1, 2):
                proj_dir = HERE / "ground_truth" / "skylang_ref" / f"phase{phase}"
                chk_res, _ = compile_project(proj_dir, run_surfaces=False, use_cache=False)
                if chk_res.halted:
                    raise RuntimeError(f"skylang check failed on phase{phase}: {chk_res.diagnostics}")
                out_dir = tmp_path / f"dist_phase{phase}"
                bld = build_project(proj_dir, out_dir)
                if bld.halted:
                    raise RuntimeError(f"skylang build failed on phase{phase}: {bld.diagnostics}")
                run_tsc_strict(out_dir / "server.ts")
                built_servers[phase] = out_dir / "server.ts"

                cert_path = out_dir / "proof_cert.json"
                cert_data = json.loads(cert_path.read_text(encoding="utf-8"))
                expected_ir = contract_ir(load_project(proj_dir).program)
                cert_chk = verify_proof_certificate(cert_data, require_no_oracle=False, expected_ir=expected_ir)
                if not cert_chk.ok:
                    raise RuntimeError(f"verify-cert failed on phase{phase}: {cert_chk.reason}")
                ir_file = out_dir / "contract_ir.json"
                ir_file.write_text(json.dumps(expected_ir), encoding="utf-8")
                rs_proc = subprocess.run(
                    [str(VERIFY_BIN), str(cert_path), "--ir", str(ir_file), "--json"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                rs_chk = json.loads(rs_proc.stdout)
                if not rs_chk.get("ok") or rs_chk.get("checked_count") != cert_chk.checked_count or rs_chk.get("oracle_count") != cert_chk.oracle_count:
                    raise RuntimeError(f"rust skylang-verify mismatch on phase{phase}: {rs_chk} vs ({cert_chk.checked_count}, {cert_chk.oracle_count})")

                with pg.fresh_database() as db_url:
                    rep = _run_ts_server_and_oracle(
                        f"skylang_ref_phase{phase}",
                        out_dir / "server.ts",
                        db_url=db_url,
                        max_phase=phase,
                    )
                    rep["obligations_checked"] = cert_chk.checked_count
                    rep["oracle_obligations"] = cert_chk.oracle_count
                    results.append(rep)

            # SkyLang Phase 1 -> Phase 2 live row/state compatibility on same database
            with pg.fresh_database() as db_url:
                with _running_ts_server(built_servers[1], db_url=db_url, max_phase=1, jwt_secret=secret) as b1:
                    seed = seed_phase1_for_evolution(b1, secret)
                with _running_ts_server(built_servers[2], db_url=db_url, max_phase=2, jwt_secret=secret) as b2:
                    verify_phase2_after_evolution(b2, secret, seed)
                evolutions.append({"label": "skylang_ref_phase1_to_phase2", "passed": True})

        # 4. Boilerplate control-arm starter live boot checks
        starter_checks = _check_starter_boot(pg, psql_bin)

    positive_ok = all(r["passed"] for r in results if not r["label"].startswith("negative_"))
    evolutions_ok = len(evolutions) == 2 and all(e["passed"] for e in evolutions)
    starters_ok = {s["label"] for s in starter_checks if s["passed"]} == set(STARTER_BOOT_LABELS)
    by_label = {r["label"]: r for r in results}
    negative_caught = all(
        (f"negative_bug_{bug}" in by_label)
        and (not by_label[f"negative_bug_{bug}"]["passed"])
        and any(f["probe"] == exp_probe for f in by_label[f"negative_bug_{bug}"]["failures"])
        for bug, _ph, exp_probe in NEGATIVE_MATRIX
    )
    overall = positive_ok and evolutions_ok and starters_ok and negative_caught
    return {
        "ok": overall,
        "results": results,
        "evolutions": evolutions,
        "starter_checks": starter_checks,
    }


def main() -> int:
    summary = run_stage0_verification()
    print(json.dumps(summary, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
