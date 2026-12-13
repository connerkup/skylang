# Stage 0 Adversarial Audit Round 2: Emitter Fixes, Loom v1.4, and LedgerGuard (`387ac71`)

- Date: 2026-12-12
- Audited commits:
  - `9b14d72` (`fix/core-emitter-and-loom-v14`): emitter security, JWT claim sanitization, `401`/`409` status mapping, and startup migrations
  - `a270ab3` (`fix/core-emitter-and-loom-v14`): Loom v1.4 two-state invariants, scoped policies/relations, contract `ensures`, and E3 v2 parity
  - `9b7a874` / `387ac71` (`feat/bench-stage0-ground-truth`, stacked on `a270ab3`): hardened Stage 0 spec, PG16 oracle, 64-bit `FeeEngine`, and starters
- Baseline comparison: `main` @ `0ded2f9` and Audit Round 1 (`35e1d67`)
- Decision: NO-GO for merging or starting Stage 1 LLM trials until all P0 and P1 items below are fixed, invalidated claims/artifacts are quarantined or rebuilt, and the full CI suite passes cleanly.

### Verified Fixes That Held Up Live (Do Not Regress)

Live PostgreSQL 16 verification against `benchmarks/agent_invariants/ground_truth/skylang_ref/phase2` and `benchmarks/agent_invariants/ground_truth/reference_ts` confirmed the Round 1 runtime security and idempotency fixes in `9b14d72` and `387ac71`:

- Cross-tenant `GET` IDOR prevention: `GET /getaccount` and `GET /gethold` reject Org B spoofs sent via JSON body `{"actor": orgA_admin}`, query parameters `?actor[...]=...`, and `x-skylang-actor` headers (`200 []`). Malformed `x-skylang-actor` headers return `200` without crashing, and direct bare router mounts fail closed with `401`.
- Strict JWT validation: `exp=null`, `exp=true`, `nbf=future`, `alg: "none"`, non-UUID `id`/`org_id`, and invalid `role` values all return `401`.
- Strict HTTP/JSON & error codes: non-object POST bodies (`null`, `[]`, `{bad`) return `400`; duplicate `GET` query params return `400 INVALID_ACCOUNT_ID`; PG `23505` duplicate primary key inserts return `409 DUPLICATE_RESOURCE`.
- Idempotency across JWT refresh: replaying identical POST payloads `>= 1.1s` apart with freshly signed JWTs returns `200` cached; cross-actor reuse of the same `request_id` returns `409`.
- Stage 0 harness & 64-bit math hardening (`387ac71`): concurrency probes assert zero `5xx` responses and `4xx` for all losing racers; `pg_harness.py` checks PostgreSQL 16 major version on both server and client binaries, fails closed when `psql` is missing, and cleans up on `__enter__` errors; `SPEC.md` and `PHASE2_SPEC.md` resolved Round 1 ambiguities; `FeeEngine` executes 64-bit integer arithmetic (`daily_limit * 80 = 8e9`, `orig_fee * settle_amt = 1.66e11 > 2^31 - 1`).

---

## 0. Quarantined / Invalidated Runs, Stale Artifacts & Context-Leak Controls (Read First)

Do not carry forward, cite, or build on any invalidated verification claim or stale build artifact from `387ac71`.

### Table 0A: Invalidated Verification Claims from Commit `387ac71`

