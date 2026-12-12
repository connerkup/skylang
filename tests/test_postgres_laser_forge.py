"""Live PostgreSQL 16 verification of Laser Forge kernels, JSONB/TIMESTAMPTZ/Bool types, and migrations.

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

from skylang.loom.compile import compile_source
from skylang.loom.emitters.sql import emit_sql
from skylang.loom.parser import parse_source


ROOT = Path(__file__).resolve().parents[1]
SHOWCASE_DIR = ROOT / "examples" / "laser_forge"
TSCHECK = ROOT / "tooling" / "tscheck"
DATABASE_URL = os.environ.get("LX_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL
    or shutil.which("npx") is None
    or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck dependencies are required",
)


def _run_pg_driver(case: str, workdir_files: dict[str, str], driver_ts: str) -> dict:
    workdir = TSCHECK / "generated" / f"pg_{case}"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    for fname, content in workdir_files.items():
        (workdir / fname).write_text(content, encoding="utf-8")
    shutil.copy(TSCHECK / "integration_infrastructure.ts", workdir / "infrastructure.ts")
    (workdir / "driver.ts").write_text(driver_ts, encoding="utf-8")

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
    return json.loads(line[len("PG_RESULT ") :])


def test_fulfillment_core_live_postgres_16():
    src = (SHOWCASE_DIR / "FulfillmentCore.lx").read_text(encoding="utf-8")
    res = compile_source(src, source_dir=SHOWCASE_DIR, run_surfaces=False)
    assert not res.halted, res.diagnostics

    driver = '''
import { readFileSync } from "node:fs";
import { db, sentMessages } from "./infrastructure";
import { commitOrderRouterExecute, HttpError } from "./typescript";
import { dispatchOutboxBatch } from "./dispatcher";

const ACCT_OK = "10000000-0000-4000-8000-000000000001";
const ACCT_HOLD = "10000000-0000-4000-8000-000000000002";
const ACCT_SUSP = "10000000-0000-4000-8000-000000000003";
const REQ_1 = "20000000-0000-4000-8000-000000000001";
const REQ_2 = "20000000-0000-4000-8000-000000000002";
const REQ_3 = "20000000-0000-4000-8000-000000000003";
const ORDER_1 = "30000000-0000-4000-8000-000000000001";
const ORDER_2 = "30000000-0000-4000-8000-000000000002";

async function main() {
  await db.raw("DROP SCHEMA public CASCADE; CREATE SCHEMA public;");
  await db.raw(readFileSync("schema.sql", "utf8"));

  await db("customeraccounts").insert([
    { id: ACCT_OK, credit_limit: "5000.00", exposure: "100.00", credit_hold: false, suspended_at: null },
    { id: ACCT_HOLD, credit_limit: "5000.00", exposure: "0.00", credit_hold: true, suspended_at: null },
    { id: ACCT_SUSP, credit_limit: "5000.00", exposure: "0.00", credit_hold: false, suspended_at: "2026-01-01T00:00:00.000Z" },
  ]);

  const out: Record<string, any> = {};

  // 1. Order commit with exact fixed-point line items + replay + 409 conflict
  const lines = [
    { sku: "SKU-A", qty: 2, unitPrice: 1999 },
    { sku: "SKU-B", qty: 3, unitPrice: 500 },
  ];
  const r1 = await commitOrderRouterExecute({
    requestId: REQ_1,
    orderId: ORDER_1,
    accountId: ACCT_OK,
    vipOverride: false,
    lines,
  });
  const r1Replay = await commitOrderRouterExecute({
    requestId: REQ_1,
    orderId: ORDER_1,
    accountId: ACCT_OK,
    vipOverride: false,
    lines,
  });
  let conflictCode: string | null = null;
  try {
    await commitOrderRouterExecute({
      requestId: REQ_1,
      orderId: ORDER_1,
      accountId: ACCT_OK,
      vipOverride: true,
      lines,
    });
  } catch (err) {
    if (err instanceof HttpError) conflictCode = err.code;
  }
  const acctRow = await db("customeraccounts").where({ id: ACCT_OK }).first();
  const orderRow = await db("shipmentorders").where({ id: ORDER_1 }).first();
  out.happy = {
    status: r1.status,
    replaySameId: r1.body.id === r1Replay.body.id,
    totalMinor: r1.body.total,
    storedTotal: orderRow.total,
    storedExposure: acctRow.exposure,
    storedLinesLen: Array.isArray(orderRow.lines) ? orderRow.lines.length : -1,
    conflictCode,
  };

  // 2. Credit-hold branch enforcement & VIP override
  let holdErr: string | null = null;
  try {
    await commitOrderRouterExecute({
      requestId: REQ_2,
      orderId: ORDER_2,
      accountId: ACCT_HOLD,
      vipOverride: false,
      lines,
    });
  } catch (err) {
    if (err instanceof HttpError) holdErr = err.code;
  }
  const holdOk = await commitOrderRouterExecute({
    requestId: REQ_2,
    orderId: ORDER_2,
    accountId: ACCT_HOLD,
    vipOverride: true,
    lines,
  });
  out.hold = { holdErr, overrideStatus: holdOk.status };

  // 3. Soft suspension Optional<Timestamp> guard
  let suspErr: string | null = null;
  try {
    await commitOrderRouterExecute({
      requestId: REQ_3,
      orderId: "30000000-0000-4000-8000-000000000003",
      accountId: ACCT_SUSP,
      vipOverride: false,
      lines,
    });
  } catch (err) {
    if (err instanceof HttpError) suspErr = err.code;
  }
  out.suspended = { suspErr };

  // 4. Direct DB CHECK constraint rejects > 8 JSONB list items
  let checkCode: string | null = null;
  try {
    const nine = Array.from({ length: 9 }, (_, i) => ({ sku: `S${i}`, qty: 1, unitPrice: 100 }));
    await db("shipmentorders").insert({
      id: "30000000-0000-4000-8000-000000000009",
      account_id: ACCT_OK,
      lines: JSON.stringify(nine),
      total: "9.00",
      placed_at: new Date().toISOString(),
    });
  } catch (err: any) {
    checkCode = err.code ?? "ERR";
  }
  out.dbListCapCheck = checkCode;

  // 5. Outbox dispatch
  sentMessages.length = 0;
  const dispatched = await dispatchOutboxBatch();
  out.dispatch = { dispatched, sentCount: sentMessages.length };

  console.log("PG_RESULT " + JSON.stringify(out));
  await db.destroy();
}

main().catch(async (err) => {
  console.error(err);
  await db.destroy();
  process.exit(1);
});
'''
    report = _run_pg_driver(
        "fulfillment",
        {
            "schema.sql": res.emissions["sql"],
            "typescript.ts": res.emissions["typescript"],
            "dispatcher.ts": res.emissions["dispatcher"],
        },
        driver,
    )
    assert report["happy"] == {
        "status": 200,
        "replaySameId": True,
        "totalMinor": 2 * 1999 + 3 * 500,
        "storedTotal": "54.98",
        "storedExposure": "154.98",
        "storedLinesLen": 2,
        "conflictCode": "IDEMPOTENCY_KEY_REUSED",
    }
    assert report["hold"] == {
        "holdErr": "CREDIT_HOLD_REQUIRES_OVERRIDE",
        "overrideStatus": 200,
    }
    assert report["suspended"] == {"suspErr": "ACCOUNT_SUSPENDED"}
    assert report["dbListCapCheck"] == "23514"  # Postgres check_violation
    assert report["dispatch"] == {"dispatched": 2, "sentCount": 2}


def test_verified_migration_live_postgres_16():
    mig_src = (SHOWCASE_DIR / "migration.lx").read_text(encoding="utf-8")
    program = parse_source(mig_src)
    v1_sys = next(s for s in program.systems if s.name == "FulfillmentV1")
    v1_sql = emit_sql(v1_sys)

    res = compile_source(mig_src, source_dir=SHOWCASE_DIR, run_surfaces=False)
    assert not res.halted, res.diagnostics
    mig_sql = res.emissions["migrations"]["UpgradeCreditLedger"]

    driver = '''
import { readFileSync } from "node:fs";
import { db } from "./infrastructure";

const A1 = "40000000-0000-4000-8000-000000000001";
const A2 = "40000000-0000-4000-8000-000000000002";

async function main() {
  await db.raw("DROP SCHEMA public CASCADE; CREATE SCHEMA public;");
  await db.raw(readFileSync("v1.sql", "utf8"));
  await db("customeraccounts").insert([
    { id: A1, credit_limit: "0.00", exposure: "0.00" },
    { id: A2, credit_limit: "250.00", exposure: "50.00" },
  ]);

  await db.raw(readFileSync("UpgradeCreditLedger.sql", "utf8"));

  const rows = await db("customeraccounts").orderBy("id");
  const auditId = "50000000-0000-4000-8000-000000000001";
  await db("auditlogs").insert({ id: auditId, recorded_at: new Date().toISOString() });
  const auditCount = await db("auditlogs").count("* as c");

  let v2CheckCode: string | null = null;
  try {
    await db("customeraccounts").insert({
      id: "40000000-0000-4000-8000-000000000003",
      credit_limit: "50.00",
      exposure: "0.00",
      credit_hold: false,
      suspended_at: null,
    });
  } catch (err: any) {
    v2CheckCode = err.code ?? "ERR";
  }

  console.log("PG_RESULT " + JSON.stringify({
    rows: rows.map((r: any) => ({
      credit_limit: r.credit_limit,
      credit_hold: r.credit_hold,
      suspended_at: r.suspended_at,
    })),
    auditCount: Number(auditCount[0].c),
    v2CheckCode,
  }));
  await db.destroy();
}

main().catch(async (err) => {
  console.error(err);
  await db.destroy();
  process.exit(1);
});
'''
    report = _run_pg_driver(
        "migration",
        {"v1.sql": v1_sql, "UpgradeCreditLedger.sql": mig_sql},
        driver,
    )
    assert report["rows"] == [
        {"credit_limit": "100.00", "credit_hold": False, "suspended_at": None},
        {"credit_limit": "350.00", "credit_hold": False, "suspended_at": None},
    ]
    assert report["auditCount"] == 1
    assert report["v2CheckCode"] == "23514"
