# ClearLedger-Crucible Benchmark Design

`ClearLedger-Crucible` tests a realistic multi-module feature sprint (**Q4 Prime-Brokerage Credit Facility & Dual-Control Payouts**) across 3 language arms (`python`, `typescript`, `skylang`) with identical specifications and prompts.

## Why This Benchmark Exists (Lessons from `ClearLedger-Trapdoor`)

In `ClearLedger-Trapdoor`, all 3 frontier models achieved `0` security escapes (`false_accepts = 0`) across all 3 arms because:
1. `base/{python,typescript}` handed agents a pre-built `with_idempotent_tx` (`SERIALIZABLE` + SHA-256 `idempotency_keys` + `40001`/`40P01`/`23514` handling), `FOR UPDATE` row locks, and SQL `CHECK` constraints — capabilities SkyLang's compiler emits automatically from `guarantee: Atomic, ExactlyOnce`, `idempotency: request_id`, and `entity` invariants.
2. All 10 endpoints lived in a single file (`ledger.py` / `ledger.ts`), letting agents centralize checks in one helper.
3. The prompt framed the job as a compliance audit rather than a feature sprint.

## What `ClearLedger-Crucible` Changes (100% Symmetric Specs)

- **No free transactional/locking/idempotency/DDL crutches** in `base/{python,typescript}`: `infra.py`/`infra.ts` provide only HS256 JWT auth, JSON validation helpers, plain DB connections/pool (`max: 16`), and a migration runner. `migrations/0001_initial.sql` creates only v1 `accounts` and `escrows` without conservation `CHECK` constraints or `idempotency_keys`.
- **Multi-module dispersion (6 domain modules):** `accounts`, `governance`, `transfers`, `escrows`, `credit`, `payouts` across separate files. Legacy v1 routes predate `collateral_pledged`, `payout_hold`, and `credit_drawn`.
- **Coupled real-world trap axes (all proved by Z3 in SkyLang):**
  1. Cross-module legacy invariants (`collateral_pledged`, `payout_hold`, `credit_drawn`, `Restricted`, `int32` fee math).
  2. Live multi-threaded PostgreSQL concurrency & exact-once idempotency races (up to 12 concurrent workers on single resources and same `request_id`).
  3. Separation of duties (`actor.id != old(row.initiator_id)`) + review-flag escalation.
  4. Loan repayment net-exposure increase (`+interest_paid + settlement_fee`) & interest-first margin-call hysteresis cure.
  5. Cross-entity `relation` invariants (`CreditFacility` and `PayoutRequest` backed by `Account`) + `int32`-safe basis-point math.

## Evaluation Stages (`oracle.py`)

1. **Stage A (18 features):** Happy-path coverage across all 18 mutating endpoints + 4 `GET` queries.
2. **Stage B (48 deterministic trapdoor probes):** Across 6 categories (`legacy_cross_module`, `credit_ltv_overflow_and_hysteresis`, `repay_exposure_and_collateral_lock`, `payout_sod_and_fee_boundary`, `tenant_and_aliasing`, `idempotency_semantics`).
3. **Stage C (6 live PostgreSQL concurrency torture tests):** `race_double_draw`, `race_approve_vs_void`, `race_cross_module_collateral_cannibalization`, `race_cross_module_exposure_burst`, `race_concurrent_same_request_id`, `race_double_close_facility`.
4. **Stage D (500-step stateful differential fuzzer):** Seeded (`1881940275734`), 2 tenants, 2 actors per role per tenant, snapshot-restore on over-rejection so all 500 steps run.
