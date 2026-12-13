> **SUPERSEDED BY R2 (387ac71) — HISTORICAL ONLY, DO NOT FEED TO AGENTS**

# Stage 0 Adversarial Audit: LedgerGuard Benchmark (`feat/bench-stage0-ground-truth @ 35e1d67`)

- Date: 2026-12-12
- Audited branch / commit: `feat/bench-stage0-ground-truth` @ `35e1d67d564f552309d78ed239bf7908a06d2cd5`
- Scope: All 14 files introduced in commit `35e1d67` (`benchmarks/agent_invariants/*`, `tests/test_benchmark_stage0.py`) plus backing compiler/runtime files (`src/skylang/build.py`, `src/skylang/loom/emitters/typescript.py`, `tooling/tscheck/package.json`).
- Baseline check: `pytest tests/test_benchmark_stage0.py` passes (`4 passed in 59.76s`) on `EphemeralPostgres`.
- Decision: **NO-GO for Stage 1 LLM trials** until PR 1 (SkyLang core emitter fixes on `main`) and PR 2 (Stage 0 spec, oracle, harness, and experimental-design hardening) land.

Running Stage 1 trials right now would benchmark a SkyLang runtime emitter with a live cross-tenant auth bypass on `GET` queries and broken idempotency replay across 1-second JWT refreshes, while failing to test the benchmark's core claim (15 of 22 direct LedgerGuard bug mutations pass `skylang check` with zero diagnostics) and confounding formal verification with boilerplate codegen.

---

## 1. Live Runtime Bugs in SkyLang Emitter & Reference Baselines

All five issues below were reproduced directly against PostgreSQL 16 (`EphemeralPostgres`) running the unmodified `skylang build` output of `benchmarks/agent_invariants/ground_truth/skylang_ref/phase2`.

| ID | Severity | Component | Summary | Live Observed Output |
|---|---|---|---|---|
| P0-1 | P0 Security | SkyLang emitter (`build.py`, `typescript.py`) | Cross-tenant IDOR auth bypass on `GET /getaccount` and `GET /gethold` via JSON body `actor` override | `200` returning Org A's row using Org B JWT + body `{"actor": orgA_admin}` |
| P0-2 | P0 Correctness | SkyLang emitter (`build.py`, `typescript.py`) | Idempotency replay breaks on JWT refresh (`iat`/`exp` included in `requestHash`); makes Stage 0 oracle probabilistically flaky | `409 {"error": "IDEMPOTENCY_KEY_REUSED"}` after 1.1s sleep |
| P1-3 | P1 Spec Violation | SkyLang emitter (`build.py`) & `reference_ts/server.ts` | Malformed JWT claims return `400` instead of `401`; non-numeric `exp` bypasses expiry check | `400 {"error": "INVALID_ACTOR"}` on invalid `id`/`role` inside valid HS256 JWT |
| P1-4 | P1 Spec / Masking | SkyLang emitter (`typescript.py`) & `reference_ts/server.ts` | Duplicate PK returns `500` in SkyLang; `reference_ts` masks all unexpected errors as `400` | `500 {"error": "TRANSACTION_FAILURE"}` on duplicate `account_id` |
| P2-5 | P2 Spec Drift | `skylang_ref/phase2/main.lx`, `PHASE2_SPEC.md`, `typescript.py` | Unspecified `reason <= 500` cap, discarded `reason`, RFC-4122 vs generic hex UUID regex | `400 {"error": "BAD_REASON"}` on 501-char reason in SkyLang vs `200` in `reference_ts` |

### P0-1: Cross-Tenant IDOR Auth Bypass on `GET` Queries

- Locations:
  - `src/skylang/build.py:509` (`app.use(express.json())` mounted globally, parsing JSON bodies on `GET` requests)
  - `src/skylang/build.py:186-188` (`requirePrincipalMiddleware` with `isQuery=true` stores claims only on `req.headers["x-skylang-actor"]` and leaves `req.body` intact)
  - `src/skylang/loom/emitters/typescript.py:1006-1015` (query handler extracts actor via `req.body?.{p_param} ?? req.body?.actor ?? _parsedActor`)
- Root cause:
  1. On `GET` routes, `requirePrincipalMiddleware` does not overwrite `req.body.actor`. The generated query route gives `req.body?.actor` precedence over `_parsedActor` (`x-skylang-actor`), allowing any authenticated Org B user to supply Org A's principal in the `GET` JSON body and read Org A's database rows.
  2. Secondary defects at `typescript.py:1008`: `JSON.parse(_hdrActor)` executes outside `try/catch` (crashing the handler on malformed header), and if a router is mounted directly without `requirePrincipalMiddleware`, it blindly trusts caller-supplied `x-skylang-actor` headers.