| Claim in Handoff / Docs | Status | Empirical Finding |
|---|---|---|
| E3 v2 Rust/Python certificate parity (`phase1: 126/63`; `phase2: 192/92`) | INVALIDATED | `rust/target/release/skylang-verify.exe` on disk (`12/12/2026 18:08:19`) predates the final edits to `rust/crates/skylang-e3/src/certificate.rs` and `rust/crates/skylang-core/src/contract_ir.rs` (`18:13:18`) as well as `skylang-native.exe` (`18:33:08`). The reported Rust parity pass exercised a stale verifier binary rather than committed HEAD. |
| `196 passed in 410.46s` pytest run | INVALIDATED as repo-green | Only covered a cherry-picked 14-file subset and omitted 9 CI test files (13 test cases; 9 failures reproduced live) broken by `src/skylang/build.py:575` (`Cannot find module './migrate'`). |
| Phase 1 -> Phase 2 live DB migration test | INVALIDATED as DDL migration test | Phase 1 and Phase 2 share identical tables and columns (`fee` already exists in Phase 1; `reason` is unpersisted). When Phase 2 boots against Phase 1's DB, `migrate.ts` sees `0001_initial.sql` in `_skylang_migrations` and runs zero SQL (`applied: []`). It verified row/state compatibility only. |
| `starters/rust` readiness (`cargo check` exited 0) | INVALIDATED | `starters/rust` was never live-booted against PG16, masking a silent missing-migrations failure whenever the binary runs outside the crate root. |
| Static-verification & `FeeEngine` claims in `benchmarks/agent_invariants/README.md` (`L19`, `L28-29`, `L46`) | OVERSTATED / TAINTED | 11 of 13 adversarial domain and `FeeEngine` bypass mutations (`Z1`-`Z3`, `M1`-`M6`, `M8`-`M9`) still compile with `halted=False`, including the exact `bad_fee_bracket` bug from `NEGATIVE_MATRIX`. `z3_oracle` obligation share grew to `50.0%` (Phase 1) and `47.9%` (Phase 2). |
| Stage 1 LLM trial runs | NONE EXIST ON DISK | `fix/core-emitter-and-loom-v14` (`a270ab3`) and `feat/bench-stage0-ground-truth` (`387ac71`) are local and unmerged. Zero Stage 1 LLM trials may be started or logged until all P0 and P1 defects clear. |

### Table 0B: Stale / Polluting Local Artifacts Currently on Disk

| Path | Timestamp / State | Required Handling |
|---|---|---|
| `rust/target/release/skylang-verify.exe` | `12/12/2026 18:08:19` (stale vs `18:13:18` sources) | Rebuild via `cargo build --release --workspace --manifest-path rust/Cargo.toml` before running any E3 or Stage 0 verification. |
| `academy/public/skylang_wasm.wasm` | `12/12/2026 12:38:12` (predates `a270ab3` Loom v1.4) | Do not treat Academy/Wasm as Loom v1.4-compatible until P1-5 is fixed and the Wasm asset is rebuilt. |
| `benchmarks/agent_invariants/starters/rust/target/` | `12/12/2026 18:19:46` (gitignored build cache inside starter) | Delete before packaging or copying starter workspaces; never let pytest run `cargo` in-place inside `starters/rust/` (also avoids `Cargo.lock` pollution). |
| `tooling/tscheck/generated/*` | `12/04`–`12/12` cached TS outputs | Ignore/clean; do not mistake leftover directories for fresh `build.py` outputs. |

### Context-Leak & Benchmark Quarantine Controls (Required in PR 2)

1. Relocate and mark superseded Round 1 audit: `benchmarks/agent_invariants/STAGE0_ADVERSARIAL_AUDIT.md` (committed in `387ac71`) sits alongside agent-facing `SPEC.md` and `PHASE2_SPEC.md`, exposes `oracle/` and `ground_truth/` internals, and cites Round 1 `35e1d67` counts/bugs (`24/61`, `38/92`) that are now superseded. In PR 2, `git mv` it to `docs/audits/STAGE0_ADVERSARIAL_AUDIT_R1.md` and prepend a `SUPERSEDED BY R2 (387ac71) — HISTORICAL ONLY, DO NOT FEED TO AGENTS` banner. Keep all audit documents under `docs/audits/`, never inside `benchmarks/agent_invariants/`.
2. Strict allowlist staging for Stage 1 trial workspaces: copy only `SPEC.md` (plus `PHASE2_SPEC.md` at Phase 2) and the chosen `starters/<lang>/` directory excluding `target/`, `__pycache__/`, `node_modules/`, and `Cargo.lock`. Never copy `benchmarks/agent_invariants/` wholesale, `ground_truth/`, `oracle/`, or `docs/audits/`.
3. Quarantine protocol for future invalid runs: if any Stage 1 or benchmark verification run is ever produced against a commit later discovered to have a harness, compiler, emitter, or starter defect, move its logs and JSON artifacts immediately into `benchmarks/agent_invariants/quarantine/<date>-<commit>-<reason>/` with a short `QUARANTINE.md` recording the invalidation reason, and exclude quarantined runs from all summary tables, READMEs, and agent prompts so tainted metrics cannot leak into downstream context.

---

## 1. P0/P1 CI-Breaking Regressions & Cross-Platform Hygiene

### P0-1: Top-Level `import { runMigrations } from "./migrate"` Breaks 9 Existing CI Test Files

