import { Express } from "express";
import { loadAccount } from "../core/accounts";
import { EscrowRow, loadEscrow } from "../core/escrow";
import { HttpError, registerPost, reqBodyObject, reqInt, reqUuid, withIdempotentTx } from "../core/infra";

export function registerSettlementRoutes(app: Express): void {
  registerPost(app, "/expresssettle", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    const beneficiaryId = reqUuid(body.beneficiary_account_id, "beneficiary_account_id");
    const fee = reqInt(body.fee, "fee", 0, 50_000_000);
    if (typeof body.waive_fee !== "boolean") {
      throw new HttpError(400, "waive_fee must be a boolean");
    }
    const waive = body.waive_fee;
    if (!waive && fee < 1) {
      throw new HttpError(400, "fee must be >= 1 when waive_fee is false");
    }
    const charged = waive ? 0 : fee;

    await withIdempotentTx(req, res, "/expresssettle", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") {
        throw new HttpError(409, "escrow is not Held");
      }
      if (esc.account_id.toLowerCase() === beneficiaryId) {
        throw new HttpError(400, "beneficiary must differ from escrow account");
      }
      if (esc.disputed && actor.role !== "Admin") {
        throw new HttpError(403, "disputed escrow requires Admin to release");
      }
      const src = await loadAccount(client, esc.account_id, actor.tenant_id);
      const ben = await loadAccount(client, beneficiaryId, actor.tenant_id);
      if (src.status === "Frozen" || ben.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (charged > 0) {
        if (src.status === "Restricted" && actor.role !== "Admin") {
          throw new HttpError(403, "Restricted account requires Admin");
        }
        if (charged >= 5000 && actor.role !== "Admin") {
          throw new HttpError(403, "Admin role required for outflows >= 5000");
        }
        if (src.balance - charged < src.reserve_floor) {
          throw new HttpError(409, "balance would drop below reserve_floor");
        }
        if (src.balance < charged) {
          throw new HttpError(409, "insufficient balance");
        }
        if (src.daily_outflow + charged > src.max_daily_outflow) {
          throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
        }
      }
      if (src.escrow_locked < esc.amount) {
        throw new HttpError(409, "insufficient escrow_locked");
      }
      if (ben.balance + esc.amount > 100_000_000) {
        throw new HttpError(409, "beneficiary balance exceeds ceiling");
      }
      await client.query(
        `UPDATE accounts
         SET escrow_locked = escrow_locked - $1, balance = balance - $2, daily_outflow = daily_outflow + $2, version = version + 1
         WHERE id = $3`,
        [esc.amount, charged, src.id]
      );
      await client.query(`UPDATE accounts SET balance = balance + $1, version = version + 1 WHERE id = $2`, [
        esc.amount,
        ben.id,
      ]);
      const q = await client.query<EscrowRow>(
        `UPDATE escrows SET status = 'Released', version = version + 1 WHERE id = $1 RETURNING *`,
        [escrowId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