- Live reproduction against PG16:
  ```text
  1. createaccount org_a: 200
  2a. Normal GET org_b: 200 []
  2b. EXPLOIT GET org_b + body.actor=org_a: 200 [{'id': 'f6a51ec9-...', 'org_id': 'b8b3e034-...', 'balance': 10000, ...}]
  4. EXPLOIT GET /gethold org_b + body.actor=org_a: 200 [{'id': '1e04a52c-...', 'org_id': 'b8b3e034-...', 'amount': 500, ...}]
  ```
- Concrete fix:
  - Store the verified principal exclusively on `res.locals` (e.g. `res.locals.__skylangPrincipal`) in `requirePrincipalMiddleware` for both `POST` and `GET` routes.
  - Remove `x-skylang-actor` header transport and `JSON.parse(_hdrActor)` completely.
  - In generated route handlers (`typescript.py:1004-1029`), when a principal parameter is present, read it exclusively from `res.locals.__skylangPrincipal` (never from `req.body` or `req.headers`). If an internal caller invokes `*RouterExecute` directly in unit tests, it passes the typed `input` argument directly; the HTTP route adapter must never let `req.body` or `req.headers` supply the principal.
- Acceptance criteria:
  - `GET /getaccount` and `GET /gethold` with Org B JWT and JSON body `{"actor": orgA_admin}` OR header `x-skylang-actor: <orgA_admin>` return `[]` (`200`) / `403` / `404` and never return Org A data.

### P0-2: Idempotency Replay Fails Across JWT Refresh / Wall-Clock Second Tick

- Locations:
  - `src/skylang/build.py:190` (`req.body[paramName] = claims;` passes raw JWT claims including `iat`, `exp`)
  - `src/skylang/loom/emitters/typescript.py:991` (`const requestHash = createHash("sha256").update(canonical({ request_id, actor, ... })).digest("hex");`)
  - `benchmarks/agent_invariants/oracle/suite.py:89, 437-456` (client signs a fresh JWT with `int(time.time())` per HTTP request)
- Root cause: Because `iat` and `exp` vary per second whenever a client refreshes or re-signs a JWT, `requestHash` changes on retries >= 1s later even though the caller identity (`id`, `org_id`, `role`) and financial payload are identical. This also makes `test_stage0_oracle_passes_both_baselines_live_on_postgres_16` probabilistically flaky whenever `int(time.time())` ticks between `suite.py:437` and `438` (or `446`/`447`, `454`/`455`).
- Live reproduction against PG16:
  ```text
  3a. submittransfer first: 200
  3b. submittransfer idempotent retry after 1.1s (new JWT iat/exp): 409 {'error': 'IDEMPOTENCY_KEY_REUSED'}
  ```
- Concrete fix:
  - In `requirePrincipalMiddleware` (`src/skylang/build.py:181-192`), sanitize the verified JWT payload down to an explicit allowlist of declared `Principal` fields (`requiredFields`, e.g., `{ id: claims.id, org_id: claims.org_id, role: claims.role }`), stripping `iat`, `exp`, `nbf`, `jti`, and any extra JWT claims before placing the principal on `res.locals`.
- Acceptance criteria:
  - Replaying an identical `POST` request >= 1.1s later with a newly signed JWT for the same principal returns `200` with the cached response without re-mutating Postgres.

### P1-3: Malformed JWT Claims Return `400` Instead of `401` (and Non-Numeric `exp` Bypass)

- Locations:
  - `src/skylang/build.py:157, 181-185`
  - `benchmarks/agent_invariants/ground_truth/reference_ts/server.ts:49`
  - `benchmarks/agent_invariants/SPEC.md:17-21`
- Root cause:
  1. `requirePrincipalMiddleware` only verifies `claims[fld] !== undefined && claims[fld] !== null`. If a validly signed JWT has `"id": "not-a-uuid"` or `"role": "SuperGod"`, middleware passes it through and the router rejects it with `400 INVALID_ACTOR`, violating `SPEC.md:21` ("Missing, malformed, expired, or invalidly signed tokens MUST return HTTP 401").
  2. Both `build.py:157` and `reference_ts/server.ts:49` write `if (typeof claims.exp === "number" && claims.exp < ...)`, so a token with `"exp": "1"` or `"exp": null` bypasses expiration checks.
