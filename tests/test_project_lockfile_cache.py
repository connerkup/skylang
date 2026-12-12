"""Tests for Milestone 4: multi-file import, Z3 proof cache, and stateful skylang.lock.json."""

from __future__ import annotations

import json
from pathlib import Path

from skylang.cli import main as cli_main
from skylang.loom.compile import compile_path
from skylang.loom.verify.cache import clear_proof_cache
from skylang.project import (
    LOCKFILE_NAME,
    compile_project,
    diff_against_lock,
    load_project,
    write_lockfile,
)


def _write_sample_project(root: Path) -> None:
    (root / "packing.z").write_text(
        """module sample.packing
pub fn pack_units(u: i64) -> i64
  requires u >= 1
  ensures result >= 1 && result <= u
{
  return ((u - 1) / 4) + 1;
}
""",
        encoding="utf-8",
    )
    (root / "catalog.lx").write_text(
        """system GridMod {
  entity StockLot {
    id: UUID
    sku: String
    available: Quantity
    unique (sku)
    invariant NonNegAvail: available >= 0
  }
}
""",
        encoding="utf-8",
    )
    (root / "orders.lx").write_text(
        """system GridMod {
  contract Allocate(requestId: UUID, lotId: UUID, qty: Quantity) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(StockLot, lotId) else reject("NO_LOT")
      ensure qty >= 1 && qty <= lot.available else reject("NO_STOCK")
      let crates = Packing.pack_units(qty)
      ensure crates >= 1 else reject("BAD_CRATE")
      lot.available -= qty
      Db.save(lot)
    }
  }
}
""",
        encoding="utf-8",
    )
    (root / "main.lx").write_text(
        """import "./catalog.lx"
import "./orders.lx"

system GridMod {
  store Db: Relational<StockLot>
  forge Packing from "./packing.z" {
    fn pack_units(u: Quantity) -> Quantity
      requires u >= 1
      ensures result >= 1 && result <= u
  }
}
""",
        encoding="utf-8",
    )


def test_multifile_import_cycle_and_duplicate_detection(tmp_path: Path):
    proj = tmp_path / "proj"
    proj.mkdir()
    _write_sample_project(proj)

    loaded = load_project(proj)
    assert len(loaded.module_paths) == 3
    assert loaded.origin_file["entity:StockLot"] == "catalog.lx"
    assert loaded.origin_file["contract:Allocate"] == "orders.lx"
    assert loaded.origin_file["forge:Packing"] == "main.lx"

    res = compile_path(proj / "main.lx")
    assert not res.halted, res.diagnostics
    assert "Packing" in res.emissions["forge_wasm"]

    # Cyclic import detection
    cyc = tmp_path / "cyc"
    cyc.mkdir()
    (cyc / "a.lx").write_text('import "./b.lx"\nsystem S { entity E { id: UUID } }', encoding="utf-8")
    (cyc / "b.lx").write_text('import "./a.lx"\nsystem S { store Db: Relational<E> }', encoding="utf-8")
    res_cyc, _ = compile_project(cyc / "a.lx", run_surfaces=False)
    assert res_cyc.halted is True
    assert any(d["code"] == "LXP001" for d in res_cyc.diagnostics)

    # Duplicate declaration across modules
    dup = tmp_path / "dup"
    dup.mkdir()
    (dup / "a.lx").write_text("system S { entity E { id: UUID } }", encoding="utf-8")
    (dup / "main.lx").write_text('import "./a.lx"\nsystem S { entity E { id: UUID } }', encoding="utf-8")
    res_dup, _ = compile_project(dup / "main.lx", run_surfaces=False)
    assert res_dup.halted is True
    assert any(d["code"] == "LXR001" for d in res_dup.diagnostics)


