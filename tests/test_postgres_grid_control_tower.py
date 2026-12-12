"""Live PostgreSQL 16 verification of Helios Grid Control Tower & Day-2 verified migrations.

Skipped unless LX_DATABASE_URL points at a reachable PostgreSQL database and
tooling/tscheck Node dependencies are installed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from skylang.project import compile_project, diff_against_lock

ROOT = Path(__file__).resolve().parents[1]
TOWER_DIR = ROOT / "examples" / "grid_control_tower"
TSCHECK = ROOT / "tooling" / "tscheck"
DATABASE_URL = os.environ.get("LX_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL
    or shutil.which("npx") is None
    or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck dependencies are required",
)


def test_grid_control_tower_live_postgres_16(tmp_path: Path):
    res, _ = compile_project(TOWER_DIR, run_surfaces=False, use_cache=True)
    assert not res.halted, res.diagnostics

    # Synthesize verified Day-2 migration SQL from scenario 05
    scen_05 = json.loads(
        (TOWER_DIR / "scenarios" / "05_day2_verified_migration.json").read_text(encoding="utf-8")
    )
    evo_dir = tmp_path / "evo_tower"
    shutil.copytree(TOWER_DIR, evo_dir)
    for rel_path, content in scen_05["files"].items():
        tgt = evo_dir / rel_path
        tgt.parent.mkdir(parents=True, exist_ok=True)
        tgt.write_text(content, encoding="utf-8")
    diff = diff_against_lock(evo_dir)
    assert diff.migration_safe is True, diff.migration_diagnostics
    day2_sql = diff.migration_sql

    workdir = TSCHECK / "generated" / "pg_grid_control_tower"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        (workdir / "schema.sql").write_text(res.emissions["sql"], encoding="utf-8")
        (workdir / "day2_migration.sql").write_text(day2_sql, encoding="utf-8")
        (workdir / "typescript.ts").write_text(res.emissions["typescript"], encoding="utf-8")
        (workdir / "dispatcher.ts").write_text(res.emissions["dispatcher"], encoding="utf-8")
        shutil.copy(TSCHECK / "integration_infrastructure.ts", workdir / "infrastructure.ts")

        driver = '''
import { readFileSync } from "node:fs";
import { db } from "./infrastructure";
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
import { dispatchOutboxBatch } from "./dispatcher";

const ORG_A = "10000000-0000-4000-8000-000000000001";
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

async function main() {
  await db.raw("DROP SCHEMA public CASCADE; CREATE SCHEMA public;");
  const schema = readFileSync("schema.sql", "utf8");
  for (const stmt of schema.split(";").map((s) => s.trim()).filter(Boolean)) {
    await db.raw(stmt);
  }

  await registerSKURouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000001",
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
    requestId: "b0000000-0000-4000-8000-000000000002",
    actor: desk,
    accountId: ACCT_1,
    orgId: ORG_A,
    accountCode: "UTIL-WEST-01",
    creditLimit: 15000000,
  });

  await receiveDepotLotRouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000003",
    actor: whOp,
    lotId: LOT_1,
    orgId: ORG_A,
    skuId: SKU_1,
    depotCode: "PHX-01",
    lotCode: "LOT-2026-01",
    qty: 30,
  });

  let rbacBlocked = false;
  try {
    await passDielectricQCRouterExecute({
      requestId: "b0000000-0000-4000-8000-000000000004",
      actor: whOp,
      lotId: LOT_1,
    });
  } catch {
    rbacBlocked = true;
  }

  await passDielectricQCRouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000005",
    actor: qc,
    lotId: LOT_1,
  });

  await createGridOrderRouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000006",
    actor: desk,
    orderId: ORD_1,
    accountId: ACCT_1,
    lotId: LOT_1,
    qty: 15,
  });

  await shipOrderBatchRouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000007",
    actor: whOp,
    batchId: BATCH_1,
    orderId: ORD_1,
    shipQty: 6,
  });

  await shipOrderBatchRouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000008",
    actor: whOp,
    batchId: BATCH_2,
    orderId: ORD_1,
    shipQty: 9,
  });

  await createGridOrderRouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000009",
    actor: desk,
    orderId: ORD_2,
    accountId: ACCT_1,
    lotId: LOT_1,
    qty: 5,
  });

  await cancelGridOrderRouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000010",
    actor: desk,
    orderId: ORD_2,
  });

  await recordPaymentRouterExecute({
    requestId: "b0000000-0000-4000-8000-000000000011",
    actor: desk,
    accountId: ACCT_1,
    amount: 1000000,
  });

  await dispatchOutboxBatch(20);
  const clearedLots = await listClearedLotsRouterExecute({ actor: qc, targetOrgId: ORG_A });
  const orgOrders = await listOrgOrdersRouterExecute({ actor: desk, targetOrgId: ORG_A });

  // Apply Day-2 verified migration SQL onto populated PostgreSQL tables
  const day2 = readFileSync("day2_migration.sql", "utf8");
  await db.raw(day2);

  const migratedLot = await db("depotlots").where({ id: LOT_1 }).first();
  let checkRejectedLowFloor = false;
  try {
    await db("depotlots").where({ id: LOT_1 }).update({ reserve_floor: "2" });
  } catch {
    checkRejectedLowFloor = true;
  }

  console.log("PG_RESULT " + JSON.stringify({
    rbacBlocked,
    clearedCount: clearedLots.body.length,
    ordersCount: orgOrders.body.length,
    reserveFloor: String(migratedLot.reserve_floor),
    onHand: String(migratedLot.on_hand),
    checkRejectedLowFloor,
  }));
  await db.destroy();
}
main().catch((err) => { console.error(err); process.exit(1); });
'''
        (workdir / "driver.ts").write_text(driver, encoding="utf-8")
        npx_bin = shutil.which("npx") or "npx"
        proc = subprocess.run(
            [npx_bin, "ts-node", "--transpile-only", "driver.ts"],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=300,
            env={**os.environ, "DATABASE_URL": DATABASE_URL},
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        line = next(l for l in proc.stdout.splitlines() if l.startswith("PG_RESULT "))
        out = json.loads(line[len("PG_RESULT ") :])
        assert out["rbacBlocked"] is True
        assert out["clearedCount"] == 1
        assert out["ordersCount"] == 2
        assert out["reserveFloor"] == "10"
        assert out["onHand"] == "15"
        assert out["checkRejectedLowFloor"] is True
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