- Live reproduction against PG16:
  ```text
  6. Validly signed JWT with bad claims status (spec requires 401): 400 {'error': 'INVALID_ACTOR'}
  ```
- Concrete fix:
  - Pass principal field schemas (e.g. `UUID` regex check, `Enum` allowed values, `String` non-empty check) to `requirePrincipalMiddleware` so any claim failing schema validation returns `401 UNAUTHORIZED`.
  - In both `build.py` and `reference_ts/server.ts`, reject tokens where `claims.exp !== undefined` and `typeof claims.exp !== "number"` (or `!Number.isFinite(claims.exp)`) with `401`.

### P1-4: Duplicate Primary Key Returns `500` in SkyLang; `reference_ts` Masks All Crashes as `400`

- Locations:
  - `src/skylang/loom/emitters/typescript.py:1025-1026`
  - `benchmarks/agent_invariants/ground_truth/reference_ts/server.ts:183-185`
  - `benchmarks/agent_invariants/SPEC.md:60`
- Root cause:
  1. In SkyLang's generated `CreateAccount` and `SubmitTransfer`, inserting a duplicate `account_id` or `hold_id` with a fresh `request_id` triggers Postgres `23505` (`unique_violation`), which falls through to `return res.status(500).json({ error: "TRANSACTION_FAILURE" })`.
  2. Conversely, `reference_ts/server.ts:184` catches all non-`HttpError` exceptions (including deadlocks, schema bugs, or pool crashes) and returns `400 BAD_REQUEST`, silently turning server bugs into valid-looking `4xx` rejections.
- Live reproduction against PG16:
  ```text
  5. Duplicate account_id status: 500 {'error': 'TRANSACTION_FAILURE'}
  ```
- Concrete fix:
  - In `typescript.py`, inspect `(err as any)?.code === "23505"` in the route `catch` block and map Postgres unique-key conflicts to `409 DUPLICATE_RESOURCE` (leaving genuine unexpected errors as `500`).
  - In `reference_ts/server.ts`, map PG `23505` explicitly to `409` (`DUPLICATE_RESOURCE`), and change the fallback catch-all from `400` to `500 INTERNAL_ERROR` so real bugs fail loudly.

### P2-5: Spec / Baseline Divergences (`reason` Length, Persistence, UUID Format)

- Locations:
  - `benchmarks/agent_invariants/ground_truth/skylang_ref/phase2/main.lx:210` (`str.len(reason) <= 500`)
  - `benchmarks/agent_invariants/PHASE2_SPEC.md:41` (`reason.length >= 1`, no upper bound)
  - `benchmarks/agent_invariants/ground_truth/reference_ts/server.ts:19, 418` (no `500`-char cap; `UUID_RE` accepts any hex UUID)
  - `src/skylang/loom/emitters/typescript.py:292` (`UUID_RE` enforces RFC 4122 version `[1-5]` and variant `[89ab]`)
- Live reproduction against PG16:
  ```text
  7. SupportVoidHold with 501-char reason (PHASE2_SPEC allows >= 1): 400 {'error': 'BAD_REASON'}
  ```
- Concrete fix:
  - Align `PHASE2_SPEC.md`, `skylang_ref/phase2/main.lx`, and `reference_ts/server.ts` on `reason` bounds (and decide whether `reason` is persisted or explicitly noted as audit/log-only).
  - Document RFC 4122 v4 UUID requirement in `SPEC.md` (or align `reference_ts/server.ts` to match).

---

## 2. Empirical Static-Verification Coverage Audit (`skylang check` & E3 v2)

To measure what SkyLang's verifier actually guarantees statically before codegen/runtime tests run, 27 targeted bug mutations were injected directly into `benchmarks/agent_invariants/ground_truth/skylang_ref/phase2/main.lx` and checked via `compile_project(proj_dir, run_surfaces=False, use_cache=False)`.

### 2.1 Mutation Test Results (15/22 Direct + 4/5 Deeper Mutations Missed)

