"""Tests for Wave 5: verified query ensures postconditions and read-policy Z3 proof discharge."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

QUERY_SPEC = """system QueryDemo {
  principal User {
    id: UUID
    tenantId: UUID
  }

  entity Account {
    id: UUID
    tenantId: UUID
    balance: Int
    limit: Int
    invariant Bounds: balance >= 0 && balance <= limit && limit <= 10000
  }
  store Db: Relational<Account>

  policy TenantRead on read Account: row.tenantId == actor.tenantId

  query Available(actor: User, accountId: UUID) -> Int
    ensures result >= 0 && result <= 10000
  {
    acc = Db.get(Account, accountId) else reject("NF")
    ensure acc.tenantId == actor.tenantId else reject("FORBIDDEN")
    if (acc.limit > acc.balance) {
      return acc.limit - acc.balance
    } else {
      return 0
    }
  }

  query FetchAccount(actor: User, accountId: UUID) -> Account
    ensures result.tenantId == actor.tenantId
  {
    acc = Db.get(Account, accountId) else reject("NF")
    ensure acc.tenantId == actor.tenantId else reject("FORBIDDEN")
    return acc
  }
}
"""


def test_verified_queries_ensures_and_read_policy():
    res = compile_source(QUERY_SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    assert any(o.contract == "Available" and o.invariant == "ensures.0" and o.status == "unsat" for o in res.verify.obligations)
    assert any(o.contract == "Available" and o.invariant == "policy.TenantRead" and o.status == "unsat" for o in res.verify.obligations)
    assert any(o.contract == "FetchAccount" and o.invariant == "ensures.0" and o.status == "unsat" for o in res.verify.obligations)


def test_query_ensures_violation_and_missing_read_policy_fail_closed():
    bad_ens = QUERY_SPEC.replace("ensures result >= 0 && result <= 10000", "ensures result >= 1 && result <= 10000")
    r_ens = compile_source(bad_ens, run_surfaces=False, use_cache=False)
    assert r_ens.halted is True
    assert any(o.contract == "Available" and o.invariant == "ensures.0" and o.status == "sat" for o in r_ens.verify.obligations)

    no_pol_guard = QUERY_SPEC.replace(
        '    ensure acc.tenantId == actor.tenantId else reject("FORBIDDEN")\n',
        "",
        1,
    )
    r_pol = compile_source(no_pol_guard, run_surfaces=False, use_cache=False)
    assert r_pol.halted is True
    assert any(o.contract == "Available" and o.invariant == "policy.TenantRead" and o.status == "sat" for o in r_pol.verify.obligations)

    no_principal = QUERY_SPEC.replace(
        "query Available(actor: User, accountId: UUID) -> Int",
        "query Available(accountId: UUID) -> Int",
    ).replace(
        '    ensure acc.tenantId == actor.tenantId else reject("FORBIDDEN")\n',
        "",
        1,
    )
    r_np = compile_source(no_principal, run_surfaces=False, use_cache=False)
    assert r_np.halted is True
    assert any(o.contract == "Available" and o.invariant == "policy.TenantRead" and o.status == "sat" for o in r_np.verify.obligations)


def test_query_missing_return_path_rejected_at_lowering():
    bad_ret = """system MissingRetDemo {
  entity Item {
    id: UUID
    qty: Int
    invariant NonNeg: qty >= 0 && qty <= 100
  }
  store Db: Relational<Item>

  query CheckQty(itemId: UUID) -> Int {
    it = Db.get(Item, itemId) else reject("NF")
    if (it.qty > 0) {
      return it.qty
    }
  }
}
"""
    res = compile_source(bad_ret, run_surfaces=False, use_cache=False)
    assert res.halted is True
    assert any("return a value on all execution paths" in str(d.get("message", "")) for d in res.diagnostics)


def test_pythonic_query_with_ensures_verifies():
    py_spec = """system PyQueryDemo:
  entity Bucket:
    id: UUID
    cap: Int
    used: Int
    invariant Bounds: used >= 0 and used <= cap and cap <= 1000
  store Db: Relational<Bucket>

  query Remaining(bucketId: UUID) -> Int:
    ensures result >= 0 and result <= 1000
    b = Db.get(Bucket, bucketId) else "NF"
    return b.cap - b.used
"""
    res = compile_source(py_spec, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    assert any(o.contract == "Remaining" and o.invariant == "ensures.0" and o.status == "unsat" for o in res.verify.obligations)


def test_query_executes_branching_returns_in_node_memory_runtime():
    if shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir():
        pytest.skip("tooling/tscheck Node dependencies are required")

    res = compile_source(QUERY_SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    ts = res.emissions["typescript"]

    workdir = TSCHECK / "generated" / "wave5_query_runtime"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    try:
        (workdir / "infrastructure.ts").write_text(
            'export { db, eventQueue, resetMemoryDb, seedTable, dumpTable, sentMessages } from "../../memory_runtime";\n',
            encoding="utf-8",
        )
        (workdir / "typescript.ts").write_text(ts, encoding="utf-8")
        (workdir / "driver.ts").write_text(
            """
import assert from "node:assert/strict";
import { resetMemoryDb, seedTable } from "./infrastructure";
import { availableRouterExecute, fetchAccountRouterExecute } from "./typescript";

const T1 = "11111111-1111-4111-8111-111111111111";
const T2 = "22222222-2222-4222-8222-222222222222";
const U1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const A1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const A2 = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";

async function main() {
  resetMemoryDb();
  seedTable("accounts", [
    { id: A1, tenant_id: T1, balance: 300, limit: 1000 },
    { id: A2, tenant_id: T1, balance: 500, limit: 500 },
  ]);

  const r1 = await availableRouterExecute({ actor: { id: U1, tenantId: T1 }, accountId: A1 });
  assert.equal(r1.body, 700);
  const r2 = await availableRouterExecute({ actor: { id: U1, tenantId: T1 }, accountId: A2 });
  assert.equal(r2.body, 0);
  const acc = await fetchAccountRouterExecute({ actor: { id: U1, tenantId: T1 }, accountId: A1 });
  assert.equal(acc.body.balance, 300);

  await assert.rejects(
    () => availableRouterExecute({ actor: { id: U1, tenantId: T2 }, accountId: A1 }),
    (err: any) => err.status === 400 && err.code === "FORBIDDEN",
  );
  console.log(JSON.stringify({ ok: true }));
}

main().catch((e) => { console.error(e); process.exit(1); });
""",
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        proc = subprocess.run(
            [npx_bin, "ts-node", "--transpile-only", "driver.ts"],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert json.loads(proc.stdout.strip().splitlines()[-1]) == {"ok": True}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