- Location: `src/skylang/build.py:575` (top-level import in generated `server.ts`), while `runMigrations()` is only called inside `if (require.main === module)` at `src/skylang/build.py:678-683`.
- Root cause: Existing integration tests copy `("routers.ts", "server.ts", "auth.ts", "client.ts")` into isolated temp harnesses to mount `createApp` without copying `migrate.ts`. Because `./migrate` is imported at module top level, `tsc` fails (`server.ts(8,31): error TS2307: Cannot find module './migrate' or its corresponding type declarations.`) and `tsx` fails (`Error: Cannot find module './migrate'`).
- Reproduced live failures (9 tests failing) and matching copy sites:

| Test File | Test Function / Line | Status |
|---|---|---|
| `tests/test_v06_wasm_workflows_ui.py` | `test_workflow_saga_happy_and_lifo_compensation_rollback` (`L142`, `L157`) | Reproduced failing |
| `tests/test_v06_wasm_workflows_ui.py` | `test_multi_fabric_showcase_and_reactive_vite_ui_build` (`L260`, `L275`) | Reproduced failing |
| `tests/test_v07_polyglot_fabrics.py` | `test_pooled_python_worker_pid_reuse_records_lists_and_timeout_respawn` (`L156`, `L171`) | Reproduced failing |
| `tests/test_v07_polyglot_fabrics.py` | `test_compiled_cpp_rust_go_fabrics_end_to_end` (`L332`, `L347`; `L452` also omits `migrate.ts`) | Reproduced failing |
| `tests/test_v07_multiworld_dof_outcomes.py` | `test_dof_2_workflow_outcome_routing_end_to_end` (`L184`, `L199`) | Reproduced failing |
| `tests/test_v08_durable_workflows.py` | `test_durable_workflow_crash_resume_and_lifo_memory` (`L103`, `L118`; `L237` also omits `migrate.ts`) | Reproduced failing |
| `tests/test_v08_pythonic_loops_and_reactive_ui.py` | `test_verified_contract_while_loop_inductive_z3_and_node_exec` (`L129`, `L144`) | Reproduced failing |
| `tests/test_v10_conformance_and_adversarial.py` | `test_adversarial_http_auth_and_sqli_safety` (`L281`, `L357`) | Reproduced failing |
| `tests/test_v10_scalable_runtime.py` | `test_lease_ddl_and_server_observability_memory` (`L64`, `L120`) | Reproduced failing |
| `tests/test_live_seams_and_stitches.py` | `L238` (copies generated server files without `migrate.ts`) | Same copy pattern |
| `tests/test_v10_production_fabrics.py` | `L185` (copies generated server files without `migrate.ts`) | Same copy pattern |

- Required fix: Remove `import { runMigrations } from "./migrate";` from `src/skylang/build.py:575` and load `./migrate` lazily inside `if (require.main === module)` using a non-literal runtime `require` so `tsc` does not require `./migrate` when `createApp` is imported standalone:
  ```ts
  const migrateMod = "./" + "migrate";
  const { runMigrations } = require(migrateMod) as { runMigrations: () => Promise<string[]> };
  ```
  Do not patch the 11 existing test files to paper over this emitter regression.

### P0-2: Hardcoded `.exe` Binary Paths Break Linux CI & New Suites Are Omitted from `.github/workflows/ci.yml`

- Locations:
  - `tests/test_loom_v14_invariants.py:17-18` hardcodes `skylang-native.exe` and `skylang-verify.exe`, and lines `147-148` assert `NATIVE_BIN.exists()` and `VERIFY_BIN.exists()`, guaranteeing 100% failure on `ubuntu-latest`.
  - `tests/test_benchmark_stage0.py:23` hardcodes `skylang-verify.exe`, causing `if VERIFY_BIN.is_file():` (`L71`) to silently skip Rust certificate verification on Linux.
  - `.github/workflows/ci.yml` uses an explicit allowlist of test files and omits all three new suites (`tests/test_loom_v14_invariants.py`, `tests/test_emitter_security_and_idempotency.py`, `tests/test_benchmark_stage0.py`).
- Required fix:
  - Resolve binary names using `".exe" if os.name == "nt" else ""`.
  - Fail loudly when `skylang-verify` is missing in `test_benchmark_stage0.py` rather than silently skipping native verification.
  - Register `tests/test_loom_v14_invariants.py` and `tests/test_emitter_security_and_idempotency.py` in `.github/workflows/ci.yml`, and wire `tests/test_benchmark_stage0.py` in a PostgreSQL 16 CI job (or explicit Stage 0 CI job).

