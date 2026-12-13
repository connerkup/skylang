CREATE TABLE IF NOT EXISTS policy_accounts (
  id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  balance INT NOT NULL CHECK (balance >= 0 AND balance <= 1000000000),
  daily_limit INT NOT NULL CHECK (daily_limit >= 0 AND daily_limit <= 1000000000),
  daily_settled INT NOT NULL CHECK (daily_settled >= 0 AND daily_settled <= 1000000000),
  daily_reserved INT NOT NULL CHECK (daily_reserved >= 0 AND daily_reserved <= 1000000000),
  max_tx INT NOT NULL CHECK (max_tx >= 0 AND max_tx <= 10000000),
  approval_above INT NOT NULL CHECK (approval_above >= 0 AND approval_above <= 10000000),
  status TEXT NOT NULL CHECK (status IN ('Active', 'Frozen'))
);

CREATE TABLE IF NOT EXISTS transfer_holds (
  id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  account_id UUID NOT NULL REFERENCES policy_accounts(id),
  initiator_id UUID NOT NULL,
  amount INT NOT NULL CHECK (amount >= 1 AND amount <= 10000000),
  fee INT NOT NULL DEFAULT 0 CHECK (fee >= 0 AND fee <= 50000 AND fee <= amount),
  settled_amount INT NOT NULL CHECK (settled_amount >= 0 AND settled_amount <= 10000000),
  refunded_amount INT NOT NULL CHECK (refunded_amount >= 0 AND refunded_amount <= settled_amount),
  status TEXT NOT NULL CHECK (status IN ('PendingApproval', 'Settled', 'Voided'))
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
  endpoint TEXT NOT NULL,
  request_id UUID NOT NULL,
  request_hash TEXT NOT NULL,
  http_status INT,
  response JSONB,
  PRIMARY KEY (endpoint, request_id)
);
