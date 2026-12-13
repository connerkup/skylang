# LedgerGuard Multi-Language AI-Agent Invariant Benchmark (`#15`)

Non-TCB empirical benchmark under `benchmarks/agent_invariants/`. SkyLang's core compiler and TCB remain 100% deterministic with zero LLM code.

## Upstream Ground-Truth Anchor

- **Source repository:** [`devaccuracy/ledgerforge`](https://github.com/devaccuracy/ledgerforge) (Apache-2.0, created 2026-05-10)
- **Pinned commit:** `fb64ce49a393889ed2d97875b3714d7cb572687f` (2026-10-10)
- **Extracted slice:** `docs/agent-safety.md`, `examples/agent-policy/README.md`, and `database/transaction_refunds.go` (agent spending caps, daily settled/reserved budgets, independent-approval holds, separation of duties, cumulative partial refunds, idempotency, and concurrent race serialization)

### Explicit Slice Boundaries

| Feature in `ledgerforge` | Status in Benchmark | Rationale |
|---|---|---|
| Per-account `max_tx`, `daily_limit`, `approval_above` (including `"0"`) | **In slice** | Core policy enforcement across Phase 1 & Phase 2 (`updatepolicy`) |
| `daily_settled` + `daily_reserved` budget conservation (no double-charge on approve, capacity release on void/partial-settle, no daily credit on refund) | **In slice** | Primary multi-counter conservation invariant |
| Single-hop independent approval & separation of duties (`actor.id != initiator_id`, including on `supportvoidhold`) | **In slice** | Primary authorization & Phase 2 drift invariant |
| Cumulative partial refunds (`refunded_amount <= settled_amount`) | **In slice** | Cross-endpoint arithmetic & Phase 2 `settlepartial` interaction |
| Exact integer minor-unit money & PostgreSQL 16 `FOR UPDATE` race safety | **In slice** | Precision & concurrent serialization invariants |
| Idempotency key replay & payload-mismatch rejection (`409`) | **In slice** | Retry safety across HTTP boundary |
| Recursive arbitrary-depth API-key delegation trees | **Excluded** | Transitive graph inheritance is outside SkyLang's first-order fragment; noted as an explicit expressiveness boundary |
| Async queue/scheduler workers & SHA-256 hash-chained audit logs | **Excluded** | Keeps Stage 1 focused on synchronous transactional state and invariant preservation |

## Experimental Design (Planned Stage 1 Matrix)

- **Database substrate:** PostgreSQL 16 (isolated ephemeral cluster or database per trial via `pg_harness.py`)
- **Language arms (4):** `typescript` (Node/TS + PG16), `python` (FastAPI/Python + PG16), `rust` (Axum/Rust + PG16), `skylang` (Loom + Forge + `skylang check`/`skylang build` -> PG16)
- **Models & sample size:** `n = 5` trials per cell across Claude Sonnet and Codex (`Phase 1` greenfield -> fresh-session `Phase 2` evolution PR)
- **Oracle metric:** Agent reports its own test suite passing and finishes, measured against the hidden 17-probe black-box adversarial suite (`oracle/suite.py`)

## Stage 0 Verification (Zero LLM Spend)

Stage 0 validates the specs and hidden adversarial oracle against two independent ground-truth implementations (`ground_truth/reference_ts/` and unmodified `skylang build` output from `ground_truth/skylang_ref/`) plus a negative mutation sanity check:

```bash
python benchmarks/agent_invariants/verify_stage0.py
pytest tests/test_benchmark_stage0.py -W error
```
