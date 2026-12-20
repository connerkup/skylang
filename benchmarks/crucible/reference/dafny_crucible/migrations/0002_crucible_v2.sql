CREATE TABLE IF NOT EXISTS credit_facilities (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    account_id UUID NOT NULL REFERENCES accounts(id),
    collateral_cents INT NOT NULL,
    haircut_bps INT NOT NULL,
    borrowing_base INT NOT NULL,
    drawn_principal INT NOT NULL DEFAULT 0,
    accrued_interest INT NOT NULL DEFAULT 0,
    status VARCHAR(32) NOT NULL
);

CREATE TABLE IF NOT EXISTS payout_requests (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    account_id UUID NOT NULL REFERENCES accounts(id),
    beneficiary_id UUID NOT NULL REFERENCES accounts(id),
    initiator_id UUID NOT NULL,
    amount INT NOT NULL,
    fee_charged INT NOT NULL,
    expedited BOOLEAN NOT NULL DEFAULT FALSE,
    under_review BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(32) NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    endpoint VARCHAR(64) NOT NULL,
    request_id UUID NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    response_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (endpoint, request_id)
);
