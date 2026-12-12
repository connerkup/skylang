"""Tests for M2 Loom craftsman ergonomics across resolution, Z3, WorldDiff, and emitters."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source
from skylang.loom.semantics import ResolutionError
from skylang.loom.worlds import compare_contract_worlds, merge_contract_worlds


ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def _tsc_check(case: str, emissions: dict) -> None:
    if shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir():
        pytest.skip("tooling/tscheck dependencies are not installed")
    workdir = TSCHECK / "generated" / f"erg_{case}"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    (workdir / "infrastructure.ts").write_text(
        'export { db, eventQueue } from "../../infrastructure";\n',
        encoding="utf-8",
    )
    for name, body in emissions.items():
        if name in {"typescript", "dispatcher"}:
            (workdir / f"{name}.ts").write_text(body, encoding="utf-8")
    (workdir / "tsconfig.json").write_text(
        '{\n  "compilerOptions": {\n    "target": "ES2022",\n    "module": "commonjs",\n    "moduleResolution": "node",\n    "strict": true,\n    "noEmit": true,\n    "esModuleInterop": true,\n    "skipLibCheck": true,\n    "types": ["node"]\n  },\n  "include": ["*.ts"]\n}\n',
        encoding="utf-8",
    )
    npx_bin = shutil.which("npx") or "npx"
    proc = subprocess.run(
        [npx_bin, "tsc", "-p", "."],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_bool_and_if_else_branch_verification_and_tsc():
    good_source = """
    system AccountOps {
        entity Account {
            id: UUID
            balance: Int
            creditHold: Bool
            invariant NonNegativeBalance: balance >= 0
        }
        store Db: Relational<Account>
        contract Debit(requestId: UUID, accountId: UUID, amount: Int) {
            guarantee: Atomic, ExactlyOnce
            idempotency: requestId
            onExecute {
                acct = Db.get(Account, accountId) else reject("NOT_FOUND")
                ensure amount > 0 else reject("INVALID_AMOUNT")
                ensure amount <= 1000000 else reject("AMOUNT_TOO_LARGE")
                if !acct.creditHold {
                    ensure acct.balance >= amount else reject("INSUFFICIENT_FUNDS")
                    acct.balance -= amount
                } else {
                    ensure acct.balance >= amount + 100 else reject("CREDIT_HOLD_BUFFER")
                    acct.balance -= amount
                }
                Db.save(acct)
            }
        }
    }
    """
    good = compile_source(good_source, run_surfaces=False)
    assert not good.halted, good.diagnostics
    assert "credit_hold BOOLEAN NOT NULL" in good.emissions["sql"]
    assert "debitRouterExecute" in good.emissions["typescript"]
    _tsc_check("bool_if", good.emissions)

    # Dropping the guard inside the creditHold branch must fail closed in Z3.
    bad_source = good_source.replace(
        'ensure acct.balance >= amount + 100 else reject("CREDIT_HOLD_BUFFER")',
        'ensure amount > 0 else reject("NOOP")',
    )
    bad = compile_source(bad_source, run_surfaces=False)
    assert bad.halted
    assert any(d["code"] == "LXV001" for d in bad.diagnostics)
    assert any(o.status == "sat" for o in bad.verify.obligations)


def test_optional_null_safety_fail_closed_and_guarded_unwrap():
    base = """
    system Catalog {
        entity Variant {
            id: UUID
            sku: String
            deletedAt: Optional<Timestamp>
            note: Optional<String>
            invariant PresenceConsistent: deletedAt.isNone || deletedAt.isSome
        }
        store Db: Relational<Variant>
        contract ReadActive(requestId: UUID, variantId: UUID, fallbackTs: Timestamp) {
            guarantee: Atomic, ExactlyOnce
            idempotency: requestId
            onExecute {
                v = Db.get(Variant, variantId) else reject("MISSING")
                ensure v.deletedAt.isNone else reject("ALREADY_DELETED")
                v.deletedAt = some(Clock.now())
                let stamped: Timestamp = v.deletedAt.unwrap
                let eff: Timestamp = unwrapOr(v.deletedAt, fallbackTs)
                ensure stamped == Clock.now() && eff >= 0 else reject("CLOCK_DRIFT")
                Db.save(v)
            }
        }
    }
    """
    ok = compile_source(base, run_surfaces=False)
    assert not ok.halted, ok.diagnostics
    sql = ok.emissions["sql"]
    assert "deleted_at TIMESTAMPTZ," in sql
    assert "deleted_at TIMESTAMPTZ NOT NULL" not in sql
    assert "(deleted_at IS NULL) OR (deleted_at IS NOT NULL)" in sql
    _tsc_check("optional_ok", ok.emissions)

    # Guarded unwrap passes, unguarded unwrap fails closed!
    unguarded_source = """
    system OptFail {
        entity Item {
            id: UUID
            deletedAt: Optional<Timestamp>
        }
        store Db: Relational<Item>
        contract UnsafeUnwrap(requestId: UUID, itemId: UUID) {
            guarantee: Atomic, ExactlyOnce
            idempotency: requestId
            onExecute {
                it = Db.get(Item, itemId) else reject("MISSING")
                let ts: Timestamp = it.deletedAt.unwrap
                ensure ts >= 0 else reject("BAD")
            }
        }
    }
    """
    fail = compile_source(unguarded_source, run_surfaces=False)
    assert fail.halted
    assert any(
        o.invariant == "optional_unwrap" and o.status == "sat"
        for o in fail.verify.obligations
    )

    # Guarding inside `if it.deletedAt.isSome` discharges the unwrap obligation!
    guarded_source = """
    system OptPass {
        entity Item {
            id: UUID
            deletedAt: Optional<Timestamp>
        }
        store Db: Relational<Item>
        contract SafeUnwrap(requestId: UUID, itemId: UUID) {
            guarantee: Atomic, ExactlyOnce
            idempotency: requestId
            onExecute {
                it = Db.get(Item, itemId) else reject("MISSING")
                if it.deletedAt.isSome {
                    let ts: Timestamp = it.deletedAt.unwrap
                    ensure ts >= 0 else reject("BAD")
                }
            }
        }
    }
    """
    passed = compile_source(guarded_source, run_surfaces=False)
    assert not passed.halted, passed.diagnostics


def test_bounded_list_record_fold_proof_and_bounds_cap():
    good_order = """
    system Checkout {
        record OrderLine {
            sku: String
            qty: Quantity
            unitPrice: Currency(USD)
        }
        entity Order {
            id: UUID
            lines: List<OrderLine, 10>
            total: Currency(USD)
            createdAt: Timestamp
            invariant NonNegTotal: total >= 0.00
        }
        store Db: Relational<Order>
        stream Events: EventQueue<Order>
        contract PlaceOrder(orderId: UUID, idempotencyKey: UUID, lines: List<OrderLine, 10>) {
            guarantee: Atomic, ExactlyOnce
            idempotency: idempotencyKey
            onExecute {
                let acc: Currency(USD) = 0
                for line in lines {
                    ensure line.qty > 0 && line.qty <= 100 else reject("BAD_QTY")
                    ensure line.unitPrice >= 0.00 && line.unitPrice <= 10000.00 else reject("BAD_PRICE")
                    set acc += line.unitPrice * line.qty
                }
                let now: Timestamp = Clock.now()
                ord = Order(id: orderId, lines: lines, total: acc, createdAt: now)
                Db.save(ord)
                Events.emit(ord)
            }
        }
    }
    """
    res = compile_source(good_order, run_surfaces=False)
    assert not res.halted, res.diagnostics
    assert "lines JSONB NOT NULL" in res.emissions["sql"]
    assert "jsonb_array_length(lines) <= 10" in res.emissions["sql"]
    openapi = json.loads(res.emissions["openapi"])
    assert "OrderLine" in openapi["components"]["schemas"]
    assert openapi["paths"]["/placeorder"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]["properties"]["lines"]["maxItems"] == 10
    _tsc_check("bounded_list", res.emissions)

    # Removing upper bounds inside the loop allows Z3 to find fixed-point overflow!
    unbounded_loop = good_order.replace(
        'ensure line.unitPrice >= 0.00 && line.unitPrice <= 10000.00 else reject("BAD_PRICE")',
        'ensure line.unitPrice >= 0.00 else reject("BAD_PRICE")',
    )
    overflowed = compile_source(unbounded_loop, run_surfaces=False)
    assert overflowed.halted
    assert any(
        o.invariant == "overflow" and o.status == "sat"
        for o in overflowed.verify.obligations
    )

    # Bound > 32 must be rejected at resolution.
    over_cap = good_order.replace("List<OrderLine, 10>", "List<OrderLine, 64>")
    halted_cap = compile_source(over_cap, run_surfaces=False)
    assert halted_cap.halted
    assert any(d["code"] == "LXR004" for d in halted_cap.diagnostics)


def test_worlddiff_on_optional_and_branched_contracts():
    src_a = """
    system S {
        entity E {
            id: UUID
            tag: Optional<Int>
            qty: Int
            invariant NonNeg: qty >= 0
        }
        store Db: Relational<E>
        contract Update(requestId: UUID, eid: UUID, flag: Bool, delta: Int) {
            guarantee: Atomic, ExactlyOnce
            idempotency: requestId
            onExecute {
                e = Db.get(E, eid) else reject("MISSING")
                ensure delta >= 0 else reject("NEG")
                if flag {
                    e.qty += delta
                    e.tag = none
                } else {
                    e.tag = some(delta)
                    e.qty += delta
                }
                Db.save(e)
            }
        }
    }
    """
    src_b = """
    system S {
        entity E {
            id: UUID
            tag: Optional<Int>
            qty: Int
            invariant NonNeg: qty >= 0
        }
        store Db: Relational<E>
        contract Update(requestId: UUID, eid: UUID, flag: Bool, delta: Int) {
            guarantee: Atomic, ExactlyOnce
            idempotency: requestId
            onExecute {
                e = Db.get(E, eid) else reject("MISSING")
                ensure delta >= 0 else reject("NEG")
                e.qty += delta
                if !flag {
                    e.tag = some(delta)
                } else {
                    e.tag = none
                }
                Db.save(e)
            }
        }
    }
    """
    diff = compare_contract_worlds(
        parse_source(src_a), parse_source(src_b), system="S", contract="Update"
    )
    assert diff.adjudicable
    assert diff.relation.value == "equivalent"

    # Disjoint postconditions -> three-way merge detects EXCLUSIVE.
    src_theirs = src_a.replace("e.qty += delta", "e.qty = e.qty + delta + 1")
    merge = merge_contract_worlds(
        parse_source(src_a),
        parse_source(src_b),
        parse_source(src_theirs),
        system="S",
        contract="Update",
    )
    assert merge.verdict.value == "exclusive"
