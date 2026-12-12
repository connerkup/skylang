"""The zero-Z3 kernel must never pass a spec whose policy / state-machine / relation obligations
it does not model. Before this fix, `--no-z3` silently dropped them, so a contract that breaks a
declared state machine passed (`Cleared -> Quarantined` below), while the Z3 path rejected it."""

from __future__ import annotations

from skylang.loom.compile import compile_source

FSM = """system S {
  entity Lot {
    id: UUID
    status: Enum(Quarantined, Cleared, Rejected)
    transitions status {
      Quarantined -> Cleared | Rejected
    }
  }
  store Db: Relational<Lot>
  contract Reopen(id: UUID) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(Lot, id) else reject("NF")
      lot.status = Quarantined
      Db.save(lot)
    }
  }
}
"""

POLICY = """system S {
  principal Actor {
    id: UUID
    orgId: UUID
  }
  entity Doc {
    id: UUID
    orgId: UUID
    n: Quantity
    invariant nonneg: n >= 0
  }
  store Db: Relational<Doc>
  policy tenant on Doc: actor.orgId == row.orgId
  contract Touch(actor: Actor, id: UUID) {
    guarantee: Atomic
    onExecute {
      d = Db.get(Doc, id) else reject("NF")
      d.n = 1
      Db.save(d)
    }
  }
}
"""


def _no_z3(src: str):
    return compile_source(src, run_surfaces=False, use_cache=False, no_z3=True)


def test_state_machine_violation_never_passes_without_z3():
    r = _no_z3(FSM)
    assert r.halted
    assert [(o.invariant, o.status) for o in r.verify.obligations] == [("transitions.status", "sat")]


def test_policy_obligation_is_not_silently_dropped():
    r = _no_z3(POLICY)
    assert r.halted
    keys = {(o.invariant, o.status) for o in r.verify.obligations}
    assert ("policy.tenant", "needs_z3") in keys
    assert ("nonneg", "unsat") in keys  # the invariant itself is still proved by construction


def test_relation_obligation_still_fails_closed_without_z3():
    src = """system S {
  entity A {
    id: UUID
    region: String
  }
  entity B {
    id: UUID
    aId: ref<A>
    region: String
  }
  store Db: Relational<A, B>
  relation linked on B(aId -> A): row.region == aId.region
  contract Touch(id: UUID) {
    guarantee: Atomic
    onExecute {
      b = Db.get(B, id) else reject("NF")
      b.region = "west"
      Db.save(b)
    }
  }
}
"""
    r = _no_z3(src)
    assert r.halted
    keys = {(o.invariant, o.status) for o in r.verify.obligations}
    assert ("relation.linked", "needs_z3") in keys
