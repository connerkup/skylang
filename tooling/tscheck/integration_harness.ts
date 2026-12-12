/**
 * Executes emitted Language X artifacts against a real PostgreSQL database.
 *
 * Copied into a generated/ directory beside the emitted router, dispatcher,
 * and schema. Prints a JSON result object consumed by the Python test.
 */

import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import express from "express";
import request from "supertest";

import { db, sentMessages } from "./infrastructure";
import { checkoutRouter } from "./typescript";
import { dispatchOutboxBatch } from "./dispatcher";

const PRODUCT_ID = "3f333df6-90a4-4fda-8dd3-9485d27cee36";
const REQUEST_ID = "6ba7b810-9dad-11d1-80b4-00c04fd430c8";

const app = express();
app.use(express.json());
app.use(checkoutRouter);

async function resetSchema(): Promise<void> {
  await db.raw("DROP SCHEMA public CASCADE; CREATE SCHEMA public;");
  await db.raw(readFileSync("schema.sql", "utf8"));
  await db("products").insert({
    id: PRODUCT_ID,
    name: "Reference Widget",
    price: "19.99",
    stock: 10,
    });
}

function checkout(body: Record<string, unknown>) {
  return request(app).post("/checkout").send(body);
}

// Mirrors the emitted canonical() helper so the harness can forge a claim row.
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    const o = value as Record<string, unknown>;
    return `{${Object.keys(o).sort().map((k) => `${JSON.stringify(k)}:${canonical(o[k])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

const baseRequest = {
  requestId: REQUEST_ID,
  productId: PRODUCT_ID,
  quantity: 2,
  customerEmail: "buyer@example.com",
};

async function counts() {
  const [orders] = await db("orders").count<{ count: string }[]>("* as count");
  const [outbox] = await db("lx_outbox").count<{ count: string }[]>("* as count");
  const product = await db("products").where({ id: PRODUCT_ID }).first();
  return {
    orders: Number(orders.count),
    outbox: Number(outbox.count),
    stock: product.stock,
  };
}

async function main() {
  const report: Record<string, unknown> = {};

  // 1. Sequential retry of an identical request.
  await resetSchema();
  const first = await checkout(baseRequest);
  const retry = await checkout(baseRequest);
  report.retry = {
    firstStatus: first.status,
    retryStatus: retry.status,
    sameOrderId: first.body?.id === retry.body?.id,
    ...(await counts()),
  };

  // 2. Same idempotency key, different payload.
  const conflict = await checkout({ ...baseRequest, quantity: 3 });
  report.conflict = {
    status: conflict.status,
    code: conflict.body?.error,
    ...(await counts()),
  };

  // 3. Guard rejections must leave no partial state.
  await resetSchema();
  const insufficient = await checkout({
    ...baseRequest,
    requestId: "16fd2706-8baf-433b-82eb-8c7fada847da",
    quantity: 99,
  });
  report.insufficientStock = {
    status: insufficient.status,
    code: insufficient.body?.error,
    ...(await counts()),
  };

  // 4. Concurrent burst on one idempotency key.
  await resetSchema();
  const burst = await Promise.all(
    Array.from({ length: 12 }, () => checkout(baseRequest)),
  );
  report.concurrent = {
    statuses: burst.map((response) => response.status).sort(),
    distinctOrderIds: new Set(
      burst.map((response) => response.body?.id).filter(Boolean),
    ).size,
    ...(await counts()),
  };

  // 5. A committed claim whose attempt died before commit must be recoverable
  // rather than permanently poisoning the idempotency key.
  await resetSchema();
  await db("lx_contract_executions").insert({
    contract_name: "Checkout",
    idempotency_key: REQUEST_ID,
    request_hash: createHash("sha256").update(canonical(baseRequest)).digest("hex"),
  });
  const recovered = await checkout(baseRequest);
  report.abandonedClaim = {
    status: recovered.status,
    ...(await counts()),
  };

  // 6. Outbox dispatch is idempotent per event id.
  sentMessages.length = 0;
  const dispatched = await dispatchOutboxBatch();
  const dispatchedAgain = await dispatchOutboxBatch();
  report.dispatch = {
    firstBatch: dispatched,
    secondBatch: dispatchedAgain,
    sent: sentMessages.length,
    distinctEventIds: new Set(sentMessages.map((m) => m.eventId)).size,
  };

  // 7. Money must stay exact. 19.99 * 7 is 139.93 in decimal but
  // 139.92999999999998 in float64, so a router that multiplied money as a JS
  // number leaks an unrepresentable amount into the response body and the outbox
  // payload even though the NUMERIC(12,2) column would round it back into shape.
  await resetSchema();
  const money = await checkout({
    ...baseRequest,
    requestId: "9f8e7d6c-5b4a-4392-8281-706f5e4d3c2b",
    quantity: 7,
  });
  const moneyRow = await db("orders").first();
  const moneyEvent = await db("lx_outbox").first();
  report.money = {
    status: money.status,
    bodyTotal: money.body?.total_amount,
    columnTotal: moneyRow?.total_amount,
    payloadTotal: moneyEvent?.payload?.data?.total_amount,
  };

  console.log("LX_RESULT " + JSON.stringify(report));
  await db.destroy();
}

main().catch(async (error) => {
  console.error(error);
  await db.destroy();
  process.exit(1);
});
