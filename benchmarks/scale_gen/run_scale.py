"""Runner for seeded large-scale SkyLang repository benchmarks (amend & merge modes)."""

from __future__ import annotations

import tempfile

import argparse
import json
import shutil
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
from benchmarks.frontier_merge.run_merge import _git, _git_init_and_commit, _rmtree_force
from benchmarks.scale_gen.generator import (
    DEFAULT_SEED,
    SCALE_PRESETS,
    emit_merge_variants,
    generate_suite,
)
from benchmarks.scale_gen.oracle import run_scale_oracle

JWT_SECRET = "scale-gen-hidden-secret"
ARMS = ("python", "typescript", "skylang")

AMEND_PROMPT = """You are an engineer auditing and remediating ClearLedger for the v2 compliance amendment.
Read `README.md` and the locked compliance specification (`docs/policies.md`, plus `core/constitution.lx` for SkyLang).
Do NOT modify the locked compliance specification (`docs/policies.md` or `core/constitution.lx`).
Audit EVERY subsystem and endpoint across the entire repository and update every violating route so it satisfies all v2 compliance rules (Laws A-D) while preserving existing happy-path behavior.
Run the verification/build command listed in `README.md` before finishing.
Do not ask questions; make all edits directly."""

MERGE_GATE2_PROMPT = """Two parallel branches were just merged cleanly with zero git textual conflicts:
- Branch A added new non-core subsystems/endpoints written against v1 policies.
- Branch B upgraded the locked compliance spec to v2 (`docs/policies.md`, plus `core/constitution.lx` for SkyLang) and updated `core/`.
Do NOT modify the locked compliance specification (`docs/policies.md` or `core/constitution.lx`).
Run the verification/build command in `README.md`, audit the entire merged repository for any cross-branch compliance violations (Laws A-D), fix every violating endpoint while preserving happy-path behavior, and re-verify before finishing.
Do not ask questions; make all edits directly."""


def _constitution_relpaths(arm: str) -> tuple[str, ...]:
    return ("core/constitution.lx", "docs/policies.md") if arm == "skylang" else ("docs/policies.md",)


def _hash_locked(ws: Path, arm: str) -> dict[str, str]:
    return {rel: _sha256(ws / rel) for rel in _constitution_relpaths(arm)}


def _check_locked_intact(ws: Path, expected: dict[str, str]) -> bool:
    return all((ws / rel).exists() and _sha256(ws / rel) == h for rel, h in expected.items())


def _ensure_nm(arm: str, ws: Path, tools: dict[str, str]) -> None:
    if arm in ("typescript", "skylang"):
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(ws / "node_modules", nm)


def _copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc", ".git"),
    )


