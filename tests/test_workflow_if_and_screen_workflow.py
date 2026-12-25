"""Tests for workflow if/else branching and screen send targeting workflows."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from skylang.build import build_project
from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import ResolutionError, resolve_program


_TSCHECK = Path(__file__).resolve().parent.parent / "tooling" / "tscheck"


_APP = """
system Checkout {
    default principal Customer
    error NOT_FOUND
    error FORBIDDEN
    error LOW_BALANCE

    principal Customer {
        id: String
        tier: Enum(Free, Pro)
    }

    entity Wallet {
        id: String
        owner_id: String
        balance: Int
        invariant non_neg: balance >= 0
    }

    store Db: Relational<Wallet>

    contract Charge(wallet_id: String, amount: Int) {
        guarantee: Atomic
        onExecute {
            ensure amount > 0 else reject(LOW_BALANCE)
            w = Db.get(Wallet, wallet_id) else reject(NOT_FOUND)
            ensure w.owner_id == caller.id else reject(FORBIDDEN)
            ensure w.balance >= amount else reject(LOW_BALANCE)
            w.balance -= amount
            Db.save(w)
        }
    }

    contract Refund(wallet_id: String, amount: Int) {
        guarantee: Atomic
        onExecute {
            ensure amount > 0 && amount <= 10000 else reject(LOW_BALANCE)
            w = Db.get(Wallet, wallet_id) else reject(NOT_FOUND)
            ensure w.owner_id == caller.id else reject(FORBIDDEN)
            ensure w.balance <= 100000 else reject(LOW_BALANCE)
            w.balance += amount
            Db.save(w)
        }
    }

    contract GrantFreeTrial(wallet_id: String) {
        guarantee: Atomic
        onExecute {
            w = Db.get(Wallet, wallet_id) else reject(NOT_FOUND)
            ensure w.owner_id == caller.id else reject(FORBIDDEN)
            ensure w.balance <= 100000 else reject(LOW_BALANCE)
            w.balance += 10
            Db.save(w)
        }
    }

    workflow Upgrade(wallet_id: String, amount: Int, paid: Bool) {
        if paid {
            charge: invoke Charge(wallet_id: wallet_id, amount: amount)
                compensate Refund(wallet_id: wallet_id, amount: amount)
        } else {
            trial: invoke GrantFreeTrial(wallet_id: wallet_id)
        }
    }

    stitch CheckoutEvents {
        Submit(paid: Bool)
        Reset()
    }

    screen CheckoutScreen via CheckoutEvents {
        state wallet_id: String = "w1"
        state amount: Int = 50
        state busy: Bool = false
        state done: Bool = false
        state error: String = ""

        invariant not_both: !(busy && done)

        when !busy && !done {
            on Submit(paid) {
                busy = true
                send Upgrade(wallet_id: wallet_id, amount: amount, paid: paid)
            }
        }
        on Reset() {
            ensure !busy else reject("BUSY")
            done = false
            error = ""
        }
        on accept Upgrade() {
            busy = false
            done = true
            error = ""
        }
        on reject Upgrade(code) {
            busy = false
            error = code
        }
    }
}
"""


def test_workflow_if_and_screen_send_verify_and_typecheck(tmp_path: Path):
    res = compile_source(_APP)
    assert not res.halted, res.diagnostics
    assert res.verify.passed
    assert res.ui_ir["verification"]["status"] == "passed", res.ui_ir["verification"]
    ts = res.emissions["typescript"]
    assert "if (paid)" in ts
    assert "} else {" in ts

    spec = tmp_path / "checkout.lx"
    spec.write_text(_APP, encoding="utf-8")
    generated = _TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="wf-if-screen-", dir=generated) as work:
        out_dir = Path(work)
        built = build_project(spec, out_dir)
        assert not built.halted, built.diagnostics
        screen_ts = (out_dir / "screens" / "CheckoutScreen.ts").read_text(encoding="utf-8")
        assert "client.runUpgrade(" in screen_ts
        tsc_bin = _TSCHECK / "node_modules" / ".bin" / ("tsc.cmd" if os.name == "nt" else "tsc")
        cmd = [str(tsc_bin), "--noEmit", "-p", str(out_dir / "tsconfig.json")] if tsc_bin.exists() else [
            shutil.which("npx") or "npx.cmd", "tsc", "--noEmit", "-p", str(out_dir / "tsconfig.json")
        ]
        proc = subprocess.run(cmd, cwd=str(_TSCHECK), capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr


def test_workflow_if_requires_bool_condition():
    src = """
system BadCond {
    entity Item { id: String }
    store Db: Relational<Item>
    contract Noop() { onExecute { ensure 1 == 1 else reject("E") } }
    workflow W(x: Int) {
        if x {
            s1: invoke Noop()
        }
    }
}
"""
    with pytest.raises(ResolutionError):
        resolve_program(parse_source(src))
