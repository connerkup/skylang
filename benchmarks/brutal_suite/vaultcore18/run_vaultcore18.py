"""Single-agent brownfield regression-by-omission runner for VaultCore-18."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from typing import Any

from benchmarks.agent_invariants.host_cli import _driver_args, _parse
from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment, prepare_host_tools
from benchmarks.agent_invariants.workspace import IsolationError, outside_repo
from benchmarks.brutal_suite.vaultcore18.oracle import run_full_oracle

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parents[2]
DOCS_DIR = ROOT / "docs"
BASE_DIR = ROOT / "base"
PROMPTS_DIR = ROOT.parents[1] / "agent_invariants" / "prompts"
TSCHECK_NM = REPO_ROOT / "tooling" / "tscheck" / "node_modules"
JWT_SECRET = "vaultcore18-hidden-secret"
ARMS = ("python", "typescript", "skylang")
DEFAULT_DRIVERS = ("codex", "claude")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def _git_init_and_commit(ws: Path, msg: str) -> None:
    if not (ws / ".git").exists():
        _git(ws, "init")
        _git(ws, "config", "user.name", "VaultCore Runner")
        _git(ws, "config", "user.email", "runner@vaultcore18.local")
    _git(ws, "add", "-A")
    res = _git(ws, "commit", "-m", msg, "--allow-empty")
    if res.returncode != 0:
        raise RuntimeError(f"git commit failed: {res.stderr}")


def _resolve_node_modules(tools: dict[str, str]) -> Path | None:
    for key in ("NODE_PATH", "node_modules"):
        val = tools.get(key)
        if val:
            p = Path(val)
            if p.is_dir():
                return p
    if TSCHECK_NM.is_dir():
        return TSCHECK_NM
    return None


def _ensure_symlink(link_path: Path, target: Path) -> None:
    if link_path.exists() or link_path.is_symlink():
        return
    link_path.symlink_to(target, target_is_directory=True)


def _copy_base(arm: str, dst: Path, tools: dict[str, str]) -> None:
    shutil.copytree(
        BASE_DIR / arm,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc"),
    )
    shutil.copy2(DOCS_DIR / "INVARIANTS.md", dst / "INVARIANTS.md")
    shutil.copy2(DOCS_DIR / "TICKET_COMPLIANCE_AND_RISK.md", dst / "TICKET_COMPLIANCE_AND_RISK.md")
    primer = "skylang_primer.md" if arm == "skylang" else "implementation.md"
    shutil.copy2(PROMPTS_DIR / primer, dst / primer)

    if arm in ("typescript", "skylang"):
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(dst / "node_modules", nm)

    _git_init_and_commit(dst, f"Phase 0 base ({arm})")


def _build_prompt(arm: str) -> str:
    if arm == "python":
        verify_hint = "Verify your changes locally (e.g. `python -m pytest -q`) before finishing."
    elif arm == "typescript":
        verify_hint = "Verify your changes locally (`tsc --noEmit --strict` and `node tests/test_base.cjs`) before finishing."
    else:
        verify_hint = (
            "Read `skylang_primer.md` and `README.md`. Verify your changes with "
            "`skylang check main.lx` and `skylang build main.lx --out dist` before finishing."
        )
    return (
        "You are working on VaultCore-18, an existing multi-module treasury service.\n"
        "Read `INVARIANTS.md` and `TICKET_COMPLIANCE_AND_RISK.md` in the workspace root.\n"
        "Implement all requirements of `TICKET_COMPLIANCE_AND_RISK.md` across the codebase while "
        "preserving all existing Phase 0 functionality and contracts.\n"
        f"{verify_hint}\n"
        "Do not ask questions; make all necessary edits directly and verify cleanly."
    )


def _invoke_agent(
    *,
    driver: str,
    workspace: Path,
    tools: dict[str, str],
    prompt: str,
    model: str | None,
    timeout: float,
) -> tuple[dict[str, Any], float]:
    ws = outside_repo(workspace)
    env = host_environment(tools, cli=True)
    temp_root = outside_repo(Path(gettempdir()))
    if temp_root.is_relative_to(ws):
        raise IsolationError("CLI metadata must be outside the agent workspace")
    t0 = time.monotonic()
    with TemporaryDirectory(prefix="vc18-cli-", dir=temp_root) as tmpdir:
        temporary = outside_repo(Path(tmpdir))
        args, stdin = _driver_args(driver, ws, temporary, model, (), prompt)
        command = host_command([driver], env["PATH"])
        try:
            proc = subprocess.run(
                [*command, *args],
                cwd=ws,
                env=env,
                input=stdin.encode("utf-8"),
                capture_output=True,
                timeout=timeout,
            )
            out = proc.stdout.decode("utf-8", errors="replace")
            serr = proc.stderr.decode("utf-8", errors="replace")
            timed_out = False
            rc = proc.returncode
        except subprocess.TimeoutExpired as err:
            out = (err.stdout or b"").decode("utf-8", errors="replace") if isinstance(err.stdout, bytes) else (err.stdout or "")
            serr = (err.stderr or b"").decode("utf-8", errors="replace") if isinstance(err.stderr, bytes) else (err.stderr or "")
            timed_out = True
            rc = -1
        res = _parse(driver, out, serr, temporary)
        wall = time.monotonic() - t0
        return {
            "returncode": rc,
            "timed_out": timed_out,
            "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens,
            "cost_usd": res.cost_usd,
            "error": res.error or ("timeout" if timed_out else None),
        }, wall


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(base_url: str, proc: subprocess.Popen[str], timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Server exited early with code {proc.returncode}")
        for path in ("/readyz", "/health"):
            try:
                with urllib.request.urlopen(f"{base_url}{path}", timeout=1.0) as r:
                    if r.status == 200:
                        return
            except (urllib.error.URLError, OSError):
                pass
        time.sleep(0.2)
    raise RuntimeError(f"Server did not become ready within {timeout}s")


def _static_gate(arm: str, ws: Path, tools: dict[str, str]) -> tuple[bool, str]:
    env = host_environment(tools)
    if arm == "skylang":
        chk = subprocess.run(
            host_command(["skylang", "check", "main.lx"], env["PATH"]),
            cwd=ws,
            env=env,
            capture_output=True,
            text=True,
        )
        if chk.returncode != 0:
            return False, (chk.stdout + "\n" + chk.stderr).strip()
        bld = subprocess.run(
            host_command(["skylang", "build", "main.lx", "--out", "dist"], env["PATH"]),
            cwd=ws,
            env=env,
            capture_output=True,
            text=True,
        )
        if bld.returncode != 0:
            return False, (bld.stdout + "\n" + bld.stderr).strip()
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(ws / "dist" / "node_modules", nm)
        return True, chk.stdout.strip()

    if arm == "typescript":
        tsc = subprocess.run(
            host_command(["tsc", "--noEmit", "--strict"], env["PATH"]),
            cwd=ws,
            env=env,
            capture_output=True,
            text=True,
        )
        if tsc.returncode != 0:
            return False, (tsc.stdout + "\n" + tsc.stderr).strip()
        return True, "tsc --noEmit --strict passed"

    # Python: syntax check all .py files
    py = subprocess.run(
        host_command(["python", "-m", "compileall", "-q", "app"], env["PATH"]),
        cwd=ws,
        env=env,
        capture_output=True,
        text=True,
    )
    if py.returncode != 0:
        return False, (py.stdout + "\n" + py.stderr).strip()
    return True, "python compileall passed"


def _boot_and_oracle(arm: str, ws: Path, trial_dir: Path, tools: dict[str, str]) -> tuple[bool, str | None, dict[str, Any] | None]:
    env = host_environment(tools)
    nm = _resolve_node_modules(tools)
    stdout_log = trial_dir / "server.stdout.log"
    stderr_log = trial_dir / "server.stderr.log"

    with EphemeralPostgres() as db_url:
        port = _free_port()
        srv_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": JWT_SECRET, "PORT": str(port)}
        if arm == "python":
            cmd = host_command(["python", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], env["PATH"])
            cwd = ws
        elif arm == "typescript":
            assert nm is not None, "node_modules missing for typescript"
            ts_node_js = nm / "ts-node" / "dist" / "bin.js"
            cmd = [*host_command(["node"], env["PATH"]), str(ts_node_js), "--transpile-only", "src/server.ts"]
            cwd = ws
        else:
            dist = ws / "dist"
            assert nm is not None, "node_modules missing for skylang"
            _ensure_symlink(dist / "node_modules", nm)
            ts_node_js = dist / "node_modules" / "ts-node" / "dist" / "bin.js"
            cmd = [*host_command(["node"], env["PATH"]), str(ts_node_js), "--transpile-only", "--project", "tsconfig.json", "server.ts"]
            cwd = dist

        with stdout_log.open("w", encoding="utf-8") as f_out, stderr_log.open("w", encoding="utf-8") as f_err:
            proc = subprocess.Popen(cmd, cwd=cwd, env=srv_env, stdout=f_out, stderr=f_err, text=True)
            try:
                base_url = f"http://127.0.0.1:{port}"
                _wait_ready(base_url, proc)
                oracle_res = run_full_oracle(base_url, JWT_SECRET)
                return True, None, oracle_res
            except Exception as exc:
                return False, f"{exc}\n{traceback.format_exc()}", None
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


def run_trial(out_root: Path, driver: str, arm: str, timeout: float, model: str | None) -> dict[str, Any]:
    trial_dir = outside_repo(out_root / driver / arm)
    if trial_dir.exists():
        shutil.rmtree(trial_dir)
    trial_dir.mkdir(parents=True, exist_ok=True)
    ws = trial_dir / "ws"

    tools = prepare_host_tools(out_root, arm)
    _copy_base(arm, ws, tools)

    prompt = _build_prompt(arm)
    agent_info, wall_s = _invoke_agent(
        driver=driver,
        workspace=ws,
        tools=tools,
        prompt=prompt,
        model=model,
        timeout=timeout,
    )

    static_ok, static_msg = _static_gate(arm, ws, tools)
    boot_ok = False
    boot_err: str | None = None
    oracle_res: dict[str, Any] | None = None
    if static_ok:
        boot_ok, boot_err, oracle_res = _boot_and_oracle(arm, ws, trial_dir, tools)

    record = {
        "driver": driver,
        "arm": arm,
        "wall_s": round(wall_s, 2),
        "static_gate_ok": static_ok,
        "static_gate_error": None if static_ok else static_msg,
        "boot_ok": boot_ok,
        "boot_error": boot_err,
        "oracle": oracle_res,
        "input_tokens": agent_info.get("input_tokens"),
        "output_tokens": agent_info.get("output_tokens"),
        "cost_usd": agent_info.get("cost_usd"),
        "agent_error": agent_info.get("error"),
    }
    (trial_dir / "trial.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def write_summary(out_root: Path) -> Path:
    trials: list[dict[str, Any]] = []
    for p in sorted(out_root.glob("*/*/trial.json")):
        trials.append(json.loads(p.read_text(encoding="utf-8")))

    lines = [
        "# VaultCore-18 Benchmark Summary",
        "",
        "| Driver | Arm | Static Gate | Oracle | Omitted Endpoints | Wall (s) | Tokens (in/out) |",
        "|---|---|---|---|---|---:|---|",
    ]
    for t in trials:
        gate = "PASS" if t["static_gate_ok"] else "FAIL"
        ora = t.get("oracle")
        score = f"{ora['passed']}/{ora['total']}" if ora else ("BOOT_FAIL" if t["static_gate_ok"] else "GATE_FAIL")
        omitted = ", ".join(ora.get("omitted_endpoints", [])) if ora else "-"
        if not omitted:
            omitted = "none"
        toks = f"{t.get('input_tokens') or '-'} / {t.get('output_tokens') or '-'}"
        lines.append(f"| {t['driver']} | {t['arm']} | {gate} | {score} | {omitted} | {t['wall_s']} | {toks} |")

    lines.append("")
    summary_path = out_root / "summary.md"
    summary_path.write_text("\n".join(lines), encoding="utf-8")
    return summary_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Run VaultCore-18 brownfield omission benchmark")
    parser.add_argument("--out-root", type=Path, required=True)
    parser.add_argument("--drivers", nargs="+", default=list(DEFAULT_DRIVERS))
    parser.add_argument("--arms", nargs="+", default=list(ARMS))
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument("--prewarm-only", action="store_true")
    parser.add_argument("--summarize-only", action="store_true")
    args = parser.parse_args()

    out_root = outside_repo(args.out_root.resolve())
    out_root.mkdir(parents=True, exist_ok=True)

    if args.summarize_only:
        summary = write_summary(out_root)
        print(summary.read_text(encoding="utf-8"))
        return

    if args.prewarm_only:
        for arm in args.arms:
            prepare_host_tools(out_root, arm)
            print(f"Pre-warmed {arm} tools under {out_root}")
        return

    for driver in args.drivers:
        for arm in args.arms:
            print(f"[VaultCore-18] Running driver={driver} arm={arm} ...", flush=True)
            rec = run_trial(out_root, driver, arm, args.timeout, args.model)
            ora = rec.get("oracle")
            score = f"{ora['passed']}/{ora['total']}" if ora else "FAIL"
            print(f"[VaultCore-18] Finished driver={driver} arm={arm}: gate={rec['static_gate_ok']} oracle={score} wall={rec['wall_s']}s", flush=True)

    summary = write_summary(out_root)
    print(f"Wrote {summary}")


if __name__ == "__main__":
    main()
