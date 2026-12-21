# SkyLang Development Log

Living summary of major eras and decisions. Newest entries at the top.
Detail on altitude: [`docs/TCB_AND_SELF_HOST_ALTITUDE.md`](docs/TCB_AND_SELF_HOST_ALTITUDE.md).
Rung table: [`docs/BOOTSTRAP_PROGRESS_M6.md`](docs/BOOTSTRAP_PROGRESS_M6.md).

---

## 2026-12-20 — SkyLang v1.4.0 release prep: 36-trial 4-arm benchmarks, dynamic getattr check, and manifest alignment

- **Benchmarks (`docs/BENCHMARKS.md`):** Published reproducible 36-trial, 2-domain empirical report comparing Python, TypeScript, Dafny 4.11 + Python, and SkyLang across `ClearLedger-Crucible` (12 frontier trials, finance) and `AllocVerify` (12 small-model + 12 frontier trials, GPU scheduling, `seed = 1881940275734`). SkyLang passed 6/6 frontier trials with 0 shipped bugs past green CI across all 9 trials; on `claude-sonnet-med` (`AllocVerify`), SkyLang ran in `84.30s` / `10,397` out tok / `$0.3477` (`+284` LOC), 1.94x faster than Python, 3.20x faster than TypeScript, and 4.41x faster than Dafny 4.11.
- **Runner & CI polish (#61):** Upgraded `_check_dafny_routes_bound` in `benchmarks/allocverify/run_allocverify.py` and `benchmarks/crucible/run_crucible.py` to soundly handle helper-forwarded dynamic `getattr(domain, fn_name)` and dict-lookup dispatch (clearing the `claude-sonnet-med / dafny` false negative); removed the obsolete pre-Wave-3 `LXP001` list-indexing hint in `src/skylang/loom/parser.py`, updated `tests/test_diagnostic_hints.py`, and wired it into `.github/workflows/ci.yml`.
- **v1.4.0 release package (`docs/V1_4_RELEASE_NOTES.md`):** Moved `[Unreleased]` into `[1.4.0] - 2026-12-20` in `CHANGELOG.md`, aligned all 9 release manifests + lockfiles + version tests at `1.4.0` (verified via `tooling/check_release_versions.py --tag v1.4.0`, zero edits inside `rust/crates/skylang-e3/*` or `certificate.py`), and reconciled `README.md`, `docs/INDEX.md`, `docs/ROADMAP.md`, and `AGENTS.md`.

## 2026-12-12 — SkyLang v1.3.0 baseline: Contract IR v1.3, browser Live Run & Forge/Clay, 22-lesson Academy, prover split

- **Slices 1A–1D (PRs #68–#71):** Contract IR v1.3 (`ir_transitions`, `ir_policy`, `refine`, `elif`, `Currency` minor-unit decimals) with symmetric Python/Rust E3 verification (`44` agreeing obligations, `0` Rust-only or Python-only proofs); deterministic browser Live Run Loom interpreter (`wasm_seed_state`, `wasm_execute`); browser-side Forge (`.z`) and Clay (`.ly`) verifier, lowering, and VM runtime; and SkyLang Academy v1.3 expanded to 22 guided lessons across 8 tracks (starting with Track 0 *Hello, SkyLang!*) plus 13 Sandbox templates (`6 Loom`, `4 Forge`, `3 Clay`), keyword hover, auto-indentation, and tracked `og-card.png` / `favicon.svg` assets.
- **v1.3.0 baseline & public launch:** Unified `pyproject.toml`, `skylang.__version__`, `skylang --version`, Studio `/api/health`, native LSP `serverInfo`, `rust/Cargo.toml`, `studio`, `academy`, and `editors/vscode` at `1.3.0`; split `rust/crates/skylang-core/src/constructive.rs` into `constructive.rs`, `constructive/domain.rs`, and `constructive/predicates.rs` to clear the E3 v2 per-file soft cap warning; reconciled `README.md`, `AGENTS.md`, `docs/ROADMAP.md`, `docs/INDEX.md`, added [`docs/V1_3_RELEASE_NOTES.md`](docs/V1_3_RELEASE_NOTES.md) and [`SECURITY.md`](SECURITY.md), and published the clean-history public `v1.3.0` repository at [`connerkup/skylang`](https://github.com/connerkup/skylang).

## 2026-12-10 — E3 v2: Arithmetic overflow proofs bound to the contract IR (IR v1.2, Amendment 2)

- Why: `(contract, "arithmetic", "overflow")` was bindable in the obligation set, so any `interval_bound` witness passed consistency checks while Z3-proved overflows stayed `z3_oracle`. Both checkers now derive the underflow/overflow cases directly from the IR and require `ir_farkas` witnesses for overflow.
- Contract IR v1.2 adds `let`'s optional type annotation, `lookup`'s key expression, and `return`'s expression so narrowing `let` bindings and arithmetic in keys/returns are visible to the checker; Python and Rust front ends remain byte-identical on all 20 examples.
- Both checkers (`certificate.py`, `certificate.rs`) type numeric sub-expressions and assignment/let/construct targets against the numeric tower (`Int`, `Quantity`, `Currency`, `Timestamp`, scale-neutral `0` widening), skip non-numeric types (`UUID`, `String`, `Bool`, `Enum`, `Ref`, `List`, `Map`, `Optional<None>`), and fail closed on unknown types or non-linear arithmetic (`*`, `/`, `refine`). Unbound witnesses (`interval_bound`, etc.) are refused on overflow obligations.
- Honest number change: `polyglot_control_plane` goes from 2/25 to **8/25** source-bound (2 `SettleClearing` invariants + 6 `SettleClearing` overflow conditions assuming `ClearingMath.settled_fee` and `RiskWorker.score_margin`; 17 remain outside the IR). `laser_forge/worlddiff/base.lx` (`AuthorizeCharge`) binds **4/4** (`oracle_count == 0`, strict-verified in both Python and Rust).
- Charter Amendment 2 ([`docs/MOUTH_E_Z3_TCB.md`](docs/MOUTH_E_Z3_TCB.md)): raised checker hard caps from 600 / 1,000 to **900 / 1,600** (`skylang-e3` support remains frozen at 600).
- **Next:** bind interval witness kinds (`interval_bound`, `difference_bound`, `interval_eval`), then v2 charter items A (state machines), B (access policies), and C2 (non-vacuity).

## 2026-12-08 — E3 v2: Farkas proofs bound to the contract IR

- Why: the browser and `skylang-verify` cannot run Z3, so they check what Z3 found. Until now a Farkas witness carried its own rows, so any infeasible system "proved" any bindable obligation. Z3 still finds the proof; the checker now builds the rows from the source.
- New witness kind `ir_farkas`: both checkers execute the contract IR along every path and derive the hypothesis and negated-goal rows; the witness carries only integer multipliers per case. `farkas_linear` is refused. Spec: [`docs/E3_CONTRACT_IR_V1.md`](docs/E3_CONTRACT_IR_V1.md#farkas-binding-ir_farkas).
- Contract IR v1.1 adds `functions` (forge/fabric `fn` signatures with `requires`/`ensures`); the Rust front end now parses them, and all 20 examples still emit byte-identical IR. A proof that uses a callee's `ensures` records it in `assumes`, and `--require-e3` refuses an assumption whose `forge.ensures` is not certified (decided 2026-12-08: explicit assumptions over silently trusting callee contracts).
- Honest number change: `polyglot_control_plane` goes from 8/25 to 2/25 source-bound. Its two invariants are bound (`nonneg_res` assumes `ClearingMath.settled_fee`); its six overflow conditions are Z3 oracle until overflow binding lands.
- Budgets: Python checker 318 -> 492 of 600; Rust checker 718 -> 1,000 of 1,000 (at the cap).
- **Next:** bind overflow side conditions (needs a typing rule for `let`), then the interval kinds.

## 2026-12-07 — E3 v2: checker derives the obligation set from the contract IR

- Certificates are `skylang.proof_cert.v2` and carry the source's contract IR (PR #64) under the root digest. Both checkers derive the required obligations (every invariant of every written entity) and the certifiable ones (open contracts only) from it ([`docs/E3_CONTRACT_IR_V1.md`](docs/E3_CONTRACT_IR_V1.md#certificates-skylangproof_certv2)).
- `skylang verify-cert --source` and `skylang-verify --ir` bind a certificate to a given source; Python and Rust certificates cross-verify on the example corpus (`tests/test_e3_v2_source_binding.py`).
- Honest number change: `polyglot_control_plane` goes from 25/25 certified to 8/25 source-bound. The other 17 (Forge functions, `forge_requires`, the `DrainReserve` loop) had witnesses nothing tied to the source and are now reported as Z3 oracle proofs, so `--require-e3` fails on it. `emit` statements, which the IR records as `["other"]`, are the largest cause of closed contracts across the examples.
- **Next:** bind witness contents to the IR kind by kind; consider an IR v1.1 that models `emit`.

## 2026-12-05 — SkyLang v1.1.0 and v1.2: zero-dependency Rust crates, browser Wasm compiler, Academy

- **v1.1-1 (PR #48, `7379ab7`):** `rust/crates/skylang-e3/` zero-dep E3 certificate verifier (`skylang-verify`, all 9 witness kinds) with differential parity against Python on `polyglot_control_plane` and tamper mutations.
- **v1.1-2 (PR #49, `2f077a8`):** `rust/crates/skylang-core/` Loom parser (declared subset), constructive E3 prover and JSON-RPC 2.0 LSP (`skylang-native`), wired into `skylang lsp --native` and `skylang.useNativeLsp`.
- **v1.1-3 (PR #50, `f7995fe`):** MIT `LICENSE`, `CONTRIBUTING.md`, VS Code extension build in CI, benchmarks; tagged `v1.1.0` ([`docs/V1_1_RELEASE_NOTES.md`](docs/V1_1_RELEASE_NOTES.md)).
- **v1.2-1 (PR #51, `686e869`):** `rust/crates/skylang-wasm/` browser compiler/verifier/hover + SQL/TypeScript preview.
- **v1.2-2 (PR #52, `13be4d3`):** `academy/` interactive IDE (13 lessons, 4 Sandbox templates), live at `https://learn.skylang.dev` ([`docs/V1_2_RELEASE_NOTES.md`](docs/V1_2_RELEASE_NOTES.md)).
- **Measured after v1.2:** `skylang-native` parses 4 of 20 example `.lx` files and matches the Python frontend structurally on 1 (decimal literals, multi-line calls, `transitions`, `while` loops block the rest); on `multi_fabric_showcase/main.lx` it silently skips unknown declarations and reports a pass, and `skylang check --no-z3` crashes with `KeyError: '!='` on `grid_control_tower/main.lx`.
- **Next:** v1.3 Rust/Wasm frontend parity ([`docs/ROADMAP.md`](docs/ROADMAP.md#v13-rustwasm-frontend-parity)).

## 2026-12-04 — SkyLang v0.3 through v1.0.0: Pythonic Loom, DoF, fabrics, sagas, E3 kernel, LSP

- **v0.3 (PRs #24–#28):** Turing-complete Forge to Clay to Wasm 1.0 (inductive loops, linear memory, fuel + boundary checks), composite `record`/`List<T, N>` Wasm ABI, entity index DDL + Enum `transitions` proofs + cross-entity relations, `skylang build` emitting a runnable Express/PG16 server with migrations, outbox and typed SDK, Helios Control Tower upgrade and browser-native Wasm in Studio. **PR #29:** docs for polyglot fabric/seam/stitch, progressive typing, DoF, and the Lean/Z3 north star.
- **v0.4 (PRs #30–#31):** semantic `DoF = 0` vacuity with unsat cores, named `refine` types, seam Ambiguity Gate (`LXV003`), DoF collapse gate (`LXD002`), `abstract contract` and Spec-vs-Realization refinement prover (`LXD001`).
- **v0.5 (PRs #32–#33):** pluggable polyglot fabric bridges (Python, native C++, Forge; `LXF001`) with Z3 rely-guarantee; live `stitch` consumption, `LXS001` exhaustiveness, SeamRunner + SSE routes, WorldDiff membrane keys.
- **v0.6 (PRs #34–#35):** Python-esque Loom surface, pure `def` helpers, end-to-end ADTs, `Map`, `str`, `Duration`; dynamic Wasm `memory.grow`, typed workflow sagas, reactive UI, Studio DoF inspector, `multi_fabric_showcase`.
- **v0.7 (PRs #36–#37):** pooled worker fabric bridge and real C++/Rust/Go/Java adapters; AllSAT `skylang worlds`, enforced `dof: k` outcomes (`LXD003`), deeper refinement prover.
- **v0.8 (PRs #38–#39):** durable PostgreSQL workflow sagas (`lx_workflow_runs`, crash-resume, worker); filtered comprehensions, `elif`, inductive `while` loops, richer reactive Vite UI.
- **v0.9.0 (PRs #40–#41):** zero-Z3 constructive + Farkas proof-certificate kernel (`src/skylang/kernel_e3/`); Studio E3/Worlds inspector and `polyglot_control_plane` showcase.
- **v1.0.0 (PRs #42–#47):** `--require-e3` (`LXE302`) with 25/25 certified on `polyglot_control_plane`, `skylang collapse` + `LXU001`, fabric manifests/pinning/crash-respawn + Docker emission, lease-locked scalable runtime with `/livez`/`/readyz`/`/metrics`/`traceparent`, stdlib LSP + VS Code extension, conformance/adversarial suite and `docs/LANGUAGE_SPEC_V1.md` ([`docs/V1_RELEASE_NOTES.md`](docs/V1_RELEASE_NOTES.md)).

## 2026-12-03 — SkyLang v0.2.0: Trinary Monad Cutover, Forge-Wasm Joint, Helios Control Tower & `skylang studio`

- **Milestone 1 (PR #17, `7412737`):** Cut over package layout to trinary `src/skylang/{loom,forge,clay}` + `src/skylang/cli.py`, retired `src/language_x/`, bumped `pyproject.toml` to `skylang 0.2.0` (`skylang` CLI + `language-x` compat alias), and saved `docs/intent/skylang-v0.2-studio.md`.
- **Milestone 2 (PR #18, `78a7a4a`):** Wired compositional `forge <Joint> from "./packing.z"` joints across Loom, Z3 safe-`i64` Forge verification (`LZF001`), Clay lowering, and multi-function IEEE Wasm 1.0 emission embedded in TypeScript routers (`tests/test_forge_wasm_joint.py`).
- **Milestone 3 (PR #19, `7196135`):** Added `ref<Entity>` foreign keys, entity `unique (...)`, `principal`, entity/field `policy` obligations (`LXV001`), bounded `Db.where(..., limit: N)`, read-only `query`, and canonical sorted `FOR UPDATE` locking (`tests/test_relational_auth_core.py`).
- **Milestone 4 (PR #20, `5cc3830`):** Added top-level `.lx` `import` resolution (`LXP001`), sound SHA-256 `ProofCache`, `skylang.lock.json` WorldDiff/entailment diffing (`LXM001`), and `skylang check`/`lock`/`diff --lock`/`migrate --apply` (`tests/test_project_lockfile_cache.py`).
- **Milestone 5 (PR #21, `ed66166`):** Built multi-file `examples/grid_control_tower/` (`HeliosGridControlTower`: catalog, credit ledger, depot QC, fulfillment, `packing.z`, `skylang.lock.json`, `migrations/0001_initial.sql`, 5 deterministic scenarios) verified in Node `.wasm` and live PostgreSQL 16 (`tests/test_grid_control_tower.py`, `tests/test_postgres_grid_control_tower.py`).
- **Milestone 6 (PR #22, `51565bf`):** Built stdlib `src/skylang/studio_server.py` (ThreadingHTTPServer + 250ms mtime SSE watcher), `tooling/tscheck/studio_runner.ts` (memory + PG16), and Vite/React workbench `studio/` (`tests/test_studio_server.py`).
- **Milestone 7 (PR #23):** Refreshed `README.md`, `docs/INDEX.md`, `docs/LASER_FORGE_GUIDE.md`, `docs/PORTFOLIO_CASE_STUDY.md`, and `DEVLOG.md` while preserving all Plane A / Mouth A-F honesty locks.

## 2026-12-03 — Laser Forge revival (Loom ergonomics, verified migrations, Node/Postgres CI, portfolio suite)

- **Milestone 1 (PR #12, `f8c21ce`):** Revived `connerkup/skylang` locally on Python 3.11 + `tooling/tscheck`, sanitized two DOM XSS sinks in `src/language_x/emitters/web_app_emitter.py`, restricted temp ELF execution to `0o700` + `can_exec_elf()`, normalized LF source hashes on Windows, and merged green CI.
- **Milestone 2 (PR #13, `c0caabf`):** Admitted `Bool` (`&&`/`||`/`!`), `if/else` + `let`/`set`, `Optional<T>` (`some`/`none`/`.isSome`/`.isNone`/`.unwrap`/`unwrapOr` with fail-closed `optional_unwrap`), `Timestamp` (`Clock.now()` single-tx constant), `record` declarations, and bounded `List<T, 1..32>` + `for` folds across grammar (`strict=True` LALR), resolution, transition IR, Z3 (`Z3Optional`/`Z3List`/`ite_sym`), WorldDiff (`$is_some`/`$val`), SQL, TypeScript (`{Contract}Input` + `{router}Execute` fixing `seam`), and OpenAPI; updated `tooling/envelope/taxonomy.py` + `envelope/report.json` (`13 admitted / 16 candidates`, `54/54` Python ASDL complete).
- **Milestone 3 (PR #14, `fdfa500`):** Implemented `emit_transition_sql(program)` in `src/language_x/emitters/sql.py` + `emissions["migrations"]` / `<out>/migrations/<Name>.sql` in `src/language_x/compile.py` (transactional `BEGIN ... COMMIT` DDL emitted only after Z3 discharges V2 post-invariants).
- **Milestone 4 (PR #15, `ec87d8e`):** Upgraded `examples/golden_medusa/golden.lx` (`Bool`, `Optional<Timestamp>`, conditional backorder gate, `OrderLineInput`, bounded `PlaceOrder`; `39/141` fields mapped), built `tooling/tscheck/memory_runtime.ts` + `tests/test_behavioral_execution.py` for transactional Node verification, and added the 5-act [`examples/laser_forge/run_showcase.py`](examples/laser_forge/run_showcase.py) showcase.
- **Milestones 5–6:** Added front-door docs (`README.md`, `docs/INDEX.md`, `docs/LASER_FORGE_GUIDE.md`, `docs/PORTFOLIO_CASE_STUDY.md`), live PostgreSQL 16 migration + JSONB/TIMESTAMPTZ tests, and upgraded GitHub Actions `.github/workflows/ci.yml` to 3 parallel jobs (`loom-and-compiler`, `typescript-and-behavioral`, `postgres-integration`).
- **Next:** Hold Plane A densify/host-retirement at sealed `W` milestone; extend Laser Forge workflows and Postgres behavioral coverage as needed.

## 2026-08-17 — Fuller Medusa schema-model scout inventory

- Oracle widened: `order/order.ts`, `order/line-item.ts`, `stock-location/stock-location.ts` at pin.
- Scout auto-inventories every `model.*` field vs `golden.lx` (`field_inventory` in report).
- Diff posture locked: schema-model excerpts only — not workflows/API/runtime.
- **Next:** records/lists expressiveness wedge, or deliberate field closes from inventory.

## 2026-08-17 — Loom Quantity landed (money_bignumber closed)

- `Quantity` joins the numeric tower beside `Int` / `Currency` ([`docs/LOOM_QUANTITY_V0.1.md`](docs/LOOM_QUANTITY_V0.1.md)).
- Golden Medusa stock/line counts use `Quantity`; expressiveness gap `money_bignumber` closed (Currency already covered money).
- Emit: SQL `NUMERIC(16,0)` + TS `readQuantity`/`writeQuantity` (string boundary). Not Floor 11 / W densify.
- **Next:** records/lists for cart/order structure holds.

## 2026-08-17 — Expressiveness doctrine: max-unlock Loom wedge

- Locked with dual-witness in [`docs/GOLDEN_SUBJECT_V0.1.md`](docs/GOLDEN_SUBJECT_V0.1.md): Loom vs Forge vs B-only; prefer one Loom change that collapses the most expressiveness gaps.
- Medusa next wedge: honest numeric/money (not Order-on-Int). Runner-up: records/lists.
- **Next:** sketch money/scale Loom type + Forge lower when kicked.

## 2026-08-17 — Autofab priority loop drained (holds remain)

- `tooling/golden_autofab.py loop` closed: backorder_flag, inventory_item_indirection, location_model, soft_delete, metadata_json (+ earlier reservation_line_link).
- Hold: order_module, money_bignumber, cart_surface_area.
- Honesty: backorder fields mapped but soft-OR bypass held (proof gate); metadata is String stand-in; parity not claimed.
- **Next:** deliberate hold design, G5 dual-witness widen, or Saleor pin.

## 2026-08-17 — Golden autofab v0.1 landed (first gap closed)

- Driver: `tooling/golden_autofab.py` — `pick` / `verify` / `apply` / `run` (Cursor SDK `Agent.prompt`).
- Policy: `examples/golden_medusa/autofab_policy.json`; doc [`docs/GOLDEN_AUTOFAB_V0.1.md`](docs/GOLDEN_AUTOFAB_V0.1.md).
- Loop 1: closed `reservation_line_link` — `Reservation.cartLineId` ↔ Medusa `line_item_id` (local apply recipe + verify).
- SDK smoke: local `Agent.prompt` finished (`autofab-sdk-ok`).
- Honesty: one gap/loop; hold order/money/fat cart; parity not claimed.
- **Next:** next priority gap (`backorder_flag`) or G5 widen.

## 2026-08-17 — Golden Medusa G4 Plane A seal landed

- Slice: `examples/golden_medusa/plane_a/` — Call2 `available(stocked, reserved) = stocked - reserved`; harness `(50, 8)` → ELF **42**.
- Witness: `tests/test_golden_medusa_g4_seal.py` — named `g4_available_compile_seed.elf`; no fresh AOT / LXBVM / `parse_clay` on witness.
- Doc: [`docs/GOLDEN_MEDUSA_G4.md`](docs/GOLDEN_MEDUSA_G4.md). Dual-plane with `ReserveStock` availability gate; not `golden.lx` on machine path.
- Honesty: G4 ≠ Medusa parity; ≠ Floor 11 densify; ≠ replacing W/`mvp_compile_seed`.
- **Next:** autofab tranche and/or G5 widen under dual-witness rule.

## 2026-08-17 — Golden scout harness complete (sprint closed)

- Harness: `tooling/golden_scout.py` + `pin.json` + `gap_catalog.json` → md/json reports.
- Docs: [`docs/GOLDEN_SCOUT_HARNESS_V0.1.md`](docs/GOLDEN_SCOUT_HARNESS_V0.1.md); autofab outline only [`docs/GOLDEN_AUTOFAB_V0.1.md`](docs/GOLDEN_AUTOFAB_V0.1.md).
- Tests: `tests/test_golden_scout_harness.py` (+ G2 compile tests).
- Honesty: gaps ≠ abort; parity not claimed; SDK loop is **next** tranche.
- **Next:** kick G4 and/or implement autofab against this harness.

## 2026-08-17 — Golden Medusa G3 scout landed (gaps expected)

- Oracle excerpts under `examples/golden_medusa/oracle/` (MIT, pin v2.18.0).
- Witness: `tests/test_golden_medusa_g3_scout.py` — covered mappings + catalogued gaps; hard-fail only on spine/oracle integrity.
- Report: `examples/golden_medusa/g3_scout_report.md` (generated by tests).
- Honesty: scout ≠ Medusa parity; red-looking gaps ≠ abort G2.
- **Next:** G4 Plane A seal, or deliberate widen from scout notes.

## 2026-08-17 — Golden Medusa G2 landed (thin golden.lx)

- Fixture: `examples/golden_medusa/golden.lx` — `ReserveStock` over Variant/InventoryLevel/Reservation/CartLine; fabrics TypeScript; no UI.
- Witness: `tests/test_golden_medusa_g2.py` — SQL/outbox/TS/OpenAPI compile; proof gate fail-closed without availability ensure.
- Honesty: thin Loom of Medusa reserve semantics ≠ port; ≠ G3 upstream diff; ≠ G4 ELF seal.
- **Next:** Medusa **G3** (subset differentials vs pinned modules).

## 2026-08-17 — Golden queue locked; Medusa G1 pin

- Queue: **Medusa → Saleor → Cal.com → pretix** (one at a time). Doc: [`docs/GOLDEN_SUBJECT_V0.1.md`](docs/GOLDEN_SUBJECT_V0.1.md).
- Medusa G1: tag `v2.18.0` / commit `b574ef20cbd58bc6a3361a3da969070e6ca97846`; kernel = product+inventory+cart+order modules. [`docs/GOLDEN_KERNEL_MEDUSA.md`](docs/GOLDEN_KERNEL_MEDUSA.md).
- Honesty: pin ≠ port; G2 `golden.lx` not started; synthetic ProofPotentV1 still interim.
- **Next:** Medusa **G2** when kicked.

## 2026-08-17 — Golden subject design call (dual-plane)

- Doc: [`docs/GOLDEN_SUBJECT_V0.1.md`](docs/GOLDEN_SUBJECT_V0.1.md) — shared Loom spine from a pinned mature OSS kernel; Plane B semantic oracle + Plane A sealed slice; dual-witness widen rule.
- Shortlist: Medusa (default), Saleor, Cal.com, pretix (AGPL note). Not pinned yet.
- **Next:** maintainer lock (`lock medusa-kernel` / revise / hold). No porting without pin.

## 2026-08-17 — Proof-potent emit V2 landed (OpenAPI ↔ TS router)

- Emitter: `src/language_x/emitters/openapi.py` — OpenAPI 3.0.3 JSON from contracts; wired into `compile_source` as `openapi`.
- Witness: `tests/test_proof_potent_emit_v2.py` — `/reserve` path, params, reject codes align with Express router + `req.body`.
- Honesty: structural API boundary ≠ proved UI; ≠ TCB/W.
- **Next (emit):** **V3** optional Python runtime parity (or pause).

## 2026-08-17 — Proof-potent emit V1 landed (SQL + outbox + TypeScript)

- Fixture: `examples/proof_potent_v1/ProofPotentV1.lx` — `fabrics TypeScript`, no UI; `Reserve` with Atomic+ExactlyOnce.
- Witness: `tests/test_proof_potent_emit_v1.py` — sql/dispatcher/typescript emissions; claim_categories; LXV001 proof fail-closed; idempotency gate.
- Honesty: parallel host track ≠ TCB/W; execution ≠ Z3 serializability; API is V2.
- **Next (emit):** **V2** API boundary.

## 2026-08-17 — Proof-potent emit design locked (V0)

- Lock: SQL + outbox + **TypeScript** primary; **API boundary in V2**; `view`/Web quarantined secondary; fabrics must be declared. Doc: [`docs/PROOF_POTENT_EMIT_V0.1.md`](docs/PROOF_POTENT_EMIT_V0.1.md).
- Honesty: parallel host track ≠ TCB/W; execution capabilities ≠ Z3 serializability theorems; not UI-first.
- **Next (emit track):** **V1** sealed fixture (SQL+outbox+TS join). Machine path still hold densify.

## 2026-08-17 — B3-lite: named mvp_compile_seed (no fresh AOT on H2/W)

- Witness: `tests/test_b3_lite_mvp_compile_seed.py` — ship `bootstrap/y0/artifacts/mvp_compile_seed.elf` + meta `words_sha256`; H2/W/tarball OS-exec only; fail-closed on sealed-words drift; no `parse_clay` / `aot_compiler` / LXBVM on witness.
- Builder (oracle once): `tooling/build_mvp_compile_seed.py`.
- Honesty: not S1==S0; not full B3 (host still stages non-sealed / live C1); not Lark retirement.
- **Next:** hold densify; full B3 (parse_clay off all TCB `.ly`) later.

## 2026-08-16 — W landed: sealed-mvp tarball compiles (H1–H3 peel)

- Witness: `tests/test_w_tarball_compiles.py` — F1 tarball `bin/skylang compile` OS-execs `mvp_compile.elf` (H1 native seed of sealed G2 Call2 words) → ELF exit **42**; no CPython / `VirtualMachine` / triad `parse_clay` on the witness.
- Also: H1 native elf_gen seed (`test_h1_*`); H2 sealed `g2_call2` Clay+words (`test_h2_*`); H3 `rebuild_hret3.sh` via `elf_gen_seed.elf` (`test_h3_*`).
- Honesty: seed *build* still host AOT once; W ≠ full Loom grammar / arbitrary `.lx`; host oracles remain beside the chain.
- **Next:** hold densify / full Lark / Z3-in-Y; grow forms only when a lowering can bear them.

## 2026-08-16 — G3 landed: Loom names Forge joint (Call2 harness, not canned n1d)

- Witness: `tests/test_mouth_c_loom_load_bearing.py::test_c1_mvp_lx_drives_triad_elf_eval42` — product Clay is Forge `f1` + Loom `main { return f1(20, 22) }` (matches `g2_call2.ly`); elf_gen exit **42**. `lx_clay_emit` no longer prints canned `20 + 22`.
- Honesty: host still `parse_clay` of triad/elf_gen drivers on the live C1 path; sealed W peels that.
- **Next (historical):** **H1 / B2** then H2/H3/**W** — now **landed**.

## 2026-08-16 — G2 landed: elf_gen native Call2 f1(20, 22) exit 42

- Witness: `tests/test_g2_call2_elf_gen.py::test_g2_fast_add_call2_elf_eval42` — Forge `f1` + named harness `main { return f1(20, 22) }` → Y module pipeline (CALL/RET) → `y0_elf_gen` AArch64 x12 stack seed + CALL/RET → OS-exec exit **42**.
- Honesty: host still `parse_clay` of the elf_gen driver; not N3 LXB parity; x86 stack seed not done; C1 product ELF 42 still uses Loom canned n1d; not TCB MVP witnessed.
- **Next:** **G3** Loom names the joint (`lx_clay_emit` stops printing 20+22).

## 2026-08-16 — G1 landed: Forge z_clay_emit is host-differential fast_add Clay

- Witness: `tests/test_mouth_d_forge_feed.py::test_g1_z_clay_emit_fast_add_matches_host` — `mvp.z` → Y `z_parse` / `z_lower` / `z_clay_emit` → `fn f1(a0, a1) { return (a0 + a1) }` matching host `z_to_y`; no canned `20 + 22` / `fn main`.
- C1 Loom emit is still canned n1d (ELF 42). Forge and Loom Clay no longer required to agree.
- **Next:** **G2** elf_gen Call2 `main { return fast_add(20, 22) }` exit 42. Not TCB MVP witnessed.

## 2026-08-16 — After Mouths: produce, then peel (witness path spec)

- Mouths A–F **landed** a sealed **run** (ELF exit 42, no CPython). Compile still `parse_clay` + LXBVM; `lx_clay_emit` / `z_clay_emit` print canned n1d. Canned emit ≠ produce. F1 runs ≠ W compiles.
- **Next:** G0–G3 (real `fast_add` Clay, **G2 Call2**, Loom names the joint) then H peel Python off compile then **W** (tarball **compiles** `mvp.lx`+`mvp.z`). Spec: [`docs/TCB_MVP.md`](docs/TCB_MVP.md). Do not replay `A-n1d` → `F1`. Climbing G1 in Clay is a later change.

## 2026-08-16 — TCB MVP Mouth F1 landed (MVP install tarball + non-CPython CLI)

- Witness: `tests/test_mouth_f_install_studio.py::test_f1_mvp_tarball_runs_sealed_elf_eval42` — host oracle `tooling/build_mvp_install_tarball.py` assembles `skylang-0.1.0-mvp/` tarball (kernel, `bin/skylang`, `bin/elf_gen.elf`, `src/mvp/` + `src/clay/`, `fixtures/mvp_eval42.elf` from C1 triad); `bin/skylang` OS-exec exit **42** without CPython on PATH; Clay manifest `f1_mvp_install.ly` (magic 13001); `y0_elf_gen.ly` `f1_compile_sealed_mvp`.
- Honesty: host still builds seed/ELF via parse_clay/AOT; MVP install ≠ full Loom grammar; Studio not included; not TCB MVP witnessed.

## 2026-08-16 — TCB MVP Mouth C1 landed (Y-parsed mvp.lx drives Forge+Clay → elf_gen eval 42)

- Witness: `tests/test_mouth_c_loom_load_bearing.py::test_c1_mvp_lx_drives_triad_elf_eval42` — `bootstrap/y0/mvp/mvp.lx` (Floor 11 subset, `ensure true`) → Y `parse_lx_clay_ir` F11i hinge (11013) → `lx_clay_emit` + identity Forge (`mvp.z` → `z_parse` / `z_lower` / `z_clay_emit`) → n1d-class Clay (14 insn words, eval **42**) → `b1_compile_planted_subject` / elf_gen → OS-exec exit **42**; guarded against host `parse_source` / `parse_z_source` / `lower_z_to_y` on witness paths; host Lark / `z_to_y` differential only.
- Clay: new `bootstrap/y0/mvp/mvp.lx`, `bootstrap/y0/lx_clay_emit.ly`; host API `run_c1_mvp_lx_forge_to_clay` / `run_c1_mvp_lx_to_elf_via_elf_gen` in `ir_builder.py`.
- Honesty: F11j TS stitch (11014) is **not** the MVP emit; host still `parse_clay` for triad/elf_gen drivers; not TCB MVP witnessed; F1 remains.

## 2026-08-16 — TCB MVP Mouth D1 landed (Forge mvp.z feeds Clay → elf_gen eval 42)

- Witness: `tests/test_mouth_d_forge_feed.py::test_d1_mvp_z_feeds_clay_elf_eval42` — `bootstrap/y0/mvp/mvp.z` (`fast_add` from `z_subset_add.z`) → Y `z_parse` / `z_lower` / `z_clay_emit` → n1d-class Clay (14 insn words, eval **42**) → `b1_compile_planted_subject` / elf_gen → OS-exec exit **42**; guarded against host `parse_z_source` / `lower_z_to_y` on the forge path; host `z_to_y` differential only.
- Clay: new `bootstrap/y0/z_clay_emit.ly`; host API `run_d1_mvp_z_forge_to_clay` / `run_d1_mvp_z_to_elf_via_elf_gen` in `ir_builder.py`.
- Honesty: `z_clay_emit` maps Z0 add sealed shape to n1d-class `main { return 20 + 22 }` (not yet native multi-fn `f1(20,22)` — Call2 pipeline segfaults elf_gen today); host still `parse_clay` for forge/elf_gen drivers; not TCB MVP witnessed; C1 → F1 remain.

## 2026-08-16 — TCB MVP Mouth B1 landed (sealed .ly → Y parse → elf_gen)

- Witness: `tests/test_mouth_b_clay_text.py::test_b1_sealed_ly_feeds_mouth_a_without_host_parse_clay` — `native_wedge_n1d.ly` read from disk (B0 attach) → Y module pipeline (14 insn words, eval **42**) → `b1_compile_planted_subject` / `compile_bytecode_to_elf` → OS-exec exit **42**; guarded against host `parse_clay` on the subject text.
- Clay: `y0_elf_gen.ly` — `b1_compile_planted_subject`; host API `run_b1_sealed_ly_pipeline_insn_words_from_path` / `run_b1_sealed_ly_to_elf_via_elf_gen`.
- Honesty: host still `parse_clay` + LXBVM to stage elf_gen driver; not native B2 join / not kernel file-read / not TCB MVP witnessed; D1 → F1 remain.

## 2026-08-16 — TCB MVP Mouth A-seed landed (Clay→ELF seed emits eval 42)

- Witness: `tests/test_mouth_a4_elf_gen_seed.py::test_a_seed_emits_n1d_eval42_elf` — host-built `bootstrap/y0/artifacts/elf_gen_seed.elf` runs native `compile_bytecode_to_elf` on the A-n1d subject at `elf_gen_subject_slot()`, streams the eval-42 ELF to stdout, OS-exec exit **42**.
- Clay: `y0_elf_gen.ly` — `elf_gen_native_out_slot()`, `emit_stdout_bytes`, `stored_out` peel for header emit; removed first-pass debug prints.
- Honesty: seed still built by `tooling/build_elf_gen_seed.py` (`parse_clay` + `aot_compiler.py`); not H-ret3 / not S1==S0 / not TCB MVP witnessed; B1 → F1 remain.

## 2026-08-16 — TCB MVP Mouth A-n1d landed (Clay elf_gen eval 42)

- Witness: `tests/test_y0_elf_gen.py::test_a_n1d_y0_elf_gen_eval42_matches_host_aot` — 4-insn fixture (`LOAD_IMM 20`, `LOAD_IMM 22`, `ADD`, `SYS_EXIT`) via host-staged `y0_elf_gen.ly` → OS-exec exit **42**; host `aot_elf_from_instructions` oracle (run-match; bytes need not match).
- Honesty: still `parse_clay` + LXBVM to run elf_gen; not product witness; not TCB MVP witnessed; not N1–N3 LXB parity; A-seed → F1 remain.
- Spec/maps: [`docs/TCB_MVP.md`](docs/TCB_MVP.md), [`docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`](docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md).

## 2026-08-15 — TCB MVP auto-fab wired (A-n1d → F1)

- Same ladder: worker → pytest gate → checker → commit. **Not** Phase 9 form-densify.
- Sprints (`kind: tcb_mvp`): **A-n1d** (Clay ELF eval 42) → **A-seed** → **B1** (Clay text) → **D1** (Forge feeds Clay) → **C1** (Loom drives triad) → **F1** (MVP tarball, no Studio). E3 stays locked.
- Usage: `tooling/native_lxb_ladder/orchestrator.py --from A-n1d --to F1`. Spec: [`docs/TCB_MVP.md`](docs/TCB_MVP.md). Not witnessed until F1 lands.

## 2026-08-15 — Product TCB MVP path spec

- Spec: [`docs/TCB_MVP.md`](docs/TCB_MVP.md). Exit: `mvp.lx → mvp.z → Clay / Y0 trees → ELF → kernel/hret2_run` eval **42**, no `import z3` and no Python LXBVM on the product witness.
- **Next** is that MVP, not a host-stack replica (full `language_x.lark`, Z3-in-Y, LXBVM-in-Y). Mouths A–F keep letters; aims retargeted (A = n1d-class ELF; D before denser C; F = MVP install without Studio).
- Living maps pointed at the spec: FULL_ROADMAP, ROADMAP, identity §5, AGENTS. Honesty test: `tests/test_tcb_mvp_spec.py`. Climbing Mouth A in Clay is a later change.

## 2026-08-15 — Product TCB locked: Loom → Forge → Clay → machine

- User lock: **LXB and Z3 are host scaffolds.** Truth is **by construction**, not by solver (**E3**).
- Identity / altitude / Mouth E / pipeline / thesis operational note updated. Host still `import z3` as an oracle.
- Mouth A aim is Clay → ELF, not a Y replica of N3-complete LXB AOT. Grow Loom/Forge forms only when a lowering can bear them.

## 2026-08-15 — Mouth A–F remaining climb mapped (not Phase 9 densify)

- Destination locked: Loom → Forge → Clay → machine; LXB/Z3 host scaffolds; truth by construction. Studio is a **client, not TCB**.
- Living map: Mouth **A** (Python-free AOT) → **B** (Clay text) → **C** (load-bearing Loom) → **D** (Forge without `z_to_y`) → **E** (no Z3-as-runtime) → **F** (install).
- A0 gap scout: [`docs/MOUTH_A_ELF_GEN_GAP.md`](docs/MOUTH_A_ELF_GEN_GAP.md). A1–A2 landed (`tests/test_y0_elf_gen.py`). A4 seed main returns 0 (`tooling/build_elf_gen_seed.py`). A5 fail-closed (`tooling/rebuild_hret3.sh`). Do not invent a Phase 9 form-densify auto-fab.

## 2026-08-15 — Phase 8 altitude docs aligned (sealed)

- Overview docs now match witnessed Phase 8: **H-ret2h** / **Z5** / **F11n** landed; Phases **1–8 sealed**.
- **Next** is the remaining mouth (Python-free AOT, load-bearing Loom-in-Y, Forge without host `z_to_y`, no Z3-as-runtime) — densify Floor 11 / Forge only when a climb toward that mouth earns it. No Phase 9 invented.

## 2026-08-15 — Z5: Forge region text parse-in-Y (Lane B)

- [`bootstrap/y0/z_parse.ly`](bootstrap/y0/z_parse.ly) — thin branch for `z_subset_region.z` (0-param + region Frame body); sealed IR tags `[12001, 1, 1, 0, 2]`.
- Frozen witness: [`z5_sealed_ir_words.json`](bootstrap/y0/z5_sealed_ir_words.json); `test_z5_region_text_parse_in_y_matches_host_ir`.
- Witness path avoids host Lark (mirror Z3). Host still plants ASCII and stages driver. Not full `language_z.lark` / not self-hosted Forge / not zero-Python.

## 2026-08-15 — H-ret2h: Forge Z4 parse→lower on C-kernel path

- `skylang_hret2 z4` — **5** sealed lower words for [`z_subset_add.z`](bootstrap/y0/z_subset_add.z) via Z4 driver (`z_parse.ly` + `z_lower.ly` + `parse_z_then_lower()`) + ASCII plants @ 1_000_000.
- Public attach API in [`ir_builder.py`](src/language_x/bootstrap/ir_builder.py): `build_z4_in_y_lxb`, `run_z4_in_y_native_print_words` (joins existing `load_z4_in_y_words`).
- Witness: `test_hret2h_z4_parse_lower_without_cpython`; stdout `[12002, 1, 1, 2, 1]` vs frozen Z4 lower dump. Rebuild still Python AOT. Not full `language_z.lark` / not CompCert.

## 2026-08-15 — F11n: surface form + fp/structural joins (Floor 11)

- Grow declared LX-in-Y subset: thin `surface Ident : Ident { }` (empty props; host-parseable).
- Fingerprint: `+1000000000×n_surface`; structural kind-tag **12** (`name_len`, `media_len`).
- Wedge: [`closed_loop_wedge_f11n.ly`](bootstrap/y0/closed_loop_wedge_f11n.ly). Witness: `test_f11n_surface_fingerprint_and_structural_join`.
- F11a–F11m joins remain green. Still host-staged — not full Loom / not surface_prop bodies / not view.

## 2026-08-15 — Phase 8 auto-fab wired (H-ret2h / Z5 / F11n)

- Same native LXB ladder: worker → pytest gate → checker → commit.
- Sprints: **H-ret2h** (Z4 parse→lower on C-kernel), **Z5** (region `.z` text parse-in-Y), **F11n** (`surface Ident : Ident { }`).
- Phase 7 altitude docs refreshed to **landed** (H-ret2g / Z4 / F11m). Honesty: not full Loom-in-Y / not CompCert / Python still AOT-builds.

## 2026-08-15 — F11m: seam invoke name-only + fp/structural joins (Floor 11)

- [`bootstrap/y0/lx_parser.ly`](bootstrap/y0/lx_parser.ly) — thin `invoke Ident()` inside seam `onRun` (no args); fingerprint `+100000000×n_invoke`; structural kind tag **11** (avoids 1–10).
- Wedge: [`closed_loop_wedge_f11m.ly`](bootstrap/y0/closed_loop_wedge_f11m.ly). Witness: `test_f11m_invoke_fingerprint_and_structural_join`.
- Host still plants ASCII and stages driver. Not full `language_x.lark` / not invoke args or bodies / not load-bearing Loom-in-Y / not zero-Python.

## 2026-08-15 — Z4: Forge parse→lower join in Y (Lane B)

- [`bootstrap/y0/z_parse.ly`](bootstrap/y0/z_parse.ly) — store-mode dispatch pokes parsed IR to scratch+7000 (Z3 print path unchanged).
- Z4 driver stitches `z_parse` + `z_lower` + `parse_z_then_lower()` via [`load_z4_in_y_words`](src/language_x/bootstrap/ir_builder.py).
- Witness: `test_z4_parse_then_lower_matches_z1` vs frozen [`z4_sealed_lower_words.json`](bootstrap/y0/z4_sealed_lower_words.json) (`[12002, 1, 1, 2, 1]`); **no host `plant_z_ir_words` / `parse_z_source` on assert path**.
- Host still plants ASCII @ 1_000_000 and stages driver. Not full `language_z.lark` / not self-hosted Forge / not zero-Python.

## 2026-08-15 — H-ret2g: Forge Z3 z_parse on C-kernel path

- `skylang_hret2 zparse` — **5** sealed IR tag words for [`z_subset_add.z`](bootstrap/y0/z_subset_add.z) via [`z_parse.ly`](bootstrap/y0/z_parse.ly) driver + ASCII plants @ 1_000_000.
- Public attach API in [`ir_builder.py`](src/language_x/bootstrap/ir_builder.py): `load_z_in_y_words`, `build_z_in_y_lxb`, `run_z_in_y_native_print_words`.
- Witness: `test_hret2g_z_parse_without_cpython`; stdout `[12001, 1, 1, 2, 1]` vs frozen Z3 dump. Rebuild still Python AOT. Not full `language_z.lark` / not CompCert.

## 2026-08-15 — Phase 7 auto-fab wired (H-ret2g / Z4 / F11m)

- Same native LXB ladder: worker → pytest gate → checker → commit.
- Sprints: **H-ret2g** (`z_parse.ly` + Z0 ASCII on C-kernel), **Z4** (parse→lower join, no host IR plant), **F11m** (seam `invoke Ident()` name-only).
- Phase 6 altitude docs refreshed to **landed** (H-ret2f / Z3 / F11l). Honesty: not full Loom-in-Y / not CompCert / Python still AOT-builds.

## 2026-08-15 — F11l: stream form + fp/structural joins (Floor 11)

- [`bootstrap/y0/lx_parser.ly`](bootstrap/y0/lx_parser.ly) — thin `stream Ident : Type` (store-shaped); fingerprint `+10000000×n_stream`; structural kind tag **10** (avoids 1–9).
- Wedge: [`closed_loop_wedge_f11l.ly`](bootstrap/y0/closed_loop_wedge_f11l.ly). Witness: `test_f11l_stream_fingerprint_and_structural_join`.
- Host still plants ASCII and stages driver. Not full `language_x.lark` / not load-bearing Loom-in-Y / not zero-Python.

## 2026-08-15 — Z3: Z0 text parse-in-Y (Forge Lane B)

- [`bootstrap/y0/z_parse.ly`](bootstrap/y0/z_parse.ly) — thin Y parser for declared Z0 subset (`module` + `pub fn` 2×`: u64` + `return a + b`).
- Witness: `test_z3_z_text_parse_in_y_matches_host_ir` vs frozen [`z3_sealed_ir_words.json`](bootstrap/y0/z3_sealed_ir_words.json) (`[12001, 1, 1, 2, 1]`); **no host Lark on assert path** (mirror F11f).
- Host still plants ASCII @ 1_000_000 and stages driver. Not full `language_z.lark` / not self-hosted Forge / not zero-Python.

## 2026-08-15 — H-ret2f: Floor 11 F11h lx_parser on C-kernel path

- `skylang_hret2 f11` — **1** fingerprint word for [`closed_loop_wedge_f11h.ly`](bootstrap/y0/closed_loop_wedge_f11h.ly) via [`lx_parser.ly`](bootstrap/y0/lx_parser.ly) driver + ASCII plants @ 1_000_000.
- Public attach API in [`ir_builder.py`](src/language_x/bootstrap/ir_builder.py): `load_lx_in_y_words`, `build_lx_in_y_lxb`, `run_lx_in_y_native_print_words`.
- Witness: `test_hret2f_lx_parser_f11h_without_cpython`. Rebuild still Python AOT. Not full Loom-in-Y / not CompCert.

## 2026-08-15 — Phase 6 auto-fab wired (H-ret2f / Z3 / F11l)

- Same native LXB ladder: worker → pytest gate → checker → commit.
- Sprints: **H-ret2f** (F11h LX wedge on C-kernel), **Z3** (Z0 `.z` text parse-in-Y), **F11l** (`stream Ident : Type`).
- Forge worker prompt added (Z* no longer falls through to native AOT). Commit paths include `kernel/` + H-ret tests/tooling.
- Honesty: not full Loom-in-Y / not CompCert / Python still AOT-builds.

## 2026-08-14 — H-ret2 AOT routing: flex default, Modal escape hatch

- **Default:** [`tooling/build_hret2_flex.sh`](tooling/build_hret2_flex.sh) → `skylang_flex_run` (aarch64). Arbitrary `--ly` subjects supported.
- **Escape hatch:** [`tooling/modal_build_hret2.py`](tooling/modal_build_hret2.py) — Modal is typically **x86_64**; do not exec those ELFs on aarch64.
- CLI accepts a prebuilt ELF path: `skylang_hret2 path/to.elf`.

## 2026-08-14 — H-ret2c–e: n2b / C1o / full codegen on C-kernel path

- `skylang_hret2 n2b` — **137** words, eval **30**.
- `skylang_hret2 c1o` — **315** words (C1o slice).
- `skylang_hret2 codegen` — full `y0_codegen.ly` **30938** words (native ~0.13s).
- Witnesses: `test_hret2c_*` / `test_hret2d_*` / `test_hret2e_*`. Rebuild still Python AOT. Not CompCert.

## 2026-08-14 — H-ret2b closed-loop n1d on C-kernel path

- Default [`tooling/skylang_hret2`](tooling/skylang_hret2) now execs frozen driver + [`native_wedge_n1d.ly`](bootstrap/y0/native_wedge_n1d.ly) ELF ([`hret2_closed_loop.elf`](bootstrap/y0/artifacts/hret2_closed_loop.elf)): **14** pipeline words, eval **42**.
- Tiny word-print remains `skylang_hret2 tiny`. Rebuild: `tooling/build_hret2_sealed_elf.py`.
- Witness: `test_hret2b_closed_loop_n1d_without_cpython`. Honesty: not full `y0_codegen.ly` / not CompCert / Python still AOT-builds.

## 2026-08-14 — H-ret2 sealed run (no CPython) + H-ret3-shaped rebuild

- **H-ret2 landed (sealed subset):** [`tooling/skylang_hret2`](tooling/skylang_hret2) execs tiny C kernel [`kernel/hret2_run.c`](kernel/hret2_run.c) + [`bootstrap/y0/artifacts/hret2_sealed.elf`](bootstrap/y0/artifacts/hret2_sealed.elf). Run path has no CPython. Expected words `300 1000 65536 42`.
- **H-ret3-shaped:** [`tooling/rebuild_hret2.sh`](tooling/rebuild_hret2.sh) regenerates ELF (Python AOT) + kernel (`cc`). Not Forth/Lisp catastrophe of the whole stack.
- Witnesses: `test_hret2_*` / `test_hret3_rebuild_script_witnesses_sealed_subset`. Honesty: Python still AOT-builds the ELF; not full Loom/Forge install; not CompCert.

## 2026-08-13 — Option C parallel: Floor 11 densify ∥ Forge-in-Y thin + H-ret1 peel

- **Gate 0:** Phase 4 Hold **lifted** — Phase 4 **open — thin Z1**. Ladder sprints F11h–F11k, Z0–Z2, P3a–P3b added.
- **Lane A:** **F11h** `stitch` form + fp/structural joins; **F11i** clay-tagged IR (magic 11013); **F11j** TS stitch surface (magic 11014) vs host emitter shape; **F11k** `load_lx_in_y_words` attach helper.
- **Lane B:** **Z0** sealed host oracle; **Z1**/`z_lower.ly` planted-IR differential; **Z1b** region markers; **Z2** patch weave eval 42; **P3a**/`run_sealed_closed_loop_native.py` OS-exec without `VirtualMachine` at run; **P3b** wrapper script.
- **Merge / H-ret1-shaped:** `test_hret1_sealed_cli_invoke_without_vm` promotes P3a. Still not H-ret2 / zero-Python / full Loom / CompCert.
- Witnesses: `tests/test_lx_in_y_self_host.py`, `tests/test_z_in_y_self_host.py`, `tests/test_host_retirement_peels.py` (19 green).

## 2026-08-13 — Altitude doc refresh (pre–Forge-in-Y audit)

- Audit gates green: Floor 11 + P2 (**12**), native AOT (**28**), sample C1 peels (**4**); driver freshness OK.
- Refreshed stale altitude: [`TCB_AND_SELF_HOST_ALTITUDE.md`](docs/TCB_AND_SELF_HOST_ALTITUDE.md), [`ROADMAP.md`](docs/ROADMAP.md), [`AGENTS.md`](AGENTS.md), [`NATIVE_CLOSED_LOOP_SCOUT.md`](docs/NATIVE_CLOSED_LOOP_SCOUT.md), [`SKYLANG_STACK_IDENTITY.md`](docs/SKYLANG_STACK_IDENTITY.md), [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md), [`BOOTSTRAP_PROGRESS_M6.md`](docs/BOOTSTRAP_PROGRESS_M6.md).
- Honesty locked: Phases **1–3** landed for this tranche; F11f/g = sealed **length-tag word dumps** (not Clay ADT IR / not polyglot emitters); Forge-in-Y was still **held** at audit time (lifted later same day — see option C entry above).

## 2026-08-13 — Floor 11 F11g thin emit surface (entity/store stub)

- **F11g landed:** `parse_lx_emit_surface` in [`bootstrap/y0/lx_parser.ly`](bootstrap/y0/lx_parser.ly) emits thin state-surface words (magic **11012** + n_store + n_entity + store/entity/field structural slice) from Y-parsed LX.
- Witness: [`tests/test_lx_in_y_self_host.py`](tests/test_lx_in_y_self_host.py) (`test_f11g_y_parsed_lx_emits_one_thin_surface`) diffs vs frozen [`bootstrap/y0/f11g_emit_surface_words.json`](bootstrap/y0/f11g_emit_surface_words.json) — **host Lark not on witness path**.
- F11a–F11f joins remain green. Still host-staged ASCII/driver. Not full Loom emitters / polyglot stubs / zero-Python / Forge-in-Y / **H4**. Phase 4 remains **held**.

## 2026-08-13 — Floor 11 F11f sealed Y IR (no Lark witness)

- **F11f landed:** `parse_lx_ir` in [`bootstrap/y0/lx_parser.ly`](bootstrap/y0/lx_parser.ly) emits sealed **length-tag word dump** (magic **11011** + fingerprint + F11e structural digest; not Clay ADT IR) from LX text planted in Y.
- Witness: [`tests/test_lx_in_y_self_host.py`](tests/test_lx_in_y_self_host.py) (`test_f11f_lx_to_y_ir_sealed_slice_no_host_lark`) diffs vs frozen [`bootstrap/y0/f11f_sealed_ir_words.json`](bootstrap/y0/f11f_sealed_ir_words.json) — **host Lark not on witness path**.
- F11a–F11e joins remain green. Still host-staged ASCII/driver. Not full `language_x.lark` / zero-Python / Forge-in-Y / **H4**. Next lamp: **F11g** emit-bridge.

## 2026-08-13 — Floor 11 F11e structural join + thin subset growth

- **F11e landed:** grow declared LX-in-Y subset with `store Ident : Type` and entity `field: Type`; add ordered kind-tag structural digest join (host AST walk vs Y `parse_lx_structural`) on [`closed_loop_wedge_f11e.ly`](bootstrap/y0/closed_loop_wedge_f11e.ly).
- F11a–F11d fingerprint joins remain green. Witness: [`tests/test_lx_in_y_self_host.py`](tests/test_lx_in_y_self_host.py) (`test_f11e_structural_join_matches_host`).
- Still host-staged ASCII/driver. Not full `language_x.lark` / zero-Python / Forge-in-Y / **H4**. Next lamp: **F11f** parse slice.

## 2026-08-13 — P2c denser subject encoding / drop residual plants (host peel)

- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): documented C1x `module_subject_static_data` layout (`entry_fid@0`, char-words @+8, NUL); `parse_module_subject_static_data`, `attach_module_subject_static_data`; legacy scratch plants quarantined (not used on frozen attach path).
- Witness: `test_p2c_subject_encoding_no_residual_scratch_plants` in [`tests/test_module_closed_loop_attach.py`](../tests/test_module_closed_loop_attach.py) — C1x peel fixture; encoding round-trip; pre-run scratch/src slots zero; public attach API matches VM/native without residual plants.
- Honesty: still host attaches subject bytes — not zero-Python / not host retirement. **Phase 2 exit** for this tranche (Phase 3 F11e–F11g later the same day).

## 2026-08-13 — P2b minimal attach API (host peel)

- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): `load_frozen_driver_subject_native_words(text, entry_fid)` — public entry wrapping `build_n2c_frozen_driver_lxb` + `run_frozen_driver_native_print_words`; frozen driver + subject → native i64 print-words.
- Witness: `test_p2b_load_driver_subject_native_words` in [`tests/test_module_closed_loop_attach.py`](../tests/test_module_closed_loop_attach.py) (tiny `native_wedge_n1d.ly` subject; native stdout vs Python VM).
- Honesty: still Python-staged AOT attach — not zero-Python / not host retirement. P2a freshness gate remains green. Next peel: **P2c** denser subject encoding.

## 2026-08-13 — P2a frozen module driver freshness gate (host peel)

- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): `module_closed_loop_driver_source_hashes`, `module_closed_loop_driver_freshness_mismatches` — fail-closed drift vs sealed `module_closed_loop_meta.json` (bootstrap `.ly` sha256 + on-disk LXB).
- Witness: `test_p2a_frozen_driver_source_hashes_match_meta` in [`tests/test_module_closed_loop_driver_fresh.py`](../tests/test_module_closed_loop_driver_fresh.py). Existing `test_module_closed_loop_driver_meta_sealed` unchanged.
- CI check: [`tooling/check_module_closed_loop_driver_fresh.py`](../tooling/check_module_closed_loop_driver_fresh.py). Rebuild: [`tooling/build_module_closed_loop_driver.py`](../tooling/build_module_closed_loop_driver.py).
- Honesty: gate fails closed on drift — pytest does not silently rebuild the **37k** driver. Still host-staged AOT — not zero-Python / not host retirement. Next peel: **P2b** attach API.

## 2026-08-12 — N3d multi-fixture C1s–C1x closed-loop suite on native (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): `witness_frozen_driver_native_matches_vm` — shared harness for frozen driver native stdout vs Python VM (full match + prefix + sealed fingerprint).
- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): `N3D_CLOSED_LOOP_FIXTURES` (C1s–C1x wedges + entry_fid + word count); `n3d_closed_loop_wedge_text`.
- Fixtures: frozen [`y0c_module_closed_loop.lxb`](../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb) + each C1s–C1x peel wedge (**82–88** pipeline words). Witness: `test_n3d_native_closed_loop_multi_fixture` (parametrized; primary declared fixture `closed_loop_wedge_c1x.ly`).
- Honesty: no new AOT opcode gaps — N3c path already covers these tiny subjects. Multi-fixture suite gives native twins for prior closed-loop pytest witnesses. Still host-staged AOT — not zero-Python / not host retirement. N3a–N3c remain green.

## 2026-08-12 — N3c frozen driver + full y0_codegen.ly closed-loop on native (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): frozen-driver default exec timeout **600s** for full codegen scale (~30938 stdout words); docstrings through N3c.
- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): `CODEGEN_MODULE_ENTRY_FID` (**235**), `CODEGEN_PIPELINE_WORD_COUNT` (**30938**).
- Fixture: frozen [`y0c_module_closed_loop.lxb`](../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb) + full [`y0_codegen.ly`](../bootstrap/y0/y0_codegen.ly). Witness: `test_n3c_frozen_driver_full_codegen_native`.
- Honesty: native AOT runs the **37k driver** with full codegen subject; driver stdout + sealed fingerprint match Python VM. **Phase 1 exit lamp.** Still host-staged AOT — not zero-Python / not host retirement. N3a/N3b remain green.

## 2026-08-12 — N3b frozen driver + C1o-scale codegen slice on native (native wedge)

- No new AOT opcode gaps for this rung — N3a AArch64 FP spill + frozen-driver path already covers the C1o fixture.
- Fixture: frozen [`y0c_module_closed_loop.lxb`](../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb) + [`closed_loop_wedge_c1o_slice.ly`](../bootstrap/y0/closed_loop_wedge_c1o_slice.ly) (**315** pipeline words; emit_num…emit_reg_move + main @ fid **3**). Witness: `test_n3b_frozen_driver_c1o_slice_native`.
- Honesty: native AOT runs the **37k driver** with C1o-scale codegen subject; full driver stdout + sealed fingerprint match Python VM. Not full `y0_codegen.ly` closed-loop (**N3c**) / not zero-Python. N3a/N2c remain green.

## 2026-08-12 — N3a frozen driver + N2b-class subject on native (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): AArch64 **LDUR/STUR** (and widen-via-x17) for negative VM stack/fp `[r12/r13±imm]` spills — prior unsigned-only encoding aliased deep frame slots into the call stack (k25000-class RET corruption on thicker subjects).
- Fixture: frozen [`y0c_module_closed_loop.lxb`](../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb) + [`native_wedge_n2b.ly`](../bootstrap/y0/native_wedge_n2b.ly) (~137 pipeline words, eval **30**). Witness: `test_n3a_frozen_driver_n2b_subject_native_matches_vm`.
- Honesty: native AOT runs the **37k driver** with N2b-class subject and matches full driver stdout vs Python VM; not full C1 eval-on-native for arbitrary subjects / not zero-Python. N2c tiny fixture remains green.

## 2026-08-12 — Full roadmap to host retirement (docs)

- Canonical path: [`docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`](docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md) — Phases 1–5 from **N2c** → full C1-on-native (**N3a–N3d**) → host peels → Floor 11 → Forge-in-Y (held) → host retirement.
- Pointers: `ROADMAP.md`, `AGENTS.md`, `SKYLANG_STACK_IDENTITY.md`, scout, README, TCB quick links.
- Ladder: **N3a–N3d** wired in `tooling/native_lxb_ladder/sprints.json` (not auto-run).

## 2026-08-12 — N2c frozen driver partial native smoke (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): R12/R13 VM stack+FP seed at `vm_linear_base + 2MiB`; R13 `[fp±imm]` direct spills (frozen driver frame pointer); `sealed_stdout_fingerprint`, `run_frozen_driver_native_print_words`.
- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): `build_n2c_frozen_driver_lxb` — attach subject to `y0c_module_closed_loop.lxb`.
- Fixture: [`bootstrap/y0/native_wedge_n1d.ly`](../bootstrap/y0/native_wedge_n1d.ly) + frozen driver artifact. Witness: `test_n2c_frozen_driver_partial_native_smoke` (14 pipeline words, sealed hash vs Python VM).
- Honesty: native AOT runs the **37k-instruction driver** and matches driver stdout; not full C1 eval-on-native / not zero-Python.

## 2026-08-12 — N2b thicker declared module slice on native (native wedge)

- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): `build_n2b_module_pipeline_lxb` + `N2B_MODULE_ENTRY_FID` — thicker subject via real pipeline insn words (not fingerprint).
- Fixture: [`bootstrap/y0/native_wedge_n2b.ly`](../bootstrap/y0/native_wedge_n2b.ly) (multi-fn + match + nested Call2 → **30**; ~137 pipeline words vs N2a ~14). Witness: `test_n2b_thicker_slice_native_matches_vm`.
- No new AOT opcode gaps for this rung — N2a `sys_print_words` + CALL/RET path covers the thicker LXB. Still Python-staged AOT; not 37k driver native / not zero-Python.

## 2026-08-12 — Pause after N2a (docs + git hygiene)

- Native bootstrap track paused after **N2a**; resume at **N2b** when ready.
- Synced altitude docs: [`AGENTS.md`](AGENTS.md), [`docs/NATIVE_CLOSED_LOOP_SCOUT.md`](docs/NATIVE_CLOSED_LOOP_SCOUT.md), [`docs/TCB_AND_SELF_HOST_ALTITUDE.md`](docs/TCB_AND_SELF_HOST_ALTITUDE.md), [`docs/CLOSED_LOOP_C1.md`](docs/CLOSED_LOOP_C1.md), [`docs/ROADMAP.md`](docs/ROADMAP.md).
- Ladder README: [`tooling/native_lxb_ladder/README.md`](tooling/native_lxb_ladder/README.md).

## 2026-08-12 — N2a real module-pipeline LXB on native (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): `run_lxb_native_print_words` accepts non-zero OS exit when stdout has i64 prints (module harness exits with result in R1).
- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): `build_n2a_module_pipeline_lxb` — host driver emits insn words → `words_to_lxb` (not N1d fingerprint slice).
- Fixture: [`bootstrap/y0/native_wedge_n1d.ly`](../bootstrap/y0/native_wedge_n1d.ly). Witness: `test_n2a_tiny_pipeline_lxb_native_matches_vm`.
- Still Python-staged AOT + host module pipeline; not 37k closed-loop driver native / not zero-Python. N1d fingerprint slice remains green.

## 2026-08-12 — N1d tiny module-pipeline slice on native (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): `build_n1d_tiny_module_slice_instructions` / `build_n1d_module_slice_lxb` — hand slice peeks C1x `static_data` `entry_fid`, prints sealed fingerprint (pipeline word count + eval); aarch64 negative `LOAD`/`STORE` imm offsets.
- [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py): `build_n1d_module_pipeline_slice_lxb` — host runs full module pipeline for reference, attaches subject `static_data`.
- Fixture: [`bootstrap/y0/native_wedge_n1d.ly`](../bootstrap/y0/native_wedge_n1d.ly). Witness: `test_n1d_tiny_module_slice_native`.
- Still Python-staged AOT + host module pipeline; not 37k closed-loop driver native / not zero-Python.

## 2026-08-11 — N1c AOT word-width SYS_PRINT capture (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): opt-in ``sys_print_words`` on ``AOTCompiler`` / ``aot_elf_from_instructions`` — native stdout writes **8-byte LE i64** per ``SYS_PRINT``; default 1-byte wedge unchanged; ``run_lxb_native_print_words`` + ``decode_native_print_words``.
- Witness: `test_n1c_word_print_native_matches_vm` — prints **300, 1000, 65536, 150476** vs Python VM.
- Still Python-staged AOT; not C1 driver native / not zero-Python (module slice → **N1d**).

## 2026-08-11 — N1b AOT high linear address window (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): PT_LOAD `memsz` covers **2 MiB** VM-linear space (BSS); `build_vm_linear_image` + `vm_plants` for pack_base/scratch-scale static; `emit_load_imm_wide` (k25000 ADD_IMM chain); AArch64 wide `ADD_IMM` (>4095).
- Witness: `test_n1b_high_linear_addr_native_matches_vm` — peek **150476** + **1572864**, print **59** vs Python VM.
- Still Python-staged AOT; not C1 driver native / not zero-Python / not word-print (→ **N1c**).

## 2026-08-11 — N1a AOT static_data + bump SYS_ALLOC (native wedge)

- [`aot_compiler.py`](../src/language_x/vm/aot_compiler.py): embed LXB inst mirror + `static_data` at `vm_linear_base`; bump `SYS_ALLOC` via `ELF_BUMP_SLOT`; VM-linear LOAD/STORE translate (R12 stack exempt).
- Witness: `test_n1a_static_data_and_bump_alloc_native_matches_vm` — peek static word, two allocs, store/load, print byte **34** vs Python VM.
- Still Python-staged AOT; not C1 driver native / not zero-Python (high-addr window → **N1b**).

## 2026-08-11 — Native / non-Python LXB scout (post-C1x)

- Scout: [`docs/NATIVE_CLOSED_LOOP_SCOUT.md`](docs/NATIVE_CLOSED_LOOP_SCOUT.md).
- AOT execute wedge already real for small LXB; frozen module driver **opcodes** AOT but **semantics** fail (linear addrs, dropped `static_data`, stub `SYS_ALLOC`, 1-byte `SYS_PRINT`).
- Next wedge proposed: **N1a** bump alloc + embed static_data (tiny hand LXB). Not C1-on-native / zero-Python.

## 2026-08-11 — C1x bake pack_base + entry_fid static header

- No runtime scratch+24/+32 plants. `baked_pack_base` = `6*k25000()+rem` (signed-16 LOAD_IMM safe); `static_data` = entry_fid || chars || NUL.
- Rebuild: [`tooling/build_module_closed_loop_driver.py`](tooling/build_module_closed_loop_driver.py). Wedge **82** words. C1 still **30938**.
- Still host: attach subject bytes + Python LXBVM. Not zero-Python.

## 2026-08-11 — C1w frozen module closed-loop driver + floor audit

- Audit: C1a–C1v wedges (22) + F11a–d (5) green locally; full C1 **30938** remains flex-gated. Doc definition updated for C1v static_data.
- C1w: [`y0c_module_closed_loop.lxb`](bootstrap/y0/artifacts/y0c_module_closed_loop.lxb); runtime later gained C1x header (no pack_base/entry scratch plants).
- Build: [`tooling/build_module_closed_loop_driver.py`](tooling/build_module_closed_loop_driver.py). Wedge **82** words. Not zero-Python.

## 2026-08-11 — C1v peel post-load ASCII plant (LXB static_data)

- Module pipeline embeds subject char-word blob in LXB `static_data`; plants pack_base at scratch+24; no `plant_ascii_char_words`.
- Y `init_parse_planted` uses pack_base + C1u NUL-scan. Wedge [`closed_loop_wedge_c1v.ly`](bootstrap/y0/closed_loop_wedge_c1v.ly) **82** words. C1 still **30938**.
- Still planted: pack_base. Host still stages driver. Not zero-Python / driver retirement.

## 2026-08-10 — C1u peel host `src_end` (Y chunked NUL-scan)

- `plant_ascii_char_words` wrote trailing NUL; module pipeline dropped `plant_parse_src_end` (superseded for ASCII plant by C1v).
- Y `init_parse_planted` uses coarse stride 4096 + fine step 8 (char-by-char recursion corrupted subject via stack).
- Wedge [`closed_loop_wedge_c1u.ly`](bootstrap/y0/closed_loop_wedge_c1u.ly) **82** words. C1 still **30938** on flex.
- Still planted (as of C1u): ASCII+NUL. Host still stages driver. Not ASCII peel / zero-Python.

## 2026-08-10 — Floor 11 declared LX-in-Y subset sealed

- F11a–F11d wedges + host Lark fingerprint join; stub `Num(42)` path retired.
- Parser: [`bootstrap/y0/lx_parser.ly`](bootstrap/y0/lx_parser.ly); witness [`tests/test_lx_in_y_self_host.py`](tests/test_lx_in_y_self_host.py).
- Still host-staged ASCII/driver. Not full grammar / zero-Python / Forge-in-Y / **H4**.
- Prior rung: **C1t** ctor-table peel (Y `scan_ctor_table`); C1 still **30938**.

## 2026-08-10 — C1t peel host Expr ctor table (Y scan)

- Under dual-surface subjects, Y `scan_ctor_table` fills scratch@2000 + mode@1960; module pipeline no longer calls `plant_y0cg_ctor_table`.
- Wedge: [`closed_loop_wedge_c1t.ly`](bootstrap/y0/closed_loop_wedge_c1t.ly) dual Num/HNum match; **82** words. C1 still **30938**.
- Still planted: ASCII, `src_end`. Host still stages driver. Floor 11 entry criteria met for wedge climb (not stub claim).

## 2026-08-10 — Reconcile C1a–C1r + seal full C1 + C1s fn-reg peel

- Merged flex C1a–C1r ID scheme onto `main` with ladder sealed full C1 (**30938** words; src@1e6 / scratch@1.5e6).
- **C1s:** Y `scan_fn_registry` fills scratch@4600; host `plant_y0cg_fn_registry` dropped from module pipeline. Wedge **88** words. C1p remains named `let v`.
- Still planted: ASCII, `src_end`, Expr ctor table + mode. Host still stages driver. Not Floor 11.

## 2026-08-09 — C1d/C1e poke + fixed Num/Add match (same-bytes on flex)

- C1d: [`closed_loop_wedge_c1d.ly`](bootstrap/y0/closed_loop_wedge_c1d.ly) poke+peek — **67 words**.
- C1e: [`closed_loop_wedge_c1e.ly`](bootstrap/y0/closed_loop_wedge_c1e.ly) type-skip + fixed Num/Add → Peek chains; poke-planted heap (avoid Num@0→HNum) — **102 words**.
- Hold Floor 11; full `y0_codegen.ly` closed-loop still open.

## 2026-08-09 — C1c closed-loop peek wedge (same-bytes; name-join not HPeek pad)

- Wedge: [`bootstrap/y0/closed_loop_wedge_c1c.ly`](bootstrap/y0/closed_loop_wedge_c1c.ly) — `peek(base, lit)` → `Peek`.
- Alignment: host bytecode ADT registry **last-wins by constructor name**; pad-to-`HPeek` rejected (`HPeek` ≠ `Peek` emit).
- Witness: **50 words** (`test_closed_loop_wedge_c1c_peek_ly_bytes_match_clay_to_ir`). Next: poke / ADT match. Hold Floor 11.

## 2026-08-09 — C1b closed-loop match 0/1 wedge (same-bytes on flex)

- Wedge: [`bootstrap/y0/closed_loop_wedge_c1b.ly`](bootstrap/y0/closed_loop_wedge_c1b.ly) — `match` with literal 0/1 arms → `If` (same desugar as `clay_to_ir`).
- `y0_parse_expr.ly`: keyword `match` + brace arms; stays in Expr tags 0..12 (`H*` prefix).
- Witness: **54 words** bit-match (`test_closed_loop_wedge_c1b_match_ly_bytes_match_clay_to_ir`).
- Still open for C1: `peek`/`type` ADT tag-alignment; full `y0_codegen.ly`. Hold Floor 11.

## 2026-08-09 — C1a closed-loop clay wedge (same-bytes on flex)

- Wedge: [`bootstrap/y0/closed_loop_wedge.ly`](bootstrap/y0/closed_loop_wedge.ly) (f0 + `main`, `: Int`, `//` comments).
- `y0_parse_expr.ly`: skip `//`; optional `: Int`; `fn main` → fid 1.
- Witness: planted wedge bytes → module parse→compile **59 words** bit-match `clay_to_ir` (`test_closed_loop_wedge_ly_bytes_match_clay_to_ir`).
- Checkpoint map: [`docs/CLOSED_LOOP_C1.md`](docs/CLOSED_LOOP_C1.md). **Not** full `y0_codegen.ly` closed-loop; hold Floor 11.

## 2026-08-08 — plant-driver compiler-image S1==S0 on flex

- Local runner: [`tooling/build_codegen_fixed_point_local.py`](tooling/build_codegen_fixed_point_local.py) via `skylang_flex_run` (8 OCPU).
- Seal: [`bootstrap/y0/artifacts/fixed_point_meta.json`](bootstrap/y0/artifacts/fixed_point_meta.json) — S0=S1=**30976** words (**+1792** headroom); `secs_s0≈94`, `secs_s1≈152`.
- Pytest: `test_plant_driver_fixed_point_meta_sealed` (artifact seal; heavy recompute is the local script).
- Honesty: **compiler-image** plant-driver fixed-point landed. Still **not** closed-loop `.ly` text / zero-Python / Floor 11. Modal unused.

## 2026-08-08 — frozen seeds rebuilt on flex (no Modal)

- Local builder: [`tooling/build_codegen_seed_local.py`](tooling/build_codegen_seed_local.py) via `skylang_flex_run` (8 OCPU).
- `meta.json`: Call3 **31649** (+1119); plant **30976** (+1792); Call3 dump match 68/68; seed suite green.
- SkyLang heavy emit default is now flex, not Modal. Hold Floor 11 / plant-driver closed-loop.

## 2026-08-08 — CALL-PC reclaim via one-liner / forwarder deletes (no Modal)

- `y0_codegen.ly`: delete thin forwarders (`emit_bin_{add,sub,eq,lt}`, `emit_var/arg_move`→`emit_reg_move`, `print_move_r5_from_r0`→`print_move_r5_from_rs(0)`, halloc nest, `emit_fns_after`/`size_fns_cons`/`pc_add_fn`, call-epilogue `print_call` nest).
- **Avoided:** shared `print_imm_rd` (EncI rd ladder grew subject ~+44). No EncIDyn both-rd+rs. No clay_to_ir widen.
- Local flex measure (Call3 witness self-apply path): subject **31649** words (**+1119** int16 headroom); was HEAD **32483** / **+285** (−834 words).
- Frozen seeds rebuilt on flex in the entry above. Not claiming plant-driver S1==S0 or closed-loop `.ly`. Hold Floor 11.

## 2026-08-08 — parse→compile Eq/Lt + nested If + module Call0/Call3

- Expr joins: bare `==` / `<`, nested `if`, `a0 == 0` / `a0 < 22`.
- Module joins: Call0 and Call3 with real `Fns` (stable CALL PCs).
- Flex workhorse pipe used for seed suite; hold Floor 11 / Modal plant-driver.

## 2026-08-08 — parse→compile Call/Arg/Let/Var + module Call1/Call2 joins

- Expr joins: `Arg`/`Var`/`Let`/`return`/`Call0`/`Call3` word-match primary.
- Module joins: Call1/Call2 fixtures via `run_y0_self_host_module_pipeline_words` (stable CALL PCs with real `Fns`).
- Honesty: bare `Call1`/`Call2` under `P(body)` fake-Ctx are **not** claimed (CALL imm depends on heap layout).

## 2026-08-08 — parse→compile join widen (If/Eq/Lt + left-assoc); Modal spend pause

- Extended `_PARSE_COMPILE_JOIN`: left-assoc `1+2+3` / `100-50-8`, paren Sub, `if`/`==`/`<` (+ nested Add).
- **Blocked:** full plant-driver S0(IR(S0)) Modal scout — workspace spend limit. Corridor claim still local-green; resume Modal when budget allows.

## 2026-08-08 — CALL-PC ≥1k + Call3 corridor S0(IR(S0)) + parse→compile widen

- **R1:** Codegen subject shrink (alias `*_set`, native fill share, forwarder delete, `native_fnil` fold). Modal Call3 self-apply: **31739** words, **+1029** int16 headroom; dump match 68/68.
- **R2:** Rebuilt frozen seeds; current `meta.json`: Call3 **32483** / **+285**, plant **31810** / **+958** (later join/codegen edits grew seeds vs the R1 live peak). `tests/test_y0_codegen_seed.py` green locally.
- **R3:** Thin Call3 corridor fixed-point witnessed — primary == call3-seed == plant-seed (`test_call3_corridor_s0_ir_s0_fixed_point`). Generic `plant_prog_ctor` for ctor strings. Optional full plant-driver Modal: `tooling/modal_codegen_fixed_point.py` (not required for corridor claim; spend-blocked as of cutover).
- **R4:** Parse→compile join suite beyond `20+22` (`50-8`, `(1+2)+3`, `42`).
- Hold Floor 11. Still not closed-loop `.ly` text / zero-Python / full compiler-image S1==S0.

---


## 2026-08-07 — frozen codegen seed + plant-IR + parse→compile join

- Modal build: [`tooling/modal_build_codegen_seed.py`](tooling/modal_build_codegen_seed.py) → [`bootstrap/y0/artifacts/`](bootstrap/y0/artifacts/) `y0c_codegen_call3.lxb` + `y0c_codegen_plant.lxb`.
- `y0_codegen.ly`: `plant_slot()` (225000) + `compile_planted()`; host plants Call3 Prog ADT (`plant_call3_witness_prog`).
- Witnesses: [`tests/test_y0_codegen_seed.py`](tests/test_y0_codegen_seed.py) — run-from-seed and plant-IR dump match (68 words) **without** re-`clay_to_ir` of codegen; parse→compile `20+22` words match primary Add.
- Honesty: building seeds still host/Modal; not S1==S0 fixed-point; hold Floor 11.

---

## 2026-08-07 — dual-surface Call0–3 / Peek codegen self-apply (Modal)

- Climb: Arg/Call1 → Call2 → Peek → pack-share shrink → **Call3** (`5a0e778`).
- clay_to_ir dual-surface: plain Num…Call3/Peek/P/M/F*/C → `native_*` when Num+HNum and Num tag ≠ 0.
- Call3: clay `Let(set_emit_ctx(a2), Call3(native_call3, fid, a0, a1))`; `native_call3` parks `a1` in tag (like Call2) and stores `a2` from ctx; reuses `native_tri_tail`.
- Shrink that unlocked Call3: alias HPeek/HCall2 packs + share `emit_halloc_tag_fid` (`57f9c03`); avoid bulk Call0 `print(enc_i)` helpers (they grew the subject).
- Modal witness (`tooling/modal_codegen_self_apply.py`): Call3 module dump **match 68/68**, subject **~32318** words (**+450** headroom). Thin lock green.
- Hold Floor 11. Next: more subject-word reclaim (target ≥~1k) and/or parse→compile honesty — not Floor 11.

---

## 2026-08-07 — codegen CALL-PC reclaim + dual-surface native ADT

- Slimmed `native_*` + inlined `emit_htag1` wrappers → subject **32413** words (**+355** headroom).
- clay_to_ir dual-surface (`Num` tag ≠ 0 → `native_num`/`native_add`/`native_p`).
- At this point Modal still **got_n=4** (finish only); later fixed by fuller dual-surface + Call climb (see entry above).
- Runner: `tooling/modal_codegen_self_apply.py`. Hold Floor 11.

---

## 2026-08-07 — codegen self-apply diagnosis (loop tick)

- Prior `SYS_ASSERT 3` was a misread: `run_y0_self_host_pipeline_words` is parse+codegen, not meta-self-apply.
- True path: `clay_to_ir(codegen+Add main)` → host `y0c` meta-emit → run subject. Modal-class (~2 min emit).
- Dual-surface bug: `Num`/`Add`/`P` → `H*` (IR tags 0/1) but codegen ADT `Num`/`Add` are tags 13/14 → only `finish`’s 4 words. Fix: `native_*` scratch ADT + clay_to_ir dual-surface (`Num` tag ≠ 0).
- After helpers: subject CALL hits int16 overflow (`CALL target -32748`). Next: shrink subject words below 32768, then re-run Modal witness.
- Runner: `tooling/modal_codegen_self_apply.py`. Hold Floor 11.

---

## 2026-08-07 — full y0_codegen clay_to_ir under thin lock

- Split/inline peeks + tag curry so every fn in `y0_codegen.ly` is Call0–3 / ≤3 locals/params (**242/242**).
- Witness: `test_m6g_y0_codegen_thin_lock_clay_to_ir` (replaces arity-blocked sentinel). Host emit still matches.
- Full codegen **self-apply** not yet (pipeline `SYS_ASSERT` 3). Hold Floor 11; next: debug self-apply or parse→compile.

---

## 2026-08-07 — print_halloc(sz) + codegen push/save thin-split (loop tick)

- Heap: unify `print_halloc16/24/32/40` → `print_halloc(sz)` (~31 376 words / ~1 392 headroom).
- Codegen: helper-split `push_reg`/`pop_reg`/`save_cross_call`/`restore_cross_call` like heap (clay_to_ir-clean); full file still blocked (Call4 / 4-param / locals). Fail count 96→92.
- Hold Floor 11; next: more codegen arity/local splits or Call3 desugar of Call4 sites.

---

## 2026-08-07 — dynamic enc_i clay_to_ir + push_reg/pop_reg shrink

- `clay_to_ir`: one dynamic EncI rd **or** rs via Eq/If → literal EncI arms (regs 0..12).
- Heap: `print_move_r5_from` / `push_reg` / `pop_reg`; drop per-reg push/pop/move helpers.
- CALL-PC: **~31 407** words (**~1 361** headroom). Witnesses: host-diff + B-n self-apply + ladder unit tests.
- Still hold Floor 11; next: more shrink or thin steps toward `y0_codegen` under lock.

---

## 2026-08-07 — CALL-PC shrink (dedupe + dispatch inline) + multi-agent split

- Heap: collapse duplicate move/alloc helpers; inline one-liner H* dispatch wrappers → subject **~31 812** words (**~956** headroom, was ~251).
- Agent B: x86_64 reg-offset LOAD/STORE AOT wedge (`12970b1`). Agent C: [`docs/CALL_PC_SHRINK_SCOUT.md`](docs/CALL_PC_SHRINK_SCOUT.md).
- Hold Floor 11 / Forge-in-Y; next shrink candidate remains dynamic `enc_i` rd/rs in clay_to_ir.

---

## 2026-08-07 — Native AOT: x86_64 reg-offset STORE/LOAD (execute wedge)

- x86 AOT LOAD/STORE now match VM reg-offset (`[base+index]` via SIB); was silently treating index as 0.
- Witness: `test_store_load_reg_offset_spill_*` + x86 SIB encoding check; fib no longer AArch64-only skip.
- Still **H2+** (staging/AOT host); no Floor 11 / zero-Python claim.

---

## 2026-08-07 — M7d-e make_m + let/return parse witnesses (loop tick)

- Dynamic module entry via `make_m` literal ladder; host+`via_y0c` witnesses for `let`/`return` stmt slice.
- Heap CALL-PC still ~251 headroom after B-n — no deeper H*.

---

## 2026-08-07 — M7d parse widen self-apply restore (loop tick)

- Unblocked `clay_to_ir` on widened `y0_parse_expr.ly`: ≤3-local helper splits; `make_let`/`make_f` literal ladders; temporary `M(0,…)`.
- Witness: **51/51** `tests/test_y0_parse_expr.py` (host + `via_y0c`). Prefer more parse honesty / shrink over deeper H*.

---

## 2026-08-07 — M6g-B-n HHHHNumDyn (loop tick)

- Heap tag **51=HHHHNumDyn** + codegen `HHHHHNumDyn`; host-diff + thin self-apply (~404 words headroom before).

---

## 2026-08-06 — M6g-B-m HHHPoke (loop tick)

- Collapsed HPoke/HHPoke into tagged pack; landed heap **tag 50=HHHPoke** + `HHHHPoke` meta (~404 words headroom after).

---

## 2026-08-06 — M6g-B-l HHHAssert (loop tick)

- Heap tag **49=HHHAssert** + codegen `HHHHAssert`; host-diff + thin self-apply (~449 words headroom before landing).

---

## 2026-08-06 — M6g-B-k HHF* (loop resume)

- Heap tags **46–48 = HHF / HHFnil / HHFcons** + codegen `HHHF*`; tagged share with HF*; host-diff + thin self-apply green.

---

## 2026-08-06 — M6g-B-j HHHNumDyn (loop tick)

- Heap tag **45=HHHNumDyn** + codegen `HHHHNumDyn`; host-diff + thin self-apply green (~1.1k CALL-PC headroom before landing).

---

## 2026-08-06 — CALL-PC shrink + M6g-B-i HHPoke

- Collapsed HAdd/HSub into `emit_hbin2`; HHAssert shares tagged pack/fill — self-apply **~31k** words (~1.7k headroom).
- First HHPoke attempt exceeded int16 CALL (33 242); after shrink, **tag 44=HHPoke** + `HHHPoke` meta landed with host-diff + thin self-apply.

---

## 2026-08-06 — Native CALL/RET AOT + M6g-B-h HHAssert

### Execute wedge widen

- Fixed missing **CALL relocation** (prior hang: `bl #0` / absolute 0).
- AArch64 CALL/RET now **VM-faithful** (push/pop return on x12; nested-safe); seed x12 to ELF stack top.
- Reg-offset LOAD/STORE on AArch64 for recursive fib witness.
- Witnesses: `test_call_ret_*`, `test_nested_call_*`, `test_multi_sys_print_*`, `test_recursive_fib_*` in `tests/test_wedge_native_aot.py`.

### Thin Clay: M6g-B-h

- Heap tag **43=HHAssert** (emits HAssert cell tag 40); codegen `HHHAssert`; clay_to_ir `HHAssert`→`HHHAssert`.
- Host-diff + thin self-apply green; full `y0_codegen` still arity-blocked.

---

## 2026-08-06 — Native AOT exec wedge-shrink (H2+)

### Decision / landing

Shrink the **execute** side of the self-host wedge: LXB produced by the Y self-host pipeline (e.g. `20+22` → 8 words) is AOT-compiled to ELF and **exec’d by the OS** without Python `VirtualMachine`. Witness: `tests/test_wedge_native_aot.py` (VM stdout int == native stdout byte).

### Still Python (honesty)

- Staging the self-host compiler (`y0_parse_expr` + `y0_codegen` inside LXBVM)  
- AOT translator (`aot_compiler.py`)  
- Loom / Forge / CLI  

### Why this rung

Bytecode self-apply was already real; the skeptic question was “who runs the bytes?” For these fixtures the answer is now **the kernel**, not CPython — while admitting the compiler that *emitted* those bytes still booted under Python.

---

## 2026-08-06 — Canonical repo = `skylang`; altitude honesty

### Decisions

1. **Sole active repository:** [`connerkup/skylang`](https://github.com/connerkup/skylang). Canonical repository (originally incubated privately before public `v1.3.0` launch).
2. **Archive `language_x`:** GitHub archive + frozen local snapshot. Studio demos / `.agents/` remain there for reference only — **no split development**.
3. **Cut docs to TCB reality:** Phase 6 is *not* “fully complete”; Floor 11 LX-in-Y is a stub; install surface is Python host.
4. **Altitude bands (H0–H4):** Documented in [`docs/TCB_AND_SELF_HOST_ALTITUDE.md`](docs/TCB_AND_SELF_HOST_ALTITUDE.md). Highest witnessed self-host band is **H2** (thin `y0_heap` self-apply still via Python LXBVM). Nothing is zero-Python / fully self-hosted yet.
5. **Contributor onboarding:** venv + `pip install -e ".[dev]"` + `language-x` CLI; real CI (no fake honesty print).

### Why

Invitees and future work needed one clean tree. The incubator had accumulated `.agents/` swarm files, Studio PNG weight, and marketing altitude (“All The Way Down”, “zero Python”) ahead of the witnessed climb. Skyscraper honesty required separating product demos from the load-bearing TCB and saying so in-repo.

### Commits (this repo)

- `e39ec9b` initial curated export  
- `1a18e0a` / `839da4b` (incubator) honesty doc cut  
- `7476f73` sole-active-repo declaration  
- `2fe51d4` TCB vs self-host altitude map  

---

## 2026-08 (late July → early Aug) — Branding + Studio product surface *(archived incubator)*

### What landed (historical)

- Brand triad named **SkyLang** = **Loom (X)** / **Clay (Y)** / **Forge (Z)**.
- Marketing + Cloudflare deploy toward `skylang.dev`; Studio playground (hot compile UI, progressive craftsman tabs, Airbnb-style demo SPA, Playwright E2E).
- Narrative invariants: “All The Way Down”, “zero direct HTML edits”, Node/Loom build wrappers.

### Honesty note (recorded 2026-08-06)

Much of this surface is **H4 / demo orchestration**. Some build scripts still `cp` hand-authored HTML while claiming Loom emission. Useful product direction; **not** a proof that the host was retired. Frozen under archived `language_x/demos/`.

### Decisions from this era that still stand

- Keep product naming Loom / Clay / Forge.
- Web / Studio may exist, but claims must track [`TCB_AND_SELF_HOST_ALTITUDE.md`](docs/TCB_AND_SELF_HOST_ALTITUDE.md).

---

## 2026-07-29 → 2026-08 — Triad + Y0 climb + Forge *(archived incubator)*

### Language Y host + Y0 bootstrap

- **`0ac9ccd`** — Land Language Y host stack and Y0 bootstrap through **M6e self-apply**.
- Progress through **M6f** heap-tag / meta-compile; **M6g-A** ADT-match desugar; **M6g-B thin** path grows `y0_heap` toward codegen parity.
- **User-locked thin lock:** Call0–3 / ≤3 locals-params. **Call4 / IR fattening rejected** (fat spike archived as rejected).
- Self-host artifact = `y0_heap.ly`; host artifact = `y0_codegen.ly` (full thin self-host of codegen still **arity-blocked**).
- **M7** thin Y expr parse-in-Y (+ self-apply slice).
- **Floor 11** `lx_parser.ly` + test landed — later honesty pass: **stub only** (keyword first chars; test hardcodes `Num(42)`).

### Language Z (Forge)

- Parser, `z_to_y` lowering, patch engine, red-team suite (`0dcacfa`, `8f96637`, …).
- Remains **host-lowered** (H0), not self-hosted.

### Emitters / boundaries / challenges

- Universal Y→Z emitters (JS/TS/Python/Rust/C99/C++/WAT).
- Craftsman patches; membrane SMT / cyclic-graph & DSP mitigations via handle stores & frame ticks.
- Extraction / lowering challenges against exogenous C++ (Box2D, EnTT, physics demos) — stress tests on the host pipeline.

### Normative docs locked in this era

- Skyscraper thesis + **BOOTSTRAP_V0.1** (explicit: host still parses/runs Y; this is **not** throw-away-Python).
- Skyscraper honesty posture: not a race to the top or the bottom; earn each nesting.

---

## 2026-07-25 — Language X draft toolchain *(archived incubator)*

Initial `language_x` repo (`bbb116f` and follow-ons):

- Draft SPEC v0.1 closed core (`system` / `entity` / `invariant` / `store` / `stream` / `contract`).
- Fail-closed emission; execution-validated emissions.
- **Regex parser → conflict-free Lark LALR** (`c640373`) — lasting foundation.
- WorldDiff compare/merge; numeric tower so proofs transfer; vocabulary envelope / doctrine.
- Guarantee boundary stance; proof vs execution claim split; mechanism kernel grounding.
- Declare-the-bound sieve; `invoke` as baby step; variant-bounded while design (orchestrator-first).
- Foreign surfaces v0.2 (CSS round-trip).

### Decisions from this era that still stand

- Deterministic compile/verify/emit; generative AI (if any) grammar-bound only.
- Fail-closed gates over “emit anyway.”
- User owns language design (semantics, guarantee vocabulary, emission targets); agents surface open choices.
- Hold: expanding guarantee vocabulary; NL→Loom GCD until parser/semantics solid.
- Open: `view` / frontend emission target shape.

---

## ~2026-07 (pre-repo → first commits) — Conceptualizing Language X

Before `bbb116f` landed the draft toolchain, the problem was framed as **Software Engineering 3.0**: one executable specification that unifies domain state, contracts, storage, events, and (later) surfaces — with generative help confined to grammar-shaped drafting, never to unverified emission.

### Core conceptual bets (still load-bearing)

1. **Specification space vs mechanistic space** — Craftsmen author intent and guarantees; the compiler collapses edge-case explosion into deterministic artifacts. DoF is about *admissible worlds under guarantees*, not missing syntax checklists.
2. **Fail-closed proof path** — Claims must not outrun declarations (guarantee boundary / “declare-the-bound” sieve). No decorative guarantees.
3. **Closed core + open boundary** — `system` / `entity` / `invariant` / `store` / `stream` / `contract` as closed core; `seam` / `stitch` / `invoke` / `patch` as craftsman boundary vocabulary (textile/joinery metaphors — see [`docs/CRAFT_METAPHORS_V0.1.md`](docs/CRAFT_METAPHORS_V0.1.md)).
4. **Progressive typing** — Novice default stays solver-safe; craftsman levels unlock `@unsafe` / patches deliberately, not by accident.
5. **Need for a verified lower stack** — Sprawl crisis → Skyscraper Thesis: Loom above Clay (later Forge), linearized bootstrap instead of an unverified tower of C/C++/Rust runtimes ([`docs/SKYSCRAPER_THESIS_V0.1.md`](docs/SKYSCRAPER_THESIS_V0.1.md)).

### Naming that grew out of the concept

| Metaphor | Role |
|---|---|
| **Loom** | Structural weave — invariants that must not break |
| **Clay** | Malleable algorithms / self-host micro-kernel (sculpt where theorems don’t fit) |
| **Forge** (later) | Hand laser — MMIO, regions, precision systems code |
| **Seam / stitch** | Where open execution meets closed proof |

The first repo commits were the *materialization* of this design stance, not the invention of it.

---

## Origin — Loss of craftsmanship in SWE (conversations with friends)

### The conversation

SkyLang’s root is not a framework race. It started in **conversations with friends — notably Michael and Gabe** — about what was happening to software engineering as a craft:

- **Deprecation of craft:** AI swarms and boilerplate generators flood repos with opaque, unverified bulk. Engineers become reviewers of sludge instead of authors of structure.
- **Loss of agency:** Ceremony-heavy stacks (slow builds, sprawling toolchains, framework churn) make it hard to *feel* the medium — prototyping basic ideas or writing a tight loop feels like paperwork.
- **Sprawl without a proof path:** Millions of lines of unverified runtime/compiler substrate under every app; one silent bug can poison the whole tower.

The shared itch: **mastery and sovereignty for human craftsmen**, not replacement by unguided automation — and not nostalgia for suffering. Power tools that make hand-authored systems *faster, cleaner, and mathematically surer*.

### The answer that became the stack

Recorded later as the craftsman / human-sovereignty stance (manifesto era notes):

1. **Rapid horizontal prototyping by hand** — Express a whole system in Loom without needing an AI to vomit 5k lines of boilerplate.
2. **Mathematical assurance as the craftsman’s shield** — Z3 fail-closed proofs so confidence isn’t vibes or test roulette alone.
3. **Direct hand-forged control when needed** — Forge/patches for the sculpture work (games loops, MMIO, arenas) without tearing the loom.

AI’s place in that picture: **pair / exoskeleton under the craftsman**, constrained by the same gates — not an out-of-loop swarm that owns the codebase.

### Why this still matters for collaborators

Every honesty cut (H-bands, archive of demo altitude, thin lock) is downstream of that origin: **do not fake craft with altitude theater**. The stack exists so a solo craftsman (or a small invited circle) can build “software cities” with intent, proof, and hand precision — and say accurately how much of the tower is load-bearing today.

---

## Standing invariants (carry forward)

| Invariant | Note |
|---|---|
| Craft / human sovereignty | Origin: mastery over unguided swarm boilerplate |
| SkyLang ≠ world-model / ML runtimes | Separate systems; no conflation |
| SkyLang ≠ LLM | Deterministic TCB; AI as constrained pair, not owner |
| Skyscraper honesty | Witnessed rungs only (H-bands) |
| Thin Y lock | ≤3 params; no Call4 without maintainer decision |
| Single active repo | `skylang` only |
| Python host install | Until a witnessed host-retirement rung |

---

## How to extend this log

Add a dated section at the **top** when you:

- Land a new Y0 rung or change altitude bands  
- Change install/TCB story  
- Make a user-locked design decision  
- Cut or restore product surfaces into this repo  

Keep entries short: **decision → why → evidence (tests/commits)**.
