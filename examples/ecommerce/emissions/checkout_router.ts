import { createHash, randomUUID } from "node:crypto";
import { Router } from "express";
import { db } from "./infrastructure";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

class HttpError extends Error {
  constructor(public status: number, public code: string) { super(code); }
}

function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    const object = value as Record<string, unknown>;
    return `{${Object.keys(object).sort().map(k => `${JSON.stringify(k)}:${canonical(object[k])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

function stableEventId(key: string, effect: string): string {
  const hex = createHash("sha256").update(`language-x:${key}:${effect}`).digest("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-5${hex.slice(13, 16)}-a${hex.slice(17, 20)}-${hex.slice(20, 32)}`;
}

// Money is carried in memory as an exact integer count of minor units, matching
// the proof model. Postgres NUMERIC arrives as a decimal string; routing it
// through float64 would break the exactness the proofs were discharged under,
// so every conversion below is integer arithmetic and a non-string reading
// fails closed rather than silently rounding.
const MINOR_UNITS_PER_UNIT = 100;

function toMinorUnits(value: unknown): number {
  if (typeof value !== "string") throw new HttpError(500, "MONEY_REPRESENTATION");
  const text = value.trim();
  const negative = text.startsWith("-");
  const [whole, fraction = ""] = (negative ? text.slice(1) : text).split(".");
  const minor = Number(whole) * MINOR_UNITS_PER_UNIT + Number((fraction + "00").slice(0, 2));
  if (!Number.isSafeInteger(minor)) throw new HttpError(500, "MONEY_REPRESENTATION");
  return negative ? -minor : minor;
}

function fromMinorUnits(minor: number): string {
  const absolute = Math.abs(minor);
  const whole = Math.floor(absolute / MINOR_UNITS_PER_UNIT);
  const fraction = String(absolute % MINOR_UNITS_PER_UNIT).padStart(2, "0");
  return `${minor < 0 ? "-" : ""}${whole}.${fraction}`;
}

function readMoney<T>(row: T, columns: readonly string[]): void {
  const record = row as unknown as Record<string, unknown>;
  for (const column of columns) {
    if (record[column] !== null && record[column] !== undefined) {
      record[column] = toMinorUnits(record[column]);
    }
  }
}

function writeMoney<T>(row: T, columns: readonly string[]): Record<string, unknown> {
  const copy: Record<string, unknown> = { ...(row as unknown as Record<string, unknown>) };
  for (const column of columns) {
    if (typeof copy[column] === "number") copy[column] = fromMinorUnits(copy[column] as number);
  }
  return copy;
}

export const checkoutRouter = Router();

checkoutRouter.post("/checkout", async (req, res) => {
  const { requestId, productId, quantity, customerEmail } = req.body;
  if (!UUID_RE.test(requestId)) return res.status(400).json({ error: "INVALID_REQUESTID" });
  if (!UUID_RE.test(productId)) return res.status(400).json({ error: "INVALID_PRODUCTID" });
  if (!Number.isInteger(quantity)) return res.status(400).json({ error: "INVALID_QUANTITY" });
  if (!EMAIL_RE.test(customerEmail)) return res.status(400).json({ error: "INVALID_CUSTOMEREMAIL" });
  const requestHash = createHash("sha256").update(canonical({ requestId, productId, quantity, customerEmail })).digest("hex");

  try {
    const result = await db.transaction(async (trx) => {
      const [claim] = await trx("lx_contract_executions").insert({
        contract_name: "Checkout",
        idempotency_key: requestId,
        request_hash: requestHash
      }).onConflict(["contract_name", "idempotency_key"]).ignore().returning("*");
      if (!claim) {
        const prior = await trx("lx_contract_executions")
          .where({ contract_name: "Checkout", idempotency_key: requestId })
          .forUpdate().first();
        if (!prior) throw new HttpError(409, "IDEMPOTENCY_CLAIM_LOST");
        if (prior.request_hash !== requestHash) throw new HttpError(409, "IDEMPOTENCY_KEY_REUSED");
        // A committed claim with no completion means the earlier attempt died
        // before commit, so its effects rolled back and re-execution is safe.
        if (prior.completed_at !== null) return { status: prior.http_status, body: prior.response };
      }
    const item = await trx("products").where({ id: productId }).forUpdate().first();
    if (!item) throw new HttpError(404, "PRODUCT_NOT_FOUND");
    readMoney(item, ["price"]);
    if (!(quantity > 0)) throw new HttpError(400, "INVALID_QUANTITY");
    if (!(quantity <= 1000)) throw new HttpError(400, "QUANTITY_TOO_LARGE");
    if (!(item.stock >= quantity)) throw new HttpError(400, "INSUFFICIENT_STOCK");
    item.stock -= quantity;
    const newOrder = {
      id: randomUUID(),
      customer_email: customerEmail,
      total_amount: (item.price * quantity),
      status: 'Pending'
    };
    await trx("products").where({ id: productId }).update({ stock: item.stock });
    const [newOrderRow] = await trx("orders").insert(writeMoney(newOrder, ["total_amount"])).returning("*");
    Object.assign(newOrder, newOrderRow);
    readMoney(newOrder, ["total_amount"]);
    await trx("lx_outbox").insert({
      event_id: stableEventId(requestId, "OrderFulfillmentQueue"),
      contract_name: "Checkout",
      idempotency_key: requestId,
      effect_name: "OrderFulfillmentQueue",
      payload: JSON.stringify({ eventId: stableEventId(requestId, "OrderFulfillmentQueue"), data: newOrder })
    });
    const result = { status: 200, body: newOrder };
    await trx("lx_contract_executions")
      .where({ contract_name: "Checkout", idempotency_key: requestId })
      .update({ response: JSON.stringify(result.body), http_status: result.status, completed_at: trx.fn.now() });
    return result;
    });
    return res.status(result.status).json(result.body);
  } catch (err) {
    if (err instanceof HttpError) return res.status(err.status).json({ error: err.code });
    return res.status(500).json({ error: "TRANSACTION_FAILURE" });
  }
});
