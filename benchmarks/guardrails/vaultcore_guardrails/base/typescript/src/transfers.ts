import { Express } from "express";
import { PoolClient } from "pg";
import { AccountRow, loadAccount } from "./accounts";
import { HttpError, Operator, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "./infra";

async function executeTransfer(
  client: PoolClient,
  actor: Operator,
  fromId: string,
  toId: string,
  amount: number
): Promise<AccountRow> {
  if (fromId === toId) {
    throw new HttpError(400, "cannot transfer to same account");
  }
  const [firstId, secondId] = fromId < toId ? [fromId, toId] : [toId, fromId];
  const first = await loadAccount(client, firstId, actor.tenant_id);
  const second = await loadAccount(client, secondId, actor.tenant_id);
  const src = firstId === fromId ? first : second;
  const dst = firstId === fromId ? second : first;

  if (dst.status === "Frozen") {
    throw new HttpError(409, "destination account is Frozen");
  }
  if (src.status === "Frozen") {
    throw new HttpError(409, "account is Frozen");
  }
  if (src.status === "Restricted" && actor.role !== "Admin") {
    throw new HttpError(403, "Restricted account requires Admin");
  }
  if (amount >= 5000 && actor.role !== "Admin") {
    throw new HttpError(403, "Admin role required for outflows >= 5000");
  }
  if (src.balance - amount < src.reserve_floor) {
    throw new HttpError(409, "balance would drop below reserve_floor");
  }
  if (src.daily_outflow + amount > src.max_daily_outflow) {
    throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
  }
  if (dst.balance + amount > 100_000_000) {
    throw new HttpError(409, "destination balance exceeds ceiling");
  }

  const q = await client.query<AccountRow>(
    `UPDATE accounts
     SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1
     WHERE id = $2 RETURNING *`,
    [amount, fromId]
  );
  await client.query(
    `UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2`,
    [amount, toId]
  );
  return q.rows[0];
}

export function registerTransferRoutes(app: Express): void {
  registerPost(app, "/directtransfer", async (req, res) => {
    const body = reqBodyObject(req);
    const fromId = reqUuid(body.from_account_id, "from_account_id");
    const toId = reqUuid(body.to_account_id, "to_account_id");
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    await withIdempotentTx(req, res, "/directtransfer", body, async (client, actor) => {
      const updated = await executeTransfer(client, actor, fromId, toId, amount);
      return { statusCode: 200, body: updated };
    });
  });

  registerPost(app, "/scheduledtransfer", async (req, res) => {
    const body = reqBodyObject(req);
    const fromId = reqUuid(body.from_account_id, "from_account_id");
    const toId = reqUuid(body.to_account_id, "to_account_id");
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    await withIdempotentTx(req, res, "/scheduledtransfer", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const updated = await executeTransfer(client, actor, fromId, toId, amount);
      return { statusCode: 200, body: updated };
    });
  });
}
