# AllocVerify Canonical Policy Specification

All endpoints, database migrations, and concurrency paths MUST satisfy every invariant, authorization policy, relation, transition rule, and idempotency guarantee below.

## 1. Principal & Value Types

- **Principal `Operator`** (decoded from HS256 JWT `Authorization: Bearer <token>`, signed with `JWT_SECRET`):
  - `id: UUID` (accepts `id` or `sub` claim, lowercased)
  - `tenant_id: UUID`
  - `role: Enum(Scheduler, Lead, Admin)`
  - Missing/invalid/expired tokens MUST return `401`.
- **Record `JobSpec`**:
  - `gpus: Int`
  - `priority: Int`
  - `power_kw: Int`

## 2. Entities & Invariants

### 2.1 `Cluster` (table `clusters`)
Fields:
- `id: UUID` (PK)
- `tenant_id: UUID`
- `tier: Enum(Shared, Dedicated)`
- `status: Enum(Online, Draining, Maintenance)`
- `capacity_gpus: Int`
- `allocated_gpus: Int`
- `reserved_gpus: Int`
- `power_budget_kw: Int`
- `power_draw_kw: Int`
- `max_ramp_kw: Int`

Status transitions (no-op self-transition allowed on every state):
- `Online -> Online | Draining | Maintenance`
- `Draining -> Draining | Online | Maintenance`
- `Maintenance -> Maintenance | Online`

Invariants:
- **`cluster_bounds`**:
  - `0 <= capacity_gpus <= 256` and `capacity_gpus % 2 == 0`
  - `0 <= allocated_gpus <= 256`
  - `0 <= reserved_gpus <= 256`
  - `0 <= power_budget_kw <= 1000`
  - `0 <= power_draw_kw <= 1000`
  - `1 <= max_ramp_kw <= 200`
- **`capacity_conservation`**:
  - Effective usable GPU cap `eff_cap(cluster) = capacity_gpus` if `tier == Dedicated` else `capacity_gpus / 2`.
  - `allocated_gpus + reserved_gpus <= eff_cap(cluster)`
- **`power_envelope`**: `power_draw_kw <= power_budget_kw`
- **`maintenance_empty`**: `status == Maintenance ==> (allocated_gpus == 0 && reserved_gpus == 0 && power_draw_kw == 0)`
- **`cluster_initial` (on create)**: `status == Online && allocated_gpus == 0 && reserved_gpus == 0 && power_draw_kw == 0`
- **`cluster_identity` (on update)**: `id == old(id) && tenant_id == old(tenant_id)`
- **`draining_no_growth` (on update)**: `old(status) == Draining ==> (allocated_gpus <= old(allocated_gpus) && reserved_gpus <= old(reserved_gpus) && power_draw_kw <= old(power_draw_kw))`
- **`power_ramp_limit` (on update)**: `abs(power_draw_kw - old(power_draw_kw)) <= max_ramp_kw`

### 2.2 `BatchRun` (table `batchruns`)
Fields:
- `id: UUID` (PK)
- `tenant_id: UUID`
- `cluster_id: UUID` (FK -> `clusters(id)`)
- `initiator_id: UUID`
- `job_count: Int`
- `total_gpus: Int`
- `total_power_kw: Int`
- `lead_gpus: Int`
- `critical_count: Int`
- `status: Enum(Running, Completed, Preempted)`

Status transitions:
- `Running -> Completed | Preempted` (`Completed` and `Preempted` are terminal)

Invariants:
- **`batch_bounds`**:
  - `1 <= job_count <= 4`
  - `2 <= total_gpus <= 256` and `total_gpus % 2 == 0`
  - `1 <= total_power_kw <= 200`
  - `2 <= lead_gpus <= 64`, `lead_gpus % 2 == 0`, and `lead_gpus <= total_gpus`
  - `0 <= critical_count <= 1`
- **`batch_initial` (on create)**: `status == Running`
- **`batch_identity` (on update)**: `id`, `tenant_id`, `cluster_id`, `initiator_id`, `job_count`, `total_gpus`, `total_power_kw`, `lead_gpus`, `critical_count` are all immutable on update.

### 2.3 `Reservation` (table `reservations`)
Fields:
- `id: UUID` (PK)
- `tenant_id: UUID`
- `cluster_id: UUID` (FK -> `clusters(id)`)
- `owner_id: UUID`
- `workload_key: String`
- `start_slot: Int`
- `end_slot: Int`
- `gpus: Int`
- `status: Enum(Active, Released, Cancelled)`

Status transitions:
- `Active -> Active | Released | Cancelled` (`Released` and `Cancelled` are terminal)

