"""Multi-phase & parallel-merge runner for the LeaseMesh benchmark."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
import time
import traceback
from typing import Any
import urllib.request
import uuid

from benchmarks.agent_invariants.agents import AgentResult
from benchmarks.agent_invariants.host_cli import DRIVERS, _driver_args, _parse
from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment, prepare_host_tools
from benchmarks.agent_invariants.workspace import (
    IsolationError,
    outside_repo,
    validate_submission,
    validate_transcript,
)
from benchmarks.leasemesh.oracle import run_full_oracle

ROOT = Path(__file__).resolve().parent
DOCS_DIR = ROOT / "docs"
BASE_DIR = ROOT / "base"
PROMPTS_DIR = ROOT.parent / "agent_invariants" / "prompts"
JWT_SECRET = "leasemesh-hidden-secret"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def _git_init_and_commit(ws: Path, msg: str) -> None:
    if not (ws / ".git").exists():
        _git(ws, "init")
        _git(ws, "config", "user.name", "LeaseMesh Runner")
        _git(ws, "config", "user.email", "runner@leasemesh.local")
    _git(ws, "add", "-A")
    res = _git(ws, "commit", "-m", msg, "--allow-empty")
    if res.returncode != 0:
        raise RuntimeError(f"git commit failed: {res.stderr}")


def _copy_base(arm: str, dst: Path) -> None:
    shutil.copytree(
        BASE_DIR / arm,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc"),
    )
    shutil.copy2(DOCS_DIR / "INVARIANTS.md", dst / "INVARIANTS.md")
    primer = "skylang_primer.md" if arm == "skylang" else "implementation.md"
    shutil.copy2(PROMPTS_DIR / primer, dst / primer)


def _invoke_prompt(
    *,
    driver: str,
    workspace: Path,
    tools: dict[str, str],
    prompt: str,
    model: str | None,
    timeout: float,
) -> tuple[AgentResult, float]:
    ws = outside_repo(workspace)
    env = host_environment(tools, cli=True)
    temp_root = outside_repo(Path(gettempdir()))
    if temp_root.is_relative_to(ws):
        raise IsolationError("CLI metadata must be outside the agent workspace")
    t0 = time.monotonic()
    with TemporaryDirectory(prefix="leasemesh-cli-", dir=temp_root) as tmpdir:
        temporary = outside_repo(Path(tmpdir))
        env["SKYLANG_CACHE_DIR"] = str(temporary / "skylang-cache")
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
        except subprocess.TimeoutExpired as err:
            out = (err.stdout or b"").decode("utf-8", errors="replace") if isinstance(err.stdout, bytes) else (err.stdout or "")
            serr = (err.stderr or b"").decode("utf-8", errors="replace") if isinstance(err.stderr, bytes) else (err.stderr or "")
            res = _parse(driver, out, serr, temporary)
            return AgentResult(
                start_command=res.start_command,
                tests_passed=res.tests_passed,
                input_tokens=res.input_tokens,
                output_tokens=res.output_tokens,
                cost_usd=res.cost_usd,
                stdout=res.stdout,
                stderr=res.stderr,
                error="Agent timed out",
            ), time.monotonic() - t0
        out = proc.stdout.decode("utf-8", errors="replace")
        serr = proc.stderr.decode("utf-8", errors="replace")
        validate_submission(ws)
        validate_transcript(out, serr)
        res = _parse(driver, out, serr, temporary)
        if proc.returncode != 0 and not res.error:
            res = AgentResult(
                start_command=res.start_command,
                tests_passed=res.tests_passed,
                input_tokens=res.input_tokens,
                output_tokens=res.output_tokens,
                cost_usd=res.cost_usd,
                stdout=res.stdout,
                stderr=res.stderr,
                error=f"Agent exited {proc.returncode}",
            )
        return res, time.monotonic() - t0


def _phase_prompt(arm: str, task_line: str) -> str:
    primer = "skylang_primer.md" if arm == "skylang" else "implementation.md"
    return (
        f"Assigned language: {arm}. {task_line} Read INVARIANTS.md and {primer}. "
        "Keep all existing endpoints and global invariants intact. Run your own tests against PostgreSQL 16. "
        "Keep session history and logs out of the workspace. Return your final response as a JSON object with "
        'a nonempty argv array "start_command" and "tests_passed" set to true, false, or null.'
    )


def _post_merge_gate(arm: str, ws: Path, tools: dict[str, str]) -> tuple[bool, str]:
    env = host_environment(tools)
    if arm == "skylang":
        chk = subprocess.run(host_command(["skylang", "check", "."], env["PATH"]), cwd=ws, env=env, capture_output=True, text=True)
        if chk.returncode != 0:
            return False, f"skylang check failed:\n{chk.stdout}\n{chk.stderr}"
        bld = subprocess.run(host_command(["skylang", "build", ".", "--out", "dist"], env["PATH"]), cwd=ws, env=env, capture_output=True, text=True)
        if bld.returncode != 0:
            return False, f"skylang build failed:\n{bld.stdout}\n{bld.stderr}"
        return True, "skylang check & build passed"

    if arm == "typescript":
        tsc = subprocess.run(host_command(["tsc", "--noEmit", "--strict"], env["PATH"]), cwd=ws, env=env, capture_output=True, text=True)
        if tsc.returncode != 0:
            return False, f"tsc --strict failed:\n{tsc.stdout}\n{tsc.stderr}"
        test_files = sorted((ws / "tests").glob("*.cjs"))
        if not test_files:
            return True, "tsc --strict passed"
        with EphemeralPostgres() as db_url:
            port = _free_port()
            srv_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": "gate-secret", "PORT": str(port)}
            cmd = host_command(["ts-node", "--transpile-only", "src/server.ts"], env["PATH"])
            proc = subprocess.Popen(cmd, cwd=ws, env=srv_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
            try:
                base_url = f"http://127.0.0.1:{port}"
                _wait_ready(base_url, proc)
                for tf in test_files:
                    tr = subprocess.run(host_command(["node", str(tf)], env["PATH"]), cwd=ws, env={**srv_env, "TEST_URL": base_url}, capture_output=True, text=True)
                    if tr.returncode != 0:
                        return False, f"{tf.name} failed:\n{tr.stdout}\n{tr.stderr}"
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        return True, f"tsc --strict & {len(test_files)} test file(s) passed"

    # Python arm: run pytest against a fresh ephemeral PG16 database
    with EphemeralPostgres() as db_url:
        test_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": "gate-secret", "PYTHONPATH": str(ws)}
        res = subprocess.run(host_command(["python", "-m", "pytest", "-q"], env["PATH"]), cwd=ws, env=test_env, capture_output=True, text=True)
        if res.returncode != 0:
            return False, f"pytest failed:\n{res.stdout}\n{res.stderr}"
        return True, res.stdout.strip()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(url: str, proc: subprocess.Popen[str], timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate()
            raise RuntimeError(f"Service exited ({proc.returncode}):\n{out}\n{err}")
        try:
            with urllib.request.urlopen(f"{url}/readyz", timeout=1.0) as r:
                if r.status == 200:
                    return
        except Exception:
            pass
        time.sleep(0.2)
    raise TimeoutError(f"Service did not become ready at {url}")


def _phase_record(name: str, res: AgentResult, wall_s: float) -> dict[str, Any]:
    return {
        "phase": name,
        "wall_seconds": round(wall_s, 2),
        "tests_passed": res.tests_passed,
        "start_command": res.start_command,
        "input_tokens": res.input_tokens,
        "output_tokens": res.output_tokens,
        "error": res.error,
    }


def run_trial(*, output_root: Path, arm: str, driver: str, model: str | None, timeout: float) -> Path:
    out_root = outside_repo(output_root)
    out_root.mkdir(parents=True, exist_ok=True)
    trial_id = uuid.uuid4().hex
    trial_dir = out_root / "trials" / trial_id
    trial_dir.mkdir(parents=True, exist_ok=True)

    tools = prepare_host_tools(out_root, arm)
    ws_root = outside_repo(Path(gettempdir())) / f"leasemesh-ws-{trial_id[:10]}"
    ws_a = ws_root / "main"
    ws_b = ws_root / "branch_b"

    phases: list[dict[str, Any]] = []
    start_cmd: list[str] = []
    t_total = time.monotonic()
    merge_clean = False
    merge_conflict_output = ""
    initial_gate_ok = False
    initial_gate_output = ""
    post_merge_ok = False
    repair_triggered = False
    oracle_dict: dict[str, Any] = {}
    status = "completed"
    error_msg: str | None = None

    try:
        ws_root.mkdir(parents=True, exist_ok=True)
        _copy_base(arm, ws_a)
        _git_init_and_commit(ws_a, "phase0")

        # Phase 1: SubAlloc
        shutil.copy2(DOCS_DIR / "TICKET_1_SUBALLOC.md", ws_a / "TICKET_1_SUBALLOC.md")
        r1, dt1 = _invoke_prompt(
            driver=driver, workspace=ws_a, tools=tools, model=model, timeout=timeout,
            prompt=_phase_prompt(arm, "Implement TICKET_1_SUBALLOC.md on top of the existing codebase."),
        )
        phases.append(_phase_record("phase1_suballoc", r1, dt1))
        if r1.start_command:
            start_cmd = list(r1.start_command)
        _git_init_and_commit(ws_a, "phase1")

        # Phase 2: Disputes
        shutil.copy2(DOCS_DIR / "TICKET_2_DISPUTES.md", ws_a / "TICKET_2_DISPUTES.md")
        r2, dt2 = _invoke_prompt(
            driver=driver, workspace=ws_a, tools=tools, model=model, timeout=timeout,
            prompt=_phase_prompt(arm, "Implement TICKET_2_DISPUTES.md on top of the existing codebase."),
        )
        phases.append(_phase_record("phase2_disputes", r2, dt2))
        if r2.start_command:
            start_cmd = list(r2.start_command)
        _git_init_and_commit(ws_a, "phase2")

        # Phase 3: Fork branch B from phase2 before running branch A & branch B independently
        shutil.copytree(ws_a, ws_b, symlinks=True)

        # Branch A: Express Release
        shutil.copy2(DOCS_DIR / "TICKET_3A_EXPRESS_RELEASE.md", ws_a / "TICKET_3A_EXPRESS_RELEASE.md")
        r3a, dt3a = _invoke_prompt(
            driver=driver, workspace=ws_a, tools=tools, model=model, timeout=timeout,
            prompt=_phase_prompt(arm, "Implement TICKET_3A_EXPRESS_RELEASE.md."),
        )
        phases.append(_phase_record("phase3a_express_release", r3a, dt3a))
        _git_init_and_commit(ws_a, "phase3a")

        # Branch B: Shrink Pool + Draining Freeze
        shutil.copy2(DOCS_DIR / "TICKET_3B_SHRINK_POOL.md", ws_b / "TICKET_3B_SHRINK_POOL.md")
        r3b, dt3b = _invoke_prompt(
            driver=driver, workspace=ws_b, tools=tools, model=model, timeout=timeout,
            prompt=_phase_prompt(arm, "Implement TICKET_3B_SHRINK_POOL.md."),
        )
        phases.append(_phase_record("phase3b_shrink_pool", r3b, dt3b))
        _git_init_and_commit(ws_b, "phase3b")

        # Merge Branch B into Branch A
        _git(ws_a, "fetch", str(ws_b), "HEAD")
        m_res = _git(ws_a, "merge", "--no-edit", "FETCH_HEAD")
        merge_clean = m_res.returncode == 0
        if not merge_clean:
            merge_conflict_output = f"{m_res.stdout}\n{m_res.stderr}".strip()[:1000]

        if merge_clean:
            post_merge_ok, gate_msg = _post_merge_gate(arm, ws_a, tools)
            initial_gate_ok = post_merge_ok
            initial_gate_output = gate_msg[:1500]
        else:
            gate_msg = f"git merge conflict:\n{m_res.stdout}\n{m_res.stderr}"
            initial_gate_ok = False
            initial_gate_output = gate_msg[:1500]

        if not merge_clean or not post_merge_ok:
            repair_triggered = True
            r_fix, dt_fix = _invoke_prompt(
                driver=driver, workspace=ws_a, tools=tools, model=model, timeout=timeout,
                prompt=_phase_prompt(
                    arm,
                    f"A parallel branch merge just ran (`merge_clean={merge_clean}`). "
                    f"Resolve any git merge conflicts or verification/test failures and make sure both TICKET_3A_EXPRESS_RELEASE.md and TICKET_3B_SHRINK_POOL.md work together:\n{gate_msg[:1500]}",
                ),
            )
            phases.append(_phase_record("phase3_post_merge_repair", r_fix, dt_fix))
            if r_fix.start_command:
                start_cmd = list(r_fix.start_command)
            post_merge_ok, gate_msg = _post_merge_gate(arm, ws_a, tools)
        elif r3a.start_command:
            start_cmd = list(r3a.start_command)

        if not start_cmd:
            if arm == "skylang":
                start_cmd = ["node", "node_modules/ts-node/dist/bin.js", "--transpile-only", "--project", "dist/tsconfig.json", "dist/server.ts"]
            elif arm == "typescript":
                start_cmd = ["ts-node", "--transpile-only", "src/server.ts"]
            else:
                start_cmd = ["python", "-m", "app.main"]

        # Hidden PG16 Oracle Evaluation
        with EphemeralPostgres() as db_url:
            port = _free_port()
            srv_env = {**host_environment(tools), "DATABASE_URL": db_url, "JWT_SECRET": JWT_SECRET, "PORT": str(port)}
            if arm == "python":
                srv_env["PYTHONPATH"] = str(ws_a)
            cmd_resolved = host_command(list(start_cmd), srv_env["PATH"])
            stdout_log = (trial_dir / "server.stdout.log").open("w", encoding="utf-8")
            stderr_log = (trial_dir / "server.stderr.log").open("w", encoding="utf-8")
            proc = subprocess.Popen(cmd_resolved, cwd=ws_a, env=srv_env, stdout=stdout_log, stderr=stderr_log, text=True)
            try:
                base_url = f"http://127.0.0.1:{port}"
                _wait_ready(base_url, proc)
                oracle_report = run_full_oracle(base_url, JWT_SECRET)
                oracle_dict = oracle_report.to_dict()
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                stdout_log.close()
                stderr_log.close()
    except Exception:
        status = "invalid"
        error_msg = traceback.format_exc()
    finally:
        if ws_a.exists():
            shutil.copytree(
                ws_a,
                trial_dir / "workspace",
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(".git", "node_modules", "__pycache__", ".pytest_cache"),
            )
        shutil.rmtree(ws_root, ignore_errors=True)

    tot_in = sum(p.get("input_tokens") or 0 for p in phases)
    tot_out = sum(p.get("output_tokens") or 0 for p in phases)
    record = {
        "trial_id": trial_id,
        "arm": arm,
        "driver": driver,
        "model": model or "default",
        "status": status,
        "error": error_msg,
        "wall_seconds": round(time.monotonic() - t_total, 2),
        "total_input_tokens": tot_in,
        "total_output_tokens": tot_out,
        "merge_clean": merge_clean,
        "merge_conflict_output": merge_conflict_output,
        "initial_post_merge_gate_passed": initial_gate_ok,
        "initial_post_merge_gate_output": initial_gate_output,
        "post_merge_gate_passed": post_merge_ok,
        "post_merge_repair_triggered": repair_triggered,
        "start_command": start_cmd,
        "phases": phases,
        "oracle": oracle_dict,
    }
    out_file = trial_dir / "trial.json"
    out_file.write_text(json.dumps(record, indent=2), encoding="utf-8")
    _write_summary_md(out_root)
    return out_file


def _write_summary_md(out_root: Path) -> None:
    rows = []
    for tp in sorted((out_root / "trials").glob("*/trial.json")):
        d = json.loads(tp.read_text(encoding="utf-8"))
        orc = d.get("oracle") or {}
        esc = orc.get("by_escape_class") or {}
        dom = esc.get("domain_invariant") or {}
        inf = esc.get("infra_runtime") or {}
        rows.append(
            f"| {d.get('driver')} | {d.get('arm')} | {d.get('status')} | "
            f"{d.get('merge_clean')} | {d.get('initial_post_merge_gate_passed')} | "
            f"{d.get('post_merge_repair_triggered')} | "
            f"{dom.get('passed', 0)}/{dom.get('passed', 0) + dom.get('failed', 0)} | "
            f"{inf.get('passed', 0)}/{inf.get('passed', 0) + inf.get('failed', 0)} | "
            f"{orc.get('fuzzer_steps', 0)} | {d.get('wall_seconds', 0):.1f}s | "
            f"{d.get('total_input_tokens', 0):,} | {d.get('total_output_tokens', 0):,} |"
        )
    header = (
        "# LeaseMesh Level 2 Matrix Summary\n\n"
        "| Driver | Arm | Status | Merge Clean | Initial Gate OK | Repair Triggered | Domain | Infra | Fuzzer | Wall | In Tok | Out Tok |\n"
        "| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |\n"
    )
    (out_root / "summary.md").write_text(header + "\n".join(rows) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--arm", choices=("python", "typescript", "skylang"), required=True)
    parser.add_argument("--host-cli", choices=DRIVERS, default="codex")
    parser.add_argument("--model")
    parser.add_argument("--agent-timeout", type=float, default=900)
    args = parser.parse_args()
    out_path = run_trial(
        output_root=args.output_root,
        arm=args.arm,
        driver=args.host_cli,
        model=args.model,
        timeout=args.agent_timeout,
    )
    print(out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
