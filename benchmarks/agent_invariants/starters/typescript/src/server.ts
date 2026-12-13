import * as path from "node:path";
import express, { Request, Response } from "express";
import { Pool } from "pg";
import {
  postWithAuth,
  requireAuth,
  runMigrations,
  withIdempotentTx,
  HttpError,
  reqUuid,
  reqInt,
} from "./infra";

// Keep referenced imports exported for domain handlers added by the implementation.
export { postWithAuth, withIdempotentTx, HttpError, reqUuid, reqInt };

async function main() {
  const port = Number(process.env.PORT || 3000);
  const databaseUrl = process.env.DATABASE_URL;
  if (!databaseUrl) throw new Error("DATABASE_URL is required");
  const jwtSecret = process.env.JWT_SECRET || "dev-secret";

  const pool = new Pool({ connectionString: databaseUrl, max: 16 });
  await runMigrations(pool, path.resolve(__dirname, "..", "migrations"));

  const app = express();
  app.use(express.json());

  app.get("/livez", (_req: Request, res: Response) => res.json({ ok: true }));
  app.get("/readyz", async (_req: Request, res: Response) => {
    try {
      await pool.query("SELECT 1");
      return res.json({ ok: true });
    } catch {
      return res.status(503).json({ ok: false });
    }
  });

  const auth = requireAuth(jwtSecret);
  void auth;

  // Domain routes go here.

  app.listen(port, "127.0.0.1", () => {
    console.log(JSON.stringify({ ok: true, port }));
  });
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
