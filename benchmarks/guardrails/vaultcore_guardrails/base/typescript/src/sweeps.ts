import { Express } from "express";
import { AccountRow, loadAccount } from "./accounts";
import { HttpError, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "./infra";

export function registerSweepRoutes(app: Express): void {
  registerPost(app, "/sweepexcess", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const threshold = reqInt(body.threshold, "threshold", 0, 100_000_000);
    await withIdempotentTx(req, res, "/sweepexcess", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (acc.balance <= threshold) {
        throw new HttpError(409, "balance does not exceed threshold");
      }
      const outflow = acc.balance - threshold;
      if (acc.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Restricted account requires Admin");
      }
      if (outflow >= 5000 && actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required for outflows >= 5000");
      }
      if (threshold < acc.reserve_floor) {
        throw new HttpError(409, "balance would drop below reserve_floor");
      }
      if (acc.daily_outflow + outflow > acc.max_daily_outflow) {
        throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts
         SET balance = $1, daily_outflow = daily_outflow + $2, version = version + 1
         WHERE id = $3 RETURNING *`,
        [threshold, outflow, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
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
