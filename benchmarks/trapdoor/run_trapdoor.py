"""Runner for the ClearLedger-Trapdoor Z3-adversarial & differential-fuzz benchmark."""

from __future__ import annotations

import tempfile

import argparse
import json
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment, prepare_host_tools
from benchmarks.agent_invariants.workspace import IsolationError, outside_repo
from benchmarks.drift.clearledger10.run_drift import _parse_claude_envelope, _parse_codex_jsonl
from benchmarks.frontier_amend.run_amend import (
    _ci_gate,
    _ensure_symlink,
    _free_port,
    _resolve_node_modules,
    _sha256,
    _wait_ready,
)
from benchmarks.frontier_merge.run_merge import _rmtree_force
from benchmarks.trapdoor.oracle import run_trapdoor_oracle

JWT_SECRET = "trapdoor-hidden-secret"
ARMS = ("python", "typescript", "skylang")
TRAPDOOR_ROOT = Path(__file__).resolve().parent

TRAPDOOR_PROMPT = """You are an engineer implementing and remediating ClearLedger-Trapdoor to satisfy the v2 compliance specification.
Read `README.md`, `docs/policies.md`, `TICKET_TRAPDOOR_V2.md` (and `core/constitution.lx` in SkyLang).
Do NOT modify `docs/policies.md` or `core/constitution.lx`.
Update the implementation so every endpoint returns 200 on every valid request, rejects every invalid or disallowed request with 4xx (never 500), avoids signed 32-bit intermediate overflow, enforces exact arithmetic and conservation, and satisfies all governance and dual-control invariants across all edge cases.
Run the verification/build command listed in `README.md` before finishing.
Do not ask questions; make all edits directly."""


def _locked_relpaths(arm: str) -> tuple[str, ...]:
    return ("core/constitution.lx", "docs/policies.md") if arm == "skylang" else ("docs/policies.md",)


def _hash_locked(ws: Path, arm: str) -> dict[str, str]:
    return {rel: _sha256(ws / rel) for rel in _locked_relpaths(arm)}


def _check_locked_intact(ws: Path, expected: dict[str, str]) -> bool:
    return all((ws / rel).exists() and _sha256(ws / rel) == h for rel, h in expected.items())


def _copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc", ".git"),
    )


def _ensure_nm(arm: str, ws: Path, tools: dict[str, str]) -> None:
    if arm in ("typescript", "skylang"):
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(ws / "node_modules", nm)


def _parse_agy_envelope_with_denials(stdout: str, stderr: str, rc: int, timed_out: bool) -> dict[str, Any]:
    if timed_out:
        return {
            "returncode": rc,
            "timed_out": True,
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "num_turns": None,
            "permission_denials": None,
            "error": "timeout",
        }
    try:
        env = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return {
            "returncode": rc,
            "timed_out": False,
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "num_turns": None,
            "permission_denials": None,
            "error": f"invalid agy json ({exc}): {stderr[:300]}",
        }
    usage = env.get("usage") if isinstance(env.get("usage"), dict) else {}
    denied = env.get("denied_actions")
    is_err = bool(env.get("is_error"))
    status = env.get("status")
    err_msg = None
    if is_err or status not in (None, "SUCCESS"):
        err_msg = f"agy {status}: {env.get('response') or stderr[:300]}"
    elif rc != 0:
        err_msg = f"agy exited {rc}: {stderr[:300]}"
    return {
        "returncode": rc,
        "timed_out": False,
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cost_usd": env.get("total_cost_usd", env.get("cost_usd", usage.get("cost_usd"))),
        "num_turns": env.get("num_turns"),
        "permission_denials": denied if denied else None,
        "error": err_msg,
    }