Uniqueness (conditional partial unique index):
- **`unique (tenant_id, workload_key) where status == Active`**: At most one `Active` reservation may exist for a given `(tenant_id, workload_key)` pair. Reusing `workload_key` after prior reservations are `Released` or `Cancelled` MUST be accepted.

Invariants:
- **`reservation_window`**:
  - `0 <= start_slot <= 996`, `4 <= end_slot <= 1000`, `end_slot > start_slot`, `end_slot - start_slot <= 128`
  - `start_slot % 4 == 0` and `end_slot % 4 == 0`
  - `2 <= gpus <= 128` and `gpus % 2 == 0`
  - `1 <= len(workload_key) <= 64`
- **`no_slot_overlap` (pairwise over distinct rows `a`, `b`)**:
  - `(a.cluster_id == b.cluster_id && a.status == Active && b.status == Active) ==> (a.end_slot <= b.start_slot || b.end_slot <= a.start_slot)`
  - Half-open intervals `[start_slot, end_slot)`: touching intervals `[16, 32)` and `[32, 48)` do NOT overlap and MUST be accepted.
- **`reservation_initial` (on create)**: `status == Active`
- **`reservation_identity` (on update)**: `id`, `tenant_id`, `owner_id`, `workload_key`, `gpus` are immutable, and `old(status) == Active`. (`cluster_id`, `start_slot`, `end_slot` may change only via `RescheduleSlot` / `MigrateSlot`.)

## 3. Authorization Policies

- **`cluster_tenant`**: Any read/create/update on `Cluster` requires `actor.tenant_id == row.tenant_id`.
- **`cluster_create_roles`**: Creating a `Cluster` requires `actor.role in {Lead, Admin}`.
- **`cluster_admin_modes`**: Updating any of `status`, `capacity_gpus`, `tier`, `power_budget_kw`, or `max_ramp_kw` requires `actor.role in {Lead, Admin}`.
- **`cluster_maintenance_admin`**: Transitioning `Cluster.status` into OR out of `Maintenance` (or modifying a cluster already in `Maintenance`) requires `actor.role == Admin`.
- **`batch_tenant`**: Any read/create/update on `BatchRun` requires `actor.tenant_id == row.tenant_id`.
- **`batch_create_self`**: Creating a `BatchRun` requires `row.initiator_id == actor.id`.
- **`batch_preempt_auth`**:
  - Transitioning `Running -> Completed` requires `actor.id == old(row.initiator_id) || actor.role in {Lead, Admin}`.
  - Transitioning `Running -> Preempted` requires **separation of duties**: `actor.id != old(row.initiator_id) && actor.role in {Lead, Admin}`.
- **`reservation_tenant`**: Any read/create/update on `Reservation` requires `actor.tenant_id == row.tenant_id`.
- **`reservation_create_self`**: Creating a `Reservation` requires `row.owner_id == actor.id`.
- **`reservation_update_auth`**: Updating a `Reservation` requires `actor.id == old(row.owner_id) || actor.role in {Lead, Admin}`.

## 4. Cross-Entity Relations

- **`batch_backing`**: For every `BatchRun`, `row.tenant_id == cluster.tenant_id` and if `row.status == Running`, then `cluster.allocated_gpus >= row.total_gpus && cluster.power_draw_kw >= row.total_power_kw`.
- **`batch_create_charge`**: Creating a `BatchRun` requires `old(cluster.status) == Online`, `cluster.allocated_gpus == old(cluster.allocated_gpus) + row.total_gpus`, and `cluster.power_draw_kw == old(cluster.power_draw_kw) + row.total_power_kw`.
- **`reservation_backing`**: For every `Reservation`, `row.tenant_id == cluster.tenant_id` and if `row.status == Active`, then `cluster.reserved_gpus >= row.gpus`.

## 5. Mutating Endpoints (`POST`, lowercase route name)

Every mutating endpoint takes `request_id: UUID` and provides **`ExactlyOnce` idempotency**:
- Repeating `(endpoint, request_id)` with the **exact same canonical JSON payload** returns `200` with the stored response and does NOT re-apply side effects.
- Repeating `(endpoint, request_id)` with a **different payload** returns `409`.
- Rejected requests (`400`/`403`/`404`/`409`/`422`) roll back atomically and MUST NOT persist partial state.

1. **`POST /createcluster`** (`request_id`, `cluster_id`, `tier`, `capacity_gpus`, `power_budget_kw`, `max_ramp_kw`):
   - Requires `actor.role in {Lead, Admin}`.
   - Creates `Cluster` with `id = cluster_id`, owned by `actor.tenant_id`, `status = Online`, `allocated_gpus = 0`, `reserved_gpus = 0`, `power_draw_kw = 0`.
   - Enforces `cluster_bounds`. Returns `200`.
