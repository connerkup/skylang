import path from "node:path";
import express from "express";
import type { NextFunction, Request, Response } from "express";
import { HttpError, runMigrations } from "./core/infra";
import { batchesRouter } from "./routes/batches";
import { clustersRouter } from "./routes/clusters";
import { reservationsRouter } from "./routes/reservations";

const app = express();
app.use(express.json());

app.get("/health", (_req, res) => res.json({ status: "ok" }));
app.get("/readyz", (_req, res) => res.json({ status: "ok" }));

app.use(clustersRouter);
app.use(batchesRouter);
app.use(reservationsRouter);

app.use((err: unknown, _req: Request, res: Response, _next: NextFunction) => {
  if (err instanceof HttpError) {
    return res.status(err.statusCode).json({ error: err.message });
  }
  console.error(err);
  return res.status(500).json({ error: "internal server error" });
});

async function main(): Promise<void> {
  const migrationsDir = path.resolve(__dirname, "..", "migrations");
  await runMigrations(migrationsDir);
  const port = Number(process.env.PORT || "8000");
  app.listen(port, "127.0.0.1", () => {
    console.log(`AllocVerify TS listening on ${port}`);
  });
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
