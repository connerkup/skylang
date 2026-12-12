"""Name-only guarantee keywords must not compile (sieve: no claim without teeth)."""

from __future__ import annotations

import pytest

from skylang.loom.compile import compile_source


def _contract(guarantees: str, *, idempotency: bool = True) -> str:
    idem = "\n    idempotency: requestId" if idempotency else ""
    return f"""
system S {{
  entity E {{
    id: UUID
    n: Int
    invariant NonNeg: n >= 0
  }}
  store Db: Relational<E>
  contract C(requestId: UUID, id: UUID) {{
    guarantee: {guarantees}{idem}
    onExecute {{
      e = Db.get(E, id) else reject("MISSING")
      ensure e.n > 0 else reject("BAD")
      e.n -= 1
      Db.save(e)
    }}
  }}
}}
"""


@pytest.mark.parametrize("name", ["AtLeastOnce", "Idempotent"])
def test_name_only_guarantee_keywords_are_rejected(name: str):
    guarantees = f"Atomic, {name}"
    result = compile_source(_contract(guarantees, idempotency=(name != "Idempotent")))
    assert result.halted
    codes = {d.get("code") for d in result.diagnostics}
    assert "LXG001" in codes or "LXG000" in codes
    assert any(
        name in (d.get("message") or "") for d in result.diagnostics
    ), result.diagnostics


def test_atomic_and_exactly_once_still_compile():
    result = compile_source(_contract("Atomic, ExactlyOnce"))
    assert not result.halted
    assert result.guarantees.passed
    assert result.verify.passed


def test_claim_categories_separate_proof_from_execution():
    result = compile_source(_contract("Atomic, ExactlyOnce"))
    categories = result.guarantees.as_dict()["claim_categories"]
    assert "proof" in categories
    assert categories["proof"]["enforcement"] == "proof"
    assert "entity invariants" in " ".join(categories["proof"]["includes"]).lower()
    execution = categories["execution"]
    assert execution["Atomic"]["enforcement"] == "execution"
    assert execution["Atomic"]["status"] == "supported"
    assert execution["ExactlyOnce"]["enforcement"] == "execution"
    assert execution["ExactlyOnce"]["status"] == "supported"
    assert "not by Z3" in execution["Atomic"]["meaning"]
    assert "Non-claims" in execution["Atomic"]["meaning"] or "non-claims" in execution["Atomic"]["meaning"].lower()
    assert "idempotency" in execution["ExactlyOnce"]["meaning"].lower()
    assert "guarantee" in categories["runtime_notes"]["broker_delivery"]


def test_unsafe_does_not_waive_proof_failure():
    """@unsafe softens DoF hints only — Z3 still fail-closes."""
    source = """
system S {
  entity E {
    id: UUID
    n: Int
    invariant NonNeg: n >= 0
  }
  store Db: Relational<E>
  @unsafe
  contract C(id: UUID) {
    guarantee: Atomic
    onExecute {
      e = Db.get(E, id) else reject("MISSING")
      e.n -= 1
      Db.save(e)
    }
  }
}
"""
    result = compile_source(source)
    assert result.halted
    assert not result.verify.passed
    assert not result.emissions
