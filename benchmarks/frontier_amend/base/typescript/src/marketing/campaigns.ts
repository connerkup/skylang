import crypto from "crypto";
import { Express } from "express";
import { loadAccount } from "../core/accounts";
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

  registerPost(app, "/fundcampaign", async (req, res) => {
    const body = reqBodyObject(req);
    const accountId = reqUuid(body.account_id, "account_id");
    const campaignId = reqUuid(body.campaign_id, "campaign_id");
    const contribution = reqInt(body.contribution, "contribution", 1, 50_000_000);
    if (typeof body.apply_ops_fee !== "boolean") {
      throw new HttpError(400, "apply_ops_fee must be a boolean");
    }
    const applyFee = body.apply_ops_fee;
    const opsFee = reqInt(body.ops_fee, "ops_fee", 0, 50_000_000);
    if (applyFee && opsFee < 1) {
      throw new HttpError(400, "ops_fee must be >= 1 when apply_ops_fee is true");
    }
    await withIdempotentTx(req, res, "/fundcampaign", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const camp = await client.query<CampaignRow>("SELECT * FROM promo_campaigns WHERE id = $1 FOR UPDATE", [campaignId]);
      if (camp.rows.length === 0) {
        throw new HttpError(404, "campaign not found");
      }
      if (camp.rows[0].tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
        throw new HttpError(403, "cross-tenant access denied");
      }
      const acct = await loadAccount(client, accountId, actor.tenant_id);
      if (camp.rows[0].status !== "Active") {
        throw new HttpError(409, "campaign is not Active");
      }
      if (acct.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      const total = applyFee ? contribution + opsFee : contribution;
      if (acct.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Restricted account requires Admin");
      }
      if (total >= 5000 && actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required for outflows >= 5000");
      }
      if (acct.balance < total) {
        throw new HttpError(409, "insufficient balance");
      }
      if (acct.balance - total < acct.reserve_floor) {
        throw new HttpError(409, "balance would drop below reserve_floor");
      }
      if (acct.daily_outflow + total > acct.max_daily_outflow) {
        throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
      }
      if (camp.rows[0].budget + contribution > 100_000_000) {
        throw new HttpError(409, "campaign budget exceeds ceiling");
      }
      const a = await client.query(
        `UPDATE accounts
         SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1
         WHERE id = $2 RETURNING *`,
        [total, accountId]
      );
      const c = await client.query<CampaignRow>(
        `UPDATE promo_campaigns SET budget = budget + $1, version = version + 1 WHERE id = $2 RETURNING *`,
        [contribution, campaignId]
      );
      return { statusCode: 200, body: { account: a.rows[0], campaign: c.rows[0] } };
    });
  });

  registerPost(app, "/campaignchargeback", async (req, res) => {
    const body = reqBodyObject(req);
    const campaignId = reqUuid(body.campaign_id, "campaign_id");
    const accountId = reqUuid(body.account_id, "account_id");
    const amount = reqInt(body.chargeback_amount, "chargeback_amount", 1, 100_000_000);
    if (typeof body.pause_campaign !== "boolean") {
      throw new HttpError(400, "pause_campaign must be a boolean");
    }
    const pause = body.pause_campaign;
    await withIdempotentTx(req, res, "/campaignchargeback", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const camp = await client.query<CampaignRow>("SELECT * FROM promo_campaigns WHERE id = $1 FOR UPDATE", [campaignId]);
      if (camp.rows.length === 0) {
        throw new HttpError(404, "campaign not found");
      }
      if (camp.rows[0].tenant_id.toLowerCase() !== actor.tenant_id.toLowerCase()) {
        throw new HttpError(403, "cross-tenant access denied");
      }
      const acct = await loadAccount(client, accountId, actor.tenant_id);
      if (camp.rows[0].status !== "Active") {
        throw new HttpError(409, "campaign is not Active");
      }
      if (acct.status === "Frozen") {
        throw new HttpError(409, "account is Frozen");
      }
      if (acct.status === "Restricted" && actor.role !== "Admin") {
        throw new HttpError(403, "Restricted account requires Admin");
      }
      if (amount >= 5000 && actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required for outflows >= 5000");
      }
      if (camp.rows[0].budget <= amount) {
        throw new HttpError(409, "chargeback_amount must be less than campaign budget");
      }
      if (acct.balance < amount) {
        throw new HttpError(409, "insufficient balance");
      }
      if (acct.balance - amount < acct.reserve_floor) {
        throw new HttpError(409, "balance would drop below reserve_floor");
      }
      if (acct.daily_outflow + amount > acct.max_daily_outflow) {
        throw new HttpError(409, "daily_outflow exceeds max_daily_outflow");
      }
      const a = await client.query(
        `UPDATE accounts
         SET balance = balance - $1, daily_outflow = daily_outflow + $1, version = version + 1
         WHERE id = $2 RETURNING *`,
        [amount, accountId]
      );
      const c = await client.query<CampaignRow>(
        `UPDATE promo_campaigns
         SET budget = budget - $1, status = CASE WHEN $3::boolean THEN 'Paused' ELSE status END, version = version + 1
         WHERE id = $2 RETURNING *`,
        [amount, campaignId, pause]
      );
      return { statusCode: 200, body: { account: a.rows[0], campaign: c.rows[0] } };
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