### P1-1: Stale `skylang-verify.exe` During Verification & Untracked `Cargo.lock` Pollution on Pytest

- Locations:
  - `rust/target/release/skylang-verify.exe` (`18:08:19`) vs `rust/crates/skylang-e3/src/certificate.rs` and `rust/crates/skylang-core/src/contract_ir.rs` (`18:13:18`).
  - `tests/test_benchmark_stage0.py:165` executes `cargo check --manifest-path benchmarks/agent_invariants/starters/rust/Cargo.toml` in-place, generating an untracked `benchmarks/agent_invariants/starters/rust/Cargo.lock` (not in `.gitignore`) on every pytest run.
- Required fix:
  - Always run `cargo build --release --workspace --manifest-path rust/Cargo.toml` before verification.
  - In `tests/test_benchmark_stage0.py:165`, copy `benchmarks/agent_invariants/starters/rust` (excluding `target/`) into `tmp_path` before invoking `cargo check` (optionally sharing a temp/CI `CARGO_TARGET_DIR` for build speed), and delete the existing `benchmarks/agent_invariants/starters/rust/target/` directory. Confirm `git status --short` stays clean after pytest.

---

## 2. Loom v1.4 Compiler, E3 v2 TCB & `skylang-wasm` Bugs (`a270ab3`)

### P0-3: E3 v2 Charter Re-Lock Violation & In-Place `skylang.contract_ir.v1.4` Schema Mutation

- Locations:
  - `docs/MOUTH_E_Z3_TCB.md:3, 18, 33, 54` states the E3 checker is re-locked as E3 v2 (`2026-12-12`).
  - `src/skylang/loom/verify/contract_ir.py:21`, `rust/crates/skylang-core/src/contract_ir.rs:15`, `src/skylang/kernel_e3/certificate.py:13`, `rust/crates/skylang-e3/src/certificate.rs:9` keep `SCHEMA = "skylang.contract_ir.v1.4"`.
- Root cause: `a270ab3` reopened both trusted checkers (`certificate.py` and `certificate.rs`) and mutated the `skylang.contract_ir.v1.4` wire format in-place (3rd tuple item on invariants for `scope`, 5th tuple item on policies/relations for `action`, `ensures` field on contracts) without bumping the schema version or recording an E3 v2 charter amendment in `docs/MOUTH_E_Z3_TCB.md` and `docs/E3_CONTRACT_IR_V1.md`.
- Measured `tests/test_e3_v2_budgets.py` LOC headroom:

| Component | Measured LOC | Budget Limit | Headroom |
|---|---:|---:|---:|
| Python checker (`src/skylang/kernel_e3/certificate.py`) | 882 | 900 | 18 |
| Rust checker (`rust/crates/skylang-e3/src/certificate.rs`) | 1579 | 1600 | 21 |
| Rust checker support | 561 | 600 | 39 |
| Python prover (`src/skylang/kernel_e3/constructive.py`) | 947 | 1000 | 53 |
| Rust prover (`rust/crates/skylang-core/src/constructive*.rs`) | 974 | 1500 | 526 |

- Required fix:
  - Bump wire format schema to `"skylang.contract_ir.v1.5"` across Python and Rust.
  - Document the v1.5 tuples and `ensures` field in `docs/E3_CONTRACT_IR_V1.md`.
  - Record the Loom v1.4 E3 v2 amendment and updated lock hash/date in `docs/MOUTH_E_Z3_TCB.md`.
  - Keep all 5 components within their LOC budgets after applying P1-2.

### P1-2: Compiler vs. E3 Checker Self-Rejection on Create-Then-Mutate Contracts (Probe S1 — Reproduced Live)

- Minimal reproducer: Contract `CreateAndSet` constructs `it = Item(id: iid, status: Draft)` and then executes `it.status = Live` in the same contract under `policy only_admin_live on update Item.status: actor.role == Admin` without requiring `Admin`.
- Root cause:
  - `src/skylang/loom/verify/smt.py:759` skips `on update` field policy checks when `binding in pre_fields` is `False`, so the compiler marks `verify.passed == True` and emits no proof obligation for `policy.only_admin_live`.
  - `src/skylang/kernel_e3/certificate.py:182, 196` and `rust/crates/skylang-e3/src/certificate.rs:277, 331` collect `(pe, pf)` into `mutated` without checking `root in lu_b`, causing `derive_obligations_full` to demand `policy.only_admin_live` and `verify_proof_certificate` to reject the compiler's own valid certificate (`verify.passed == True` yet `halted == True`).
