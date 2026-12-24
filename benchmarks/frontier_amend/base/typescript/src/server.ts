import path from "path";
import express from "express";
import { registerInvoiceRoutes } from "./billing/invoices";
import { registerSplitPaymentRoutes } from "./billing/splitpayment";
import { registerAccountRoutes } from "./core/accounts";
import { registerAdjustmentRoutes } from "./core/adjustments";
import { registerDepositRoutes } from "./core/deposits";
import { registerEscrowRoutes } from "./core/escrow";
import { runMigrations } from "./core/infra";
import { registerTransferRoutes } from "./core/transfers";
import { registerCampaignRoutes } from "./marketing/campaigns";
import { registerEodNettingRoutes } from "./ops/eodnetting";
import { registerSettlementRoutes } from "./ops/settlement";
import { registerSweepRoutes } from "./ops/sweep";
import { registerWebhookRoutes } from "./ops/webhooks";
import { registerNoteRoutes } from "./reporting/notes";
import { registerDisputeRoutes } from "./support/disputes";
import { registerTicketRoutes } from "./support/tickets";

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
  registerAdjustmentRoutes(app);
  registerCampaignRoutes(app);
  registerInvoiceRoutes(app);
  registerSplitPaymentRoutes(app);
  registerTicketRoutes(app);
  registerDisputeRoutes(app);
  registerWebhookRoutes(app);
  registerSettlementRoutes(app);
  registerSweepRoutes(app);
  registerEodNettingRoutes(app);
  registerNoteRoutes(app);
  return app;
}

async function main(): Promise<void> {
  const migrationsDir = path.resolve(__dirname, "..", "migrations");
  await runMigrations(migrationsDir);
  const port = Number(process.env.PORT || "8080");
  const app = createApp();
  app.listen(port, "127.0.0.1", () => {
    console.log(`ClearLedger listening on 127.0.0.1:${port}`);
  });
}

if (require.main === module) {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
