"""Logical-world regression kernel tests."""

from __future__ import annotations

from pathlib import Path

from skylang.loom.parser import parse_source
from skylang.loom.semantics import ResolutionError, resolve_program
from skylang.loom.worlds import (
    RevisionRelation,
    compare_contract_worlds,
)
from skylang.loom.verify.symbolic import encode_contract_world
from skylang.loom.ir.transition import lower_program


ROOT = Path(__file__).resolve().parents[1]
REF = (ROOT / "examples" / "ecommerce" / "ECommerceStore.lx").read_text(encoding="utf-8")


BASE = """
system Probe {
  entity Item {
    id: UUID
    stock: Int
    invariant NonNegativeStock: stock >= 0
  }
  store Db: Relational<Item>
  contract Adjust(requestId: UUID, itemId: UUID, qty: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      item = Db.get(Item, itemId) else reject("MISSING")
      ensure qty > 0 else reject("BAD_QTY")
      ensure item.stock >= qty else reject("FULL")
      item.stock -= qty
      Db.save(item)
    }
  }
}
"""


def test_equivalent_contract_worlds():
    old = parse_source(BASE)
    new = parse_source(BASE)
    result = compare_contract_worlds(
        old, new, system="Probe", contract="Adjust"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.EQUIVALENT


def test_narrowed_by_stronger_guard():
    stronger = BASE.replace(
        'ensure qty > 0 else reject("BAD_QTY")',
        'ensure qty > 1 else reject("BAD_QTY")',
    )
    old = parse_source(BASE)
    new = parse_source(stronger)
    result = compare_contract_worlds(
        old, new, system="Probe", contract="Adjust"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.NARROWED
    assert any(w.region == "old_only" for w in result.witnesses)


def test_expanded_by_weaker_guard():
    weaker = BASE.replace(
        'ensure qty > 0 else reject("BAD_QTY")',
        'ensure qty >= 0 else reject("BAD_QTY")',
    )
    old = parse_source(BASE)
    new = parse_source(weaker)
    result = compare_contract_worlds(
        old, new, system="Probe", contract="Adjust"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.EXPANDED
    assert any(w.region == "new_only" for w in result.witnesses)


def test_reject_rename_is_signature_delta_not_disjoint():
    # The accept-path world set is untouched, so classification stays
    # equivalent; the client-visible reject change rides in the delta.
    renamed = BASE.replace('reject("BAD_QTY")', 'reject("INVALID_QTY")')
    old = parse_source(BASE)
    new = parse_source(renamed)
    result = compare_contract_worlds(
        old, new, system="Probe", contract="Adjust"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.EQUIVALENT
    assert result.signature_delta.reject_added == ["INVALID_QTY"]
    assert result.signature_delta.reject_removed == ["BAD_QTY"]


def test_added_observation_axis_projects_to_equivalent():
    extended = BASE.replace("    stock: Int\n", "    stock: Int\n    label: String\n")
    result = compare_contract_worlds(
        parse_source(BASE), parse_source(extended), system="Probe", contract="Adjust"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.EQUIVALENT
    assert result.signature_delta.added == ["post:Item#0.label"]
    assert result.signature_delta.shared_axes > 0
    assert any(w.region == "signature" for w in result.witnesses)


def test_added_guard_narrows_and_records_reject_extension():
    tightened = BASE.replace(
        'ensure qty > 0 else reject("BAD_QTY")',
        'ensure qty > 0 else reject("BAD_QTY")\n'
        '      ensure qty <= 50 else reject("TOO_BIG")',
    )
    result = compare_contract_worlds(
        parse_source(BASE), parse_source(tightened), system="Probe", contract="Adjust"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.NARROWED
    assert result.signature_delta.reject_added == ["TOO_BIG"]


def test_unalignable_input_vocabulary_fails_closed():
    # Renaming a parameter must not produce an artifact relation from
    # independently-named free variables.
    renamed = BASE.replace("qty", "quantity")
    result = compare_contract_worlds(
        parse_source(BASE), parse_source(renamed), system="Probe", contract="Adjust"
    )
    assert not result.adjudicable
    assert result.relation is None
    assert [f.code for f in result.failures] == ["LXW006"]


def test_mutation_direction_flip_is_genuinely_disjoint():
    flipped = BASE.replace("item.stock -= qty", "item.stock += qty")
    result = compare_contract_worlds(
        parse_source(BASE), parse_source(flipped), system="Probe", contract="Adjust"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.DISJOINT
    assert result.signature_delta.is_empty


def test_observational_equivalence_under_renamed_local_binding():
    # Mechanistically different source, same observations on accept path.
    # Observation keys are canonicalised per entity and introduction order,
    # so a local binding rename is observationally invisible.
    renamed = BASE.replace("item = Db.get", "row = Db.get").replace(
        "item.stock", "row.stock"
    ).replace("Db.save(item)", "Db.save(row)")
    old = parse_source(BASE)
    new = parse_source(renamed)
    result = compare_contract_worlds(
        old, new, system="Probe", contract="Adjust"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.EQUIVALENT


def test_high_valid_freedom_still_encodes():
    program = parse_source(BASE)
    transition = lower_program(program).for_contract("Adjust", system="Probe")
    encoding = encode_contract_world(program, transition)
    assert encoding.observations
    assert any(dim.startswith("post:") for dim in encoding.dimensions)


def test_relation_duality_narrow_expand():
    stronger = BASE.replace(
        'ensure qty > 0 else reject("BAD_QTY")',
        'ensure qty > 1 else reject("BAD_QTY")',
    )
    old = parse_source(BASE)
    new = parse_source(stronger)
    forward = compare_contract_worlds(old, new, system="Probe", contract="Adjust")
    backward = compare_contract_worlds(new, old, system="Probe", contract="Adjust")
    assert forward.relation == RevisionRelation.NARROWED
    assert backward.relation == RevisionRelation.EXPANDED


def test_resolution_rejects_duplicate_entity():
    source = """
system Probe {
  entity Item {
    id: UUID
    stock: Int
  }
  entity Item {
    id: UUID
    stock: Int
  }
  store Db: Relational<Item>
  contract Adjust(requestId: UUID, itemId: UUID, qty: Int) {
    guarantee: Atomic
    onExecute {
      item = Db.get(Item, itemId) else reject("MISSING")
      Db.save(item)
    }
  }
}
"""
    program = parse_source(source)
    try:
        resolve_program(program)
        assert False, "expected ResolutionError"
    except ResolutionError as exc:
        assert "duplicate entity" in str(exc)



def test_reference_checkout_compares_equivalent_to_itself():
    program = parse_source(REF)
    result = compare_contract_worlds(
        program, program, system="ECommerceStore", contract="Checkout"
    )
    assert result.adjudicable
    assert result.relation == RevisionRelation.EQUIVALENT
