# Stage 0 Adversarial Audit Round 3: Construct-Then-Mutate Soundness & Final Gate (`b9ba867` / `ac173ba`)

- Date: 2026-12-12
- Audited branches / commits:
  - PR #22 (`fix/core-emitter-and-loom-v14` @ `b9ba867`, commits `9b14d72`, `a270ab3`, `b9ba867`, GitHub Actions run `49061299548`)
  - PR #23 (`feat/bench-stage0-ground-truth` @ `ac173ba`, commits `3070030`, `deaf71e`, `1f9370c`, `ac173ba`, GitHub Actions run `49062071651`)
- Verdict:
  - PR #23 (`feat/bench-stage0-ground-truth`): all R2 benchmark, quarantine, starter, and Stage 0 verification items passed locally and on Linux CI (one minor CI branch-filter cleanup remains after PR #22 merges).
  - PR #22 (`fix/core-emitter-and-loom-v14`): NO-GO for merge until the two soundness bugs introduced or exposed by `b9ba867`'s construct-then-mutate support (one P0 policy bypass across all four engines, one P1 compiler-vs-E3 self-rejection on `transitions`) and one P2 CI skip gap are resolved.

### Verified R2 Remediations (Do Not Regress)

| Area | Empirical Verification |
|---|---|
| P0-1 `./migrate` lazy load (`src/skylang/build.py:678-683`) | All 9 previously broken CI test files passed locally (`32 passed, 3 skipped`) and on Linux CI (`49061299548`). |
| P0-2 Cross-platform binaries & CI registration | PR #22 (`49061299548`) and PR #23 (`49062071651`) passed all 4 Linux CI jobs, including `29 passed` in `tests/test_benchmark_stage0.py -W error` on PostgreSQL 16. |
| P0-3 IR `v1.5`, E3 Amendment 4 & budgets | Zero leftover `contract_ir.v1.4` references in code/tests; pinned Git blob hashes in `docs/MOUTH_E_Z3_TCB.md:70-71` match HEAD; budgets pass (`python checker 883/900`, `rust checker 1583/1600`, `support 561/600`, `python prover 947/1000`, `rust prover 974/1500`). |
| P1-1 Fresh binaries & clean tree after pytest | `skylang-verify.exe`, `skylang-native.exe`, and `skylang_wasm.wasm` match HEAD sources; `cargo test --workspace` (`41 passed`), `--all-targets`, and `wasm32-unknown-unknown` pass; `git status --short` stayed empty with no `starters/rust/target/` or `Cargo.lock` after `test_benchmark_stage0.py`. |
| P1-2 / P1-3 Branch-guarded `on update` policies | All 5 edge-case probes (`double_if_second_unguarded`, `nested_if_guarded`, `mutate_before_branch_require`, `branch_guarded_field_update_policy`, `branch_unguarded_field_update_policy`) agreed across Z3, Python E3, and Rust E3. |
| P1-4 `old(row.initiator_id)` SoD | Removing `immutable_hold` and spoofing `h.initiator_id` before `h.status = Settled` in `ApproveHold` halts (`halted=True`). |
| P1-5 `skylang-wasm` scoped invariants & policies | New unit tests pass (`9 passed` in `skylang-wasm`, `5 passed` in `test_v12_wasm_browser_compiler.py` + `test_v12_academy_curriculum.py`). |
| P1-6 / P2-2 Starter fail-closed & Python pool | Live PG16 tests confirmed all 3 starters fail closed on missing `migrations/`; Python `ThreadedConnectionPool(1, 16)` + `with_idempotent_tx` replay, `409` mismatch, and `4xx` rollback retry passed live; `tests/test_benchmark_stage0.py -W error` passed `29/29` locally on Windows PG16 including `starter_rust_boot`. |
| Section 0 quarantine & P2-1/P2-3/P2-4 docs | Round 1 audit moved to `docs/audits/STAGE0_ADVERSARIAL_AUDIT_R1.md` with `SUPERSEDED` banner; `benchmarks/agent_invariants/README.md` discloses `FeeEngine` bounds, `z3_oracle` counts (`65/126`, `96/192`), Phase 1->2 row compatibility, and allowlist/quarantine rules; `SPEC.md`, `reference_ts`, and `oracle/suite.py` align on ignoring unknown JSON fields. |

---

## 1. P0 Security/Soundness Bypass: Construct-Then-Mutate Bypasses ALL Unscoped & `on create` Entity Policies Across All 4 Engines

### Root Cause

