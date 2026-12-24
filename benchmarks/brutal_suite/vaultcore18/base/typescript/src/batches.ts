import { Express } from "express";
import { AccountRow, loadAccount } from "./accounts";
import { HttpError, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "./infra";

export function registerBatchRoutes(app: Express): void {
  registerPost(app, "/batchcredit", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const itemCount = reqInt(body.item_count, "item_count", 1, 10);
    const totalAmount = reqInt(body.total_amount, "total_amount", itemCount, 100_000_000);
    await withIdempotentTx(req, res, "/batchcredit", body, async (client, actor) => {
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (acc.balance + totalAmount > 100_000_000) {
        throw new HttpError(409, "balance exceeds ceiling");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2 RETURNING *`,
        [totalAmount, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/batchdebit", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const itemCount = reqInt(body.item_count, "item_count", 1, 10);
    const totalAmount = reqInt(body.total_amount, "total_amount", itemCount, 100_000_000);
    await withIdempotentTx(req, res, "/batchdebit", body, async (client, actor) => {
      const acc = await loadAccount(client, accountId, actor.tenant_id);
      if (acc.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (acc.balance < totalAmount) {
        throw new HttpError(409, "insufficient balance");
      }
      const q = await client.query<AccountRow>(
        `UPDATE accounts SET balance = balance - $1, version = version + 1 WHERE id = $2 RETURNING *`,
        [totalAmount, accountId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
