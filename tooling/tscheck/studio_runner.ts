import { existsSync, readFileSync, writeFileSync } from "node:fs";
import * as path from "node:path";

interface StudioCommand {
  mode: "memory" | "postgres";
  dbUrl?: string;
  stateFile: string;
  genDir: string;
  action: "status" | "reset" | "seed" | "execute" | "apply_migration";
  operation?: string;
  payload?: Record<string, any>;
  sql?: string;
}

const SEEDED_IDS = {
  orgA: "10000000-0000-4000-8000-000000000001",
  orgB: "10000000-0000-4000-8000-000000000002",
  sku1: "20000000-0000-4000-8000-000000000001",
  sku2: "20000000-0000-4000-8000-000000000002",
  account1: "30000000-0000-4000-8000-000000000001",
  account2: "30000000-0000-4000-8000-000000000002",
  lot1: "40000000-0000-4000-8000-000000000001",
  lot2: "40000000-0000-4000-8000-000000000002",
  order1: "50000000-0000-4000-8000-000000000001",
  adminActor: {
    userId: "90000000-0000-4000-8000-000000000001",
    orgId: "10000000-0000-4000-8000-000000000001",
    role: "Admin",
  },
  whActor: {
    userId: "90000000-0000-4000-8000-000000000002",
    orgId: "10000000-0000-4000-8000-000000000001",
    role: "WarehouseOp",
  },
  qcActor: {
    userId: "90000000-0000-4000-8000-000000000003",
    orgId: "10000000-0000-4000-8000-000000000001",
    role: "QCInspector",
  },
  deskActor: {
    userId: "90000000-0000-4000-8000-000000000004",
    orgId: "10000000-0000-4000-8000-000000000001",
    role: "CommercialDesk",
  },
  foreignDeskActor: {
    userId: "90000000-0000-4000-8000-000000000005",
    orgId: "10000000-0000-4000-8000-000000000002",
    role: "CommercialDesk",
  },
};

function findExecutor(mod: Record<string, any>, operation: string): ((p: any) => Promise<any>) | null {
  const target = `${operation.toLowerCase()}routerexecute`;
  for (const key of Object.keys(mod)) {
    if (key.toLowerCase() === target && typeof mod[key] === "function") {
      return mod[key];
    }
  }
  return null;
}

async function seedHeliosControlTower(mod: Record<string, any>): Promise<void> {
  const regSku = findExecutor(mod, "RegisterSKU");
  const openAcct = findExecutor(mod, "OpenB2BAccount");
  const recvLot = findExecutor(mod, "ReceiveDepotLot");
  const passQc = findExecutor(mod, "PassDielectricQC");
  const createOrd = findExecutor(mod, "CreateGridOrder");
  if (!regSku || !openAcct || !recvLot || !passQc || !createOrd) {
    return;
  }

  await regSku({
    requestId: "d0000000-0000-4000-8000-000000000001",
    actor: SEEDED_IDS.adminActor,
    skuId: SEEDED_IDS.sku1,
    skuCode: "HV-SWGR-400A",
    partClass: "Switchgear",
    unitWeightKg: 120,
    maxCrateKg: 500,
    unitPrice: 250000,
    tierDiscountBps: 1000,
  });
  await regSku({
    requestId: "d0000000-0000-4000-8000-000000000002",
    actor: SEEDED_IDS.adminActor,
    skuId: SEEDED_IDS.sku2,
    skuCode: "SUB-XFMR-250K",
    partClass: "Transformer",
    unitWeightKg: 450,
    maxCrateKg: 1500,
    unitPrice: 1850000,
    tierDiscountBps: 500,
  });

  await openAcct({
    requestId: "d0000000-0000-4000-8000-000000000003",
    actor: SEEDED_IDS.deskActor,
    accountId: SEEDED_IDS.account1,
    orgId: SEEDED_IDS.orgA,
    accountCode: "UTIL-WEST-01",
    creditLimit: 15000000,
  });
  await openAcct({
    requestId: "d0000000-0000-4000-8000-000000000004",
    actor: SEEDED_IDS.adminActor,
    accountId: SEEDED_IDS.account2,
    orgId: SEEDED_IDS.orgB,
    accountCode: "GRID-SOUTH-02",
    creditLimit: 8000000,
  });

  await recvLot({
    requestId: "d0000000-0000-4000-8000-000000000005",
    actor: SEEDED_IDS.whActor,
    lotId: SEEDED_IDS.lot1,
    orgId: SEEDED_IDS.orgA,
    skuId: SEEDED_IDS.sku1,
    depotCode: "PHX-01",
    lotCode: "LOT-PHX-01",
    qty: 30,
  });
  await recvLot({
    requestId: "d0000000-0000-4000-8000-000000000006",
    actor: SEEDED_IDS.whActor,
    lotId: SEEDED_IDS.lot2,
    orgId: SEEDED_IDS.orgA,
    skuId: SEEDED_IDS.sku2,
    depotCode: "DAL-02",
    lotCode: "LOT-DAL-02",
    qty: 20,
  });

  await passQc({
    requestId: "d0000000-0000-4000-8000-000000000007",
    actor: SEEDED_IDS.qcActor,
    lotId: SEEDED_IDS.lot1,
  });

  await createOrd({
    requestId: "d0000000-0000-4000-8000-000000000008",
    actor: SEEDED_IDS.deskActor,
    orderId: SEEDED_IDS.order1,
    accountId: SEEDED_IDS.account1,
    lotId: SEEDED_IDS.lot1,
    qty: 8,
  });
}

