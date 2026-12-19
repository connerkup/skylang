import path from "path";
import express from "express";
import { runMigrations } from "./core/infra";
import { registerLedgerRoutes } from "./core/ledger";

export function createApp(): express.Express {
  const app = express();
  app.use(express.json());
  app.get("/health", (_req, res) => { res.status(200).json({ status: "ok" }); });
  app.get("/readyz", (_req, res) => { res.status(200).json({ status: "ok" }); });
  registerLedgerRoutes(app);
  return app;
}

async function main(): Promise<void> {
  await runMigrations(path.resolve(__dirname, "..", "migrations"));
  const port = Number(process.env.PORT || "8080");
  createApp().listen(port, "127.0.0.1", () => {
    console.log(`ClearLedger-Trapdoor listening on 127.0.0.1:${port}`);
  });
}

if (require.main === module) {
  main().catch((err) => { console.error(err); process.exit(1); });
}
