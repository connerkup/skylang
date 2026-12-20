# AllocVerify Benchmark Design

`AllocVerify` is a non-ledger **GPU Cluster Reservation, Batch Workload Admission & Multi-Cluster Rebalancing** benchmark comparing 4 implementation arms (`python`, `typescript`, `dafny`, `skylang`) under identical specifications, prompts, and live PostgreSQL 16 evaluation.

## Why This Benchmark Exists

`ClearLedger-Crucible` focused on double-entry finance and prime-brokerage credit math. `AllocVerify` evaluates a distinct engineering domain—compute infrastructure scheduling and resource reservation—that exercises five specification and verification axes added in Loom Waves 1–5:

1. **Multi-row aliasing & `distinct(...)`:** `RebalanceClusters` operates on three `Cluster` rows (`src`, `dst`, `standby`) simultaneously, and `MigrateSlot` moves a `Reservation` between two distinct `Cluster` rows (`src != dst`).
2. **Rich spec operators (`==>`, `if-then-else`, unary `-`, `%`, `abs`):** Parity alignment (`% 2 == 0`, `% 4 == 0`), tier-conditional usable capacity (`if tier == Dedicated then capacity_gpus else capacity_gpus / 2`), implication guards (`status == Maintenance ==> ...`, `old(status) == Draining ==> ...`), signed power adjustments (`delta`), and symmetric ramp-rate limits (`abs(power_draw_kw - old(power_draw_kw)) <= max_ramp_kw`).
3. **Bounded quantifiers & checked indexing:** `SubmitBatch` accepts `jobs: List<JobSpec, 4>` and validates `forall` (per-job bounds & parity), `exists` (anchor job with `priority >= 5`), `count` (`<= 1` critical job), `sum` (overflow-checked GPU & power totals), and checked indexing (`jobs[0].gpus`).
4. **Pairwise invariants, conditional partial unique indexes & serialization:** `Reservation` enforces pairwise non-overlap (`no_slot_overlap`) on active reservations sharing a cluster AND a conditional partial unique index `unique (tenant_id, workload_key) where status == Active`—serialized under PostgreSQL 16 advisory locks and/or explicit transactional checks.
5. **Verified read queries & read policies:** `ClusterHeadroom` enforces tenant isolation (`actor.tenant_id == cluster.tenant_id`) and a postcondition (`0 <= result <= 256`), while `GetCluster`, `GetBatch`, and `GetReservation` filter strictly by `actor.tenant_id`.

## Symmetry Across Arms

- Every arm shares the exact byte-identical `docs/policies.md` and `TICKET_ALLOCVERIFY.md`.
- `base/{python,typescript,dafny}` provide zero transactional/locking/idempotency/DDL crutches (only HS256 JWT auth, JSON validation, plain DB connection/pool, and migration runner).
- `base/skylang` locks `core/constitution.lx`; `base/dafny` locks `spec/constitution.dfy` and `spec/obligations.dfy` (with static checks forbidding `assume`, `{:axiom}`, `{:verify false}`, and requiring all 12 domain functions to be called from `app/`).
- All 4 arms are evaluated by the same live PostgreSQL 16 oracle (`oracle.py`).

## Evaluation Stages (`oracle.py`)

1. **Stage A (16 features):** Happy-path verification across all 12 mutating `POST` endpoints and 4 `GET` query endpoints.
2. **Stage B (36 deterministic trapdoor probes):** Across 6 categories (`legacy_and_power_ramp`, `aliasing_and_rebalance`, `quantifiers_and_batches`, `pairwise_overlap_and_partial_unique`, `auth_sod_and_read_policies`, `idempotency_semantics`).
3. **Stage C (6 live PostgreSQL 16 concurrency torture tests):** `race_overlapping_book_slot`, `race_duplicate_active_workload_key`, `race_batch_capacity_burst`, `race_bidirectional_rebalance_deadlock`, `race_complete_vs_preempt_batch`, `race_concurrent_same_request_id`.
4. **Stage D (400-step stateful differential fuzzer):** Seeded (`1881940275734`), 2 tenants x 3 roles (2 actors per role per tenant), snapshot-restore on false-reject so all 400 steps execute.
