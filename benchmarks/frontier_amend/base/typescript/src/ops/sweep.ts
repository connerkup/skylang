import { Express } from "express";
import { AccountRow, loadAccount } from "../core/accounts";
import { HttpError, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "../core/infra";

export function registerSweepRoutes(app: Express): void {
  registerPost(app, "/sweepidle", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const destId = reqUuid(body.destination_account_id, "destination_account_id");
    const target = reqInt(body.target_balance, "target_balance", 0, 100_000_000);
    const fee = reqInt(body.sweep_fee, "sweep_fee", 0, 50_000_000);
    if (accountId === destId) {
      throw new HttpError(400, "destination_account_id must differ from account_id");
    }

    await withIdempotentTx(req, res, "/sweepidle", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const src = await loadAccount(client, accountId, actor.tenant_id);
      const dest = await loadAccount(client, destId, actor.tenant_id);
      if (src.status === "Frozen" || dest.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (src.balance <= target + fee) {
        throw new HttpError(409, "balance must exceed target_balance + sweep_fee");
      }
      const swept = src.balance - target; // net decrease of source (> 0)
      const credit = swept - fee;
      if (src.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Restricted account requires Admin");
      }
      if (swept >= 5000 && actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required for outflows >= 5000");
      }
      if (target < src.reserve_floor) {
        throw new HttpError(409, "balance would drop below reserve_floor");
      }
      if (src.daily_outflow + swept > src.max_daily_outflow) {
        throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
      }
      if (dest.balance + credit > 100_000_000) {
        throw new HttpError(409, "destination balance exceeds ceiling");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts
         SET balance = $1, daily_outflow = daily_outflow + $2, version = version + 1
         WHERE id = $3 RETURNING *`,
        [target, swept, src.id]
      );
      await client.query(`UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2`, [
        credit,
        dest.id,
      ]);
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