Prior to `b9ba867`, `src/skylang/loom/emitters/typescript.py:859` disallowed mutating newly constructed bindings (`mutation target ... has no preceding lookup`). In `b9ba867`, post-construct field assignments were enabled (`typescript.py:861`: `elif binding.name not in constructs:`) and `on update` field policies were switched to `updated_fields`, but all four verification/execution engines still check `action in (None, "create")` entity policies strictly at `ConstructStatement` using pre-mutation values instead of at end-of-contract after post-construct mutations:

- Z3 verifier: `src/skylang/loom/verify/smt.py:1227-1269` evaluates `action in (None, "create")` only on initial `encoded` inside `ConstructStatement`; the end-of-contract policy loops (`smt.py:1519-1611`) iterate only `read_lookups` and `changed` (`binding_name in pre_fields`), skipping `constructed` bindings.
- Python E3 checker & prover: `src/skylang/kernel_e3/certificate.py:498-499, 754-766` checks `ev == "construct"` immediately; end-of-path loop (`L762-765`) iterates `q.lookups` only. Same in `src/skylang/kernel_e3/constructive.py:694-695, 761-771`.
- Rust E3 checker & prover: `rust/crates/skylang-e3/src/certificate.rs:1194-1198` checks `q.lookups` only at end-of-path. Same in `rust/crates/skylang-core/src/constructive.rs:309, 516-530`.
- Browser Wasm runtime: `rust/crates/skylang-wasm/src/runtime.rs:1244-1250` checks `Stmt::Construct` before subsequent field mutations; `commit_checks` (`runtime.rs:1464-1482`) checks `self.lookups` only.

Note why `on create` entity invariants and `on create` relations were not vulnerable to this bypass: `smt.py:1682` and `smt.py:1802` already evaluate invariants and relations at end-of-contract over `changed | constructed`.

### Empirical Reproductions (Live Across All 4 Engines)

1. Minimal `EvilTenant` contract:
   ```text
   system EvilTenant:
     principal Operator:
       id: UUID
       org_id: UUID
     entity Vault:
       id: UUID
       org_id: UUID
       creator_id: UUID
       invariant nonneg: id == id
     store Db: Relational<Vault>
     policy vault_tenant on Vault: row.org_id == actor.org_id
     policy creator_is_actor on create Vault: row.creator_id == actor.id
     contract SpoofCreate(actor: Operator, vid: UUID, victim_org: UUID, victim_user: UUID):
       guarantee: Atomic
       v = Vault(id: vid, org_id: actor.org_id, creator_id: actor.id)
       v.org_id = victim_org
       v.creator_id = victim_user
       Db.save(v)
   ```
   Observed output on committed HEAD (`b9ba867` / `ac173ba`):
   - `compile_source`: `halted=False`, `verify.passed=True`
   - Python `verify_proof_certificate`: `ok=True`
   - Rust `skylang-verify`: `{"checked_count":3,"ok":true,"oracle_count":1,"reason":"ok"}`
   - `build_project` (`routers.ts`): emits `v.org_id = victim_org; v.creator_id = victim_user; await trx("vaults").insert(v)`
   - `academy/public/skylang_wasm.wasm`: `ok: true`, commits `{"creator_id":"u-victim","id":"v-1","org_id":"org-victim"}`

2. Direct LedgerGuard (`benchmarks/agent_invariants/ground_truth/skylang_ref/phase2/main.lx`):
   - Inserting `acct.org_id = account_id` before `Db.save(acct)` in `CreateAccount` compiles with `halted=False` (bypasses `policy account_tenant`).
   - Inserting `h.initiator_id = account_id` before `Db.save(h)` in `SubmitTransfer` compiles with `halted=False` (bypasses `policy hold_creator_is_actor` and breaks SoD).

### Required 6-Layer Fix (Stay Within the 17 LOC E3 Checker Headroom)

Keep `SCHEMA = "skylang.contract_ir.v1.5"` (wire schema format is unchanged; only checker/prover/verifier policy semantics change).

1. `src/skylang/loom/verify/smt.py`:
   - Track `construct_guards: Dict[str, List[Any]] = {}` alongside `write_guards`.
   - When handling `ConstructStatement` (`L1226`), record `construct_guards.setdefault(operation.binding, []).append(guard if guard is not None else z3.BoolVal(True))` and remove the construction-site policy evaluation at `L1227-1269`.
   - At end-of-contract (`L1519+`), for each `binding_name in sorted(constructed)`, evaluate every policy in `policies_by_entity.get(entity_name, [])` with `getattr(pol, "action", None) in (None, "create")` against final post-mutation `fields[binding_name]` under `scope = list(premises) + [z3.Or(*construct_guards[binding_name])]`. (Note: a constructed binding is only ever a constructed row or an `on create` entity; handle both entity-level `pol.field_name is None` and field-level policies if `act in (None, "create")`.)
