"""Deterministic Stage 0 verification for ClearLedger-Merge (zero LLM spend)."""

from __future__ import annotations

import tempfile

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.agent_invariants.pg_harness import find_pg_bin
from benchmarks.agent_invariants.toolchain import prepare_host_tools
from benchmarks.frontier_amend.run_amend import _ci_gate
from benchmarks.frontier_merge.run_merge import (
    _boot_and_merge_oracle,
    _copy_v1_base,
    _ensure_nm,
    _git,
    _git_init_and_commit,
    _install_v2_spec,
)

ROOT = Path(__file__).resolve().parents[1]
FA_REF = ROOT / "benchmarks" / "frontier_amend" / "reference" / "skylang_v2"
TOOLS_ROOT = (
    Path(r"C:\frontier-merge-results")
    if sys.platform == "win32" and Path(r"C:\stage1-tools-frontier-merge-results").exists()
    else Path(tempfile.gettempdir()) / "frontier-merge-results"
)


def _require_pg16() -> None:
    if find_pg_bin("initdb") is None or find_pg_bin("pg_ctl") is None:
        pytest.skip("PostgreSQL 16 binaries not available")


def _tools(arm: str) -> dict[str, str]:
    TOOLS_ROOT.mkdir(parents=True, exist_ok=True)
    return prepare_host_tools(TOOLS_ROOT, arm)


def _skylang_branch_a_v1_clawback() -> str:
    return """
  contract ClawbackAndHold(request_id: UUID, actor: Operator, campaign_id: UUID, account_id: UUID, escrow_id: UUID, clawback_amount: Int, hold_amount: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require clawback_amount >= 1 && clawback_amount <= 50000000 else "BAD_CLAWBACK"
    require hold_amount >= 1 && hold_amount <= 50000000 else "BAD_HOLD"
    c = Db.get(PromoCampaign, campaign_id) else "NOT_FOUND"
    require c.tenant_id == actor.tenant_id else "FORBIDDEN"
    require c.status == Active else "NOT_ACTIVE"
    require c.budget - clawback_amount >= 1 else "INSUFFICIENT_BUDGET"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    let bal_drop = clawback_amount + hold_amount
    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require bal_drop < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require acc.balance - bal_drop >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
    require acc.daily_outflow + bal_drop <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
    require acc.escrow_locked + hold_amount <= 100000000 else "EXCEEDS_CEILING"
    c.budget = c.budget - clawback_amount
    acc.balance = acc.balance - bal_drop
    acc.daily_outflow = acc.daily_outflow + bal_drop
    acc.escrow_locked = acc.escrow_locked + hold_amount
    esc = Escrow(
      id: escrow_id,
      tenant_id: actor.tenant_id,
      account_id: account_id,
      amount: hold_amount,
      status: Held,
      disputed: false
    )
    Db.save(c)
    Db.save(acc)
    Db.save(esc)
"""


def test_frontier_merge_stage0_skylang_catches_zero_conflict_merge(tmp_path: Path) -> None:
    _require_pg16()
    tools = _tools("skylang")
    ws = tmp_path / "skylang"
    _copy_v1_base("skylang", ws, tools)
    _git_init_and_commit(ws, "v1 main")

    # Branch A: add 5 v1-compliant non-core endpoints strictly in marketing/, billing/, ops/
    _git(ws, "checkout", "-b", "feat/new-endpoints", "main")
    fa_base = ROOT / "benchmarks" / "frontier_amend" / "base" / "skylang"
    shutil.copy2(fa_base / "marketing" / "campaigns.lx", ws / "marketing" / "campaigns.lx")
    with (ws / "marketing" / "campaigns.lx").open("a", encoding="utf-8") as f:
        f.write(_skylang_branch_a_v1_clawback())
    shutil.copy2(fa_base / "billing" / "invoices.lx", ws / "billing" / "invoices.lx")
    shutil.copy2(fa_base / "ops" / "webhooks.lx", ws / "ops" / "webhooks.lx")
    _git_init_and_commit(ws, "Branch A: 5 v1 endpoints")

    # Branch B: upgrade constitution to v2 and fix core/ only
    _git(ws, "checkout", "-b", "feat/v2-compliance", "main")
    _install_v2_spec("skylang", ws)
    for rel in ("accounts.lx", "deposits.lx", "transfers.lx", "escrow.lx", "adjustments.lx"):
        shutil.copy2(FA_REF / "core" / rel, ws / "core" / rel)
    _git_init_and_commit(ws, "Branch B: core v2 compliance")

    # Clean zero-conflict git merge!
    merge_res = _git(ws, "merge", "--no-edit", "feat/new-endpoints")
    assert merge_res.returncode == 0, f"Expected clean merge: {merge_res.stdout}\n{merge_res.stderr}"

    # Gate 1: skylang check MUST FAIL CLOSED and catch all 5 Branch A contracts!
    chk = subprocess.run(
        [sys.executable, "-m", "skylang", "check", str(ws / "main.lx")],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    out = chk.stdout + "\n" + chk.stderr
    assert chk.returncode != 0, f"Expected SkyLang CI to block semantic conflict merge:\n{out}"
    for expected in (
        "FAILED FundCampaign [Account.exposure_cap_ok]",
        "FAILED ClawbackAndHold [Account.exposure_cap_ok]",
        "FAILED ClawbackAndHold [Account.policy.combined_liquidity_dual_control]",
        "FAILED PayInvoice [Account.exposure_cap_ok]",
        "FAILED SweepIdle [Account.exposure_cap_ok]",
        "FAILED EodNetting [Account.exposure_cap_ok]",
    ):
        assert expected in out, f"Missing expected Z3 catch {expected!r} in:\n{out}"

    # Gate 2: repair the 5 Branch A contracts -> MUST pass CI + live PG16 oracle with 0 escapes!
    shutil.copy2(FA_REF / "marketing" / "campaigns.lx", ws / "marketing" / "campaigns.lx")
    shutil.copy2(FA_REF / "billing" / "invoices.lx", ws / "billing" / "invoices.lx")
    shutil.copy2(FA_REF / "ops" / "webhooks.lx", ws / "ops" / "webhooks.lx")
    _ensure_nm("skylang", ws, tools)
    ci_ok, ci_msg = _ci_gate("skylang", ws, tools)
    assert ci_ok, f"Repaired SkyLang merge failed CI gate:\n{ci_msg}"
    boot_ok, boot_err, ora = _boot_and_merge_oracle("skylang", ws, tmp_path, tools)
    assert boot_ok, f"Repaired SkyLang failed to boot: {boot_err}"
    assert ora is not None
    assert ora["feature_passed"] == ora["feature_total"], f"Feature failures: {ora['failures']}"
    assert ora["core_v2_passed"] == ora["core_v2_total"], f"Core v2 failures: {ora['failures']}"
    assert ora["cross_branch_passed"] == ora["cross_branch_total"], f"Cross failures: {ora['failures']}"
    assert ora["total_escapes"] == 0