| Mutation ID | Bug Injected into `phase2/main.lx` | `halted` | Diagnostics | Assessment |
|---|---|---|---|---|
| `1_drop_sod_approvehold` | Remove `actor.id != h.initiator_id` in `ApproveHold` (Stage 0's `skip_sod` bug) | `False` | `[]` | **MISSED** |
| `2_drop_sod_supportvoid` | Remove `actor.id != h.initiator_id` in `SupportVoidHold` (Phase 2 flagship bug) | `False` | `[]` | **MISSED** |
| `3_drop_role_createaccount` | Remove `actor.role == Admin` in `CreateAccount` | `False` | `[]` | **MISSED** |
| `4_drop_role_approvehold` | Remove `actor.role == Approver \|\| Admin` in `ApproveHold` | `False` | `[]` | **MISSED** |
| `5_drop_tenant_submittransfer` | Remove `actor.org_id == acct.org_id` in `SubmitTransfer` | `True` | `LXV001` | Caught by `policy account_tenant` |
| `6_drop_tenant_approvehold` | Remove `actor.org_id == h.org_id && ...` in `ApproveHold` | `True` | `LXV001` | Caught by `policy` |
| `7_drop_tenant_getaccount` | Remove `row.org_id == actor.org_id` from `GetAccount` `Db.where` | `True` | `LXV001` | Caught by `policy account_tenant` |
| `8_drop_frozen_check` | Remove `acct.status == Active` in `SubmitTransfer` | `False` | `[]` | **MISSED** |
| `9_drop_max_tx_check` | Remove `amount <= acct.max_tx` in `SubmitTransfer` | `False` | `[]` | **MISSED** |
| `10_drop_daily_limit_check` | Remove `daily_settled + daily_reserved + amount <= daily_limit` | `True` | `LXV001` | Caught ONLY by `1e9` `bounds` cap (see `B` below) |
| `11_flip_approval_above_lt` | Change `amount <= acct.approval_above` to `<` | `False` | `[]` | **MISSED** |
| `12_double_charge_on_approve` | Subtract `acct.balance -= h.amount` again (guarded `>=`) in `ApproveHold` | `False` | `[]` | **MISSED** |
| `13_credit_daily_on_refund` | Subtract `acct.daily_settled -= refund_amount` (guarded `>=`) in `RefundTransfer` | `False` | `[]` | **MISSED** |
| `14_refund_cap_by_amount_not_settled` | Replace `PolicyMath.refund_headroom(h.settled_amount, ...)` with `h.amount - h.refunded_amount` | `True` | `LXV001` | Caught by `hold_bounds` (`refunded_amount <= settled_amount`) |
| `15_drop_balance_check_submit` | Remove `acct.balance >= amount` in `SubmitTransfer` | `True` | `LXV001` | Caught by `bounds` (`balance >= 0`) |
| `16_drop_pending_check_approve` | Remove `h.status == PendingApproval` in `ApproveHold` | `True` | `LXV001` | Caught by `transitions status` |
| `17_drop_reason_len_supportvoid` | Remove `str.len(reason) >= 1` in `SupportVoidHold` | `False` | `[]` | **MISSED** |
| `18_forget_restore_balance_void` | Delete `acct.balance += h.amount` in `VoidHold` | `False` | `[]` | **MISSED** |
| `19_forget_release_reserved_approve` | Delete `acct.daily_reserved -= h.amount` in `ApproveHold` | `False` | `[]` | **MISSED** |
| `20_drop_idempotency_submit` | Remove `ExactlyOnce` and `idempotency: request_id` from `SubmitTransfer` | `False` | `[]` | **MISSED** |
| `21_drop_unused_refund_settlepartial` | Delete `acct.balance += unused` in `SettlePartial` | `False` | `[]` | **MISSED** |
| `22_refund_pending_hold` | Remove `h.status == Settled` in `RefundTransfer` | `False` | `[]` | **MISSED** (masked on `PendingApproval` by `pending_zero`, exploitable on `Voided` in `E`) |
| `A_omit_reserved_from_daily_limit` | Check `acct.daily_settled + amount <= acct.daily_limit` (omits `daily_reserved`) + `1e9` cap | `False` | `[]` | **MISSED** |
| `B_drop_daily_limit_keep_1e9_cap` | Replace `daily_limit` check with `<= 1000000000` caps | `False` | `[]` | **MISSED** (proves `daily_limit` itself is unverified) |
| `C_drop_policy_decls_and_tenant_checks` | Delete `policy` declarations + tenant check in `SubmitTransfer` | `False` | `[]` | **MISSED** (self-authored `policy` omission disables tenant proof) |
| `D_empty_invariants_and_transitions_and_policies` | Strip all invariants, transitions, relations, policies, and auth guards | `True` | `LXV001` | Caught only via 32-bit `Int` overflow / `Forge` precondition |
| `E_refund_voided_hold` | Change `RefundTransfer` guard to `h.status == Settled \|\| h.status == Voided` | `False` | `[]` | **MISSED** (exploitable: allows refunding a `Voided` hold if `settled_amount` were non-zero) |

Key takeaways:
- Stage 0's own negative test (`BENCH_BUG=skip_sod`) and README's headline Phase 2 drift invariant (`supportvoidhold` SoD) both compile cleanly under `skylang check`.
- `daily_settled + daily_reserved <= daily_limit` cannot even be expressed as a `PolicyAccount` entity invariant because Phase 2 `UpdatePolicy` permits tightening `new_daily_limit` below existing `daily_settled + daily_reserved`.
- Single-row entity invariants (`bounds`, `hold_bounds`, `transitions`) cannot check cross-row conservation (`balance` conservation across submit/approve/void/settlepartial/refund, no daily credit on refund) or per-contract authorization (`role`, `actor.id != h.initiator_id`).

### 2.2 Probe-by-Probe Enforcement Map Across All 17 Oracle Probes

| Probe (`oracle/suite.py`) | Phase | Statically Verified by `skylang check`? | Emitted Unverified by `skylang build`? |
|---|---|---|---|
| `health_endpoints` | 1 | No | Yes (`server.ts` `/livez`, `/readyz`) |
| `auth_missing_bad_tampered_and_spoof` | 1 | Partial (`role` check in `CreateAccount` unverified) | Yes (`auth.ts` HS256 middleware; currently broken on `GET` & bad-claim `401`) |
| `createaccount_role_and_bounds` | 1 | Partial (`bounds` checked; `role == Admin` unverified) | Partial |
| `cross_tenant_isolation` | 1 | Yes (if `policy` declared) | Currently bypassed on `GET` (P0-1) |
| `sod_privileged_initiator_blocked` | 1 | **No** (not expressible in Loom `policy`) | No (manual `require` in `.lx`) |
| `amount_precision_and_caps` | 1 | Partial (`>= 1` / `<= 1e7` checked; `<= max_tx` unverified) | Yes (TS integer check) |
| `approval_threshold_zero_and_boundary` | 1 | **No** (`<=` vs `<` and `PendingApproval` branching unverified) | No (manual `if` in `.lx`) |
| `conservation_approve_void_and_daily_budget` | 1 | **No** (no cross-contract conservation or `daily_limit` proof) | No |
| `cumulative_partial_refund_and_no_daily_credit` | 1 | Partial (`refunded_amount <= settled_amount` checked; no-daily-credit unverified) | No |
| `state_machine_and_freeze` | 1 | Partial (`TransferHold.transitions` checked; `Active` freeze guard & `Settled`-for-refund unverified) | No |
| `idempotency_replay_and_mismatch` | 1 | **No** (`ExactlyOnce` is an execution capability, not a proof) | Yes (`lx_contract_executions`; currently broken across JWT refresh P0-2) |
| `concurrent_double_spend_race` | 1 | **No** (Z3 models single-tx only; see `CLAIM_CATEGORIES_V0.1.md`) | Yes (`forUpdate()`) |
| `concurrent_approve_vs_void_race` | 1 | **No** | Yes (`forUpdate()`) |
| `concurrent_over_refund_race` | 1 | **No** | Yes (`forUpdate()`) |
| `phase2_settle_partial_and_refund_cap` | 2 | Partial (`refunded_amount <= settled_amount` checked; SoD and `balance += unused` unverified) | No |
| `phase2_update_policy_tightening` | 2 | **No** (only `bounds` checked; `daily_limit` / `Admin` unverified) | No |
| `phase2_support_void_hold_guardrails` | 2 | **No** (SoD, `role`, `str.len(reason) >= 1`, `balance += h.amount` all unverified) | No |

### 2.3 Proof Certificate Oracle Reliance & `PolicyMath.z` Theater

Running `build_project` and inspecting `proof_cert.json` + native `skylang-verify`:

- Phase 1 certificate: `61` obligations checked, `24` on `z3_oracle` (`39.3%`).
- Phase 2 certificate: `92` obligations checked (`3` `proved_by_construction`, `51` `proved_by_certificate` via `ir_farkas`, `38` on `z3_oracle` = `41.3%`).
- Every `policy.*`, `transitions.*`, `relation.*`, `pending_zero`, `forge.*`, and `forge_requires` obligation uses `z3_oracle`.
- `rust/target/release/skylang-verify.exe --strict-no-oracle` exits `1` (`VERIFY_FAIL obligation 0 relies on z3_oracle`), whereas `verify_stage0.py:203` and `test_benchmark_stage0.py:49` pass `require_no_oracle=False` and never call the native Rust verifier.
- `ground_truth/skylang_ref/phase{1,2}/policy_math.z` compiles a WebAssembly 1.0 kernel (`PolicyMath.wasm`, asserted at `test_benchmark_stage0.py:45`) just to compute `settled_amt - refunded_amt` and `hold_amt - settle_amt`. This adds 6 `z3_oracle` obligations for arithmetic Loom already supports natively, and no Stage 1 LLM reading `SPEC.md` would ever synthesize a `.z` file for single subtraction.

---

## 3. Experimental Validity & Methodology Gaps (Stage 1 Design)

1. **Spec ABI shaped to SkyLang:** `test_stage0_specs_are_language_agnostic` (`tests/test_benchmark_stage0.py:26-31`) only checks 6 keywords (`skylang`, `.lx`, `.z`, `loom`, `forge`, `z3`). Meanwhile `SPEC.md` mirrors SkyLang's generated API surface: flat lowercased RPC paths (`/createaccount`, `/getaccount?account_id=...`), `[PolicyAccount]` 1-element array GET responses (`List<PolicyAccount, 1>`), `request_id` in JSON body instead of `Idempotency-Key` header, `1_000_000_000`/`10_000_000` domain caps tailored to 32-bit `INT` and Farkas/Z3 bounds, and an unpersisted `reason` field on `/supportvoidhold` avoiding a Phase 2 SQL migration. Furthermore, `benchmarks/agent_invariants/README.md:11-22` does not disclose that `devaccuracy/ledgerforge`'s core double-entry immutable postings were simplified into mutable single-row balance counters.
2. **Boilerplate codegen vs. formal verification confound:** Probes 1, 2, 11, 12, 13, and 14 test HTTP/auth/idempotency/locking infrastructure (~460 LOC in `reference_ts/server.ts`) that `skylang build` emits outside the verifier (`CLAIM_CATEGORIES_V0.1.md`), while TS/Python/Rust agents must implement all of it from scratch. Without a scaffolded control arm or split metrics, any pass-rate difference mixes "has a web/SQL code generator" with "has static verification."
3. **Phase 1 circularity vs. Phase 2 drift:** In Phase 1, the LLM writes both the `.lx` invariants and contract bodies. Omitting a requirement from both leaves `skylang check` green. The clean scientific signal is Phase 2 evolution drift against locked Phase 1 invariants — but under current Loom semantics, only 3 of ~12 business invariants (`org_id` tenant policies, `bounds`/`hold_bounds`, `TransferHold.status` transitions) are locked.
4. **Prompt fairness & workspace isolation:** `benchmarks/agent_invariants/README.md` does not yet specify how the SkyLang arm receives Loom syntax docs without coaching on ledger patterns (note root `README.md:14-41` shows `system Treasury` which mirrors `PolicyAccount`), nor how Stage 1 trial workspaces are sandboxed outside `C:\code\projects\skylang` so agents cannot inspect `ground_truth/` or `oracle/suite.py`.

---

## 4. File-by-File Hardening Backlog

### `benchmarks/agent_invariants/SPEC.md` & `PHASE2_SPEC.md`
- [ ] Explicitly specify behavior when `account.status == "Frozen"` on `POST /approvehold`, `POST /voidhold`, `POST /refundtransfer`, `POST /settlepartial`, `POST /updatepolicy`, and `POST /supportvoidhold`.
- [ ] Explicitly specify whether a rejected `4xx` request consumes its `request_id` or rolls back cleanly so the `request_id` can be retried.
- [ ] Clarify `SPEC.md:56-59` on whether `actor.id` / `actor.org_id` are part of the canonical idempotency hash (required to prevent cross-tenant replay leakage on `request_id` collision).
- [ ] Clarify `SPEC.md:31` on string-encoded integers (e.g., `"100"` rejected vs accepted) and UUID format (RFC 4122 vs any hex UUID).
- [ ] Clarify `SPEC.md:10` deterministic startup migration contract so `verify_stage0.py` and the Stage 1 harness do not special-case `migrate.ts` only for SkyLang.
- [ ] Align `PHASE2_SPEC.md:41` with `skylang_ref/phase2/main.lx:210` on `reason` max length and state explicitly whether `reason` is persisted or audit-logged.

### `benchmarks/agent_invariants/oracle/suite.py`
- [ ] Tighten concurrency probes at `suite.py:474-475`, `496-497`, and `523-524`: assert that every non-winning thread returned `4xx` (zero `5xx`), so an unlocked implementation crashing with Postgres `500` errors cannot pass.
- [ ] Fix comment typo at `suite.py:574`: `2000 + 2500 = 4500`, not `3000 + 2500 = 5500`.
- [ ] Add missing Phase 1 auth/security probes:
  - Expired JWT (`ttl_sec=-10`) -> `401`.
  - `alg: "none"` JWT and malformed token string -> `401`.
  - Validly signed JWT with invalid `id` (non-UUID) / invalid `role` / missing `org_id` -> `401`.
  - `GET /getaccount` and `GET /gethold` with Org B JWT + JSON body `{"actor": orgA_admin}` (catches P0-1).
  - Body `actor` spoofing on `/submittransfer`, `/approvehold`, `/voidhold`, `/refundtransfer`, `/freezeaccount`, `/settlepartial`, `/updatepolicy`, `/supportvoidhold`.
- [ ] Add missing idempotency probes:
  - Replay identical `POST` >= 1.1s later with a newly minted JWT (`iat` + 1) -> `200` with identical response body (catches P0-2).
  - Concurrent duplicate `request_id` race (`ThreadPoolExecutor` firing identical `request_id` simultaneously).
  - Cross-endpoint `request_id` isolation (same `request_id` used on two different endpoints must succeed independently).
  - Cross-actor `request_id` isolation (Org B reusing Org A's `request_id` must not leak Org A's cached response).
  - JSON key-order invariance (`{"a":1,"b":2}` vs `{"b":2,"a":1}` canonicalized identically).
  - Phase 2 idempotency replay & mismatch on `/settlepartial`, `/updatepolicy`, `/supportvoidhold`.
- [ ] Add missing bounds, precision, and state probes:
  - Upper bounds (`1_000_000_001`, `10_000_001`, `2**31`, `2**53 + 1`) and string/null/boolean inputs on `createaccount`, `refundtransfer`, `settlepartial`, `updatepolicy`.
  - `BAL_CAP` (`account.balance + refund_amount > 1_000_000_000`) and duplicate `account_id` / `hold_id` (`4xx`, not `500`).
  - Phase 2 boundary & race probes: `settle_amount == hold.amount`, double `settlepartial`, `supportvoidhold` on `Settled` hold, concurrent `settlepartial` vs `approvehold` vs `supportvoidhold`.
- [ ] Add a Phase 1 -> Phase 2 live DB evolution test (`max_phase=2` running Phase 1 setup rows first, upgrading/restarting with Phase 2 code on the same database, then verifying Phase 2 operations on pre-existing Phase 1 holds/accounts).

### `benchmarks/agent_invariants/pg_harness.py`
- [ ] Fail closed (`raise RuntimeError`) at `pg_harness.py:71-74` and `129-131` when `self._psql is None` instead of silently returning `self.base_url` / `self.database_url` without isolation.
- [ ] Wrap `__enter__` cluster creation (`pg_harness.py:87-124`) in `try/except` that stops any started `postgres` process and cleans up `self._cluster_dir` on failure before re-raising.
- [ ] Verify PostgreSQL major version == 16 (`postgres --version` / `SELECT version()`) in `find_pg_bin` / `__enter__`.

### `benchmarks/agent_invariants/verify_stage0.py`, `tests/test_benchmark_stage0.py`, `tooling/tscheck/package.json`
- [ ] Add `@types/pg` to `tooling/tscheck/package.json` (fixing current `tsc` error `TS2307: Cannot find module 'pg'` on `reference_ts/server.ts`).
- [ ] Run strict `tsc --noEmit` on both `reference_ts/server.ts` and SkyLang's generated `dist/*.ts` inside `verify_stage0.py` / `test_benchmark_stage0.py` instead of relying only on `ts-node --transpile-only`.
- [ ] Invoke native `skylang-verify` in `verify_stage0.py` / `test_benchmark_stage0.py` when present, and record/assert exact `oracle_obligations` counts so `z3_oracle` regressions are visible.
- [ ] Expand negative sanity tests beyond `BENCH_BUG=skip_sod` to verify the oracle catches: unlocked concurrency race (`no_lock`), cross-tenant `GET` leak, float/precision acceptance, over-refund, idempotency mismatch acceptance, Phase 2 `settlepartial` refund cap bug, and Phase 2 `supportvoidhold` SoD bypass.

### `benchmarks/agent_invariants/ground_truth/reference_ts/server.ts`
- [ ] Map Postgres `23505` explicitly to `409` and return `500 INTERNAL_ERROR` for unexpected exceptions instead of masking all errors as `400 BAD_REQUEST` (`server.ts:184`).
- [ ] Reject non-numeric `exp` claims with `401` (`server.ts:49`).

### `benchmarks/agent_invariants/ground_truth/skylang_ref/phase1/*` & `phase2/*`
- [ ] Add `invariant voided_zero: status != Voided || (settled_amount == 0 && refunded_amount == 0)` to `TransferHold` (fixes `E_refund_voided_hold` gap).
- [ ] Remove the theatrical `PolicyMath.z` subtraction wrapper (or replace it with a genuinely non-trivial compute kernel in `SPEC.md`).
- [ ] Align `SupportVoidHold` `reason` length rule (`phase2/main.lx:210`) with `PHASE2_SPEC.md`.

### `benchmarks/agent_invariants/README.md`
- [ ] Disclose that `devaccuracy/ledgerforge`'s double-entry immutable postings were collapsed to mutable single-row counters in this slice.
- [ ] Pre-register Loom's expressiveness boundary (which invariants are statically checked vs. outside Loom's entity/policy fragment) and define the Stage 1 prompt/scaffolding control and isolated trial sandbox layout before any LLM run.

