"""Tests for v0.8 PR 3: Durable PostgreSQL workflow sagas (lx_workflow_runs / lx_workflow_steps, crash-resume & post-crash LIFO compensation)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.build import build_project

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"


def _durable_workflow_lx() -> str:
    return """
system DurableSagaDemo:
  dof: 1
  entity Account:
    id: UUID
    balance: Quantity
    held: Quantity
    invariant nonneg_bal: balance >= 0
    invariant nonneg_held: held >= 0

  store Db: Relational<Account>

  contract SeedAccount(accountId: UUID, balance: Quantity):
    guarantee: Atomic
    require balance >= 0 && balance <= 100000 else "BAD_BAL"
    acc = Account(id: accountId, balance: balance, held: 0)

  contract HoldFunds(accountId: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 10000 else "BAD_AMT"
    acc = Db.get(Account, accountId) else "NOT_FOUND"
    require acc.balance >= amount else "INSUFFICIENT_FUNDS"
    require acc.held <= 9007199254740991 - amount else "HOLD_OVERFLOW"
    acc.balance -= amount
    acc.held += amount

  contract ReleaseHold(accountId: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 10000 else "BAD_AMT"
    acc = Db.get(Account, accountId) else "NOT_FOUND"
    require acc.held >= amount else "NO_HOLD"
    require acc.balance <= 9007199254740991 - amount else "BAL_OVERFLOW"
    acc.held -= amount
    acc.balance += amount

  contract FinalizeCharge(accountId: UUID, amount: Quantity, failFlag: Int):
    guarantee: Atomic
    require failFlag == 0 else "DOWNSTREAM_DECLINED"
    require amount >= 1 && amount <= 10000 else "BAD_AMT"
    acc = Db.get(Account, accountId) else "NOT_FOUND"
    require acc.held >= amount else "NO_HOLD"
    acc.held -= amount

  workflow TransferSaga(accountId: UUID, amount: Quantity, failFlag: Int):
    hold: invoke HoldFunds(accountId: accountId, amount: amount) compensate ReleaseHold(accountId: accountId, amount: amount)
    finalize: invoke FinalizeCharge(accountId: accountId, amount: amount, failFlag: failFlag)
"""


def test_durable_workflow_ddl_and_manifest(tmp_path: Path) -> None:
    proj = tmp_path / "durable_proj"
    proj.mkdir()
    (proj / "main.lx").write_text(_durable_workflow_lx(), encoding="utf-8")
    dist_dir = tmp_path / "dist"
    brep = build_project(proj, dist_dir)
    assert not brep.halted, brep.diagnostics

    sql = (dist_dir / "schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE lx_workflow_runs" in sql
    assert "CREATE TABLE lx_workflow_steps" in sql
    assert (dist_dir / "workflow_worker.ts").is_file()
    srv = (dist_dir / "server.ts").read_text(encoding="utf-8")
    assert "/api/workflows/:runId" in srv
    assert "/api/workflows/resume" in srv


@pytest.mark.skipif(
    shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir(),
    reason="tooling/tscheck dependencies are not installed",
)
def test_durable_workflow_crash_resume_and_lifo_memory(tmp_path: Path) -> None:
    proj = tmp_path / "durable_mem"
    proj.mkdir()
    (proj / "main.lx").write_text(_durable_workflow_lx(), encoding="utf-8")
    dist_dir = tmp_path / "dist"
    brep = build_project(proj, dist_dir)
    assert not brep.halted, brep.diagnostics

    workdir = TSCHECK / "generated" / "v08_durable_mem"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        for fname in ("routers.ts", "server.ts", "auth.ts", "client.ts", "workflow_worker.ts"):
            (workdir / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\n'
            'import * as mem from "../../memory_runtime";\n'
            "export const db = mem.db;\n"
            "export const eventQueue = mem.eventQueue;\n",
            encoding="utf-8",
        )
        (workdir / "tsconfig.json").write_text(
            '{"compilerOptions":{"target":"ES2022","module":"commonjs","moduleResolution":"node","strict":false,"noEmit":true,"esModuleInterop":true,"skipLibCheck":true,"types":["node"]},"include":["*.ts"]}\n',
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        tsc_res = subprocess.run([npx_bin, "tsc", "-p", "."], cwd=workdir, capture_output=True, text=True, timeout=120)
        assert tsc_res.returncode == 0, tsc_res.stdout + tsc_res.stderr

        driver = workdir / "run_durable.ts"
        driver.write_text(
            """import { createApp } from "./server";
import { createClient } from "./client";
import { db } from "./infrastructure";

async function main() {
  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const client = createClient({ baseUrl: `http://127.0.0.1:${addr.port}` });

  const id1 = "11111111-1111-4111-8111-111111111111";
  const run1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const id2 = "22222222-2222-4222-8222-222222222222";
  const run2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

  try {
    // 1. Seed id1=500, crash right after step 0 (hold)
    await client.seedAccount({ accountId: id1, balance: 500 });
    let crashed = false;
    try {
      await client.runTransferSaga({ accountId: id1, amount: 200, failFlag: 0, runId: run1, crashAfterStep: "hold" });
    } catch (e: any) {
      crashed = String(e.message).includes("503");
    }
    if (!crashed) throw new Error("Expected 503 WORKFLOW_CRASH_SIMULATED");

    const midState = await client.getWorkflowRun(run1);
    if (midState.run.status !== "running" || midState.steps.length !== 1 || midState.steps[0].status !== "completed") {
      throw new Error("Unexpected mid-crash state: " + JSON.stringify(midState));
    }
    const midAcc = await db("accounts").where({ id: id1 }).first();
    if (Number(midAcc.balance) !== 300 || Number(midAcc.held) !== 200) {
      throw new Error("Expected held funds preserved mid-crash: " + JSON.stringify(midAcc));
    }

    // 2. Resume via worker endpoint -> must skip HoldFunds and complete FinalizeCharge cleanly
    const resSummary = await client.resumeWorkflows();
    if (resSummary.resumed !== 1 || resSummary.completed !== 1) {
      throw new Error("Expected 1 resumed & completed: " + JSON.stringify(resSummary));
    }
    const doneState = await client.getWorkflowRun(run1);
    if (doneState.run.status !== "completed") {
      throw new Error("Expected completed run after resume: " + JSON.stringify(doneState));
    }
    const finalAcc1 = await db("accounts").where({ id: id1 }).first();
    if (Number(finalAcc1.balance) !== 300 || Number(finalAcc1.held) !== 0) {
      throw new Error("HoldFunds must NOT replay on resume! Got: " + JSON.stringify(finalAcc1));
    }

    // 3. Seed id2=500 with failFlag=1, crash after hold, then resume -> must LIFO-compensate ReleaseHold!
    await client.seedAccount({ accountId: id2, balance: 500 });
    try {
      await client.runTransferSaga({ accountId: id2, amount: 200, failFlag: 1, runId: run2, crashAfterStep: "hold" });
    } catch {}
    const resFail = await client.resumeWorkflows();
    if (resFail.compensated !== 1) {
      throw new Error("Expected 1 compensated on resumed failure: " + JSON.stringify(resFail));
    }
    const compState = await client.getWorkflowRun(run2);
    if (compState.run.status !== "compensated" || compState.steps[0].status !== "compensated") {
      throw new Error("Expected compensated status in DB: " + JSON.stringify(compState));
    }
    const finalAcc2 = await db("accounts").where({ id: id2 }).first();
    if (Number(finalAcc2.balance) !== 500 || Number(finalAcc2.held) !== 0) {
      throw new Error("Expected ReleaseHold to restore balance=500, held=0, got: " + JSON.stringify(finalAcc2));
    }

    console.log(JSON.stringify({ ok: true }));
  } finally {
    srv.close();
  }
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
""",
            encoding="utf-8",
        )
        tsx_bin = TSCHECK / "node_modules" / ".bin" / ("tsx.cmd" if os.name == "nt" else "tsx")
        cmd = [str(tsx_bin), str(driver)] if tsx_bin.exists() else [npx_bin, "tsx", str(driver)]
        run_res = subprocess.run(
            cmd,
            cwd=workdir,
            env={**os.environ, "LX_STATE_FILE": str(tmp_path / "durable_state.json")},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert run_res.returncode == 0, run_res.stdout + run_res.stderr
        assert json.loads(run_res.stdout.strip().splitlines()[-1])["ok"] is True
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


@pytest.mark.skipif(
    not os.environ.get("LX_DATABASE_URL")
    or shutil.which("npx") is None
    or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck pg dependencies required",
)
def test_durable_workflow_live_postgres_16(tmp_path: Path) -> None:
    proj = tmp_path / "durable_pg"
    proj.mkdir()
    (proj / "main.lx").write_text(_durable_workflow_lx(), encoding="utf-8")
    dist_dir = tmp_path / "dist"
    brep = build_project(proj, dist_dir)
    assert not brep.halted, brep.diagnostics

    workdir = TSCHECK / "generated" / "v08_durable_pg"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        for fname in ("schema.sql", "routers.ts", "server.ts", "auth.ts", "client.ts", "infrastructure.ts"):
            (workdir / fname).write_text((dist_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
        driver = workdir / "pg_durable_driver.ts"
        driver.write_text(
            """import fs from "node:fs";
import path from "node:path";
import { db } from "./infrastructure";
import { createApp } from "./server";
import { createClient } from "./client";

async function main() {
  await db.raw("DROP TABLE IF EXISTS lx_workflow_steps, lx_workflow_runs, accounts CASCADE;");
  const ddl = fs.readFileSync(path.join(__dirname, "schema.sql"), "utf8");
  await db.raw(ddl);

  const app = createApp();
  const srv = app.listen(0);
  const addr = srv.address() as any;
  const client = createClient({ baseUrl: `http://127.0.0.1:${addr.port}` });
  const id1 = "11111111-1111-4111-8111-111111111111";
  const run1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  try {
    await client.seedAccount({ accountId: id1, balance: 500 });
    try {
      await client.runTransferSaga({ accountId: id1, amount: 200, failFlag: 0, runId: run1, crashAfterStep: "hold" });
    } catch {}
    const res = await client.resumeWorkflows();
    if (res.resumed !== 1 || res.completed !== 1) {
      throw new Error("PG16 expected 1 resumed & completed: " + JSON.stringify(res));
    }
    const row = await db("accounts").where({ id: id1 }).first();
    if (Number(row.balance) !== 300 || Number(row.held) !== 0) {
      throw new Error("PG16 unexpected balance: " + JSON.stringify(row));
    }
    console.log(JSON.stringify({ ok: true }));
  } finally {
    srv.close();
    await db.destroy();
  }
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
""",
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        run_res = subprocess.run(
            [npx_bin, "tsx", str(driver)],
            cwd=workdir,
            env={**os.environ, "DATABASE_URL": os.environ["LX_DATABASE_URL"]},
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert run_res.returncode == 0, run_res.stdout + run_res.stderr
        assert json.loads(run_res.stdout.strip().splitlines()[-1])["ok"] is True
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
