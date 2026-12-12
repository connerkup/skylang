"""Tests for PR 3: entity index DDL, Enum transitions state-machine proofs, and cross-entity relation invariants."""

from __future__ import annotations

from skylang.loom.compile import compile_source


def test_index_emits_sql_ddl():
    src = """system IndexSys {
  entity Shipment {
    id: UUID
    carrier: String
    status: Enum(Pending, Shipped)
    index (carrier, status)
  }

  store Db: Relational<Shipment>

  contract CreateShipment(requestId: UUID, carrier: String) {
    guarantee: Atomic
    onExecute {
      s = Shipment(id: UUID.generate(), carrier: carrier, status: Pending)
      Db.save(s)
    }
  }
}
"""
    res = compile_source(src)
    assert not res.halted, res.diagnostics
    sql = res.emissions["sql"]
    assert "CREATE INDEX idx_shipments_carrier_status ON shipments (carrier, status);" in sql


def test_enum_transitions_valid_and_illegal_paths():
    valid_src = """system LifecycleValid {
  entity Order {
    id: UUID
    status: Enum(Allocated, PartialShipped, Fulfilled, Cancelled)
    transitions status {
      Allocated -> PartialShipped | Fulfilled | Cancelled
      PartialShipped -> Fulfilled | Cancelled
    }
  }

  store Db: Relational<Order>

  contract FulfillOrder(requestId: UUID, orderId: UUID) {
    guarantee: Atomic
    onExecute {
      o = Db.get(Order, orderId) else reject("NOT_FOUND")
      ensure o.status == Allocated || o.status == PartialShipped else reject("BAD_STATE")
      o.status = Fulfilled
      Db.save(o)
    }
  }
}
"""
    res = compile_source(valid_src)
    assert not res.halted, (
        res.diagnostics,
        [(o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    assert any(o.invariant == "transitions.status" and o.status == "unsat" for o in res.verify.obligations)

    illegal_src = """system LifecycleIllegal {
  entity Order {
    id: UUID
    status: Enum(Allocated, PartialShipped, Fulfilled, Cancelled)
    transitions status {
      Allocated -> PartialShipped | Fulfilled | Cancelled
      PartialShipped -> Fulfilled | Cancelled
    }
  }

  store Db: Relational<Order>

  contract ReallocateOrder(requestId: UUID, orderId: UUID) {
    guarantee: Atomic
    onExecute {
      o = Db.get(Order, orderId) else reject("NOT_FOUND")
      // BUG: allows Fulfilled -> Allocated
      o.status = Allocated
      Db.save(o)
    }
  }
}
"""
    bad = compile_source(illegal_src)
    assert bad.halted is True
    assert any(
        o.invariant == "transitions.status" and o.status == "sat"
        for o in bad.verify.obligations
    ), bad.verify.obligations


def test_transitions_semantic_errors():
    unknown_state = """system BadStateSys {
  entity Order {
    id: UUID
    status: Enum(Allocated, Fulfilled)
    transitions status {
      Allocated -> NonExistent
    }
  }
  store Db: Relational<Order>
  contract Ping(requestId: UUID) {
    guarantee: Atomic
    onExecute {
      o = Order(id: UUID.generate(), status: Allocated)
      Db.save(o)
    }
  }
}
"""
    r1 = compile_source(unknown_state)
    assert r1.halted is True
    assert any(d.get("code") == "LXR002" for d in r1.diagnostics), r1.diagnostics

    non_enum = """system NonEnumSys {
  entity Order {
    id: UUID
    code: String
    transitions code {
      A -> B
    }
  }
  store Db: Relational<Order>
  contract Ping(requestId: UUID) {
    guarantee: Atomic
    onExecute {
      o = Order(id: UUID.generate(), code: "x")
      Db.save(o)
    }
  }
}
"""
    r2 = compile_source(non_enum)
    assert r2.halted is True
    assert any(d.get("code") == "LXR004" for d in r2.diagnostics), r2.diagnostics


BASE_REL_ENTITIES = """
  entity Depot {
    id: UUID
    region: String
    maxUnits: Int
    invariant PosMax: maxUnits >= 1
  }

  entity Order {
    id: UUID
    region: String
  }

  entity Dispatch {
    id: UUID
    depotId: ref<Depot>
    orderId: ref<Order>
    units: Int
    note: String
    invariant PosUnits: units >= 1
  }

  store Db: Relational<Depot, Order, Dispatch>

  relation SameRegion on Dispatch(depotId -> Depot, orderId -> Order):
    depotId.region == orderId.region && row.units <= depotId.maxUnits
"""


def test_cross_entity_relation_proofs():
    valid_create = f"""system RelValid {{
{BASE_REL_ENTITIES}
  contract CreateDispatch(requestId: UUID, depotId: UUID, orderId: UUID, units: Int) {{
    guarantee: Atomic
    onExecute {{
      depot = Db.get(Depot, depotId) else reject("NO_DEPOT")
      order = Db.get(Order, orderId) else reject("NO_ORDER")
      ensure units >= 1 else reject("BAD_UNITS")
      ensure depot.region == order.region && units <= depot.maxUnits else reject("REGION_OR_CAP")
      d = Dispatch(id: UUID.generate(), depotId: depotId, orderId: orderId, units: units, note: "ok")
      Db.save(d)
    }}
  }}
}}
"""
    res = compile_source(valid_create)
    assert not res.halted, (
        res.diagnostics,
        [(o.invariant, o.status, o.formula, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    assert any(o.invariant == "relation.SameRegion" and o.status == "unsat" for o in res.verify.obligations)

    missing_ensure = f"""system RelMissingEnsure {{
{BASE_REL_ENTITIES}
  contract CreateDispatch(requestId: UUID, depotId: UUID, orderId: UUID, units: Int) {{
    guarantee: Atomic
    onExecute {{
      depot = Db.get(Depot, depotId) else reject("NO_DEPOT")
      order = Db.get(Order, orderId) else reject("NO_ORDER")
      ensure units >= 1 else reject("BAD_UNITS")
      // BUG: forgot region / maxUnits check
      d = Dispatch(id: UUID.generate(), depotId: depotId, orderId: orderId, units: units, note: "bad")
      Db.save(d)
    }}
  }}
}}
"""
    r_miss_ens = compile_source(missing_ensure)
    assert r_miss_ens.halted is True
    assert any(
        o.invariant == "relation.SameRegion" and o.status == "sat"
        for o in r_miss_ens.verify.obligations
    ), r_miss_ens.verify.obligations

    missing_lookup = f"""system RelMissingLookup {{
{BASE_REL_ENTITIES}
  contract CreateDispatch(requestId: UUID, depotId: UUID, orderId: UUID, units: Int) {{
    guarantee: Atomic
    onExecute {{
      order = Db.get(Order, orderId) else reject("NO_ORDER")
      ensure units >= 1 else reject("BAD_UNITS")
      // BUG: never loaded Depot
      d = Dispatch(id: UUID.generate(), depotId: depotId, orderId: orderId, units: units, note: "bad")
      Db.save(d)
    }}
  }}
}}
"""
    r_miss_lkp = compile_source(missing_lookup)
    assert r_miss_lkp.halted is True
    assert any(
        o.invariant == "relation.SameRegion" and o.status == "sat"
        for o in r_miss_lkp.verify.obligations
    ), r_miss_lkp.verify.obligations

    prestate_mutate = f"""system RelPreStateMutate {{
{BASE_REL_ENTITIES}
  contract DecrementDispatch(requestId: UUID, dispatchId: UUID) {{
    guarantee: Atomic
    onExecute {{
      d = Db.get(Dispatch, dispatchId) else reject("NO_DISPATCH")
      depot = Db.get(Depot, d.depotId) else reject("NO_DEPOT")
      order = Db.get(Order, d.orderId) else reject("NO_ORDER")
      ensure d.units >= 2 else reject("MIN_UNITS")
      d.units -= 1
      Db.save(d)
    }}
  }}
}}
"""
    r_mut = compile_source(prestate_mutate)
    assert not r_mut.halted, (
        r_mut.diagnostics,
        [(o.invariant, o.status, o.formula, o.counterexample) for o in r_mut.verify.obligations if o.status != "unsat"],
    )
    assert any(o.invariant == "relation.SameRegion" and o.status == "unsat" for o in r_mut.verify.obligations)

    unrelated_update = f"""system RelUnrelatedUpdate {{
{BASE_REL_ENTITIES}
  contract UpdateNote(requestId: UUID, dispatchId: UUID, note: String) {{
    guarantee: Atomic
    onExecute {{
      d = Db.get(Dispatch, dispatchId) else reject("NO_DISPATCH")
      d.note = note
      Db.save(d)
    }}
  }}
}}
"""
    r_unrel = compile_source(unrelated_update)
    assert not r_unrel.halted, (
        r_unrel.diagnostics,
        [(o.invariant, o.status, o.formula, o.counterexample) for o in r_unrel.verify.obligations if o.status != "unsat"],
    )
