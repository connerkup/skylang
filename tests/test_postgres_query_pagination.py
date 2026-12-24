"""Exercise generated cursor queries through HTTP against PostgreSQL."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from skylang.loom.compile import compile_source
from test_query_pagination import PAGE_SPEC


TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"


@pytest.mark.skipif(
    not os.environ.get("LX_DATABASE_URL")
    or not shutil.which("npx")
    or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck dependencies are required",
)
def test_keyset_pages_across_ties_tenants_and_concurrent_inserts():
    spec = PAGE_SPEC.replace(
        "  query ListEntries",
        """  query ByPriority(requester: User) -> Page<Entry, 3> {
    rows = Db.where(Entry, row => row.tenantId == requester.tenantId, order_by: [priority desc, id asc])
    return rows
  }
  query ListEntries""",
    )
    result = compile_source(spec, run_surfaces=False, use_cache=False)
    assert not result.halted, result.diagnostics
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="pg_query_pagination_", dir=generated) as tmp:
        workdir = Path(tmp)
        (workdir / "schema.sql").write_text(result.emissions["sql"], encoding="utf-8")
        (workdir / "typescript.ts").write_text(result.emissions["typescript"], encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            """import knex from "knex";
export const schema = "query_pagination_" + process.pid;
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
import { byPriorityRouter, listEntriesRouter } from "./typescript";

const tenant = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const other = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const id = (n: number) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const timestamp = (micros: number) => "2026-01-01T00:00:00." + String(micros).padStart(6, "0") + "Z";
const entry = (n: number, micros: number, priority: number | null, tenantId = tenant) =>
  ({ id: id(n), posted_at: timestamp(micros), priority, tenant_id: tenantId });
const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");

const app = express();
app.use((req, res, next) => {
  res.locals.__skylangPrincipal = { tenantId: req.header("x-tenant") ?? tenant };
  next();
});
app.use(listEntriesRouter, byPriorityRouter);

async function page(cursor: string | null = null, limit?: number, path = "/listentries", actor = tenant) {
  const query = { ...(cursor === null ? {} : { cursor }), ...(limit === undefined ? {} : { limit }) };
  const { body } = await request(app).get(path).set("x-tenant", actor).query(query).expect(200);
  assert(body.items.every((row: any) => row.tenant_id === actor));
  assert(body.items.every((row: any) => !("$cursor0" in row)));
  return body;
}

async function walk(first: any, limit: number, path?: string) {
  const ids: string[] = [];
  for (let current = first; ids.length < 20; current = await page(current.next_cursor, limit, path)) {
    ids.push(...current.items.map((row: any) => row.id));
    if (current.next_cursor === null) return ids;
    assert(current.items.length > 0);
  }
  assert.fail("pagination did not terminate");
}

async function main() {
  await db.raw("CREATE SCHEMA ??", [schema]);
  try {
    await db.raw(readFileSync("schema.sql", "utf8"));
    await db("entrys").insert([
      entry(1, 1, null), entry(2, 1, null), entry(3, 2, 1), entry(4, 3, 1), entry(5, 4, 2),
      entry(6, 0, 9, other), entry(9, 2, 9, other),
    ]);

    assert.equal((await page(null, 500)).items.length, 3);
    assert.equal((await page(null, -9)).items.length, 1);
    assert.equal((await page(null, -1e40)).items.length, 1);
    assert.equal((await page(null, 0)).items.length, 1);
    assert.equal((await page()).items.length, 3);
    const first = await page(null, 2);
    assert.deepEqual(first.items.map((row: any) => row.id), [id(2), id(1)]);
    assert.match(first.next_cursor, /^[A-Za-z0-9_-]+$/);
    assert.deepEqual(await walk(first, 2), [2, 1, 3, 4, 5].map(id));
    assert.deepEqual(await walk(await page(null, 1, "/bypriority"), 1, "/bypriority"), [1, 2, 5, 3, 4].map(id));

    const denied = await page(first.next_cursor, 3, "/listentries", other);
    assert.deepEqual(denied.items.map((row: any) => row.id), [id(9)]);
    assert.equal(denied.next_cursor, null);

    for (const cursor of [
      "", "not base64", first.next_cursor + "=", first.next_cursor + "\n",
      Buffer.from("{").toString("base64url"), Buffer.from([0xff]).toString("base64url"),
      encode({ posted_at: timestamp(1), id: id(1) }), encode([timestamp(1)]),
      encode([timestamp(1), id(1), "extra"]), encode([timestamp(1), null]),
      encode([1720000000000, id(1)]), encode([timestamp(1), "bad-uuid"]),
      encode(["2026-02-30T00:00:00.000001Z", id(1)]),
    ]) {
      const { body } = await request(app).get("/listentries").query({ cursor }).expect(400);
      assert.deepEqual(body, { error: "INVALID_CURSOR" });
    }
    const repeated = await request(app).get("/listentries?cursor=a&cursor=b").expect(400);
    assert.deepEqual(repeated.body, { error: "INVALID_CURSOR" });

    // Insert behind and ahead of the cursor from separate pool connections.
    await Promise.all([
      db("entrys").insert(entry(7, 0, 0)),
      db("entrys").insert(entry(8, 2, 0)),
    ]);
    assert.deepEqual(await walk(first, 2), [2, 1, 8, 3, 4, 5].map(id));
    assert.deepEqual(await walk(await page(null, 2), 2), [7, 2, 1, 8, 3, 4, 5].map(id));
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
