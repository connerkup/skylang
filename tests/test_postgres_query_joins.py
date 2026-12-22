"""Exercise generated FK joins against PostgreSQL."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from skylang.loom.compile import compile_source
from test_query_joins import JOIN_SPEC


TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"


@pytest.mark.skipif(
    not os.environ.get("LX_DATABASE_URL")
    or not shutil.which("npx")
    or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck dependencies are required",
)
def test_denied_fk_targets_are_null_in_postgres_results():
    res = compile_source(JOIN_SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="pg_query_joins_", dir=generated) as tmp:
        workdir = Path(tmp)
        (workdir / "schema.sql").write_text(res.emissions["sql"], encoding="utf-8")
        (workdir / "typescript.ts").write_text(res.emissions["typescript"], encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            """import knex from "knex";
export const schema = `query_joins_${process.pid}`;
export const db = knex({
  client: "pg",
  connection: process.env.LX_DATABASE_URL,
  searchPath: [schema],
});
""",
            encoding="utf-8",
        )
        (workdir / "driver.ts").write_text(
            """import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { db, schema } from "./infrastructure";
import { findOrdersRouterExecute } from "./typescript";

const tenant = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const otherTenant = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const allowed = "11111111-1111-4111-8111-111111111111";
const wrongTenant = "22222222-2222-4222-8222-222222222222";
const disabled = "33333333-3333-4333-8333-333333333333";
const orderA = "44444444-4444-4444-8444-444444444444";
const orderB = "55555555-5555-4555-8555-555555555555";
const hiddenOrder = "66666666-6666-4666-8666-666666666666";

async function main() {
  await db.raw("CREATE SCHEMA ??", [schema]);
  try {
    await db.raw(readFileSync("schema.sql", "utf8"));
    const publicCustomer = { id: allowed, tenant_id: tenant, enabled: true, private_note: "visible" };
    await db("joincustomers").insert([
      publicCustomer,
      { id: wrongTenant, tenant_id: otherTenant, enabled: true, private_note: "other tenant secret" },
      { id: disabled, tenant_id: tenant, enabled: false, private_note: "disabled secret" },
    ]);
    await db("joinorders").insert([
      { id: orderA, tenant_id: tenant, customer: allowed, backup: wrongTenant },
      { id: orderB, tenant_id: tenant, customer: disabled, backup: null },
      { id: hiddenOrder, tenant_id: otherTenant, customer: allowed, backup: null },
    ]);

    const { body } = await findOrdersRouterExecute({ requester: { tenantId: tenant } });
    const rows = JSON.parse(JSON.stringify(body)).sort((a: any, b: any) => a.id.localeCompare(b.id));
    assert.deepEqual(rows, [
      { id: orderA, tenant_id: tenant, customer: allowed, backup: wrongTenant,
        included: { customer: publicCustomer, backup: null } },
      { id: orderB, tenant_id: tenant, customer: disabled, backup: null,
        included: { customer: null, backup: null } },
    ]);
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
