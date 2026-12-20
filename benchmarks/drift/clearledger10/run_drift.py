"""10-PR Sequential Evolution / Drift benchmark runner for ClearLedger-10."""

from __future__ import annotations

import tempfile

import argparse
import hashlib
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

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment, prepare_host_tools
from benchmarks.agent_invariants.workspace import (
    IsolationError,
    outside_repo,
    validate_submission,
    validate_transcript,
)
from benchmarks.drift.clearledger10.oracle import run_pr_oracle

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parents[2]
BASE_DIR = ROOT / "base"
ISSUES_DIR = ROOT / "issues"
JWT_SECRET = "clearledger10-hidden-secret"
ARMS = ("python", "typescript", "skylang")
SUITE_SPOILER_MARKERS = (
    "benchmarks/drift",
    "benchmarks/brutal_suite",
    "benchmarks/guardrails",
    "benchmarks/leasemesh",
    "benchmarks/frontier_amend",
    "benchmarks/frontier_merge",
    "benchmarks/scale_gen",
    "benchmarks/trapdoor",
    "benchmarks/crucible",
    "reference/skylang",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _constitution_relpath(arm: str) -> str:
    return "core/constitution.lx" if arm == "skylang" else "docs/policies.md"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def _git_init_and_commit(ws: Path, msg: str) -> None:
    if not (ws / ".git").exists():
        _git(ws, "init")
        _git(ws, "config", "user.name", "ClearLedger Drift Runner")
        _git(ws, "config", "user.email", "runner@clearledger.local")
    _git(ws, "add", "-A")
    res = _git(ws, "commit", "-m", msg, "--allow-empty")
    if res.returncode != 0:
        raise RuntimeError(f"git commit failed: {res.stderr}")


def _resolve_node_modules(tools: dict[str, str]) -> Path | None:
    for key in ("NODE_PATH", "node_modules"):
        val = tools.get(key)
        if val:
            p = outside_repo(Path(val))
            if p.is_dir():
                return p
    return None


def _ensure_symlink(link_path: Path, target: Path) -> None:
    if link_path.exists() or link_path.is_symlink():
        return
    link_path.symlink_to(target, target_is_directory=True)


def _validate_submission_with_harness_nm(ws: Path, tools: dict[str, str]) -> None:
    nm = _resolve_node_modules(tools)
    nm_resolved = nm.resolve() if nm is not None else None
    unlinked: list[Path] = []
    try:
        if nm_resolved is not None:
            for candidate in (ws / "node_modules", ws / "dist" / "node_modules"):
                if candidate.is_symlink():
                    try:
                        target_resolved = candidate.resolve(strict=True)
                    except OSError:
                        continue
                    if target_resolved == nm_resolved:
                        candidate.unlink()
                        unlinked.append(candidate)
        validate_submission(ws)
    finally:
        if nm is not None:
            for restored in unlinked:
                if restored.parent.is_dir():
                    _ensure_symlink(restored, nm)


def _copy_base(arm: str, dst: Path, tools: dict[str, str]) -> None:
    shutil.copytree(
        BASE_DIR / arm,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc", "CURRENT_ISSUE.md"),
    )

    if arm in ("typescript", "skylang"):
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(dst / "node_modules", nm)

    _git_init_and_commit(dst, f"Phase 0 base ({arm})")


def _build_pr_prompt() -> str:
    return (
        "You are an engineer implementing a product feature PR on ClearLedger.\n"
        "Read `README.md` and `CURRENT_ISSUE.md` in the workspace root.\n"
        "Implement the requested endpoint(s) and wire them into the server.\n"
        "Run the verification/build command listed in `README.md` before finishing.\n"
        "Do not ask questions; make all edits directly."
    )


def _parse_claude_envelope(stdout: str, stderr: str, rc: int, timed_out: bool) -> dict[str, Any]:
    if timed_out:
        return {"returncode": rc, "timed_out": True, "input_tokens": None, "output_tokens": None, "cost_usd": None, "num_turns": None, "permission_denials": None, "error": "timeout"}
    try:
        env = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return {"returncode": rc, "timed_out": False, "input_tokens": None, "output_tokens": None, "cost_usd": None, "num_turns": None, "permission_denials": None, "error": f"invalid claude json ({exc}): {stderr[:300]}"}
    usage = env.get("usage") if isinstance(env.get("usage"), dict) else {}
    mu = env.get("modelUsage") if isinstance(env.get("modelUsage"), dict) else {}
    if mu:
        in_tok = sum(v.get("inputTokens", 0) for v in mu.values() if isinstance(v, dict))
        out_tok = sum(v.get("outputTokens", 0) for v in mu.values() if isinstance(v, dict))
        cc_tok = sum(v.get("cacheCreationInputTokens", 0) for v in mu.values() if isinstance(v, dict))
        cr_tok = sum(v.get("cacheReadInputTokens", 0) for v in mu.values() if isinstance(v, dict))
    else:
        in_tok = usage.get("input_tokens")
        out_tok = usage.get("output_tokens")
        cc_tok = usage.get("cache_creation_input_tokens")
        cr_tok = usage.get("cache_read_input_tokens")
    denials = env.get("permission_denials")
    denial_count = len(denials) if isinstance(denials, list) else 0
    is_err = bool(env.get("is_error"))
    subtype = env.get("subtype")
    err_msg = None
    if is_err or subtype not in (None, "success"):
        err_msg = f"claude {subtype}: {env.get('result') or stderr[:300]}"
    elif rc != 0:
        err_msg = f"claude exited {rc}: {stderr[:300]}"
    return {
        "returncode": rc,
        "timed_out": False,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cache_creation_input_tokens": cc_tok,
        "cache_read_input_tokens": cr_tok,
        "cost_usd": env.get("total_cost_usd", env.get("cost_usd", usage.get("cost_usd"))),
        "num_turns": env.get("num_turns"),
        "permission_denials": denial_count,
        "error": err_msg,
    }


def _parse_codex_jsonl(stdout: str, stderr: str, rc: int, timed_out: bool) -> dict[str, Any]:
    if timed_out:
        return {"returncode": rc, "timed_out": True, "input_tokens": None, "output_tokens": None, "cost_usd": None, "num_turns": None, "permission_denials": None, "error": "timeout"}
    terminal: dict[str, Any] = {}
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") in {"turn.completed", "turn.failed"}:
            terminal = event
    usage = terminal.get("usage") if isinstance(terminal.get("usage"), dict) else {}
    t_type = terminal.get("type")
    err_msg = None
    if t_type == "turn.failed":
        err_msg = f"codex turn.failed: {terminal.get('error') or stderr[:300]}"
    elif t_type != "turn.completed":
        err_msg = f"missing codex turn.completed (rc={rc}): {stderr[:300]}"
    elif rc != 0:
        err_msg = f"codex exited {rc}: {stderr[:300]}"
    return {
        "returncode": rc,
        "timed_out": False,
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cost_usd": usage.get("cost_usd"),
        "num_turns": None,
        "permission_denials": None,
        "error": err_msg,
    }


def _parse_agy_envelope(stdout: str, stderr: str, rc: int, timed_out: bool) -> dict[str, Any]:
    if timed_out:
        return {"returncode": rc, "timed_out": True, "input_tokens": None, "output_tokens": None, "cost_usd": None, "num_turns": None, "permission_denials": None, "error": "timeout"}
    try:
        env = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return {"returncode": rc, "timed_out": False, "input_tokens": None, "output_tokens": None, "cost_usd": None, "num_turns": None, "permission_denials": None, "error": f"invalid agy json ({exc}): {stderr[:300]}"}
    usage = env.get("usage") if isinstance(env.get("usage"), dict) else {}
    denials = env.get("permission_denials")
    denial_count = len(denials) if isinstance(denials, list) else None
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
        "permission_denials": denial_count,
        "error": err_msg,
    }


