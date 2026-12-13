# Stage 0 Adversarial Audit Round 4: Post-Save & Multi-Save Consistency (`3c0a6bc` / `e859c39`)

- Date: 2026-12-12
- Audited branches / commits:
  - PR #22 (`fix/core-emitter-and-loom-v14` @ `3c0a6bc`, commits `9b14d72`, `a270ab3`, `b9ba867`, `3c0a6bc`, GitHub Actions run `49066601944`)
  - PR #23 (`feat/bench-stage0-ground-truth` @ `e859c39`, merge `bad5272`, head `e859c39`, GitHub Actions run `49067623434`)
- Verdict:
  - PR #23 (`feat/bench-stage0-ground-truth`): benchmark layer, LedgerGuard oracle, creation-policy mutations `25`/`26`, and starters are clean.
  - PR #22 (`fix/core-emitter-and-loom-v14`): NO-GO for merge until the write-after-save soundness bypass on looked-up rows (F1, P0), silent multi-arg `.save(a, b)` argument truncation in the Rust front end (F2, P1), and duplicate `.save(v)` / branch hygiene issues (F3, F4, P2) are resolved.

> **TCB Preservation Notice:** Do NOT modify `src/skylang/kernel_e3/certificate.py`, `rust/crates/skylang-e3/src/certificate.rs`, or `docs/MOUTH_E_Z3_TCB.md`. Contract IR (`skylang.contract_ir.v1.5`) omits `save` statements (`rust/crates/skylang-core/src/contract_ir.rs:85, 95`), so all Round 4 fixes leave both locked E3 v2 checkers (`1f14bdcdc733f17a8db4897472faa939c38cdc97` at `885/900` LOC; `b2347b3bdd4422047ce9dec27e3fd2a6bedfd991` at `1589/1600` LOC) completely untouched.

### Verified R3 Remediations (Do Not Regress)

| Area | Empirical Verification |
|---|---|
| CI on PR #22 (`3c0a6bc`, run `49066601944`) | 4/4 jobs green; `postgres-integration` ran `18 passed`, including `test_postgres_duplicate_pk_returns_409_and_startup_migrates PASSED` (no longer skipped). |
| CI on PR #23 (`e859c39`, run `49067623434`) | 4/4 jobs green; `postgres-integration` ran `18 passed` plus `tests/test_benchmark_stage0.py -W error` (`31 passed`, including `25_spoof_created_account_tenant` and `26_spoof_created_hold_initiator`). |
| E3 TCB blob-hash lock | `certificate.py` (`1f14bdcdc733f17a8db4897472faa939c38cdc97`) and `certificate.rs` (`b2347b3bdd4422047ce9dec27e3fd2a6bedfd991`) match `docs/MOUTH_E_Z3_TCB.md:70-71`. |
| E3 LOC budgets | Python checker `885/900`, Rust checker `1589/1600`, Rust support `561/600`, Python prover `948/1000`, Rust prover `992/1500`. |
| Local Rust workspace & wasm32 | `cargo test --manifest-path rust/Cargo.toml --workspace`: `42 passed` (24 core + 8 e3 + 10 wasm); `cargo check --manifest-path rust/Cargo.toml -p skylang-wasm --target wasm32-unknown-unknown` exited 0. |
| Local `-W error` pytest suites | `90 passed` (v1.4/E3/parity/emitter) + `28 passed` (semantic integrity/deep E3/SDK/auth) + `6 passed` (Wasm browser compiler + mutations `25`/`26`) = `124 passed`. |
| On-disk `academy/public/skylang_wasm.wasm` | Freshly rebuilt from `3c0a6bc`; rejects `EvilTenant` with `error_kind: "policy"`. |
| Edge policy probes | `old()` in `on create`, unscoped field policy with late `require`, and `on create` field policy all fail closed (`LXR004` / `sat` / `LXE301`) across Python, Rust native, and Wasm. |
| Benchmark leak hygiene | Zero audit docs under `benchmarks/agent_invariants/`, no stray `starters/rust/target/` or `Cargo.lock`, clean working tree. |

---

## 1. F1 (P0 Soundness Bypass): Post-Save Mutation on Looked-Up Bindings

### Root Cause

`3c0a6bc` only prohibited mutating newly **constructed** bindings after `Db.save(...)`:

