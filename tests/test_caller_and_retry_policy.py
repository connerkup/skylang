"""Tests for default principal (implicit caller), workflow retry_policy, and full ergonomics stack."""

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


_ERGONOMIC_SAAS = """
system TeamVault {
    default principal Member

    error NOT_FOUND
    error FORBIDDEN = "ROLE_FORBIDDEN"
    error BAD_AMOUNT = "INVALID_AMOUNT"
    error LOW_BALANCE = "INSUFFICIENT_BALANCE"

    principal Member {
        id: String
        org_id: String
        role: Enum(Admin, Viewer)
    }

    entity Vault {
        id: String
        org_id: String
        balance: Int

        invariant non_neg: balance >= 0
    }

    store Db: Relational<Vault>

    policy vault_tenant on Vault: row.org_id == actor.org_id

    guard OnlyAdmin() {
        ensure caller.role == Admin else reject(FORBIDDEN)
    }

    guard PositiveBounded(amount: Int) {
        ensure amount > 0 && amount <= 10000 else reject(BAD_AMOUNT)
    }

    retry_policy external_api {
        retries 3
        timeout 5000
    }

    contract HealthCheck() {
        onExecute {
            ensure 1 == 1 else reject(NOT_FOUND)
        }
    }

    contract Deposit(vault_id: String, amount: Int) uses OnlyAdmin(), PositiveBounded(amount) {
        guarantee: Atomic
        onExecute {
            v = Db.get(Vault, vault_id) else reject(NOT_FOUND)
            ensure v.org_id == caller.org_id else reject(FORBIDDEN)
            ensure v.balance <= 100000 else reject(BAD_AMOUNT)
            v.balance += amount
            Db.save(v)
        }
    }

    contract Withdraw(vault_id: String, amount: Int) uses OnlyAdmin(), PositiveBounded(amount) {
        guarantee: Atomic
        onExecute {
            v = Db.get(Vault, vault_id) else reject(NOT_FOUND)
            ensure v.org_id == caller.org_id else reject(FORBIDDEN)
            ensure v.balance >= amount else reject(LOW_BALANCE)
            v.balance -= amount
            Db.save(v)
        }
    }

    query VaultCount() -> Int {
        n = Db.count(Vault, row => row.org_id == caller.org_id)
        return n
    }

    workflow Rebalance(vault_id: String, amount: Int) {
        debit: invoke Withdraw(vault_id: vault_id, amount: amount)
            compensate Deposit(vault_id: vault_id, amount: amount)
    }

    stitch VaultEvents {
        SetAmount(n: Int)
        Submit()
        Reset()
    }

    screen VaultScreen via VaultEvents {
        state mode: Enum(Editing, Done) = Editing
        state vault_id: String = "v1"
        state amount: Int = 100
        state busy: Bool = false
        state error: String = ""

        invariant valid_amount: amount >= 1 && amount <= 10000
        invariant idle_done: !(mode == Done && busy)

        when mode == Editing && !busy {
            on SetAmount(n) {
                ensure n >= 1 && n <= 10000 else reject(BAD_AMOUNT)
                amount = n
            }
            on Submit() {
                busy = true
                send Withdraw(vault_id: vault_id, amount: amount)
            }
        }

        on Reset() {
            ensure !busy else reject("BUSY")
            mode = Editing
            error = ""
        }

        on accept Withdraw() {
            busy = false
            mode = Done
            error = ""
        }

        on reject Withdraw.NOT_FOUND {
            busy = false
            error = "Vault not found"
        }
        on reject Withdraw.FORBIDDEN {
            busy = false
            error = "Admin access required"
        }
        on reject Withdraw.BAD_AMOUNT {
            busy = false
            error = "Amount must be between 1 and 10000"
        }
        on reject Withdraw.LOW_BALANCE {
            busy = false
            error = "Insufficient balance"
        }
    }
}
"""


def test_default_caller_guard_workflow_query_and_screen_verify():
    res = compile_source(_ERGONOMIC_SAAS)
    assert not res.halted, f"expected full stack verified, got: {res.diagnostics}"
    assert res.verify.passed
    assert res.ui_ir["verification"]["status"] == "passed"
    # Public contract stays unauthenticated (no caller param injected).
    assert "HealthCheck" in res.emissions["typescript"]
    resolved_health = res.resolved.systems["TeamVault"].contracts["HealthCheck"].contract
    assert [p.name for p in resolved_health.params] == []
    # Contracts & workflow that touch caller (directly or via zero-arg guard) got caller: Member.
    resolved_withdraw = res.resolved.systems["TeamVault"].contracts["Withdraw"].contract
    assert ("caller", "Member") in [(p.name, p.type_name) for p in resolved_withdraw.params]
    wf = res.resolved.program.systems[0].workflows[0]
    assert ("caller", "Member") in [(p.name, p.type_name) for p in wf.params]
    step = wf.steps[0]
    assert "caller" in step.args
    assert "caller" in step.compensate_args


def test_retry_policy_expansion_and_step_override(tmp_path: Path):
    fab = tmp_path / "fabrics"
    fab.mkdir()
    (fab / "pay.ts").write_text("export function charge(amount: number): number { return amount; }\n", encoding="utf-8")
    src = """
system Retries {
    retry_policy standard {
        retries 3
        timeout 4000
    }

    fabric Pay(typescript) from "fabrics/pay.ts" {
        effect fn charge(amount: Int) -> Int
    }

    workflow RunCharge(a: Int, b: Int) {
        s1: call Pay.charge(amount: a) -> r1 policy standard
        s2: call Pay.charge(amount: b) -> r2 policy standard retries 5 timeout 9000
    }
}
"""
    resolved = resolve_program(parse_source(src), source_dir=tmp_path)
    steps = resolved.program.systems[0].workflows[0].steps
    assert steps[0].retries == 3
    assert steps[0].timeout_ms == 4000
    assert steps[0].policy is None
    # Step-level retries/timeout override policy defaults.
    assert steps[1].retries == 5
    assert steps[1].timeout_ms == 9000
    assert steps[1].policy is None


def test_undeclared_default_principal_fails_lxr002():
    src = """
system BadPrincipal {
    default principal Ghost
    entity Item { id: String }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXR002"


def test_mixing_implicit_caller_and_explicit_principal_fails_lxr007():
    src = """
system MixPrincipal {
    default principal User
    error FORBIDDEN
    principal User { id: String role: Enum(Admin, Member) }
    contract Bad(actor: User) {
        onExecute {
            ensure caller.role == Admin else reject(FORBIDDEN)
        }
    }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXR007"


def test_unknown_and_duplicate_retry_policy():
    dup = """
system DupPolicy {
    retry_policy p { retries 1 }
    retry_policy p { retries 2 }
}
"""
    with pytest.raises(ResolutionError) as exc1:
        resolve_program(parse_source(dup))
    assert exc1.value.code == "LXR001"

    missing = """
system MissingPolicy {
    fabric Pay(TypeScript) from "fabrics/pay.ts" {
        effect fn charge(amount: Int) -> Int
    }
    workflow W(a: Int) {
        s1: call Pay.charge(amount: a) -> r1 policy nope
    }
}
"""
    with pytest.raises(ResolutionError) as exc2:
        resolve_program(parse_source(missing))
    assert exc2.value.code == "LXR002"


def test_ergonomic_saas_builds_and_typechecks(tmp_path: Path):
    spec = tmp_path / "vault.lx"
    spec.write_text(_ERGONOMIC_SAAS, encoding="utf-8")
    generated = _TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="caller-ergonomics-", dir=generated) as work:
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
