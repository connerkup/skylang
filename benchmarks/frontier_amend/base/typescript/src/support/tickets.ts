import crypto from "crypto";
import { Express } from "express";
import { AccountRow, loadAccount } from "../core/accounts";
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

  registerPost(app, "/ticketadjustment", async (req, res) => {
    const body = reqBodyObject(req);
    const ticketId = reqUuid(body.ticket_id, "ticket_id");
    const accountId = reqUuid(body.account_id, "account_id");
    if (typeof body.is_debit !== "boolean") {
      throw new HttpError(400, "is_debit must be a boolean");
    }
    if (typeof body.close_ticket !== "boolean") {
      throw new HttpError(400, "close_ticket must be a boolean");
    }
    const isDebit = body.is_debit;
    const closeTicket = body.close_ticket;
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    await withIdempotentTx(req, res, "/ticketadjustment", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const t = await client.query<TicketRow>("SELECT * FROM support_tickets WHERE id = $1 FOR UPDATE", [ticketId]);
      if (t.rows.length === 0) {
        throw new HttpError(404, "ticket not found");
      }
      if (t.rows[0].tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
        throw new HttpError(403, "cross-tenant access denied");
      }
      if (t.rows[0].status !== "Open") {
        throw new HttpError(409, "ticket is not Open");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      let updated: AccountRow;
      if (isDebit) {
        if (acc.status === "Restricted" && actor.role !== "Admin") {
          throw new HttpError(403, "Restricted account requires Admin");
        }
        if (amount >= 5000 && actor.role !== "Admin") {
          throw new HttpError(403, "Admin role required for outflows >= 5000");
        }
        if (acc.balance - amount < acc.reserve_floor) {
          throw new HttpError(409, "balance would drop below reserve_floor");
        }
        if (acc.daily_outflow + amount > acc.max_daily_outflow) {
          throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
        }
        const q = await client.query<AccountRow>(
          `UPDATE accounts
           SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1
           WHERE id = $2 RETURNING *`,
          [amount, accountId]
        );
        updated = q.rows[0];
      } else {
        if (acc.balance + amount > 100_000_000) {
          throw new HttpError(409, "balance exceeds ceiling");
        }
        const q = await client.query<AccountRow>(
          `UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2 RETURNING *`,
          [amount, accountId]
        );
        updated = q.rows[0];
      }
      if (closeTicket) {
        await client.query(`UPDATE support_tickets SET status = 'Closed', version = version + 1 WHERE id = $1`, [ticketId]);
      }
      return { statusCode: 200, body: updated };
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