async function runMemory(cmd: StudioCommand) {
  const mem = require("./memory_runtime");
  if (existsSync(cmd.stateFile)) {
    try {
      const snap = JSON.parse(readFileSync(cmd.stateFile, "utf8"));
      mem.loadMemoryDb(snap);
    } catch {
      mem.resetMemoryDb();
    }
  } else {
    mem.resetMemoryDb();
  }

  const tsPath = path.join(cmd.genDir, "typescript.ts");
  const mod = require(tsPath);

  let ok = true;
  let status = 200;
  let code: string | null = null;
  let error: string | null = null;
  let body: any = null;

  try {
    if (cmd.action === "reset") {
      mem.resetMemoryDb();
    } else if (cmd.action === "seed") {
      mem.resetMemoryDb();
      await seedHeliosControlTower(mod);
    } else if (cmd.action === "execute") {
      const fn = findExecutor(mod, cmd.operation ?? "");
      if (!fn) {
        ok = false;
        status = 404;
        code = "UNKNOWN_OPERATION";
        error = `No compiled router executor for ${cmd.operation}`;
      } else {
        const res = await fn(cmd.payload ?? {});
        status = res?.status ?? 200;
        body = res?.body ?? res;
      }
    }
  } catch (err: any) {
    ok = false;
    status = typeof err?.status === "number" ? err.status : 400;
    code = typeof err?.code === "string" ? err.code : "EXECUTION_ERROR";
    error = String(err?.message ?? err);
  }

  const snap = mem.snapshotMemoryDb();
  writeFileSync(cmd.stateFile, JSON.stringify(snap), "utf8");
  const { lx_outbox = [], lx_contract_executions: _execs, ...domainTables } = snap.tables;

  return {
    ok,
    status,
    code,
    error,
    body,
    tables: domainTables,
    outbox: lx_outbox,
    mode: "memory",
    seededIds: SEEDED_IDS,
  };
}

async function dumpPostgresTables(db: any) {
  const tblRes = await db.raw(
    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
  );
  const rows: Array<{ tablename: string }> = tblRes.rows ?? [];
  const tables: Record<string, any[]> = {};
  let outbox: any[] = [];
  for (const r of rows) {
    const t = r.tablename;
    if (t === "lx_contract_executions" || t === "lx_inbox") continue;
    const data = await db(t).select("*");
    if (t === "lx_outbox") {
      outbox = data;
    } else {
      tables[t] = data;
    }
  }
  return { tables, outbox };
}

async function runPostgres(cmd: StudioCommand) {
  if (cmd.dbUrl) {
    process.env.DATABASE_URL = cmd.dbUrl;
  }
  const infra = require(path.join(cmd.genDir, "infrastructure.ts"));
  const db = infra.db;
  const mod = require(path.join(cmd.genDir, "typescript.ts"));

  let ok = true;
  let status = 200;
  let code: string | null = null;
  let error: string | null = null;
  let body: any = null;

  try {
    if (cmd.action === "reset" || cmd.action === "seed") {
      await db.raw("DROP SCHEMA public CASCADE; CREATE SCHEMA public;");
      const schemaSql = readFileSync(path.join(cmd.genDir, "schema.sql"), "utf8");
      for (const stmt of schemaSql.split(";").map((s) => s.trim()).filter(Boolean)) {
        await db.raw(stmt);
      }
      if (cmd.action === "seed") {
        await seedHeliosControlTower(mod);
      }
    } else if (cmd.action === "apply_migration" && cmd.sql) {
      await db.raw(cmd.sql);
    } else if (cmd.action === "execute") {
      const fn = findExecutor(mod, cmd.operation ?? "");
      if (!fn) {
        ok = false;
        status = 404;
        code = "UNKNOWN_OPERATION";
        error = `No compiled router executor for ${cmd.operation}`;
      } else {
        const res = await fn(cmd.payload ?? {});
        status = res?.status ?? 200;
        body = res?.body ?? res;
      }
    }
  } catch (err: any) {
    ok = false;
    status = typeof err?.status === "number" ? err.status : 400;
    code = typeof err?.code === "string" ? err.code : "EXECUTION_ERROR";
    error = String(err?.message ?? err);
  }

  const { tables, outbox } = await dumpPostgresTables(db);
  await db.destroy();
  return {
    ok,
    status,
    code,
    error,
    body,
    tables,
    outbox,
    mode: "postgres",
    seededIds: SEEDED_IDS,
  };
}

async function main() {
  const argPath = process.argv[2];
  if (!argPath) {
    throw new Error("usage: studio_runner.ts <command.json>");
  }
  const cmd = JSON.parse(readFileSync(argPath, "utf8")) as StudioCommand;
  const result = cmd.mode === "postgres" ? await runPostgres(cmd) : await runMemory(cmd);
  console.log("STUDIO_RESULT " + JSON.stringify(result));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