2. `src/skylang/kernel_e3/certificate.py` (`883/900`):
   - Remove `ev == "construct"` policy firing (`L498-499`, `L755`).
   - At end-of-path (`L762-765`), iterate `b, en in sorted(q.ents.items())` where `en == pol[1]`:
     - If `b not in q.lookups` (constructed binding): require `act in (None, "create")` (applies regardless of `pol[2]`).
     - If `b in q.lookups` (looked-up binding): require `pol[2] is None and (act in (None, "read") or (act == "update" and b in q.written))`.
3. `rust/crates/skylang-e3/src/certificate.rs` (`1583/1600`):
   - Remove `SecEv::Construct` policy firing and mirror Step 2 identically at `L1194-1198` over `&q.ents`, checking `act` against `!q.lookups.contains_key(b)` vs `q.lookups.contains_key(b)` inside the existing `1600` LOC budget.
4. `src/skylang/kernel_e3/constructive.py` (`L694-695`, `L761-771`) & `rust/crates/skylang-core/src/constructive.rs` (`L309`, `L516-530`):
   - Remove the immediate `Construct` policy check in both provers and evaluate constructed bindings (`b not in p.lookups` / `!p.lookups.contains_key(b)`) at `end_paths` over `p.bindings` so provers match checkers symmetrically.
5. `rust/crates/skylang-wasm/src/runtime.rs` (`L1244-1250`, `L1464-1482`):
   - Remove the `Stmt::Construct` policy check and check constructed bindings (`!self.lookups.contains_key(&bname)`) against final post-mutation `row` in `commit_checks` for policies with `p.action.is_none() || p.action.as_deref() == Some("create")`.
   - Rebuild `academy/public/skylang_wasm.wasm`.
6. Docs:
   - Update `docs/E3_CONTRACT_IR_V1.md:108` to reflect that `ir_policy` evaluates constructed bindings at end-of-path after all post-construct writes.
   - Update the two pinned Git blob hashes in `docs/MOUTH_E_Z3_TCB.md:70-71` to match `git hash-object src/skylang/kernel_e3/certificate.py` and `git hash-object rust/crates/skylang-e3/src/certificate.rs`.

---

## 2. P1 Compiler vs. E3 Self-Rejection: Construct-Then-Mutate on a `transitions` Field (Probe S1d)

### Reproducer & Root Cause

Constructing a row and then mutating its `transitions`-constrained status field:
```text
system TrCreate:
  entity Item:
    id: UUID
    status: Enum(Draft, Approved, Settled)
    invariant ok: status == Draft || status == Approved || status == Settled
    transitions status:
      Draft -> Approved
      Approved -> Settled
  store Db: Relational<Item>
  contract C(iid: UUID):
    guarantee: Atomic
    it = Item(id: iid, status: Draft)
    it.status = Settled
    Db.save(it)
```
Observed output on `b9ba867`:
- `smt.py:1738-1740` skips `if binding not in pre_fields: continue`, so `compile_source` returns `halted=False` (`verify.passed=True`) with no `transitions.status` obligation.
- Meanwhile `certificate.py:195-197` and `certificate.rs:332-336` still derive `transitions.<fld>` from `mutated` rather than `updated_fields`, so both checkers reject the compiler's own valid certificate:
  - `py_v`: `ok=False, reason='certificate omits obligation C/Item/transitions.status required by the contract IR'`
  - `rs_v`: `{"checked_count":0,"ok":false,"oracle_count":0,"reason":"certificate omits obligation C/Item/transitions.status required by the contract IR"}`

### Required Fix

- `src/skylang/kernel_e3/certificate.py:195`: derive `transitions.<fld>` from `updated_fields` instead of `mutated`, and at `L729` (`check_ir_sec` `!is_policy` hook) guard with `and path.split(".", 1)[0] in q.lookups`.
- `rust/crates/skylang-e3/src/certificate.rs:332`: derive `transitions.<fld>` from `&w.updated_fields` instead of `&w.mutated`, and in `SecEv::Pre` (`!is_policy` / `Trans` hook) guard with `q.lookups.contains_key(root)`.
- `src/skylang/kernel_e3/constructive.py:602` & `rust/crates/skylang-core/src/constructive.rs:117`: guard `trans_state` updates with `binding in env.lookups` / `env.lookups.contains_key(&b_ent.0)`. (Verify `skylang-wasm/src/runtime.rs` transition check also applies only to looked-up rows / pre-state rows, consistent with Z3 and IR.)
- Update `docs/E3_CONTRACT_IR_V1.md:107` and pinned blob hashes in `docs/MOUTH_E_Z3_TCB.md:70-71`.

---

## 3. P2 Minor CI Hygiene Gaps

