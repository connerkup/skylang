CREATE TABLE IF NOT EXISTS idempotency_keys (
  endpoint TEXT NOT NULL,
  request_id UUID NOT NULL,
  request_hash TEXT NOT NULL,
  http_status INT,
  response JSONB,
  PRIMARY KEY (endpoint, request_id)
);
