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


def test_persistent_proof_cache_reused_across_cli_subprocesses(tmp_path: Path, monkeypatch):
    import os
    import subprocess
    import sys

    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("SKYLANG_CACHE_DIR", str(cache_dir))
    clear_proof_cache()

    proj = tmp_path / "cli_cache_proj"
    proj.mkdir()
    _write_sample_project(proj)
    before_files = {p.relative_to(proj).as_posix() for p in proj.rglob("*") if p.is_file()}

    env = {**os.environ, "SKYLANG_CACHE_DIR": str(cache_dir), "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    r1 = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "check", str(proj), "--json"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert r1.returncode == 0, r1.stdout + r1.stderr
    d1 = json.loads(r1.stdout)
    assert d1["verify"]["cache_misses"] >= 2
    assert d1["verify"]["cache_hits"] == 0

    r2 = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "check", str(proj), "--json"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert r2.returncode == 0, r2.stdout + r2.stderr
    d2 = json.loads(r2.stdout)
    assert d2["verify"]["cache_hits"] >= 2
    assert d2["verify"]["cache_misses"] == 0

    # Zero files created inside the project workspace
    after_files = {p.relative_to(proj).as_posix() for p in proj.rglob("*") if p.is_file()}
    assert after_files == before_files

    # Build in a third subprocess reuses the cache and emits a valid cert
    out_dir = tmp_path / "dist_out"
    rb = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "build", str(proj), "--out", str(out_dir)],
        capture_output=True, text=True, env=env, check=False,
    )
    assert rb.returncode == 0, rb.stdout + rb.stderr
    rv = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "verify-cert", str(out_dir / "proof_cert.json"), "--source", str(proj)],
        capture_output=True, text=True, env=env, check=False,
    )
    assert rv.returncode == 0, rv.stdout + rv.stderr

    from skylang.cli import _find_native_binary

    if _find_native_binary("skylang-verify") is not None:
        rv_native = subprocess.run(
            [sys.executable, "-m", "skylang.cli", "verify-cert", str(out_dir / "proof_cert.json"), "--native", "--source", str(proj)],
            capture_output=True, text=True, env=env, check=False,
        )
        assert rv_native.returncode == 0, rv_native.stdout + rv_native.stderr

    # clear_proof_cache clears both memory and disk cache files
    assert list(cache_dir.glob("skylang_proof_cache_*.json"))
    clear_proof_cache()
    assert not list(cache_dir.glob("skylang_proof_cache_*.json"))


def test_default_cache_dir_is_user_scoped_not_tempdir(monkeypatch):
    import tempfile
    from skylang.loom.verify.cache import default_cache_dir

    monkeypatch.delenv("SKYLANG_CACHE_DIR", raising=False)
    cdir = default_cache_dir()
    assert cdir.resolve() != Path(tempfile.gettempdir()).resolve()
    assert cdir.parent.resolve() != Path(tempfile.gettempdir()).resolve()
    assert "skylang" in cdir.parts


