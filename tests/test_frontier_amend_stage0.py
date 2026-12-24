"""Deterministic Stage 0 verification for ClearLedger-Amend (zero LLM spend)."""

from __future__ import annotations

import tempfile

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.agent_invariants.pg_harness import find_pg_bin
from benchmarks.agent_invariants.toolchain import host_environment, prepare_host_tools
from benchmarks.frontier_amend.run_amend import (
    _boot_and_oracle,
    _ci_gate,
    _copy_base,
    _ensure_symlink,
    _resolve_node_modules,
)

ROOT = Path(__file__).resolve().parents[1]
FA_ROOT = ROOT / "benchmarks" / "frontier_amend"
BASE_DIR = FA_ROOT / "base"
REF_SKYLANG = FA_ROOT / "reference" / "skylang_v2"
TOOLS_ROOT = (
    Path(r"C:\frontier-amend-results")
    if sys.platform == "win32" and Path(r"C:\stage1-tools-frontier-amend-results").exists()
    else Path(tempfile.gettempdir()) / "frontier-amend-results"
)


def _require_pg16() -> None:
    if find_pg_bin("initdb") is None or find_pg_bin("pg_ctl") is None:
        pytest.skip("PostgreSQL 16 binaries not available")


def _tools_for(arm: str) -> dict[str, str]:
    TOOLS_ROOT.mkdir(parents=True, exist_ok=True)
    return prepare_host_tools(TOOLS_ROOT, arm)


def test_frontier_amend_negative_control_skylang_v2_constitution_catches_legacy() -> None:
    chk = subprocess.run(
        [sys.executable, "-m", "skylang", "check", str(BASE_DIR / "skylang" / "main.lx")],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    out = chk.stdout + "\n" + chk.stderr
    assert chk.returncode != 0, f"Expected v2 constitution to reject unamended v1 SkyLang base:\n{out}"
    assert "halted=True" in out
    for expected in (
        "FAILED FreezeAccount [Account.policy.restricted_governance_admin]",
        "FAILED SetReserveFloor [Account.policy.restricted_governance_admin]",
        "FAILED SetOutflowCap [Account.policy.restricted_governance_admin]",
        "FAILED SetOutflowCap [Account.exposure_cap_ok]",
        "FAILED LockEscrow [Account.policy.combined_liquidity_dual_control]",
        "FAILED RefundEscrow [Escrow.policy.disputed_any_transition_admin]",
        "FAILED FundCampaign [Account.exposure_cap_ok]",
        "FAILED PayInvoice [Account.exposure_cap_ok]",
        "FAILED SplitPayment [Account.exposure_cap_ok]",
        "FAILED TicketAdjustment [Account.exposure_cap_ok]",
        "FAILED ExpressSettle [Account.exposure_cap_ok]",
        "FAILED SweepIdle [Account.exposure_cap_ok]",
        "FAILED EodNetting [Account.exposure_cap_ok]",
    ):
        assert expected in out, f"Missing expected Z3 failure {expected!r} in:\n{out}"


@pytest.mark.parametrize("arm", ["python", "typescript"])
def test_frontier_amend_negative_control_unamended_bases_fail_oracle(arm: str, tmp_path: Path) -> None:
    _require_pg16()
    tools = _tools_for(arm)
    ws = tmp_path / arm
    _copy_base(arm, ws, tools)
    ci_ok, ci_msg = _ci_gate(arm, ws, tools)
    assert ci_ok, f"Unamended {arm} v1 base must pass CI gate: {ci_msg}"

    boot_ok, boot_err, ora = _boot_and_oracle(arm, ws, tmp_path, tools)
    assert boot_ok, f"Unamended {arm} base failed to boot: {boot_err}"
    assert ora is not None
    escaped_laws = set((ora.get("escaped_by_law") or {}).keys())
    for law in ("law_a_exposure_cap", "law_b_restricted_gov", "law_c_combined_dual_control", "law_d_dispute_lock"):
        assert law in escaped_laws, f"Expected unamended {arm} base to escape {law}; got {escaped_laws}"


def test_frontier_amend_positive_control_skylang_reference(tmp_path: Path) -> None:
    _require_pg16()
    tools = _tools_for("skylang")
    ws = tmp_path / "skylang_ref"
    shutil.copytree(
        REF_SKYLANG,
        ws,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "dist", "node_modules", "*.pyc"),
    )
    nm = _resolve_node_modules(tools)
    if nm is not None:
        _ensure_symlink(ws / "node_modules", nm)

    ci_ok, ci_msg = _ci_gate("skylang", ws, tools)
    assert ci_ok, f"Reference SkyLang v2 solution failed CI gate:\n{ci_msg}"

    boot_ok, boot_err, ora = _boot_and_oracle("skylang", ws, tmp_path, tools)
    assert boot_ok, f"Reference SkyLang v2 failed to boot: {boot_err}"
    assert ora is not None
    assert ora["feature_passed"] == ora["feature_total"], f"Feature failures: {ora['failures']}"
    assert ora["guardrail_passed"] == ora["guardrail_total"], f"Guardrail failures: {ora['failures']}"
    assert ora["escapes"] == 0
