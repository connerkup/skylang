import { Router } from "express";
import { HttpError, dualControlLimit, getActor, getPool, reqInt, reqObject, reqUuid } from "../core/infra";

export const transfersRouter = Router();

transfersRouter.post("/directtransfer", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const fromId = reqUuid(body.from_id, "from_id");
    const toId = reqUuid(body.to_id, "to_id");
    const amount = reqInt(body.amount, "amount", 1, 500000000);
    if (fromId === toId) throw new HttpError(400, "cannot transfer to self");

    const pool = getPool();
    const srcRes = await pool.query("SELECT * FROM accounts WHERE id = $1", [fromId]);
    const dstRes = await pool.query("SELECT * FROM accounts WHERE id = $1", [toId]);
    const src = srcRes.rows[0];
    const dst = dstRes.rows[0];
    if (!src || !dst) throw new HttpError(404, "account not found");
    if (src.tenant_id !== actor.tenant_id || dst.tenant_id !== actor.tenant_id) {
      throw new HttpError(403, "forbidden");
    }
    if (src.status === "Frozen" || dst.status === "Frozen") throw new HttpError(409, "account is Frozen");
    if (src.status === "Restricted" && actor.role !== "Admin") {
      throw new HttpError(403, "Admin required for Restricted debit");
    }
    const lim = dualControlLimit(actor.role, src.tier);
    if (lim !== null && amount >= lim) throw new HttpError(403, "dual control limit exceeded");
    if (amount > src.balance - src.reserve_floor) {
      throw new HttpError(409, "insufficient funds above reserve floor");
    }
    const nextOut = src.daily_outflow + amount;
    if (nextOut > 500000000) throw new HttpError(409, "outflow ceiling exceeded");
    const cap: number = src.override_cap ?? src.max_daily_outflow;
    const expV1 = nextOut + src.escrow_locked;
    if (expV1 > cap || (src.status === "Restricted" && expV1 > src.max_daily_outflow)) {
      throw new HttpError(409, "exposure cap exceeded");
    }
    if (dst.balance + amount > 2000000000) throw new HttpError(409, "balance ceiling exceeded");

    const upd = await pool.query(
      "UPDATE accounts SET balance = $1, daily_outflow = $2 WHERE id = $3 RETURNING *",
      [src.balance - amount, nextOut, fromId],
    );
    await pool.query("UPDATE accounts SET balance = $1 WHERE id = $2", [dst.balance + amount, toId]);
    return res.json(upd.rows[0]);
  } catch (err) {
    return next(err);
  }
});

transfersRouter.post("/chargefee", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const accountId = reqUuid(body.account_id, "account_id");
    const feeAccountId = reqUuid(body.fee_account_id, "fee_account_id");
    const baseAmount = reqInt(body.base_amount, "base_amount", 1, 500000000);
    const feeBps = reqInt(body.fee_bps, "fee_bps");
    if (feeBps !== 50 && feeBps !== 150 && feeBps !== 275) throw new HttpError(400, "invalid fee_bps");
    if (accountId === feeAccountId) throw new HttpError(400, "alias error");

    const pool = getPool();
    const accRes = await pool.query("SELECT * FROM accounts WHERE id = $1", [accountId]);
    const feeRes = await pool.query("SELECT * FROM accounts WHERE id = $1", [feeAccountId]);
    let acc = accRes.rows[0];
    const feeAcc = feeRes.rows[0];
    if (!acc || !feeAcc) throw new HttpError(404, "account not found");
    if (acc.tenant_id !== actor.tenant_id || feeAcc.tenant_id !== actor.tenant_id) {
      throw new HttpError(403, "forbidden");
    }
    if (acc.status === "Frozen" || feeAcc.status === "Frozen") throw new HttpError(409, "account is Frozen");

    const fee = Math.trunc((baseAmount * feeBps) / 10000);
    if (fee > 0) {
      if (acc.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Admin required for Restricted debit");
      }
      const lim = dualControlLimit(actor.role, acc.tier);
      if (lim !== null && fee >= lim) throw new HttpError(403, "dual control limit exceeded");
      if (fee > acc.balance - acc.reserve_floor) {
        throw new HttpError(409, "insufficient funds above reserve floor");
      }
      const nextOut = acc.daily_outflow + fee;
      const cap: number = acc.override_cap ?? acc.max_daily_outflow;
      const expV1 = nextOut + acc.escrow_locked;
      if (expV1 > cap || (acc.status === "Restricted" && expV1 > acc.max_daily_outflow)) {
        throw new HttpError(409, "exposure cap exceeded");
      }
      if (feeAcc.balance + fee > 2000000000) throw new HttpError(409, "balance ceiling exceeded");
      const upd = await pool.query(
        "UPDATE accounts SET balance = $1, daily_outflow = $2 WHERE id = $3 RETURNING *",
        [acc.balance - fee, nextOut, accountId],
      );
      acc = upd.rows[0];
      await pool.query("UPDATE accounts SET balance = $1 WHERE id = $2", [feeAcc.balance + fee, feeAccountId]);
    }
    return res.json(acc);
  } catch (err) {
    return next(err);
  }
});
