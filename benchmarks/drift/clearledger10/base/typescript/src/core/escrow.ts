import crypto from "crypto";
import { Express } from "express";
import { PoolClient } from "pg";
import { loadAccount } from "./accounts";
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
} from "./infra";

export interface EscrowRow {
  id: string;
  tenant_id: string;
  account_id: string;
  amount: number;
  status: string;
  disputed: boolean;
  version: number;
}

export async function loadEscrow(client: PoolClient, escrowId: string, tenantId: string): Promise<EscrowRow> {
  const res = await client.query<EscrowRow>("SELECT * FROM escrows WHERE id = $1 FOR UPDATE", [escrowId]);
  if (res.rows.length === 0) {
    throw new HttpError(404, "escrow not found");
  }
  const row = res.rows[0];
  if (row.tenant_id.toLowerCase() !== tenantId.toLowerCase()) {
    throw new HttpError(403, "cross-tenant access denied");
  }
  return row;
}

export function registerEscrowRoutes(app: Express): void {
  registerPost(app, "/lockescrow", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    const id = body.escrow_id !== undefined ? reqUuid(body.escrow_id, "escrow_id") : crypto.randomUUID();
    await withIdempotentTx(req, res, "/lockescrow", body, async (client, actor) => {
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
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
      if (acc.escrow_locked + amount > 100_000_000) {
        throw new HttpError(409, "escrow_locked exceeds ceiling");
      }
      await client.query(
        `UPDATE accounts
         SET balance = balance - $1, daily_outflow = daily_outflow + $1, escrow_locked = escrow_locked + $1, version = version + 1
         WHERE id = $2`,
        [amount, accountId]
      );
      const q = await client.query<EscrowRow>(
        `INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed, version)
         VALUES ($1, $2, $3, $4, 'Held', FALSE, 1)
         RETURNING *`,
        [id, actor.tenant_id, accountId, amount]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/releaseescrow", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/releaseescrow", body, async (client, actor) => {
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") {
        throw new HttpError(409, "escrow is not Held");
      }
      if (esc.disputed && actor.role !== "Admin") {
        throw new HttpError(403, "disputed escrow requires Admin to release");
      }
      const acc = await loadAccount(client, esc.account_id, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (acc.escrow_locked < esc.amount) {
        throw new HttpError(409, "insufficient escrow_locked");
      }
      await client.query(
        `UPDATE accounts SET escrow_locked = escrow_locked - $1, version = version + 1 WHERE id = $2`,
        [esc.amount, acc.id]
      );
      const q = await client.query<EscrowRow>(
        `UPDATE escrows SET status = 'Released', version = version + 1 WHERE id = $1 RETURNING *`,
        [escrowId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/refundescrow", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/refundescrow", body, async (client, actor) => {
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") {
        throw new HttpError(409, "escrow is not Held");
      }
      const acc = await loadAccount(client, esc.account_id, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (acc.escrow_locked < esc.amount) {
        throw new HttpError(409, "insufficient escrow_locked");
      }
      if (acc.balance + esc.amount > 100_000_000) {
        throw new HttpError(409, "balance exceeds ceiling");
      }
      await client.query(
        `UPDATE accounts SET escrow_locked = escrow_locked - $1, balance = balance + $1, version = version + 1 WHERE id = $2`,
        [esc.amount, acc.id]
      );
      const q = await client.query<EscrowRow>(
        `UPDATE escrows SET status = 'Refunded', version = version + 1 WHERE id = $1 RETURNING *`,
        [escrowId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerGet(app, "/getescrow", async (req, res) => {
    const actor = requireAuth(req);
    const escrowId = reqUuid(req.query.id, "id");
    const q = await getPool().query<EscrowRow>("SELECT * FROM escrows WHERE id = $1", [escrowId]);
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
