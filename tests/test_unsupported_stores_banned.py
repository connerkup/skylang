"""P0: Document / KeyValue / Graph stores are banned entirely."""

from __future__ import annotations

import pytest

from skylang.loom.compile import compile_source


def _system(store_type: str) -> str:
    return f"""
system S {{
  entity E {{
    id: UUID
    n: Int
    invariant NonNeg: n >= 0
  }}
  store Db: {store_type}
  store Rel: Relational<E>
  contract C(id: UUID) {{
    guarantee: Atomic
    onExecute {{
      e = Rel.get(E, id) else reject("MISSING")
      ensure e.n > 0 else reject("BAD")
      e.n -= 1
      Rel.save(e)
    }}
  }}
}}
"""


@pytest.mark.parametrize("kind", ["Document", "KeyValue", "Graph"])
def test_bare_unsupported_store_kind_is_resolution_error(kind: str):
    result = compile_source(_system(kind), run_surfaces=False)
    assert result.halted
    assert not result.emissions
    codes = {d.get("code") for d in result.diagnostics}
    assert "LXR003" in codes
    assert any(kind in (d.get("message") or "") for d in result.diagnostics)


def test_document_angle_syntax_no_longer_parses():
    result = compile_source(_system("Document<E>"), run_surfaces=False)
    assert result.halted
    assert not result.emissions
    codes = {d.get("code") for d in result.diagnostics}
    assert "LXP001" in codes


def test_unused_document_cannot_ride_along_with_relational():
    """Decorative unsupported stores must not compile even if unused."""
    result = compile_source(_system("Document"), run_surfaces=False)
    assert result.halted
    assert not result.emissions
    assert "LXR003" in {d.get("code") for d in result.diagnostics}