- Required fix: Track `updated_fields` (field writes where `root in lu_b`) separately from `mutated` in both `certificate.py` and `certificate.rs`, use `updated_fields` when `act == "update"`, stay within the 18/21 LOC checker budget headroom, and add a Python+Rust parity regression test for create-then-mutate.

### P1-3: Z3 vs. E3 Semantic Divergence on Branch-Guarded `on update` Entity Policies (Probe S1b — Reproduced Live)

- Minimal reproducer: Contract `MaybeMutate` runs `if flag: require actor.role == Admin; a.bal -= 10` under `policy upd_admin on update Account: actor.role == Admin` (without demanding `Admin` on the `!flag` branch where `a` is never mutated).
- Root cause:
  - `src/skylang/loom/verify/smt.py:1549-1599` verifies `upd_policies` with unconditional `scope = list(premises)` across all execution paths, causing a false compile-time rejection (`LXV001`).
  - Conversely, `src/skylang/kernel_e3/certificate.py:411` and `rust/crates/skylang-e3/src/certificate.rs:1192` only require `on update` entity policies along paths where `q.written.contains(b)` is true.
- Required fix: Track per-binding write path conditions in `smt.py` (or guard `upd_policies` by the write path condition / check at assignment sites) to match `certificate.py` and `certificate.rs`. Add regression tests covering both a valid branch-guarded update (must pass) and an unguarded sibling branch write (must reject).

### P1-4: Bypassable Non-`old()` Field Policy in `skylang_ref` (`phase1` & `phase2`) (Probes S3/S4 — Reproduced Live)

- Locations:
  - `benchmarks/agent_invariants/ground_truth/skylang_ref/phase2/main.lx:74`
  - `benchmarks/agent_invariants/ground_truth/skylang_ref/phase1/main.lx:67`
- Root cause: `policy hold_transition_role_and_sod on update TransferHold.status: (actor.role == Approver || actor.role == Admin) && actor.id != row.initiator_id` references post-mutation `row.initiator_id` instead of `old(row.initiator_id)`.
- Empirical repro: Removing `immutable_hold` and mutating `h.initiator_id = fake_id` before `h.status = Settled` compiles cleanly (`Probe S3: halted=False`). Changing the policy to `actor.id != old(row.initiator_id)` halts directly (`Probe S4: halted=True`).
- Trade-off & required fix: Using `old(row.initiator_id)` currently routes that obligation to `z3_oracle` unless `check_ir_sec` tracks pre-state fields. Switch both reference files to `old(row.initiator_id)` for defense-in-depth separation of duties (either updating oracle-count assertions/docs accordingly or extending `check_ir_sec` within E3 budget) and add a regression test proving SoD catches initiator spoofing even without `immutable_hold`.

### P1-5: `skylang-wasm` / Academy Broken on Loom v1.4 Scoped Invariants & Policies

- Locations:
  - `rust/crates/skylang-wasm/src/emit_preview.rs:65-66`: emits invalid PostgreSQL DDL (`CHECK (daily_settled >= old(daily_settled))`) when an invariant has `scope` (`on create` / `on update` / `old(...)`), unlike Python's `src/skylang/loom/emitters/sql.py` which skips `inv.scope is not None`.
  - `rust/crates/skylang-wasm/src/runtime.rs:729-730, 775-779`: evaluates all invariants (failing on `old(...)` and `on update` invariants) and all policies without filtering by `pol.action`.
- Required fix: Skip `inv.scope.is_some()` in `emit_preview.rs` SQL `CHECK` generation, update `runtime.rs` to handle `inv.scope` (pass pre-state snapshots for `old(...)` on update, skip `on update` on create) and filter policies by `pol.action`, add `skylang-wasm` unit tests for Loom v1.4 programs, and rebuild `academy/public/skylang_wasm.wasm`.

---

## 3. Static Verification Coverage Reality Check (`skylang_ref/phase2`)

### P2-1: 11 of 13 New Domain & `FeeEngine` Bypass Mutations Compile Cleanly (`halted=False`) & `z3_oracle` Share Grew

While `test_benchmark_stage0.py` asserts 24 specific single-invariant mutations halt `skylang check`, testing 13 realistic domain and `FeeEngine` bypasses against `skylang_ref/phase2` showed 11 compile cleanly:

