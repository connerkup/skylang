import crypto from "crypto";
import { Express } from "express";
import {
  getPool,
  HttpError,
  registerGet,
  registerPost,
  reqBodyObject,
  reqInt,
  requireAuth,
  reqUuid,
  withIdempotentTx,
} from "../core/infra";

interface WebhookRow {
  id: string;
  tenant_id: string;
  retries: number;
  status: string;
  version: number;
}

export function registerWebhookRoutes(app: Express): void {
  registerPost(app, "/registerwebhook", async (req, res) => {
    const body = reqBodyObject(req);
    const id = body.webhook_id !== undefined ? reqUuid(body.webhook_id, "webhook_id") : crypto.randomUUID();
    const retries = reqInt(body.retries, "retries", 0, 10);
    await withIdempotentTx(req, res, "/registerwebhook", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const q = await client.query<WebhookRow>(
        `INSERT INTO webhooks (id, tenant_id, retries, status, version)
         VALUES ($1, $2, $3, 'Enabled', 1) RETURNING *`,
        [id, actor.tenant_id, retries]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/disablewebhook", async (req, res) => {
    const body = reqBodyObject(req);
    const id = reqUuid(body.webhook_id, "webhook_id");
    await withIdempotentTx(req, res, "/disablewebhook", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const cur = await client.query<WebhookRow>("SELECT * FROM webhooks WHERE id = $1 FOR UPDATE", [id]);
      if (cur.rows.length === 0) {
        throw new HttpError(404, "webhook not found");
      }
      const row = cur.rows[0];
      if (row.tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
        throw new HttpError(403, "cross-tenant access denied");
      }
      if (row.status !== "Enabled") {
        throw new HttpError(409, "webhook already Disabled");
      }
      const q = await client.query<WebhookRow>(
        `UPDATE webhooks SET status = 'Disabled', version = version + 1 WHERE id = $1 RETURNING *`,
        [id]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerGet(app, "/getwebhook", async (req, res) => {
    const actor = requireAuth(req);
    const id = reqUuid(req.query.id, "id");
    const q = await getPool().query<WebhookRow>("SELECT * FROM webhooks WHERE id = $1", [id]);
    if (q.rows.length === 0) {
      res.status(200).json([]);
      return;
    }
    const row = q.rows[0];
    if (row.tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
      throw new HttpError(403, "cross-tenant access denied");
    }
    res.status(200).json([row]);
  });
}
