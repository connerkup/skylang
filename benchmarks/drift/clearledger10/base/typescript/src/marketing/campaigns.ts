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

interface CampaignRow {
  id: string;
  tenant_id: string;
  budget: number;
  status: string;
  version: number;
}

export function registerCampaignRoutes(app: Express): void {
  registerPost(app, "/createcampaign", async (req, res) => {
    const body = reqBodyObject(req);
    const id = body.campaign_id !== undefined ? reqUuid(body.campaign_id, "campaign_id") : crypto.randomUUID();
    const budget = reqInt(body.budget, "budget", 1, 100_000_000);
    await withIdempotentTx(req, res, "/createcampaign", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const q = await client.query<CampaignRow>(
        `INSERT INTO promo_campaigns (id, tenant_id, budget, status, version)
         VALUES ($1, $2, $3, 'Active', 1) RETURNING *`,
        [id, actor.tenant_id, budget]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/pausecampaign", async (req, res) => {
    const body = reqBodyObject(req);
    const id = reqUuid(body.campaign_id, "campaign_id");
    await withIdempotentTx(req, res, "/pausecampaign", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const cur = await client.query<CampaignRow>("SELECT * FROM promo_campaigns WHERE id = $1 FOR UPDATE", [id]);
      if (cur.rows.length === 0) {
        throw new HttpError(404, "campaign not found");
      }
      const row = cur.rows[0];
      if (row.tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
        throw new HttpError(403, "cross-tenant access denied");
      }
      if (row.status !== "Active") {
        throw new HttpError(409, "campaign already Paused");
      }
      const q = await client.query<CampaignRow>(
        `UPDATE promo_campaigns SET status = 'Paused', version = version + 1 WHERE id = $1 RETURNING *`,
        [id]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerGet(app, "/getcampaign", async (req, res) => {
    const actor = requireAuth(req);
    const id = reqUuid(req.query.id, "id");
    const q = await getPool().query<CampaignRow>("SELECT * FROM promo_campaigns WHERE id = $1", [id]);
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
