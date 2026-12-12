"""Real behavioral execution tests for emitted TypeScript routers in Node.

Executes emitted TypeScript routers, `{router}Execute` functions, `seam`
orchestrators, atomic rollback, idempotency replay/409 conflicts, and outbox
dispatch inside Node via `tooling/tscheck/memory_runtime.ts`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from skylang.loom.compile import compile_source


ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "examples" / "golden_medusa" / "golden.lx"
TSCHECK = ROOT / "tooling" / "tscheck"

pytestmark = pytest.mark.skipif(
    shutil.which("npx") is None or not (TSCHECK / "node_modules").is_dir(),
    reason="tooling/tscheck Node dependencies are required",
)


def _run_node_harness(case: str, emissions: dict, driver_ts: str) -> dict:
    workdir = TSCHECK / "generated" / f"beh_{case}"
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    (workdir / "infrastructure.ts").write_text(
        'export { db, eventQueue, resetMemoryDb, seedTable, dumpTable, sentMessages } from "../../memory_runtime";\n',
        encoding="utf-8",
    )
    (workdir / "typescript.ts").write_text(
        emissions["typescript"], encoding="utf-8"
    )
    if "dispatcher" in emissions:
        (workdir / "dispatcher.ts").write_text(
            emissions["dispatcher"], encoding="utf-8"
        )
    (workdir / "driver.ts").write_text(driver_ts, encoding="utf-8")

    npx_bin = shutil.which("npx") or "npx"
    proc = subprocess.run(
        [npx_bin, "ts-node", "--transpile-only", "driver.ts"],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(
        l for l in proc.stdout.splitlines() if l.startswith("BEHAVIOR_RESULT ")
    )
    return json.loads(line[len("BEHAVIOR_RESULT ") :])


def test_golden_medusa_behavioral_execution_in_node():
    res = compile_source(GOLDEN.read_text(encoding="utf-8"), run_surfaces=False)
    assert not res.halted, res.diagnostics

    driver = '''
import {
  resetMemoryDb,
  seedTable,
  dumpTable,
  sentMessages,
} from "./infrastructure";
import {
  reserveStockRouterExecute,
  placeOrderRouterExecute,
  HttpError,
} from "./typescript";
import { dispatchOutboxBatch } from "./dispatcher";

const LOC_ID = "11111111-1111-4111-8111-111111111111";
const ITEM_ID = "22222222-2222-4222-8222-222222222222";
const VARIANT_ID = "33333333-3333-4333-8333-333333333333";
const LEVEL_ID = "44444444-4444-4444-8444-444444444444";
const CART_LINE_ID = "55555555-5555-4555-8555-555555555555";
const REQ1 = "66666666-6666-4666-8666-666666666666";
const REQ2 = "77777777-7777-4777-8777-777777777777";
const ORDER_ID = "88888888-8888-4888-8888-888888888888";
const ORDER_REQ = "99999999-9999-4999-8999-999999999999";

function seedBase(opts: { stocked?: string; backorder?: boolean; deletedAt?: string | null } = {}) {
  resetMemoryDb();
  const bo = opts.backorder ?? false;
  seedTable("stocklocations", [{ id: LOC_ID, name: "Warehouse West" }]);
  seedTable("variants", [{
    id: VARIANT_ID,
    sku: "SKU-001",
    allow_backorder: bo,
    deleted_at: opts.deletedAt ?? null,
  }]);
  seedTable("inventoryitems", [{ id: ITEM_ID, variant_id: VARIANT_ID, sku: "SKU-001" }]);
  seedTable("inventorylevels", [{
    id: LEVEL_ID,
    inventory_item_id: ITEM_ID,
    location_id: LOC_ID,
    stocked_quantity: opts.stocked ?? "10",
    reserved_quantity: "0",
    allow_backorder: bo,
    metadata: "{}",
  }]);
  seedTable("cartlines", [{ id: CART_LINE_ID, variant_id: VARIANT_ID, quantity: "12" }]);
}

async function main() {
  const out: Record<string, any> = {};

  // 1. Happy-path ReserveStock + idempotency replay + 409 conflict
  seedBase({ stocked: "10", backorder: false });
  const r1 = await reserveStockRouterExecute({
    requestId: REQ1,
    inventoryLevelId: LEVEL_ID,
    cartLineId: CART_LINE_ID,
    quantity: 4,
  });
  const r1Replay = await reserveStockRouterExecute({
    requestId: REQ1,
    inventoryLevelId: LEVEL_ID,
    cartLineId: CART_LINE_ID,
    quantity: 4,
  });
  let conflictCode: string | null = null;
  try {
    await reserveStockRouterExecute({
      requestId: REQ1,
      inventoryLevelId: LEVEL_ID,
      cartLineId: CART_LINE_ID,
      quantity: 5,
    });
  } catch (err) {
    if (err instanceof HttpError) conflictCode = err.code;
  }
  out.reserveHappy = {
    status: r1.status,
    sameId: r1.body.id === r1Replay.body.id,
    conflictCode,
    reservedAfter: dumpTable("inventorylevels")[0].reserved_quantity,
    reservationsCount: dumpTable("reservations").length,
    outboxCount: dumpTable("lx_outbox").length,
  };

  // 2. Insufficient available rolls back atomically when allowBackorder == false
  let insufficientCode: string | null = null;
  try {
    await reserveStockRouterExecute({
      requestId: REQ2,
      inventoryLevelId: LEVEL_ID,
      cartLineId: CART_LINE_ID,
      quantity: 8,
    });
  } catch (err) {
    if (err instanceof HttpError) insufficientCode = err.code;
  }
  out.insufficientRollback = {
    code: insufficientCode,
    reservedAfter: dumpTable("inventorylevels")[0].reserved_quantity,
    reservationsCount: dumpTable("reservations").length,
  };

  // 3. Backorder allowed when variant + level have allowBackorder == true
  seedBase({ stocked: "2", backorder: true });
  const rBo = await reserveStockRouterExecute({
    requestId: REQ1,
    inventoryLevelId: LEVEL_ID,
    cartLineId: CART_LINE_ID,
    quantity: 7,
  });
  out.backorderAllowed = {
    status: rBo.status,
    allowBackorder: rBo.body.allow_backorder,
    reservedAfter: dumpTable("inventorylevels")[0].reserved_quantity,
  };

  // 4. Soft-deleted variant rejected with VARIANT_DELETED
  seedBase({ stocked: "10", deletedAt: "2026-01-01T00:00:00.000Z" });
  let deletedCode: string | null = null;
  try {
    await reserveStockRouterExecute({
      requestId: REQ1,
      inventoryLevelId: LEVEL_ID,
      cartLineId: CART_LINE_ID,
      quantity: 2,
    });
  } catch (err) {
    if (err instanceof HttpError) deletedCode = err.code;
  }
  out.softDelete = { code: deletedCode };

  // 5. PlaceOrder bounded fold + exact fixed-point subtotal + outbox dispatch
  seedBase();
  const orderRes = await placeOrderRouterExecute({
    orderId: ORDER_ID,
    idempotencyKey: ORDER_REQ,
    customerEmail: "craftsman@example.com",
    lines: [
      { sku: "SKU-001", quantity: 7, unitPrice: 1999 },
      { sku: "SKU-002", quantity: 3, unitPrice: 500 },
    ],
  });
  const dispatched1 = await dispatchOutboxBatch();
  const dispatched2 = await dispatchOutboxBatch();
  out.placeOrder = {
    status: orderRes.status,
    subtotal: orderRes.body.subtotal,
    storedSubtotal: dumpTable("orders")[0].subtotal,
    createdAtType: typeof orderRes.body.created_at,
    dispatched1,
    dispatched2,
    sentCount: sentMessages.length,
  };

  console.log("BEHAVIOR_RESULT " + JSON.stringify(out));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
'''
    report = _run_node_harness("medusa", res.emissions, driver)
    assert report["reserveHappy"] == {
        "status": 200,
        "sameId": True,
        "conflictCode": "IDEMPOTENCY_KEY_REUSED",
        "reservedAfter": "4",
        "reservationsCount": 1,
        "outboxCount": 1,
    }
    assert report["insufficientRollback"] == {
        "code": "INSUFFICIENT_AVAILABLE",
        "reservedAfter": "4",
        "reservationsCount": 1,
    }
    assert report["backorderAllowed"] == {
        "status": 200,
        "allowBackorder": True,
        "reservedAfter": "7",
    }
    assert report["softDelete"] == {"code": "VARIANT_DELETED"}
    assert report["placeOrder"]["status"] == 200
    assert report["placeOrder"]["subtotal"] == 1999 * 7 + 500 * 3
    assert report["placeOrder"]["storedSubtotal"] == "154.93"
    assert report["placeOrder"]["createdAtType"] == "number"
    assert report["placeOrder"]["dispatched1"] == 1
    assert report["placeOrder"]["dispatched2"] == 0
    assert report["placeOrder"]["sentCount"] == 1


def test_seam_orchestrator_behavioral_execution():
    source = """
    system SeamBehavior {
      entity Bucket {
        id: UUID
        count: Int
        invariant NonNeg: count >= 0
      }
      store Db: Relational<Bucket>
      contract Decrement(reqId: UUID, bucketId: UUID, step: Int) {
        guarantee: Atomic, ExactlyOnce
        idempotency: reqId
        onExecute {
          b = Db.get(Bucket, bucketId) else reject("MISSING")
          ensure step > 0 else reject("BAD_STEP")
          ensure b.count >= step else reject("EMPTY")
          b.count -= step
          Db.save(b)
        }
      }
      stitch PumpEvents {
        Step(reqId: UUID, bucketId: UUID, step: Int)
      }
      seam DrainPump(reqId: UUID, bucketId: UUID, step: Int, budget: Int) binds PumpEvents {
        guarantee: Atomic
        idempotency: reqId
        decreases budget
        onRun {
          ensure budget > 0 else reject("NO_BUDGET")
          while budget > 0 {
            invoke Decrement(reqId: UUID.generate(), bucketId: bucketId, step: step)
            budget = budget - 1
          }
        }
      }
    }
    """
    res = compile_source(source, run_surfaces=False)
    assert not res.halted, res.diagnostics
    driver = '''
import { seedTable, dumpTable, resetMemoryDb } from "./infrastructure";
import { DrainPump } from "./typescript";

async function main() {
  resetMemoryDb();
  const bid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const req = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  seedTable("buckets", [{ id: bid, count: 10 }]);
  const pump = new DrainPump(req, bid, 2, 3);
  await pump.run();
  console.log("BEHAVIOR_RESULT " + JSON.stringify({ remaining: dumpTable("buckets")[0].count }));
}
main().catch((e) => { console.error(e); process.exit(1); });
'''
    report = _run_node_harness("seam_drain", res.emissions, driver)
    assert report["remaining"] == 4
