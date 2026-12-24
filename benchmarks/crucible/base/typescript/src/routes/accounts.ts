import { Router } from "express";
import { HttpError, getActor, getPool, reqInt, reqObject, reqUuid } from "../core/infra";

export const accountsRouter = Router();

accountsRouter.get("/getaccount", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const id = reqUuid(req.query.id, "id");
    const r = await getPool().query("SELECT * FROM accounts WHERE id = $1 AND tenant_id = $2 LIMIT 1", [id, actor.tenant_id]);
    return res.json(r.rows);
  } catch (err) {
    return next(err);
  }
});

accountsRouter.post("/createaccount", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const accountId = reqUuid(body.account_id, "account_id");
    const initialBalance = reqInt(body.initial_balance, "initial_balance", 0, 2000000000);
    const initialMaxOutflow = reqInt(body.initial_max_outflow, "initial_max_outflow", 0, 1000000000);
    const tier = body.tier;
    if (tier !== "Standard" && tier !== "Growth" && tier !== "Enterprise") {
      throw new HttpError(400, "invalid tier");
    }
    const r = await getPool().query(
      `INSERT INTO accounts (
        id, tenant_id, status, tier, balance, reserve_floor, collateral_pledged,
        escrow_locked, payout_hold, credit_drawn, daily_outflow, max_daily_outflow, override_cap
      ) VALUES ($1, $2, 'Active', $3, $4, 0, 0, 0, 0, 0, 0, $5, NULL)
      RETURNING *`,
      [accountId, actor.tenant_id, tier, initialBalance, initialMaxOutflow],
    );
    return res.json(r.rows[0]);
  } catch (err) {
    return next(err);
  }
});

accountsRouter.post("/topupaccount", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.amount, "amount", 1, 500000000);
    const pool = getPool();
    const cur = await pool.query("SELECT * FROM accounts WHERE id = $1", [accountId]);
    const acc = cur.rows[0];
    if (!acc) throw new HttpError(404, "account not found");
    if (acc.tenant_id !== actor.tenant_id) throw new HttpError(403, "forbidden");
    if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
    if (acc.balance + amount > 2000000000) throw new HttpError(400, "balance ceiling exceeded");
    const upd = await pool.query("UPDATE accounts SET balance = $1 WHERE id = $2 RETURNING *", [acc.balance + amount, accountId]);
    return res.json(upd.rows[0]);
  } catch (err) {
    return next(err);
  }
});
