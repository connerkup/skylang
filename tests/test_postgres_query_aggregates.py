"""Exercise generated aggregates through HTTP against PostgreSQL."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from skylang.loom.compile import compile_source
from test_query_aggregates import AGGREGATE_SPEC


TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"


@pytest.mark.skipif(
    not os.environ.get("LX_DATABASE_URL")
    or not shutil.which("npx")
    or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck dependencies are required",
)
def test_aggregates_respect_tenants_empty_sets_and_numeric_bounds():
    result = compile_source(AGGREGATE_SPEC, run_surfaces=False, use_cache=False)
    assert not result.halted, result.diagnostics
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="pg_query_aggregates_", dir=generated) as tmp:
        workdir = Path(tmp)
        (workdir / "schema.sql").write_text(result.emissions["sql"], encoding="utf-8")
        (workdir / "typescript.ts").write_text(result.emissions["typescript"], encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            """import knex from "knex";
export const schema = "query_aggregates_" + process.pid;
export const db = knex({
  client: "pg",
  connection: process.env.LX_DATABASE_URL,
  searchPath: [schema],
});
""",
            encoding="utf-8",
        )
        (workdir / "driver.ts").write_text(
            r"""import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import express from "express";
import request from "supertest";
import { db, schema } from "./infrastructure";
import { countEntriesRouter, sumEntriesRouter, minEntriesRouter, maxEntriesRouter, groupEntriesRouter } from "./typescript";

const tenant = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const other = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const empty = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const overflow = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
const entry = (n: number, category: string, amount: number, tenantId = tenant) => ({
  id: "00000000-0000-4000-8000-" + String(n).padStart(12, "0"),
  tenant_id: tenantId, category, amount,
});

const app = express();
app.use((req, res, next) => {
  res.locals.__skylangPrincipal = { tenantId: req.header("x-tenant") ?? tenant };
  next();
});
app.use(countEntriesRouter, sumEntriesRouter, minEntriesRouter, maxEntriesRouter, groupEntriesRouter);

const get = (path: string, actor: string) => request(app).get("/" + path + "entries").set("x-tenant", actor);

async function main() {
  await db.raw("CREATE SCHEMA ??", [schema]);
  try {
    await db.raw(readFileSync("schema.sql", "utf8"));
    await db("entrys").insert([
      entry(1, "a", 17), entry(2, "a", -3), entry(3, "b", 11), entry(4, "c", 7),
      entry(5, "a", -999, other), entry(6, "a", 1000, other),
    ]);
    assert.equal((await get("count", tenant).expect(200)).body, 4);
    assert.equal((await get("sum", tenant).expect(200)).body, 32);
    assert.equal((await get("min", tenant).expect(200)).body, -3);
    assert.equal((await get("max", tenant).expect(200)).body, 17);
    assert.deepEqual((await get("group", tenant).expect(200)).body, [
      { key: "a", count: 2, sum: 14 },
      { key: "b", count: 1, sum: 11 },
    ]);
    assert.equal((await get("count", other).expect(200)).body, 2);
    assert.equal((await get("sum", other).expect(200)).body, 1);

    assert.equal((await get("count", empty).expect(200)).body, 0);
    assert.equal((await get("sum", empty).expect(200)).body, 0);
    assert.equal((await get("min", empty).expect(200)).body, null);
    assert.equal((await get("max", empty).expect(200)).body, null);
    assert.deepEqual((await get("group", empty).expect(200)).body, []);

    // Every input fits Quantity. Their sum exceeds both Quantity and signed bigint.
    await db.raw(`
      INSERT INTO entrys (id, tenant_id, category, amount)
      SELECT ('11111111-1111-4111-8111-' || lpad(n::text, 12, '0'))::uuid, ?, 'a', 9007199254740991
      FROM generate_series(1, 1025) AS n
    `, [overflow]);
    assert.equal((await get("max", overflow).expect(200)).body, Number.MAX_SAFE_INTEGER);
    for (const path of ["sum", "group"]) {
      assert.deepEqual((await get(path, overflow).expect(400)).body, { error: "AGGREGATE_OVERFLOW" });
    }
    assert.equal((await get("sum", tenant).expect(200)).body, 32);
  } finally {
    await db.raw("DROP SCHEMA ?? CASCADE", [schema]);
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; }).finally(() => db.destroy());
""",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [shutil.which("npx"), "--prefix", str(TSCHECK), "tsx", "driver.ts"],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
