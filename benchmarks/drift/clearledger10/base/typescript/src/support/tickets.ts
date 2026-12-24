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

interface TicketRow {
  id: string;
  tenant_id: string;
  priority: number;
  status: string;
  version: number;
}

export function registerTicketRoutes(app: Express): void {
  registerPost(app, "/openticket", async (req, res) => {
    const body = reqBodyObject(req);
    const id = body.ticket_id !== undefined ? reqUuid(body.ticket_id, "ticket_id") : crypto.randomUUID();
    const priority = reqInt(body.priority, "priority", 1, 5);
    await withIdempotentTx(req, res, "/openticket", body, async (client, actor) => {
      const q = await client.query<TicketRow>(
        `INSERT INTO support_tickets (id, tenant_id, priority, status, version)
         VALUES ($1, $2, $3, 'Open', 1) RETURNING *`,
        [id, actor.tenant_id, priority]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/closeticket", async (req, res) => {
    const body = reqBodyObject(req);
    const id = reqUuid(body.ticket_id, "ticket_id");
    await withIdempotentTx(req, res, "/closeticket", body, async (client, actor) => {
      const cur = await client.query<TicketRow>("SELECT * FROM support_tickets WHERE id = $1 FOR UPDATE", [id]);
      if (cur.rows.length === 0) {
        throw new HttpError(404, "ticket not found");
      }
      const row = cur.rows[0];
      if (row.tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
        throw new HttpError(403, "cross-tenant access denied");
      }
      if (row.status !== "Open") {
        throw new HttpError(409, "ticket already Closed");
      }
      const q = await client.query<TicketRow>(
        `UPDATE support_tickets SET status = 'Closed', version = version + 1 WHERE id = $1 RETURNING *`,
        [id]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerGet(app, "/getticket", async (req, res) => {
    const actor = requireAuth(req);
    const id = reqUuid(req.query.id, "id");
    const q = await getPool().query<TicketRow>("SELECT * FROM support_tickets WHERE id = $1", [id]);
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