- `src/skylang/loom/ir/transition.py:993-996`: `if binding in constructed and binding in saved:`
- `rust/crates/skylang-core/src/constructive.rs:109-111` and `rust/crates/skylang-core/src/constructive/domain.rs:177-178, 371-372`: tracks only `saved_creates` / `write_after_create_save`
- `rust/crates/skylang-wasm/src/runtime.rs:1306-1311`: `if self.saved.contains(bname) && !self.lookups.contains_key(bname)`

Because Z3, E3, and Wasm `commit_checks` evaluate entity invariants, read/update policies, and `ensures` against end-of-contract field state while `Db.save(v)` persists `v` immediately at the save statement, mutating a **looked-up** binding after `Db.save(v)` decouples verified state from persisted and emitted state.

### Live Reproductions

1. **`GhostSave.EvilUpdate` (Wasm runtime & `skylang-native` soundness bypass):**
   ```text
   system GhostSave:
     principal Operator:
       id: UUID
       org_id: UUID
     entity Vault:
       id: UUID
       org_id: UUID
       balance: Int
       invariant non_neg: balance >= 0
     store Db: Relational<Vault>
     policy vault_tenant on Vault: row.org_id == actor.org_id
     contract EvilUpdate(actor: Operator, vid: UUID, victim_org: UUID):
       guarantee: Atomic
       v = Db.get(Vault, vid) else "NF"
       require v.org_id == actor.org_id else "DENY"
       v.balance = 0 - 999
       v.org_id = victim_org
       Db.save(v)
       v.balance = 0
       v.org_id = actor.org_id
   ```
   Observed output on `3c0a6bc`:
   - `academy/public/skylang_wasm.wasm` (`allow_unverified: false`): returned `ok: True, verified: True`, committing `{'Vault': [{'balance': -999, 'id': 'v1', 'org_id': 'org-victim'}]}` (violates both `invariant non_neg` and `policy vault_tenant`).
   - `rust/target/release/skylang-native.exe check`: exited `0` with `halted: false`.
   - Python `compile_source`: `verify.passed = True` (before the TS emitter halted at `stage: emit` with `LXE001: unsaved mutations for bindings: v`).

2. **`GhostEmit.EvilEmit` (bypasses TS emitter and emits unverified state to `lx_outbox`):**
   ```text
   system GhostEmit:
     entity Vault:
       id: UUID
       balance: Int
       invariant non_neg: balance >= 0
     store Db: Relational<Vault>
     stream Audit: EventQueue<Vault>
     contract EvilEmit(vid: UUID, req_id: UUID):
       guarantee: Atomic, ExactlyOnce
       idempotency: req_id
       v = Db.get(Vault, vid) else "NF"
       v.balance = 0 - 999
       Db.save(v)
       Audit.emit(v)
       v.balance = 0
       Db.save(v)
   ```
   Observed output on `3c0a6bc`:
   - Python `compile_source`: `halted: False, verify.passed: True`.
   - `build_project` (`routers.ts`): emits `trx("vaults").where({ id: vid }).update({ balance: v.balance })` with `-999`, immediately followed by `trx("lx_outbox").insert({ ..., payload: JSON.stringify({ ..., data: v }) })`, publishing the invariant-violating row before resetting `v.balance = 0` and issuing a second `update`.

A scan across every `.lx` file and test suite in the repository found **0** existing contracts that mutate any binding after saving it.

### Required Fix

Forbid mutating any saved binding (constructed or looked-up) after `Db.save(...)`:

1. `src/skylang/loom/ir/transition.py:993-996`: change `if binding in constructed and binding in saved:` to `if binding in saved:` and update the `TransitionLoweringError` message accordingly (e.g., `cannot mutate binding {binding} after save`).
2. `rust/crates/skylang-core/src/constructive.rs` & `rust/crates/skylang-core/src/constructive/domain.rs:177-178, 371-372`: track `saved` for all saved bindings (not only `saved_creates`) and emit `LXE303` (`write_after_save`) if any saved binding is mutated afterward.
3. `rust/crates/skylang-wasm/src/runtime.rs:1306-1311`: change `if self.saved.contains(bname) && !self.lookups.contains_key(bname)` to `if self.saved.contains(bname)` and return `RtErr::new("unsupported", ...)`.
4. `docs/E3_CONTRACT_IR_V1.md:110` & `CHANGELOG.md`: update the rule text to state that rows (constructed or looked-up) must be finalized before saving them.

---

