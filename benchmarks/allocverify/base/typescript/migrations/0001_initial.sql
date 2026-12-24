CREATE TABLE IF NOT EXISTS clusters (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL,
  tier TEXT NOT NULL,
  status TEXT NOT NULL,
  capacity_gpus INTEGER NOT NULL,
  allocated_gpus INTEGER NOT NULL,
  reserved_gpus INTEGER NOT NULL,
  power_budget_kw INTEGER NOT NULL,
  power_draw_kw INTEGER NOT NULL,
  max_ramp_kw INTEGER NOT NULL
);
