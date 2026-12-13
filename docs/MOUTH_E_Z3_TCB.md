# Mouth E — Z3 TCB lock (**E3**)

**Status:** **LOCKED E3** (v1 2026-08-15; **re-locked as E3 v2** 2026-12-12 after Charter items A, B, C2, and source binding passed the exit gate under the 2026-12-05 charter below)  
**Product TCB (user-locked):** Loom → Forge → Clay → machine. LXB and Z3 are **host scaffolds**. Truth is **by construction**, not by solver.

**Exit:** the product compile/run path does not import `z3-solver` or CPython. Generated machine code does not call a solver. Reimplementing Z3 in Y remains **out of scope**.

| Id | Choice | Status |
|---|---|---|
| **E1** | Certificates | Rejected for the product path (optional later craftsman tooling) |
| **E2** | Foreign solver binary | Rejected for the product TCB |
| **E3** | True by construction | **Locked.** Novice/default LX is safe by construction. Host Z3 may remain an **optional oracle** (`pip` SDK), not a TCB row. |

Host `src/language_x/verify/` still `import z3` — that is the scaffold, not the product claim. Witness: `tests/test_mouth_e_z3_tcb_locked.py`.

## v2 charter (approved 2026-12-05)

The E3 checker is reopened **once**, for a bounded pass. Everything outside this list stays as locked above.

**Principle.** Keep proof *search* (the prover: `kernel_e3/constructive.py`, `skylang-core/src/constructive.rs`) separate from proof *checking* (the checker: `kernel_e3/certificate.py`, `skylang-e3`). Only the checker is trusted: a prover bug can only fail to find a proof or emit a certificate the checker rejects. Budgets are therefore hard on the checker and soft on the prover.

**In scope (exactly three items, plus one cross-cutting change):**

- **A. State machines** checked against the contract AST: every assignment to a `transitions` field is checked as `(pre-states, target)` against the allowed edges, where the pre-states start as all states and are narrowed only by dominating guards. The checker no longer trusts a producer-supplied list of checked edges.
- **B. Access policies** over finite enums and ID equality: a u64 bitmask domain for enums (at most 64 variants) and equality/disequality over access paths (`actor.orgId`, `row.orgId`). Union-find stays in the prover; witnesses carry explicit equality chains or representative maps, and the checker only validates direct transitive steps. Relational dereferencing or quantifiers (`actor.id in row.team.members`) fail closed to the full compiler.
- **C2. Non-vacuity** of relations and invariants by a concrete witness: a small set of sample rows that a ground expression evaluator checks. No deduction.
- **Source binding (all proof kinds).** Certificates are bound to the source they prove, so the checker validates obligations derived from the contract rather than only the certificate's internal consistency. Mechanism (amendment 1, approved 2026-12-05): certificates carry the canonical contract IR ([`E3_CONTRACT_IR_V1.md`](E3_CONTRACT_IR_V1.md)); the checker derives the obligation set from it and requires a matching witness for each. The parsers stay untrusted; the Python and Rust front ends must emit byte-identical IR (`tests/test_e3_contract_ir_parity.py`). Amendment 2 (approved 2026-12-10) raises the checker caps from 600 / 1,000 to 900 / 1,600 so overflow/interval binding and items A/B/C2 land without code-golfing (`certificate.rs` reached 997/1,000 at `ir_farkas`).

