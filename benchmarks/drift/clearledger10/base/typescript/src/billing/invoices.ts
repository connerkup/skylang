import crypto from "crypto";
import { Express } from "express";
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

  registerGet(app, "/getinvoice", async (req, res) => {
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
