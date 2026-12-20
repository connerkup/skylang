import { Express } from "express";
import { AccountRow, loadAccount } from "./accounts";
import { HttpError, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "./infra";

export function registerRebateRoutes(app: Express): void {
  registerPost(app, "/clawbackrebate", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.amount, "amount", 1, 100_000_000);
    await withIdempotentTx(req, res, "/clawbackrebate", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (acc.balance < amount) {
        throw new HttpError(409, "insufficient balance");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET balance = balance - $1, version = version + 1 WHERE id = $2 RETURNING *`,
        [amount, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
