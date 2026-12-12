"""v1.3-0: E3 constructive kernel must not crash on `==` invariant goals.

Before the fix, `_check_predicate` looked up `_GOAL_RANGE["!="]` (absent) whenever an
`==` goal was not proved, so `skylang check examples/grid_control_tower/main.lx --no-z3`
aborted with `KeyError: '!='`.
"""

from __future__ import annotations

from skylang.kernel_e3.certificate import TIER_REQUIRES_Z3
from skylang.kernel_e3.constructive import AbstractEnv, Interval, _check_predicate
from skylang.loom.ast import nodes as ast
from skylang.loom.compile import compile_source

EQ_SRC = """
system Depot {
  entity Lot {
    id: UUID
    onHand: Int
    available: Int
    invariant conservation: onHand == available
  }
  store Db: Relational<Lot>

  contract receive(l_id: UUID, qty: Int) {
    guarantee: Atomic
    onExecute {
      ensure qty >= 1 && qty <= 100 else reject("QTY")
      l = Db.get(Lot, l_id) else reject("NF")
      l.onHand = l.onHand + qty
      Db.save(l)
    }
  }
}
"""

EQ_GOAL = ast.BinaryExpr(ast.NameExpr("a"), "==", ast.NameExpr("b"))


def _env(a: Interval, b: Interval) -> AbstractEnv:
    env = AbstractEnv()
    env.tighten("x.a", a)
    env.tighten("x.b", b)
    return env


def test_no_z3_equality_goal_defers_to_z3_instead_of_crashing():
    res = compile_source(EQ_SRC, run_surfaces=False, use_cache=False, no_z3=True)
    ob = next(o for o in res.verify.obligations if o.invariant == "conservation")
    # The interval domain cannot see the relational pre-state fact onHand == available,
    # so the honest outcome is "needs Z3", reported fail-closed (not proved, not crashed).
    assert ob.status == "needs_z3"
    assert ob.proof_tier == TIER_REQUIRES_Z3
    assert res.halted is True


def test_equality_goal_proved_refuted_and_unknown():
    proved, witness = _check_predicate(EQ_GOAL, _env(Interval(3, 3), Interval(3, 3)), binding="x")
    assert proved is True and witness["goal"] == {"lo": 0, "hi": 0}

    assert _check_predicate(EQ_GOAL, _env(Interval(5, 9), Interval(1, 4)), binding="x") == (False, None)
    assert _check_predicate(EQ_GOAL, _env(Interval(1, 4), Interval(5, 9)), binding="x") == (False, None)
    assert _check_predicate(EQ_GOAL, _env(Interval(1, 5), Interval(3, 9)), binding="x") == (None, None)
