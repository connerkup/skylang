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

interface NoteRow {
  id: string;
  tenant_id: string;
  severity: number;
  version: number;
}

export function registerNoteRoutes(app: Express): void {
  registerPost(app, "/addauditnote", async (req, res) => {
    const body = reqBodyObject(req);
    const id = body.note_id !== undefined ? reqUuid(body.note_id, "note_id") : crypto.randomUUID();
    const severity = reqInt(body.severity, "severity", 1, 5);
    await withIdempotentTx(req, res, "/addauditnote", body, async (client, actor) => {
      if (actor.role !== "Supervisor" && actor.role !== "Admin") {
        throw new HttpError(403, "Supervisor or Admin role required");
      }
      const q = await client.query<NoteRow>(
        `INSERT INTO audit_notes (id, tenant_id, severity, version)
         VALUES ($1, $2, $3, 1) RETURNING *`,
        [id, actor.tenant_id, severity]
      );
      return { statusCode: 200, body: q.rows[0] };
    });
  });

  registerGet(app, "/getauditnote", async (req, res) => {
    const actor = requireAuth(req);
    const id = reqUuid(req.query.id, "id");
    const q = await getPool().query<NoteRow>("SELECT * FROM audit_notes WHERE id = $1", [id]);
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