def test_sound_proof_cache_hit_and_invalidation(tmp_path: Path):
    clear_proof_cache()
    proj = tmp_path / "cache_proj"
    proj.mkdir()
    _write_sample_project(proj)

    r1, _ = compile_project(proj, run_surfaces=False, use_cache=True)
    assert not r1.halted
    assert r1.verify.cache_misses >= 2
    assert r1.verify.cache_hits == 0

    r2, _ = compile_project(proj, run_surfaces=False, use_cache=True)
    assert not r2.halted
    assert r2.verify.cache_hits >= 2
    assert r2.verify.cache_misses == 0

    # Edit entity invariant -> must invalidate cache cleanly
    (proj / "catalog.lx").write_text(
        """system GridMod {
  entity StockLot {
    id: UUID
    sku: String
    available: Quantity
    unique (sku)
    invariant NonNegAvail: available >= 0
    invariant MaxAvail: available <= 100000
  }
}
""",
        encoding="utf-8",
    )
    r3, _ = compile_project(proj, run_surfaces=False, use_cache=True)
    assert not r3.halted
    assert r3.verify.cache_misses >= 1

    # Edit .z file -> must invalidate Forge cache key cleanly
    (proj / "packing.z").write_text(
        """module sample.packing
pub fn pack_units(u: i64) -> i64
  requires u >= 1
  ensures result >= 1 && result <= u
{
  return ((u - 1) / 8) + 1;
}
""",
        encoding="utf-8",
    )
    r4, _ = compile_project(proj, run_surfaces=False, use_cache=True)
    assert not r4.halted
    assert r4.verify.cache_misses >= 1


def test_lockfile_worlddiff_lxm001_and_verified_migration_cli(tmp_path: Path):
    clear_proof_cache()
    proj = tmp_path / "lock_proj"
    proj.mkdir()
    _write_sample_project(proj)

    lock_path = write_lockfile(proj)
    assert lock_path.is_file()
    lock_v1 = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock_v1["revision"] == 1
    assert lock_v1["system"] == "GridMod"

    # Tighten contract guard & add unbackfilled reserveFloor non-null + tightened invariant
    (proj / "orders.lx").write_text(
        """system GridMod {
  contract Allocate(requestId: UUID, lotId: UUID, qty: Quantity) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(StockLot, lotId) else reject("NO_LOT")
      ensure qty >= 2 && qty <= lot.available else reject("NO_STOCK")
      let crates = Packing.pack_units(qty)
      ensure crates >= 1 else reject("BAD_CRATE")
      lot.available -= qty
      Db.save(lot)
    }
  }
}
""",
        encoding="utf-8",
    )
    (proj / "catalog.lx").write_text(
        """system GridMod {
  entity StockLot {
    id: UUID
    sku: String
    available: Quantity
    reserveFloor: Quantity
    unique (sku)
    invariant NonNegAvail: available >= 0
    invariant ReserveValid: reserveFloor >= 10
  }
}
""",
        encoding="utf-8",
    )

    rep_bad = diff_against_lock(proj)
    assert rep_bad.has_lock is True
    assert rep_bad.migration_safe is False
    assert any(d["code"] == "LXM001" for d in rep_bad.migration_diagnostics)
    assert rep_bad.world_diff["results"]["GridMod/Allocate"]["adjudicable"] is True
    assert rep_bad.world_diff["results"]["GridMod/Allocate"]["relation"] == "narrowed"

    # Provide verified transition in transitions/add_reserve.lx
    tr_dir = proj / "transitions"
    tr_dir.mkdir()
    (tr_dir / "add_reserve.lx").write_text(
        """transition AddReserveFloor(from: SysV1, to: SysV2) {
  onMigrate {
    for each StockLot lot {
      lot.reserveFloor = 10
    }
  }
}
""",
        encoding="utf-8",
    )

    rc_check = cli_main(["check", str(proj)])
    assert rc_check == 0

    rc_mig = cli_main(["migrate", str(proj), "--apply"])
    assert rc_mig == 0
    mig_files = list((proj / "migrations").glob("0002_*.sql"))
    assert len(mig_files) == 1
    sql_text = mig_files[0].read_text(encoding="utf-8")
    assert "BEGIN;" in sql_text and "COMMIT;" in sql_text
    assert "ADD COLUMN IF NOT EXISTS reserve_floor" in sql_text

    lock_v2 = json.loads((proj / LOCKFILE_NAME).read_text(encoding="utf-8"))
    assert lock_v2["revision"] == 2
    assert mig_files[0].name in lock_v2["applied_migrations"]
