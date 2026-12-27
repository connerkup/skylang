import type { ImportKind } from "./types";

export interface ImportPreset {
  id: ImportKind;
  label: string;
  systemName: string;
  summary: string;
  source: string;
}

export const IMPORT_PRESETS: ImportPreset[] = [
  {
    id: "sql",
    label: "SQL DDL",
    systemName: "LedgerImport",
    summary: "PostgreSQL accounts and transfers tables with CHECK bounds, UNIQUE keys, and FK links.",
    source: `CREATE TABLE accounts (
  id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  owner_email TEXT NOT NULL UNIQUE,
  balance BIGINT NOT NULL CHECK (balance >= 0),
  status TEXT NOT NULL CHECK (status IN ('Active', 'Frozen'))
);

CREATE TABLE transfers (
  id UUID PRIMARY KEY,
  account_id UUID NOT NULL REFERENCES accounts(id),
  amount BIGINT NOT NULL CHECK (amount > 0)
);`,
  },
  {
    id: "prisma",
    label: "Prisma Schema",
    systemName: "MultiTenantSaaS",
    summary: "Multi-tenant Workspace and Invoice Prisma models with enum status and relation fields.",
    source: `model Workspace {
  id        String         @id @default(uuid())
  slug      String         @unique
  seats     Int
  status    WorkspaceState @default(Active)
  invoices  Invoice[]
}

model Invoice {
  id          String    @id @default(uuid())
  workspaceId String
  amountCents Int
  paid        Boolean   @default(false)
  workspace   Workspace @relation(fields: [workspaceId], references: [id])
}

enum WorkspaceState {
  Active
  Suspended
}`,
  },
  {
    id: "express",
    label: "Express Routes",
    systemName: "PayoutApi",
    summary: "Authenticated Express route handlers lifted into starter contracts and a lift plan.",
    source: `app.post('/api/payouts', requireAuth, async (req, res) => {
  const { id, amount } = req.body;
  res.json({ ok: true });
});

app.get('/api/wallets/:id', requireAuth, async (req, res) => {
  const { id } = req.params;
  res.json({ id });
});`,
  },
];
