"""Compiler and live PostgreSQL 16 coverage for OR, NOT, bare Bool, and row-column Db.where predicates."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from skylang.loom.compile import compile_source

TSCHECK = Path(__file__).resolve().parents[1] / "tooling" / "tscheck"

SPEC = """system WorkQueue {
  principal User {
    tenantId: UUID
  }

  entity Owner {
    id: UUID
    tenantId: UUID
    name: String
  }

  entity Task {
    id: UUID
    tenantId: UUID
    ownerId: ref<Owner>
    status: Enum(Pending, Failed, Done, Cancelled, Rejected)
    signedCount: Int
    requiredSigners: Int
    archived: Bool
    isPublic: Bool
    invariant signer_bounds: requiredSigners >= 1 && signedCount >= 0 && signedCount <= requiredSigners
  }

  store Db: Relational<Owner, Task>

  policy OwnerRead on read Owner: row.tenantId == actor.tenantId
  policy TaskRead on read Task: row.tenantId == actor.tenantId || row.isPublic == true

  query ActionableTasks(requester: User) -> List<Task, 16> ensures result.length <= 16 {
    rows = Db.where(
      Task,
      row => row.tenantId == requester.tenantId && (row.status == Pending || row.status == Failed),
      limit: 16
    )
    return rows
  }

  query ActivePublicOrOwn(requester: User) -> List<Task, 16> ensures result.length <= 16 {
    rows = Db.where(
      Task,
      row => (row.tenantId == requester.tenantId || row.isPublic) && !row.archived && !(row.status == Cancelled || row.status == Rejected),
      limit: 16
    )
    return rows
  }

  query IncompleteTasks(requester: User) -> List<Task, 16> ensures result.length <= 16 {
    rows = Db.where(
      Task,
      row => row.tenantId == requester.tenantId && row.signedCount < row.requiredSigners,
      limit: 16
    )
    return rows
  }

  query JoinedActionable(requester: User) -> List<Task, 16> ensures result.length <= 16 {
    rows = Db.where(
      Task,
      row => row.tenantId == requester.tenantId && (row.status == Pending || row.status == Failed),
      limit: 16,
      include: [ownerId]
    )
    return rows
  }
}
"""


def test_where_or_not_bool_and_column_comparisons_compile_and_emit_knex():
    res = compile_source(SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, (res.diagnostics, res.verify.obligations)
    ts = res.emissions["typescript"]
    assert '.where(function (this: any) { this.where("status", "=", \'Pending\').orWhere("status", "=", \'Failed\'); })' in ts
    assert '.where("archived", "=", false)' in ts
    assert '.orWhere("is_public", "=", true)' in ts
    assert '.whereNot(function (this: any) { this.where(function (this: any) { this.where("status", "=", \'Cancelled\').orWhere("status", "=", \'Rejected\'); }); })' in ts
    assert '.whereRaw("?? < ??", ["signed_count", "required_signers"])' in ts
    assert 'this.where("$base.status", "=", \'Pending\').orWhere("$base.status", "=", \'Failed\')' in ts


def test_where_or_preserves_rls_soundness():
    unsafe = SPEC.replace(
        "row => row.tenantId == requester.tenantId && (row.status == Pending || row.status == Failed)",
        "row => row.tenantId == requester.tenantId || row.status == Pending",
    )
    res = compile_source(unsafe, run_surfaces=False, use_cache=False)
    assert res.halted
    assert any(ob.invariant == "policy.TaskRead" and ob.status == "sat" for ob in res.verify.obligations), res.verify.obligations


def test_where_nested_and_inside_or_parenthesizes_precedence():
    nested = SPEC.replace(
        "row => row.tenantId == requester.tenantId && (row.status == Pending || row.status == Failed)",
        "row => row.tenantId == requester.tenantId && ((row.status == Pending && !row.archived) || row.status == Failed)",
    )
    res = compile_source(nested, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    ts = res.emissions["typescript"]
    assert (
        '.where(function (this: any) { this.where(function (this: any) { '
        'this.where("status", "=", \'Pending\').where("archived", "=", false); })'
        '.orWhere("status", "=", \'Failed\'); })'
    ) in ts


@pytest.mark.skipif(
    not os.environ.get("LX_DATABASE_URL")
    or not shutil.which("npx")
    or not (TSCHECK / "node_modules" / "pg").is_dir(),
    reason="LX_DATABASE_URL and tooling/tscheck dependencies are required",
)
def test_where_or_not_bool_and_column_comparisons_live_postgres_16():
    res = compile_source(SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    generated = TSCHECK / "generated"
    generated.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="pg_where_pred_", dir=generated) as tmp:
        workdir = Path(tmp)
        (workdir / "schema.sql").write_text(res.emissions["sql"], encoding="utf-8")
        (workdir / "typescript.ts").write_text(res.emissions["typescript"], encoding="utf-8")
        (workdir / "infrastructure.ts").write_text(
            """import knex from "knex";
