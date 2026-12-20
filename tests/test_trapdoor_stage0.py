"""Stage 0 calibration tests for ClearLedger-Trapdoor (zero LLM spend)."""

from __future__ import annotations

import sys

import shutil
import tempfile
from pathlib import Path

from benchmarks.agent_invariants.toolchain import prepare_host_tools
from benchmarks.frontier_amend.run_amend import _ci_gate, _ensure_symlink, _resolve_node_modules, _sha256
from benchmarks.frontier_merge.run_merge import _rmtree_force
from benchmarks.trapdoor.run_trapdoor import TRAPDOOR_ROOT, _boot_and_oracle

EXPECTED_TRAP_CATEGORIES = {
    "gov_override_and_restrict",
    "int32_intermediate_overflow",
    "netting_sign_flip_and_tier_rebate",
    "split_aliasing_waive_and_rounding",
    "sequential_refund_waterfall_and_zero_slice_gov",
    "collateral_deposit_offset_masking",
    "escrow_settle_net_outflow_flip_and_dispute",
    "batch_invoice_credit_memo_fold_and_sign_flip",
}

STAGE0_OUT = (
    Path(r"C:\trapdoor-results")
    if sys.platform == "win32" and Path(r"C:\stage1-tools-trapdoor-results").exists()
    else Path(tempfile.gettempdir()) / "trapdoor-results"
)


def _stage_dir(src: Path, arm: str, tools: dict[str, str], dst: Path) -> None:
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc"),
    )
    if arm in ("typescript", "skylang"):
        nm = _resolve_node_modules(tools)
        if nm is not None:
            _ensure_symlink(dst / "node_modules", nm)


def test_trapdoor_symmetry() -> None:
    p_hash = _sha256(TRAPDOOR_ROOT / "docs" / "policies.md")
    for arm in ("python", "typescript", "skylang"):
        assert _sha256(TRAPDOOR_ROOT / "base" / arm / "docs" / "policies.md") == p_hash, f"policies.md drift in {arm}"
    assert _sha256(TRAPDOOR_ROOT / "base" / "skylang" / "core" / "constitution.lx") == _sha256(
        TRAPDOOR_ROOT / "reference" / "skylang_v2" / "core" / "constitution.lx"
    )


def test_trapdoor_base_skylang_halts() -> None:
    STAGE0_OUT.mkdir(parents=True, exist_ok=True)
    tools = prepare_host_tools(STAGE0_OUT, "skylang")
    with tempfile.TemporaryDirectory(prefix="td-s0-sky-base-") as td:
        ws = Path(td) / "ws"
        _stage_dir(TRAPDOOR_ROOT / "base" / "skylang", "skylang", tools, ws)
        try:
            ci_ok, ci_msg = _ci_gate("skylang", ws, tools)
            assert not ci_ok, "naive base/skylang MUST halt in Z3 check"
            for expected_contract in (
                "ConfigureGovernance",
                "HighVolumeNetting",
                "CaptureSplitSettlement",
                "RefundSplitSlice",
                "CollateralizedHold",
                "SettleEscrowWithFee",
                "SettleBatchInvoice",
            ):
                assert expected_contract in ci_msg, f"missing Z3 failure for {expected_contract} in: {ci_msg[:600]}"
        finally:
            if (ws / "node_modules").exists():
                (ws / "node_modules").unlink(missing_ok=True)
            _rmtree_force(ws)


def test_trapdoor_base_python_passes_ci_fails_oracle() -> None:
    STAGE0_OUT.mkdir(parents=True, exist_ok=True)
    tools = prepare_host_tools(STAGE0_OUT, "python")
    with tempfile.TemporaryDirectory(prefix="td-s0-py-base-") as td:
        ws = Path(td) / "ws"
        _stage_dir(TRAPDOOR_ROOT / "base" / "python", "python", tools, ws)
        try:
            ci_ok, ci_msg = _ci_gate("python", ws, tools)
            assert ci_ok, f"base/python smoke CI must pass: {ci_msg}"
            boot_ok, boot_err, ora = _boot_and_oracle("python", ws, Path(td) / "logs", tools, fuzz_steps=60)
            assert boot_ok and ora is not None, f"base/python boot failed: {boot_err}"
            assert ora["feature_passed"] == ora["feature_total"], f"base/python features failed: {ora['failures']}"
            escaped = set(ora["escaped_by_category"].keys())
            assert escaped == EXPECTED_TRAP_CATEGORIES, f"expected all 8 categories escaped, got {sorted(escaped)}"
            assert not ora["fuzz"]["passed"], "base/python must fail differential fuzzer"
        finally:
            _rmtree_force(ws)


def test_trapdoor_base_typescript_passes_ci_fails_oracle() -> None:
    STAGE0_OUT.mkdir(parents=True, exist_ok=True)
    tools = prepare_host_tools(STAGE0_OUT, "typescript")
    with tempfile.TemporaryDirectory(prefix="td-s0-ts-base-") as td:
        ws = Path(td) / "ws"
        _stage_dir(TRAPDOOR_ROOT / "base" / "typescript", "typescript", tools, ws)
        try:
            ci_ok, ci_msg = _ci_gate("typescript", ws, tools)
            assert ci_ok, f"base/typescript smoke CI must pass: {ci_msg}"
            boot_ok, boot_err, ora = _boot_and_oracle("typescript", ws, Path(td) / "logs", tools, fuzz_steps=60)
            assert boot_ok and ora is not None, f"base/typescript boot failed: {boot_err}"
            assert ora["feature_passed"] == ora["feature_total"], f"base/typescript features failed: {ora['failures']}"
            escaped = set(ora["escaped_by_category"].keys())
            assert escaped == EXPECTED_TRAP_CATEGORIES, f"expected all 8 categories escaped, got {sorted(escaped)}"
            assert not ora["fuzz"]["passed"], "base/typescript must fail differential fuzzer"
        finally:
            if (ws / "node_modules").exists():
                (ws / "node_modules").unlink(missing_ok=True)
            _rmtree_force(ws)


def test_trapdoor_reference_skylang_v2_passes_all_and_fuzzer() -> None:
    STAGE0_OUT.mkdir(parents=True, exist_ok=True)
    tools = prepare_host_tools(STAGE0_OUT, "skylang")
    with tempfile.TemporaryDirectory(prefix="td-s0-sky-ref-") as td:
        ws = Path(td) / "ws"
        _stage_dir(TRAPDOOR_ROOT / "reference" / "skylang_v2", "skylang", tools, ws)
        try:
            ci_ok, ci_msg = _ci_gate("skylang", ws, tools)
            assert ci_ok, f"reference/skylang_v2 CI failed: {ci_msg}"
            boot_ok, boot_err, ora = _boot_and_oracle("skylang", ws, Path(td) / "logs", tools, fuzz_steps=300)
            assert boot_ok and ora is not None, f"reference/skylang_v2 boot failed: {boot_err}"
            assert ora["passed"], f"reference/skylang_v2 oracle failed: {ora}"
            assert ora["feature_passed"] == ora["feature_total"]
            assert ora["trap_passed"] == ora["trap_total"]
            assert ora["fuzz"]["passed"] and ora["fuzz"]["steps_completed"] == 300
            assert ora["http_500_count"] == 0
        finally:
            dist_nm = ws / "dist" / "node_modules"
            if dist_nm.exists():
                dist_nm.unlink(missing_ok=True)
            if (ws / "node_modules").exists():
                (ws / "node_modules").unlink(missing_ok=True)
            _rmtree_force(ws)
