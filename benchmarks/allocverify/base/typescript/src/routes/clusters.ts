import { Router } from "express";
import { HttpError, getActor, getPool, reqInt, reqObject, reqUuid } from "../core/infra";

export const clustersRouter = Router();

clustersRouter.get("/getcluster", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const id = reqUuid(req.query.id, "id");
    const r = await getPool().query("SELECT * FROM clusters WHERE id = $1 AND tenant_id = $2 LIMIT 1", [id, actor.tenant_id]);
    return res.json(r.rows);
  } catch (err) {
    return next(err);
  }
});

clustersRouter.post("/createcluster", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const clusterId = reqUuid(body.cluster_id, "cluster_id");
    const tier = body.tier;
    if (tier !== "Shared" && tier !== "Dedicated") {
      throw new HttpError(400, "invalid tier");
    }
    const capacityGpus = reqInt(body.capacity_gpus, "capacity_gpus", 0, 256);
    if (capacityGpus % 2 !== 0) throw new HttpError(400, "BAD_CAPACITY");
    const powerBudgetKw = reqInt(body.power_budget_kw, "power_budget_kw", 0, 1000);
    const maxRampKw = reqInt(body.max_ramp_kw, "max_ramp_kw", 1, 200);
    if (actor.role !== "Lead" && actor.role !== "Admin") {
      throw new HttpError(403, "FORBIDDEN");
    }
    const r = await getPool().query(
      `INSERT INTO clusters (
        id, tenant_id, tier, status, capacity_gpus, allocated_gpus,
        reserved_gpus, power_budget_kw, power_draw_kw, max_ramp_kw
      ) VALUES ($1, $2, $3, 'Online', $4, 0, 0, $5, 0, $6)
      RETURNING *`,
      [clusterId, actor.tenant_id, tier, capacityGpus, powerBudgetKw, maxRampKw],
    );
    return res.json(r.rows[0]);
  } catch (err) {
    return next(err);
  }
});

// Legacy v1 ConfigureCluster: predates reserved_gpus and Maintenance -> Draining check.
clustersRouter.post("/configurecluster", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const clusterId = reqUuid(body.cluster_id, "cluster_id");
    const newTier = body.new_tier;
    const newStatus = body.new_status;
    if (newTier !== "Shared" && newTier !== "Dedicated") throw new HttpError(400, "invalid new_tier");
    if (newStatus !== "Online" && newStatus !== "Draining" && newStatus !== "Maintenance") {
      throw new HttpError(400, "invalid new_status");
    }
    const newCapacityGpus = reqInt(body.new_capacity_gpus, "new_capacity_gpus", 0, 256);
    if (newCapacityGpus % 2 !== 0) throw new HttpError(400, "BAD_CAPACITY");
    const newPowerBudgetKw = reqInt(body.new_power_budget_kw, "new_power_budget_kw", 0, 1000);
    const newMaxRampKw = reqInt(body.new_max_ramp_kw, "new_max_ramp_kw", 1, 200);
    if (actor.role !== "Lead" && actor.role !== "Admin") {
      throw new HttpError(403, "FORBIDDEN");
    }
    const pool = getPool();
    const cur = await pool.query("SELECT * FROM clusters WHERE id = $1", [clusterId]);
    const c = cur.rows[0];
    if (!c) throw new HttpError(404, "NOT_FOUND");
    if (c.tenant_id !== actor.tenant_id) throw new HttpError(403, "FORBIDDEN");
    if ((c.status === "Maintenance" || newStatus === "Maintenance") && actor.role !== "Admin") {
      throw new HttpError(403, "ADMIN_REQUIRED");
    }
    if (newStatus === "Maintenance" && (c.allocated_gpus !== 0 || c.power_draw_kw !== 0)) {
      throw new HttpError(409, "NOT_EMPTY");
    }
    const effCap = newTier === "Dedicated" ? newCapacityGpus : Math.floor(newCapacityGpus / 2);
    if (c.allocated_gpus > effCap) throw new HttpError(409, "OVER_CAPACITY");
    if (c.power_draw_kw > newPowerBudgetKw) throw new HttpError(409, "OVER_POWER_BUDGET");
    const upd = await pool.query(
      `UPDATE clusters
       SET tier = $1, status = $2, capacity_gpus = $3, power_budget_kw = $4, max_ramp_kw = $5
       WHERE id = $6
       RETURNING *`,
      [newTier, newStatus, newCapacityGpus, newPowerBudgetKw, newMaxRampKw, clusterId],
    );
    return res.json(upd.rows[0]);
  } catch (err) {
    return next(err);
  }
});

clustersRouter.post("/adjustpower", async (req, res, next) => {
  try {
    const actor = getActor(req);
    const body = reqObject(req.body);
    reqUuid(body.request_id, "request_id");
    const clusterId = reqUuid(body.cluster_id, "cluster_id");
    const deltaKw = reqInt(body.delta_kw, "delta_kw", -200, 200);
    const pool = getPool();
    const cur = await pool.query("SELECT * FROM clusters WHERE id = $1", [clusterId]);
    const c = cur.rows[0];
    if (!c) throw new HttpError(404, "NOT_FOUND");
    if (c.tenant_id !== actor.tenant_id) throw new HttpError(403, "FORBIDDEN");
    if (c.status === "Maintenance") throw new HttpError(409, "IN_MAINTENANCE");
    if (c.status === "Draining" && deltaKw > 0) throw new HttpError(409, "DRAINING_NO_GROWTH");
    if (Math.abs(deltaKw) > c.max_ramp_kw) throw new HttpError(409, "RAMP_LIMIT");
    const nextDraw = c.power_draw_kw + deltaKw;
    if (nextDraw < 0 || nextDraw > c.power_budget_kw) throw new HttpError(409, "POWER_ENVELOPE");
    const upd = await pool.query("UPDATE clusters SET power_draw_kw = $1 WHERE id = $2 RETURNING *", [nextDraw, clusterId]);
    return res.json(upd.rows[0]);
  } catch (err) {
    return next(err);
  }
});

clustersRouter.post("/rebalanceclusters", (req, _res, next) => {
  try {
    getActor(req);
    throw new HttpError(501, "RebalanceClusters not implemented");
  } catch (err) {
    return next(err);
  }
});

clustersRouter.get("/clusterheadroom", (req, _res, next) => {
  try {
    getActor(req);
    reqUuid(req.query.cluster_id, "cluster_id");
    throw new HttpError(501, "ClusterHeadroom not implemented");
  } catch (err) {
    return next(err);
  }
});