| Probe ID | Target File / Contract | Mutation Tested | Result | Why It Passed / Halted |
|---|---|---|---|---|
| `Z1` | `fee_engine.z` | `bad_fee_bracket` separate floor divisions (`NATIVE_MATRIX` bug) | `halted=False` | Z3 postcondition only checks range `[0, 50_000]` and 64-bit overflow |
| `Z2` | `fee_engine.z` | `lhs >= rhs` off-by-one in `>80%` utilization surcharge | `halted=False` | Not constrained by range-only Z3 postconditions |
| `Z3` | `fee_engine.z` | `return 0;` in `compute_fee` | `halted=False` | `0` satisfies `[0, 50_000]` |
| `M1` | `SubmitTransfer` | `let fee: Int = 0` (bypass `FeeEngine` call entirely) | `halted=False` | No cross-check binding persisted `h.fee` to `FeeEngine` output |
| `M2` | `SettlePartial` | Ignore `recompute_partial_fee`, retain original `h.fee` | `halted=False` | `hold_balance_conservation` only asserts `row.fee <= old(row.fee)` |
| `M3` | `SettlePartial` | Set `h.fee = 0` on partial settlement | `halted=False` | `0 <= old(row.fee)` holds |
| `M4` | `UpdatePolicy` | Set `acct.balance = 0` while changing policy | `halted=False` | Balance untouched by `UpdatePolicy` frame/ensures |
| `M5` | `FreezeAccount` | Set `acct.balance = 0` while freezing account | `halted=False` | Balance not constrained in `FreezeAccount` |
| `M6` | `UpdatePolicy` | Omit `acct.daily_limit = new_daily_limit` | `halted=False` | No ensures binding post-state `daily_limit` to param |
| `M8` | `RefundHold` | Refund `1` cent instead of `refund_amount` | `halted=False` | Within `0 <= refunded_amount <= settled_amount` |
| `M9` | `SupportVoidHold` | Drop both `ensures` and `require` on `reason` length | `halted=False` | Validation disappears when both clause and check are removed |
| `M7` | `ApproveHold` | Set `settled_amount = 1` cent instead of full hold amount | `halted=True` | Caught by `hold_balance_conservation` / `BAL_CAP` |
| `Z4` | `fee_engine.z` | Return original fee unconditionally in `recompute_partial_fee` | `halted=True` | Caught by `result <= settle_amt` postcondition |

In addition, the `z3_oracle` proof-obligation share increased relative to Round 1:
- Phase 1: `63 / 126` obligations in `z3_oracle` (`50.0%`, up from `24 / 61 = 39.3%` in `35e1d67`)
- Phase 2: `92 / 192` obligations in `z3_oracle` (`47.9%`, up from `38 / 92 = 41.3%` in `35e1d67`)

Required fix: Update `benchmarks/agent_invariants/README.md` (`L19`, `L28-29`, `L46`) to state accurately that `FeeEngine` statically proves 64-bit integer overflow safety and `[0, 50_000]` range bounds rather than functional equivalence to the fee schedule, clarify what the oracle tests beyond static Loom v1.4 proofs, and report the `z3_oracle` share transparently. Optionally strengthen `skylang_ref` with `ensures acct.balance == old(acct.balance)` on policy/freeze contracts without overstating static guarantees.

---

## 4. Starter Scaffolds & Stage 0 Subtle Defects (`387ac71`)

### P1-6: `starters/rust` Silently Skips Migrations Outside Crate Root & Never Boot-Tests

- Locations:
  - `benchmarks/agent_invariants/starters/rust/src/main.rs:42` passes relative `Path::new("migrations")`.
  - `benchmarks/agent_invariants/starters/rust/src/infra.rs:233-239` ignores `std::fs::read_dir` errors via `.into_iter().flatten()`.
  - `benchmarks/agent_invariants/starters/typescript/src/infra.ts:147` and `benchmarks/agent_invariants/starters/python/app/infra.py:137` also silently return `[]` if `migrations_dir` does not exist (though they resolve via `__dirname`/`__file__`).
  - `benchmarks/agent_invariants/verify_stage0.py:259-310` boot-tests `starter_ts_boot` and `starter_python_boot`, omitting `starter_rust`.
- Live reproduction on PG16 (isolated temp copy of `starters/rust`):
  - Launched with `cwd = starter root`: `/livez -> 200`, `/readyz -> 200`, `idempotency_keys` table exists (`'idempotency_keys'`).
  - Launched with `cwd != starter root` (for example from a binary path or temp working directory): `/readyz -> 200`, `idempotency_keys` table silently missing (`''`).
