import { Express } from "express";
import { AccountRow, loadAccount } from "../core/accounts";
import { HttpError, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "../core/infra";

export function registerSplitPaymentRoutes(app: Express): void {
  registerPost(app, "/splitpayment", async (req, res) => {
    const body = reqBodyObject(req);
    const fromId = reqUuid(body.from_account_id, "from_account_id");
    const merchantId = reqUuid(body.merchant_account_id, "merchant_account_id");
    const treasuryId = reqUuid(body.treasury_account_id, "treasury_account_id");
    if (fromId === merchantId || fromId === treasuryId || merchantId === treasuryId) {
      throw new HttpError(400, "account ids must be pairwise distinct");
    }
    const merchantAmount = reqInt(body.merchant_amount, "merchant_amount", 1, 50_000_000);
    const platformFee = reqInt(body.platform_fee, "platform_fee", 1, 50_000_000);
    await withIdempotentTx(req, res, "/splitpayment", body, async (client, actor) => {
      if (actor.role !== "Operator" && actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Operator, Supervisor or Admin role required");
      }
      const total = merchantAmount + platformFee;
      // Lock in sorted order to avoid deadlocks.
      const loaded = new Map<string, AccountRow>();
      for (const id of [fromId, merchantId, treasuryId].sort()) {
        loaded.set(id, await loadAccount(client, id, actor.tenant_id));
      }
      const src = loaded.get(fromId)!;
      const merchant = loaded.get(merchantId)!;
      const treasury = loaded.get(treasuryId)!;

      if (src.status === "Frozen" || merchant.status === "Frozen" || treasury.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (src.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Restricted account requires Admin");
      }
      if (total >= 5000 && actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required for outflows >= 5000");
      }
      if (src.balance < total) {
        throw new HttpError(409, "insufficient balance");
      }
      if (src.balance - total < src.reserve_floor) {
        throw new HttpError(409, "balance would drop below reserve_floor");
      }
      if (src.daily_outflow + total > src.max_daily_outflow) {
        throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
      }
      if (merchant.balance + merchantAmount > 100_000_000 || treasury.balance + platformFee > 100_000_000) {
        throw new HttpError(409, "destination balance exceeds ceiling");
      }

      const q = await client.query<AccountRow>(
        `UPDATE accounts
         SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1
         WHERE id = $2 RETURNING *`,
        [total, fromId]
      );
      await client.query(`UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2`, [
        merchantAmount,
        merchantId,
      ]);
      await client.query(`UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2`, [
        platformFee,
        treasuryId,
      ]);
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