**Progress.** Contract IR v1 (PR #64). Obligation-set binding: both checkers derive required and certifiable obligations from the IR, certificates are `skylang.proof_cert.v2`, and Python and Rust certificates cross-verify on the example corpus (`tests/test_e3_v2_source_binding.py`). Farkas binding (contract IR v1.1): `ir_farkas` witnesses carry only multipliers over rows both checkers derive from the IR, and callee contracts used by a proof are recorded in `assumes`. Overflow binding (contract IR v1.2, Amendment 2): `(contract, "arithmetic", "overflow")` is derived and checked via `ir_farkas` using numeric-tower typing over the IR (unbound witnesses refused on overflow). `polyglot_control_plane` rises from 2/25 to **8/25** source-bound (2 invariants + 6 `SettleClearing` overflows; 17 remain outside the IR), and `laser_forge/worlddiff` binds **4/4** (`oracle_count == 0`, strict-verified in both Python and Rust).

**Amendment 3 (approved 2026-12-10):** Legacy Z3-produced witness content-binding (`interval_eval`, `inductive_loop`, `congruence_case`) is parked; those obligations remain host-Z3-proved (`proved_by_z3_oracle`) on the CLI compiler. The reopened v2 pass shifts immediately to **A (`transitions` state machines via `ir_transitions`) + B (`policy` access policies via `ir_policy`) + `refine` / `elif` / `Currency` minor-unit decimals** (`skylang.contract_ir.v1.3`) so real-world Loom specs verify natively in `skylang-wasm` (`https://learn.skylang.dev`) and `skylang lsp --native`.

**Charter completion & E3 v2 re-lock (`ir_non_vacuity`, `skylang.contract_ir.v1.4`, 2026-12-12):** Item **C2** landed cleanly within both hard checker budgets (`certificate.py` at 873/900 code lines, `certificate.rs` at 1,556/1,600 code lines; support crates frozen at 561/600; provers at 910/1,000 and 924/1,500). Both checkers derive `(system, entity, "non_vacuity.entity")` and `(system, entity, "non_vacuity.relation.<name>")` from `v1.4` IR and verify concrete ground-row witnesses; both provers match symmetrically across the full example corpus (`tests/test_v13_proof_parity.py`, 0 Rust-only / 0 Python-only proofs) and certificates cross-verify in both directions (`tests/test_e3_v2_source_binding.py`, `tests/test_v11_rust_e3_verifier.py`). All exit-gate conditions are met; the E3 checker is now **re-locked as E3 v2**.

**Permanently out of scope for the checker:** data migrations (D) and general quantified cross-entity preservation (C1); these stay with the full CLI compiler. Local C1 delta/frame patterns may be added only if they fit the budgets. Refused in the checker: congruence closure over uninterpreted functions, quantifier instantiation, big-integer rationals in new domains, string theories, and unbounded case splits (every split has a hard cap that fails closed).

**Budgets** (code lines: non-blank, non-comment, excluding `#[cfg(test)]` modules), enforced by `tests/test_e3_v2_budgets.py`:

| Component | Kind | Limit | At charter time |
|---|---|---|---|
| `src/skylang/kernel_e3/certificate.py` (checker) | hard | 900 (amendment 2; was 600 / 450) | 251 |
| `rust/crates/skylang-e3/src/certificate.rs` (checker) | hard | 1,600 (amendment 2; was 1,000) | 599 |
| `skylang-e3` `json.rs` + `rat.rs` + `sha256.rs` (checker support) | frozen, hard | 600 | 561 |
| `src/skylang/kernel_e3/constructive.py` (prover) | soft (warning) | 1,000 | 340 |
| `rust/crates/skylang-core/src/constructive.rs` (+ `constructive/{domain,predicates}.rs`, per-file cap) | soft (warning) | 1,500 | 888 |

The previous single cap (`kernel_e3/*.py` under 900 total lines, checker and prover combined) is retired. The kernel still must not import `z3`.

**Exit gate (re-lock as v2).** On the example corpus and the new A/B/C2 tests:

1. Symmetric parity on the constructive path: no Rust-only and no Python-only proofs (`tests/test_v13_proof_parity.py`).
2. Certificate cross-verification in both directions: Python-produced certificates pass `skylang-e3`, and Rust-produced certificates pass `certificate.py`.

When the gate passes, the checker is locked again (v2) and is not reopened for D or general C1.

See [`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md) (totality by construction) · [`PROGRESSIVE_TYPING_V0.1.md`](PROGRESSIVE_TYPING_V0.1.md) (novice auto-holds; craftsman leaves the construction) · [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md).

## Amendment 4: Loom v1.4 scoped semantics (R2 remediation, 2026-12-12)

Issue #21 tracks this bounded correction to the v2 lock. IR v1.5 replaces
an in-place v1.4 wire-format change. Invariant scopes, policy/relation actions,
and contract ensures are documented in `E3_CONTRACT_IR_V1.md`. Both trusted
checkers distinguish writes to newly constructed fields from updates through
lookup bindings. This changes obligation coverage only; it adds no proof theory
or budget. Update entity policies apply on writing paths. Two-state obligations
outside the constructive fragment remain explicitly `proved_by_z3_oracle`.

The amended E3 v2 checker lock (2026-12-12) pins these Git blob IDs:

- `src/skylang/kernel_e3/certificate.py`: `b4068a74bc00f7194079c4f76003cbc34a58401a`
- `rust/crates/skylang-e3/src/certificate.rs`: `790ba6b942f2936b64f9b6af4a76f72302ac00f2`

The rebuilt release verifier passed source-binding cross-verification and
the Loom v1.4 policy regressions. Checker budget and symmetric example proof
parity tests passed. The benchmark's separate R2 gate governs Stage 1.