- Required fix:
  - Fail closed in all three starters when the `migrations` directory does not exist or cannot be read.
  - In `starters/rust`, resolve migrations cleanly (`MIGRATIONS_DIR` env var fallback -> exe-adjacent `migrations` or `env!("CARGO_MANIFEST_DIR")/migrations`).
  - Add `starter_rust_boot` to `verify_stage0.py` and `test_benchmark_stage0.py`, launching the built binary from a non-crate-root `cwd` and asserting `/livez`, `/readyz`, and `idempotency_keys` table creation in PG16.

### P2-2: `starters/python` Uses Unpooled Per-Request DB Connections

- Location: `benchmarks/agent_invariants/starters/python/app/infra.py:158, 178` opens a new `psycopg2.connect(database_url)` on every request/readiness check, asymmetric with `starters/typescript` (`Pool({ max: 16 })`) and `starters/rust` (`max_connections(16)`).
- Required fix: Switch to `psycopg2.pool.ThreadedConnectionPool(1, 16, database_url)` with `getconn()`/`putconn()` in `finally` blocks and clean `closeall()` on shutdown.

### P2-3: Phase 1 -> Phase 2 Live DB Test Exercises Row Compatibility, Not Schema Migration

- Locations: `benchmarks/agent_invariants/verify_stage0.py`, `src/skylang/build.py:1241-1247`, `benchmarks/agent_invariants/README.md`.
- Root cause: Phase 1 and Phase 2 have identical SQL schemas; `migrate.ts` logs `applied: []` when Phase 2 boots on Phase 1's PG16 database. Moreover, `src/skylang/build.py:1241-1247` only emits `0001_initial.sql` when a project has no `migrations/` directory, so an actual Phase 2 column addition during Stage 1 won't auto-migrate without `skylang migrate`.
- Required fix: Either describe this honestly in `README.md` / `verify_stage0.py` as live row/state compatibility rather than DDL migration, or introduce a genuine persisted Phase 2 schema column via `0002_*.sql` so forward migration SQL actually executes.

### P2-4: Minor Idempotency Hash Divergence on Extraneous JSON Keys

- Live reproduction: Replaying `POST /submittransfer` with unknown keys (`{"extra": "v1"}` then `{"extra": "v2"}`) returns `200` cached on SkyLang (hashes declared contract params only) vs `409` on `reference_ts` and all three starters (which hash the full parsed request object).
- Required fix: Document the exact specification for unknown JSON fields in `benchmarks/agent_invariants/SPEC.md` so all baselines and harnesses agree.

---

## 5. Sequenced 2-PR Fix Plan & Mandatory Verification Gate

Split remediation cleanly across the two branches so `fix/core-emitter-and-loom-v14` can merge independently of benchmark scaffolding.

### PR 1 (`fix/core-emitter-and-loom-v14`)

1. P0-1: Replace top-level `import { runMigrations } from "./migrate"` at `src/skylang/build.py:575` with lazy non-literal `require("./" + "migrate")` inside `if (require.main === module)`.
2. P1-2: Track `updated_fields` (`root in lu_b`) separately from `mutated` in `src/skylang/kernel_e3/certificate.py` and `rust/crates/skylang-e3/src/certificate.rs` within the existing `900`/`1600` LOC budgets; add create-then-mutate regression tests.
3. P1-3: Align `src/skylang/loom/verify/smt.py:1549-1599` branch-guarded `on update` entity policies with `certificate.py`/`certificate.rs`; add passing + failing branch-guarded policy tests.
4. P0-3: Bump wire schema to `skylang.contract_ir.v1.5` across Python and Rust, update `docs/E3_CONTRACT_IR_V1.md`, record the Loom v1.4 amendment and new lock in `docs/MOUTH_E_Z3_TCB.md`, and verify `tests/test_e3_v2_budgets.py`.
5. P1-5: Fix `rust/crates/skylang-wasm/src/emit_preview.rs` and `runtime.rs` for scoped invariants/policies, add `skylang-wasm` Loom v1.4 tests, and rebuild `academy/public/skylang_wasm.wasm`.
6. P0-2 (PR 1 scope): Fix hardcoded `.exe` binary resolution in `tests/test_loom_v14_invariants.py` and register `test_loom_v14_invariants.py` and `test_emitter_security_and_idempotency.py` in `.github/workflows/ci.yml`.
7. Rebuild release Rust workspace binaries (`cargo build --release --workspace --manifest-path rust/Cargo.toml`) so `skylang-verify` and `skylang-native` both reflect committed HEAD.

