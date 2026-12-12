CREATE TABLE gridskus (
    id UUID PRIMARY KEY,
    sku_code VARCHAR(255) NOT NULL,
    part_class VARCHAR(255) NOT NULL,
    unit_weight_kg NUMERIC(16,0) NOT NULL,
    max_crate_kg NUMERIC(16,0) NOT NULL,
    unit_price NUMERIC(12,2) NOT NULL,
    tier_discount_bps NUMERIC(16,0) NOT NULL,
    CONSTRAINT positive_weight CHECK ((unit_weight_kg >= 1) AND (unit_weight_kg <= 10000)),
    CONSTRAINT valid_crate_limit CHECK ((max_crate_kg >= unit_weight_kg) AND (max_crate_kg <= 100000)),
    CONSTRAINT bounded_price CHECK ((unit_price >= 0.01) AND (unit_price <= 500000.00)),
    CONSTRAINT bounded_discount CHECK ((tier_discount_bps >= 0) AND (tier_discount_bps <= 2500)),
    UNIQUE (sku_code)
);

CREATE TABLE b2baccounts (
    id UUID PRIMARY KEY,
    org_id UUID NOT NULL,
    account_code VARCHAR(255) NOT NULL,
    credit_limit NUMERIC(12,2) NOT NULL,
    exposure NUMERIC(12,2) NOT NULL,
    credit_hold BOOLEAN NOT NULL,
    CONSTRAINT non_negative_exposure CHECK (exposure >= 0.00),
    CONSTRAINT non_negative_limit CHECK (credit_limit >= 0.00),
    CONSTRAINT within_credit_limit CHECK (exposure <= credit_limit),
    UNIQUE (account_code)
);

CREATE TABLE depotlots (
    id UUID PRIMARY KEY,
    org_id UUID NOT NULL,
    sku_id UUID NOT NULL REFERENCES gridskus(id),
    depot_code VARCHAR(255) NOT NULL,
    lot_code VARCHAR(255) NOT NULL,
    on_hand NUMERIC(16,0) NOT NULL,
    available NUMERIC(16,0) NOT NULL,
    allocated NUMERIC(16,0) NOT NULL,
    quarantined NUMERIC(16,0) NOT NULL,
    qc_status VARCHAR(50) NOT NULL,
    inspected_at TIMESTAMPTZ,
    CONSTRAINT non_negative_buckets CHECK ((((on_hand >= 0) AND (available >= 0)) AND (allocated >= 0)) AND (quarantined >= 0)),
    CONSTRAINT bounded_lot_buckets CHECK ((((on_hand <= 100000000) AND (available <= 100000000)) AND (allocated <= 100000000)) AND (quarantined <= 100000000)),
    CONSTRAINT lot_conservation CHECK (on_hand = ((available + allocated) + quarantined)),
    CONSTRAINT cleared_requires_timestamp CHECK ((qc_status <> 'Cleared') OR (inspected_at IS NOT NULL)),
    CONSTRAINT quarantined_blocks_allocation CHECK ((qc_status = 'Cleared') OR ((available = 0) AND (allocated = 0))),
    CHECK (qc_status IN ('Quarantined', 'Cleared', 'Rejected')),
    UNIQUE (depot_code, lot_code)
);

CREATE INDEX idx_depotlots_org_id_qc_status ON depotlots (org_id, qc_status);

CREATE TABLE gridorders (
    id UUID PRIMARY KEY,
    org_id UUID NOT NULL,
    account_id UUID NOT NULL REFERENCES b2baccounts(id),
    lot_id UUID NOT NULL REFERENCES depotlots(id),
    sku_id UUID NOT NULL REFERENCES gridskus(id),
    ordered_qty NUMERIC(16,0) NOT NULL,
    shipped_qty NUMERIC(16,0) NOT NULL,
    crate_count NUMERIC(16,0) NOT NULL,
    quoted_total NUMERIC(12,2) NOT NULL,
    status VARCHAR(50) NOT NULL,
    CONSTRAINT positive_ordered CHECK ((ordered_qty >= 1) AND (ordered_qty <= 10000)),
    CONSTRAINT bounded_shipped CHECK ((shipped_qty >= 0) AND (shipped_qty <= ordered_qty)),
    CONSTRAINT positive_crates CHECK (crate_count >= 1),
    CONSTRAINT non_negative_quote CHECK (quoted_total >= 0.00),
    CHECK (status IN ('Allocated', 'PartialShipped', 'Fulfilled', 'Cancelled'))
);

CREATE INDEX idx_gridorders_org_id_status ON gridorders (org_id, status);

CREATE TABLE shipmentbatchs (
    id UUID PRIMARY KEY,
    org_id UUID NOT NULL,
    order_id UUID NOT NULL REFERENCES gridorders(id),
    lot_id UUID NOT NULL REFERENCES depotlots(id),
    qty NUMERIC(16,0) NOT NULL,
    crate_count NUMERIC(16,0) NOT NULL,
    dispatched_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT positive_batch_qty CHECK (qty >= 1),
    CONSTRAINT positive_batch_crates CHECK (crate_count >= 1)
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
