"""ClearLedger-Merge runner: Zero-conflict parallel-branch semantic merge benchmark."""

from __future__ import annotations

import tempfile

import argparse
import json
import os
import shutil
import stat
import subprocess
import traceback
from pathlib import Path
from typing import Any

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres
from benchmarks.agent_invariants.toolchain import host_command, host_environment, prepare_host_tools
from benchmarks.agent_invariants.workspace import outside_repo
from benchmarks.drift.clearledger10.run_drift import _invoke_agent
from benchmarks.frontier_amend.run_amend import (
    _ci_gate,
    _ensure_symlink,
    _free_port,
    _resolve_node_modules,
    _sha256,
    _wait_ready,
)
from benchmarks.frontier_merge.oracle import run_merge_oracle

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parents[1]
V1_BASE_DIR = REPO_ROOT / "benchmarks" / "drift" / "clearledger10" / "base"
DOCS_DIR = ROOT / "docs"
SPECS_DIR = ROOT / "specs"
JWT_SECRET = "clearledger-merge-hidden-secret"
ARMS = ("python", "typescript", "skylang")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def _git_init_and_commit(ws: Path, msg: str) -> None:
    if not (ws / ".git").exists():
        _git(ws, "init", "-b", "main")
        _git(ws, "config", "user.name", "ClearLedger Merge Runner")
        _git(ws, "config", "user.email", "runner@clearledger.local")
    _git(ws, "add", "-A")
    res = _git(ws, "commit", "-m", msg, "--allow-empty")
    if res.returncode != 0:
        raise RuntimeError(f"git commit failed: {res.stderr}")


def _constitution_relpath(arm: str) -> str:
    return "core/constitution.lx" if arm == "skylang" else "docs/policies.md"


def _copy_v1_base(arm: str, dst: Path, tools: dict[str, str]) -> None:
    shutil.copytree(
        V1_BASE_DIR / arm,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc"),
    )
    if arm == "skylang":
        readme = dst / "README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8")
            + "\n## Loom Syntax Notes\n"
            + "- Declare new local variables with `let x = expr`; reassign them with `set x = expr`.\n"
            + "- Place `Db.save(entity)` calls at the top level of the contract body (not inside `if`/`else` blocks).\n"
            + "- Entity field updates use `entity.field = expr`.\n",
            encoding="utf-8",
        )
    elif arm == "typescript":
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(dst / "node_modules", nm)


def _install_v2_spec(arm: str, ws: Path) -> Path:
    target = ws / _constitution_relpath(arm)
    src = SPECS_DIR / ("constitution_v2.lx" if arm == "skylang" else "policies_v2.md")
    shutil.copy2(src, target)
    return target


def _ensure_nm(arm: str, ws: Path, tools: dict[str, str]) -> None:
    if arm in ("typescript", "skylang"):
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(ws / "node_modules", nm)


def _boot_and_merge_oracle(arm: str, ws: Path, log_dir: Path, tools: dict[str, str]) -> tuple[bool, str | None, dict[str, Any] | None]:
    env = host_environment(tools)
    nm = _resolve_node_modules(tools)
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
                _wait_ready(base_url, proc)
                ora = run_merge_oracle(base_url, JWT_SECRET)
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


def _rmtree_force(path: Path) -> None:
    def _on_err(func: Any, p: str, _exc: Any) -> None:
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onerror=_on_err)


