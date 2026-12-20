CREATE TABLE IF NOT EXISTS accounts (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    status VARCHAR(32) NOT NULL,
    tier VARCHAR(32) NOT NULL,
    balance INT NOT NULL,
    reserve_floor INT NOT NULL DEFAULT 0,
    collateral_pledged INT NOT NULL DEFAULT 0,
    escrow_locked INT NOT NULL DEFAULT 0,
    payout_hold INT NOT NULL DEFAULT 0,
    credit_drawn INT NOT NULL DEFAULT 0,
    daily_outflow INT NOT NULL DEFAULT 0,
    max_daily_outflow INT NOT NULL,
    override_cap INT NULL
);

CREATE TABLE IF NOT EXISTS escrows (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    account_id UUID NOT NULL REFERENCES accounts(id),
    amount INT NOT NULL,
    status VARCHAR(32) NOT NULL,
    disputed BOOLEAN NOT NULL DEFAULT FALSE
);
