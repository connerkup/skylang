"""Tests for Solidity-style typed error declarations and reusable contract/query guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.semantics.resolution import ResolutionError, resolve_program
from skylang.project import ProjectError, compile_project, load_project


_BASE_HEADER = """
system Ledger {
    error NOT_FOUND
    error INACTIVE = "ACCOUNT_INACTIVE"
    error INSUFFICIENT = "INSUFFICIENT_FUNDS"
    error FORBIDDEN = "ROLE_FORBIDDEN"

    principal User {
        id: UUID
        org_id: UUID
        role: Enum(Admin, Member)
    }

    entity Account {
        id: UUID
        org_id: UUID
        balance: Int
        status: Enum(Active, Frozen)

        invariant non_negative: balance >= 0
    }

    store Db: Relational<Account>

    policy tenant on Account: row.org_id == actor.org_id

    guard OnlyActive(id: UUID, actor: User) {
        a = Db.get(Account, id) else reject(NOT_FOUND)
        ensure a.status == Active else reject(INACTIVE)
        ensure a.org_id == actor.org_id else reject(FORBIDDEN)
    }

    guard PositiveAmount(amt: Int) uses NonZero(amt) {
        ensure amt > 0 else reject(INSUFFICIENT)
    }

    guard NonZero(n: Int) {
        ensure n != 0 else reject(INSUFFICIENT)
    }
"""


def test_typed_errors_and_guard_desugaring():
    src = (
        _BASE_HEADER
        + """
    contract Debit(account_id: UUID, amount: Int, actor: User) uses OnlyActive(account_id, actor), PositiveAmount(amount) {
        guarantee: Atomic
        onExecute {
            a = Db.get(Account, account_id) else reject(NOT_FOUND)
            ensure a.balance >= amount else reject(INSUFFICIENT)
            a.balance -= amount
            Db.save(a)
        }
    }
}
"""
    )
    res = compile_source(src)
    assert not res.halted, f"expected compile success, got diagnostics: {res.diagnostics}"
    assert res.verify.passed
    assert "ACCOUNT_INACTIVE" in res.emissions["typescript"]
    assert "INSUFFICIENT_FUNDS" in res.emissions["typescript"]
    assert "ROLE_FORBIDDEN" in res.emissions["typescript"]


def test_guard_with_duplicate_lookup_same_local_name():
    """Guard and contract both bind `a = Db.get(Account, account_id)` without colliding."""
    src = """
system DupLookup {
    error NOT_FOUND
    error FROZEN = "ACCT_FROZEN"
    error LOW = "LOW_BALANCE"

    entity Account {
        id: UUID
        balance: Int
        status: Enum(Active, Frozen)
        invariant non_neg: balance >= 0
    }

    store Db: Relational<Account>

    guard MustBeActive(account_id: UUID) {
        a = Db.get(Account, account_id) else reject(NOT_FOUND)
        ensure a.status == Active else reject(FROZEN)
    }

    contract Withdraw(account_id: UUID, amount: Int) uses MustBeActive(account_id) {
        guarantee: Atomic
        onExecute {
            ensure amount > 0 else reject(LOW)
            a = Db.get(Account, account_id) else reject(NOT_FOUND)
            ensure a.balance >= amount else reject(LOW)
            a.balance -= amount
            Db.save(a)
        }
    }
}
"""
    res = compile_source(src)
    assert not res.halted, f"expected compile success, got diagnostics: {res.diagnostics}"
    assert res.verify.passed


def test_guard_establishes_z3_proof_obligation():
    """Contract only passes Z3 when the reusable guard supplies the precondition."""
    def make_src(with_guard: bool) -> str:
        uses = " uses RequirePositive(amount)" if with_guard else ""
        return f"""
system GuardProof {{
    error BAD_AMOUNT = "AMOUNT_NOT_POSITIVE"
    error NOT_FOUND

    entity Account {{
        id: UUID
        balance: Int
        invariant non_negative: balance >= 0
    }}

    store Db: Relational<Account>

    guard RequirePositive(amount: Int) {{
        ensure amount > 0 && amount <= 1000000 else reject(BAD_AMOUNT)
    }}

    contract Deposit(account_id: UUID, amount: Int){uses} {{
        guarantee: Atomic
        onExecute {{
            a = Db.get(Account, account_id) else reject(NOT_FOUND)
            ensure a.balance <= 1000000 else reject(BAD_AMOUNT)
            a.balance += amount
            Db.save(a)
        }}
    }}
}}
"""

    with_guard = compile_source(make_src(True))
    assert not with_guard.halted, f"expected guard to prove non_negative: {with_guard.diagnostics}"
    assert with_guard.verify.passed

    without_guard = compile_source(make_src(False))
    assert without_guard.halted or not without_guard.verify.passed


def test_guard_on_query():
    src = """
system QueryGuard {
    error FORBIDDEN = "NO_ACCESS"

    principal User {
        id: UUID
        role: Enum(Admin, Member)
    }

    entity Item {
        id: UUID
        qty: Int
    }

    store Db: Relational<Item>

    policy item_read on read Item: true

    guard AdminOnly(actor: User) {
        ensure actor.role == Admin else reject(FORBIDDEN)
    }

    query TotalItems(actor: User) -> Int uses AdminOnly(actor) {
        n = Db.count(Item, row => row.qty > 0)
        return n
    }
}
"""
    res = compile_source(src)
    assert not res.halted, f"expected query guard success, got: {res.diagnostics}"
    assert "NO_ACCESS" in res.emissions["typescript"]


def test_undeclared_error_fails_lxr002():
    src = """
