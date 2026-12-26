"""R2-A differential parity suite: byte-for-byte SQL DDL / transition migration parity
and exact JSON OpenAPI 3.0.3 parity between zero-dependency Rust `skylang-core` and Python.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, NATIVE_TIMEOUT_S  # noqa: E402

needs_native = pytest.mark.skipif(not NATIVE_BIN.exists(), reason="build rust/target/release/skylang-native first")

SINGLE_FILE_EXAMPLES = [
    ROOT / "examples" / "ecommerce" / "ECommerceStore.lx",
    ROOT / "examples" / "golden_medusa" / "golden.lx",
    ROOT / "examples" / "laser_forge" / "FulfillmentCore.lx",
    ROOT / "examples" / "laser_forge" / "worlddiff" / "base.lx",
    ROOT / "examples" / "laser_forge" / "worlddiff" / "ours.lx",
    ROOT / "examples" / "laser_forge" / "worlddiff" / "theirs.lx",
    ROOT / "examples" / "proof_potent_v1" / "ProofPotentV1.lx",
    ROOT / "examples" / "web_surface_mvp" / "WebSurfaceMvp.lx",
]

OPENAPI_DIRECT_EXAMPLES = [
    ROOT / "examples" / "multi_fabric_showcase" / "main.lx",
    ROOT / "examples" / "realworld_app" / "RealWorldApp.lx",
    ROOT / "examples" / "space_defender_game" / "SpaceDefender.lx",
]

PROJECT_EXAMPLES = [
    ROOT / "examples" / "grid_control_tower",
    ROOT / "examples" / "polyglot_control_plane",
]


def _run_native(args: list[str]) -> str:
    proc = subprocess.run(
        [str(NATIVE_BIN), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=NATIVE_TIMEOUT_S,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    return proc.stdout


def _py_sql(path: Path, *, project: bool = False) -> str:
    from skylang.loom.emitters.sql import emit_sql
    from skylang.loom.parser import parse_source
    from skylang.loom.semantics.ergonomics import desugar_ergonomics
    from skylang.project import load_project

    prog = load_project(path).program if project else parse_source(path.read_text(encoding="utf-8"))
    desugar_ergonomics(prog)
    return "\n".join(emit_sql(s) for s in prog.systems)


def _py_openapi(path: Path, *, project: bool = False) -> dict:
    from skylang.loom.emitters.openapi import emit_openapi_program
    from skylang.loom.parser import parse_source
    from skylang.loom.semantics.ergonomics import desugar_ergonomics
    from skylang.project import load_project

    prog = load_project(path).program if project else parse_source(path.read_text(encoding="utf-8"))
    desugar_ergonomics(prog)
    return json.loads(emit_openapi_program(prog.systems))


@needs_native
@pytest.mark.parametrize("example_path", SINGLE_FILE_EXAMPLES, ids=lambda p: str(p.relative_to(ROOT)))
def test_r2a_sql_byte_parity_single_files(example_path: Path) -> None:
    assert _run_native(["emit-sql", str(example_path)]) == _py_sql(example_path)


@needs_native
@pytest.mark.parametrize("project_dir", PROJECT_EXAMPLES, ids=lambda p: str(p.relative_to(ROOT)))
def test_r2a_sql_byte_parity_projects(project_dir: Path) -> None:
    assert _run_native(["emit-sql", str(project_dir), "--project"]) == _py_sql(project_dir, project=True)


@needs_native
@pytest.mark.parametrize("example_path", SINGLE_FILE_EXAMPLES, ids=lambda p: str(p.relative_to(ROOT)))
def test_r2a_openapi_parity_single_files(example_path: Path) -> None:
    rust_doc = json.loads(_run_native(["emit-openapi", str(example_path)]))
    assert rust_doc == _py_openapi(example_path)


@needs_native
@pytest.mark.parametrize("project_dir", PROJECT_EXAMPLES, ids=lambda p: str(p.relative_to(ROOT)))
def test_r2a_openapi_parity_projects(project_dir: Path) -> None:
    rust_doc = json.loads(_run_native(["emit-openapi", str(project_dir), "--project"]))
    assert rust_doc == _py_openapi(project_dir, project=True)


@needs_native
@pytest.mark.parametrize("example_path", OPENAPI_DIRECT_EXAMPLES, ids=lambda p: str(p.relative_to(ROOT)))
def test_r2a_rust_emits_sql_and_openapi_where_python_lowering_halts(example_path: Path) -> None:
    sql = _run_native(["emit-sql", str(example_path)])
    assert "CREATE TABLE " in sql
    doc = json.loads(_run_native(["emit-openapi", str(example_path)]))
    assert doc["openapi"] == "3.0.3"
    assert doc["paths"]


@needs_native
def test_r2a_sql_byte_parity_multi_fabric_showcase() -> None:
    mf_path = ROOT / "examples" / "multi_fabric_showcase" / "main.lx"
    assert _run_native(["emit-sql", str(mf_path)]) == _py_sql(mf_path)


@needs_native
def test_r2a_transition_sql_byte_parity_laser_forge() -> None:
    from skylang.loom.emitters.sql import emit_transition_sql
    from skylang.loom.parser import parse_source

    mig_path = ROOT / "examples" / "laser_forge" / "migration.lx"
    py_map = emit_transition_sql(parse_source(mig_path.read_text(encoding="utf-8")))
    rust_map = json.loads(_run_native(["emit-sql", str(mig_path), "--transitions"]))
    assert rust_map == py_map


@needs_native
def test_r2a_rich_sql_and_openapi_feature_matrix(tmp_path: Path) -> None:
    spec = """