## 2. F2 (P1 Silent Data Loss & Bypass): Rust Parser Drops Arguments 2..N of `Db.save(a, b)`

### Root Cause

`rust/crates/skylang-core/src/ast.rs:240-243` models `Stmt::Save` with a single `binding: Option<String>`, and `rust/crates/skylang-core/src/parser.rs:1571-1580` reads only `args.first()`, silently discarding arguments `2..N`.

Multi-argument `.save(a, b)` is valid Loom syntax used in five repository examples (`examples/ecommerce/ECommerceStore.lx:56`, `examples/golden_medusa/golden.lx:135`, `examples/laser_forge/FulfillmentCore.lx:77`, `examples/proof_potent_v1/ProofPotentV1.lx:42`, `examples/web_surface_mvp/WebSurfaceMvp.lx:62`) and `tests/test_semantic_integrity.py:302`.

### Live Reproductions

1. **Silent row drop in Wasm runtime:** Running a valid, E3-certified contract ending in `Db.save(acct, h)` against `academy/public/skylang_wasm.wasm` returned `ok: True`, debited `Account` from `100` to `75`, and silently dropped `Hold` (`Hold: []`).
2. **Write-after-save bypass on 2nd argument:** On `Db.save(acct, h); h.org_id = actor.org_id`:
   - Python halted at `parse_or_lower` with `LXS001: cannot mutate constructed binding h after save`.
   - `rust/target/release/skylang-native.exe check` exited `0` (`halted: false`), bypassing `LXE303`.
   - `academy/public/skylang_wasm.wasm` returned `ok: True, Hold: []`, bypassing `runtime.rs:1306`.

### Required Fix

1. `rust/crates/skylang-core/src/ast.rs:240-243`: change `Stmt::Save { binding: Option<String>, span: Span }` to `Stmt::Save { bindings: Vec<String>, span: Span }`.
2. `rust/crates/skylang-core/src/parser.rs:1571-1580`: collect every argument into `bindings: Vec<String>` if all arguments are `Expr::Name(n)`. If any argument is not an `Expr::Name` (do not silently drop it), fall through to `Stmt::Other` so verification fails closed.
3. `rust/crates/skylang-core/src/constructive.rs:350-357`: when `bindings.is_empty()` mark all `env.bindings.keys()` as saved; otherwise mark every `b` in `bindings`.
4. `rust/crates/skylang-wasm/src/runtime.rs:1264-1279`: when `bindings.is_empty()` persist `self.dirty`; otherwise persist every `b` in `bindings`.
5. Note that `rust/crates/skylang-core/src/contract_ir.rs:85, 95`, `rust/crates/skylang-core/src/lib.rs:315`, and `rust/crates/skylang-wasm/src/emit_preview.rs:142` already match `Stmt::Save { .. }` and need no structural changes (or at most field-name agnostic `..`).

---

## 3. F3 (P2 Lowering Hygiene): Duplicate `Db.save(v)` Emits Duplicate `.insert()` Calls

### Live Reproduction

On `v = Vault(id: vid, balance: 10); Db.save(v); Db.save(v)`: Python `compile_source` returns `halted: False, verify.passed: True`, both E3 checkers return `ok: True`, and `build_project` emits two `trx("vaults").insert(v).returning("*")` calls in `routers.ts` (guaranteed PostgreSQL `23505` runtime failure).

### Required Fix

Reject saving an already-saved binding across all three front-end / runtime engines:

- `src/skylang/loom/ir/transition.py:1223-1235`: if `binding in saved`, raise `TransitionLoweringError(f"{contract.name}: duplicate save of binding {binding}")`.
- `rust/crates/skylang-core/src/constructive.rs:350-357`: if any saved target is already in `env.saved`, record a post-save/duplicate-save diagnostic (`LXE303`).
- `rust/crates/skylang-wasm/src/runtime.rs:1443-1459`: in `persist_binding`, if `self.saved.contains(bname)`, return `RtErr::new("unsupported", format!("duplicate save of binding {bname}"))`.

---

## 4. F4 (P2 Git & Branch Hygiene)

1. Delete the stray local branch `fix/bench-stage0-r3-rebased` (`93760e0`), whose tree is identical to `feat/bench-stage0-ground-truth` (`e859c39`).
2. Rebase `feat/bench-stage0-ground-truth` cleanly onto the updated `fix/core-emitter-and-loom-v14` (avoiding extra merge commits like `bad5272`), and keep the reminder at `.github/workflows/ci.yml:8` to drop `fix/core-emitter-and-loom-v14` once PR #22 merges into `main`.

