"""Indented `if ... else:` must keep every statement of the `then` branch.

Regression: the desugarer in loom/pythonic.py overwrote the last emitted line with `} else {`,
assuming it was the `if` block's closer. It never is (header blocks close only below their own
indent), so the last `then` statement was deleted, or a nested block's closer was turned into
`} else {` (re-attaching the `else` to the inner `if`). The verifier and code generators then
saw a different program than the one written.
"""

from __future__ import annotations

from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source

HEAD = """system Bank:
  entity Acct:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
    invariant capped: balance <= 1000
  store Db: Relational<Acct>

  contract Withdraw(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 1000 else "BAD"
    a = Db.get(Acct, id) else "NF"
"""


def _if(src: str):
    body = parse_source(src).first_system().contracts[0].body
    return next(s for s in body if type(s).__name__ == "IfStatement")


def test_then_branch_keeps_its_last_statement():
    st = _if(HEAD + "    if a.balance >= amount:\n      a.balance = a.balance - amount\n    else:\n      a.balance = a.balance\n")
    assert [type(s).__name__ for s in st.then_body] == ["AssignmentStatement"]
    assert [type(s).__name__ for s in st.else_body] == ["AssignmentStatement"]


def test_else_attaches_to_the_outer_if_after_a_nested_block():
    src = HEAD + (
        "    if a.balance >= amount:\n"
        "      if amount > 10:\n"
        "        a.balance = a.balance - amount\n"
        "    else:\n"
        "      a.balance = a.balance\n"
    )
    outer = _if(src)
    assert [type(s).__name__ for s in outer.then_body] == ["IfStatement"]
    assert outer.then_body[0].else_body == []
    assert [type(s).__name__ for s in outer.else_body] == ["AssignmentStatement"]


def test_elif_chain_keeps_every_branch():
    src = HEAD + (
        "    if amount > 500:\n"
        "      a.balance = 0\n"
        "    elif amount > 100:\n"
        "      a.balance = 1\n"
        "    else:\n"
        "      a.balance = 2\n"
    )
    st = _if(src)
    assert [type(s).__name__ for s in st.then_body] == ["AssignmentStatement"]
    inner = st.else_body[0]
    assert [type(s).__name__ for s in inner.then_body] == ["AssignmentStatement"]
    assert [type(s).__name__ for s in inner.else_body] == ["AssignmentStatement"]


def test_dropped_statement_no_longer_hides_an_invariant_violation():
    # Unguarded decrement in the `then` branch can drive balance below zero.
    src = HEAD + "    if amount > 0:\n      a.balance = a.balance - amount\n    else:\n      a.balance = 0\n"
    res = compile_source(src, run_surfaces=False, use_cache=False)
    assert res.halted, "the decrement must be verified, not silently deleted"
    assert any(o.invariant == "nonneg" and o.status == "sat" for o in res.verify.obligations)
