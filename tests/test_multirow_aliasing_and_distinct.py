"""Tests for Wave 1: multi-row PK congruence, dependent-lookup aliasing guard, and distinct(...)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.loom.compile import compile_source
from skylang.loom.emitters.sql import emit_sql
from skylang.loom.parser import parse_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

SPEC = """system AliasingProbe {
  entity Node {
    id: UUID
    peerId: UUID
    score: Int
    invariant ScoreBounds: score >= 0 && score <= 1000
    invariant ValidSelf: distinct(id, peerId) || score >= 0
  }
  store Db: Relational<Node>

  contract CheckCongruence(aId: UUID, bId: UUID) {
    guarantee: Atomic
    ensures (aId != bId) || (a.score == b.score)
    onExecute {
      a = Db.get(Node, aId) else reject("A_NF")
      b = Db.get(Node, bId) else reject("B_NF")
      ensure a.score >= 0 else reject("NEG")
    }
  }

  contract DistinctThree(aId: UUID, bId: UUID, cId: UUID, delta: Int) {
    guarantee: Atomic
    onExecute {
      ensure distinct(aId, bId, cId) else reject("NOT_DISTINCT")
      ensure delta >= 1 && delta <= 100 else reject("BAD_DELTA")
      a = Db.get(Node, aId) else reject("A_NF")
      b = Db.get(Node, bId) else reject("B_NF")
      c = Db.get(Node, cId) else reject("C_NF")
      ensure a.score >= delta && b.score >= delta && c.score <= 1000 - delta - delta else reject("BOUNDS")
      a.score -= delta
      b.score -= delta
      c.score += delta + delta
      Db.save(a, b, c)
    }
  }

  contract SwapWithDependent(aId: UUID, delta: Int) {
    guarantee: Atomic
    onExecute {
      ensure delta >= 1 && delta <= 100 else reject("BAD_DELTA")
      a = Db.get(Node, aId) else reject("A_NF")
      b = Db.get(Node, a.peerId) else reject("B_NF")
      ensure a.score >= delta && b.score <= 1000 - delta else reject("BOUNDS")
      a.score -= delta
      b.score += delta
      Db.save(a, b)
    }
  }
}
"""


def test_pk_congruence_and_distinct_sql_z3():
    # Use a clean invariant (without `||` needing `distinct` test separately)
    clean_sql_src = SPEC.replace(
        "invariant ValidSelf: distinct(id, peerId) || score >= 0",
        "invariant NonSelfOrPos: distinct(id, peerId, peerId) || score >= 0",
    )
    prog = parse_source(clean_sql_src)
    sql = emit_sql(prog.first_system())
    assert "<>" in sql

    res = compile_source(SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    ts = res.emissions["typescript"]
    assert "_seenMutPk_nodes" in ts
    assert "ALIASED_ROW_MUTATION" in ts
    assert "(_d0 !== _d1)" in ts
    assert "(_d0 !== _d2)" in ts
    assert "(_d1 !== _d2)" in ts


def test_distinct_arity_and_type_errors():
    bad_arity = SPEC.replace("distinct(aId, bId, cId)", "distinct(aId)")
    r1 = compile_source(bad_arity, run_surfaces=False, use_cache=False)
    assert r1.halted is True
    assert any("at least 2 arguments" in str(d.get("message", "")) for d in r1.diagnostics)

    bad_type = SPEC.replace("distinct(aId, bId, cId)", "distinct(aId, delta)")
    r2 = compile_source(bad_type, run_surfaces=False, use_cache=False)
    assert r2.halted is True
    assert any("cannot compare" in str(d.get("message", "")) for d in r2.diagnostics)


def test_dependent_lookup_aliased_mutation_rejected_at_runtime():
    if shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir():
        pytest.skip("tooling/tscheck Node dependencies are required")

    res = compile_source(SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    ts = res.emissions["typescript"]

    workdir = TSCHECK / "generated" / "wave1_aliasing_runtime"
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
import { distinctThreeRouterExecute, swapWithDependentRouterExecute } from "./typescript";

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const C = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";

async function main() {
  resetMemoryDb();
  seedTable("nodes", [
    { id: A, peer_id: A, score: 100 },
    { id: B, peer_id: C, score: 100 },
    { id: C, peer_id: B, score: 100 },
  ]);

  // 1. Dependent lookup pointing back to itself MUST reject 409 ALIASED_ROW_MUTATION
  await assert.rejects(
    () => swapWithDependentRouterExecute({ aId: A, delta: 10 }),
    (err: any) => err.status === 409 && err.code === "ALIASED_ROW_MUTATION",
  );
  // 2. Dependent lookup pointing to a distinct row succeeds
  await swapWithDependentRouterExecute({ aId: B, delta: 20 });
  const byId = new Map(dumpTable("nodes").map((r: any) => [r.id, r.score]));
  assert.equal(byId.get(A), 100);
  assert.equal(byId.get(B), 80);
  assert.equal(byId.get(C), 120);

  // 3. distinct(aId, bId, cId) rejects duplicates
  await assert.rejects(
    () => distinctThreeRouterExecute({ aId: A, bId: B, cId: A, delta: 5 }),
    (err: any) => err.status === 400 && err.code === "NOT_DISTINCT",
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
