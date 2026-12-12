"""Tests for v1.0-4 horizontally scalable runtime: lease locking, /metrics, /livez, /readyz, traceparent."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from skylang.build import build_project

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

WORKFLOW_SRC = """
system ScalableSys:
  dof: 1
  entity Ledger:
    id: UUID
    qty: Quantity
    invariant nonneg: qty >= 0
  store Db: Relational<Ledger>

  contract StepOne(id: UUID):
    guarantee: Atomic
    row = Db.get(Ledger, id) else "NF"
    require row.qty <= 1000000 else "CAP"
    row.qty = row.qty + 1
    Db.save(row)

  contract UndoOne(id: UUID):
    guarantee: Atomic
    row = Db.get(Ledger, id) else "NF"
    require row.qty >= 1 else "LOW"
    row.qty = row.qty - 1
    Db.save(row)

  workflow BatchSaga(id: UUID):
    step1: invoke StepOne(id: id) compensate UndoOne(id: id)
"""


def test_lease_ddl_and_server_observability_memory(tmp_path: Path):
    proj = tmp_path / "obs_proj"
    proj.mkdir()
    (proj / "main.lx").write_text(WORKFLOW_SRC, encoding="utf-8")
    dist = tmp_path / "dist"
    bres = build_project(proj, dist)
    assert bres.halted is False, bres.diagnostics

    schema = (dist / "schema.sql").read_text(encoding="utf-8")
    assert "locked_by TEXT" in schema
    assert "locked_until TIMESTAMPTZ" in schema
    routers = (dist / "routers.ts").read_text(encoding="utf-8")
    assert "FOR UPDATE SKIP LOCKED" in routers
    outbox_worker = (dist / "outbox_worker.ts").read_text(encoding="utf-8")
    assert "locked_until < now()" in outbox_worker

    gen = tmp_path / "gen"
    gen.mkdir()
    for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts"):
        (gen / fname).write_text((dist / fname).read_text(encoding="utf-8"), encoding="utf-8")
    mem_rel = (TSCHECK / "memory_runtime.ts").resolve().as_posix()
    (gen / "infrastructure.ts").write_text(
        f'export * from "{mem_rel[:-3]}";\n'
        f'import * as mem from "{mem_rel[:-3]}";\n'
        "export const db = mem.db;\n"
        "export const eventQueue = mem.eventQueue;\n",
        encoding="utf-8",
    )
    (gen / "driver.ts").write_text(
        """
import { createApp } from "./server";
import { resetMemoryDb, seedTable } from "./infrastructure";

async function main() {
  resetMemoryDb();
  seedTable("ledgers", [{ id: "22222222-2222-4222-8222-222222222222", qty: "5" }]);
  const app = createApp();
  const srv = app.listen(0);
  const port = (srv.address() as any).port;
  try {
    const rLive = await fetch(`http://127.0.0.1:${port}/livez`);
    if (rLive.status !== 200) throw new Error("livez failed");

    const rReady = await fetch(`http://127.0.0.1:${port}/readyz`);
    if (rReady.status !== 200) throw new Error("readyz failed");

    const customTp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01";
    const rStep = await fetch(`http://127.0.0.1:${port}/stepone`, {
      method: "POST",
      headers: { "Content-Type": "application/json", traceparent: customTp },
      body: JSON.stringify({ id: "22222222-2222-4222-8222-222222222222" }),
    });
    if (rStep.status !== 200) throw new Error("stepone failed: " + rStep.status + " " + (await rStep.text()));
    if (rStep.headers.get("traceparent") !== customTp) throw new Error("traceparent not echoed");

    const rMetrics = await fetch(`http://127.0.0.1:${port}/metrics`);
    const mText = await rMetrics.text();
    if (!mText.includes("skylang_http_requests_total") || !mText.includes("skylang_contract_duration_ms_count")) {
      throw new Error("missing prometheus metrics: " + mText);
    }
    console.log("OBS_OK");
  } finally {
    srv.close();
  }
}
main().catch((e) => { console.error(e); process.exit(1); });
""",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["NODE_PATH"] = str(TSCHECK / "node_modules")
    npx_bin = shutil.which("npx") or "npx"
    proc = subprocess.run([npx_bin, "tsx", str(gen / "driver.ts")], cwd=str(TSCHECK), env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "OBS_OK" in proc.stdout


def test_concurrent_workflow_workers_live_postgres_16(tmp_path: Path):
    db_url = os.environ.get("LX_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("LX_DATABASE_URL not configured")

    proj = tmp_path / "pg_conc"
    proj.mkdir()
    (proj / "main.lx").write_text(WORKFLOW_SRC, encoding="utf-8")
    dist = tmp_path / "dist"
    bres = build_project(proj, dist)
    assert bres.halted is False, bres.diagnostics

    env = dict(os.environ)
    env["DATABASE_URL"] = db_url
    env["NODE_PATH"] = str(TSCHECK / "node_modules")
    npx_bin = shutil.which("npx") or "npx"

    # Migrate and seed 4 running workflow runs via Node pg/knex
    runner = dist / "conc_test.ts"
    runner.write_text(
        """
import * as fs from "fs";
import * as path from "path";
import { db } from "./infrastructure";
import { resumePendingWorkflows } from "./routers";

async function main() {
  await db.raw("DROP TABLE IF EXISTS lx_workflow_steps, lx_workflow_runs, lx_outbox, lx_inbox, lx_contract_executions, ledgers CASCADE;");
  const ddl = fs.readFileSync(path.join(__dirname, "schema.sql"), "utf8");
  await db.raw(ddl);
  const lid = "33333333-3333-4333-8333-333333333333";
  await db("ledgers").insert({ id: lid, qty: 0 });
  const runIds = [
    "aaaaaaa1-1111-4111-8111-111111111111",
    "aaaaaaa2-1111-4111-8111-111111111111",
    "aaaaaaa3-1111-4111-8111-111111111111",
    "aaaaaaa4-1111-4111-8111-111111111111",
  ];
  for (const rid of runIds) {
    await db("lx_workflow_runs").insert({
      run_id: rid,
      workflow_name: "BatchSaga",
      input_json: JSON.stringify({ id: lid }),
      status: "running",
      completed_steps: JSON.stringify([]),
      outcomes: JSON.stringify({}),
    });
  }
  const [r1, r2] = await Promise.all([
    resumePendingWorkflows(2, { workerId: "w1", leaseMs: 10000 }),
    resumePendingWorkflows(2, { workerId: "w2", leaseMs: 10000 }),
  ]);
  if (r1.completed + r2.completed !== 4) {
    throw new Error(`expected 4 completed across two workers, got ${r1.completed} + ${r2.completed}`);
  }
  const ledger = await db("ledgers").where({ id: lid }).first();
  if (Number(ledger.qty) !== 4) {
    throw new Error(`expected ledger qty=4 (zero duplicates), got ${ledger.qty}`);
  }
  console.log("PG_CONC_OK");
  await db.destroy();
}
main().catch(async (e) => { console.error(e); try { await db.destroy(); } catch {} process.exit(1); });
""",
        encoding="utf-8",
    )
    proc = subprocess.run([npx_bin, "tsx", str(runner)], cwd=str(TSCHECK), env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "PG_CONC_OK" in proc.stdout