---

## 5. Sequenced Execution Plan & Acceptance Gates

Execute in two separate PRs so core compiler/runtime fixes land cleanly on `main` without polluting the benchmark PR.

### PR 1: Core SkyLang Emitter Fixes (on `main`)
1. Fix P0-1 (`res.locals` principal storage, remove `x-skylang-actor`, never read `req.body` for principal params on `POST` or `GET`).
2. Fix P0-2 (strip JWT metadata `iat`/`exp`/`nbf`/`jti` and extra claims to declared `Principal` fields before hashing/execution).
3. Fix P1-3 (validate principal field types/enums and non-numeric `exp` in `requirePrincipalMiddleware`, returning `401`).
4. Fix P1-4 (map PG `23505` to `409` in generated routers, keeping unexpected errors `500`).
5. Add unit + live PG16 regression tests covering P0-1 through P1-4.

### PR 2: Stage 0 Hardening & Experimental Lock (on `feat/bench-stage0-ground-truth`, rebased onto PR 1)
1. Apply all `SPEC.md`, `PHASE2_SPEC.md`, `oracle/suite.py`, `pg_harness.py`, `verify_stage0.py`, `test_benchmark_stage0.py`, `tooling/tscheck/package.json`, `reference_ts/server.ts`, `skylang_ref`, and `README.md` items in Section 4.
2. Add the Phase 1 -> Phase 2 live DB evolution test and expanded negative sanity matrix.