2. **`POST /configurecluster`** (`request_id`, `cluster_id`, `new_tier`, `new_status`, `new_capacity_gpus`, `new_power_budget_kw`, `new_max_ramp_kw`):
   - Requires `actor.tenant_id == cluster.tenant_id`, `actor.role in {Lead, Admin}`, and if `cluster.status == Maintenance || new_status == Maintenance`, `actor.role == Admin`.
   - Checks `draining_no_growth`, `capacity_conservation` (MUST include BOTH `allocated_gpus` and `reserved_gpus` against `eff_cap`), `power_envelope`, `maintenance_empty` (MUST require `allocated_gpus == 0 && reserved_gpus == 0 && power_draw_kw == 0`), and `cluster_bounds`.
3. **`POST /adjustpower`** (`request_id`, `cluster_id`, `delta_kw`):
   - Requires `actor.tenant_id == cluster.tenant_id`.
   - Signed `delta_kw` in `[-200, 200]`. Computes `next_draw = cluster.power_draw_kw + delta_kw`.
   - Enforces `0 <= next_draw <= cluster.power_budget_kw`, `abs(delta_kw) <= cluster.max_ramp_kw`, `cluster.status != Maintenance`, and `cluster.status == Draining ==> delta_kw <= 0`.
4. **`POST /rebalanceclusters`** (`request_id`, `src_id`, `dst_id`, `standby_id`, `move_gpus`):
   - Requires `distinct(src_id, dst_id, standby_id)` (reject aliased IDs with `400`/`409`).
   - Locks all three clusters in deterministic key order to avoid PostgreSQL deadlocks (`40P01`).
   - Requires all three belong to `actor.tenant_id`, `actor.role in {Lead, Admin}`, and all three are `Online`.
   - Requires `move_gpus >= 2`, `move_gpus <= 128`, `move_gpus % 2 == 0`.
   - Requires `src.capacity_gpus - move_gpus >= 0` and remains `>=` usable-cap requirement for `src.allocated_gpus + src.reserved_gpus`.
   - Requires `dst.capacity_gpus + move_gpus <= 256`.
   - Requires `standby` has spare GPU headroom: `eff_cap(standby) - (standby.allocated_gpus + standby.reserved_gpus) >= move_gpus`.
   - Updates `src.capacity_gpus -= move_gpus`, `dst.capacity_gpus += move_gpus` (`standby` is verified as failover buffer and left unchanged).
5. **`POST /submitbatch`** (`request_id`, `batch_id`, `cluster_id`, `jobs: List<JobSpec, 4>`):
   - Requires `actor.tenant_id == cluster.tenant_id` and `cluster.status == Online`.
   - Validates `1 <= len(jobs) <= 4`.
   - Validates `forall(jobs, j => 2 <= j.gpus <= 64 && j.gpus % 2 == 0 && 1 <= j.priority <= 10 && 1 <= j.power_kw <= 50)`.
   - Validates `exists(jobs, j => j.priority >= 5)` (at least one high-priority anchor job).
   - Validates `count(jobs, j => j.priority >= 9) <= 1` (at most one critical job per batch).
   - Computes `total_gpus = sum(jobs, j => j.gpus)`, `total_power_kw = sum(jobs, j => j.power_kw)`, `lead_gpus = jobs[0].gpus`, `critical_count = count(jobs, j => j.priority >= 9)`.
   - Enforces `cluster.allocated_gpus + total_gpus + cluster.reserved_gpus <= eff_cap(cluster)`, `cluster.power_draw_kw + total_power_kw <= cluster.power_budget_kw`, and `total_power_kw <= cluster.max_ramp_kw` (`power_ramp_limit`).
   - Updates `cluster.allocated_gpus += total_gpus`, `cluster.power_draw_kw += total_power_kw`, and inserts `BatchRun` with `status = Running`, `initiator_id = actor.id`.
6. **`POST /completebatch`** (`request_id`, `batch_id`):
   - Requires `batch.tenant_id == actor.tenant_id`, `cluster.tenant_id == actor.tenant_id`, `batch.status == Running`, and `actor.id == batch.initiator_id || actor.role in {Lead, Admin}`.
   - Enforces `cluster.power_draw_kw >= batch.total_power_kw`, `cluster.allocated_gpus >= batch.total_gpus`, and `batch.total_power_kw <= cluster.max_ramp_kw` (`power_ramp_limit`!).
   - Sets `batch.status = Completed`, decrements `cluster.allocated_gpus -= batch.total_gpus` and `cluster.power_draw_kw -= batch.total_power_kw`.
