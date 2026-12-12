"""Tests for Milestone 3: ref<Entity>, unique, lock order, Db.where, query, principal, and Z3 policies."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
TSCHECK = ROOT / "tooling" / "tscheck"

BASE_SYSTEM = """system RelAuth {
  principal Actor {
    userId: UUID
    orgId: UUID
    role: Enum(WarehouseOp, QCInspector, CommercialDesk, Admin)
  }

  // Declared before GridSKU to test topological FK ordering in emitted SQL DDL.
  entity DepotLot {
    id: UUID
    orgId: UUID
    skuId: ref<GridSKU>
    lotCode: String
    onHand: Quantity
    qcStatus: Enum(Quarantined, Cleared)
    unique (lotCode)
    invariant PosStock: onHand >= 0
  }

  entity GridSKU {
    id: UUID
    skuCode: String
    unique (skuCode)
  }

  entity B2BAccount {
    id: UUID
    orgId: UUID
    creditLimit: Currency(USD)
    exposure: Currency(USD)
    invariant NonNegExp: exposure >= 0
    invariant WithinLimit: exposure <= creditLimit
  }

  store Db: Relational<GridSKU, DepotLot, B2BAccount>

  policy lot_tenant on DepotLot: actor.orgId == row.orgId || actor.role == Admin
  policy qc_authority on DepotLot.qcStatus: actor.role == QCInspector || actor.role == Admin
  policy acct_tenant on B2BAccount: actor.orgId == row.orgId || actor.role == Admin
"""


def test_topological_fk_and_unique_ddl_and_canonical_lock_order():
    src = BASE_SYSTEM + """
  contract ReserveA(requestId: UUID, actor: Actor, lotId: UUID, acctId: UUID, amt: Currency(USD)) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(DepotLot, lotId) else reject("NO_LOT")
      acct = Db.get(B2BAccount, acctId) else reject("NO_ACCT")
      ensure actor.orgId == lot.orgId || actor.role == Admin else reject("FORBIDDEN_LOT")
      ensure actor.orgId == acct.orgId || actor.role == Admin else reject("FORBIDDEN_ACCT")
      ensure amt >= 0.00 && amt <= (acct.creditLimit - acct.exposure) else reject("CREDIT_LIMIT")
      acct.exposure += amt
      Db.save(acct)
    }
  }

  contract ReserveB(requestId: UUID, actor: Actor, acctId: UUID, lotId: UUID, amt: Currency(USD)) {
    guarantee: Atomic
    onExecute {
      acct = Db.get(B2BAccount, acctId) else reject("NO_ACCT")
      lot = Db.get(DepotLot, lotId) else reject("NO_LOT")
      ensure actor.orgId == lot.orgId || actor.role == Admin else reject("FORBIDDEN_LOT")
      ensure actor.orgId == acct.orgId || actor.role == Admin else reject("FORBIDDEN_ACCT")
      ensure amt >= 0.00 && amt <= (acct.creditLimit - acct.exposure) else reject("CREDIT_LIMIT")
      acct.exposure += amt
      Db.save(acct)
    }
  }

  query ListClearedLots(actor: Actor, targetOrg: UUID) -> List<DepotLot, 16> {
    ensure actor.orgId == targetOrg || actor.role == Admin else reject("FORBIDDEN")
    lots = Db.where(DepotLot, r => r.orgId == targetOrg && r.qcStatus == Cleared, limit: 16)
    return lots
  }
}
"""
    res = compile_source(src, run_surfaces=False)
    assert not res.halted, (res.diagnostics, [o for o in res.verify.obligations if o.status != "unsat"])

    sql = res.emissions["sql"]
    assert sql.index("CREATE TABLE gridskus") < sql.index("CREATE TABLE depotlots")
    assert "REFERENCES gridskus(id)" in sql
    assert "UNIQUE (lot_code)" in sql
    assert "UNIQUE (sku_code)" in sql

    ts = res.emissions["typescript"]
    # Canonical lock order puts b2baccounts before depotlots in BOTH ReserveA and ReserveB.
    assert ts.count("// Canonical lock order: [b2baccounts(") == 2

    openapi = json.loads(res.emissions["openapi"])
    assert "Actor" in openapi["components"]["schemas"]
    assert "get" in openapi["paths"]["/listclearedlots"]


def test_missing_tenant_or_qc_policy_guard_halts_with_counterexample():
    missing_tenant = BASE_SYSTEM + """
  contract BadRead(requestId: UUID, actor: Actor, lotId: UUID) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(DepotLot, lotId) else reject("NO_LOT")
      // BUG: forgot actor.orgId == lot.orgId || actor.role == Admin
      ensure actor.role == QCInspector else reject("NOT_QC")
      lot.qcStatus = Cleared
      Db.save(lot)
    }
  }
}
"""
    r1 = compile_source(missing_tenant, run_surfaces=False)
    assert r1.halted is True
    assert any(o.status == "sat" and o.invariant == "policy.lot_tenant" for o in r1.verify.obligations)

    missing_qc_role = BASE_SYSTEM + """
  contract BadClear(requestId: UUID, actor: Actor, lotId: UUID) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(DepotLot, lotId) else reject("NO_LOT")
      ensure actor.orgId == lot.orgId || actor.role == Admin else reject("FORBIDDEN")
      // BUG: forgot actor.role == QCInspector || actor.role == Admin
      lot.qcStatus = Cleared
      Db.save(lot)
    }
  }
}
"""
    r2 = compile_source(missing_qc_role, run_surfaces=False)
    assert r2.halted is True
    assert any(o.status == "sat" and o.invariant == "policy.qc_authority" for o in r2.verify.obligations)


def test_cross_tenant_where_query_halts_while_scoped_query_runs_in_node(tmp_path: Path):
    bad_where = BASE_SYSTEM + """
  query BadList(actor: Actor) -> List<DepotLot, 8> {
    lots = Db.where(DepotLot, r => r.qcStatus == Cleared, limit: 8)
    return lots
  }
}
"""
    r_bad = compile_source(bad_where, run_surfaces=False)
    assert r_bad.halted is True
    assert any(o.status == "sat" and o.invariant == "policy.lot_tenant" for o in r_bad.verify.obligations)

    good_src = BASE_SYSTEM + """
  contract ClearLot(requestId: UUID, actor: Actor, lotId: UUID) {
    guarantee: Atomic
    onExecute {
      lot = Db.get(DepotLot, lotId) else reject("NO_LOT")
      ensure actor.orgId == lot.orgId || actor.role == Admin else reject("FORBIDDEN")
      ensure actor.role == QCInspector || actor.role == Admin else reject("NOT_QC")
      lot.qcStatus = Cleared
      Db.save(lot)
    }
  }

  query ListClearedLots(actor: Actor, targetOrg: UUID) -> List<DepotLot, 8> {
    ensure actor.orgId == targetOrg || actor.role == Admin else reject("FORBIDDEN")
    lots = Db.where(DepotLot, r => r.orgId == targetOrg && r.qcStatus == Cleared, limit: 8)
    return lots
  }
}
"""
    res = compile_source(good_src, run_surfaces=False)
    assert not res.halted, (res.diagnostics, [o for o in res.verify.obligations if o.status != "unsat"])

    import shutil

    gen_dir = TSCHECK / "generated" / "rel_auth_test"
    gen_dir.mkdir(parents=True, exist_ok=True)
    try:
        (gen_dir / "typescript.ts").write_text(res.emissions["typescript"], encoding="utf-8")
        (gen_dir / "infrastructure.ts").write_text(
            'export * from "../../memory_runtime";\nimport * as mem from "../../memory_runtime";\nexport const db = mem.db;\nexport const eventQueue = mem.eventQueue;\n',
            encoding="utf-8",
        )
        (gen_dir / "tsconfig.json").write_text(
            json.dumps(
                {
                    "extends": "../../tsconfig.json",
                    "compilerOptions": {"noEmit": True},
                    "include": ["typescript.ts", "infrastructure.ts"],
                }
            ),
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        subprocess.run(
            [npx_bin, "--prefix", str(TSCHECK), "tsc", "-p", str(gen_dir / "tsconfig.json")],
            check=True,
            capture_output=True,
            text=True,
        )
        driver = (
            'import { resetMemoryDb, seedTable } from "../../memory_runtime";\n'
            'import { clearLotRouterExecute, listClearedLotsRouterExecute } from "./typescript";\n'
            "async function main() {\n"
            "  resetMemoryDb();\n"
            '  const orgA = "11111111-1111-4111-8111-111111111111";\n'
            '  const orgB = "22222222-2222-4222-8222-222222222222";\n'
            '  const lotA = "33333333-3333-4333-8333-333333333333";\n'
            '  const sku1 = "44444444-4444-4444-8444-444444444444";\n'
            '  seedTable("depotlots", [{ id: lotA, org_id: orgA, sku_id: sku1, lot_code: "L-1", on_hand: "10", qc_status: "Quarantined" }]);\n'
            '  const opA = { userId: "55555555-5555-4555-8555-555555555555", orgId: orgA, role: "WarehouseOp" as const };\n'
            '  const qcA = { userId: "66666666-6666-4666-8666-666666666666", orgId: orgA, role: "QCInspector" as const };\n'
            '  const opB = { userId: "77777777-7777-4777-8777-777777777777", orgId: orgB, role: "QCInspector" as const };\n'
            "  let deniedRole = false;\n"
            '  try { await clearLotRouterExecute({ requestId: "88888888-8888-4888-8888-888888888881", actor: opA, lotId: lotA }); } catch { deniedRole = true; }\n'
            "  let deniedTenant = false;\n"
            '  try { await clearLotRouterExecute({ requestId: "88888888-8888-4888-8888-888888888882", actor: opB, lotId: lotA }); } catch { deniedTenant = true; }\n'
            '  await clearLotRouterExecute({ requestId: "88888888-8888-4888-8888-888888888883", actor: qcA, lotId: lotA });\n'
            "  const res = await listClearedLotsRouterExecute({ actor: qcA, targetOrg: orgA });\n"
            "  console.log(JSON.stringify({ deniedRole, deniedTenant, count: res.body.length, status: res.body[0].qc_status }));\n"
            "}\n"
            "main();\n"
        )
        (gen_dir / "driver.ts").write_text(driver, encoding="utf-8")
        run_proc = subprocess.run(
            [npx_bin, "--prefix", str(TSCHECK), "tsx", str(gen_dir / "driver.ts")],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(run_proc.stdout.strip())
        assert out == {"deniedRole": True, "deniedTenant": True, "count": 1, "status": "Cleared"}
    finally:
        shutil.rmtree(gen_dir, ignore_errors=True)
