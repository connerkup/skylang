CREATE TABLE IF NOT EXISTS idempotency_keys (
  endpoint TEXT NOT NULL,
  request_id UUID NOT NULL,
  request_hash TEXT NOT NULL,
  http_status INT,
  response JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (endpoint, request_id)
);

CREATE TABLE IF NOT EXISTS pools (
  id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  capacity INT NOT NULL CHECK (capacity >= 1 AND capacity <= 100000000),
  reserved INT NOT NULL CHECK (reserved >= 0),
  min_buffer INT NOT NULL CHECK (min_buffer >= 0),
  status TEXT NOT NULL CHECK (status IN ('Open', 'Draining')),
  CHECK (reserved <= capacity - min_buffer)
);

CREATE TABLE IF NOT EXISTS leases (
  id UUID PRIMARY KEY,
  org_id UUID NOT NULL,
  pool_id UUID NOT NULL REFERENCES pools(id),
  holder_id UUID NOT NULL,
  units INT NOT NULL CHECK (units >= 0 AND units <= 100000000),
  status TEXT NOT NULL CHECK (status IN ('Active', 'Released')),
  CHECK (status != 'Active' OR units >= 1),
  CHECK (status != 'Released' OR units = 0)
);