def test_cache_invalidates_on_ensures_change_and_rejects_tampered_witness(tmp_path: Path, monkeypatch):
    import os
    import subprocess
    import sys

    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("SKYLANG_CACHE_DIR", str(cache_dir))
    clear_proof_cache()

    proj = tmp_path / "ensures_proj"
    proj.mkdir()
    src_good = """system EnsuresCache {
  entity Wallet {
    id: UUID
    balance: Int
    invariant bounds: balance >= 0 && balance <= 100000
  }
  store Db: Relational<Wallet>
  contract TopUp(reqId: UUID, wid: UUID, amt: Int) {
    guarantee: Atomic, ExactlyOnce
    idempotency: reqId
    ensures 1 == 1
    onExecute {
      ensure amt >= 1 && amt <= 100 else reject("BAD_AMT")
      w = Db.get(Wallet, wid) else reject("NF")
      ensure w.balance <= 100000 - amt else reject("CAP")
      w.balance = w.balance + amt
      Db.save(w)
    }
  }
}
"""
    (proj / "main.lx").write_text(src_good, encoding="utf-8")
    env = {**os.environ, "SKYLANG_CACHE_DIR": str(cache_dir), "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}

    r_ok = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "build", str(proj), "--out", str(tmp_path / "dist_good")],
        capture_output=True, text=True, env=env, check=False,
    )
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr

    # Changing ensures 1 == 1 -> ensures 1 == 2 must miss cache and halt
    (proj / "main.lx").write_text(src_good.replace("ensures 1 == 1", "ensures 1 == 2"), encoding="utf-8")
    r_bad = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "check", str(proj), "--json"],
        capture_output=True, text=True, env=env, check=False,
    )
    assert r_bad.returncode == 2, r_bad.stdout + r_bad.stderr
    assert json.loads(r_bad.stdout)["verify"]["passed"] is False

    # Restore valid source, tamper with cached witness JSON on disk, and rebuild -> must reject tampered witness and emit valid cert
    (proj / "main.lx").write_text(src_good, encoding="utf-8")
    wt_files = list(cache_dir.glob("skylang_proof_cache_*_wt_*.json"))
    assert wt_files, "expected cached ir_farkas witness files"
    for wf in wt_files:
        payload = json.loads(wf.read_text(encoding="utf-8"))
        if isinstance(payload.get("witness"), list) and isinstance(payload["witness"][0], dict):
            w_obj = payload["witness"][0]
            if "cases" in w_obj and w_obj["cases"]:
                w_obj["cases"][0] = [0 for _ in w_obj["cases"][0]]
                wf.write_text(json.dumps(payload), encoding="utf-8")

    out_rebuilt = tmp_path / "dist_rebuilt"
    r_re = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "build", str(proj), "--out", str(out_rebuilt)],
        capture_output=True, text=True, env=env, check=False,
    )
    assert r_re.returncode == 0, r_re.stdout + r_re.stderr
    rv = subprocess.run(
        [sys.executable, "-m", "skylang.cli", "verify-cert", str(out_rebuilt / "proof_cert.json"), "--source", str(proj)],
        capture_output=True, text=True, env=env, check=False,
    )
    assert rv.returncode == 0, rv.stdout + rv.stderr


def test_migrate_index_unique_partial_unique_and_enum_evolution(tmp_path: Path):
    proj = tmp_path / "evolve_proj"
    proj.mkdir()
    base = """system Docs {
  entity Document {
    id: UUID
    tenantId: UUID
    slug: String
    status: Enum(Draft, Pending)
    archived: Bool
  }
  store Db: Relational<Document>
}
"""
    (proj / "main.lx").write_text(base, encoding="utf-8")
    write_lockfile(proj)

    # Additive evolution: index, non-partial unique, partial unique (with row.), and Enum widening
    v2 = """system Docs {
  entity Document {
    id: UUID
    tenantId: UUID
    slug: String
    status: Enum(Draft, Pending, Archived)
    archived: Bool
    note: Optional<String>
    index(tenantId, status)
    unique(tenantId, slug)
    unique(slug) where row.archived == false
  }
  store Db: Relational<Document>
}
"""
    (proj / "main.lx").write_text(v2, encoding="utf-8")
    rep = diff_against_lock(proj)
    assert rep.migration_safe is True, rep.migration_diagnostics
    sql = rep.migration_sql
    assert "ADD COLUMN IF NOT EXISTS note VARCHAR(255);" in sql
    assert "DROP CONSTRAINT IF EXISTS documents_status_check;" in sql
    assert "DROP CONSTRAINT IF EXISTS status_enum_check;" in sql
    assert "ADD CONSTRAINT status_enum_check CHECK (status IN ('Draft', 'Pending', 'Archived'));" in sql
    assert "CREATE INDEX IF NOT EXISTS idx_documents_tenant_id_status ON documents (tenant_id, status);" in sql
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_tenant_id_slug ON documents (tenant_id, slug);" in sql
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_slug_partial ON documents (slug) WHERE (archived = FALSE);" in sql

    # Narrowing evolution: removing Pending must fail closed with LXM001 naming Pending
    narrowed = base.replace("Enum(Draft, Pending)", "Enum(Draft)")
    (proj / "main.lx").write_text(narrowed, encoding="utf-8")
    rep_bad = diff_against_lock(proj)
    assert rep_bad.migration_safe is False
    assert any(
        d["code"] == "LXM001" and "Pending" in d["message"]
        for d in rep_bad.migration_diagnostics
    ), rep_bad.migration_diagnostics
