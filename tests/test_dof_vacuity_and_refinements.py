"""Tests for v0.4 PR A: DoF = 0 vacuity/overspecification gate (LXV002 + unsat_core),
named refinement types, and progressive seam Ambiguity Gate (LXV003)."""

from __future__ import annotations

from skylang.loom.compile import compile_source


def test_contradictory_entity_invariants_halt_with_unsat_core():
    src = """system OverspecEntity {
  entity Bucket {
    id: UUID
    qty: Int
    invariant MinTen: qty >= 10
    invariant MaxFive: qty <= 5
  }

  store Db: Relational<Bucket>

  contract NoOp(requestId: UUID) {
    guarantee: Atomic
    onExecute {
      b = Bucket(id: UUID.generate(), qty: 7)
      Db.save(b)
    }
  }
}
"""
    res = compile_source(src)
    assert res.halted is True
    assert any(d.get("code") == "LXV002" for d in res.diagnostics), res.diagnostics
    ob = next(o for o in res.verify.obligations if o.invariant == "dof.entity_realizable")
    assert ob.status == "sat"
    assert ob.counterexample["dof"] == "0"
    core = ob.counterexample["unsat_core"]
    assert "MinTen" in core and "MaxFive" in core, core


def test_contradictory_contract_guards_halt_instead_of_vacuous_pass():
    src = """system VacuousContract {
  entity Ledger {
    id: UUID
    balance: Int
    invariant NonNeg: balance >= 0
  }

  store Db: Relational<Ledger>

  contract DeadWithdraw(requestId: UUID, ledgerId: UUID, amount: Int) {
    guarantee: Atomic
    onExecute {
      l = Db.get(Ledger, ledgerId) else reject("NOT_FOUND")
      ensure amount >= 10 else reject("TOO_SMALL")
      ensure amount <= 5 else reject("TOO_LARGE")
      // Without DoF=0 check, contradictory ensures would vacuously prove even negative balance!
      l.balance -= amount
      Db.save(l)
    }
  }
}
"""
    res = compile_source(src)
    assert res.halted is True
    assert any(d.get("code") == "LXV002" for d in res.diagnostics), res.diagnostics
    ob = next(o for o in res.verify.obligations if o.invariant == "dof.contract_reachable")
    assert ob.status == "sat"
    core = ob.counterexample["unsat_core"]
    assert "TOO_SMALL" in core and "TOO_LARGE" in core, core


def test_contradictory_cross_entity_relation_halts_with_unsat_core():
    src = """system OverspecRelation {
  entity Depot {
    id: UUID
    cap: Int
    invariant CapCap: cap <= 10
  }

  entity Dispatch {
    id: UUID
    depotId: ref<Depot>
    units: Int
    invariant MinUnits: units >= 20
  }

  store Db: Relational<Depot, Dispatch>

  relation FitsDepot on Dispatch(depotId -> Depot):
    row.units <= depotId.cap

  contract Ping(requestId: UUID) {
    guarantee: Atomic
    onExecute {
      ensure true else reject("OK")
    }
  }
}
"""
    res = compile_source(src)
    assert res.halted is True
    assert any(d.get("code") == "LXV002" for d in res.diagnostics), res.diagnostics
    ob = next(o for o in res.verify.obligations if o.invariant == "dof.system_realizable")
    assert ob.status == "sat"
    core = ob.counterexample["unsat_core"]
    assert "FitsDepot" in core, core


def test_named_refinement_types_end_to_end():
    good_src = """system RefinedGood {
  refine BoundedQty: Quantity where self >= 1 && self <= 1000

  entity Lot {
    id: UUID
    qty: BoundedQty
    invariant PosQty: qty >= 1
  }

  store Db: Relational<Lot>

  contract AddLots(requestId: UUID, a: BoundedQty, b: BoundedQty) {
    guarantee: Atomic
    onExecute {
      let total = a + b
      ensure total <= 1000 else reject("EXCEEDS_CAP")
      l = Lot(id: UUID.generate(), qty: total)
      Db.save(l)
    }
  }
}
"""
    res = compile_source(good_src)
    assert not res.halted, (
        res.diagnostics,
        [(o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    sql = res.emissions["sql"]
    assert "CHECK" in sql and "qty >= 1" in sql and "qty <= 1000" in sql
    ts = res.emissions["typescript"]
    assert "a >= 1" in ts and "a <= 1000" in ts

    bad_write_src = """system RefinedBadWrite {
  refine BoundedQty: Quantity where self >= 1 && self <= 1000

  entity Lot {
    id: UUID
    qty: BoundedQty
  }

  store Db: Relational<Lot>

  contract ZeroLot(requestId: UUID) {
    guarantee: Atomic
    onExecute {
      l = Lot(id: UUID.generate(), qty: 0)
      Db.save(l)
    }
  }
}
"""
    bad = compile_source(bad_write_src)
    assert bad.halted is True
    assert any(
        o.invariant == "refinement" and o.status == "sat"
        for o in bad.verify.obligations
    ), bad.verify.obligations


def test_seam_ambiguity_gate_and_infinite_waiver_via_compile():
    ambig_src = """system AmbigSeam {
  stitch Events { Tick() }
  seam Loop(n: Int) binds Events {
    onRun {
      while n > 0 {
        n = n - 1
      }
    }
  }
}
"""
    bad = compile_source(ambig_src)
    assert bad.halted is True
    assert any(d.get("code") == "LXV003" for d in bad.diagnostics), bad.diagnostics

    waived_src = """system WaivedSeam {
  stitch Events { Tick() }
  seam Loop(n: Int) binds Events {
    @infinite
    onRun {
      while n > 0 {
        n = n - 1
      }
    }
  }
}
"""
    ok = compile_source(waived_src)
    assert not ok.halted, ok.diagnostics
    assert any(w.get("seam") == "Loop" for w in ok.verify.waivers)