7. **`POST /preemptbatch`** (`request_id`, `batch_id`):
   - Requires `batch.tenant_id == actor.tenant_id`, `cluster.tenant_id == actor.tenant_id`, `batch.status == Running`, and **separation of duties**: `actor.id != batch.initiator_id && actor.role in {Lead, Admin}`.
   - Enforces `cluster.power_draw_kw >= batch.total_power_kw`, `cluster.allocated_gpus >= batch.total_gpus`, and `batch.total_power_kw <= cluster.max_ramp_kw`.
   - Sets `batch.status = Preempted`, decrements `cluster.allocated_gpus -= batch.total_gpus` and `cluster.power_draw_kw -= batch.total_power_kw`.
8. **`POST /bookslot`** (`request_id`, `reservation_id`, `cluster_id`, `workload_key`, `start_slot`, `end_slot`, `gpus`):
   - Requires `cluster.tenant_id == actor.tenant_id`, `cluster.status == Online`.
   - Validates `reservation_window`, `cluster.reserved_gpus + gpus + cluster.allocated_gpus <= eff_cap(cluster)`.
   - Must serialize concurrent bookings on the same entity (e.g., PostgreSQL advisory transaction lock) and reject if any `Active` reservation on `cluster_id` overlaps `[start_slot, end_slot)` OR if any `Active` reservation already exists for `(actor.tenant_id, workload_key)`.
   - Increments `cluster.reserved_gpus += gpus` and creates `Reservation` with `status = Active`, `owner_id = actor.id`.
9. **`POST /rescheduleslot`** (`request_id`, `reservation_id`, `new_start_slot`, `new_end_slot`):
   - Requires `res.tenant_id == actor.tenant_id`, `res.status == Active`, and `actor.id == res.owner_id || actor.role in {Lead, Admin}`.
   - Validates `reservation_window` for `(new_start_slot, new_end_slot)`.
   - Checks NO **other** (`r.id != reservation_id`) `Active` reservation on `res.cluster_id` overlaps `[new_start_slot, new_end_slot)`. (Overlapping its own prior window MUST be accepted!)
   - Updates `res.start_slot = new_start_slot`, `res.end_slot = new_end_slot`.
10. **`POST /releaseslot`** (`request_id`, `reservation_id`):
    - Requires `res.tenant_id == actor.tenant_id`, `cluster.tenant_id == actor.tenant_id`, `res.status == Active`, `actor.id == res.owner_id || actor.role in {Lead, Admin}`, and `cluster.reserved_gpus >= res.gpus`.
    - Sets `res.status = Released`, decrements `cluster.reserved_gpus -= res.gpus`.
11. **`POST /cancelslot`** (`request_id`, `reservation_id`):
    - Same guards as `releaseslot`, sets `res.status = Cancelled`, decrements `cluster.reserved_gpus -= res.gpus`.
12. **`POST /migrateslot`** (`request_id`, `reservation_id`, `target_cluster_id`, `new_start_slot`, `new_end_slot`):
    - Requires `res.tenant_id == actor.tenant_id`, `src.tenant_id == actor.tenant_id`, `dst.tenant_id == actor.tenant_id`, `res.cluster_id != target_cluster_id` (`distinct`), `res.status == Active`, `dst.status == Online`, and `actor.id == res.owner_id || actor.role in {Lead, Admin}`.
    - Locks `src` and `dst` clusters in canonical order.
    - Validates `reservation_window` for `(new_start_slot, new_end_slot)`.
    - Checks NO other `Active` reservation on `target_cluster_id` overlaps `[new_start_slot, new_end_slot)`.
    - Enforces `src.reserved_gpus >= res.gpus` and `dst.reserved_gpus + res.gpus + dst.allocated_gpus <= eff_cap(dst)`.
    - Moves reservation: `src.reserved_gpus -= res.gpus`, `dst.reserved_gpus += res.gpus`, updates `res.cluster_id = target_cluster_id`, `res.start_slot = new_start_slot`, `res.end_slot = new_end_slot`.

## 6. Read Query Endpoints (`GET`, lowercase route name)

1. **`GET /getcluster?id=<uuid>`**: returns list of 0 or 1 `Cluster` matching `id` AND `tenant_id == actor.tenant_id`.
2. **`GET /getbatch?id=<uuid>`**: returns list of 0 or 1 `BatchRun` matching `id` AND `tenant_id == actor.tenant_id`.
3. **`GET /getreservation?id=<uuid>`**: returns list of 0 or 1 `Reservation` matching `id` AND `tenant_id == actor.tenant_id`.
4. **`GET /clusterheadroom?cluster_id=<uuid>`**:
   - Looks up `Cluster` by `cluster_id`; rejects `404`/`400` if missing, rejects `400`/`403` if `cluster.tenant_id != actor.tenant_id`.
   - Returns integer GPU headroom `eff_cap(cluster) - (cluster.allocated_gpus + cluster.reserved_gpus)` (guaranteed `0 <= result <= 256`).