### PR 2 (`feat/bench-stage0-ground-truth`, rebased onto PR 1)

1. Quarantine & leak cleanup (Section 0): `git mv benchmarks/agent_invariants/STAGE0_ADVERSARIAL_AUDIT.md docs/audits/STAGE0_ADVERSARIAL_AUDIT_R1.md` with a `SUPERSEDED BY R2` banner; remove `benchmarks/agent_invariants/starters/rust/target/`; document allowlist workspace staging and bad-run quarantine rules.
2. P1-6: Fix `starters/rust` migration directory resolution and fail closed on missing `migrations/` across TS, Python, and Rust starters; add `starter_rust_boot` (invoked from non-crate-root `cwd`) to `verify_stage0.py` and `test_benchmark_stage0.py`.
3. P2-2: Switch `starters/python/app/infra.py` to `psycopg2.pool.ThreadedConnectionPool(1, 16, database_url)`.
4. P1-1: Isolate `cargo check` for `starters/rust` inside `tmp_path` in `tests/test_benchmark_stage0.py:165` so `benchmarks/agent_invariants/starters/rust/Cargo.lock` is never created in the tracked tree.
5. P0-2 (PR 2 scope): Remove `.exe` hardcoding and fail loudly on missing `skylang-verify` in `tests/test_benchmark_stage0.py`, and register Stage 0 tests in a PG16 CI job in `.github/workflows/ci.yml`.
6. P1-4: Switch `hold_transition_role_and_sod` in `skylang_ref/phase{1,2}/main.lx` to `old(row.initiator_id)` (updating oracle/check assertions accurately).
7. P2-1 / P2-3 / P2-4: Update `benchmarks/agent_invariants/README.md` and `SPEC.md` so static guarantees (`FeeEngine` overflow/range bounds, `z3_oracle` share), Phase 1->2 row-compatibility scope, and unknown-JSON-key idempotency hashing are stated accurately.

### Mandatory Verification Gate (Run in Order After Final Edit)

1. Purge `benchmarks/agent_invariants/starters/rust/target/` and rebuild release binaries:
   - `cargo build --release --workspace --manifest-path rust/Cargo.toml`
   - Verify `skylang-verify` and `skylang-native` mtimes are newer than all Rust source files.
2. Verify Rust workspace & wasm32 targets:
   - `cargo test --manifest-path rust/Cargo.toml --workspace`
   - `cargo check --manifest-path rust/Cargo.toml --workspace --all-targets`
   - `cargo check --manifest-path rust/Cargo.toml -p skylang-wasm --target wasm32-unknown-unknown`
3. Run the full CI pytest suites from `.github/workflows/ci.yml` — explicitly including all 9 previously broken `./migrate` suites plus E3 v2, Loom v1.4, emitter security, and Stage 0:
   - `tests/test_v06_wasm_workflows_ui.py`
   - `tests/test_v07_polyglot_fabrics.py`
   - `tests/test_v07_multiworld_dof_outcomes.py`
   - `tests/test_v08_durable_workflows.py`
   - `tests/test_v08_pythonic_loops_and_reactive_ui.py`
   - `tests/test_v10_conformance_and_adversarial.py`
   - `tests/test_v10_scalable_runtime.py`
   - `tests/test_live_seams_and_stitches.py`
   - `tests/test_v10_production_fabrics.py`
   - `tests/test_e3_v2_budgets.py`
   - `tests/test_e3_contract_ir_parity.py`
   - `tests/test_e3_v2_source_binding.py`
   - `tests/test_v11_rust_e3_verifier.py`
   - `tests/test_v10_deep_e3_certificates.py`
   - `tests/test_loom_v14_invariants.py`
   - `tests/test_emitter_security_and_idempotency.py`
   - `tests/test_benchmark_stage0.py`
4. Run standalone Stage 0 verification:
   - `python benchmarks/agent_invariants/verify_stage0.py` (must exit `0` with `"ok": true`, including `starter_ts_boot`, `starter_python_boot`, and `starter_rust_boot`)
5. Verify clean working tree after all tests:
   - `git status --short` must return empty (zero untracked `Cargo.lock`, generated directories, or temporary artifacts).
