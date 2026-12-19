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
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET balance = $1, version = version + 1 WHERE id = $2 RETURNING *`,
        [threshold, accountId]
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
        `UPDATE accounts SET balance = 0, version = version + 1 WHERE id = $1 RETURNING *`,
        [accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
