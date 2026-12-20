import { Express } from "express";
import { AccountRow, loadAccount } from "../core/accounts";
import { HttpError, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "../core/infra";

export function registerEodNettingRoutes(app: Express): void {
  registerPost(app, "/eodnetting", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const credit = reqInt(body.gross_credit, "gross_credit", 0, 50_000_000);
    const debit = reqInt(body.gross_debit, "gross_debit", 0, 50_000_000);
    const fee = reqInt(body.clearing_fee, "clearing_fee", 0, 25_000_000);
    if (credit + debit + fee < 1) {
      throw new HttpError(400, "gross_credit + gross_debit + clearing_fee must be >= 1");
    }

    await withIdempotentTx(req, res, "/eodnetting", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const acct = await loadAccount(client, accountId, actor.tenant_id);
      if (acct.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      const out = debit + fee;
      if (credit >= out) {
        const net = credit - out;
        if (acct.balance + net > 100_000_000) {
          throw new HttpError(409, "balance exceeds ceiling");
        }
        const q = await client.query<AccountRow>(
          `UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2 RETURNING *`,
          [net, acct.id]
        );
        return { statusCode: 200, body: q.rows[0] };
      }
      const d = out - credit;
      if (acct.balance < d) {
        throw new HttpError(409, "insufficient balance");
      }
      if (acct.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Restricted account requires Admin");
      }
      if (d >= 5000 && actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required for outflows >= 5000");
      }
      if (acct.balance - d < acct.reserve_floor) {
        throw new HttpError(409, "balance would drop below reserve_floor");
      }
      if (acct.daily_outflow + d > acct.max_daily_outflow) {
        throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts
         SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1
         WHERE id = $2 RETURNING *`,
        [d, acct.id]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
