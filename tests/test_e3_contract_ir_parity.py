"""E3 v2 source binding: the Python and Rust front ends emit byte-identical contract IR.

Neither parser is trusted (docs/E3_CONTRACT_IR_V1.md); this agreement is the mitigation, so it
must hold on every example. The unit tests pin fail-closed and normalization rules.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))

from contract_ir_parity import compare_file, compare_project  # noqa: E402
from frontend_parity import NATIVE_BIN, example_files  # noqa: E402

from skylang.loom.ir.contract_ir import SCHEMA, contract_ir  # noqa: E402
from skylang.loom.parser import parse_source  # noqa: E402

needs_native = pytest.mark.skipif(not NATIVE_BIN.exists(), reason="build rust/target/release/skylang-native first")

SRC = """system S {
  entity Lot {
    id: UUID
    n: Quantity
    at: Optional<Timestamp>
    status: Enum(Open, Closed)
    transitions status {
      Open -> Closed
    }
    invariant nonneg: n >= 0 && n <= 10
  }
  store Db: Relational<Lot>
  contract Make(id: UUID, q: Quantity, xs: List<Quantity, 4>) {
    guarantee: Atomic
    onExecute {
      lot = Lot(id: id, n: q, at: none, status: Open)
      for x in xs {
        lot.n += x
      }
      Db.save(lot)
    }
  }
}
"""


@needs_native
@pytest.mark.parametrize("path", example_files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_python_and_rust_emit_identical_ir(path):
    r = compare_file(path)
    assert r["status"] == "identical", r


@needs_native
def test_identical_ir_on_normalization_cases(tmp_path):
    f = tmp_path / "s.lx"
    f.write_text(SRC, encoding="utf-8")
    assert compare_file(f)["status"] == "identical"


def test_ir_shape_and_fail_closed_rules():
    ir = contract_ir(parse_source(SRC))
    assert ir["schema"] == SCHEMA
    ent = ir["entities"][0]
    assert ent["transitions"] == [["status", [["Open", "Closed"]]]]
    assert ent["fields"][3] == ["status", "Enum(Open,Closed)"]
    # conjunction is spelled `&&` in the IR
    assert ent["invariants"][0][1][:2] == ["bin", "&&"]
    body = ir["contracts"][0]["body"]
    construct = body[0]
    assert construct[:3] == ["construct", "lot", "Lot"]
    assert ["at", ["none"]] in construct[3]  # `none` is a literal, not a name
    assert body[1] == ["other"]  # loops are unmodelled: the checker must fail closed
    assert all(s[0] != "save" for s in body)  # saves carry no obligation


@needs_native
@pytest.mark.parametrize(
    "rel",
    [
        "examples/grid_control_tower",
        "examples/grid_control_tower/main.lx",
        "examples/polyglot_control_plane",
        "examples/polyglot_control_plane/main.lx",
    ],
)
def test_python_and_rust_emit_identical_project_ir(rel):
    r = compare_project(ROOT / rel)
    assert r["status"] == "identical", r
