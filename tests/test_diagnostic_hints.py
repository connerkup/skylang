"""Tests for actionable remediation hints on LXS001 and LXP001 diagnostics."""

from __future__ import annotations

import pytest

from skylang.loom.compile import compile_source
from skylang.loom.parser import ParseError, parse_clay, parse_source

BASE_HEADER = """system Hints {
  entity Item {
    id: UUID
    qty: Int
    invariant nonneg: qty >= 0
  }
  store Db: Relational<Item>
  stream Events: EventQueue<Item>
"""


def test_lxs001_save_in_control_flow_hint():
    src = BASE_HEADER + """
  contract C(itemId: UUID, flag: Bool) {
    guarantee: Atomic
    onExecute {
      it = Db.get(Item, itemId) else reject("NF")
      if flag {
        it.qty = it.qty + 1
        Db.save(it)
      }
    }
  }
}
"""
    res = compile_source(src, run_surfaces=False, use_cache=False)
    assert res.halted
    msgs = [d["message"] for d in res.diagnostics if d["code"] == "LXS001"]
    assert any("store save is not allowed inside control flow blocks" in m and "hint: move Db.save(...)" in m for m in msgs), msgs


def test_lxs001_construct_in_control_flow_hint():
    src = BASE_HEADER + """
  contract C(itemId: UUID, flag: Bool) {
    guarantee: Atomic
    onExecute {
      if flag {
        it = Item(id: itemId, qty: 1)
      }
    }
  }
}
"""
    res = compile_source(src, run_surfaces=False, use_cache=False)
    assert res.halted
    msgs = [d["message"] for d in res.diagnostics if d["code"] == "LXS001"]
    assert any("entity construction is not allowed inside control flow blocks" in m and "hint: construct entities" in m for m in msgs), msgs


def test_lxs001_where_in_control_flow_hint():
    src = BASE_HEADER + """
  contract C(itemId: UUID, flag: Bool) {
    guarantee: Atomic
    onExecute {
      if flag {
        rows = Db.where(Item, row => row.id == itemId, limit: 1)
      }
    }
  }
}
"""
    res = compile_source(src, run_surfaces=False, use_cache=False)
    assert res.halted
    msgs = [d["message"] for d in res.diagnostics if d["code"] == "LXS001"]
    assert any("store where query is not allowed inside control flow blocks" in m and "hint: move Db.where(...)" in m for m in msgs), msgs


def test_lxs001_emit_in_control_flow_hint():
    src = BASE_HEADER + """
  contract C(itemId: UUID, flag: Bool) {
    guarantee: Atomic
    onExecute {
      it = Db.get(Item, itemId) else reject("NF")
      if flag {
        Events.emit(it)
      }
    }
  }
}
"""
    res = compile_source(src, run_surfaces=False, use_cache=False)
    assert res.halted
    msgs = [d["message"] for d in res.diagnostics if d["code"] == "LXS001"]
    assert any("stream emit is not allowed inside control flow blocks" in m and "hint: move stream emit" in m for m in msgs), msgs


def test_lxs001_undeclared_set_hint():
    src = BASE_HEADER + """
  contract C(itemId: UUID) {
    guarantee: Atomic
    onExecute {
      set total = 1
    }
  }
}
"""
    res = compile_source(src, run_surfaces=False, use_cache=False)
    assert res.halted
    msgs = [d["message"] for d in res.diagnostics if d["code"] == "LXS001"]
    assert any("set requires a declared local binding" in m and "hint: declare locals with 'let x = ...'" in m for m in msgs), msgs


