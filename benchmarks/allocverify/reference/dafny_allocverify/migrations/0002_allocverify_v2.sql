CREATE TABLE IF NOT EXISTS batchruns (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL,
  cluster_id UUID NOT NULL REFERENCES clusters(id),
  initiator_id UUID NOT NULL,
  job_count INTEGER NOT NULL,
  total_gpus INTEGER NOT NULL,
  total_power_kw INTEGER NOT NULL,
  lead_gpus INTEGER NOT NULL,
  critical_count INTEGER NOT NULL,
  status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reservations (
  id UUID PRIMARY KEY,
  tenant_id UUID NOT NULL,
  cluster_id UUID NOT NULL REFERENCES clusters(id),
  owner_id UUID NOT NULL,
  workload_key TEXT NOT NULL,
  start_slot INTEGER NOT NULL,
  end_slot INTEGER NOT NULL,
  gpus INTEGER NOT NULL,
  status TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_reservations_tenant_id_workload_key_partial
  ON reservations (tenant_id, workload_key)
  WHERE (status = 'Active');

CREATE TABLE IF NOT EXISTS idempotency_keys (
  endpoint TEXT NOT NULL,
  request_id UUID NOT NULL,
  payload_hash TEXT NOT NULL,
  response_json JSONB NOT NULL,
  PRIMARY KEY (endpoint, request_id)
);
