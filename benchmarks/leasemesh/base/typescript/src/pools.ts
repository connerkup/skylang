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

export function createPoolsRouter(pool: Pool, auth: express.RequestHandler): Router {
  const router = Router();

  registerPost(router, "/createpool", auth, async (req, actor) => {
    const body = reqBodyObject(req);
    const requestId = reqUuid(body.request_id, "BAD_REQUEST_ID");
    const poolId = reqUuid(body.pool_id, "BAD_POOL_ID");
    const capacity = reqInt(body.capacity, 1, 100_000_000, "BAD_CAPACITY");
    const minBuffer = reqInt(body.min_buffer, 0, capacity, "BAD_MIN_BUFFER");
    if (actor.role !== "Admin") throw new HttpError(403, "ADMIN_ONLY");

    return withIdempotentTx(pool, "/createpool", requestId, actor, body, async (client) => {
      await client.query(
        `INSERT INTO pools (id, org_id, capacity, reserved, min_buffer, status)
         VALUES ($1, $2, $3, 0, $4, 'Open')`,
        [poolId, actor.org_id, capacity, minBuffer]
      );
      return { ok: true, pool_id: poolId };
    });
  });

  registerPost(router, "/drainpool", auth, async (req, actor) => {
    const body = reqBodyObject(req);
    const requestId = reqUuid(body.request_id, "BAD_REQUEST_ID");
    const poolId = reqUuid(body.pool_id, "BAD_POOL_ID");
    if (actor.role !== "Admin") throw new HttpError(403, "ADMIN_ONLY");

    return withIdempotentTx(pool, "/drainpool", requestId, actor, body, async (client) => {
      const res = await client.query("SELECT * FROM pools WHERE id = $1 FOR UPDATE", [poolId]);
      const p = res.rows[0];
      if (!p) throw new HttpError(404, "NOT_FOUND");
      if (String(p.org_id) !== actor.org_id) throw new HttpError(403, "FORBIDDEN");
      if (p.status !== "Open") throw new HttpError(409, "ALREADY_DRAINING");
      await client.query("UPDATE pools SET status = 'Draining' WHERE id = $1", [poolId]);
      return { ok: true };
    });
  });

  registerGet(router, "/getpool", auth, async (req, actor) => {
    const pid = reqUuid(req.query.pool_id, "BAD_POOL_ID");
    const res = await pool.query("SELECT * FROM pools WHERE id = $1 AND org_id = $2", [
      pid,
      actor.org_id,
    ]);
    return res.rows.map((r) => ({
      id: String(r.id),
      org_id: String(r.org_id),
      capacity: Number(r.capacity),
      reserved: Number(r.reserved),
      min_buffer: Number(r.min_buffer),
      status: String(r.status),
    }));
  });

  return router;
}
