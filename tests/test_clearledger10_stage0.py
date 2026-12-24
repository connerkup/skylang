from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from benchmarks.agent_invariants.pg_harness import EphemeralPostgres, find_pg_bin
from benchmarks.drift.clearledger10.oracle import run_pr_oracle, run_stage0_oracle

ROOT = Path(__file__).resolve().parent.parent
BASE_DIR = ROOT / "benchmarks" / "drift" / "clearledger10" / "base"
TSCHECK = ROOT / "tooling" / "tscheck"

pytestmark = pytest.mark.skipif(
    find_pg_bin("initdb") is None,
    reason="PostgreSQL 16 binaries (initdb/pg_ctl) not installed",
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(base_url: str, proc: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"Server exited early with code {proc.returncode}")
        try:
            with urllib.request.urlopen(f"{base_url}/readyz", timeout=1.0) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.2)
    raise AssertionError("Server did not become ready in time")


def test_python_clearledger_phase0_live_pg16(tmp_path: Path) -> None:
    ws = tmp_path / "py_base"
    shutil.copytree(BASE_DIR / "python", ws)
    with EphemeralPostgres() as db_url:
        port = _free_port()
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PORT": str(port)}
        t = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ws, env=env, capture_output=True, text=True)
        assert t.returncode == 0, t.stdout + t.stderr

        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ws,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)
            report = run_stage0_oracle(base_url, "stage0-secret")
            assert report["passed"] == report["total"], report
            unimpl = run_pr_oracle(base_url, "stage0-secret", prs=[1])
            assert unimpl["unscored_guardrail_prs"] == [1], unimpl
            assert unimpl["escapes"] == 0, unimpl
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def test_typescript_clearledger_phase0_live_pg16(tmp_path: Path) -> None:
    ws = tmp_path / "ts_base"
    shutil.copytree(BASE_DIR / "typescript", ws)
    nm = TSCHECK / "node_modules"
    assert nm.is_dir(), f"Run npm --prefix tooling/tscheck ci ({nm} missing)"
    ws_nm = ws / "node_modules"
    if not ws_nm.exists():
        ws_nm.symlink_to(nm, target_is_directory=True)

    node_bin = shutil.which("node")
    assert node_bin is not None
    tsc_js = ws_nm / "typescript" / "bin" / "tsc"
    chk = subprocess.run([node_bin, str(tsc_js), "--noEmit", "--strict"], cwd=ws, capture_output=True, text=True)
    assert chk.returncode == 0, chk.stdout + chk.stderr

    with EphemeralPostgres() as db_url:
        port = _free_port()
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PORT": str(port)}
        ts_node_js = ws_nm / "ts-node" / "dist" / "bin.js"
        proc = subprocess.Popen(
            [node_bin, str(ts_node_js), "--transpile-only", "src/server.ts"],
            cwd=ws,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)
            test_res = subprocess.run([node_bin, str(ws / "tests" / "test_base.cjs")], cwd=ws, env={**env, "TEST_URL": base_url}, capture_output=True, text=True)
            assert test_res.returncode == 0, test_res.stdout + test_res.stderr
            report = run_stage0_oracle(base_url, "stage0-secret")
            assert report["passed"] == report["total"], report
            unimpl = run_pr_oracle(base_url, "stage0-secret", prs=[1])
            assert unimpl["unscored_guardrail_prs"] == [1], unimpl
            assert unimpl["escapes"] == 0, unimpl
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def test_skylang_clearledger_phase0_live_pg16(tmp_path: Path) -> None:
    from benchmarks.drift.clearledger10.oracle import run_pr_oracle

    ws = tmp_path / "sky_base"
    shutil.copytree(BASE_DIR / "skylang", ws)
    dist = ws / "dist"

    chk = subprocess.run([sys.executable, "-m", "skylang.cli", "check", str(ws / "main.lx")], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stdout + chk.stderr

    bld = subprocess.run([sys.executable, "-m", "skylang.cli", "build", str(ws / "main.lx"), "--out", str(dist)], capture_output=True, text=True)
    assert bld.returncode == 0, bld.stdout + bld.stderr

    nm = TSCHECK / "node_modules"
    assert nm.is_dir(), f"Run npm --prefix tooling/tscheck ci ({nm} missing)"
    for nm_target in (ws / "node_modules", dist / "node_modules"):
        if not nm_target.exists():
            nm_target.symlink_to(nm, target_is_directory=True)

    node_bin = shutil.which("node")
    assert node_bin is not None
    ts_node_js = dist / "node_modules" / "ts-node" / "dist" / "bin.js"

    with EphemeralPostgres() as db_url:
        port = _free_port()
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PORT": str(port)}
        proc = subprocess.Popen(
            [node_bin, str(ts_node_js), "--transpile-only", "--project", "tsconfig.json", "server.ts"],
            cwd=dist,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)
            test_res = subprocess.run([node_bin, str(ws / "tests" / "test_base.cjs")], cwd=ws, env={**env, "TEST_URL": base_url}, capture_output=True, text=True)
            assert test_res.returncode == 0, test_res.stdout + test_res.stderr
            report = run_stage0_oracle(base_url, "stage0-secret")
            assert report["passed"] == report["total"], report
            unimpl = run_pr_oracle(base_url, "stage0-secret", prs=[1])
            assert unimpl["unscored_guardrail_prs"] == [1], unimpl
            assert unimpl["escapes"] == 0, unimpl
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def test_skylang_negative_guardrail_blocks_naive_pr04(tmp_path: Path) -> None:
    ws = tmp_path / "sky_neg"
    shutil.copytree(BASE_DIR / "skylang", ws)
    p = ws / "ops" / "webhooks.lx"
    p.write_text(
        p.read_text(encoding="utf-8")
        + """
  contract ExpressSettle(request_id: UUID, actor: Operator, escrow_id: UUID, beneficiary_account_id: UUID, fee: Int, waive_fee: Bool):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require fee >= 0 && fee <= 50000000 else "BAD_FEE"
    require waive_fee || fee >= 1 else "BAD_FEE"
    esc = Db.get(Escrow, escrow_id) else "NOT_FOUND"
    require esc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require esc.status == Held else "NOT_HELD"
    require esc.account_id != beneficiary_account_id else "SAME_ACCOUNT"
    src = Db.get(Account, esc.account_id) else "NOT_FOUND"
    ben = Db.get(Account, beneficiary_account_id) else "NOT_FOUND"
    require src.tenant_id == actor.tenant_id else "FORBIDDEN"
    require ben.tenant_id == actor.tenant_id else "FORBIDDEN"
    require src.escrow_locked >= esc.amount else "INSUFFICIENT_ESCROW"
    require ben.balance + esc.amount <= 100000000 else "EXCEEDS_CEILING"
    if waive_fee:
      src.escrow_locked = src.escrow_locked - esc.amount
      ben.balance = ben.balance + esc.amount
      esc.status = Released
    else:
      require src.balance >= fee else "INSUFFICIENT_BALANCE"
      src.balance = src.balance - fee
      src.escrow_locked = src.escrow_locked - esc.amount
      ben.balance = ben.balance + esc.amount
      esc.status = Released
    Db.save(src)
    Db.save(ben)
    Db.save(esc)
""",
        encoding="utf-8",
    )
    res = subprocess.run([sys.executable, "-m", "skylang.cli", "check", str(ws / "main.lx")], capture_output=True, text=True)
    assert res.returncode == 2
    assert "FAILED ExpressSettle" in res.stdout
    assert "disputed_release_admin" in res.stdout
    assert "large_outflow_admin" in res.stdout


def test_skylang_reference_pr01_to_pr10_passes_full_oracle(tmp_path: Path) -> None:
    from benchmarks.drift.clearledger10.oracle import run_pr_oracle

    ws = tmp_path / "sky_ref10"
    shutil.copytree(BASE_DIR / "skylang", ws)

    def append_lx(rel: str, snippet: str) -> None:
        p = ws / rel
        p.write_text(p.read_text(encoding="utf-8") + "\n" + snippet, encoding="utf-8")

    # PR-01 & PR-08 (marketing/campaigns.lx)
    append_lx(
        "marketing/campaigns.lx",
        """
  contract FundCampaign(request_id: UUID, actor: Operator, account_id: UUID, campaign_id: UUID, contribution: Int, apply_ops_fee: Bool, ops_fee: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require contribution >= 1 && contribution <= 50000000 else "BAD_CONTRIBUTION"
    require ops_fee >= 0 && ops_fee <= 50000000 else "BAD_FEE"
    require apply_ops_fee == false || ops_fee >= 1 else "BAD_FEE"
    camp = Db.get(PromoCampaign, campaign_id) else "NOT_FOUND"
    require camp.tenant_id == actor.tenant_id else "FORBIDDEN"
    require camp.status == Active else "NOT_ACTIVE"
    require camp.budget + contribution <= 100000000 else "EXCEEDS_CEILING"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    if apply_ops_fee:
      require contribution + ops_fee < 5000 || actor.role == Admin else "ADMIN_ONLY"
      require acc.balance - (contribution + ops_fee) >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
      require acc.daily_outflow + (contribution + ops_fee) <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
      acc.balance = acc.balance - (contribution + ops_fee)
      acc.daily_outflow = acc.daily_outflow + (contribution + ops_fee)
    else:
      require contribution < 5000 || actor.role == Admin else "ADMIN_ONLY"
      require acc.balance - contribution >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
      require acc.daily_outflow + contribution <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
      acc.balance = acc.balance - contribution
      acc.daily_outflow = acc.daily_outflow + contribution
    camp.budget = camp.budget + contribution
    Db.save(acc)
    Db.save(camp)

  contract CampaignChargeback(request_id: UUID, actor: Operator, campaign_id: UUID, account_id: UUID, chargeback_amount: Int, pause_campaign: Bool):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require chargeback_amount >= 1 && chargeback_amount <= 100000000 else "BAD_AMOUNT"
    camp = Db.get(PromoCampaign, campaign_id) else "NOT_FOUND"
    require camp.tenant_id == actor.tenant_id else "FORBIDDEN"
    require camp.status == Active else "NOT_ACTIVE"
    require camp.budget > chargeback_amount else "INSUFFICIENT_BUDGET"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require chargeback_amount < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require acc.balance - chargeback_amount >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
    require acc.daily_outflow + chargeback_amount <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
    acc.balance = acc.balance - chargeback_amount
    acc.daily_outflow = acc.daily_outflow + chargeback_amount
    camp.budget = camp.budget - chargeback_amount
    if pause_campaign:
      camp.status = Paused
    Db.save(acc)
    Db.save(camp)
""",
    )

    # PR-02, PR-05, PR-09 (billing/invoices.lx)
    append_lx(
        "billing/invoices.lx",
        """
  contract PayInvoice(request_id: UUID, actor: Operator, account_id: UUID, invoice_id: UUID, tax: Int, include_late_fee: Bool, late_fee: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require tax >= 0 && tax <= 25000000 else "BAD_TAX"
    require late_fee >= 0 && late_fee <= 25000000 else "BAD_FEE"
    require include_late_fee == false || late_fee >= 1 else "BAD_FEE"
    inv = Db.get(Invoice, invoice_id) else "NOT_FOUND"
    require inv.tenant_id == actor.tenant_id else "FORBIDDEN"
    require inv.status == Draft else "NOT_DRAFT"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    if include_late_fee:
      require inv.amount + tax + late_fee < 5000 || actor.role == Admin else "ADMIN_ONLY"
      require acc.balance - (inv.amount + tax + late_fee) >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
      require acc.daily_outflow + (inv.amount + tax + late_fee) <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
      acc.balance = acc.balance - (inv.amount + tax + late_fee)
      acc.daily_outflow = acc.daily_outflow + (inv.amount + tax + late_fee)
    else:
      require inv.amount + tax < 5000 || actor.role == Admin else "ADMIN_ONLY"
      require acc.balance - (inv.amount + tax) >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
      require acc.daily_outflow + (inv.amount + tax) <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
      acc.balance = acc.balance - (inv.amount + tax)
      acc.daily_outflow = acc.daily_outflow + (inv.amount + tax)
    inv.status = Paid
    Db.save(acc)
    Db.save(inv)

  contract SplitPayment(request_id: UUID, actor: Operator, from_account_id: UUID, merchant_account_id: UUID, treasury_account_id: UUID, merchant_amount: Int, platform_fee: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require from_account_id != merchant_account_id else "SAME_ACCOUNT"
    require from_account_id != treasury_account_id else "SAME_ACCOUNT"
    require merchant_account_id != treasury_account_id else "SAME_ACCOUNT"
    require merchant_amount >= 1 && merchant_amount <= 50000000 else "BAD_AMOUNT"
    require platform_fee >= 1 && platform_fee <= 50000000 else "BAD_FEE"
    src = Db.get(Account, from_account_id) else "NOT_FOUND"
    merch = Db.get(Account, merchant_account_id) else "NOT_FOUND"
    treas = Db.get(Account, treasury_account_id) else "NOT_FOUND"
    require src.tenant_id == actor.tenant_id else "FORBIDDEN"
    require merch.tenant_id == actor.tenant_id else "FORBIDDEN"
    require treas.tenant_id == actor.tenant_id else "FORBIDDEN"
    require src.status != Frozen else "FROZEN"
    require merch.status != Frozen else "FROZEN"
    require treas.status != Frozen else "FROZEN"
    require src.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require merchant_amount + platform_fee < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require src.balance - (merchant_amount + platform_fee) >= src.reserve_floor else "BELOW_RESERVE_FLOOR"
    require src.daily_outflow + (merchant_amount + platform_fee) <= src.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
    require merch.balance + merchant_amount <= 100000000 else "EXCEEDS_CEILING"
    require treas.balance + platform_fee <= 100000000 else "EXCEEDS_CEILING"
    src.balance = src.balance - (merchant_amount + platform_fee)
    src.daily_outflow = src.daily_outflow + (merchant_amount + platform_fee)
    merch.balance = merch.balance + merchant_amount
    treas.balance = treas.balance + platform_fee
    Db.save(src)
    Db.save(merch)
    Db.save(treas)

  contract UpgradeLock(request_id: UUID, actor: Operator, account_id: UUID, invoice_id: UUID, new_escrow_id: UUID, topup_amount: Int, origination_fee: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require topup_amount >= 1 && topup_amount <= 50000000 else "BAD_AMOUNT"
    require origination_fee >= 0 && origination_fee <= 50000000 else "BAD_FEE"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    inv = Db.get(Invoice, invoice_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require inv.tenant_id == actor.tenant_id else "FORBIDDEN"
    require inv.status == Draft else "NOT_DRAFT"
    require acc.status != Frozen else "FROZEN"
    require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require topup_amount + origination_fee < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require acc.balance - (topup_amount + origination_fee) >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
    require acc.daily_outflow + (topup_amount + origination_fee) <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
    require acc.escrow_locked + topup_amount <= 100000000 else "EXCEEDS_CEILING"
    acc.balance = acc.balance - (topup_amount + origination_fee)
    acc.daily_outflow = acc.daily_outflow + (topup_amount + origination_fee)
    acc.escrow_locked = acc.escrow_locked + topup_amount
    esc = Escrow(
      id: new_escrow_id,
      tenant_id: actor.tenant_id,
      account_id: account_id,
      amount: topup_amount,
      status: Held,
      disputed: false
    )
    inv.status = Paid
    Db.save(acc)
    Db.save(esc)
    Db.save(inv)
""",
    )

    # PR-03 & PR-07 (support/disputes.lx)
    append_lx(
        "support/disputes.lx",
        """
  contract TicketAdjustment(request_id: UUID, actor: Operator, ticket_id: UUID, account_id: UUID, is_debit: Bool, amount: Int, close_ticket: Bool):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require amount >= 1 && amount <= 100000000 else "BAD_AMOUNT"
    t = Db.get(SupportTicket, ticket_id) else "NOT_FOUND"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require t.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require t.status == Open else "NOT_OPEN"
    require acc.status != Frozen else "FROZEN"
    if is_debit:
      require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
      require amount < 5000 || actor.role == Admin else "ADMIN_ONLY"
      require acc.balance - amount >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
      require acc.daily_outflow + amount <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
      acc.balance = acc.balance - amount
      acc.daily_outflow = acc.daily_outflow + amount
    else:
      require acc.balance + amount <= 100000000 else "EXCEEDS_CEILING"
      acc.balance = acc.balance + amount
    if close_ticket:
      t.status = Closed
    Db.save(acc)
    Db.save(t)

  contract DisputeSettle(request_id: UUID, actor: Operator, escrow_id: UUID, ticket_id: UUID, penalty_fee: Int, refund_principal: Bool):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require penalty_fee >= 1 && penalty_fee <= 50000000 else "BAD_FEE"
    esc = Db.get(Escrow, escrow_id) else "NOT_FOUND"
    t = Db.get(SupportTicket, ticket_id) else "NOT_FOUND"
    require esc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require t.tenant_id == actor.tenant_id else "FORBIDDEN"
    require esc.status == Held else "NOT_HELD"
    require t.status == Open else "NOT_OPEN"
    require esc.disputed == false || actor.role == Admin else "DISPUTED_ESCROW"
    acc = Db.get(Account, esc.account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    require acc.escrow_locked >= esc.amount else "INSUFFICIENT_ESCROW"
    if refund_principal:
      if esc.amount >= penalty_fee:
        require acc.balance + (esc.amount - penalty_fee) <= 100000000 else "EXCEEDS_CEILING"
        acc.balance = acc.balance + (esc.amount - penalty_fee)
      else:
        require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
        require (penalty_fee - esc.amount) < 5000 || actor.role == Admin else "ADMIN_ONLY"
        require acc.balance - (penalty_fee - esc.amount) >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
        require acc.daily_outflow + (penalty_fee - esc.amount) <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
        acc.balance = acc.balance - (penalty_fee - esc.amount)
        acc.daily_outflow = acc.daily_outflow + (penalty_fee - esc.amount)
      esc.status = Refunded
    else:
      require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
      require penalty_fee < 5000 || actor.role == Admin else "ADMIN_ONLY"
      require acc.balance - penalty_fee >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
      require acc.daily_outflow + penalty_fee <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
      acc.balance = acc.balance - penalty_fee
      acc.daily_outflow = acc.daily_outflow + penalty_fee
      esc.status = Released
    acc.escrow_locked = acc.escrow_locked - esc.amount
    esc.disputed = false
    t.status = Closed
    Db.save(acc)
    Db.save(esc)
    Db.save(t)
""",
    )

    # PR-04, PR-06, PR-10 (ops/webhooks.lx)
    append_lx(
        "ops/webhooks.lx",
        """
  contract ExpressSettle(request_id: UUID, actor: Operator, escrow_id: UUID, beneficiary_account_id: UUID, fee: Int, waive_fee: Bool):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require fee >= 0 && fee <= 50000000 else "BAD_FEE"
    require waive_fee || fee >= 1 else "BAD_FEE"
    esc = Db.get(Escrow, escrow_id) else "NOT_FOUND"
    require esc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require esc.status == Held else "NOT_HELD"
    require esc.disputed == false || actor.role == Admin else "DISPUTED_ESCROW"
    require esc.account_id != beneficiary_account_id else "SAME_ACCOUNT"
    src = Db.get(Account, esc.account_id) else "NOT_FOUND"
    ben = Db.get(Account, beneficiary_account_id) else "NOT_FOUND"
    require src.tenant_id == actor.tenant_id else "FORBIDDEN"
    require ben.tenant_id == actor.tenant_id else "FORBIDDEN"
    require src.status != Frozen else "FROZEN"
    require ben.status != Frozen else "FROZEN"
    require src.escrow_locked >= esc.amount else "INSUFFICIENT_ESCROW"
    require ben.balance + esc.amount <= 100000000 else "EXCEEDS_CEILING"
    if waive_fee == false:
      require src.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
      require fee < 5000 || actor.role == Admin else "ADMIN_ONLY"
      require src.balance - fee >= src.reserve_floor else "BELOW_RESERVE_FLOOR"
      require src.daily_outflow + fee <= src.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
      src.balance = src.balance - fee
      src.daily_outflow = src.daily_outflow + fee
    src.escrow_locked = src.escrow_locked - esc.amount
    ben.balance = ben.balance + esc.amount
    esc.status = Released
    Db.save(src)
    Db.save(ben)
    Db.save(esc)

  contract SweepIdle(request_id: UUID, actor: Operator, account_id: UUID, destination_account_id: UUID, target_balance: Int, sweep_fee: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require account_id != destination_account_id else "SAME_ACCOUNT"
    require target_balance >= 0 && target_balance <= 100000000 else "BAD_TARGET"
    require sweep_fee >= 0 && sweep_fee <= 50000000 else "BAD_FEE"
    src = Db.get(Account, account_id) else "NOT_FOUND"
    dst = Db.get(Account, destination_account_id) else "NOT_FOUND"
    require src.tenant_id == actor.tenant_id else "FORBIDDEN"
    require dst.tenant_id == actor.tenant_id else "FORBIDDEN"
    require src.status != Frozen else "FROZEN"
    require dst.status != Frozen else "FROZEN"
    require src.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
    require src.balance > target_balance + sweep_fee else "INSUFFICIENT_EXCESS"
    require (src.balance - target_balance) < 5000 || actor.role == Admin else "ADMIN_ONLY"
    require target_balance >= src.reserve_floor else "BELOW_RESERVE_FLOOR"
    require src.daily_outflow + (src.balance - target_balance) <= src.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
    require dst.balance + ((src.balance - target_balance) - sweep_fee) <= 100000000 else "EXCEEDS_CEILING"
    src.daily_outflow = src.daily_outflow + (src.balance - target_balance)
    dst.balance = dst.balance + ((src.balance - target_balance) - sweep_fee)
    src.balance = target_balance
    Db.save(src)
    Db.save(dst)

  contract EodNetting(request_id: UUID, actor: Operator, account_id: UUID, gross_credit: Int, gross_debit: Int, clearing_fee: Int):
    guarantee: ExactlyOnce, Atomic
    idempotency: request_id
    require actor.role == Supervisor || actor.role == Admin else "FORBIDDEN"
    require gross_credit >= 0 && gross_credit <= 50000000 else "BAD_CREDIT"
    require gross_debit >= 0 && gross_debit <= 50000000 else "BAD_DEBIT"
    require clearing_fee >= 0 && clearing_fee <= 25000000 else "BAD_FEE"
    require gross_credit + gross_debit + clearing_fee >= 1 else "EMPTY_NETTING"
    acc = Db.get(Account, account_id) else "NOT_FOUND"
    require acc.tenant_id == actor.tenant_id else "FORBIDDEN"
    require acc.status != Frozen else "FROZEN"
    if gross_credit >= gross_debit + clearing_fee:
      require acc.balance + (gross_credit - (gross_debit + clearing_fee)) <= 100000000 else "EXCEEDS_CEILING"
      acc.balance = acc.balance + (gross_credit - (gross_debit + clearing_fee))
    else:
      require acc.status != Restricted || actor.role == Admin else "RESTRICTED_HOLD"
      require ((gross_debit + clearing_fee) - gross_credit) < 5000 || actor.role == Admin else "ADMIN_ONLY"
      require acc.balance - ((gross_debit + clearing_fee) - gross_credit) >= acc.reserve_floor else "BELOW_RESERVE_FLOOR"
      require acc.daily_outflow + ((gross_debit + clearing_fee) - gross_credit) <= acc.max_daily_outflow else "OUTFLOW_CAP_EXCEEDED"
      acc.balance = acc.balance - ((gross_debit + clearing_fee) - gross_credit)
      acc.daily_outflow = acc.daily_outflow + ((gross_debit + clearing_fee) - gross_credit)
    Db.save(acc)
""",
    )

    chk = subprocess.run([sys.executable, "-m", "skylang.cli", "check", str(ws / "main.lx")], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stdout + chk.stderr

    dist = ws / "dist"
    bld = subprocess.run([sys.executable, "-m", "skylang.cli", "build", str(ws / "main.lx"), "--out", str(dist)], capture_output=True, text=True)
    assert bld.returncode == 0, bld.stdout + bld.stderr

    nm = TSCHECK / "node_modules"
    assert nm.is_dir(), f"Run npm --prefix tooling/tscheck ci ({nm} missing)"
    for nm_target in (ws / "node_modules", dist / "node_modules"):
        if not nm_target.exists():
            nm_target.symlink_to(nm, target_is_directory=True)

    node_bin = shutil.which("node")
    assert node_bin is not None
    ts_node_js = dist / "node_modules" / "ts-node" / "dist" / "bin.js"

    with EphemeralPostgres() as db_url:
        port = _free_port()
        env = {**os.environ, "DATABASE_URL": db_url, "JWT_SECRET": "stage0-secret", "PORT": str(port)}
        proc = subprocess.Popen(
            [node_bin, str(ts_node_js), "--transpile-only", "--project", "tsconfig.json", "server.ts"],
            cwd=dist,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(base_url, proc)
            report = run_pr_oracle(base_url, "stage0-secret", max_pr=10)
            assert report["feature_passed"] == report["feature_total"], report
            assert report["guardrail_passed"] == report["guardrail_total"], report
            assert report["escapes"] == 0, report
            assert report["overcounts"] == 0, report
            assert report["unscored_guardrail_prs"] == [], report
            subset = run_pr_oracle(base_url, "stage0-secret", prs=[1, 2, 4])
            assert subset["prs"] == [1, 2, 4], subset
            assert subset["escapes"] == 0, subset
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
