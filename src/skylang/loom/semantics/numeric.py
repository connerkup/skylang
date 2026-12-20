"""Mechanistic numeric tower shared by the proof model and every emission target.

A Language X proof only means something about emitted code if the target's
arithmetic refines the arithmetic the solver reasoned about. That forces the
proof model to be mechanistic rather than idealised: ``Int`` is a bounded
machine integer and ``Currency`` is an exact count of minor units, because
those are the semantics Postgres and TypeScript can both realise exactly.

``Quantity`` is the scale-0 sibling of ``Currency``: an exact dimensionless
count whose domain is ``Number.MAX_SAFE_INTEGER`` (the largest integer that
transfers through TypeScript ``number`` without string bigint densify). SQL
emits ``NUMERIC(16,0)``; TS reads/writes decimal strings at the DB boundary
the same way money does. Medusa-style ``bigNumber`` stock counts land here.

Reasoning over unbounded integers or exact rationals would be more elegant and
strictly unsound here: Z3 will happily discharge ``stock >= 0`` for
``stock = 2**31``, which Postgres rejects, and ``0.10 * 3 == 0.30``, which
float64 denies.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional, Tuple

# int4 is the widest integer that transfers to every current target: it is
# exactly Postgres INT, and 2**31 sits well inside float64's exactly
# representable integer range, so TypeScript loses nothing.
INT_MIN = -(2**31)
INT_MAX = 2**31 - 1

# Quantity: exact count, JS safe-integer domain (intersection that keeps the
# in-memory TS representation a number; DB boundary is still a decimal string).
QUANTITY_MAX = 2**53 - 1
QUANTITY_MIN = -(2**53 - 1)

# Currency is NUMERIC(12,2): ten integral digits and two fractional digits,
# carried through the proof model and the runtime as an exact count of minor
# units so that no step ever needs binary floating point.
CURRENCY_SCALE = 2
MINOR_UNITS_PER_UNIT = 10**CURRENCY_SCALE
CURRENCY_MAX_MINOR = 10 ** (12 - CURRENCY_SCALE) * MINOR_UNITS_PER_UNIT - 1
CURRENCY_MIN_MINOR = -CURRENCY_MAX_MINOR

# Timestamp: epoch milliseconds (0 .. 9999-12-31T23:59:59.999Z),
# exact across PostgreSQL TIMESTAMPTZ, JS bigint / epoch ms, and Z3 Int.
TIMESTAMP_MIN = 0
TIMESTAMP_MAX = 253_402_300_799_999

NUMERIC_TYPES = frozenset({"Int", "Quantity", "Currency"})
# Dimensionless counts — may mix under widen-to-Quantity rules.
COUNT_TYPES = frozenset({"Int", "Quantity"})


class NumericDomainError(ValueError):
    """Value or operation has no exact representation in the numeric tower."""


def bounds(type_name: str) -> Optional[Tuple[int, int]]:
    """Inclusive representable range, or ``None`` for non-numeric types."""
    if type_name == "Int":
        return INT_MIN, INT_MAX
    if type_name == "Quantity":
        return QUANTITY_MIN, QUANTITY_MAX
    if type_name == "Currency":
        return CURRENCY_MIN_MINOR, CURRENCY_MAX_MINOR
    if type_name == "Timestamp":
        return TIMESTAMP_MIN, TIMESTAMP_MAX
    return None


def to_minor_units(value: Decimal) -> int:
    """Convert a decimal currency literal into an exact count of minor units."""
    scaled = value.scaleb(CURRENCY_SCALE)
    if scaled != scaled.to_integral_value():
        raise NumericDomainError(
            f"currency literal {value} needs more than {CURRENCY_SCALE} decimal "
            "places, which NUMERIC(12,2) cannot hold exactly"
        )
    minor = int(scaled)
    if not CURRENCY_MIN_MINOR <= minor <= CURRENCY_MAX_MINOR:
        raise NumericDomainError(
            f"currency literal {value} is outside NUMERIC(12,2)"
        )
    return minor


def from_minor_units(minor: int) -> Decimal:
    """Render minor units back as a decimal amount for display and DDL."""
    return (Decimal(minor) / MINOR_UNITS_PER_UNIT).quantize(
        Decimal(1).scaleb(-CURRENCY_SCALE)
    )


def arithmetic_result(op: str, left: str, right: str) -> str:
    """Dimensional result type for arithmetic over the numeric tower.

    ``Int`` / ``Quantity`` are dimensionless counts (Quantity is the wider
    domain). ``Currency`` carries a scale, so scaling money by a count is exact
    whereas ``Currency * Currency`` is not money at all and dividing money
    cannot be done without choosing a rounding mode.
    """
    operands = {left, right}
    if not operands <= NUMERIC_TYPES:
        raise NumericDomainError(
            f"operator {op} requires numeric operands, got {left} and {right}"
        )
    if op in {"+", "-"}:
        if left == right:
            return left
        if operands <= COUNT_TYPES:
            return "Quantity"
        raise NumericDomainError(
            f"cannot apply {op} to {left} and {right}: counts are dimensionless and "
            "Currency carries a scale, so the result has no single meaning"
        )
    if op == "*":
        if operands <= COUNT_TYPES:
            return "Quantity" if "Quantity" in operands else "Int"
        if operands == {"Currency", "Int"} or operands == {"Currency", "Quantity"}:
            return "Currency"
        raise NumericDomainError(
            "Currency * Currency is not a Currency; multiply money by a count"
        )
    if op in {"/", "%"}:
        if left in COUNT_TYPES and right in COUNT_TYPES:
            return "Quantity" if "Quantity" in operands else "Int"
        verb = "divide" if op == "/" else "take modulo of"
        raise NumericDomainError(
            f"cannot {verb} {left} by {right}: dividing Currency requires an "
            "explicit rounding mode, which Language X does not yet express"
        )
    raise NumericDomainError(f"unsupported arithmetic operator {op!r}")


def comparison_operands(left: str, right: str) -> None:
    """Reject comparisons that silently cross a scale boundary."""
    if not {left, right} <= NUMERIC_TYPES:
        raise NumericDomainError(
            f"cannot order {left} against {right}: both sides must be numeric"
        )
    if left == right:
        return
    if {left, right} <= COUNT_TYPES:
        return
    raise NumericDomainError(
        f"cannot compare {left} against {right}: write the amount with "
        "explicit minor units so the scale is unambiguous"
    )
