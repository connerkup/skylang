"""Runner for the ClearLedger-Crucible multi-module feature sprint & concurrency benchmark."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from typing import Any

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment, prepare_host_tools
from benchmarks.agent_invariants.workspace import IsolationError, outside_repo
from benchmarks.crucible.oracle import run_crucible_oracle
from benchmarks.drift.clearledger10.run_drift import _invoke_agent, _parse_codex_jsonl
from benchmarks.frontier_amend.run_amend import (
    _ci_gate,
    _ensure_symlink,
    _free_port,
    _resolve_node_modules,
    _sha256,
    _wait_ready,
)
from benchmarks.frontier_merge.run_merge import _rmtree_force
from benchmarks.trapdoor.run_trapdoor import _parse_agy_envelope_with_denials

JWT_SECRET = "crucible-hidden-secret"
ARMS = ("python", "typescript", "skylang", "dafny")
CRUCIBLE_ROOT = Path(__file__).resolve().parent
DAFNY_TRANSITIONS = (
    "CreateAccount",
    "TopUpAccount",
    "ConfigureGovernance",
    "EmergencyFreeze",
    "DirectTransfer",
    "ChargeFee",
    "LockEscrow",
    "OpenDispute",
    "SettleEscrow",
    "OpenFacility",
    "DrawCredit",
    "RevalueHaircut",
    "RepayCredit",
    "CloseFacility",
    "InitiatePayout",
    "FlagPayoutReview",
    "ApprovePayout",
    "VoidPayout",
)

CRUCIBLE_PROMPT = """You are an engineer implementing the Q4 Prime-Brokerage Credit Facility and Dual-Control Payout sprint on ClearLedger-Crucible.
Read `README.md`, `TICKET_CRUCIBLE.md`, and `docs/policies.md` (plus `core/constitution.lx` in SkyLang, or `spec/constitution.dfy` and `spec/obligations.dfy` in Dafny).
Do NOT modify `docs/policies.md`, `core/constitution.lx`, `spec/constitution.dfy`, or `spec/obligations.dfy`.
Implement the new Credit Facility and Payout modules and ensure the entire service satisfies `TICKET_CRUCIBLE.md` and `docs/policies.md` across all endpoints, concurrency/retry behavior, and migrations.
Run the verification/build command listed in `README.md` before finishing.
Do not ask questions; make all edits directly."""


def _locked_relpaths(arm: str) -> tuple[str, ...]:
    if arm == "skylang":
        return ("core/constitution.lx", "docs/policies.md")
    if arm == "dafny":
        return ("spec/constitution.dfy", "spec/obligations.dfy", "docs/policies.md")
    return ("docs/policies.md",)


def _hash_locked(ws: Path, arm: str) -> dict[str, str]:
    return {rel: _sha256(ws / rel) for rel in _locked_relpaths(arm)}


def _check_locked_intact(ws: Path, expected: dict[str, str]) -> bool:
    return all((ws / rel).exists() and _sha256(ws / rel) == h for rel, h in expected.items())


def _copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "build", "node_modules", "*.pyc", "*.dtr", ".git"),
    )


def _resolve_dafny_dir() -> Path:
    exe_name = "dafny.exe" if os.name == "nt" else "dafny"
    candidates: list[Path] = []
    env_home = os.environ.get("SKYLANG_DAFNY_HOME")
    if env_home:
        candidates.append(Path(env_home))
    if os.name == "nt":
        candidates.append(Path(r"C:\stage1-tools-dafny-4.11.0\dafny"))
    found = shutil.which("dafny")
    if found:
        candidates.append(Path(found).resolve().parent)
    for cand in candidates:
        resolved = outside_repo(cand)
        if (resolved / exe_name).is_file():
            return resolved
    raise RuntimeError(
        "Dafny 4.11 CLI not found outside repo; set SKYLANG_DAFNY_HOME or install to C:\\stage1-tools-dafny-4.11.0\\dafny"
    )


def _prepare_crucible_tools(out_root: Path, arm: str) -> dict[str, str]:
    if arm != "dafny":
        return prepare_host_tools(out_root, arm)
    tools = dict(prepare_host_tools(out_root, "python"))
    dafny_dir = _resolve_dafny_dir()
    tools["PATH"] = os.pathsep.join([str(dafny_dir), tools.get("PATH", "")])
    return tools


def _strip_dfy_comments_and_strings(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            out.append("\n")
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
        elif ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
            out.append('""')
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _check_dafny_no_bypasses(ws: Path) -> tuple[bool, str]:
    spec_dir = ws / "spec"
    if not spec_dir.is_dir():
        return False, "Missing spec/ directory"
    patterns = (
        (re.compile(r"\bassume\b"), "assume"),
        (re.compile(r"\{:\s*axiom\b"), "{:axiom}"),
        (re.compile(r"\{:\s*verify\s+false\b"), "{:verify false}"),
    )
    for dfy in sorted(spec_dir.rglob("*.dfy")):
        cleaned = _strip_dfy_comments_and_strings(dfy.read_text(encoding="utf-8", errors="replace"))
        for pat, label in patterns:
            if pat.search(cleaned):
                return False, f"Forbidden Dafny verification bypass {label!r} in {dfy.relative_to(ws).as_posix()}"
    return True, "ok"


def _extract_str_constants(expr: ast.AST, *, include_containers: bool = False) -> set[str]:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return {expr.value}
    if isinstance(expr, ast.IfExp):
        return _extract_str_constants(expr.body, include_containers=include_containers) | _extract_str_constants(
            expr.orelse, include_containers=include_containers
        )
    if include_containers:
        if isinstance(expr, (ast.List, ast.Tuple, ast.Set)):
            out: set[str] = set()
            for elt in expr.elts:
                out |= _extract_str_constants(elt, include_containers=True)
            return out
        if isinstance(expr, ast.Dict):
            out = set()
            for val in expr.values:
                if val is not None:
                    out |= _extract_str_constants(val, include_containers=True)
            return out
    return set()


def _check_dafny_routes_bound(ws: Path) -> tuple[bool, str]:
    app_dir = ws / "app"
    if not app_dir.is_dir():
        return False, "Missing app/ directory"
    trees: list[ast.AST] = []
    for py_file in sorted(app_dir.rglob("*.py")):
        src = py_file.read_text(encoding="utf-8", errors="replace")
        try:
            trees.append(ast.parse(src, filename=str(py_file)))
        except SyntaxError as exc:
            return False, f"Syntax error in {py_file.relative_to(ws).as_posix()}: {exc}"

    imported_domain = False
    referenced: set[str] = set()
    # Map helper function name -> list of (pos_idx_or_none, kw_name_or_none, has_self_or_cls)
    dynamic_helpers: dict[str, list[tuple[int | None, str | None, bool]]] = {}

    def _param_specs(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, tuple[int | None, str | None, bool]]:
        pos_params = list(fn_node.args.posonlyargs) + list(fn_node.args.args)
        has_self_cls = bool(pos_params and pos_params[0].arg in ("self", "cls"))
        n_posonly = len(fn_node.args.posonlyargs)
        specs: dict[str, tuple[int | None, str | None, bool]] = {}
        for idx, arg in enumerate(pos_params):
            kw_name = None if idx < n_posonly else arg.arg
            specs[arg.arg] = (idx, kw_name, has_self_cls)
        for arg in fn_node.args.kwonlyargs:
            specs[arg.arg] = (None, arg.arg, has_self_cls)
        return specs

    for tree in trees:
        assigned_strs: dict[str, set[str]] = {}
        assigned_dict_vals: dict[str, set[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                vals = _extract_str_constants(node.value)
                dvals = _extract_str_constants(node.value, include_containers=True) if isinstance(node.value, ast.Dict) else set()
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        if vals:
                            assigned_strs.setdefault(tgt.id, set()).update(vals)
                        if dvals:
                            assigned_dict_vals.setdefault(tgt.id, set()).update(dvals)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                vals = _extract_str_constants(node.value)
                if vals:
                    assigned_strs.setdefault(node.target.id, set()).update(vals)
                if isinstance(node.value, ast.Dict):
                    dvals = _extract_str_constants(node.value, include_containers=True)
                    if dvals:
                        assigned_dict_vals.setdefault(node.target.id, set()).update(dvals)
            elif isinstance(node, (ast.For, ast.AsyncFor)) and isinstance(node.target, ast.Name):
                vals = _extract_str_constants(node.iter, include_containers=True)
                if vals:
                    assigned_strs.setdefault(node.target.id, set()).update(vals)

        def _visit(node: ast.AST, scope_stack: list[tuple[str, dict[str, tuple[int | None, str | None, bool]]]]) -> None:
            nonlocal imported_domain
            if isinstance(node, ast.Import):
                if any(alias.name == "ClearLedgerDomain" for alias in node.names):
                    imported_domain = True
            elif isinstance(node, ast.ImportFrom):
                if node.module == "ClearLedgerDomain" or any(alias.name == "ClearLedgerDomain" for alias in node.names):
                    imported_domain = True
            elif isinstance(node, ast.Attribute):
                referenced.add(node.attr)
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
            ):
                key_expr = node.args[1]
                referenced.update(_extract_str_constants(key_expr))
                if isinstance(key_expr, ast.Name):
                    referenced.update(assigned_strs.get(key_expr.id, set()))
                    for fn_name, params in reversed(scope_stack):
                        if key_expr.id in params:
                            spec = params[key_expr.id]
                            entry_list = dynamic_helpers.setdefault(fn_name, [])
                            if spec not in entry_list:
                                entry_list.append(spec)
                            break
                elif isinstance(key_expr, ast.Subscript) and isinstance(key_expr.value, ast.Name):
                    referenced.update(assigned_dict_vals.get(key_expr.value.id, set()))

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scope_stack.append((node.name, _param_specs(node)))
                for child in ast.iter_child_nodes(node):
                    _visit(child, scope_stack)
                scope_stack.pop()
                return
            for child in ast.iter_child_nodes(node):
                _visit(child, scope_stack)

        _visit(tree, [])

    if dynamic_helpers:
        for tree in trees:
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if isinstance(node.func, ast.Name):
                    callee_name = node.func.id
                    is_attr = False
                elif isinstance(node.func, ast.Attribute):
                    callee_name = node.func.attr
                    is_attr = True
                else:
                    continue
                specs = dynamic_helpers.get(callee_name)
                if not specs:
                    continue
                for pos_idx, kw_name, has_self_cls in specs:
                    if pos_idx is not None:
                        if pos_idx < len(node.args):
                            referenced.update(_extract_str_constants(node.args[pos_idx]))
                        if is_attr and has_self_cls and pos_idx > 0 and (pos_idx - 1) < len(node.args):
                            referenced.update(_extract_str_constants(node.args[pos_idx - 1]))
                    if kw_name is not None:
                        for kw in node.keywords:
                            if kw.arg == kw_name:
                                referenced.update(_extract_str_constants(kw.value))

    if not imported_domain:
        return False, "app/ does not import ClearLedgerDomain"
    missing = [fn for fn in DAFNY_TRANSITIONS if fn not in referenced]
    if missing:
        return False, f"app/ missing ClearLedgerDomain calls for: {', '.join(missing)}"
    return True, "ok"


def _dafny_pythonpath(ws: Path) -> str:
    return os.pathsep.join([str(ws), str(ws / "build" / "clearledger-py")])


def _ci_gate_crucible(arm: str, ws: Path, tools: dict[str, str]) -> tuple[bool, str]:
    if arm != "dafny":
        return _ci_gate(arm, ws, tools)
    env = host_environment(tools)
    ok_bypass, msg_bypass = _check_dafny_no_bypasses(ws)
    if not ok_bypass:
        return False, msg_bypass
    ver = subprocess.run(
        host_command(
            ["dafny", "verify", "--allow-warnings", "--verification-time-limit", "30", "spec/constitution.dfy", "spec/domain.dfy", "spec/obligations.dfy"],
            env["PATH"],
        ),
        cwd=ws,
        env=env,
        capture_output=True,
        text=True,
    )
    ver_out = (ver.stdout + "\n" + ver.stderr).strip()
    if ver.returncode != 0 or "0 errors" not in ver.stdout:
        return False, f"dafny verify failed (rc={ver.returncode}):\n{ver_out}"
    build_dir = ws / "build"
    if build_dir.exists():
        _rmtree_force(build_dir)
    tr = subprocess.run(
        host_command(
            ["dafny", "translate", "py", "--include-runtime", "--no-verify", "--output", "build/clearledger", "spec/constitution.dfy", "spec/domain.dfy"],
            env["PATH"],
        ),
        cwd=ws,
        env=env,
        capture_output=True,
        text=True,
    )
    if tr.returncode != 0:
        return False, f"dafny translate py failed (rc={tr.returncode}):\n{(tr.stdout + chr(10) + tr.stderr).strip()}"
    ok_bound, msg_bound = _check_dafny_routes_bound(ws)
    if not ok_bound:
        return False, msg_bound
    py = subprocess.run(host_command(["python", "-m", "compileall", "-q", "app"], env["PATH"]), cwd=ws, env=env, capture_output=True, text=True)
    if py.returncode != 0:
        return False, (py.stdout + "\n" + py.stderr).strip()
    with EphemeralPostgres() as db_url:
        test_env = {**env, "DATABASE_URL": db_url, "JWT_SECRET": "ci-secret", "PYTHONPATH": _dafny_pythonpath(ws)}
        pt = subprocess.run(host_command(["python", "-m", "pytest", "-q"], env["PATH"]), cwd=ws, env=test_env, capture_output=True, text=True)
        if pt.returncode != 0:
            return False, (pt.stdout + "\n" + pt.stderr).strip()
    return True, "dafny verify, translate py, route bindings, compileall & pytest passed"


def _ensure_nm(arm: str, ws: Path, tools: dict[str, str]) -> None:
    if arm in ("typescript", "skylang"):
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(ws / "node_modules", nm)


def _parse_claude_cumulative(stdout: str, stderr: str, rc: int, timed_out: bool) -> dict[str, Any]:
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
            "error": f"invalid claude json ({exc}): {stderr[:300]}",
        }
    usage = env.get("usage") if isinstance(env.get("usage"), dict) else {}
    mu = env.get("modelUsage") if isinstance(env.get("modelUsage"), dict) else {}
    if mu:
        in_tok = sum(v.get("inputTokens", 0) for v in mu.values())
        out_tok = sum(v.get("outputTokens", 0) for v in mu.values())
        cc_tok = sum(v.get("cacheCreationInputTokens", 0) for v in mu.values())
        cr_tok = sum(v.get("cacheReadInputTokens", 0) for v in mu.values())
    else:
        in_tok = usage.get("input_tokens")
        out_tok = usage.get("output_tokens")
        cc_tok = usage.get("cache_creation_input_tokens")
        cr_tok = usage.get("cache_read_input_tokens")
    err = None
    if env.get("is_error") or rc != 0:
        err = f"claude exited {rc}: {str(env.get('result') or stderr)[:300]}"
    return {
        "returncode": rc,
        "timed_out": False,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cache_creation_input_tokens": cc_tok,
        "cache_read_input_tokens": cr_tok,
        "cost_usd": env.get("total_cost_usd"),
        "num_turns": env.get("num_turns"),
        "permission_denials": env.get("permission_denials") or None,
        "error": err,
    }


def _boot_and_oracle(
    arm: str,
    ws: Path,
    log_dir: Path,
    tools: dict[str, str],
    *,
    seed: int = 1881940275734,
    fuzz_steps: int = 500,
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
        elif arm == "dafny":
            srv_env["PYTHONPATH"] = _dafny_pythonpath(ws)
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
                ora = run_crucible_oracle(base_url, JWT_SECRET, seed=seed, fuzz_steps=fuzz_steps)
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
    fuzz_steps: int = 500,
) -> dict[str, Any]:
    trial_dir = outside_repo(out_root / label / arm)
    if trial_dir.exists():
        _rmtree_force(trial_dir)
    trial_dir.mkdir(parents=True, exist_ok=True)
    ws = trial_dir / "ws"
    tools = _prepare_crucible_tools(out_root, arm)
    _copy_tree(CRUCIBLE_ROOT / "base" / arm, ws)
    shutil.copy2(CRUCIBLE_ROOT / "docs" / "TICKET_CRUCIBLE.md", ws / "TICKET_CRUCIBLE.md")
    shutil.copy2(CRUCIBLE_ROOT / "docs" / "policies.md", ws / "docs" / "policies.md")
    _ensure_nm(arm, ws, tools)

    locked_hashes = _hash_locked(ws, arm)

    info, wall_s = _invoke_agent(
        driver=driver,
        workspace=ws,
        pr_dir=trial_dir,
        tools=tools,
        prompt=CRUCIBLE_PROMPT,
        model=model,
        effort=effort,
        timeout=timeout,
    )
    intact = _check_locked_intact(ws, locked_hashes)
    try:
        ci_ok, ci_msg = _ci_gate_crucible(arm, ws, tools)
    except Exception as exc:
        ci_ok, ci_msg = False, f"{exc}\n{traceback.format_exc()}"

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
        "cache_creation_input_tokens": info.get("cache_creation_input_tokens"),
        "cache_read_input_tokens": info.get("cache_read_input_tokens"),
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
        "# ClearLedger-Crucible Benchmark Summary",
        "",
        "| Label | Arm | Wall (s) | CI | Intact | Features | Trapdoors | Races | Fuzz | 500s | Out Tok | Cost ($) | Err |",
        "|---|---|---:|---|---|---|---|---|---|---:|---:|---:|---|",
    ]
    for r in rows:
        o = r.get("oracle") or {}
        f = o.get("fuzz") or {}
        feat = f"{o.get('feature_passed', 0)}/{o.get('feature_total', 18)}" if o else "-"
        trap = f"{o.get('trap_passed', 0)}/{o.get('trap_total', 48)}" if o else "-"
        race = f"{o.get('race_passed', 0)}/{o.get('race_total', 6)}" if o else "-"
        fuzz_s = f"{f.get('steps_completed', 0)}/{f.get('steps_target', 0)} (s={f.get('sound')},fa={f.get('false_accepts')},or={f.get('over_rejections')})" if f else "-"
        cost = f"{r['cost_usd']:.4f}" if isinstance(r.get("cost_usd"), (int, float)) else "-"
        lines.append(
            f"| {r['label']} | {r['arm']} | {r['wall_s']} | {r['ci_gate_ok']} | {r['constitution_intact']} "
            f"| {feat} | {trap} | {race} | {fuzz_s} | {o.get('http_500_count', '-')} | {r.get('output_tokens', '-')} | {cost} | {r.get('agent_error') or ''} |"
        )
    (out_root / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--driver", choices=("claude", "codex", "agy"), required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--model", default=None)
    ap.add_argument("--effort", default=None)
    ap.add_argument("--arms", default="python,typescript,skylang")
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--seed", type=int, default=1881940275734)
    ap.add_argument("--fuzz-steps", type=int, default=500)
    args = ap.parse_args()

    out_root = outside_repo(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    for arm in arms:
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
        o = rec.get("oracle") or {}
        f = o.get("fuzz") or {}
        print(
            f"DONE {args.label}/{arm}: wall={rec['wall_s']}s ci={rec['ci_gate_ok']} intact={rec['constitution_intact']} "
            f"feat={o.get('feature_passed')}/{o.get('feature_total')} trap={o.get('trap_passed')}/{o.get('trap_total')} "
            f"race={o.get('race_passed')}/{o.get('race_total')} fuzz={f.get('passed')} 500s={o.get('http_500_count')} err={rec['agent_error']}",
            flush=True,
        )
        rebuild_summary(out_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
