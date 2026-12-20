import path from "path";
import express from "express";
import { registerAccountRoutes } from "./accounts";
import { registerAdjustmentRoutes } from "./adjustments";
import { registerBatchRoutes } from "./batches";
import { registerDepositRoutes } from "./deposits";
import { registerEscrowRoutes } from "./escrow";
import { runMigrations } from "./infra";
import { registerRebateRoutes } from "./rebates";
import { registerSweepRoutes } from "./sweeps";
import { registerTransferRoutes } from "./transfers";

export function createApp(): express.Express {
  const app = express();
  app.use(express.json());
  app.get("/health", (_req, res) => {
    res.status(200).json({ status: "ok" });
  });
  app.get("/readyz", (_req, res) => {
    res.status(200).json({ status: "ok" });
  });
  registerAccountRoutes(app);
  registerDepositRoutes(app);
  registerTransferRoutes(app);
  registerEscrowRoutes(app);
  registerBatchRoutes(app);
  registerRebateRoutes(app);
  registerAdjustmentRoutes(app);
  registerSweepRoutes(app);
  return app;
}

async function main(): Promise<void> {
  const migrationsDir = path.resolve(__dirname, "..", "migrations");
  await runMigrations(migrationsDir);
  const port = Number(process.env.PORT || "8080");
  const app = createApp();
  app.listen(port, "127.0.0.1", () => {
    console.log(`VaultCore Guardrails listening on 127.0.0.1:${port}`);
  });
}

if (require.main === module) {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
