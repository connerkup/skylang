"""The mechanistic numeric tower and the proof-transfer guarantee.

These tests exist because a proof over idealised arithmetic is worse than no
proof. Each one pins a place where the solver's model and an emission target's
model could drift apart, and asserts that the compiler fails closed instead.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
import z3

from skylang.loom.compile import compile_source
from skylang.loom.ir.transition import TransitionLoweringError, lower_program
from skylang.loom.parser import parse_source
from skylang.loom.semantics.numeric import (
    CURRENCY_MAX_MINOR,
    INT_MAX,
    INT_MIN,
    NumericDomainError,
    arithmetic_result,
    bounds,
    from_minor_units,
    to_minor_units,
)
from skylang.loom.verify.smt import SOLVER_TIMEOUT_MS, verify_program
from skylang.loom.verify.symbolic import range_premises, symbol_for


def _system(entity_fields: str, invariants: str, body: str, params: str = "qty: Int") -> str:
    return f"""
system Tower {{
  entity Item {{
    id: UUID
{entity_fields}
{invariants}
  }}
  store Db: Relational<Item>
  contract Act(requestId: UUID, itemId: UUID, {params}) {{
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {{
      item = Db.get(Item, itemId) else reject("MISSING")
{body}
      Db.save(item)
    }}
  }}
}}
"""


STOCK_FIELDS = "    stock: Int"
STOCK_INVARIANTS = "    invariant NonNegativeStock: stock >= 0"
MONEY_FIELDS = "    stock: Int\n    price: Currency(USD)"
MONEY_INVARIANTS = (
    "    invariant NonNegativeStock: stock >= 0\n"
    "    invariant ValidPrice: price >= 0.00"
)


def _obligations(source: str, kind: str) -> list:
    result = compile_source(source, run_surfaces=False)
    return [
        obligation
        for obligation in result.verify.obligations
        if obligation.invariant == kind
    ]


# --------------------------------------------------------------- representation


def test_currency_is_exact_minor_units_not_a_rational():
    assert to_minor_units(Decimal("19.99")) == 1999
    assert to_minor_units(Decimal("0.10")) == 10
    assert to_minor_units(Decimal("-3.05")) == -305
    assert from_minor_units(1999) == Decimal("19.99")
    # The exact case that float64 gets wrong: 0.10 * 3.
    assert to_minor_units(Decimal("0.10")) * 3 == to_minor_units(Decimal("0.30"))
    assert 0.10 * 3 != 0.30


def test_currency_literal_finer_than_minor_units_is_rejected():
    with pytest.raises(NumericDomainError):
        to_minor_units(Decimal("1.005"))
    with pytest.raises(NumericDomainError):
        to_minor_units(Decimal("1e13"))


def test_int_bound_is_the_intersection_of_every_target():
    assert bounds("Int") == (INT_MIN, INT_MAX)
    # int4 exactly, so Postgres INT enforces precisely what the proof assumes.
    assert INT_MAX == 2**31 - 1
    # And it fits float64's exactly representable integers, so TypeScript
    # loses nothing. int8 would not.
    assert INT_MAX < 2**53


def test_quantity_is_safe_integer_exact_count():
    from skylang.loom.semantics.numeric import QUANTITY_MAX, QUANTITY_MIN

    assert bounds("Quantity") == (QUANTITY_MIN, QUANTITY_MAX)
    assert QUANTITY_MAX == 2**53 - 1
    assert QUANTITY_MAX > INT_MAX
    symbol = symbol_for("stocked", "Quantity")
    assert z3.is_int(symbol)
    premises = range_premises(symbol, "Quantity")
    solver = z3.Solver()
    solver.add(*premises, symbol > QUANTITY_MAX)
    assert solver.check() == z3.unsat


def test_quantity_mixes_with_int_and_scales_currency():
    assert arithmetic_result("+", "Quantity", "Int") == "Quantity"
    assert arithmetic_result("*", "Currency", "Quantity") == "Currency"
    assert arithmetic_result("*", "Quantity", "Currency") == "Currency"


def test_proof_model_carries_money_as_a_bounded_integer():
    symbol = symbol_for("price", "Currency")
    assert z3.is_int(symbol), "money must not be encoded as a rational or a float"
    premises = range_premises(symbol, "Currency")
    assert len(premises) == 2
    solver = z3.Solver()
    solver.add(*premises, symbol > CURRENCY_MAX_MINOR)
    assert solver.check() == z3.unsat


def test_solver_runs_under_a_timeout():
    assert SOLVER_TIMEOUT_MS > 0


# ------------------------------------------------------------------ dimensions


@pytest.mark.parametrize(
    ("op", "left", "right"),
    [
        ("*", "Currency", "Currency"),
        ("/", "Currency", "Int"),
        ("/", "Currency", "Currency"),
        ("+", "Currency", "Int"),
        ("-", "Int", "Currency"),
    ],
)
def test_scale_crossing_arithmetic_is_rejected(op: str, left: str, right: str):
    with pytest.raises(NumericDomainError):
        arithmetic_result(op, left, right)


def test_scaling_money_by_a_count_is_admitted():
    assert arithmetic_result("*", "Currency", "Int") == "Currency"
    assert arithmetic_result("*", "Int", "Currency") == "Currency"
    assert arithmetic_result("+", "Currency", "Currency") == "Currency"
    assert arithmetic_result("/", "Int", "Int") == "Int"


def test_integer_literal_in_a_currency_field_is_rejected_unless_zero():
    ok = _system(
        MONEY_FIELDS,
        MONEY_INVARIANTS,
        '      ensure item.price >= 0.00 else reject("BAD")\n'
        "      item.price = 0",
    )
    assert not compile_source(ok, run_surfaces=False).halted

    ambiguous = _system(
        MONEY_FIELDS,
        MONEY_INVARIANTS,
        "      item.price = 5",
    )
    with pytest.raises(TransitionLoweringError, match="Currency"):
        lower_program(parse_source(ambiguous))


def test_cross_scale_comparison_is_rejected():
    source = _system(
        MONEY_FIELDS,
        MONEY_INVARIANTS,
        '      ensure item.price > qty else reject("BAD")\n'
        "      item.stock -= 0",
    )
    with pytest.raises(TransitionLoweringError, match="explicit minor units"):
        lower_program(parse_source(source))


# ------------------------------------------------------------------- overflow


def test_unguarded_subtraction_fails_the_overflow_obligation():
    """`stock - qty` overflows int4 when qty is negative, so it must not pass."""
    source = _system(
        STOCK_FIELDS,
        STOCK_INVARIANTS,
        '      ensure item.stock >= qty else reject("FULL")\n'
        "      item.stock -= qty",
    )
    result = compile_source(source, run_surfaces=False)
    assert result.halted
    overflow = [o for o in result.verify.obligations if o.invariant == "overflow"]
    assert overflow and any(o.status == "sat" for o in overflow)


def test_bounding_the_quantity_discharges_the_overflow_obligation():
    source = _system(
        STOCK_FIELDS,
        STOCK_INVARIANTS,
        '      ensure qty > 0 else reject("BAD")\n'
        '      ensure item.stock >= qty else reject("FULL")\n'
        "      item.stock -= qty",
    )
    result = compile_source(source, run_surfaces=False)
    assert not result.halted, result.diagnostics
    overflow = [o for o in result.verify.obligations if o.invariant == "overflow"]
    assert overflow and all(o.status == "unsat" for o in overflow)


def test_unbounded_money_multiplication_overflows_the_currency_domain():
    """The bug the reference example had hidden until the tower was bounded."""
    source = _system(
        MONEY_FIELDS,
        MONEY_INVARIANTS,
        '      ensure qty > 0 else reject("BAD")\n'
        "      item.price = item.price * qty",
    )
    result = compile_source(source, run_surfaces=False)
    assert result.halted
    overflow = [o for o in result.verify.obligations if o.invariant == "overflow"]
    assert any(o.status == "sat" for o in overflow)
    assert any("Currency" in o.formula for o in overflow)


def test_addition_needs_a_ceiling_on_both_sides():
    unbounded = _system(
        STOCK_FIELDS,
        STOCK_INVARIANTS,
        '      ensure qty > 0 else reject("BAD")\n'
        "      item.stock += qty",
    )
    assert compile_source(unbounded, run_surfaces=False).halted

    bounded = _system(
        STOCK_FIELDS,
        STOCK_INVARIANTS + "\n    invariant StockCeiling: stock <= 1000000",
        '      ensure qty > 0 else reject("BAD")\n'
        '      ensure qty <= 1000000 else reject("TOO_BIG")\n'
        '      ensure item.stock + qty <= 1000000 else reject("CEILING")\n'
        "      item.stock += qty",
    )
    result = compile_source(bounded, run_surfaces=False)
    assert not result.halted, result.diagnostics


# ------------------------------------------------------------------- division


def test_division_without_a_positive_divisor_fails_closed():
    source = _system(
        STOCK_FIELDS,
        STOCK_INVARIANTS,
        "      item.stock = item.stock / qty",
    )
    result = compile_source(source, run_surfaces=False)
    assert result.halted
    failures = [
        o
        for o in result.verify.obligations
        if o.invariant in {"division_by_zero", "division_sign"}
    ]
    assert failures and any(o.status == "sat" for o in failures)


def test_guarded_division_transfers_and_emits_truncation():
    source = _system(
        STOCK_FIELDS,
        STOCK_INVARIANTS,
        '      ensure qty > 0 else reject("BAD")\n'
        "      item.stock = item.stock / qty",
    )
    result = compile_source(source, run_surfaces=False)
    assert not result.halted, result.diagnostics
    guards = [
        o
        for o in result.verify.obligations
        if o.invariant in {"division_by_zero", "division_sign"}
    ]
    assert guards and all(o.status == "unsat" for o in guards)
    # Postgres truncates toward zero; bare JS division would yield a float.
    assert "Math.trunc" in result.emissions["typescript"]


# ---------------------------------------------------------- emission transfer


def test_emitted_typescript_never_multiplies_money_as_a_float():
    source = _system(
        MONEY_FIELDS + "\n    total: Currency(USD)",
        MONEY_INVARIANTS
        + "\n    invariant PriceCeiling: price <= 1000.00"
        + "\n    invariant NonNegativeTotal: total >= 0",
        '      ensure qty > 0 else reject("BAD")\n'
        '      ensure qty <= 100 else reject("TOO_BIG")\n'
        "      item.total = item.price * qty",
    )
    result = compile_source(source, run_surfaces=False)
    assert not result.halted, result.diagnostics
    router = result.emissions["typescript"]
    # Money is read into minor units before any arithmetic touches it.
    assert 'readMoney(item, ["price", "total"])' in router
    assert router.index('readMoney(item, ["price", "total"])') < router.index(
        "item.price * qty"
    )
    # And converted back to an exact decimal string on the way out.
    assert 'writeMoney({ total: item.total }, ["total"])' in router
    assert "parseFloat" not in router
    assert "toFixed" not in router


def test_sql_column_types_enforce_the_proof_bounds():
    """The DDL needs no extra CHECKs because the column types are the bounds."""
    source = _system(
        MONEY_FIELDS,
        MONEY_INVARIANTS,
        '      ensure qty > 0 else reject("BAD")\n'
        "      item.stock -= 0",
    )
    schema = compile_source(source, run_surfaces=False).emissions["sql"]
    assert "stock INT NOT NULL" in schema
    assert "price NUMERIC(12,2) NOT NULL" in schema


def test_verify_report_separates_arithmetic_from_invariant_obligations():
    source = _system(
        STOCK_FIELDS,
        STOCK_INVARIANTS,
        '      ensure qty > 0 else reject("BAD")\n'
        '      ensure item.stock >= qty else reject("FULL")\n'
        "      item.stock -= qty",
    )
    report = verify_program(parse_source(source))
    assert report.passed
    entities = {obligation.entity for obligation in report.obligations}
    assert "arithmetic" in entities and "Item" in entities
