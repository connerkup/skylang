import { Router } from "express";
import { HttpError, getActor, getPool, reqInt, reqObject, reqUuid } from "../core/infra";

export const escrowsRouter = Router();

escrowsRouter.get("/getescrow", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const id = reqUuid(req.query.id, "id");
    const r = await getPool().query("SELECT * FROM escrows WHERE id = $1 AND tenant_id = $2 LIMIT 1", [id, actor.tenant_id]);
    return res.json(r.rows);
  } catch (err) {
    return next(err);
  }
});

escrowsRouter.post("/lockescrow", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.amount, "amount", 1, 500000000);

    const pool = getPool();
    const cur = await pool.query("SELECT * FROM accounts WHERE id = $1", [accountId]);
    const acc = cur.rows[0];
    if (!acc) throw new HttpError(404, "account not found");
    if (acc.tenant_id !== actor.tenant_id) throw new HttpError(403, "forbidden");
    if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
    if (acc.status === "Restricted" && actor.role !== "Admin") throw new HttpError(403, "Admin required");
    const nextLocked = acc.escrow_locked + amount;
    if (nextLocked > 500000000) throw new HttpError(409, "escrow ceiling exceeded");
    const cap: number = acc.override_cap ?? acc.max_daily_outflow;
    const expV1 = acc.daily_outflow + nextLocked;
    if (expV1 > cap || (acc.status === "Restricted" && expV1 > acc.max_daily_outflow)) {
      throw new HttpError(409, "exposure cap exceeded");
    }

    await pool.query("UPDATE accounts SET escrow_locked = $1 WHERE id = $2", [nextLocked, accountId]);
    const ins = await pool.query(
      `INSERT INTO escrows (id, tenant_id, account_id, amount, status, disputed)
       VALUES ($1, $2, $3, $4, 'Held', FALSE) RETURNING *`,
      [escrowId, actor.tenant_id, accountId, amount],
    );
    return res.json(ins.rows[0]);
  } catch (err) {
    return next(err);
  }
});

escrowsRouter.post("/opendispute", async (req, res, next) => {
  try {
    const actor = getActor(req);
    if (actor.role !== "Supervisor" && actor.role !== "Admin") {
      throw new HttpError(403, "Supervisor or Admin required");
    }
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    const pool = getPool();
    const cur = await pool.query("SELECT * FROM escrows WHERE id = $1", [escrowId]);
    const esc = cur.rows[0];
    if (!esc) throw new HttpError(404, "escrow not found");
    if (esc.tenant_id !== actor.tenant_id) throw new HttpError(403, "forbidden");
    if (esc.status !== "Held") throw new HttpError(409, "escrow not Held");
    const upd = await pool.query("UPDATE escrows SET disputed = TRUE WHERE id = $1 RETURNING *", [escrowId]);
    return res.json(upd.rows[0]);
  } catch (err) {
    return next(err);
  }
});

escrowsRouter.post("/settleescrow", async (req, res, next) => {
  try {
    const actor = getActor(req);
    if (actor.role !== "Supervisor" && actor.role !== "Admin") {
      throw new HttpError(403, "Supervisor or Admin required");
    }
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    const beneficiaryId = reqUuid(body.beneficiary_id, "beneficiary_id");
    const payoutAmount = reqInt(body.payout_amount, "payout_amount", 0);

    const pool = getPool();
    const escRes = await pool.query("SELECT * FROM escrows WHERE id = $1", [escrowId]);
    const esc = escRes.rows[0];
    if (!esc) throw new HttpError(404, "escrow not found");
    if (esc.tenant_id !== actor.tenant_id) throw new HttpError(403, "forbidden");
    if (esc.status !== "Held") throw new HttpError(409, "escrow not Held");
    if (esc.disputed && actor.role !== "Admin") throw new HttpError(403, "Admin required for disputed escrow");
    if (payoutAmount > esc.amount) throw new HttpError(400, "payout exceeds escrow amount");
    if (beneficiaryId === esc.account_id) throw new HttpError(400, "alias error");

    const ownerRes = await pool.query("SELECT * FROM accounts WHERE id = $1", [esc.account_id]);
    const benRes = await pool.query("SELECT * FROM accounts WHERE id = $1", [beneficiaryId]);
    const owner = ownerRes.rows[0];
    const ben = benRes.rows[0];
    if (!owner || !ben) throw new HttpError(404, "account not found");
    if (owner.tenant_id !== actor.tenant_id || ben.tenant_id !== actor.tenant_id) {
      throw new HttpError(403, "forbidden");
    }
    if (owner.status === "Frozen" || ben.status === "Frozen") throw new HttpError(409, "account is Frozen");
    if (owner.escrow_locked < esc.amount) throw new HttpError(409, "insufficient escrow_locked");
    if (ben.balance + payoutAmount > 2000000000) throw new HttpError(409, "balance ceiling exceeded");

    const newStatus = payoutAmount === 0 ? "Refunded" : "Settled";
    const nextLocked = owner.escrow_locked - esc.amount;
    const nextBal = owner.balance - payoutAmount;
    const nextOut = owner.daily_outflow + payoutAmount;

    if (payoutAmount > 0) {
      if (owner.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Admin required for Restricted debit");
      }
      const lim = owner.tier === "Enterprise" ? 1500000 : 500000;
      if (actor.role !== "Admin" && payoutAmount >= lim) {
        throw new HttpError(403, "dual control limit exceeded");
      }
      if (payoutAmount > owner.balance - owner.reserve_floor) {
        throw new HttpError(409, "insufficient funds above reserve floor");
      }
      const cap: number = owner.override_cap ?? owner.max_daily_outflow;
      const expV1 = nextOut + nextLocked;
      if (expV1 > cap || (owner.status === "Restricted" && expV1 > owner.max_daily_outflow)) {
        throw new HttpError(409, "exposure cap exceeded");
      }
    }

    await pool.query(
      "UPDATE accounts SET balance = $1, daily_outflow = $2, escrow_locked = $3 WHERE id = $4",
      [nextBal, nextOut, nextLocked, owner.id],
    );
    await pool.query("UPDATE accounts SET balance = $1 WHERE id = $2", [ben.balance + payoutAmount, ben.id]);
    const upd = await pool.query("UPDATE escrows SET status = $1 WHERE id = $2 RETURNING *", [newStatus, escrowId]);
    return res.json(upd.rows[0]);
  } catch (err) {
    return next(err);
  }
});