---

## 5. Required Regression Tests & Mandatory Verification Gate

### New Regression Tests to Add (PR #22)

1. `tests/test_loom_v14_invariants.py`:
   - Looked-up row mutation after `Db.save(v)` (`GhostSave.EvilUpdate`) halts in Python (`LXS001`) AND `skylang-native` (`LXE303`).
   - `Audit.emit(v)` between two `Db.save(v)` calls (`GhostEmit.EvilEmit`) halts in Python (`LXS001`).
   - Multi-arg `Db.save(acct, h); h.org_id = actor.org_id` halts in BOTH Python (`LXS001`) and `skylang-native` (`LXE303`).
   - Duplicate `Db.save(v)` halts in BOTH Python (`LXS001`) and `skylang-native` (`LXE303`).
2. `rust/crates/skylang-core/src/lib.rs`:
   - Parser + constructive E3 tests verifying multi-arg `Db.save(a, b)` retains all bindings, post-save mutation on looked-up or 2nd saved bindings emits `LXE303`, and duplicate save emits `LXE303`.
3. `rust/crates/skylang-wasm/src/runtime.rs`:
   - Valid multi-arg `Db.save(acct, h)` persists both `Account` and `Hold` rows (`ok == true`).
   - `GhostSave.EvilUpdate` (post-save mutation on looked-up row) is rejected (`error_kind == "unsupported"`) and leaves `state` untouched.
   - Post-save mutation on the 2nd arg of `Db.save(acct, h)` is rejected (`error_kind == "unsupported"`).
   - Duplicate `Db.save(v)` is rejected (`error_kind == "unsupported"`).

### Mandatory Verification Sequence

Execute in order after the final edits on PR #22, then rebase PR #23 onto updated PR #22:

1. Confirm the locked E3 v2 TCB files are untouched:
   `git diff -- src/skylang/kernel_e3/certificate.py rust/crates/skylang-e3/src/certificate.rs docs/MOUTH_E_Z3_TCB.md` (must output nothing).
2. Rebuild release binaries and browser Wasm:
   - `cargo build --release --workspace --manifest-path rust/Cargo.toml`
   - `cargo build --release --target wasm32-unknown-unknown --manifest-path rust/Cargo.toml -p skylang-wasm`
   - Copy `rust/target/wasm32-unknown-unknown/release/skylang_wasm.wasm` to `academy/public/skylang_wasm.wasm`
   - `npm --prefix academy run typecheck` and `npm --prefix academy run build`
3. Run Rust workspace & wasm32 checks:
   - `cargo test --manifest-path rust/Cargo.toml --workspace`
   - `cargo check --manifest-path rust/Cargo.toml --workspace --all-targets`
   - `cargo check --manifest-path rust/Cargo.toml -p skylang-wasm --target wasm32-unknown-unknown`
4. Run Python CI suites on PR #22 (`-W error`):
   - `pytest -W error tests/test_loom_v14_invariants.py tests/test_emitter_security_and_idempotency.py tests/test_semantic_integrity.py tests/test_e3_v2_budgets.py tests/test_e3_contract_ir_parity.py tests/test_e3_v2_source_binding.py tests/test_v11_rust_e3_verifier.py tests/test_v13_frontend_parity.py tests/test_v13_proof_parity.py tests/test_v12_wasm_browser_compiler.py tests/test_v12_academy_curriculum.py tests/test_mouth_e_z3_tcb_locked.py`
   - `pytest tests/test_v11_rust_native_core.py` (without `-W error` due to pre-existing LSP stdio `ResourceWarning`).
5. Clean up local branches & update PR #23:
   - Delete stray local branch `fix/bench-stage0-r3-rebased`.
   - Rebase `feat/bench-stage0-ground-truth` cleanly onto updated `fix/core-emitter-and-loom-v14` (keeping `docs/audits/STAGE0_ADVERSARIAL_AUDIT_R4.md` on PR #23 alongside R1-R3).
   - Run `pytest -W error tests/test_benchmark_stage0.py`.
   - Verify clean working tree (`git status --short` empty; no `starters/rust/target/` or `Cargo.lock`), push both PR branches, and confirm all 4 GitHub Actions CI jobs pass on both PR #22 and PR #23.