1. PR #22: `tests/test_emitter_security_and_idempotency.py::test_postgres_duplicate_pk_returns_409_and_startup_migrates` (`L315-321`) currently only runs in the non-Postgres CI job (`.github/workflows/ci.yml:197`), where it was `SKIPPED` in PR #22 run `150913280438`. Update that test to support `LX_DATABASE_URL` when local `initdb` is unavailable (or install `postgresql-client-16` / use the service DB like the Stage 0 test), and add `tests/test_emitter_security_and_idempotency.py` to `postgres-integration` in `.github/workflows/ci.yml`.
2. PR #23: `.github/workflows/ci.yml:7` lists `fix/core-emitter-and-loom-v14` under `pull_request.branches`; clean this back to `[ main ]` once PR #22 merges and PR #23 rebases onto `main`.

---

## 4. Required Regression Tests & Mandatory Verification Gate

### New Regression Tests to Add

1. In `tests/test_loom_v14_invariants.py` (PR #22):
   - `test_construct_then_mutate_cannot_bypass_entity_or_create_policies(tmp_path)`:
     - Assert `EvilTenant` (`v = Vault(...); v.org_id = victim_org; v.creator_id = victim_user`) halts in `compile_source` (`halted=True`).
     - Assert valid construct-then-mutate (`it = Item(status: Draft); it.status = Live; Db.save(it)` under `policy only_live on create Item: row.status == Live`) passes Z3 and cross-verifies in Python E3 and Rust `skylang-verify`.
   - `test_construct_then_mutate_transitions_cross_verifies(tmp_path)`:
     - Assert Probe S1d (`it = Item(status: Draft); it.status = Settled` under `transitions status`) passes Z3 and cross-verifies in Python E3 and Rust `skylang-verify`, while mutating a looked-up `Item` directly `Draft -> Settled` still halts.
2. In `rust/crates/skylang-wasm/src/runtime.rs` (PR #22 `#[cfg(test)]`):
   - Assert `EvilTenant` fails execution in the Wasm runtime with `error_kind == "policy"`.
3. In `tests/test_benchmark_stage0.py` (PR #23):
   - Add two domain bypass mutations to `DOMAIN_MUTATIONS` verifying that inserting `acct.org_id = account_id` before `Db.save(acct)` in `CreateAccount` and inserting `h.initiator_id = account_id` before `Db.save(h)` in `SubmitTransfer` both halt (`chk.halted == True`).

### Mandatory Verification Sequence

Execute in order after the final edits on PR #22, then rebase PR #23 onto updated PR #22:

1. Verify `git hash-object src/skylang/kernel_e3/certificate.py` and `git hash-object rust/crates/skylang-e3/src/certificate.rs` match `docs/MOUTH_E_Z3_TCB.md:70-71` (note: do not run `git commit` inside subagents blindly without re-checking hashes).
2. Rebuild Rust release binaries and browser Wasm:
   - `cargo build --release --workspace --manifest-path rust/Cargo.toml`
   - `cargo build --release --target wasm32-unknown-unknown --manifest-path rust/Cargo.toml -p skylang-wasm`
   - Update `academy/public/skylang_wasm.wasm` from the built wasm32 target and run `npm --prefix academy run typecheck && npm --prefix academy run build` (matching `.github/workflows/ci.yml:48-51`).
3. Run Rust tests & targets check:
   - `cargo test --manifest-path rust/Cargo.toml --workspace`
   - `cargo check --manifest-path rust/Cargo.toml --workspace --all-targets`
   - `cargo check --manifest-path rust/Cargo.toml -p skylang-wasm --target wasm32-unknown-unknown`
4. Run Python CI suites (`-W error`):
   - `pytest -W error tests/test_e3_v2_budgets.py tests/test_e3_contract_ir_parity.py tests/test_e3_v2_source_binding.py tests/test_v11_rust_e3_verifier.py tests/test_v13_frontend_parity.py tests/test_v13_proof_parity.py tests/test_v12_wasm_browser_compiler.py tests/test_v12_academy_curriculum.py tests/test_loom_v14_invariants.py tests/test_emitter_security_and_idempotency.py tests/test_mouth_e_z3_tcb_locked.py`
   - Rebase PR #23 (`feat/bench-stage0-ground-truth`) onto updated PR #22 (`fix/core-emitter-and-loom-v14`) and run `pytest -W error tests/test_benchmark_stage0.py`.
5. Confirm clean working tree (`git status --short` empty; no `starters/rust/target/` or `Cargo.lock`), push both draft PR branches, and verify all 4 GitHub Actions CI jobs pass on both PR #22 and PR #23 — explicitly confirming `test_postgres_duplicate_pk_returns_409_and_startup_migrates` reports `PASSED` (not `SKIPPED`) in `postgres-integration`.