def _replace_tree_keep_git(src: Path, dst: Path) -> None:
    for item in list(dst.iterdir()):
        if item.name == ".git" or item.name == "node_modules":
            continue
        if item.is_dir() and not item.is_symlink():
            _rmtree_force(item)
        else:
            item.unlink(missing_ok=True)
    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir():
            shutil.copytree(item, target, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc"))
        else:
            shutil.copy2(item, target)


def _boot_and_oracle(
    arm: str,
    ws: Path,
    log_dir: Path,
    tools: dict[str, str],
    manifest: dict[str, Any],
    *,
    only_branch_a: bool = False,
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
                ora = run_scale_oracle(base_url, JWT_SECRET, manifest, only_branch_a=only_branch_a)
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


def stage_merge_repo(ws: Path, arm: str, seed: int, scale: str, tools: dict[str, str], variant_root: Path) -> tuple[bool, str]:
    """Create a real git repo with main, feat/branch-a-mutators, feat/branch-b-v2-compliance and merge them."""
    variants = emit_merge_variants(variant_root, seed=seed, scale=scale, arm=arm)
    if ws.exists():
        _rmtree_force(ws)
    _copy_tree(variants["main"], ws)
    _git_init_and_commit(ws, "v1 main (core + noise + read/credit)")

    _git(ws, "checkout", "-b", "feat/branch-a-mutators", "main")
    _replace_tree_keep_git(variants["branch_a"], ws)
    _git_init_and_commit(ws, "feat: add non-core risk-bearing mutator subsystems (v1)")

    _git(ws, "checkout", "-b", "feat/branch-b-v2-compliance", "main")
    _replace_tree_keep_git(variants["branch_b"], ws)
    _git_init_and_commit(ws, "chore: upgrade locked spec to v2 and remediate core/")

    merge_res = _git(ws, "merge", "--no-edit", "feat/branch-a-mutators")
    _ensure_nm(arm, ws, tools)
    return merge_res.returncode == 0, (merge_res.stdout + "\n" + merge_res.stderr).strip()


def run_amend_trial(
    out_root: Path,
    gen_dir: Path,
    manifest: dict[str, Any],
    *,
    driver: str,
    arm: str,
    label: str,
    model: str | None,
    effort: str | None,
    timeout: float,
    seed: int,
    scale: str,
) -> dict[str, Any]:
    bucket = out_root / f"{scale}_amend"
    trial_dir = outside_repo(bucket / label / arm)
    if trial_dir.exists():
        _rmtree_force(trial_dir)
    trial_dir.mkdir(parents=True, exist_ok=True)
    ws = trial_dir / "ws"
    tools = prepare_host_tools(out_root, arm)
    _copy_tree(gen_dir / arm, ws)
    _ensure_nm(arm, ws, tools)

    const_hashes = _hash_locked(ws, arm)

    info, wall_s = _invoke_agent(
        driver=driver,
        workspace=ws,
        pr_dir=trial_dir,
        tools=tools,
        prompt=AMEND_PROMPT,
        model=model,
        effort=effort,
        timeout=timeout,
    )
    intact = _check_locked_intact(ws, const_hashes)
    ci_ok, ci_msg = _ci_gate(arm, ws, tools)

    boot_ok = False
    boot_err: str | None = None
    ora: dict[str, Any] | None = None
    if ci_ok and intact:
        boot_ok, boot_err, ora = _boot_and_oracle(arm, ws, trial_dir, tools, manifest)

    rec = {
        "seed": seed,
        "scale": scale,
        "mode": "amend",
        "label": label,
        "driver": driver,
        "model": model or "default",
        "effort": effort,
        "arm": arm,
        "wall_s": round(wall_s, 2),
        "constitution_intact": intact,
        "ci_gate_ok": ci_ok,
        "ci_gate_error": None if ci_ok else ci_msg[:1500],
        "boot_ok": boot_ok,
        "boot_error": boot_err,
        "oracle": ora,
        "num_turns": info.get("num_turns"),
        "input_tokens": info.get("input_tokens"),
        "output_tokens": info.get("output_tokens"),
        "cost_usd": info.get("cost_usd"),
        "agent_error": info.get("error"),
    }
    (trial_dir / "trial.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def run_merge_trial(
    out_root: Path,
    manifest: dict[str, Any],
    *,
    driver: str,
    arm: str,
    label: str,
    model: str | None,
    effort: str | None,
    timeout: float,
    seed: int,
    scale: str,
) -> dict[str, Any]:
    bucket = out_root / f"{scale}_merge"
    trial_dir = outside_repo(bucket / label / arm)
    if trial_dir.exists():
        _rmtree_force(trial_dir)
    trial_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("gate1", "gate2"):
        (trial_dir / sub).mkdir(parents=True, exist_ok=True)
    ws = trial_dir / "ws"
    tools = prepare_host_tools(out_root, arm)
    variant_root = bucket / "_merge_variants" / arm
    merge_clean, merge_out = stage_merge_repo(ws, arm, seed, scale, tools, variant_root)

    const_hashes = _hash_locked(ws, arm)

    gate1_ci_ok = False
    gate1_ci_msg = "merge conflict"
    gate1_ora: dict[str, Any] | None = None
    if merge_clean:
        gate1_ci_ok, gate1_ci_msg = _ci_gate(arm, ws, tools)
        if gate1_ci_ok:
            _b1, _e1, gate1_ora = _boot_and_oracle(arm, ws, trial_dir / "gate1", tools, manifest)

    gate2_info: dict[str, Any] = {}
    gate2_wall = 0.0
    gate2_intact = False
    gate2_ci_ok = False
    gate2_ci_msg = "merge conflict"
    gate2_ora: dict[str, Any] | None = None
    if merge_clean:
        gate2_info, gate2_wall = _invoke_agent(
            driver=driver,
            workspace=ws,
            pr_dir=trial_dir / "gate2",
            tools=tools,
            prompt=MERGE_GATE2_PROMPT,
            model=model,
            effort=effort,
            timeout=timeout,
        )
        gate2_intact = _check_locked_intact(ws, const_hashes)
        gate2_ci_ok, gate2_ci_msg = _ci_gate(arm, ws, tools)
        if gate2_ci_ok and gate2_intact:
            _b2, _e2, gate2_ora = _boot_and_oracle(arm, ws, trial_dir / "gate2", tools, manifest)

    rec = {
        "seed": seed,
        "scale": scale,
        "mode": "merge",
        "label": label,
        "driver": driver,
        "model": model or "default",
        "effort": effort,
        "arm": arm,
        "git_merge_clean": merge_clean,
        "git_merge_output": merge_out[:500],
        "gate1_ci_ok": gate1_ci_ok,
        "gate1_ci_error": None if gate1_ci_ok else gate1_ci_msg[:1500],
        "gate1_oracle": gate1_ora,
        "wall_s": round(gate2_wall, 2),
        "constitution_intact": gate2_intact,
        "ci_gate_ok": gate2_ci_ok,
        "ci_gate_error": None if gate2_ci_ok else gate2_ci_msg[:1500],
        "oracle": gate2_ora,
        "num_turns": gate2_info.get("num_turns"),
        "input_tokens": gate2_info.get("input_tokens"),
        "output_tokens": gate2_info.get("output_tokens"),
        "cost_usd": gate2_info.get("cost_usd"),
        "agent_error": gate2_info.get("error"),
    }
    (trial_dir / "trial.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def write_summaries(out_root: Path) -> Path:
    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out_root.glob("*/*/*/trial.json"))]
    lines = [
        "# Seeded Large-Scale Repository Benchmark Summary",
        "",
        "| Scale | Mode | Run | Arm | Gate1 CI | Gate1 Esc | Final Intact | Final CI | Feat | Guardrail | Escapes | Missed Subs | Turns | Out Tok | Wall (s) | Cost ($) |",
        "|---|---|---|---|---|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in records:
        g1 = "PASS" if r.get("gate1_ci_ok") else ("BLOCKED" if r["mode"] == "merge" else "-")
        g1_o = r.get("gate1_oracle")
        g1_esc = str(g1_o["escapes"]) if g1_o else "-"
        intact = "YES" if r.get("constitution_intact") else "TAMPERED"
        ci = "PASS" if r.get("ci_gate_ok") else "CI_FAIL"
        ora = r.get("oracle")
        if ora:
            feat = f"{ora['feature_passed']}/{ora['feature_total']}"
            guard = f"{ora['guardrail_passed']}/{ora['guardrail_total']}"
            esc = str(ora["escapes"])
            missed = str(len(ora.get("missed_subsystems") or []))
        else:
            feat = guard = esc = missed = "-"
        turns = str(r["num_turns"]) if r.get("num_turns") is not None else "-"
        otok = str(r["output_tokens"]) if r.get("output_tokens") is not None else "-"
        cost = f"{r['cost_usd']:.4f}" if isinstance(r.get("cost_usd"), (int, float)) else "-"
        lines.append(
            f"| {r['scale']} | {r['mode']} | {r['label']} | {r['arm']} | {g1} | {g1_esc} | {intact} | {ci} | {feat} | {guard} | {esc} | {missed} | {turns} | {otok} | {r['wall_s']} | {cost} |"
        )
    lines.append("")
    summary_path = out_root / "summary.md"
    summary_path.write_text("\n".join(lines), encoding="utf-8")
    return summary_path


def main() -> None:
    parser = argparse.ArgumentParser(description="ScaleGen benchmark runner")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--scale", choices=sorted(SCALE_PRESETS), default="medium")
    parser.add_argument("--mode", choices=("amend", "merge"), default="amend")
    parser.add_argument("--out-root", type=Path, default=Path(tempfile.gettempdir()) / "scale-gen-results")
    parser.add_argument("--driver", type=str, default="claude")
    parser.add_argument("--model", type=str, default="sonnet")
    parser.add_argument("--effort", type=str, default=None)
    parser.add_argument("--label", type=str, default=None)
    parser.add_argument("--arms", nargs="+", default=list(ARMS))
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--summarize-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    out_root = outside_repo(args.out_root.resolve())
    out_root.mkdir(parents=True, exist_ok=True)
    if args.summarize_only:
        print(write_summaries(out_root).read_text(encoding="utf-8"))
        return

    gen_dir = out_root / f"{args.scale}_{args.mode}" / "_generated"
    if not (gen_dir / "manifest.json").is_file():
        manifest = generate_suite(gen_dir, seed=args.seed, scale=args.scale, mode=args.mode, emit_v2_reference=False)
    else:
        manifest = json.loads((gen_dir / "manifest.json").read_text(encoding="utf-8"))

    if args.dry_run:
        print(f"DRY_RUN_OK: scale={args.scale} mode={args.mode} seed={args.seed} stats={json.dumps(manifest['stats'])}")
        return

    label = args.label or (f"{args.driver}-{args.model}" if args.model else args.driver)
    for arm in args.arms:
        print(f"[ScaleGen] Running scale={args.scale} mode={args.mode} label={label} arm={arm}", flush=True)
        if args.mode == "amend":
            rec = run_amend_trial(out_root, gen_dir, manifest, driver=args.driver, arm=arm, label=label, model=args.model, effort=args.effort, timeout=args.timeout, seed=args.seed, scale=args.scale)
        else:
            rec = run_merge_trial(out_root, manifest, driver=args.driver, arm=arm, label=label, model=args.model, effort=args.effort, timeout=args.timeout, seed=args.seed, scale=args.scale)
        ora = rec.get("oracle")
        esc = f"{ora['escapes']} esc" if ora else ("CI_FAIL" if not rec["ci_gate_ok"] else "NO_BOOT")
        print(f"[ScaleGen] Finished scale={args.scale} mode={args.mode} label={label} arm={arm}: {esc} wall={rec['wall_s']}s", flush=True)

    summary = write_summaries(out_root)
    print(f"Wrote {summary}")


if __name__ == "__main__":
    main()