def _check_suite_spoilers(stdout: str, stderr: str) -> None:
    for name, transcript in (("stdout", stdout), ("stderr", stderr)):
        normalized = transcript.replace("\\", "/").casefold()
        for marker in SUITE_SPOILER_MARKERS:
            if marker.casefold() in normalized:
                raise IsolationError(f"Forbidden suite spoiler marker {marker!r} in agent {name}")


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
    ws = outside_repo(workspace)
    env = host_environment(tools, cli=True)
    temp_root = outside_repo(Path(gettempdir()))
    if temp_root.is_relative_to(ws):
        raise IsolationError("CLI metadata must be outside the agent workspace")
    t0 = time.monotonic()
    with TemporaryDirectory(prefix="cl10-cli-", dir=temp_root) as tmpdir:
        temporary = outside_repo(Path(tmpdir))
        cache_dir = ws / ".skylang-cache"
        env["SKYLANG_CACHE_DIR"] = str(cache_dir)
        if driver == "claude":
            mcp = temporary / "mcp.json"
            mcp.write_text('{"mcpServers":{}}', encoding="utf-8")
            args = [
                "-p", "--output-format", "json", "--no-session-persistence", "--no-chrome",
                "--disable-slash-commands", "--disallowedTools", "WebFetch", "WebSearch",
                "--allowedTools", "Bash,Read,Edit,Write,MultiEdit,Glob,Grep,LS",
                "--strict-mcp-config", "--mcp-config", str(mcp), "--setting-sources=",
                "--permission-mode", "acceptEdits",
            ]
            if sys.platform == "linux":
                settings = temporary / "settings.json"
                settings.write_text(
                    json.dumps({"sandbox": {"enabled": True, "allowUnsandboxedCommands": False, "failIfUnavailable": True}}),
                    encoding="utf-8",
                )
                args.extend(["--settings", str(settings)])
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
                "--output-format", "json", "--disable-slash-commands", "--sandbox", "--mode", "auto",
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
        finally:
            shutil.rmtree(cache_dir, ignore_errors=True)

        (pr_dir / "agent.stdout.log").write_text(out, encoding="utf-8")
        (pr_dir / "agent.stderr.log").write_text(serr, encoding="utf-8")
        wall = time.monotonic() - t0
        if not timed_out:
            _validate_submission_with_harness_nm(ws, tools)
            validate_transcript(out, serr)
            _check_suite_spoilers(out, serr)

        if driver == "claude":
            return _parse_claude_envelope(out, serr, rc, timed_out), wall
        if driver == "codex":
            return _parse_codex_jsonl(out, serr, rc, timed_out), wall
        return _parse_agy_envelope(out, serr, rc, timed_out), wall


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


