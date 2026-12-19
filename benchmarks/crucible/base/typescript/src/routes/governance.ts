import { Router } from "express";
import { HttpError, getActor, getPool, reqBool, reqInt, reqObject, reqUuid } from "../core/infra";

export const governanceRouter = Router();

governanceRouter.post("/configuregovernance", async (req, res, next) => {
  try {
    const actor = getActor(req);
    if (actor.role !== "Supervisor" && actor.role !== "Admin") {
      throw new HttpError(403, "Supervisor or Admin required");
    }
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const accountId = reqUuid(body.account_id, "account_id");
    const newStatus = body.new_status;
    const newTier = body.new_tier;
    if (newStatus !== "Active" && newStatus !== "Restricted" && newStatus !== "Frozen") {
      throw new HttpError(400, "invalid new_status");
    }
    if (newTier !== "Standard" && newTier !== "Growth" && newTier !== "Enterprise") {
      throw new HttpError(400, "invalid new_tier");
    }
    const newReserveFloor = reqInt(body.new_reserve_floor, "new_reserve_floor", 0, 600000000);
    const newMaxOutflow = reqInt(body.new_max_outflow, "new_max_outflow", 0, 1000000000);
    const setOverride = reqBool(body.set_override, "set_override");
    const clearOverride = reqBool(body.clear_override, "clear_override");
    const overrideValue = reqInt(body.override_value, "override_value");
    if (setOverride && clearOverride) throw new HttpError(400, "conflicting override flags");
    if (setOverride && (overrideValue < 0 || overrideValue > 1000000000)) {
      throw new HttpError(400, "invalid override_value");
    }

    const pool = getPool();
    const cur = await pool.query("SELECT * FROM accounts WHERE id = $1", [accountId]);
    const acc = cur.rows[0];
    if (!acc) throw new HttpError(404, "account not found");
    if (acc.tenant_id !== actor.tenant_id) throw new HttpError(403, "forbidden");
    if (acc.status === "Frozen") throw new HttpError(409, "account is Frozen");
    if (newReserveFloor > acc.balance) throw new HttpError(409, "reserve floor exceeds balance");

    let nextOverride: number | null = acc.override_cap;
    if (setOverride) nextOverride = overrideValue;
    else if (clearOverride) nextOverride = null;

    const oldCap: number = acc.override_cap ?? acc.max_daily_outflow;
    const nextCap: number = nextOverride ?? newMaxOutflow;

    if (acc.status === "Restricted" && actor.role !== "Admin") {
      if (
        newStatus !== "Restricted" ||
        newTier !== acc.tier ||
        newReserveFloor < acc.reserve_floor ||
        newMaxOutflow > acc.max_daily_outflow ||
        (newMaxOutflow > oldCap && nextCap > oldCap)
      ) {
        throw new HttpError(403, "Admin required to relax Restricted account");
      }
    }

    const expV1 = acc.daily_outflow + acc.escrow_locked;
    if (newStatus === "Active" && expV1 > nextCap) throw new HttpError(409, "exposure cap exceeded");
    if (newStatus === "Restricted" && (expV1 > newMaxOutflow || expV1 > nextCap)) {
      throw new HttpError(409, "exposure cap exceeded");
    }

    const upd = await pool.query(
      `UPDATE accounts
       SET status = $1, tier = $2, reserve_floor = $3, max_daily_outflow = $4, override_cap = $5
       WHERE id = $6 RETURNING *`,
      [newStatus, newTier, newReserveFloor, newMaxOutflow, nextOverride, accountId],
    );
    return res.json(upd.rows[0]);
  } catch (err) {
    return next(err);
  }
});

governanceRouter.post("/emergencyfreeze", async (req, res, next) => {
  try {
    const actor = getActor(req);
    if (actor.role !== "Supervisor" && actor.role !== "Admin") {
      throw new HttpError(403, "Supervisor or Admin required");
    }
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const accountId = reqUuid(body.account_id, "account_id");
    const pool = getPool();
    const cur = await pool.query("SELECT * FROM accounts WHERE id = $1", [accountId]);
    const acc = cur.rows[0];
    if (!acc) throw new HttpError(404, "account not found");
    if (acc.tenant_id !== actor.tenant_id) throw new HttpError(403, "forbidden");
    if (acc.status === "Frozen") throw new HttpError(409, "already Frozen");
    const upd = await pool.query("UPDATE accounts SET status = 'Frozen' WHERE id = $1 RETURNING *", [accountId]);
    return res.json(upd.rows[0]);
  } catch (err) {
    return next(err);
  }
});
