"""Tests for Wave 3: bounded quantifiers (forall/exists/sum/count) and checked indexing."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

SPEC = """system QuantDemo {
  record AllocItem {
    reqQty: Int
    priority: Int
  }

  entity Pool {
    id: UUID
    capacity: Int
    allocated: Int
    invariant Bounds: allocated >= 0 && allocated <= capacity && capacity <= 10000
  }
  store Db: Relational<Pool>

  contract BatchAlloc(poolId: UUID, items: List<AllocItem, 4>) {
    guarantee: Atomic
    ensures pool.allocated <= pool.capacity
    onExecute {
      pool = Db.get(Pool, poolId) else reject("NF")
      ensure items.length >= 1 && items.length <= 4 else reject("BAD_LEN")
      ensure forall(items, it => it.reqQty >= 1 && it.reqQty <= 100) else reject("BAD_QTY")
      ensure exists(items, it => it.priority >= 1) else reject("NO_PRIO")
      let highCount: Int = count(items, it => it.priority >= 5)
      ensure highCount <= 4 else reject("TOO_MANY_HIGH")
      let total: Int = sum(items, it => it.reqQty)
      let firstQty: Int = items[0].reqQty
      ensure firstQty >= 1 else reject("BAD_FIRST")
      ensure total <= pool.capacity - pool.allocated else reject("OVER_CAP")
      pool.allocated += total
      Db.save(pool)
    }
  }
}
"""


def test_quantifiers_and_checked_indexing_verify_and_emit():
    res = compile_source(SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    ts = res.emissions["typescript"]
    assert ".every(" in ts
    assert ".some(" in ts
    assert ".reduce(" in ts
    assert "(items[0]).reqQty" in ts


def test_unchecked_array_index_and_quantifier_overflow_fail_closed():
    bad_idx0 = SPEC.replace(
        'ensure items.length >= 1 && items.length <= 4 else reject("BAD_LEN")',
        'ensure items.length >= 0 && items.length <= 4 else reject("BAD_LEN")',
    ).replace(
        '      ensure exists(items, it => it.priority >= 1) else reject("NO_PRIO")\n',
        "",
    )
    r_idx0 = compile_source(bad_idx0, run_surfaces=False, use_cache=False)
    assert r_idx0.halted is True
    assert any(o.invariant == "array_bounds" and o.status == "sat" for o in r_idx0.verify.obligations)

    bad_idx1 = SPEC.replace("items[0].reqQty", "items[1].reqQty")
    r_idx1 = compile_source(bad_idx1, run_surfaces=False, use_cache=False)
    assert r_idx1.halted is True
    assert any(o.invariant == "array_bounds" and o.status == "sat" for o in r_idx1.verify.obligations)

    bad_sum_cap = SPEC.replace(
        'ensure forall(items, it => it.reqQty >= 1 && it.reqQty <= 100) else reject("BAD_QTY")',
        'ensure forall(items, it => it.reqQty >= 1) else reject("BAD_QTY")',
    )
    r_ov = compile_source(bad_sum_cap, run_surfaces=False, use_cache=False)
    assert r_ov.halted is True
    assert any(o.invariant == "overflow" and o.status == "sat" for o in r_ov.verify.obligations)


def test_where_entity_list_quantifier_and_indexing_uses_snake_case():
    spec = """system WhereQuantDemo {
  entity Hold {
    id: UUID
    poolId: ref<Pool>
    heldAmount: Int
    invariant Pos: heldAmount >= 0 && heldAmount <= 1000
  }
  entity Pool {
    id: UUID
    reservedTotal: Int
    invariant NonNeg: reservedTotal >= 0 && reservedTotal <= 10000
  }
  store Db: Relational<Hold, Pool>

  contract SyncPool(poolId: UUID) {
    guarantee: Atomic
    onExecute {
      pool = Db.get(Pool, poolId) else reject("NF")
      rows = Db.where(Hold, h => h.poolId == poolId, limit: 4)
      ensure rows.length >= 1 else reject("EMPTY")
      let firstHeld: Int = rows[0].heldAmount
      ensure firstHeld >= 0 else reject("BAD_FIRST")
      let totalHeld: Int = sum(rows, r => r.heldAmount)
      pool.reservedTotal = totalHeld
      Db.save(pool)
    }
  }
}
"""
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    ts = res.emissions["typescript"]
    assert "(rows[0]).held_amount" in ts
    assert "r.held_amount" in ts


def test_quantifiers_execute_in_node_memory_runtime():
    if shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir():
        pytest.skip("tooling/tscheck Node dependencies are required")

    res = compile_source(SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    ts = res.emissions["typescript"]

    workdir = TSCHECK / "generated" / "wave3_quantifiers_runtime"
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
import { resetMemoryDb, seedTable, dumpTable } from "./infrastructure";
import { batchAllocRouterExecute } from "./typescript";

const P = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";

async function main() {
  resetMemoryDb();
  seedTable("pools", [{ id: P, capacity: 100, allocated: 10 }]);

  await batchAllocRouterExecute({
    poolId: P,
    items: [{ reqQty: 15, priority: 5 }, { reqQty: 25, priority: 2 }],
  });
  assert.equal(dumpTable("pools")[0].allocated, 50);

  await assert.rejects(
    () => batchAllocRouterExecute({ poolId: P, items: [{ reqQty: 0, priority: 5 }] }),
    (err: any) => err.status === 400 && err.code === "BAD_QTY",
  );
  await assert.rejects(
    () => batchAllocRouterExecute({ poolId: P, items: [{ reqQty: 10, priority: 0 }] }),
    (err: any) => err.status === 400 && err.code === "NO_PRIO",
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
