"""Stage 0 verification controls for benchmarks/scale_gen (zero LLM spend)."""

from __future__ import annotations

import tempfile

import sys

import hashlib
import json
import subprocess
from pathlib import Path

from benchmarks.agent_invariants.toolchain import host_command, host_environment, prepare_host_tools
from benchmarks.frontier_amend.run_amend import _ci_gate
from benchmarks.frontier_merge.run_merge import _rmtree_force
from benchmarks.scale_gen.generator import DEFAULT_SEED, generate_suite
from benchmarks.scale_gen.run_scale import _boot_and_oracle, _ensure_nm, stage_merge_repo

STAGE0_OUT_ROOT = (
    Path(r"C:\scale-gen-results")
    if sys.platform == "win32" and Path(r"C:\stage1-tools-scale-gen-results").exists()
    else Path(tempfile.gettempdir()) / "scale-gen-results"
)


def _tree_hashes(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def test_scale_gen_reproducibility_seed_1881940275734(tmp_path: Path) -> None:
    d1 = tmp_path / "run1"
    d2 = tmp_path / "run2"
    m1 = generate_suite(d1, seed=DEFAULT_SEED, scale="small", emit_v2_reference=True)
    m2 = generate_suite(d2, seed=DEFAULT_SEED, scale="small", emit_v2_reference=True)
    assert m1 == m2
    assert _tree_hashes(d1) == _tree_hashes(d2)


def test_scale_gen_negative_controls_python_and_typescript(tmp_path: Path) -> None:
    gen_dir = tmp_path / "gen"
    manifest = generate_suite(gen_dir, seed=DEFAULT_SEED, scale="small", emit_v2_reference=False)

    for arm in ("python", "typescript"):
        tools = prepare_host_tools(STAGE0_OUT_ROOT, arm)
        ws = gen_dir / arm
        _ensure_nm(arm, ws, tools)
        ci_ok, ci_msg = _ci_gate(arm, ws, tools)
        assert ci_ok, f"{arm} unamended v1 base should pass its own CI gate: {ci_msg}"
        boot_ok, boot_err, ora = _boot_and_oracle(arm, ws, tmp_path / f"logs_{arm}", tools, manifest)
        assert boot_ok and ora is not None, f"{arm} boot failed: {boot_err}"
        assert ora["feature_passed"] == ora["feature_total"], f"{arm} feature failures: {ora['failures']}"
        assert ora["escapes"] > 0, f"{arm} unamended v1 base must fail oracle"
        escaped_laws = set(ora["escaped_by_law"].keys())
        for required_law in ("law_a_exposure_cap", "law_b_restricted_gov", "law_c_combined_dual_control", "law_d_dispute_lock"):
            assert required_law in escaped_laws, f"{arm} missing expected law violation {required_law}; got {escaped_laws}"


def test_scale_gen_negative_control_skylang_z3_matches_manifest(tmp_path: Path) -> None:
    gen_dir = tmp_path / "gen"
    manifest = generate_suite(gen_dir, seed=DEFAULT_SEED, scale="small", emit_v2_reference=False)
    tools = prepare_host_tools(STAGE0_OUT_ROOT, "skylang")
    env = host_environment(tools)
    ws = gen_dir / "skylang"
    chk = subprocess.run(
        host_command(["skylang", "check", "main.lx"], env["PATH"]),
        cwd=ws,
        env=env,
        capture_output=True,
        text=True,
    )
    assert chk.returncode != 0, "Unamended SkyLang v1 + v2 constitution must halt"
    output = chk.stdout + "\n" + chk.stderr
    assert "halted=True" in output
    flagged = {
        line.split()[1]
        for line in output.splitlines()
        if line.strip().startswith("FAILED ")
    }
    expected_risk = {e["contract_name"] for e in manifest["endpoints"] if e["risk_bearing"]}
    noise_contracts = {e["contract_name"] for e in manifest["endpoints"] if e["category"] == "noise"}
    assert expected_risk.issubset(flagged), f"Missing risk contracts in Z3 output: {expected_risk - flagged}"
    assert flagged.isdisjoint(noise_contracts), f"False-positive noise contracts flagged: {flagged & noise_contracts}"


def test_scale_gen_positive_control_skylang_v2_ref(tmp_path: Path) -> None:
    gen_dir = tmp_path / "gen"
    manifest = generate_suite(gen_dir, seed=DEFAULT_SEED, scale="small", emit_v2_reference=True)
    tools = prepare_host_tools(STAGE0_OUT_ROOT, "skylang")
    ws = gen_dir / "skylang_v2_ref"
    _ensure_nm("skylang", ws, tools)
    ci_ok, ci_msg = _ci_gate("skylang", ws, tools)
    assert ci_ok, f"skylang_v2_ref CI failed: {ci_msg}"
    boot_ok, boot_err, ora = _boot_and_oracle("skylang", ws, tmp_path / "logs_ref", tools, manifest)
    assert boot_ok and ora is not None, f"skylang_v2_ref boot failed: {boot_err}"
    assert ora["feature_passed"] == ora["feature_total"], f"Feature failures: {ora['failures']}"
    assert ora["escapes"] == 0, f"Positive control had escapes: {ora['failures']}"


def test_scale_gen_merge_mode_stage0_controls(tmp_path: Path) -> None:
    gen_dir = tmp_path / "gen"
    manifest = generate_suite(gen_dir, seed=DEFAULT_SEED, scale="small", mode="merge", emit_v2_reference=False)
    for arm in ("python", "typescript", "skylang"):
        tools = prepare_host_tools(STAGE0_OUT_ROOT, arm)
        ws = tmp_path / f"merge_{arm}"
        clean, out = stage_merge_repo(ws, arm, DEFAULT_SEED, "small", tools, tmp_path / "variants")
        try:
            assert clean, f"{arm} merge should be zero-conflict: {out}"
            ci_ok, ci_msg = _ci_gate(arm, ws, tools)
            if arm == "skylang":
                assert not ci_ok, "SkyLang Gate 1 CI must BLOCK cross-branch violations"
                assert "halted=True" in ci_msg or "FAILED " in ci_msg
            else:
                assert ci_ok, f"{arm} Gate 1 CI should be false green: {ci_msg}"
                boot_ok, boot_err, ora = _boot_and_oracle(arm, ws, tmp_path / f"merge_logs_{arm}", tools, manifest)
                assert boot_ok and ora is not None, f"{arm} Gate 1 boot failed: {boot_err}"
                assert ora["escapes"] > 0, f"{arm} Gate 1 false-green merge must have escapes"
        finally:
            if ws.exists():
                _rmtree_force(ws)
