"""Live PostgreSQL 16 integration test for PR 4: `skylang build` + migrate.ts + server.ts + outbox_worker.ts.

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

from skylang.build import build_project

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"
DATABASE_URL = os.environ.get("LX_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL
    or shutil.which("npx") is None
    or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck dependencies are required",
)


def test_build_migrates_and_serves_against_postgres_16(tmp_path: Path):
    proj = tmp_path / "pg_proj"
    proj.mkdir()
    (proj / "batch_calc.z").write_text(
        """module pg.calc

pub fn scale_qty(qty: i64, mult: i64) -> i64
  requires qty >= 1 && qty <= 1000 && mult >= 1 && mult <= 100
  ensures result >= qty && result <= 100000
{
  return qty * mult;
}
""",
        encoding="utf-8",
    )
    (proj / "main.lx").write_text(
        """system PgBuildSys {
  principal Operator {
    userId: UUID
    tenantId: UUID
  }

  forge Calc from "./batch_calc.z" {
    fn scale_qty(qty: Int, mult: Int) -> Int
      requires qty >= 1 && qty <= 1000 && mult >= 1 && mult <= 100
      ensures result >= qty && result <= 100000
  }

  entity BuildOrder {
    id: UUID
    tenantId: UUID
    scaledQty: Int
    invariant PosScaled: scaledQty >= 1
  }

  store Db: Relational<BuildOrder>
  stream OutboxEvents: EventQueue<BuildOrder>

  policy TenantScope on BuildOrder: actor.tenantId == row.tenantId

  contract PlaceBuildOrder(requestId: UUID, actor: Operator, tenantId: UUID, qty: Int, mult: Int) {
    guarantee: ExactlyOnce, Atomic
    idempotency: requestId
    onExecute {
      ensure actor.tenantId == tenantId else reject("TENANT_MISMATCH")
      ensure qty >= 1 && qty <= 1000 && mult >= 1 && mult <= 100 else reject("BAD_BOUNDS")
      let scaled = Calc.scale_qty(qty, mult)
      o = BuildOrder(id: UUID.generate(), tenantId: tenantId, scaledQty: scaled)
      Db.save(o)
      OutboxEvents.emit(o)
    }
  }

  query FetchOrders(actor: Operator, tenantId: UUID) -> List<BuildOrder, 20> {
    ensure actor.tenantId == tenantId else reject("TENANT_MISMATCH")
    rows = Db.where(BuildOrder, row => row.tenantId == tenantId, limit: 20)
    return rows
  }
}
""",
        encoding="utf-8",
    )

    out_dir = tmp_path / "pg_dist"
    rep = build_project(proj, out_dir)
    assert not rep.halted, rep.diagnostics

    gen_dir = TSCHECK / "generated" / "pg_build_test"
    if gen_dir.exists():
        shutil.rmtree(gen_dir)
    shutil.copytree(out_dir, gen_dir)

    driver = '''import * as http from "node:http";
import { Client } from "pg";
import { runMigrations } from "./migrate";
import { createApp, signJwtHs256 } from "./server";
import { createClient, SkyLangApiError } from "./client";
import { db, sentMessages, closeDb } from "./infrastructure";
import { drainOutboxOnce } from "./outbox_worker";

async function main() {
  const dbUrl = process.env.DATABASE_URL!;
  const admin = new Client({ connectionString: dbUrl });
  await admin.connect();
  try {
    await admin.query("DROP TABLE IF EXISTS lx_outbox, lx_inbox, lx_contract_executions, buildorders, _skylang_migrations CASCADE;");
  } finally {
    await admin.end();
  }

  const first = await runMigrations(dbUrl, __dirname + "/migrations");
  const second = await runMigrations(dbUrl, __dirname + "/migrations");
  if (first.length !== 1 || first[0] !== "0001_initial.sql" || second.length !== 0) {
    throw new Error("unexpected migration runs: " + JSON.stringify({ first, second }));
  }

  const secret = "pg-test-secret";
  const app = createApp({ jwtSecret: secret });
  const srv = http.createServer(app);
  await new Promise<void>((resolve) => srv.listen(0, "127.0.0.1", () => resolve()));
  const addr = srv.address() as { port: number };
  const baseUrl = `http://127.0.0.1:${addr.port}`;

  const tenantA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const userA = "11111111-1111-4111-8111-111111111111";
  let token: string | null = null;
  const client = createClient({ baseUrl, getToken: () => token });

  try {
    const h = await client.health();
    if (!h.ok) throw new Error("health not ok");

    let unauth = 0;
    try {
      await client.placeBuildOrder({
        requestId: "12121212-1212-4121-8121-121212121212",
        tenantId: tenantA,
        qty: 7,
        mult: 6,
      });
    } catch (e) {
      if (e instanceof SkyLangApiError) unauth = e.status;
    }
    if (unauth !== 401) throw new Error("expected 401, got " + unauth);

    token = signJwtHs256({ userId: userA, tenantId: tenantA }, secret);
    const created = await client.placeBuildOrder({
      requestId: "13131313-1313-4131-8131-131313131313",
      tenantId: tenantA,
      qty: 7,
      mult: 6,
    });
    if (!created) throw new Error("empty create response");

    const fetched = await client.fetchOrders({ tenantId: tenantA });
    const rows = Array.isArray(fetched) ? fetched : fetched.rows;
    if (!Array.isArray(rows) || rows.length !== 1 || rows[0].scaled_qty !== 42) {
      throw new Error("unexpected PG rows: " + JSON.stringify(fetched));
    }

    const drained = await drainOutboxOnce(db);
    if (drained !== 1 || sentMessages.length < 1) {
      throw new Error("outbox drain failed: " + JSON.stringify({ drained, len: sentMessages.length }));
    }

    console.log(JSON.stringify({ ok: true, drained, scaled: rows[0].scaled_qty }));
  } finally {
    srv.close();
    await closeDb();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
'''
    (gen_dir / "pg_driver.ts").write_text(driver, encoding="utf-8")
    env = dict(os.environ)
    env["DATABASE_URL"] = DATABASE_URL
    npx_bin = shutil.which("npx") or "npx"
    proc = subprocess.run(
        [npx_bin, "--prefix", str(TSCHECK), "tsx", str(gen_dir / "pg_driver.ts")],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"pg_driver failed:\n{proc.stdout}\n{proc.stderr}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload == {"ok": True, "drained": 1, "scaled": 42}
