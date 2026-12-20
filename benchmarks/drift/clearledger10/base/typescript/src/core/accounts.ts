import crypto from "crypto";
import { Express } from "express";
import { PoolClient } from "pg";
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

export interface AccountRow {
  id: string;
  tenant_id: string;
  status: string;
  balance: number;
  escrow_locked: number;
  reserve_floor: number;
  daily_outflow: number;
  max_daily_outflow: number;
  version: number;
}

export async function loadAccount(client: PoolClient, accountId: string, tenantId: string): Promise<AccountRow> {
  const res = await client.query<AccountRow>("SELECT * FROM accounts WHERE id = $1 FOR UPDATE", [accountId]);
  if (res.rows.length === 0) {
    throw new HttpError(404, "account not found");
  }
  const row = res.rows[0];
  if (row.tenant_id.toLowerCase() !== tenantId.toLowerCase()) {
    throw new HttpError(403, "cross-tenant access denied");
  }
  return row;
}

export function registerAccountRoutes(app: Express): void {
  registerPost(app, "/createaccount", async (req, res) => {
    const body = reqBodyObject(req);
    const initialBalance = reqInt(body.initial_balance, "initial_balance", 0, 100_000_000);
    const id = body.account_id !== undefined ? reqUuid(body.account_id, "account_id") : crypto.randomUUID();
    await withIdempotentTx(req, res, "/createaccount", body, async (client, actor) => {
      const q = await client.query<AccountRow>(
        `INSERT INTO accounts (id, tenant_id, status, balance, escrow_locked, reserve_floor, daily_outflow, max_daily_outflow, version)
         VALUES ($1, $2, 'Active', $3, 0, 0, 0, 100000000, 1)
         RETURNING *`,
        [id, actor.tenant_id, initialBalance]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/freezeaccount", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    await withIdempotentTx(req, res, "/freezeaccount", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account already Frozen");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET status = 'Frozen', version = version + 1 WHERE id = $1 RETURNING *`,
        [accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/restrictaccount", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    await withIdempotentTx(req, res, "/restrictaccount", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status !== "Active") {
        throw new HttpError(409, "account must be Active to restrict");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET status = 'Restricted', version = version + 1 WHERE id = $1 RETURNING *`,
        [accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/unrestrictaccount", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    await withIdempotentTx(req, res, "/unrestrictaccount", body, async (client, actor) => {
      if (actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status !== "Restricted") {
        throw new HttpError(409, "account must be Restricted to unrestrict");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET status = 'Active', version = version + 1 WHERE id = $1 RETURNING *`,
        [accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/setreservefloor", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const reserveFloor = reqInt(body.reserve_floor, "reserve_floor", 0, 100_000_000);
    await withIdempotentTx(req, res, "/setreservefloor", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (reserveFloor > acc.balance) {
        throw new HttpError(409, "reserve_floor exceeds balance");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET reserve_floor = $1, version = version + 1 WHERE id = $2 RETURNING *`,
        [reserveFloor, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/setoutflowcap", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const maxDailyOutflow = reqInt(body.max_daily_outflow, "max_daily_outflow", 0, 100_000_000);
    await withIdempotentTx(req, res, "/setoutflowcap", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (maxDailyOutflow < acc.daily_outflow) {
        throw new HttpError(409, "max_daily_outflow below current daily_outflow");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET max_daily_outflow = $1, version = version + 1 WHERE id = $2 RETURNING *`,
        [maxDailyOutflow, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerGet(app, "/getaccount", async (req, res) => {
    const actor = requireAuth(req);
    const accountId = reqUuid(req.query.id, "id");
    const q = await getPool().query<AccountRow>("SELECT * FROM accounts WHERE id = $1", [accountId]);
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

  registerPost(app, "/emergencydrain", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    await withIdempotentTx(req, res, "/emergencydrain", body, async (client, actor) => {
      if (actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status !== "Frozen") {
        throw new HttpError(409, "account must be Frozen for emergencydrain");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET balance = 0, reserve_floor = 0, version = version + 1 WHERE id = $1 RETURNING *`,
        [accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