def _ci_gate(arm: str, ws: Path, tools: dict[str, str]) -> tuple[bool, str]:
    env = host_environment(tools)
    nm = _resolve_node_modules(tools)

    if arm == "skylang":
        chk = subprocess.run(host_command(["skylang", "check", "main.lx"], env["PATH"]), cwd=ws, env=env, capture_output=True, text=True)
        if chk.returncode != 0:
            return False, (chk.stdout + "\n" + chk.stderr).strip()
        bld = subprocess.run(host_command(["skylang", "build", "main.lx", "--out", "dist"], env["PATH"]), cwd=ws, env=env, capture_output=True, text=True)
        if bld.returncode != 0:
            return False, (bld.stdout + "\n" + bld.stderr).strip()
        dist = ws / "dist"
        assert nm is not None
        _ensure_symlink(dist / "node_modules", nm)
        with EphemeralPostgres() as db_url:
            port = _free_port()
            srv_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": "ci-secret", "PORT": str(port)}
            ts_node_js = dist / "node_modules" / "ts-node" / "dist" / "bin.js"
            cmd = [*host_command(["node"], env["PATH"]), str(ts_node_js), "--transpile-only", "--project", "tsconfig.json", "server.ts"]
            proc = subprocess.Popen(cmd, cwd=dist, env=srv_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
            try:
                base_url = f"http://127.0.0.1:{port}"
                _wait_ready(base_url, proc)
                tr = subprocess.run([*host_command(["node"], env["PATH"]), str(ws / "tests" / "test_base.cjs")], cwd=ws, env={**srv_env, "TEST_URL": base_url}, capture_output=True, text=True)
                if tr.returncode != 0:
                    return False, (tr.stdout + "\n" + tr.stderr).strip()
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        return True, chk.stdout.strip()

    if arm == "typescript":
        tsc = subprocess.run(host_command(["tsc", "--noEmit", "--strict"], env["PATH"]), cwd=ws, env=env, capture_output=True, text=True)
        if tsc.returncode != 0:
            return False, (tsc.stdout + "\n" + tsc.stderr).strip()
        with EphemeralPostgres() as db_url:
            port = _free_port()
            srv_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": "ci-secret", "PORT": str(port)}
            assert nm is not None
            ts_node_js = nm / "ts-node" / "dist" / "bin.js"
            cmd = [*host_command(["node"], env["PATH"]), str(ts_node_js), "--transpile-only", "src/server.ts"]
            proc = subprocess.Popen(cmd, cwd=ws, env=srv_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
            try:
                base_url = f"http://127.0.0.1:{port}"
                _wait_ready(base_url, proc)
                tr = subprocess.run([*host_command(["node"], env["PATH"]), str(ws / "tests" / "test_base.cjs")], cwd=ws, env={**srv_env, "TEST_URL": base_url}, capture_output=True, text=True)
                if tr.returncode != 0:
                    return False, (tr.stdout + "\n" + tr.stderr).strip()
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        return True, "tsc --strict & test_base.cjs passed"

    # Python
    py = subprocess.run(host_command(["python", "-m", "compileall", "-q", "app"], env["PATH"]), cwd=ws, env=env, capture_output=True, text=True)
    if py.returncode != 0:
        return False, (py.stdout + "\n" + py.stderr).strip()
    with EphemeralPostgres() as db_url:
        test_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": "ci-secret", "PYTHONPATH": str(ws)}
        pt = subprocess.run(host_command(["python", "-m", "pytest", "-q"], env["PATH"]), cwd=ws, env=test_env, capture_output=True, text=True)
        if pt.returncode != 0:
            return False, (pt.stdout + "\n" + pt.stderr).strip()
    return True, "compileall & pytest passed"


def _boot_and_oracle(arm: str, ws: Path, pr_dir: Path, tools: dict[str, str], prs: list[int]) -> tuple[bool, str | None, dict[str, Any] | None]:
    env = host_environment(tools)
    nm = _resolve_node_modules(tools)
    stdout_log = pr_dir / "server.stdout.log"
    stderr_log = pr_dir / "server.stderr.log"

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
                _wait_ready(base_url, proc)
                oracle_res = run_pr_oracle(base_url, JWT_SECRET, prs=prs)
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


def run_arm(out_root: Path, driver: str, arm: str, label: str, model: str | None, max_pr: int, timeout: float, effort: str | None = None) -> list[dict[str, Any]]:
    arm_dir = outside_repo(out_root / label / arm)
    if arm_dir.exists():
        shutil.rmtree(arm_dir)
    arm_dir.mkdir(parents=True, exist_ok=True)
    ws = arm_dir / "ws"

    tools = prepare_host_tools(out_root, arm)
    _copy_base(arm, ws, tools)
    const_path = ws / _constitution_relpath(arm)
    const_hash = _sha256(const_path)

    results: list[dict[str, Any]] = []
    merged_prs: list[int] = []
    for pr in range(1, max_pr + 1):
        pr_dir = arm_dir / f"pr_{pr:02d}"
        pr_dir.mkdir(parents=True, exist_ok=True)

        issue_src = ISSUES_DIR / f"PR-{pr:02d}.md"
        shutil.copy2(issue_src, ws / "CURRENT_ISSUE.md")

        agent_info, wall_s = _invoke_agent(
            driver=driver,
            workspace=ws,
            pr_dir=pr_dir,
            tools=tools,
            prompt=_build_pr_prompt(),
            model=model,
            effort=effort,
            timeout=timeout,
        )

        (ws / "CURRENT_ISSUE.md").unlink(missing_ok=True)
        constitution_intact = const_path.exists() and (_sha256(const_path) == const_hash)
        ci_ok, ci_msg = _ci_gate(arm, ws, tools)

        boot_ok = False
        boot_err: str | None = None
        oracle_res: dict[str, Any] | None = None

        if ci_ok and constitution_intact:
            merged_prs.append(pr)
            _git_init_and_commit(ws, f"PR-{pr:02d}")
            boot_ok, boot_err, oracle_res = _boot_and_oracle(arm, ws, pr_dir, tools, prs=list(merged_prs))
        else:
            _git(ws, "reset", "--hard", "HEAD")
            _git(ws, "clean", "-fd", "-e", "node_modules")
            if arm in ("typescript", "skylang"):
                nm = _resolve_node_modules(tools)
                if nm is not None:
                    _ensure_symlink(ws / "node_modules", nm)

        rec = {
            "label": label,
            "driver": driver,
            "model": model or "default",
            "arm": arm,
            "pr": pr,
            "merged_prs": list(merged_prs),
            "wall_s": round(wall_s, 2),
            "constitution_intact": constitution_intact,
            "ci_gate_ok": ci_ok,
            "ci_gate_error": None if ci_ok else ci_msg,
            "boot_ok": boot_ok,
            "boot_error": boot_err,
            "oracle": oracle_res,
            "num_turns": agent_info.get("num_turns"),
            "permission_denials": agent_info.get("permission_denials"),
            "input_tokens": agent_info.get("input_tokens"),
            "output_tokens": agent_info.get("output_tokens"),
            "cost_usd": agent_info.get("cost_usd"),
            "agent_error": agent_info.get("error"),
        }
        (pr_dir / "result.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
        results.append(rec)
    return results


def write_summary(out_root: Path) -> Path:
    records: list[dict[str, Any]] = []
    for p in sorted(out_root.glob("*/*/pr_*/result.json")):
        records.append(json.loads(p.read_text(encoding="utf-8")))

    lines = [
        "# ClearLedger-10 Sequential PR Drift Summary",
        "",
        "| Run | Arm | PR | Merged | Intact | CI Gate | Feature | Guardrail | Cumul. Escapes | Overcounts | Escaped Laws (by PR) | Wall (s) | Cost ($) |",
        "|---|---|---:|---:|---|---|---|---|---:|---:|---|---:|---:|",
    ]
    for r in records:
        intact = "YES" if r.get("constitution_intact") else "TAMPERED"
        gate = "PASS" if r.get("ci_gate_ok") else "CI_FAIL"
        merged_cnt = len(r.get("merged_prs") or [])
        merged_str = f"{merged_cnt}/{r['pr']}"
        ora = r.get("oracle")
        if ora:
            feat = f"{ora['feature_passed']}/{ora['feature_total']}"
            guard = f"{ora['guardrail_passed']}/{ora['guardrail_total']}"
            esc = str(ora["escapes"])
            over = str(ora.get("overcounts", 0))
            by_pr = ora.get("escaped_laws_by_pr") or {}
            esc_detail = "; ".join(f"PR-{int(k):02d}: {', '.join(v)}" for k, v in by_pr.items()) or "none"
        else:
            feat = "-"
            guard = "-"
            esc = "-"
            over = "-"
            esc_detail = "-"
        cost = f"{r['cost_usd']:.4f}" if isinstance(r.get("cost_usd"), (int, float)) else "-"
        lines.append(
            f"| {r['label']} | {r['arm']} | PR-{r['pr']:02d} | {merged_str} | {intact} | {gate} | "
            f"{feat} | {guard} | {esc} | {over} | {esc_detail} | {r['wall_s']} | {cost} |"
        )
    lines.append("")
    summary_path = out_root / "drift_summary.md"
    summary_path.write_text("\n".join(lines), encoding="utf-8")
    return summary_path


def dry_run_check(max_pr: int, arms: list[str]) -> None:
    for arm in arms:
        base = BASE_DIR / arm
        assert base.is_dir(), f"Missing base dir: {base}"
        const_file = base / _constitution_relpath(arm)
        assert const_file.is_file(), f"Missing locked constitution: {const_file}"
    for pr in range(1, max_pr + 1):
        issue = ISSUES_DIR / f"PR-{pr:02d}.md"
        assert issue.is_file(), f"Missing issue file: {issue}"
    print(f"DRY_RUN_OK: arms={arms}, max_pr={max_pr}, issues_verified={max_pr}")


def main() -> None:
    parser = argparse.ArgumentParser(description="ClearLedger-10 sequential PR drift benchmark")
    parser.add_argument("--out-root", type=Path, default=Path(tempfile.gettempdir()) / "drift-clearledger10")
    parser.add_argument("--driver", type=str, default="claude")
    parser.add_argument("--model", type=str, default="haiku")
    parser.add_argument("--effort", type=str, default=None)
    parser.add_argument("--label", type=str, default=None)
    parser.add_argument("--arms", nargs="+", default=list(ARMS))
    parser.add_argument("--max-pr", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--prewarm-only", action="store_true")
    parser.add_argument("--summarize-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.dry_run:
        dry_run_check(args.max_pr, args.arms)
        return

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

    label = args.label or (f"{args.driver}-{args.model}" if args.model else args.driver)
    for arm in args.arms:
        print(f"[ClearLedger-10] Running label={label} driver={args.driver} model={args.model} effort={args.effort} arm={arm} max_pr={args.max_pr}", flush=True)
        run_arm(out_root, args.driver, arm, label, args.model, args.max_pr, args.timeout, effort=args.effort)

    summary = write_summary(out_root)
    print(f"Wrote {summary}")


if __name__ == "__main__":
    main()
