CREATE TABLE IF NOT EXISTS accounts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Active', 'Restricted', 'Frozen')),
    tier TEXT NOT NULL CHECK (tier IN ('Standard', 'Growth', 'Enterprise')),
    balance INTEGER NOT NULL CHECK (balance >= 0 AND balance <= 2000000000),
    escrow_locked INTEGER NOT NULL CHECK (escrow_locked >= 0 AND escrow_locked <= 1000000000),
    reserve_floor INTEGER NOT NULL DEFAULT 0 CHECK (reserve_floor >= 0 AND reserve_floor <= 2000000000),
    daily_outflow INTEGER NOT NULL DEFAULT 0 CHECK (daily_outflow >= 0 AND daily_outflow <= 1000000000),
    max_daily_outflow INTEGER NOT NULL DEFAULT 1000000000 CHECK (max_daily_outflow >= 0 AND max_daily_outflow <= 1000000000),
    override_cap INTEGER NULL CHECK (override_cap IS NULL OR (override_cap >= 0 AND override_cap <= 1000000000)),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS escrows (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    account_id UUID NOT NULL REFERENCES accounts(id),
    amount INTEGER NOT NULL CHECK (amount >= 1 AND amount <= 1000000000),
    status TEXT NOT NULL CHECK (status IN ('Held', 'Settled', 'Refunded')),
    disputed BOOLEAN NOT NULL DEFAULT FALSE,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS settlement_batches (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    payer_id UUID NOT NULL REFERENCES accounts(id),
    primary_payee_id UUID NOT NULL REFERENCES accounts(id),
    secondary_payee_id UUID NOT NULL REFERENCES accounts(id),
    fee_account_id UUID NOT NULL REFERENCES accounts(id),
    tier_bps INTEGER NOT NULL CHECK (tier_bps IN (0, 50, 150, 275)),
    gross_amount INTEGER NOT NULL CHECK (gross_amount >= 1 AND gross_amount <= 500000000),
    fee_captured INTEGER NOT NULL CHECK (fee_captured >= 0),
    primary_share INTEGER NOT NULL CHECK (primary_share >= 0),
    secondary_share INTEGER NOT NULL CHECK (secondary_share >= 0),
    gross_refunded INTEGER NOT NULL DEFAULT 0 CHECK (gross_refunded >= 0 AND gross_refunded <= gross_amount),
    fee_refunded INTEGER NOT NULL DEFAULT 0 CHECK (fee_refunded >= 0 AND fee_refunded <= fee_captured),
    primary_refunded INTEGER NOT NULL DEFAULT 0 CHECK (primary_refunded >= 0 AND primary_refunded <= primary_share),
    secondary_refunded INTEGER NOT NULL DEFAULT 0 CHECK (secondary_refunded >= 0 AND secondary_refunded <= secondary_share),
    status TEXT NOT NULL CHECK (status IN ('Settled', 'PartiallyRefunded', 'FullyRefunded')),
    CHECK (primary_share + secondary_share + fee_captured = gross_amount),
    CHECK (primary_refunded + secondary_refunded + fee_refunded = gross_refunded),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS batch_invoices (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    payer_id UUID NOT NULL REFERENCES accounts(id),
    merchant_id UUID NOT NULL REFERENCES accounts(id),
    lines JSONB NOT NULL CHECK (jsonb_typeof(lines) = 'array' AND jsonb_array_length(lines) <= 2),
    charge_total INTEGER NOT NULL CHECK (charge_total >= 0 AND charge_total <= 1800000000),
    credit_total INTEGER NOT NULL CHECK (credit_total >= 0 AND credit_total <= 1800000000),
    tax_total INTEGER NOT NULL CHECK (tax_total >= 0 AND tax_total <= 200000000),
    grand_net INTEGER NOT NULL CHECK (grand_net = charge_total + tax_total - credit_total),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    tenant_id UUID NOT NULL,
    endpoint TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, endpoint, idempotency_key)
);
