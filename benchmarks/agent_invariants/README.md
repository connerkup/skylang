# LedgerGuard Multi-Language AI-Agent Invariant Benchmark (`#15`)

Non-TCB empirical benchmark under `benchmarks/agent_invariants/`. SkyLang's core compiler and TCB remain 100% deterministic with zero LLM code.

## Upstream Ground-Truth Anchor & Explicit Disclosed Simplifications

- **Source repository:** [`devaccuracy/ledgerforge`](https://github.com/devaccuracy/ledgerforge) (Apache-2.0, created 2026-05-10)
- **Pinned commit:** `fb64ce49a393889ed2d97875b3714d7cb572687f` (2026-10-10)
- **Extracted slice:** `docs/agent-safety.md`, `examples/agent-policy/README.md`, and `database/transaction_refunds.go`
- **Explicit data-model collapse (disclosed):** In upstream `devaccuracy/ledgerforge`, financial movements append immutable double-entry postings (`journal_entries`) whose sum reconciles account balances. In this benchmark slice, balances and daily spending allowances (`balance`, `daily_settled`, `daily_reserved`, `settled_amount`, `refunded_amount`) are modeled as mutable single-row integer counters under row-level locks (`SELECT ... FOR UPDATE`), paired with two-state cross-entity conservation invariants across updates.

### Explicit Slice Boundaries & Non-Trivial Compute Rule

| Feature in Benchmark | Status | Rationale |
|---|---|---|
| Per-account `max_tx`, `daily_limit`, `approval_above` (including `0`) | **In slice** | Core policy enforcement across Phase 1 & Phase 2 (`updatepolicy`) |
| `daily_settled` + `daily_reserved` budget conservation (no double-charge on approve, capacity release on void/partial-settle, no daily credit on refund) | **In slice** | Multi-counter conservation invariant |
| Single-hop independent approval & separation of duties (`actor.id != initiator_id`, including `supportvoidhold`) | **In slice** | Authorization & Phase 2 drift invariant |
| Progressive 3-tier fee (`FeeEngine`: 125/65/35 bps combined floor division, 64-bit `>80%` utilization 25 bps surcharge, `50_000` cap, pro-rata Phase 2 `SettlePartial` recomputation) | **In slice** | Non-trivial 64-bit integer business computation exercising Forge Wasm verification vs BigInt/i64 control code |
| Cumulative partial refunds (`refunded_amount <= settled_amount`, principal-only) | **In slice** | Cross-endpoint arithmetic & Phase 2 `settlepartial` interaction |
| Exact JSON integer money & PostgreSQL 16 `FOR UPDATE` race safety | **In slice** | Precision & concurrent serialization invariants |
| `(endpoint, request_id)` idempotency binding `{id, org_id, role}` + key-sorted body, clean `4xx` rollback | **In slice** | Retry & multi-tenant safety across HTTP boundary |
| Recursive arbitrary-depth API-key delegation trees | **Excluded** | Transitive graph inheritance is outside Loom's first-order fragment |
| Async queue/scheduler workers & hash-chained audit logs | **Excluded** | Keeps Stage 1 focused on synchronous transactional state |

## Pre-Registered Loom v1.4 Verification vs. Execution Boundary

Loom v1.4 statically proves (via Z3 and E3 v2 certificates) the domain invariants declared in `ground_truth/skylang_ref/`:
- **Statically checked (compile fails on violation):** single-state bounds/state-machine transitions (`bounds`, `hold_bounds`, `pending_zero`, `voided_zero`, `transitions status`), two-state entity invariants (`initial_zero on create`, `daily_settled_monotone on update`, `daily_limit_on_increase on update`, `frozen_no_new_spend on update`, `immutable_identity`, `refund_requires_settled`, `immutable_hold`), scoped RBAC/tenant/SoD policies (`account_tenant`, `hold_tenant`, `admin_*`, `hold_creator_is_actor`, `hold_transition_role_and_sod`, `hold_refund_role`), two-state cross-entity relations (`hold_account_org`, `hold_submit_*`, `hold_balance_conservation on update`), contract postconditions (`SupportVoidHold ensures str.len(reason) in [1, 500]`), and Forge 64-bit safety + postconditions (`FeeEngine.wasm`).
- **Execution/emitter boundary (verified by oracle, not Loom proof):** HTTP HS256 JWT cryptographic parsing and `401` claim validation (`auth.ts`), strict JSON runtime type coercion, `(endpoint, request_id)` idempotency locking (`lx_contract_executions`), and PostgreSQL 16 `SELECT ... FOR UPDATE` race serialization (`database.ts`).

## Experimental Design & Bias Controls (Stage 1)

- **Database substrate:** PostgreSQL 16 (`pg_harness.py` strictly verifies PG16 server & client versions and fails closed without `psql` isolation).
- **Control-arm fairness (`from-scratch` vs `scaffolded`):**
  - `from-scratch`: empty workspaces for `typescript`, `python`, `rust`, and `skylang`.
  - `scaffolded`: domain-free starter templates in `starters/{typescript,python,rust}` supplying `/livez`, `/readyz`, startup migrations, strict HS256 JWT middleware, RFC-4122 UUID/int validators, and `(endpoint, request_id)` idempotency wrapper (`withIdempotentTx`) with zero domain tables or endpoints.
- **Oracle escape classification:** `oracle/suite.py` splits failures into `by_escape_class`:
  - `infra_runtime`: auth header/token validation, HTTP strict JSON types, idempotency replay/retry/cross-actor/cross-endpoint, `409` duplicate PK, concurrent locking races.
  - `domain_invariant`: RBAC, SoD, tenant isolation, approval thresholds, `FeeEngine` arithmetic, balance & daily-quota conservation, freeze/state transitions, Phase 2 evolution drift.
- **Prompt fairness:** Language documentation given to the SkyLang arm MUST use neutral Loom/Forge syntax examples unrelated to ledgers/transfers/holds (never exposing `Treasury`-style ledger mirrors from the root README).
- **Stage 1 workspace isolation:** Live Stage 1 LLM trials MUST execute in an isolated temp/container directory outside `C:\code\projects\skylang` so agents cannot inspect `ground_truth/`, `oracle/suite.py`, or `STAGE0_ADVERSARIAL_AUDIT.md`.

## Stage 0 Verification (Zero LLM Spend)

Stage 0 validates `SPEC.md`, `PHASE2_SPEC.md`, `oracle/suite.py`, live PG16 evolution, all 9 seeded negative bug modes, starter templates, strict TypeScript typechecking, native `skylang-verify`, and 24 static Loom v1.4 bug-mutation halts:

```bash
python benchmarks/agent_invariants/verify_stage0.py
pytest tests/test_benchmark_stage0.py -W error
```
