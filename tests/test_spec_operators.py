"""Tests for Wave 2: ==>, if-then-else expr, unary -, % modulo, abs/min/max, and def inlining."""

from __future__ import annotations

from skylang.loom.compile import compile_source
from skylang.loom.emitters.sql import emit_sql
from skylang.loom.parser import parse_source
from skylang.loom.worlds.enumerate import enumerate_system_worlds

SPEC = """system SpecOps {
  def clampScore(x: Int) -> Int {
    min(max(x, 0), 100)
  }

  refine Bounded: Int where self >= -10 && self <= 10

  entity Bucket {
    id: UUID
    value: Int
    denom: Int
    bucketIdx: Int
    invariant ValidRange: value >= 0 && value <= 1000
    invariant ValidDenom: denom >= 0 && denom <= 100
    invariant ValidBucket: bucketIdx >= 0 && bucketIdx <= 100
    invariant ImpCheck: (value > 0) ==> (bucketIdx >= 0)
    invariant DefCheck: clampScore(value) >= 0 && clampScore(value) <= 100
  }
  store Db: Relational<Bucket>

  contract Update(id: UUID, v: Int, d: Int) {
    guarantee: Atomic
    ensures (d == 0) ==> (b.bucketIdx == 0)
    onExecute {
      b = Db.get(Bucket, id) else reject("NF")
      ensure v >= -100 && v <= 100 && d >= 0 && d <= 100 else reject("BAD")
      let safeRatio: Int = if d > 0 then abs(v) / d else 0
      let rem: Int = if d > 0 then abs(v) % d else 0
      let bounded: Int = min(max(safeRatio, 0), 100)
      ensure rem >= 0 && rem <= 100 else reject("REM")
      b.value = clampScore(v)
      b.denom = d
      b.bucketIdx = bounded
      Db.save(b)
    }
  }
}
"""


def test_spec_operators_compile_verify_and_emit():
    res = compile_source(SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, (res.diagnostics, [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"])
    ts = res.emissions["typescript"]
    assert "Math.abs(" in ts
    assert "Math.min(" in ts
    assert "Math.max(" in ts
    assert "Math.trunc(" in ts
    assert "%" in ts

    # Standalone emit_sql inlines `def` and emits CASE WHEN, ABS, LEAST, GREATEST, and implication
    sql = emit_sql(parse_source(SPEC).first_system())
    assert "NOT (" in sql and "OR (" in sql
    assert "LEAST(" in sql and "GREATEST(" in sql

    # Standalone enumerate_system_worlds also inlines `def`
    enum_rep = enumerate_system_worlds(parse_source(SPEC), max_worlds=2)
    assert not enum_rep.has_empty


def test_modulo_and_unary_neg_fail_closed_when_unsafe():
    # Unguarded modulo with d == 0 must fail Z3 verification
    bad_mod = """system BadMod {
  entity E {
    id: UUID
    x: Int
    invariant Pos: x >= 0 && x <= 100
  }
  store Db: Relational<E>
  contract C(id: UUID, a: Int, d: Int) {
    guarantee: Atomic
    onExecute {
      e = Db.get(E, id) else reject("NF")
      ensure a >= 0 && a <= 50 && d >= 0 && d <= 10 else reject("RNG")
      let r: Int = a % d
      e.x = r
      Db.save(e)
    }
  }
}
"""
    r_mod = compile_source(bad_mod, run_surfaces=False, use_cache=False)
    assert r_mod.halted is True
    assert any(o.invariant == "division_by_zero" and o.status == "sat" for o in r_mod.verify.obligations)

    # Unary minus on unbounded Int32 can overflow (-(-2147483648))
    bad_neg = """system BadNeg {
  entity E {
    id: UUID
    x: Int
  }
  store Db: Relational<E>
  contract C(id: UUID, a: Int) {
    guarantee: Atomic
    onExecute {
      e = Db.get(E, id) else reject("NF")
      let r: Int = -a
      e.x = r
      Db.save(e)
    }
  }
}
"""
    r_neg = compile_source(bad_neg, run_surfaces=False, use_cache=False)
    assert r_neg.halted is True
    assert any(o.invariant == "overflow" and o.status == "sat" for o in r_neg.verify.obligations)


def test_short_circuit_side_conditions_for_and_or_implies():
    good = """system ShortCircuitDemo {
  entity E {
    id: UUID
    x: Int
    invariant EvenNonNeg: x >= 0 && x <= 100 && x % 2 == 0
    invariant DivGuard: x > 0 ==> 100 / x >= 0
  }
  store Db: Relational<E>

  contract SetEven(id: UUID, v: Int) {
    guarantee: Atomic
    onExecute {
      ensure v >= 0 && v <= 100 && v % 2 == 0 else reject("BAD_V")
      ensure v == 0 || 100 / v >= 1 else reject("BAD_DIV")
      e = Db.get(E, id) else reject("NF")
      e.x = v
      Db.save(e)
    }
  }
}
"""
    res = compile_source(good, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )

    unguarded = """system UnguardedMod {
  entity E {
    id: UUID
    x: Int
    invariant Bad: x % 2 == 0
  }
  store Db: Relational<E>
  contract C(id: UUID, v: Int) {
    guarantee: Atomic
    onExecute {
      ensure v % 2 == 0 else reject("ODD")
      e = Db.get(E, id) else reject("NF")
      e.x = v
      Db.save(e)
    }
  }
}
"""
    r_bad = compile_source(unguarded, run_surfaces=False, use_cache=False)
    assert r_bad.halted is True
    assert any(o.invariant == "division_sign" and o.status == "sat" for o in r_bad.verify.obligations)
