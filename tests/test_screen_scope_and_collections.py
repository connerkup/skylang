import json
from pathlib import Path

import pytest

from skylang.loom.compile import compile_source, write_artifacts
from skylang.loom.ir.contract_ir import canonical_json, contract_ir
from skylang.loom.parser import parse_source
from skylang.repair import build_check_repair


ROOT = Path(__file__).resolve().parents[1]
SOURCE = """
system Tenants {
  entity Row { id: UUID value: Int }
  record Summary { total: Int }
  query ReadValue(value: Int) -> Int { return value }
  stitch Actions { Edit(value: Int) Switch(next: Int) }
  screen Console via Actions {
    scope tenant
    state tenant: Int = 1
    state seed: Int = 2
    scoped state selected: Int = seed + 1 mirrors Row.value
    scoped state previous: Optional<Int> = none
    collection rows: Row
    collection summary: Summary
    on Edit(value) { selected = value previous = some(value) }
    on Switch(next) {
      tenant = next
      selected = 3
      previous = none
    }
  }
}
"""


def test_scope_and_collections_emit_ui_ir_and_preserve_contract_ir(tmp_path):
    result = compile_source(SOURCE, use_cache=False)
    assert not result.halted, result.diagnostics
    write_artifacts(result, tmp_path)
    ir = json.loads((tmp_path / "ui_ir.json").read_text(encoding="utf-8"))
    assert ir["schema"] == "skylang.ui_ir.v0.1"
    assert ir["verification"]["status"] == "passed"
    assert ir["verification"]["diagnostics"] == []
    screen, = ir["screens"]
    assert screen["scope"] == "tenant"
    assert screen["collections"] == [
        {"name": "rows", "item_type": "Row"}, {"name": "summary", "item_type": "Summary"},
    ]
    state = {field["name"]: field for field in screen["state"]}
    assert state["selected"]["scoped"] is True
    assert state["selected"]["mirrors"] == {"entity": "Row", "field": "value"}
    assert state["previous"]["scoped"] is True
    assert "mirrors" not in state["previous"]
    assert "scoped" not in state["tenant"]
    baseline = SOURCE.split("  screen Console", 1)[0] + "}"
    assert canonical_json(contract_ir(parse_source(SOURCE))) == canonical_json(contract_ir(parse_source(baseline)))
    assert (ROOT / "grammar/loom.lark").read_bytes() == (ROOT / "src/skylang/loom/grammar/loom.lark").read_bytes()


@pytest.mark.parametrize(("original", "replacement", "code", "message"), [
    ("scope tenant", "scope tenant scope tenant", "LXU107", "duplicate scope"),
    ("scope tenant", "scope missing", "LXU107", "must name a non-scoped state field"),
    ("scope tenant", "scope total derive total: Int = seed", "LXU107", "must name a non-scoped state field"),
    ("scope tenant", "", "LXU107", "requires a scope declaration"),
    ("state tenant", "scoped state tenant", "LXU107", "must name a non-scoped state field"),
    ("collection rows: Row", "collection rows: Unknown", "LXU108", "unknown collection item type"),
    ("selected = value", "if value > 0 { rows = value }", "LXU108", "cannot assign to collection"),
])
def test_invalid_scope_or_collection_has_repair_hint(original, replacement, code, message):
    result = compile_source(SOURCE.replace(original, replacement), use_cache=False)
    assert result.halted
    diagnostic, = result.diagnostics
    assert diagnostic["stage"] == "resolve"
    assert diagnostic["code"] == code
    assert message in diagnostic["message"]
    repair, = build_check_repair(result)["items"]
    assert repair["hint"]


def test_scope_change_must_reset_each_field_on_every_committed_path():
    source = SOURCE.replace(
        "selected = 3\n      previous = none",
        "if next > 1 { selected = 3 }\n      previous = some(0)",
    )
    result = compile_source(source, use_cache=False)
    assert result.halted
    errors = [item for item in result.diagnostics if item["code"] == "LXU207"]
    assert len(errors) == 2
    for field in ("selected", "previous"):
        diagnostic, = [item for item in errors if repr(field) in item["message"]]
        assert diagnostic["severity"] == "error"
        assert diagnostic["trace"][-1]["event"] == "Switch"
    repairs = [item for item in build_check_repair(result)["items"] if item["code"] == "LXU207"]
    assert len(repairs) == 2
    assert all("initial value" in item["hint"] for item in repairs)


def test_scope_change_ignores_refused_writes():
    source = SOURCE.replace(
        "selected = 3\n      previous = none",
        'ensure false else reject("ABORTED")',
    )
    result = compile_source(source, use_cache=False)
    assert not result.halted, result.diagnostics
    assert result.ui_ir["verification"]["status"] == "passed"


def test_scope_change_preserves_fields_already_at_their_initial_value():
    source = SOURCE.replace("selected = value previous = some(value)", "selected = 3").replace(
        "selected = 3\n      previous = none", "",
    )
    result = compile_source(source, use_cache=False)
    assert not result.halted, result.diagnostics
    assert result.ui_ir["verification"]["status"] == "passed"


def test_scoped_state_requires_z3():
    result = compile_source(SOURCE, use_cache=False, no_z3=True)
    assert result.halted
    diagnostic, = [item for item in result.diagnostics if item["code"] == "LXU207"]
    assert diagnostic["severity"] == "error"
    assert "requires Z3" in diagnostic["message"]


def test_scope_change_on_unmodeled_transport_rejection_must_reset_state():
    source = SOURCE.replace("Edit(value: Int) Switch(next: Int)", "Edit(value: Int) Fetch() Switch(next: Int)")
    source = source.replace("    on Switch(next)", """    on Fetch() { send ReadValue(value: selected) }
    on accept ReadValue(value) {}
    on reject ReadValue(code) { tenant = 3 }
    on Switch(next)""")
    result = compile_source(source, use_cache=False)
    assert result.halted
    errors = [item for item in result.diagnostics if item["code"] == "LXU207"]
    assert len(errors) == 2
    assert all("reject ReadValue" in item["message"] for item in errors)
