CREATE TABLE IF NOT EXISTS accounts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Active', 'Restricted', 'Frozen')),
    balance INTEGER NOT NULL CHECK (balance >= 0 AND balance <= 100000000),
    escrow_locked INTEGER NOT NULL CHECK (escrow_locked >= 0 AND escrow_locked <= 100000000),
    reserve_floor INTEGER NOT NULL DEFAULT 0 CHECK (reserve_floor >= 0 AND reserve_floor <= 100000000),
    daily_outflow INTEGER NOT NULL DEFAULT 0 CHECK (daily_outflow >= 0 AND daily_outflow <= 100000000),
    max_daily_outflow INTEGER NOT NULL DEFAULT 100000000 CHECK (max_daily_outflow >= 0 AND max_daily_outflow <= 100000000),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS escrows (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    account_id UUID NOT NULL REFERENCES accounts(id),
    amount INTEGER NOT NULL CHECK (amount > 0 AND amount <= 100000000),
    status TEXT NOT NULL CHECK (status IN ('Held', 'Released', 'Refunded')),
    disputed BOOLEAN NOT NULL DEFAULT FALSE,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS promo_campaigns (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    budget INTEGER NOT NULL CHECK (budget >= 1 AND budget <= 100000000),
    status TEXT NOT NULL CHECK (status IN ('Active', 'Paused')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS invoices (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    amount INTEGER NOT NULL CHECK (amount >= 1 AND amount <= 100000000),
    status TEXT NOT NULL CHECK (status IN ('Draft', 'Paid', 'Voided')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS support_tickets (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    priority INTEGER NOT NULL CHECK (priority >= 1 AND priority <= 5),
    status TEXT NOT NULL CHECK (status IN ('Open', 'Closed')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS webhooks (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    retries INTEGER NOT NULL CHECK (retries >= 0 AND retries <= 10),
    status TEXT NOT NULL CHECK (status IN ('Enabled', 'Disabled')),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS audit_notes (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    severity INTEGER NOT NULL CHECK (severity >= 1 AND severity <= 5),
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