export const schema = "where_pred_" + process.pid;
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
import {
  actionableTasksRouter,
  activePublicOrOwnRouter,
  incompleteTasksRouter,
  joinedActionableRouter,
} from "./typescript";

const tA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const tB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const oA = "11111111-1111-4111-8111-111111111111";
const oB = "22222222-2222-4222-8222-222222222222";
const id = (n: number) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");

const app = express();
app.use((req, res, next) => {
  res.locals.__skylangPrincipal = { tenantId: req.header("x-tenant") ?? tA };
  next();
});
app.use(actionableTasksRouter, activePublicOrOwnRouter, incompleteTasksRouter, joinedActionableRouter);

async function main() {
  await db.raw("CREATE SCHEMA ??", [schema]);
  try {
    await db.raw(readFileSync("schema.sql", "utf8"));
    await db("owners").insert([
      { id: oA, tenant_id: tA, name: "Alpha" },
      { id: oB, tenant_id: tB, name: "Beta" },
    ]);
    await db("tasks").insert([
      { id: id(1), tenant_id: tA, owner_id: oA, status: "Pending", signed_count: 1, required_signers: 2, archived: false, is_public: false },
      { id: id(2), tenant_id: tA, owner_id: oA, status: "Failed", signed_count: 2, required_signers: 2, archived: true, is_public: false },
      { id: id(3), tenant_id: tA, owner_id: oA, status: "Done", signed_count: 1, required_signers: 1, archived: false, is_public: false },
      { id: id(4), tenant_id: tA, owner_id: oA, status: "Cancelled", signed_count: 0, required_signers: 2, archived: false, is_public: false },
      { id: id(5), tenant_id: tB, owner_id: oB, status: "Pending", signed_count: 0, required_signers: 2, archived: false, is_public: true },
      { id: id(6), tenant_id: tB, owner_id: oB, status: "Rejected", signed_count: 0, required_signers: 1, archived: false, is_public: true },
      { id: id(7), tenant_id: tB, owner_id: oB, status: "Pending", signed_count: 0, required_signers: 1, archived: false, is_public: false },
    ]);

    const getIds = async (path: string) => {
      const { body } = await request(app).get(path).set("x-tenant", tA).expect(200);
      return body.map((r: any) => r.id).sort();
    };

    assert.deepEqual(await getIds("/actionabletasks"), [id(1), id(2)]);
    assert.deepEqual(await getIds("/activepublicorown"), [id(1), id(3), id(5)]);
    assert.deepEqual(await getIds("/incompletetasks"), [id(1), id(4)]);

    const { body: joined } = await request(app).get("/joinedactionable").set("x-tenant", tA).expect(200);
    assert.deepEqual(joined.map((r: any) => r.id).sort(), [id(1), id(2)]);
    assert(joined.every((r: any) => r.included?.ownerId?.name === "Alpha"));
  } finally {
    await db.raw("DROP SCHEMA ?? CASCADE", [schema]);
    await db.destroy();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
""",
            encoding="utf-8",
        )
        npx = shutil.which("npx") or "npx.cmd"
        proc = subprocess.run(
            [npx, "--no-install", "tsx", str(workdir / "driver.ts")],
            cwd=workdir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
