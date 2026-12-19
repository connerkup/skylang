import * as path from "node:path";
import express, { NextFunction, Request, Response } from "express";
import { Pool } from "pg";
import { createExtARouter } from "./ext_a";
import { createExtBRouter } from "./ext_b";
import { requireAuth, runMigrations } from "./infra";
import { createLeasesRouter } from "./leases";
import { createPoolsRouter } from "./pools";

async function main() {
  const dbUrl = process.env.DATABASE_URL;
  if (!dbUrl) throw new Error("DATABASE_URL is required");
  const jwtSecret = process.env.JWT_SECRET || "dev-secret";
  const port = Number(process.env.PORT || "3000");

  const pool = new Pool({ connectionString: dbUrl, max: 16 });
  const migrationsDir = path.resolve(__dirname, "..", "migrations");
  await runMigrations(pool, migrationsDir);

  const app = express();
  app.use(express.json());
  app.use((err: unknown, _req: Request, res: Response, next: NextFunction) => {
    if (err instanceof SyntaxError) {
      return res.status(400).json({ error: "INVALID_JSON" });
    }
    return next(err);
  });

  app.get("/livez", (_req, res) => res.json({ ok: true }));
  app.get("/readyz", async (_req, res) => {
    try {
      await pool.query("SELECT 1");
      return res.json({ ok: true });
    } catch {
      return res.status(503).json({ ok: false });
    }
  });

  const auth = requireAuth(jwtSecret);
  app.use(createPoolsRouter(pool, auth));
  app.use(createLeasesRouter(pool, auth));
  app.use(createExtARouter(pool, auth));
  app.use(createExtBRouter(pool, auth));

  const server = app.listen(port, "127.0.0.1", () => {
    // ready
  });

  const shutdown = () => {
    server.close(() => {
      void pool.end().finally(() => process.exit(0));
    });
  };
  process.on("SIGTERM", shutdown);
  process.on("SIGINT", shutdown);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
