import { Express } from "express";
import { AccountRow, loadAccount } from "./accounts";
import { HttpError, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "./infra";

export function registerAdjustmentRoutes(app: Express): void {
  registerPost(app, "/feeadjustment", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const fee = reqInt(body.fee, "fee", 1, 100_000_000);
    await withIdempotentTx(req, res, "/feeadjustment", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (acc.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Restricted account requires Admin");
      }
      if (fee >= 5000 && actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required for outflows >= 5000");
      }
      if (acc.balance - fee < acc.reserve_floor) {
        throw new HttpError(409, "balance would drop below reserve_floor");
      }
      if (acc.daily_outflow + fee > acc.max_daily_outflow) {
        throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts
         SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1
         WHERE id = $2 RETURNING *`,
        [fee, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/manualcorrection", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    if (typeof body.is_credit !== "boolean") {
      throw new HttpError(400, "is_credit must be a boolean");
    }
    const isCredit = body.is_credit;
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    await withIdempotentTx(req, res, "/manualcorrection", body, async (client, actor) => {
      if (actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (isCredit) {
        if (acc.balance + amount > 100_000_000) {
          throw new HttpError(409, "balance exceeds ceiling");
        }
        const q = await client.query<AccountRow>(
          `UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2 RETURNING *`,
          [amount, accountId]
        );
        return { statusCode: 200, body: q.rows[0] };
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
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