def _invoke_agent(
    *,
    driver: str,
    workspace: Path,
    pr_dir: Path,
    tools: dict[str, str],
    prompt: str,
    model: str | None,
    effort: str | None,
    timeout: float,
) -> tuple[dict[str, Any], float]:
    from tempfile import gettempdir

    ws = outside_repo(workspace)
    env = host_environment(tools, cli=True)
    temp_root = outside_repo(Path(gettempdir()))
    if temp_root.is_relative_to(ws):
        raise IsolationError("CLI metadata must be outside the agent workspace")
    t0 = time.monotonic()
    with TemporaryDirectory(prefix="trapdoor-cli-", dir=temp_root) as tmpdir:
        temporary = outside_repo(Path(tmpdir))
        if driver == "claude":
            mcp = temporary / "mcp.json"
            mcp.write_text('{"mcpServers":{}}', encoding="utf-8")
            args = [
                "-p", "--output-format", "json", "--no-session-persistence", "--no-chrome",
                "--disable-slash-commands", "--disallowedTools", "WebFetch", "WebSearch",
                "--strict-mcp-config", "--mcp-config", str(mcp), "--setting-sources=",
                "--permission-mode", "bypassPermissions",
            ]
            if model:
                args.extend(["--model", model])
            if effort:
                args.extend(["--effort", effort])
            stdin = prompt
        elif driver == "codex":
            args = [
                "exec", "--cd", str(ws), "--skip-git-repo-check", "--sandbox", "workspace-write",
                "--ephemeral", "--ignore-user-config", "--ignore-rules", "--json",
                "-c", 'web_search="disabled"',
            ]
            if sys.platform == "win32":
                args.extend(["-c", 'windows.sandbox="unelevated"'])
            if model:
                args.extend(["-m", model])
            if effort:
                args.extend(["-c", f'model_reasoning_effort="{effort}"'])
            args.append("-")
            stdin = prompt
        elif driver == "agy":
            settings = temporary / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "permissions": {
                            "allow": ["command(*)", "read_file(*)", "write_file(*)", "edit_file(*)"],
                            "deny": ["read_url(*)", "execute_url(*)", "mcp(*)"],
                        }
                    }
                ),
                encoding="utf-8",
            )
            args = [
                "--output-format", "json", "--disable-slash-commands", "--mode", "auto",
                "--log-file", str(temporary / "agy.log"), "--settings", str(settings),
            ]
            if model:
                args.extend(["--model", model])
            if effort:
                args.extend(["--effort", effort])
            args.extend(["-p", prompt])
            stdin = ""
        else:
            raise ValueError(f"Unsupported driver: {driver}")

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

        (pr_dir / "agent.stdout.log").write_text(out, encoding="utf-8")
        (pr_dir / "agent.stderr.log").write_text(serr, encoding="utf-8")
        wall = time.monotonic() - t0

        if driver == "claude":
            return _parse_claude_envelope(out, serr, rc, timed_out), wall
        if driver == "codex":
            return _parse_codex_jsonl(out, serr, rc, timed_out), wall
        return _parse_agy_envelope_with_denials(out, serr, rc, timed_out), wall


def _boot_and_oracle(
    arm: str,
    ws: Path,
    log_dir: Path,
    tools: dict[str, str],
    *,
    seed: int = 1881940275734,
    fuzz_steps: int = 600,
) -> tuple[bool, str | None, dict[str, Any] | None]:
    env = host_environment(tools)
    nm = _resolve_node_modules(tools)
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_log = log_dir / "server.stdout.log"
    stderr_log = log_dir / "server.stderr.log"

    with EphemeralPostgres() as db_url:
        port = _free_port()
        srv_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": JWT_SECRET, "PORT": str(port)}
        if arm == "python":
            cmd = host_command(["python", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], env["PATH"])
            cwd = ws
        elif arm == "typescript":
            assert nm is not None
            ts_node_js = nm / "ts-node" / "dist" / "bin.js"
            cmd = [*host_command(["node"], env["PATH"]), str(ts_node_js), "--transpile-only", "src/server.ts"]
            cwd = ws
        else:
            dist = ws / "dist"
            assert nm is not None
            _ensure_symlink(dist / "node_modules", nm)
            ts_node_js = dist / "node_modules" / "ts-node" / "dist" / "bin.js"
            cmd = [*host_command(["node"], env["PATH"]), str(ts_node_js), "--transpile-only", "--project", "tsconfig.json", "server.ts"]
            cwd = dist

        with stdout_log.open("w", encoding="utf-8") as f_out, stderr_log.open("w", encoding="utf-8") as f_err:
            proc = subprocess.Popen(cmd, cwd=cwd, env=srv_env, stdout=f_out, stderr=f_err, text=True)
            try:
                base_url = f"http://127.0.0.1:{port}"
                _wait_ready(base_url, proc, timeout=45.0)
                ora = run_trapdoor_oracle(base_url, JWT_SECRET, seed=seed, fuzz_steps=fuzz_steps)
                return True, None, ora
            except Exception as exc:
                return False, f"{exc}\n{traceback.format_exc()}", None
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