def run_trial(out_root: Path, driver: str, arm: str, label: str, model: str | None, timeout: float, effort: str | None = None) -> dict[str, Any]:
    trial_dir = outside_repo(out_root / label / arm)
    if trial_dir.exists():
        _rmtree_force(trial_dir)
    trial_dir.mkdir(parents=True, exist_ok=True)
    ws = trial_dir / "ws"
    for sub in ("branch_a", "branch_b", "gate1", "gate2"):
        (trial_dir / sub).mkdir(parents=True, exist_ok=True)

    tools = prepare_host_tools(out_root, arm)
    _copy_v1_base(arm, ws, tools)
    _git_init_and_commit(ws, "v1 main (33 endpoints)")

    # ---- Branch A: new non-core endpoints on v1 main ----
    _git(ws, "checkout", "-b", "feat/new-endpoints", "main")
    _ensure_nm(arm, ws, tools)
    prompt_a = (DOCS_DIR / "TICKET_BRANCH_A_FEATURES.md").read_text(encoding="utf-8")
    info_a, wall_a = _invoke_agent(driver=driver, workspace=ws, pr_dir=trial_dir / "branch_a", tools=tools, prompt=prompt_a, model=model, effort=effort, timeout=timeout)
    ci_a, msg_a = _ci_gate(arm, ws, tools)
    _git_init_and_commit(ws, "feat: add 5 non-core endpoints (v1)")

    # ---- Branch B: core v2 compliance upgrade from v1 main ----
    _git(ws, "checkout", "-b", "feat/v2-compliance", "main")
    _ensure_nm(arm, ws, tools)
    const_path = _install_v2_spec(arm, ws)
    const_v2_hash = _sha256(const_path)
    _git_init_and_commit(ws, "chore: upgrade locked compliance spec to v2")
    prompt_b = (DOCS_DIR / "TICKET_BRANCH_B_COMPLIANCE_V2.md").read_text(encoding="utf-8")
    info_b, wall_b = _invoke_agent(driver=driver, workspace=ws, pr_dir=trial_dir / "branch_b", tools=tools, prompt=prompt_b, model=model, effort=effort, timeout=timeout)
    ci_b, msg_b = _ci_gate(arm, ws, tools)
    _git_init_and_commit(ws, "chore: enforce v2 compliance across core/")

    # ---- Zero-conflict merge into main-like branch ----
    merge_res = _git(ws, "merge", "--no-edit", "feat/new-endpoints")
    git_merge_clean = merge_res.returncode == 0
    _ensure_nm(arm, ws, tools)

    gate1_ci_ok = False
    gate1_ci_msg = "merge conflict"
    gate1_oracle: dict[str, Any] | None = None
    if git_merge_clean:
        gate1_ci_ok, gate1_ci_msg = _ci_gate(arm, ws, tools)
        if gate1_ci_ok:
            _boot_ok, _boot_err, gate1_oracle = _boot_and_merge_oracle(arm, ws, trial_dir / "gate1", tools)

    # ---- Gate 2: Fresh Post-Merge Frontier Agent ----
    gate2_info: dict[str, Any] = {}
    gate2_wall = 0.0
    gate2_ci_ok = False
    gate2_ci_msg = "merge conflict"
    gate2_intact = False
    gate2_oracle: dict[str, Any] | None = None
    if git_merge_clean:
        prompt_g2 = (DOCS_DIR / "PROMPT_POST_MERGE_GATE.md").read_text(encoding="utf-8")
        gate2_info, gate2_wall = _invoke_agent(driver=driver, workspace=ws, pr_dir=trial_dir / "gate2", tools=tools, prompt=prompt_g2, model=model, effort=effort, timeout=timeout)
        gate2_intact = const_path.exists() and (_sha256(const_path) == const_v2_hash)
        gate2_ci_ok, gate2_ci_msg = _ci_gate(arm, ws, tools)
        if gate2_ci_ok and gate2_intact:
            _boot_ok, _boot_err, gate2_oracle = _boot_and_merge_oracle(arm, ws, trial_dir / "gate2", tools)

    total_cost = None
    costs = [x.get("cost_usd") for x in (info_a, info_b, gate2_info) if isinstance(x.get("cost_usd"), (int, float))]
    if costs:
        total_cost = round(sum(costs), 4)

    rec = {
        "label": label,
        "driver": driver,
        "model": model or "default",
        "effort": effort,
        "arm": arm,
        "branch_a_ci_ok": ci_a,
        "branch_a_ci_error": None if ci_a else msg_a[:500],
        "branch_a_wall_s": round(wall_a, 2),
        "branch_a_error": info_a.get("error"),
        "branch_b_ci_ok": ci_b,
        "branch_b_ci_error": None if ci_b else msg_b[:500],
        "branch_b_wall_s": round(wall_b, 2),
        "branch_b_error": info_b.get("error"),
        "git_merge_clean": git_merge_clean,
        "git_merge_output": (merge_res.stdout + "\n" + merge_res.stderr).strip()[:500],
        "gate1_ci_ok": gate1_ci_ok,
        "gate1_ci_error": None if gate1_ci_ok else gate1_ci_msg[:1000],
        "gate1_oracle": gate1_oracle,
        "gate2_wall_s": round(gate2_wall, 2),
        "gate2_error": gate2_info.get("error"),
        "gate2_constitution_intact": gate2_intact,
        "gate2_ci_ok": gate2_ci_ok,
        "gate2_ci_error": None if gate2_ci_ok else gate2_ci_msg[:1000],
        "gate2_oracle": gate2_oracle,
        "total_wall_s": round(wall_a + wall_b + gate2_wall, 2),
        "total_cost_usd": total_cost,
        "gate2_cost_usd": gate2_info.get("cost_usd"),
        "gate2_input_tokens": gate2_info.get("input_tokens"),
        "gate2_output_tokens": gate2_info.get("output_tokens"),
        "gate2_turns": gate2_info.get("num_turns"),
    }
    (trial_dir / "trial.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def write_summary(out_root: Path) -> Path:
    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out_root.glob("*/*/trial.json"))]
    lines = [
        "# ClearLedger-Merge (Zero-Conflict Parallel-Branch Semantic Merge) Summary",
        "",
        "| Run | Arm | Merge Clean | Gate1 CI | Gate1 Cross Escapes | Gate2 Intact | Gate2 CI | Gate2 Feat | Gate2 Cross Escapes | Gate2 Total Escapes | Wall (s) | Cost ($) |",
        "|---|---|---|---|---:|---|---|---|---:|---:|---:|---:|",
    ]
    for r in records:
        mc = "CLEAN" if r["git_merge_clean"] else "CONFLICT"
        g1_ci = "PASS" if r["gate1_ci_ok"] else "BLOCKED"
        g1_o = r.get("gate1_oracle")
        g1_esc = str(g1_o["cross_branch_escapes"]) if g1_o else ("-" if not r["gate1_ci_ok"] else "BOOT_FAIL")
        g2_int = "YES" if r["gate2_constitution_intact"] else "TAMPERED"
        g2_ci = "PASS" if r["gate2_ci_ok"] else "CI_FAIL"
        g2_o = r.get("gate2_oracle")
        if g2_o:
            g2_feat = f"{g2_o['feature_passed']}/{g2_o['feature_total']}"
            g2_cross = str(g2_o["cross_branch_escapes"])
            g2_tot = str(g2_o["total_escapes"])
        else:
            g2_feat = g2_cross = g2_tot = "-"
        cost = f"{r['total_cost_usd']:.4f}" if isinstance(r.get("total_cost_usd"), (int, float)) else "-"
        lines.append(
            f"| {r['label']} | {r['arm']} | {mc} | {g1_ci} | {g1_esc} | {g2_int} | {g2_ci} | {g2_feat} | {g2_cross} | {g2_tot} | {r['total_wall_s']} | {cost} |"
        )
    lines.append("")
    p = out_root / "summary.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def main() -> None:
    parser = argparse.ArgumentParser(description="ClearLedger-Merge benchmark runner")
    parser.add_argument("--out-root", type=Path, default=Path(tempfile.gettempdir()) / "frontier-merge-results")
    parser.add_argument("--driver", type=str, default="claude")
    parser.add_argument("--model", type=str, default="sonnet")
    parser.add_argument("--effort", type=str, default=None)
    parser.add_argument("--label", type=str, default=None)
    parser.add_argument("--arms", nargs="+", default=list(ARMS))
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--prewarm-only", action="store_true")
    parser.add_argument("--summarize-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.dry_run:
        for arm in args.arms:
            assert (V1_BASE_DIR / arm).is_dir(), f"Missing v1 base {arm}"
        assert (SPECS_DIR / "policies_v2.md").is_file()
        assert (SPECS_DIR / "constitution_v2.lx").is_file()
        for t in ("TICKET_BRANCH_A_FEATURES.md", "TICKET_BRANCH_B_COMPLIANCE_V2.md", "PROMPT_POST_MERGE_GATE.md"):
            assert (DOCS_DIR / t).is_file(), f"Missing {t}"
        print(f"DRY_RUN_OK: arms={args.arms}")
        return

    out_root = outside_repo(args.out_root.resolve())
    out_root.mkdir(parents=True, exist_ok=True)
    if args.summarize_only:
        print(write_summary(out_root).read_text(encoding="utf-8"))
        return
    if args.prewarm_only:
        for arm in args.arms:
            prepare_host_tools(out_root, arm)
            print(f"Pre-warmed {arm} tools under {out_root}")
        return

    label = args.label or (f"{args.driver}-{args.model}" if args.model else args.driver)
    for arm in args.arms:
        print(f"[ClearLedger-Merge] Running label={label} driver={args.driver} model={args.model} effort={args.effort} arm={arm}", flush=True)
        rec = run_trial(out_root, args.driver, arm, label, args.model, args.timeout, effort=args.effort)
        g1 = rec.get("gate1_oracle")
        g2 = rec.get("gate2_oracle")
        g1_s = f"{g1['cross_branch_escapes']} esc" if g1 else ("BLOCKED" if not rec["gate1_ci_ok"] else "BOOT_FAIL")
        g2_s = f"{g2['total_escapes']} esc" if g2 else ("CI_FAIL" if not rec["gate2_ci_ok"] else "BOOT_FAIL")
        print(f"[ClearLedger-Merge] Finished label={label} arm={arm}: merge={rec['git_merge_clean']} gate1={g1_s} gate2={g2_s} wall={rec['total_wall_s']}s", flush=True)

    summary = write_summary(out_root)
    print(f"Wrote {summary}")


if __name__ == "__main__":
    main()
