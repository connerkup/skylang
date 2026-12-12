CREATE TABLE products (
    id UUID PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    price NUMERIC(12,2) NOT NULL,
    stock INT NOT NULL,
    CONSTRAINT non_negative_stock CHECK (stock >= 0),
    CONSTRAINT valid_price CHECK (price > 0.00),
    CONSTRAINT price_ceiling CHECK (price <= 1000000.00)
);

CREATE TABLE orders (
    id UUID PRIMARY KEY,
    customer_email VARCHAR(255) NOT NULL,
    total_amount NUMERIC(12,2) NOT NULL,
    status VARCHAR(50) NOT NULL,
    CONSTRAINT non_negative_total CHECK (total_amount >= 0),
    CHECK (status IN ('Pending', 'Fulfilled', 'Cancelled'))
);

CREATE TABLE lx_contract_executions (
    contract_name TEXT NOT NULL,
    idempotency_key UUID NOT NULL,
    request_hash CHAR(64) NOT NULL,
    response JSONB,
    http_status INT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (contract_name, idempotency_key),
    CONSTRAINT lx_contract_execution_completed CHECK (
      (response IS NULL AND http_status IS NULL AND completed_at IS NULL)
      OR (response IS NOT NULL AND http_status IS NOT NULL AND completed_at IS NOT NULL)
    )
);

CREATE TABLE lx_outbox (
    event_id UUID PRIMARY KEY,
    contract_name TEXT NOT NULL,
    idempotency_key UUID NOT NULL,
    effect_name TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    dispatching_at TIMESTAMPTZ,
    dispatched_at TIMESTAMPTZ,
    attempts INT NOT NULL DEFAULT 0,
    UNIQUE (contract_name, idempotency_key, effect_name),
    FOREIGN KEY (contract_name, idempotency_key)
      REFERENCES lx_contract_executions(contract_name, idempotency_key)
);

CREATE TABLE lx_inbox (
    consumer_name TEXT NOT NULL,
    event_id UUID NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer_name, event_id)
);