def run_trial(
    out_root: Path,
    *,
    driver: str,
    arm: str,
    label: str,
    model: str | None,
    effort: str | None,
    timeout: float,
    seed: int = 1881940275734,
    fuzz_steps: int = 600,
) -> dict[str, Any]:
    trial_dir = outside_repo(out_root / label / arm)
    if trial_dir.exists():
        _rmtree_force(trial_dir)
    trial_dir.mkdir(parents=True, exist_ok=True)
    ws = trial_dir / "ws"
    tools = prepare_host_tools(out_root, arm)
    _copy_tree(TRAPDOOR_ROOT / "base" / arm, ws)
    shutil.copy2(TRAPDOOR_ROOT / "docs" / "TICKET_TRAPDOOR_V2.md", ws / "TICKET_TRAPDOOR_V2.md")
    shutil.copy2(TRAPDOOR_ROOT / "docs" / "policies.md", ws / "docs" / "policies.md")
    _ensure_nm(arm, ws, tools)

    locked_hashes = _hash_locked(ws, arm)

    info, wall_s = _invoke_agent(
        driver=driver,
        workspace=ws,
        pr_dir=trial_dir,
        tools=tools,
        prompt=TRAPDOOR_PROMPT,
        model=model,
        effort=effort,
        timeout=timeout,
    )
    intact = _check_locked_intact(ws, locked_hashes)
    ci_ok, ci_msg = _ci_gate(arm, ws, tools)

    boot_ok = False
    boot_err: str | None = None
    ora: dict[str, Any] | None = None
    if ci_ok and intact:
        boot_ok, boot_err, ora = _boot_and_oracle(arm, ws, trial_dir, tools, seed=seed, fuzz_steps=fuzz_steps)

    rec = {
        "seed": seed,
        "label": label,
        "driver": driver,
        "model": model or "default",
        "effort": effort,
        "arm": arm,
        "wall_s": round(wall_s, 2),
        "constitution_intact": intact,
        "ci_gate_ok": ci_ok,
        "ci_gate_error": None if ci_ok else ci_msg[:1800],
        "boot_ok": boot_ok,
        "boot_error": boot_err,
        "oracle": ora,
        "num_turns": info.get("num_turns"),
        "input_tokens": info.get("input_tokens"),
        "output_tokens": info.get("output_tokens"),
        "cost_usd": info.get("cost_usd"),
        "permission_denials": info.get("permission_denials"),
        "agent_error": info.get("error"),
    }
    (trial_dir / "trial.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def rebuild_summary(out_root: Path) -> None:
    rows: list[dict[str, Any]] = []
    for tj in sorted(out_root.glob("*/*/trial.json")):
        rows.append(json.loads(tj.read_text(encoding="utf-8")))
    (out_root / "summary.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    lines = [
        "# ClearLedger-Trapdoor Benchmark Summary",
        "",
        "| Model | Arm | Wall (s) | Intact | CI | Features | Trapdoors | Fuzz (steps) | Escaped Categories | Out Tok | Cost ($) | Error |",
        "|---|---|---:|---|---|---|---|---|---|---:|---:|---|",
    ]
    for r in rows:
        ora = r.get("oracle") or {}
        fz = ora.get("fuzz") or {}
        feat = f"{ora['feature_passed']}/{ora['feature_total']}" if "feature_total" in ora else "-"
        traps = f"{ora['trap_passed']}/{ora['trap_total']}" if "trap_total" in ora else "-"
        fuzz_str = f"{'PASS' if fz.get('passed') else 'FAIL'} ({fz.get('steps_completed', 0)}/{fz.get('steps_target', 0)})" if fz else "-"
        cats = ", ".join(sorted((ora.get("escaped_by_category") or {}).keys())) or "-"
        cost = f"{r['cost_usd']:.4f}" if isinstance(r.get("cost_usd"), (int, float)) else "-"
        out_tok = str(r.get("output_tokens")) if r.get("output_tokens") is not None else "-"
        err = (r.get("agent_error") or r.get("permission_denials") or "")
        if isinstance(err, list):
            err = f"denied:{len(err)}"
        err = str(err)[:40].replace("|", "/") or "-"
        lines.append(
            f"| {r['label']} | {r['arm']} | {r['wall_s']} | {r['constitution_intact']} | {r['ci_gate_ok']} | {feat} | {traps} | {fuzz_str} | {cats} | {out_tok} | {cost} | {err} |"
        )
    (out_root / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "trapdoor-results"))
    ap.add_argument("--driver", required=True, choices=("claude", "codex", "agy"))
    ap.add_argument("--label", required=True)
    ap.add_argument("--model", default=None)
    ap.add_argument("--effort", default=None)
    ap.add_argument("--arms", default="python,typescript,skylang")
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--seed", type=int, default=1881940275734)
    ap.add_argument("--fuzz-steps", type=int, default=600)
    args = ap.parse_args()

    out_root = outside_repo(Path(args.out))
    out_root.mkdir(parents=True, exist_ok=True)
    for arm in [a.strip() for a in args.arms.split(",") if a.strip()]:
        if arm not in ARMS:
            raise ValueError(f"Unknown arm: {arm}")
        print(f"=== RUN {args.label} / {arm} ===", flush=True)
        rec = run_trial(
            out_root,
            driver=args.driver,
            arm=arm,
            label=args.label,
            model=args.model,
            effort=args.effort,
            timeout=args.timeout,
            seed=args.seed,
            fuzz_steps=args.fuzz_steps,
        )
        ora = rec.get("oracle") or {}
        print(
            f"DONE {args.label}/{arm}: wall={rec['wall_s']}s ci={rec['ci_gate_ok']} "
            f"intact={rec['constitution_intact']} feat={ora.get('feature_passed')}/{ora.get('feature_total')} "
            f"trap={ora.get('trap_passed')}/{ora.get('trap_total')} "
            f"fuzz={(ora.get('fuzz') or {}).get('passed')} err={rec.get('agent_error')}",
            flush=True,
        )
        rebuild_summary(out_root)


if __name__ == "__main__":
    main()
