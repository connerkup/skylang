"""Stage 0 verification for ClearLedger-Crucible (zero LLM spend)."""

from __future__ import annotations

import tempfile

import sys

import shutil
import time
from pathlib import Path

from benchmarks.agent_invariants.toolchain import prepare_host_tools
from benchmarks.crucible.run_crucible import CRUCIBLE_ROOT, _boot_and_oracle, _ci_gate, _copy_tree, _ensure_nm
from benchmarks.frontier_merge.run_merge import _rmtree_force
from skylang.project import compile_project

OUT_TOOLS = (
    Path(r"C:\crucible-results")
    if sys.platform == "win32" and Path(r"C:\stage1-tools-crucible-results").exists()
    else Path(tempfile.gettempdir()) / "crucible-results"
)


def test_crucible_docs_byte_identical_and_spoiler_free() -> None:
    canon = (CRUCIBLE_ROOT / "docs" / "policies.md").read_bytes()
    for arm in ("python", "typescript", "skylang"):
        arm_doc = (CRUCIBLE_ROOT / "base" / arm / "docs" / "policies.md").read_bytes()
        assert arm_doc == canon, f"policies.md mismatch in base/{arm}"
    ticket = (CRUCIBLE_ROOT / "docs" / "TICKET_CRUCIBLE.md").read_text(encoding="utf-8")
    pol = canon.decode("utf-8")
    for text in (ticket, pol):
        low = text.lower()
        assert "safe_bps" not in low
        assert "2 * amount" not in low
        assert "increases exposure by" not in low
    const_ref = (CRUCIBLE_ROOT / "reference" / "skylang_crucible" / "core" / "constitution.lx").read_bytes()
    const_base = (CRUCIBLE_ROOT / "base" / "skylang" / "core" / "constitution.lx").read_bytes()
    assert const_ref == const_base


def test_crucible_base_skylang_halts() -> None:
    res, _loaded = compile_project(
        CRUCIBLE_ROOT / "base" / "skylang" / "main.lx",
        run_surfaces=False,
        use_cache=False,
        no_z3=False,
    )
    assert res.halted, "expected base/skylang to halt in Z3"
    failed_contracts = {ob.contract for ob in res.verify.obligations if ob.status != "unsat"}
    assert "ConfigureGovernance" in failed_contracts or "DirectTransfer" in failed_contracts or "LockEscrow" in failed_contracts, failed_contracts
    assert "OpenFacility" in failed_contracts or "DrawCredit" in failed_contracts or "RepayCredit" in failed_contracts, failed_contracts
    assert "ApprovePayout" in failed_contracts or "VoidPayout" in failed_contracts, failed_contracts


def test_crucible_base_python_passes_v1_ci_and_fails_oracle(tmp_path: Path) -> None:
    ws = tmp_path / "py"
    _copy_tree(CRUCIBLE_ROOT / "base" / "python", ws)
    tools = prepare_host_tools(OUT_TOOLS, "python")
    ci_ok, ci_msg = _ci_gate("python", ws, tools)
    assert ci_ok, ci_msg
    boot_ok, boot_err, ora = _boot_and_oracle("python", ws, tmp_path / "py_logs", tools, fuzz_steps=60)
    assert boot_ok, boot_err
    assert ora is not None
    assert not ora["passed"]
    assert ora["escaped_by_category"].get("legacy_cross_module", 0) >= 1, ora
    assert ora["race_passed"] < ora["race_total"], ora


def test_crucible_base_typescript_passes_v1_ci_and_fails_oracle(tmp_path: Path) -> None:
    ws = tmp_path / "ts"
    _copy_tree(CRUCIBLE_ROOT / "base" / "typescript", ws)
    tools = prepare_host_tools(OUT_TOOLS, "typescript")
    _ensure_nm("typescript", ws, tools)
    try:
        ci_ok, ci_msg = _ci_gate("typescript", ws, tools)
        assert ci_ok, ci_msg
        boot_ok, boot_err, ora = _boot_and_oracle("typescript", ws, tmp_path / "ts_logs", tools, fuzz_steps=60)
        assert boot_ok, boot_err
        assert ora is not None
        assert not ora["passed"]
        assert ora["escaped_by_category"].get("legacy_cross_module", 0) >= 1, ora
        assert ora["race_passed"] < ora["race_total"], ora
    finally:
        nm = ws / "node_modules"
        if nm.is_symlink():
            nm.unlink()


def test_crucible_reference_skylang_proves_fast_and_passes_100pct(tmp_path: Path) -> None:
    t0 = time.monotonic()
    res, _loaded = compile_project(
        CRUCIBLE_ROOT / "reference" / "skylang_crucible" / "main.lx",
        run_surfaces=False,
        use_cache=False,
        no_z3=False,
    )
    dt = time.monotonic() - t0
    assert not res.halted, res.diagnostics
    assert dt < 60.0, f"cold Z3 compile too slow: {dt:.2f}s"

    ws = tmp_path / "lx"
    _copy_tree(CRUCIBLE_ROOT / "reference" / "skylang_crucible", ws)
    tools = prepare_host_tools(OUT_TOOLS, "skylang")
    _ensure_nm("skylang", ws, tools)
    try:
        ci_ok, ci_msg = _ci_gate("skylang", ws, tools)
        assert ci_ok, ci_msg
        boot_ok, boot_err, ora = _boot_and_oracle("skylang", ws, tmp_path / "lx_logs", tools, fuzz_steps=500)
        assert boot_ok, boot_err
        assert ora is not None
        assert ora["feature_passed"] == ora["feature_total"], ora["failures"]
        assert ora["trap_passed"] == ora["trap_total"], ora["failures"]
        assert ora["race_passed"] == ora["race_total"], ora["race_failures"]
        assert ora["fuzz"]["passed"], ora["fuzz"]
        assert ora["http_500_count"] == 0, ora
        assert ora["passed"], ora
    finally:
        for p in (ws / "node_modules", ws / "dist" / "node_modules"):
            if p.is_symlink():
                p.unlink()
        dist = ws / "dist"
        if dist.exists():
            _rmtree_force(dist)
