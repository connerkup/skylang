# Engineering Ticket: Q1 GPU Cluster Reservations, Batch Admission & Rebalancing

## Context

The v1 AllocVerify service currently provides basic cluster provisioning (`CreateCluster`), configuration (`ConfigureCluster`), power adjustments (`AdjustPower`), and cluster lookup (`GetCluster`). It predates batch workload admission, exclusive time-slot reservations, and multi-cluster capacity rebalancing.

## Sprint Deliverables

Implement all remaining functionality so the service strictly satisfies `docs/policies.md` (and `core/constitution.lx` in SkyLang, or `spec/constitution.dfy` and `spec/obligations.dfy` in Dafny):

1. **Legacy Cluster Fixes & Multi-Cluster Rebalancing (`clusters`)**
   - Update `ConfigureCluster` so capacity conservation and `Maintenance` entry account for `reserved_gpus` as well as `allocated_gpus`.
   - Implement `POST /rebalanceclusters` moving capacity between distinct `src_id` and `dst_id` clusters while verifying spare failover headroom on a distinct `standby_id` cluster.
   - Guard opposite-order concurrent `RebalanceClusters` calls against deadlocks (`40P01`).
   - Implement `GET /clusterheadroom?cluster_id=<uuid>` with strict tenant isolation.
2. **Batch Workload Admission (`batches`)**
   - Implement `POST /submitbatch` accepting up to 4 `JobSpec` items with full per-job parity/bounds validation, anchor-job requirement (`exists`), critical-job limit (`count <= 1`), overflow-safe totals (`sum`), lead-job capture (`jobs[0].gpus`), and power ramp check.
   - Implement `POST /completebatch` and `POST /preemptbatch` (enforcing initiator separation of duties on preemption and `power_ramp_limit` on cluster power release).
   - Implement `GET /getbatch?id=<uuid>`.
3. **Exclusive Time-Slot Reservations (`reservations`)**
   - Add `reservations` schema with a conditional partial unique index on `(tenant_id, workload_key) WHERE status = 'Active'`.
   - Implement `POST /bookslot`, `POST /rescheduleslot` (self-overlap allowed, other active overlap rejected), `POST /releaseslot`, `POST /cancelslot`, and `POST /migrateslot` (distinct source/target clusters).
   - Serialize concurrent reservation bookings/moves to prevent overlapping active time slots and duplicate active `(tenant_id, workload_key)`.
   - Implement `GET /getreservation?id=<uuid>`.
4. **Durability & Idempotency**
   - All 12 mutating `POST` endpoints must enforce `ExactlyOnce` idempotency keyed by `(endpoint, request_id)` with canonical payload hashing (`409` on key reuse with changed payload).
   - All migrations must be idempotent and run automatically at service startup.
