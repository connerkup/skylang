"""Tests for Wave 4: pairwise entity invariants with Db.where completeness and conditional partial unique indexes."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from skylang.loom.compile import compile_source
from skylang.loom.parser import ParseError, parse_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

RESERVATION_SPEC = """system BookingDemo {
  entity Reservation {
    id: UUID
    roomId: UUID
    startSlot: Int
    endSlot: Int
    invariant ValidWindow: startSlot >= 0 && endSlot > startSlot && endSlot <= 1000
    invariant NoOverlap pairwise (a, b): a.roomId != b.roomId || a.endSlot <= b.startSlot || b.endSlot <= a.startSlot
  }
  store Db: Relational<Reservation>

  contract BookRoom(roomId: UUID, startSlot: Int, endSlot: Int) {
    guarantee: Atomic
    onExecute {
      ensure startSlot >= 0 && endSlot > startSlot && endSlot <= 1000 else reject("BAD_WINDOW")
      conflicts = Db.where(Reservation, r => r.roomId == roomId && r.startSlot < endSlot && startSlot < r.endSlot, limit: 4)
      ensure conflicts.length == 0 else reject("OVERLAP")
      res = Reservation(
        id: UUID.generate(),
        roomId: roomId,
        startSlot: startSlot,
        endSlot: endSlot
      )
      Db.save(res)
    }
  }
}
"""

PARTIAL_UNIQUE_SPEC = """system MembershipDemo {
  entity Member {
    id: UUID
    tenantId: UUID
    role: String
    status: Enum(Active, Inactive)
    unique (tenantId, role) where status == Active
  }
  store Db: Relational<Member>

  contract CreateActive(tenantId: UUID, role: String) {
    guarantee: Atomic
    onExecute {
      dups = Db.where(Member, m => m.tenantId == tenantId && m.role == role && m.status == Active, limit: 4)
      ensure dups.length == 0 else reject("ALREADY_ACTIVE")
      mem = Member(
        id: UUID.generate(),
        tenantId: tenantId,
        role: role,
        status: Active
      )
      Db.save(mem)
    }
  }

  contract CreateInactive(tenantId: UUID, role: String) {
    guarantee: Atomic
    onExecute {
      mem = Member(
        id: UUID.generate(),
        tenantId: tenantId,
        role: role,
        status: Inactive
      )
      Db.save(mem)
    }
  }
}
"""


def test_pairwise_distinct_vars_required():
    bad = RESERVATION_SPEC.replace("pairwise (a, b)", "pairwise (a, a)")
    with pytest.raises(ParseError, match="distinct"):
        parse_source(bad)


def test_pairwise_invariant_proves_with_where_completeness_and_fails_without():
    res = compile_source(RESERVATION_SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    assert any(o.invariant == "NoOverlap" and o.status == "unsat" for o in res.verify.obligations)
    assert "pg_advisory_xact_lock" in res.emissions["typescript"]

    no_where = RESERVATION_SPEC.replace(
        "      conflicts = Db.where(Reservation, r => r.roomId == roomId && r.startSlot < endSlot && startSlot < r.endSlot, limit: 4)\n"
        '      ensure conflicts.length == 0 else reject("OVERLAP")\n',
        "",
    )
    r_no_where = compile_source(no_where, run_surfaces=False, use_cache=False)
    assert r_no_where.halted is True
    assert any(o.invariant == "NoOverlap" and o.status == "sat" for o in r_no_where.verify.obligations)

    no_len_guard = RESERVATION_SPEC.replace(
        '      ensure conflicts.length == 0 else reject("OVERLAP")\n',
        "",
    )
    r_no_guard = compile_source(no_len_guard, run_surfaces=False, use_cache=False)
    assert r_no_guard.halted is True
    assert any(o.invariant == "NoOverlap" and o.status == "sat" for o in r_no_guard.verify.obligations)


def test_pairwise_intra_transaction_cowrite_fails_closed():
    cowrite = """system CoWriteDemo {
  entity Reservation {
    id: UUID
    roomId: UUID
    startSlot: Int
    endSlot: Int
    invariant ValidWindow: startSlot >= 0 && endSlot > startSlot && endSlot <= 1000
    invariant NoOverlap pairwise (a, b): a.roomId != b.roomId || a.endSlot <= b.startSlot || b.endSlot <= a.startSlot
  }
  store Db: Relational<Reservation>

  contract BookPair(roomId: UUID) {
    guarantee: Atomic
    onExecute {
      conflicts = Db.where(Reservation, r => r.roomId == roomId && r.startSlot < 30 && 10 < r.endSlot, limit: 4)
      ensure conflicts.length == 0 else reject("OVERLAP")
      r1 = Reservation(
        id: UUID.generate(),
        roomId: roomId,
        startSlot: 10,
        endSlot: 25
      )
      r2 = Reservation(
        id: UUID.generate(),
        roomId: roomId,
        startSlot: 20,
        endSlot: 30
      )
      Db.save(r1, r2)
    }
  }
}
"""
    res = compile_source(cowrite, run_surfaces=False, use_cache=False)
    assert res.halted is True
    assert any(o.invariant == "NoOverlap" and o.status == "sat" for o in res.verify.obligations)


def test_partial_unique_sql_and_z3_verification():
    res = compile_source(PARTIAL_UNIQUE_SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    sql = res.emissions["sql"]
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_members_tenant_id_role_partial ON members (tenant_id, role) WHERE (status = 'Active');" in sql
    assert "UNIQUE (tenant_id, role)" not in sql

    missing_check = PARTIAL_UNIQUE_SPEC.replace(
        "      dups = Db.where(Member, m => m.tenantId == tenantId && m.role == role && m.status == Active, limit: 4)\n"
        '      ensure dups.length == 0 else reject("ALREADY_ACTIVE")\n',
        "",
    )
    r_bad = compile_source(missing_check, run_surfaces=False, use_cache=False)
    assert r_bad.halted is True
    assert any(o.contract == "CreateActive" and o.invariant == "unique_tenantId_role_where" and o.status == "sat" for o in r_bad.verify.obligations)


def test_pairwise_executes_in_node_memory_runtime():
    if shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir():
        pytest.skip("tooling/tscheck Node dependencies are required")

    res = compile_source(RESERVATION_SPEC, run_surfaces=False, use_cache=False)
    assert not res.halted, res.diagnostics
    ts = res.emissions["typescript"]
    assert "pg_advisory_xact_lock" in ts

    workdir = TSCHECK / "generated" / "wave4_pairwise_runtime"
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
import { resetMemoryDb, dumpTable } from "./infrastructure";
import { bookRoomRouterExecute } from "./typescript";

const ROOM = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";

async function main() {
  resetMemoryDb();
  await bookRoomRouterExecute({ roomId: ROOM, startSlot: 10, endSlot: 20 });
  assert.equal(dumpTable("reservations").length, 1);

  await bookRoomRouterExecute({ roomId: ROOM, startSlot: 20, endSlot: 30 });
  assert.equal(dumpTable("reservations").length, 2);

  await assert.rejects(
    () => bookRoomRouterExecute({ roomId: ROOM, startSlot: 15, endSlot: 25 }),
    (err: any) => err.status === 400 && err.code === "OVERLAP",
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


def test_pairwise_update_uses_prestate_induction_for_unchanged_partial_unique():
    spec = """system InductiveDemo {
  entity Reservation {
    id: UUID
    tenantId: UUID
    workloadKey: String
    startSlot: Int
    endSlot: Int
    status: Enum(Active, Inactive)
    unique (tenantId, workloadKey) where status == Active
    invariant ValidWindow: startSlot >= 0 && endSlot > startSlot && endSlot <= 1000
    invariant NoOverlap pairwise (a, b): (a.tenantId == b.tenantId && a.status == Active && b.status == Active) ==> (a.endSlot <= b.startSlot || b.endSlot <= a.startSlot)
  }
  store Db: Relational<Reservation>

  contract Reschedule(reservationId: UUID, newStart: Int, newEnd: Int) {
    guarantee: Atomic
    onExecute {
      res = Db.get(Reservation, reservationId) else reject("NF")
      ensure res.status == Active else reject("NOT_ACTIVE")
      ensure newStart >= 0 && newEnd > newStart && newEnd <= 1000 else reject("BAD_WINDOW")
      conflicts = Db.where(Reservation, r => r.id != reservationId && r.tenantId == res.tenantId && r.status == Active && r.startSlot < newEnd && newStart < r.endSlot, limit: 4)
      ensure conflicts.length == 0 else reject("OVERLAP")
      res.startSlot = newStart
      res.endSlot = newEnd
      Db.save(res)
    }
  }
}
"""
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    assert any(o.contract == "Reschedule" and o.invariant == "unique_tenantId_workloadKey_where" and o.status == "unsat" for o in res.verify.obligations)
    assert any(o.contract == "Reschedule" and o.invariant == "NoOverlap" and o.status == "unsat" for o in res.verify.obligations)

    # Activating an Inactive row without a Db.where uniqueness check MUST still fail closed!
    activate_spec = spec.rstrip()[:-1] + """
  contract Activate(reservationId: UUID) {
    guarantee: Atomic
    onExecute {
      res = Db.get(Reservation, reservationId) else reject("NF")
      conflicts = Db.where(Reservation, r => r.id != reservationId && r.tenantId == res.tenantId && r.status == Active && r.startSlot < res.endSlot && res.startSlot < r.endSlot, limit: 4)
      ensure conflicts.length == 0 else reject("OVERLAP")
      res.status = Active
      Db.save(res)
    }
  }
}
"""
    r_bad = compile_source(activate_spec, run_surfaces=False, use_cache=False)
    assert r_bad.halted is True
    assert any(o.contract == "Activate" and o.invariant == "unique_tenantId_workloadKey_where" and o.status == "sat" for o in r_bad.verify.obligations)


def test_where_witness_propagates_pre_relation_for_read_policy():
    spec = """system RelPolicyWhereDemo {
  principal User {
    id: UUID
    tenantId: UUID
  }
  entity Cluster {
    id: UUID
    tenantId: UUID
  }
  entity Reservation {
    id: UUID
    tenantId: UUID
    clusterId: ref<Cluster>
    startSlot: Int
    endSlot: Int
    status: Enum(Active, Released)
    invariant ValidWindow: startSlot >= 0 && endSlot > startSlot && endSlot <= 100
    invariant NoOverlap pairwise (a, b): (a.clusterId == b.clusterId && a.status == Active && b.status == Active) ==> (a.endSlot <= b.startSlot || b.endSlot <= a.startSlot)
  }
  store Db: Relational<Cluster, Reservation>

  policy cluster_tenant on Cluster: actor.tenantId == row.tenantId
  policy res_tenant on Reservation: actor.tenantId == row.tenantId
  relation res_backing on Reservation(clusterId -> Cluster): row.tenantId == clusterId.tenantId

  contract Book(actor: User, resId: UUID, clusterId: UUID, startSlot: Int, endSlot: Int) {
    guarantee: Atomic
    onExecute {
      ensure startSlot >= 0 && endSlot > startSlot && endSlot <= 100 else reject("BAD_WINDOW")
      c = Db.get(Cluster, clusterId) else reject("NF")
      ensure c.tenantId == actor.tenantId else reject("FORBIDDEN")
      conflicts = Db.where(Reservation, r => r.clusterId == clusterId && r.status == Active && r.startSlot < endSlot && startSlot < r.endSlot, limit: 4)
      ensure conflicts.length == 0 else reject("OVERLAP")
      res = Reservation(id: resId, tenantId: actor.tenantId, clusterId: clusterId, startSlot: startSlot, endSlot: endSlot, status: Active)
      Db.save(res)
    }
  }
}
"""
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert not res.halted, (
        res.diagnostics,
        [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
    )
    assert any(o.invariant == "policy.res_tenant" and o.status == "unsat" for o in res.verify.obligations)
    assert any(o.invariant == "NoOverlap" and o.status == "unsat" for o in res.verify.obligations)


def test_reschedule_without_target_lookup_proves_both_with_and_without_tenant_filter():
    base = """system RelFkCongruenceDemo {
  principal User {
    id: UUID
    tenantId: UUID
  }
  entity Cluster {
    id: UUID
    tenantId: UUID
  }
  entity Reservation {
    id: UUID
    tenantId: UUID
    clusterId: ref<Cluster>
    startSlot: Int
    endSlot: Int
    status: Enum(Active, Released)
    invariant ValidWindow: startSlot >= 0 && endSlot > startSlot && endSlot <= 100
    invariant NoOverlap pairwise (a, b): (a.clusterId == b.clusterId && a.status == Active && b.status == Active) ==> (a.endSlot <= b.startSlot || b.endSlot <= a.startSlot)
  }
  store Db: Relational<Cluster, Reservation>

  policy res_tenant on Reservation: actor.tenantId == row.tenantId
  relation res_backing on Reservation(clusterId -> Cluster): row.tenantId == clusterId.tenantId

  contract Reschedule(actor: User, resId: UUID, newStart: Int, newEnd: Int) {
    guarantee: Atomic
    onExecute {
      ensure newStart >= 0 && newEnd > newStart && newEnd <= 100 else reject("BAD_WINDOW")
      res = Db.get(Reservation, resId) else reject("NF")
      ensure res.tenantId == actor.tenantId else reject("FORBIDDEN")
      ensure res.status == Active else reject("NOT_ACTIVE")
      __WHERE__
      ensure conflicts.length == 0 else reject("OVERLAP")
      res.startSlot = newStart
      res.endSlot = newEnd
      Db.save(res)
    }
  }
}
"""
    for where_stmt in (
        "conflicts = Db.where(Reservation, r => r.id != resId && r.clusterId == res.clusterId && r.status == Active && r.startSlot < newEnd && newStart < r.endSlot, limit: 4)",
        "conflicts = Db.where(Reservation, r => r.id != resId && r.tenantId == actor.tenantId && r.clusterId == res.clusterId && r.status == Active && r.startSlot < newEnd && newStart < r.endSlot, limit: 4)",
    ):
        res = compile_source(base.replace("__WHERE__", where_stmt), run_surfaces=False, use_cache=False)
        assert not res.halted, (
            where_stmt,
            res.diagnostics,
            [(o.contract, o.entity, o.invariant, o.status, o.counterexample) for o in res.verify.obligations if o.status != "unsat"],
        )
        assert any(o.invariant == "policy.res_tenant" and o.status == "unsat" for o in res.verify.obligations)
        assert any(o.invariant == "NoOverlap" and o.status == "unsat" for o in res.verify.obligations)


def test_reschedule_without_target_lookup_still_fails_closed_when_overlap_unchecked():
    spec = """system RelFkCongruenceSoundDemo {
  principal User {
    id: UUID
    tenantId: UUID
  }
  entity Cluster {
    id: UUID
    tenantId: UUID
  }
  entity Reservation {
    id: UUID
    tenantId: UUID
    clusterId: ref<Cluster>
    startSlot: Int
    endSlot: Int
    status: Enum(Active, Released)
    invariant ValidWindow: startSlot >= 0 && endSlot > startSlot && endSlot <= 100
    invariant NoOverlap pairwise (a, b): (a.clusterId == b.clusterId && a.status == Active && b.status == Active) ==> (a.endSlot <= b.startSlot || b.endSlot <= a.startSlot)
  }
  store Db: Relational<Cluster, Reservation>

  policy res_tenant on Reservation: actor.tenantId == row.tenantId
  relation res_backing on Reservation(clusterId -> Cluster): row.tenantId == clusterId.tenantId

  contract RescheduleUnchecked(actor: User, resId: UUID, newStart: Int, newEnd: Int) {
    guarantee: Atomic
    onExecute {
      ensure newStart >= 0 && newEnd > newStart && newEnd <= 100 else reject("BAD_WINDOW")
      res = Db.get(Reservation, resId) else reject("NF")
      ensure res.tenantId == actor.tenantId else reject("FORBIDDEN")
      ensure res.status == Active else reject("NOT_ACTIVE")
      res.startSlot = newStart
      res.endSlot = newEnd
      Db.save(res)
    }
  }
}
"""
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert res.halted is True
    assert any(o.contract == "RescheduleUnchecked" and o.invariant == "NoOverlap" and o.status == "sat" for o in res.verify.obligations)


def test_partial_unique_where_accepts_row_qualifier_in_sql_and_z3():
    spec = """system ShareLinks {
  entity Report {
    id: UUID
    tenantId: UUID
    slug: String
    isPublic: Bool
    deletedAt: Optional<Timestamp>
    unique (tenantId, slug) where row.isPublic == true
    unique (tenantId, slug) where row.deletedAt.isNone
  }
  store Db: Relational<Report>

  contract PublishPublic(tenantId: UUID, slug: String) {
    guarantee: Atomic
    onExecute {
      pubDups = Db.where(Report, r => r.tenantId == tenantId && r.slug == slug && r.isPublic == true, limit: 4)
      ensure pubDups.length == 0 else reject("DUPLICATE_PUBLIC")
      liveDups = Db.where(Report, r => r.tenantId == tenantId && r.slug == slug && r.deletedAt.isNone, limit: 4)
      ensure liveDups.length == 0 else reject("DUPLICATE_LIVE")
      rep = Report(id: UUID.generate(), tenantId: tenantId, slug: slug, isPublic: true, deletedAt: none)
      Db.save(rep)
    }
  }
}
"""
    res = compile_source(spec, run_surfaces=False, use_cache=False)
    assert not res.halted, (res.diagnostics, res.verify.obligations)
    sql = res.emissions["sql"]
    assert "WHERE (is_public = TRUE)" in sql, sql
    assert "WHERE (deleted_at IS NULL)" in sql, sql
