"""Tests for actionable remediation hints on LXS001 and LXP001 diagnostics."""

from __future__ import annotations

import pytest

from skylang.loom.compile import compile_source
from skylang.loom.parser import ParseError, parse_source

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
    assert "hint: bind intermediate expressions with 'let tmp = ...' before accessing '.field'" in str(exc_info.value)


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