@pytest.mark.parametrize("method", [".is_none()", ".is_some()", ".unwrap()", ".len()"])
def test_lxs001_dot_method_hint(method: str):
    src = f"""system S {{
  entity E {{
    id: UUID
    x: Optional<Int>
  }}
  store Db: Relational<E>
  contract C(eid: UUID) {{
    guarantee: Atomic
    onExecute {{
      e = Db.get(E, eid) else reject("NF")
      ensure e.x{method} else reject("BAD")
    }}
  }}
}}
"""
    res = compile_source(src, run_surfaces=False, use_cache=False)
    assert res.halted
    msgs = [d["message"] for d in res.diagnostics if d["code"] == "LXS001"]
    assert any(
        "unsupported expression call" in m
        and "hint: use Loom property access (.isNone, .isSome, .unwrap, .length)" in m
        for m in msgs
    ), msgs


def test_lxp001_chained_field_access_after_call_hint():
    bad = """system S {
  entity E {
    id: UUID
    x: Optional<Int>
  }
  store Db: Relational<E>
  contract C(eid: UUID) {
    guarantee: Atomic
    onExecute {
      e = Db.get(E, eid) else reject("NF")
      unwrapOr(e.x, 0).y = 1
    }
  }
}
"""
    with pytest.raises(ParseError) as exc_info:
        parse_source(bad)
    assert "hint: field mutation requires a named entity binding ('row.field = ...')" in str(exc_info.value)


def test_lxp001_list_indexing_hint():
    bad = """system S {
  entity E {
    id: UUID
  }
  contract C(items: List<Int, 4>) {
    guarantee: Atomic
    onExecute {
      let first = items[0].amount
    }
  }
}
"""
    with pytest.raises(ParseError) as exc_info:
        parse_source(bad)
    assert "Loom List values do not support '[]' indexing" in str(exc_info.value)


def test_lxp001_suppresses_set_hint_in_clay_seam_and_patch():
    with pytest.raises(ParseError) as exc_clay:
        parse_clay("fn f(x: Int) -> Int {\n  y = x +\n  return y\n}\n")
    assert "reassign locals with 'set x = ...'" not in str(exc_clay.value)

    bad_seam = """system S {
  seam Loop(a: Int) {
    onRun {
      x = a +
    }
  }
}
"""
    with pytest.raises(ParseError) as exc_seam:
        parse_source(bad_seam)
    assert "reassign locals with 'set x = ...'" not in str(exc_seam.value)

    bad_patch = """system S {
  contract C() {
    guarantee: Atomic
    onExecute {
      p = patch {
        js "broken"
    }
  }
}
"""
    with pytest.raises(ParseError) as exc_patch:
        parse_source(bad_patch)
    assert "reassign locals with 'set x = ...'" not in str(exc_patch.value)


def test_lxp001_ignores_dot_method_inside_string_literal_and_comment():
    bad = """system S {
  entity E {
    id: UUID
    invariant ok: id == "foo.is_none()" + // bar.unwrap()
  }
}
"""
    with pytest.raises(ParseError) as exc_info:
        parse_source(bad)
    assert "hint: use Loom property access" not in str(exc_info.value)


def test_lxp001_bare_local_reassignment_hint():
    bad = """system S {
  entity E { id: UUID }
  contract C(n: Int) {
    guarantee: Atomic
    onExecute {
      let total = 0
      total = total + n
    }
  }
}
"""
    with pytest.raises(ParseError) as exc_info:
        parse_source(bad)
    assert "hint: declare new locals with 'let x = ...' and reassign locals with 'set x = ...'" in str(exc_info.value)


def test_lxp001_db_get_missing_else_reject_hint():
    bad = """system S {
  entity Cluster { id: UUID }
  store Db: Relational<Cluster>
  contract C(src_id: UUID, dst_id: UUID) {
    guarantee: Atomic
    onExecute {
      a = Db.get(Cluster, src_id)
      b = Db.get(Cluster, dst_id) else reject("NOT_FOUND")
    }
  }
}
"""
    with pytest.raises(ParseError) as exc_info:
        parse_source(bad)
    assert exc_info.value.code == "LXP001"
    assert 'hint: Db.get(...) must handle missing rows with \'else reject("NOT_FOUND")\'' in str(exc_info.value)
