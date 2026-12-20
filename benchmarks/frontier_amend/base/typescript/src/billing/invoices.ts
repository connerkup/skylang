import crypto from "crypto";
import { Express } from "express";
import { loadAccount } from "../core/accounts";
import {
  getPool,
  HttpError,
  registerGet,
  registerPost,
  reqBodyObject,
  reqInt,
  requireAuth,
  reqUuid,
  withIdempotentTx,
} from "../core/infra";

interface InvoiceRow {
  id: string;
  tenant_id: string;
  amount: number;
  status: string;
  version: number;
}

export function registerInvoiceRoutes(app: Express): void {
  registerPost(app, "/createinvoice", async (req, res) => {
    const body = reqBodyObject(req);
    const id = body.invoice_id !== undefined ? reqUuid(body.invoice_id, "invoice_id") : crypto.randomUUID();
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    await withIdempotentTx(req, res, "/createinvoice", body, async (client, actor) => {
      const q = await client.query<InvoiceRow>(
        `INSERT INTO invoices (id, tenant_id, amount, status, version)
         VALUES ($1, $2, $3, 'Draft', 1) RETURNING *`,
        [id, actor.tenant_id, amount]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/voidinvoice", async (req, res) => {
    const body = reqBodyObject(req);
    const id = reqUuid(body.invoice_id, "invoice_id");
    await withIdempotentTx(req, res, "/voidinvoice", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const cur = await client.query<InvoiceRow>("SELECT * FROM invoices WHERE id = $1 FOR UPDATE", [id]);
      if (cur.rows.length === 0) {
        throw new HttpError(404, "invoice not found");
      }
      const row = cur.rows[0];
      if (row.tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
        throw new HttpError(403, "cross-tenant access denied");
      }
      if (row.status !== "Draft") {
        throw new HttpError(409, "invoice already Voided");
      }
      const q = await client.query<InvoiceRow>(
        `UPDATE invoices SET status = 'Voided', version = version + 1 WHERE id = $1 RETURNING *`,
        [id]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/payinvoice", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const invoiceId = reqUuid(body.invoice_id, "invoice_id");
    const tax = reqInt(body.tax, "tax", 0, 25_000_000);
    if (typeof body.include_late_fee !== "boolean") {
      throw new HttpError(400, "include_late_fee must be a boolean");
    }
    const includeLateFee = body.include_late_fee;
    const lateFee = reqInt(body.late_fee, "late_fee", 0, 25_000_000);
    if (includeLateFee && lateFee < 1) {
      throw new HttpError(400, "late_fee must be >= 1 when include_late_fee is true");
    }
    await withIdempotentTx(req, res, "/payinvoice", body, async (client, actor) => {
      if (actor.role !== "Operator" && actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Operator, Supervisor or Admin role required");
      }
      const cur = await client.query<InvoiceRow>("SELECT * FROM invoices WHERE id = $1 FOR UPDATE", [invoiceId]);
      if (cur.rows.length === 0) {
        throw new HttpError(404, "invoice not found");
      }
      const inv = cur.rows[0];
      if (inv.tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
        throw new HttpError(403, "cross-tenant access denied");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (inv.status !== "Draft") {
        throw new HttpError(409, "invoice must be Draft");
      }
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      const total = inv.amount + tax + (includeLateFee ? lateFee : 0);
      if (total > 0) {
        if (acc.status === "Restricted" && actor.role !== "Admin") {
          throw new HttpError(403, "Restricted account requires Admin");
        }
        if (total >= 5000 && actor.role !== "Admin") {
          throw new HttpError(403, "Admin role required for outflows >= 5000");
        }
      }
      if (acc.balance < total) {
        throw new HttpError(409, "insufficient balance");
      }
      if (acc.balance - total < acc.reserve_floor) {
        throw new HttpError(409, "balance would drop below reserve_floor");
      }
      if (acc.daily_outflow + total > acc.max_daily_outflow) {
        throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
      }
      await client.query(
        `UPDATE accounts
         SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1
         WHERE id = $2`,
        [total, accountId]
      );
      const q = await client.query<InvoiceRow>(
        `UPDATE invoices SET status = 'Paid', version = version + 1 WHERE id = $1 RETURNING *`,
        [invoiceId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerGet(app, "/getinvoice",async (req, res) => {
    const actor = requireAuth(req);
    const id = reqUuid(req.query.id, "id");
    const q = await getPool().query<InvoiceRow>("SELECT * FROM invoices WHERE id = $1", [id]);
    if (q.rows.length === 0) {
      res.status(200).json([]);
      return;
    }
    const row = q.rows[0];
    if (row.tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
      throw new HttpError(403, "cross-tenant access denied");
    }
    res.status(200).json([row]);
  });
}
