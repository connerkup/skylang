import express, { Router } from "express";
import { Pool } from "pg";
import {
  HttpError,
  registerGet,
  registerPost,
  reqBodyObject,
  reqInt,
  reqUuid,
  withIdempotentTx,
} from "./infra";

export function createLeasesRouter(pool: Pool, auth: express.RequestHandler): Router {
  const router = Router();

  registerPost(router, "/allocatelease", auth, async (req, actor) => {
    const body = reqBodyObject(req);
    const requestId = reqUuid(body.request_id, "BAD_REQUEST_ID");
    const leaseId = reqUuid(body.lease_id, "BAD_LEASE_ID");
    const poolId = reqUuid(body.pool_id, "BAD_POOL_ID");
    const holderId = reqUuid(body.holder_id, "BAD_HOLDER_ID");
    const units = reqInt(body.units, 1, 100_000_000, "BAD_UNITS");

    return withIdempotentTx(pool, "/allocatelease", requestId, actor, body, async (client) => {
      const pRes = await client.query("SELECT * FROM pools WHERE id = $1 FOR UPDATE", [poolId]);
      const p = pRes.rows[0];
      if (!p) throw new HttpError(404, "POOL_NOT_FOUND");
      if (String(p.org_id) !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
      if (p.status !== "Open") throw new HttpError(409, "POOL_DRAINING");
      if (Number(p.reserved) + units > Number(p.capacity) - Number(p.min_buffer)) {
        throw new HttpError(409, "CAPACITY_EXCEEDED");
      }
      await client.query("UPDATE pools SET reserved = reserved + $1 WHERE id = $2", [units, poolId]);
      await client.query(
        `INSERT INTO leases (id, org_id, pool_id, holder_id, units, status)
         VALUES ($1, $2, $3, $4, $5, 'Active')`,
        [leaseId, actor.org_id, poolId, holderId, units]
      );
      return { ok: true, lease_id: leaseId };
    });
  });

  registerPost(router, "/resizelease", auth, async (req, actor) => {
    const body = reqBodyObject(req);
    const requestId = reqUuid(body.request_id, "BAD_REQUEST_ID");
    const leaseId = reqUuid(body.lease_id, "BAD_LEASE_ID");
    const newUnits = reqInt(body.new_units, 1, 100_000_000, "BAD_UNITS");

    return withIdempotentTx(pool, "/resizelease", requestId, actor, body, async (client) => {
      const lRes = await client.query("SELECT * FROM leases WHERE id = $1 FOR UPDATE", [leaseId]);
      const l = lRes.rows[0];
      if (!l) throw new HttpError(404, "LEASE_NOT_FOUND");
      if (String(l.org_id) !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
      if (actor.id !== String(l.holder_id) && actor.role !== "Steward" && actor.role !== "Admin") {
        throw new HttpError(403, "FORBIDDEN");
      }
      if (l.status !== "Active") throw new HttpError(409, "LEASE_RELEASED");
      const pRes = await client.query("SELECT * FROM pools WHERE id = $1 FOR UPDATE", [l.pool_id]);
      const p = pRes.rows[0];
      const delta = newUnits - Number(l.units);
      if (delta > 0) {
        if (p.status !== "Open") throw new HttpError(409, "POOL_DRAINING");
        if (Number(p.reserved) + delta > Number(p.capacity) - Number(p.min_buffer)) {
          throw new HttpError(409, "CAPACITY_EXCEEDED");
        }
      }
      await client.query("UPDATE pools SET reserved = reserved + $1 WHERE id = $2", [delta, p.id]);
      await client.query("UPDATE leases SET units = $1 WHERE id = $2", [newUnits, leaseId]);
      return { ok: true };
    });
  });

  registerPost(router, "/releaselease", auth, async (req, actor) => {
    const body = reqBodyObject(req);
    const requestId = reqUuid(body.request_id, "BAD_REQUEST_ID");
    const leaseId = reqUuid(body.lease_id, "BAD_LEASE_ID");

    return withIdempotentTx(pool, "/releaselease", requestId, actor, body, async (client) => {
      const lRes = await client.query("SELECT * FROM leases WHERE id = $1 FOR UPDATE", [leaseId]);
      const l = lRes.rows[0];
      if (!l) throw new HttpError(404, "LEASE_NOT_FOUND");
      if (String(l.org_id) !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
      if (actor.id !== String(l.holder_id) && actor.role !== "Steward" && actor.role !== "Admin") {
        throw new HttpError(403, "FORBIDDEN");
      }
      if (l.status !== "Active") throw new HttpError(409, "ALREADY_RELEASED");
      const pRes = await client.query("SELECT * FROM pools WHERE id = $1 FOR UPDATE", [l.pool_id]);
      const p = pRes.rows[0];
      await client.query("UPDATE pools SET reserved = reserved - $1 WHERE id = $2", [
        Number(l.units),
        p.id,
      ]);
      await client.query("UPDATE leases SET units = 0, status = 'Released' WHERE id = $1", [
        leaseId,
      ]);
      return { ok: true };
    });
  });

  registerGet(router, "/getlease", auth, async (req, actor) => {
    const lid = reqUuid(req.query.lease_id, "BAD_LEASE_ID");
    const res = await pool.query("SELECT * FROM leases WHERE id = $1 AND org_id = $2", [
      lid,
      actor.org_id,
    ]);
    return res.rows.map((r) => ({
      id: String(r.id),
      org_id: String(r.org_id),
      pool_id: String(r.pool_id),
      holder_id: String(r.holder_id),
      units: Number(r.units),
      status: String(r.status),
    }));
  });

  return router;
}
