"""Tests for XState-style screen `when` blocks and Effect-TS per-code `on reject` handlers."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import ResolutionError, resolve_program


_TSCHECK = Path(__file__).resolve().parent.parent / "tooling" / "tscheck"


def _charge_system(screen_body: str, *, extra_state: str = "") -> str:
    return f"""
system Billing {{
    error LOW_FUNDS = "INSUFFICIENT_FUNDS"
    error CARD_EXPIRED

    entity Wallet {{
        id: String
        balance: Int
        invariant non_neg: balance >= 0
    }}

    store Db: Relational<Wallet>

    contract Charge(wallet_id: String, amount: Int) {{
        guarantee: Atomic
        onExecute {{
            ensure amount > 0 else reject(LOW_FUNDS)
            w = Db.get(Wallet, wallet_id) else reject("WALLET_NOT_FOUND")
            ensure w.balance >= amount else reject(LOW_FUNDS)
            ensure amount <= 50000 else reject(CARD_EXPIRED)
            w.balance -= amount
            Db.save(w)
        }}
    }}

    stitch BillingEvents {{
        SetAmount(n: Int)
        Submit()
        Reset()
    }}

    screen BillingScreen via BillingEvents {{
        state status: Enum(Editing, Done) = Editing
        state wallet_id: String = "w1"
        state amount: Int = 10
        state busy: Bool = false
        state error: String = ""
        {extra_state}

        invariant valid_amount: amount >= 1 && amount <= 50000
        invariant idle_when_done: !(status == Done && busy)

        {screen_body}
    }}
}}
"""


def test_when_block_and_exhaustive_reject_cases_verify_with_z3():
    src = _charge_system(
        """
        when status == Editing && !busy {
            on SetAmount(n) {
                ensure n >= 1 && n <= 50000 else reject("BAD_AMOUNT")
                amount = n
            }
            on Submit() {
                busy = true
                send Charge(wallet_id: wallet_id, amount: amount)
            }
        }

        on Reset() {
            ensure !busy else reject("BUSY")
            status = Editing
            error = ""
        }

        on accept Charge() {
            busy = false
            status = Done
            error = ""
        }

        on reject Charge.LOW_FUNDS {
            busy = false
            error = "Top up your balance"
        }
        on reject Charge.CARD_EXPIRED {
            busy = false
            error = "Card expired"
        }
        on reject Charge."WALLET_NOT_FOUND" {
            busy = false
            error = "Wallet missing"
        }
        """
    )
    res = compile_source(src)
    assert not res.halted, f"expected verified compile, got: {res.diagnostics}"
    assert res.ui_ir["verification"]["status"] == "passed", res.ui_ir["verification"]


def test_when_block_catches_invariant_violation_in_z3():
    src = _charge_system(
        """
        when status == Editing {
            on SetAmount(n) {
                amount = n
            }
            on Submit() {
                busy = true
                send Charge(wallet_id: wallet_id, amount: amount)
            }
        }

        on Reset() {
            status = Editing
            error = ""
        }

        on accept Charge() {
            busy = false
            status = Done
        }

        on reject Charge(code) {
            busy = false
            error = code
        }
        """
    )
    res = compile_source(src)
    assert res.halted
    codes = {d.get("code") for d in res.diagnostics}
    assert "LXU201" in codes or "LXU206" in codes, res.diagnostics


def test_multi_when_dispatch_nested_and_fallback():
    src = """
system Wizard {
    stitch Wiz {
        Next()
        Back()
    }

    screen WizScreen via Wiz {
        state step: Enum(One, Two, Three) = One
        state ready: Bool = true
        state visits: Int = 0

        invariant visits_non_neg: visits >= 0

        when step == One {
            when ready {
                on Next() {
                    ensure visits < 100 else reject("MAX")
                    step = Two
                    visits = visits + 1
                }
            }
        }
        when step == Two {
            on Next() {
                ensure visits < 100 else reject("MAX")
                step = Three
                visits = visits + 1
            }
        }

        on Back() {
            if step == Three {
                step = Two
            } else {
                step = One
            }
        }
    }
}
"""
    res = compile_source(src)
    assert not res.halted, f"expected multi-when wizard verified: {res.diagnostics}"
    assert res.ui_ir["verification"]["status"] == "passed"


def test_unknown_reject_code_fails_lxu109():
    src = _charge_system(
        """
        on SetAmount(n) {
            ensure n >= 1 else reject("BAD")
            amount = n
        }
        on Submit() {
            ensure !busy else reject("BUSY")
            busy = true
            send Charge(wallet_id: wallet_id, amount: amount)
        }
        on Reset() {
            ensure !busy else reject("BUSY")
            status = Editing
        }
        on accept Charge() {
            busy = false
            status = Done
        }
        on reject Charge.TYPO_CODE {
            busy = false
            error = "nope"
        }
        on reject Charge(code) {
            busy = false
            error = code
        }
        """
    )
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXU109"


def test_non_exhaustive_reject_cases_fail_lxu110():
    src = _charge_system(
        """
        on SetAmount(n) {
            ensure n >= 1 else reject("BAD")
            amount = n
        }
        on Submit() {
            ensure !busy else reject("BUSY")
            busy = true
            send Charge(wallet_id: wallet_id, amount: amount)
        }
        on Reset() {
            ensure !busy else reject("BUSY")
            status = Editing
        }
        on accept Charge() {
            busy = false
            status = Done
        }
        on reject Charge.LOW_FUNDS {
            busy = false
            error = "low"
        }
        """
    )
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXU110"


def test_scoped_screen_reject_cases_require_catchall_lxu110():
    src = """
