import { Express } from "express";
import { EscrowRow, loadEscrow } from "../core/escrow";
import { HttpError, registerPost, reqBodyObject, reqUuid, withIdempotentTx } from "../core/infra";

export function registerDisputeRoutes(app: Express): void {
  registerPost(app, "/opendispute", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/opendispute", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") {
        throw new HttpError(409, "escrow is not Held");
      }
      if (esc.disputed) {
        throw new HttpError(409, "escrow already disputed");
      }
      const q = await client.query<EscrowRow>(
        `UPDATE escrows SET disputed = TRUE, version = version + 1 WHERE id = $1 RETURNING *`,
        [escrowId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerPost(app, "/resolvedispute", async (req, res) => {
    const body = reqBodyObject(req);
    const escrowId = reqUuid(body.escrow_id, "escrow_id");
    await withIdempotentTx(req, res, "/resolvedispute", body, async (client, actor) => {
      if (actor.role !== "Admin") {
        throw new HttpError(403, "Admin role required");
      }
      const esc = await loadEscrow(client, escrowId, actor.tenant_id);
      if (esc.status !== "Held") {
        throw new HttpError(409, "escrow is not Held");
      }
      if (!esc.disputed) {
        throw new HttpError(409, "escrow is not disputed");
      }
      const q = await client.query<EscrowRow>(
        `UPDATE escrows SET disputed = FALSE, version = version + 1 WHERE id = $1 RETURNING *`,
        [escrowId]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });
}