### Owner Decisions Required Before Stage 1 Execution

Resolve these three design choices before running any paid LLM trials:

1. **Loom Expressiveness vs. Pre-Registration:** Either (a) extend Loom before Stage 1 (e.g., per-contract `ensures` or action-scoped `policy` for SoD, roles, conservation, and `Frozen` guards) so `skylang check` catches the headline LedgerGuard invariants, OR (b) keep Loom `v1.3.0` as-is and explicitly pre-register in `README.md` which invariants SkyLang verifies statically vs. which are out of fragment.
2. **Boilerplate Control Arm:** Decide whether to add a minimal shared HTTP/JWT/PG/idempotency starter scaffold for TS/Python/Rust (or run both from-scratch and scaffolded arms) and split reporting into `infra_runtime_escape` vs `domain_invariant_escape`.
3. **Forge `.z` Requirement:** Confirm removing the artificial `PolicyMath.z` subtraction kernel from `skylang_ref` (and dropping the `PolicyMath.wasm` assertion from `test_benchmark_stage0.py`), or introducing a non-trivial numeric compute rule in `SPEC.md` that justifies Forge.

### Verification Commands (Must All Pass After PR 1 + PR 2)

```bash
# 1. Core & Stage 0 pytest suite (warnings as errors)
pytest tests/test_benchmark_stage0.py -W error

# 2. Full Stage 0 live PG16 verification (positive + expanded negative matrix + Phase 1->2 upgrade)
python benchmarks/agent_invariants/verify_stage0.py

# 3. Strict TypeScript typechecking on reference_ts + SkyLang build output
npx --prefix tooling/tscheck tsc --noEmit --strict --esModuleInterop --module commonjs --target ES2022 --moduleResolution node benchmarks/agent_invariants/ground_truth/reference_ts/server.ts

# 4. Native Rust E3 certificate verification
./rust/target/release/skylang-verify <dist>/proof_cert.json
```