system ScopedBilling {
    error LOW_FUNDS

    entity Account {
        id: UUID
        balance: Int
        invariant non_neg: balance >= 0
    }
    store Db: Relational<Account>

    contract Debit(account_id: UUID, amount: Int) {
        guarantee: Atomic
        onExecute {
            ensure amount > 0 else reject(LOW_FUNDS)
            a = Db.get(Account, account_id) else reject(LOW_FUNDS)
            ensure a.balance >= amount else reject(LOW_FUNDS)
            a.balance -= amount
            Db.save(a)
        }
    }

    stitch Ev {
        Switch(t: String)
        Go()
    }

    screen ScopedScreen via Ev {
        state tenant: String = "a"
        scope tenant
        scoped state note: String = ""
        scoped state busy: Bool = false

        on Switch(t) {
            tenant = t
            note = ""
            busy = false
        }
        on Go() {
            ensure !busy else reject("BUSY")
            busy = true
            send Debit(account_id: "00000000-0000-0000-0000-000000000001", amount: 1)
        }
        on accept Debit() {
            busy = false
        }
        on reject Debit.LOW_FUNDS {
            busy = false
            note = "low"
        }
    }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXU110"


def test_duplicate_reject_case_fails_lxu103():
    src = _charge_system(
        """
        on SetAmount(n) {
            ensure n >= 1 else reject("BAD")
            amount = n
        }
        on Submit() {
            ensure !busy else reject("BUSY")
            busy = true
            send Charge(wallet_id: wallet_id, amount: amount)
        }
        on Reset() {
            ensure !busy else reject("BUSY")
            status = Editing
        }
        on accept Charge() {
            busy = false
            status = Done
        }
        on reject Charge.LOW_FUNDS {
            busy = false
            error = "first"
        }
        on reject Charge."INSUFFICIENT_FUNDS" {
            busy = false
            error = "dup"
        }
        on reject Charge(code) {
            busy = false
            error = code
        }
        """
    )
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXU103"


def test_when_and_reject_cases_emit_valid_typescript(tmp_path: Path):
    import os
    from tempfile import TemporaryDirectory
    src = _charge_system(
        """
        when status == Editing && !busy {
            on SetAmount(n) {
                ensure n >= 1 && n <= 50000 else reject("BAD_AMOUNT")
                amount = n
            }
            on Submit() {
                busy = true
                send Charge(wallet_id: wallet_id, amount: amount)
            }
        }
        on Reset() {
            ensure !busy else reject("BUSY")
            status = Editing
            error = ""
        }
        on accept Charge() {
            busy = false
            status = Done
            error = ""
        }
        on reject Charge.LOW_FUNDS {
            busy = false
            error = "Top up"
        }
        on reject Charge.CARD_EXPIRED {
            busy = false
            error = "Expired"
        }
        on reject Charge."WALLET_NOT_FOUND" {
            busy = false
            error = "Missing"
        }
        """
    )
    spec = tmp_path / "billing.lx"
    spec.write_text(src, encoding="utf-8")
    generated = _TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="xstate-effect-", dir=generated) as work:
        out_dir = Path(work)
        result = build_project(spec, out_dir)
        assert not result.halted, result.diagnostics
        tsconfig = out_dir / "tsconfig.json"
        assert tsconfig.exists()
        tsc_bin = _TSCHECK / "node_modules" / ".bin" / ("tsc.cmd" if os.name == "nt" else "tsc")
        if tsc_bin.exists():
            cmd = [str(tsc_bin), "--noEmit", "-p", str(tsconfig)]
        else:
            npx = shutil.which("npx") or "npx.cmd"
            cmd = [npx, "tsc", "--noEmit", "-p", str(tsconfig)]
        proc = subprocess.run(cmd, cwd=str(_TSCHECK), capture_output=True, text=True)
        assert proc.returncode == 0, f"tsc failed:\n{proc.stdout}\n{proc.stderr}"