system BadErr {
    error REAL_ERR
    entity Item { id: UUID qty: Int }
    store Db: Relational<Item>
    contract Bump(id: UUID) {
        onExecute {
            ensure 1 == 1 else reject(TYPO_ERR)
        }
    }
}
"""
    res = compile_source(src)
    assert res.halted
    assert any(d.get("code") == "LXR002" for d in res.diagnostics), res.diagnostics


def test_cyclic_guards_fail_lxr005():
    src = """
system Cycle {
    error E
    guard A(x: Int) uses B(x) {
        ensure x > 0 else reject(E)
    }
    guard B(x: Int) uses A(x) {
        ensure x > 0 else reject(E)
    }
}
"""
    with pytest.raises(ResolutionError) as exc:
        resolve_program(parse_source(src))
    assert exc.value.code == "LXR005"


def test_guard_wrong_arity_and_unknown_named_arg_fail_lxr005():
    base = """
system BadCall {
    error E
    guard Check(x: Int, y: Int) {
        ensure x + y > 0 else reject(E)
    }
    contract C(a: Int) uses Check(%s) {
        onExecute {
            ensure a >= 0 else reject(E)
        }
    }
}
"""
    with pytest.raises(ResolutionError) as exc1:
        resolve_program(parse_source(base % "a"))
    assert exc1.value.code == "LXR005"

    with pytest.raises(ResolutionError) as exc2:
        resolve_program(parse_source(base % "x: a, bogus: a"))
    assert exc2.value.code == "LXR005"


def test_mutating_statements_in_guard_fail_lxr006():
    for bad_stmt in ("Db.save(a)", "a.balance = 0", "return a.balance"):
        src = f"""
system MutGuard {{
    error NOT_FOUND
    entity Account {{
        id: UUID
        balance: Int
    }}
    store Db: Relational<Account>
    guard Bad(id: UUID) {{
        a = Db.get(Account, id) else reject(NOT_FOUND)
        {bad_stmt}
    }}
}}
"""
        with pytest.raises(ResolutionError) as exc:
            resolve_program(parse_source(src))
        assert exc.value.code == "LXR006", f"expected LXR006 for {bad_stmt!r}, got {exc.value.code}"


def test_typed_errors_in_screen_and_seam():
    src = """
system UiErrors {
    error BUSY = "REQUEST_IN_FLIGHT"
    error NOT_FOUND

    entity Task {
        id: UUID
        done: Bool
    }
    store Db: Relational<Task>

    stitch TaskEvents {
        Toggle(id: UUID)
    }

    screen TaskScreen via TaskEvents {
        state loading: Bool = false
        on Toggle(id) {
            ensure !loading else reject(BUSY)
            loading = true
        }
    }
}
"""
    res = compile_source(src)
    assert not res.halted, f"expected screen typed error success: {res.diagnostics}"
    ensure_node = res.ui_ir["screens"][0]["handlers"][0]["body"][0]
    assert ensure_node["kind"] == "ensure"
    assert ensure_node["reject"] == "REQUEST_IN_FLIGHT"


def test_multifile_errors_and_guards_merge_and_dup_check(tmp_path: Path):
    (tmp_path / "errors.lx").write_text(
        """
system Multi {
    error NOT_FOUND
    error BAD_QTY = "QTY_POSITIVE"
}
""",
        encoding="utf-8",
    )
    (tmp_path / "guards.lx").write_text(
        """
system Multi {
    guard Positive(n: Int) {
        ensure n > 0 && n <= 1000 else reject(BAD_QTY)
    }
}
""",
        encoding="utf-8",
    )
    (tmp_path / "main.lx").write_text(
        """
import "errors.lx"
import "guards.lx"

system Multi {
    entity Box {
        id: UUID
        qty: Int
        invariant non_neg: qty >= 0
    }
    store Db: Relational<Box>

    contract Add(id: UUID, delta: Int) uses Positive(delta) {
        guarantee: Atomic
        onExecute {
            b = Db.get(Box, id) else reject(NOT_FOUND)
            ensure b.qty <= 1000 else reject(BAD_QTY)
            b.qty += delta
            Db.save(b)
        }
    }
}
""",
        encoding="utf-8",
    )
    res, _loaded = compile_project(tmp_path)
    assert not res.halted, f"expected multi-file compile success: {res.diagnostics}"
    assert res.verify.passed

    # Duplicate guard across modules fails with LXR001.
    (tmp_path / "dup.lx").write_text(
        """
system Multi {
    guard Positive(n: Int) {
        ensure n > 0 && n <= 1000 else reject(BAD_QTY)
    }
}
""",
        encoding="utf-8",
    )
    (tmp_path / "main.lx").write_text(
        'import "errors.lx"\nimport "guards.lx"\nimport "dup.lx"\nsystem Multi { entity Box { id: UUID } }\n',
        encoding="utf-8",
    )
    with pytest.raises(ProjectError) as exc:
        load_project(tmp_path)
    assert exc.value.code == "LXR001"
