"""End-to-end verification of Helios Grid Control Tower across Loom, Forge, Clay/Wasm, Lockfile, and Node."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from skylang.loom.verify.cache import clear_proof_cache
from skylang.project import compile_project, diff_against_lock

ROOT = Path(__file__).resolve().parents[1]
TOWER_DIR = ROOT / "examples" / "grid_control_tower"
TSCHECK = ROOT / "tooling" / "tscheck"


def _copy_project(dst: Path) -> Path:
    shutil.copytree(TOWER_DIR, dst)
    return dst


def test_grid_control_tower_compiles_caches_and_matches_lockfile():
    clear_proof_cache()
    r1, loaded = compile_project(TOWER_DIR, run_surfaces=False, use_cache=True)
    assert loaded is not None
    assert not r1.halted, (r1.diagnostics, [o for o in r1.verify.obligations if o.status != "unsat"])
    assert r1.verify.passed
    assert r1.verify.cache_misses >= 1

    for key in ("sql", "typescript", "openapi", "forge_clay", "forge_wasm"):
        assert key in r1.emissions and r1.emissions[key]
    sql = r1.emissions["sql"]
    assert "CREATE INDEX idx_depotlots_org_id_qc_status ON depotlots (org_id, qc_status);" in sql
    assert "CREATE INDEX idx_gridorders_org_id_status ON gridorders (org_id, status);" in sql
    assert any(o.invariant == "transitions.qcStatus" and o.status == "unsat" for o in r1.verify.obligations)
    assert any(o.invariant == "transitions.status" and o.status == "unsat" for o in r1.verify.obligations)
    assert any(o.invariant == "relation.order_org_integrity" and o.status == "unsat" for o in r1.verify.obligations)

    r2, _ = compile_project(TOWER_DIR, run_surfaces=False, use_cache=True)
    assert not r2.halted
    assert r2.verify.cache_hits >= 1
    assert r2.verify.cache_misses == 0

    diff = diff_against_lock(TOWER_DIR)
    assert diff.has_lock is True
    assert diff.compile_halted is False
    assert diff.migration_safe is True
    results = diff.world_diff["results"]
    assert len(results) == 9
    for contract_key, entry in results.items():
        assert entry["adjudicable"] is True, (contract_key, entry)
        assert entry["relation"] == "equivalent", (contract_key, entry)


def test_grid_control_tower_scenarios_match_expected_gates(tmp_path: Path):
    clear_proof_cache()
    scen_files = sorted((TOWER_DIR / "scenarios").glob("*.json"))
    assert len(scen_files) == 7

    for scen_path in scen_files:
        scen = json.loads(scen_path.read_text(encoding="utf-8"))
        proj = _copy_project(tmp_path / scen["id"])
        for rel_del in scen.get("delete_files", []):
            p = proj / rel_del
            if p.exists():
                p.unlink()
        for rel_path, content in scen.get("files", {}).items():
            target = proj / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

        expected_status = scen["expected_status"]
        expected_code = scen["expected_code"]

        if expected_status == "pass":
            res, _ = compile_project(proj, run_surfaces=False, use_cache=False)
            assert not res.halted, (scen["id"], res.diagnostics)
            diff = diff_against_lock(proj)
            assert diff.migration_safe is True
        elif expected_status == "halt":
            res, _ = compile_project(proj, run_surfaces=False, use_cache=False)
            assert res.halted is True, f"Scenario {scen['id']} unexpectedly passed"
            assert any(d.get("code") == expected_code for d in res.diagnostics), (
                scen["id"],
                res.diagnostics,
            )
        elif expected_status == "migration_blocked":
            diff = diff_against_lock(proj)
            assert diff.compile_halted is False
            assert diff.migration_safe is False
            assert any(d.get("code") == expected_code for d in diff.migration_diagnostics), (
                scen["id"],
                diff.migration_diagnostics,
            )
        elif expected_status == "migration_verified":
            diff = diff_against_lock(proj)
            assert diff.compile_halted is False
            assert diff.migration_safe is True, diff.migration_diagnostics
            assert diff.migration_name == "0002_addreservefloor.sql"
            sql = diff.migration_sql
            assert "BEGIN;" in sql
            assert "ADD COLUMN IF NOT EXISTS reserve_floor" in sql
            assert "UPDATE depotlots SET reserve_floor = 10;" in sql
            assert "SET NOT NULL;" in sql
            assert "ADD CONSTRAINT reserve_floor_valid" in sql
            assert "COMMIT;" in sql
        else:
            raise AssertionError(f"Unknown scenario status: {expected_status}")


def test_grid_control_tower_typechecks_and_runs_lifecycle_with_wasm():
    res, _ = compile_project(TOWER_DIR, run_surfaces=False, use_cache=True)
    assert not res.halted, res.diagnostics

    gen_dir = TSCHECK / "generated" / "grid_control_tower_test"
    if gen_dir.exists():
        shutil.rmtree(gen_dir)
    gen_dir.mkdir(parents=True, exist_ok=True)
    npx_bin = shutil.which("npx") or "npx"

    try:
        (gen_dir / "typescript.ts").write_text(res.emissions["typescript"], encoding="utf-8")
        (gen_dir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        (gen_dir / "tsconfig.json").write_text(
            json.dumps(
                {
                    "extends": "../../tsconfig.json",
                    "compilerOptions": {"noEmit": True},
                    "include": ["typescript.ts", "infrastructure.ts"],
                }
            ),
            encoding="utf-8",
        )
        tsc_proc = subprocess.run(
            [npx_bin, "--prefix", str(TSCHECK), "tsc", "-p", str(gen_dir / "tsconfig.json")],
            capture_output=True,
            text=True,
        )
        assert tsc_proc.returncode == 0, tsc_proc.stdout + tsc_proc.stderr

        driver = '''import { resetMemoryDb, dumpTable } from "../../memory_runtime";
import {
  registerSKURouterExecute,
  openB2BAccountRouterExecute,
  receiveDepotLotRouterExecute,
  passDielectricQCRouterExecute,
  createGridOrderRouterExecute,
  shipOrderBatchRouterExecute,
  cancelGridOrderRouterExecute,
  recordPaymentRouterExecute,
  listClearedLotsRouterExecute,
  listOrgOrdersRouterExecute,
} from "./typescript";

const ORG_A = "10000000-0000-4000-8000-000000000001";
const ORG_B = "10000000-0000-4000-8000-000000000002";
const SKU_1 = "20000000-0000-4000-8000-000000000001";
const ACCT_1 = "30000000-0000-4000-8000-000000000001";
const LOT_1 = "40000000-0000-4000-8000-000000000001";
const ORD_1 = "50000000-0000-4000-8000-000000000001";
const ORD_2 = "50000000-0000-4000-8000-000000000002";
const BATCH_1 = "60000000-0000-4000-8000-000000000001";
const BATCH_2 = "60000000-0000-4000-8000-000000000002";

const admin = { userId: "90000000-0000-4000-8000-000000000001", orgId: ORG_A, role: "Admin" as const };
const whOp = { userId: "90000000-0000-4000-8000-000000000002", orgId: ORG_A, role: "WarehouseOp" as const };
const qc = { userId: "90000000-0000-4000-8000-000000000003", orgId: ORG_A, role: "QCInspector" as const };
const desk = { userId: "90000000-0000-4000-8000-000000000004", orgId: ORG_A, role: "CommercialDesk" as const };
const foreignDesk = { userId: "90000000-0000-4000-8000-000000000005", orgId: ORG_B, role: "CommercialDesk" as const };

async function expectReject(fn: () => Promise<unknown>): Promise<boolean> {
  try {
    await fn();
    return false;
  } catch {
    return true;
  }
}

async function main() {
  resetMemoryDb();
  await registerSKURouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000001",
    actor: admin,
    skuId: SKU_1,
    skuCode: "HV-SWGR-400A",
    partClass: "Switchgear",
    unitWeightKg: 120,
    maxCrateKg: 500,
    unitPrice: 250000,
    tierDiscountBps: 1000,
  });

  await openB2BAccountRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000002",
    actor: desk,
    accountId: ACCT_1,
    orgId: ORG_A,
    accountCode: "UTIL-WEST-01",
    creditLimit: 15000000,
  });

  await receiveDepotLotRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000003",
    actor: whOp,
    lotId: LOT_1,
    orgId: ORG_A,
    skuId: SKU_1,
    depotCode: "PHX-01",
    lotCode: "LOT-2026-01",
    qty: 30,
  });

  const qcRoleRejected = await expectReject(() =>
    passDielectricQCRouterExecute({
      requestId: "a0000000-0000-4000-8000-000000000004",
      actor: whOp,
      lotId: LOT_1,
    })
  );

  const quarantinedOrderRejected = await expectReject(() =>
    createGridOrderRouterExecute({
      requestId: "a0000000-0000-4000-8000-000000000005",
      actor: desk,
      orderId: ORD_1,
      accountId: ACCT_1,
      lotId: LOT_1,
      qty: 5,
    })
  );

  await passDielectricQCRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000006",
    actor: qc,
    lotId: LOT_1,
  });

  const foreignTenantRejected = await expectReject(() =>
    createGridOrderRouterExecute({
      requestId: "a0000000-0000-4000-8000-000000000007",
      actor: foreignDesk,
      orderId: ORD_1,
      accountId: ACCT_1,
      lotId: LOT_1,
      qty: 5,
    })
  );

  await createGridOrderRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000008",
    actor: desk,
    orderId: ORD_1,
    accountId: ACCT_1,
    lotId: LOT_1,
    qty: 15,
  });

  await shipOrderBatchRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000009",
    actor: whOp,
    batchId: BATCH_1,
    orderId: ORD_1,
    shipQty: 6,
  });

  await shipOrderBatchRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000010",
    actor: whOp,
    batchId: BATCH_2,
    orderId: ORD_1,
    shipQty: 9,
  });

  await createGridOrderRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000011",
    actor: desk,
    orderId: ORD_2,
    accountId: ACCT_1,
    lotId: LOT_1,
    qty: 5,
  });

  await cancelGridOrderRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000012",
    actor: desk,
    orderId: ORD_2,
  });

  await recordPaymentRouterExecute({
    requestId: "a0000000-0000-4000-8000-000000000013",
    actor: desk,
    accountId: ACCT_1,
    amount: 1000000,
  });

  const clearedLots = await listClearedLotsRouterExecute({ actor: qc, targetOrgId: ORG_A });
  const orgOrders = await listOrgOrdersRouterExecute({ actor: desk, targetOrgId: ORG_A });
  const lots = dumpTable("depotlots");
  const accts = dumpTable("b2baccounts");
  const orders = dumpTable("gridorders");
  const batches = dumpTable("shipmentbatchs");
  const outbox = dumpTable("lx_outbox");

  console.log(JSON.stringify({
    qcRoleRejected,
    quarantinedOrderRejected,
    foreignTenantRejected,
    ord1: orders.find((o) => o.id === ORD_1),
    ord2: orders.find((o) => o.id === ORD_2),
    lot: lots[0],
    acct: accts[0],
    batches: batches.map((b) => ({ qty: b.qty, crates: b.crate_count })),
    clearedCount: clearedLots.body.length,
    ordersCount: orgOrders.body.length,
    outboxCount: outbox.length,
  }));
}
main();
'''
        (gen_dir / "driver.ts").write_text(driver, encoding="utf-8")
        run_proc = subprocess.run(
            [npx_bin, "--prefix", str(TSCHECK), "tsx", str(gen_dir / "driver.ts")],
            capture_output=True,
            text=True,
        )
        assert run_proc.returncode == 0, run_proc.stdout + run_proc.stderr
        out = json.loads(run_proc.stdout.strip())
        assert out["qcRoleRejected"] is True
        assert out["quarantinedOrderRejected"] is True
        assert out["foreignTenantRejected"] is True
        assert out["ord1"]["crate_count"] == "4"
        assert out["ord1"]["quoted_total"] == "33750.00"
        assert out["ord1"]["status"] == "Fulfilled"
        assert out["ord2"]["status"] == "Cancelled"
        assert out["lot"]["on_hand"] == "15"
        assert out["lot"]["available"] == "15"
        assert out["lot"]["allocated"] == "0"
        assert out["lot"]["quarantined"] == "0"
        assert out["lot"]["qc_status"] == "Cleared"
        assert out["lot"]["inspected_at"] is not None
        assert out["acct"]["exposure"] == "23750.00"
        assert out["batches"] == [{"qty": "6", "crates": "2"}, {"qty": "9", "crates": "3"}]
        assert out["clearedCount"] == 1
        assert out["ordersCount"] == 2
        assert out["outboxCount"] >= 7
    finally:
        shutil.rmtree(gen_dir, ignore_errors=True)


def test_grid_control_tower_build_emits_server_sdk_and_wasm(tmp_path: Path):
    from skylang.build import build_project

    out_dir = tmp_path / "helios_dist"
    rep = build_project(TOWER_DIR, out_dir, use_cache=True)
    assert not rep.halted, rep.diagnostics
    for rel in ("server.ts", "client.ts", "wasm/Packing.wasm", "migrations/0001_initial.sql"):
        assert (out_dir / rel).is_file(), rel

    gen_dir = TSCHECK / "generated" / "helios_build_test"
    if gen_dir.exists():
        shutil.rmtree(gen_dir)
    shutil.copytree(out_dir, gen_dir)
    npx_bin = shutil.which("npx") or "npx"
    try:
        (gen_dir / "tsconfig.tscheck.json").write_text(
            json.dumps(
                {
                    "extends": "../../tsconfig.json",
                    "compilerOptions": {"noEmit": True},
                    "include": ["server.ts", "client.ts", "routers.ts", "auth.ts", "migrate.ts", "outbox_worker.ts", "infrastructure.ts"],
                }
            ),
            encoding="utf-8",
        )
        subprocess.run(
            [npx_bin, "--prefix", str(TSCHECK), "tsc", "-p", str(gen_dir / "tsconfig.tscheck.json")],
            check=True,
            capture_output=True,
            text=True,
        )
        (gen_dir / "wasm_driver.ts").write_text(
            'import { createPackingWasm } from "./client";\n'
            "const w = createPackingWasm();\n"
            "const plan = w.plan_multi_line([{ units: 10, unit_weight_kg: 60 }, { units: 8, unit_weight_kg: 120 }], 500);\n"
            "const bins = w.bin_pack_crates([{ units: 4, unit_weight_kg: 60 }, { units: 4, unit_weight_kg: 60 }, { units: 3, unit_weight_kg: 100 }], 500);\n"
            "console.log(JSON.stringify({ plan, bins }));\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [npx_bin, "--prefix", str(TSCHECK), "tsx", str(gen_dir / "wasm_driver.ts")],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        assert out["plan"] == {"total_units": 18, "total_weight_kg": 1560, "crate_count": 4}
        assert out["bins"] == 2
    finally:
        shutil.rmtree(gen_dir, ignore_errors=True)