system Matrix {
  default principal User
  error NF = "NOT_FOUND"
  error BAD = "INVALID_VALUE"

  principal User {
    id: UUID
    orgId: UUID
  }

  record Meta {
    label: String
    weight: Int
  }

  type Tag = | Core | Ext(code: String)

  refine Pct: Int where self >= 0 && self <= 100

  def floor_zero() -> Int { 0 }

  entity Org {
    id: UUID
    name: String
    notes: Text
    contact: Email
    status: Enum(Active, Archived)
    unique (name) where status == Active
    index (status, name)
    invariant name_len: str.len(name) >= 1
    invariant distinct_check: distinct(name, contact)
  }

  entity Item {
    id: UUID
    org: ref<Org>
    parent: Optional<ref<Org>>
    pct: Optional<Pct>
    price: Currency(USD)
    qty: Quantity
    enabled: Bool
    meta: Meta
    tag: Tag
    labels: List<String, 8>
    attrs: Map<String, Int, 16>
    createdAt: Timestamp
    deletedAt: Optional<Timestamp>
    unique (org, qty)
    invariant ok_qty: qty >= floor_zero()
    invariant implies_ok: (enabled == true) ==> (qty >= 0)
    invariant mod_ok: (qty % 2) >= 0
    invariant math_ok: abs(qty) >= min(0, max(0, 1))
    invariant dur_ok: Duration.seconds(1) + Duration.minutes(1) + Duration.hours(1) + Duration.days(1) > 0
    invariant opt_ok: (deletedAt == none) || deletedAt.isSome
    invariant opt_coalesce: unwrapOr(pct, 0) >= 0
    invariant if_ok: (if enabled then qty else 0) >= 0
  }

  store Db: Relational<Org, Item>
  stream Events: EventQueue<Item>

  policy item_read on read Item: actor.orgId == row.org
  policy org_read on read Org: actor.orgId == row.id

  guard OrgCheck(oid: UUID) {
    o = Db.get(Org, oid) else reject(NF)
    ensure o.id == caller.orgId else reject("FORBIDDEN")
  }

  contract CreateItem(requestId: UUID, oid: UUID, qty: Quantity, meta: Meta, tag: Tag, pct: Optional<Pct>, labels: List<String, 8>, attrs: Map<String, Int, 16>) uses OrgCheck(oid) {
    guarantee: Atomic, ExactlyOnce
    idempotency: requestId
    onExecute {
      ensure qty > 0 else reject(BAD)
      it = Item(
        id: UUID.generate(),
        org: oid,
        parent: none,
        pct: pct,
        price: 10.00,
        qty: qty,
        enabled: true,
        meta: meta,
        tag: tag,
        labels: labels,
        attrs: attrs,
        createdAt: Clock.now(),
        deletedAt: none
      )
      Db.save(it)
      Events.emit(it)
    }
  }

  query ListItems(minQty: Quantity, tagFilter: Optional<String>) -> Page<Item, 20> {
    rows = Db.where(Item, r => r.qty >= minQty && r.org == caller.orgId, include: [org, parent], order_by: [id asc])
    return rows
  }

  query ItemTotals(minQty: Quantity) -> Int {
    c = Db.count(Item, r => r.qty >= minQty && r.org == caller.orgId)
    return c
  }

  workflow SyncItem(requestId: UUID, oid: UUID, labels: List<String, 8>, attrs: Map<String, Int, 16>) {
    step1: invoke CreateItem(requestId: requestId, oid: oid, qty: 1, meta: oid, tag: oid, pct: none, labels: labels, attrs: attrs)
  }
}
"""
    spec_file = tmp_path / "matrix.lx"
    spec_file.write_text(spec, encoding="utf-8")
    assert _run_native(["emit-sql", str(spec_file)]) == _py_sql(spec_file)
    assert json.loads(_run_native(["emit-openapi", str(spec_file)])) == _py_openapi(spec_file)


@needs_native
def test_r2a_transition_sql_rich_backfill_and_multisystem_openapi(tmp_path: Path) -> None:
    spec = """
system V1 {
  entity Widget {
    id: UUID
    count: Int
    kind: Enum(A, B)
    invariant pos: count >= 0
  }
  contract TouchV1(id: UUID) {
    guarantee: Atomic
    onExecute {
      ensure true else reject("OK")
    }
  }
}

system V2 {
  entity Widget {
    id: UUID
    count: Int
    kind: Enum(A, B, C)
    note: Optional<String>
    tags: List<String, 4>
    updatedAt: Timestamp
    invariant pos: count >= 1
  }
  entity Audit {
    id: UUID
    ts: Timestamp
  }
  contract TouchV2(id: UUID) {
    guarantee: Atomic
    onExecute {
      ensure true else reject("OK")
    }
  }
}

transition MoveV1V2(from: V1, to: V2) {
  onMigrate {
    for each Widget w {
      w.count += 1
      w.note = unwrapOr(w.note, "init")
      w.updatedAt = Clock.now()
    }
  }
}
"""
    spec_file = tmp_path / "mig.lx"
    spec_file.write_text(spec, encoding="utf-8")

    from skylang.loom.emitters.sql import emit_transition_sql
    from skylang.loom.parser import parse_source

    py_migs = emit_transition_sql(parse_source(spec))
    rust_migs = json.loads(_run_native(["emit-sql", str(spec_file), "--transitions"]))
    assert rust_migs == py_migs
    assert json.loads(_run_native(["emit-openapi", str(spec_file)])) == _py_openapi(spec_file)
