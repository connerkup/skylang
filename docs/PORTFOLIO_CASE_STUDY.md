# Case Study: SkyLang ("The Laser Forge")

**Author:** Conner Kupferberg

## 1. The Thesis: Verification Instead of Boilerplate

Modern AI coding assistants have collapsed the marginal cost of writing boilerplate CRUD handlers, SQL schemas, migration scripts, and API glue. The cost did not vanish; it moved downstream into review, integration bugs, silent edge-case regressions, and semantic merge conflicts across fast-moving edits.

SkyLang addresses this shift by letting an engineer author a compact domain specification in Loom (`.lx`) while delegating consistency proofs and deterministic backend emission to a verification-first compiler (`src/skylang/`). Rather than trying to verify arbitrary Turing-complete application code, SkyLang restricts its closed core to a decidable quantifier-free fragment paired with explicit escape hatches (`seam`, `stitch`, `fabrics`).

Every artifact claim in this case study maps directly to runnable code and passing tests in `connerkup/skylang`.

## 2. Compiler & Verification Pipeline

[`compile_source`](../src/skylang/loom/compile.py) executes five fail-closed gates before writing application artifacts:

1. **LALR(1) Parsing (`strict=True`)** ([`src/skylang/loom/grammar/loom.lark`](../src/skylang/loom/grammar/loom.lark), [`src/skylang/loom/parser.py`](../src/skylang/loom/parser.py)): parses entities, records, stores, streams, contracts, seams, stitches, surfaces, and schema transitions with zero grammar conflicts and source spans excluded from AST equality.
2. **Namespaced Resolution & Progressive Boundary Gate** ([`src/skylang/loom/semantics/resolution.py`](../src/skylang/loom/semantics/resolution.py)): rejects non-relational decorative stores (`LXR003`), enforces bounded `List<T, 1..32>` caps and scalar-only `Optional<T>` (`LXR004`), and halts `@unsafe` or `patch` blocks lacking explicit `seam`/`stitch` boundaries (`LXR010`).
3. **Transition Lowering & Numeric Tower Typechecking** ([`src/skylang/loom/semantics/numeric.py`](../src/skylang/loom/semantics/numeric.py), [`src/skylang/loom/ir/transition.py`](../src/skylang/loom/ir/transition.py)): prevents mixed-scale bugs (`Currency` minor units vs dimensionless `Int` / `Quantity`), enforces read/mutate/save/emit completeness, and typechecks `Optional<T>`, `Timestamp`, and bounded loops.
4. **Capability Gate & Z3 SMT Verification** ([`src/skylang/loom/verify/guarantees.py`](../src/skylang/loom/verify/guarantees.py), [`src/skylang/loom/verify/smt.py`](../src/skylang/loom/verify/smt.py)): checks `Atomic` / `ExactlyOnce` structural prerequisites and submits negated post-invariants plus mechanistic side conditions (overflow, division sign/zero, unguarded `Optional.unwrap`, loop `decreases`) to Z3 with a fail-closed timeout (`10_000 ms`).
5. **Deterministic Target Emission** ([`src/skylang/loom/emitters/`](../src/skylang/loom/emitters/)): produces PostgreSQL DDL + migrations, TypeScript Express/Knex routers (`{router}Execute`), idempotent outbox dispatchers, OpenAPI 3.0.3 specs, Terraform stubs, and bytecode/Wasm images only when every gate passes.

## 3. Mechanistic Semantic Design Highlights

### Exact Numeric Transfer Across Z3, PostgreSQL, and TypeScript

Proofs over ideal mathematical integers or IEEE-754 floats do not transfer to runtime code (`19.99 * 7` is `139.92999999999998` in float64). SkyLang models machine bounds directly:

- `Int` (`int4`) maps identically across `[-2^31, 2^31 - 1]` in Z3, PostgreSQL `INT`, and TypeScript validated integers.
- `Currency` (`NUMERIC(12,2)`) computes strictly in integer minor units in both Z3 and TypeScript (`toMinorUnits` / `fromMinorUnits`), converting to exact decimal strings at the PostgreSQL `pg` boundary.
- `Quantity` covers Medusa-scale counts up to `Number.MAX_SAFE_INTEGER` (`2^53 - 1`) via PostgreSQL `NUMERIC(16,0)` and string-serialized Knex boundaries (`readQuantity` / `writeQuantity`).
- `Timestamp` uses integer epoch milliseconds `[0, 253_402_300_799_999]` (`year 9999`) with `Clock.now()` bound to one symbolic constant `tx_now` per transaction.

This exact numeric transfer is asserted end-to-end against PostgreSQL 16 in [`tests/test_postgres_integration.py`](../tests/test_postgres_integration.py) (`test_money_is_exact_across_the_database_boundary`).

### Admitted Expressiveness Without Undecidability

Guided by [`tooling/envelope/taxonomy.py`](../tooling/envelope/taxonomy.py) (which classifies 54/54 Python ASDL statement/expression nodes and TypeScript AST kinds across decidability and transfer axes), SkyLang admits high-leverage ergonomics while preserving Z3 termination:

- **`Optional<T>`**: encoded as `(is_some: Bool, val: T)` (`Z3Optional`). Unguarded `.unwrap` injects a `SideCondition("optional_unwrap", opt.is_some)` that fails closed unless proved safe by an `ensure opt.isSome` or enclosing `if opt.isSome { ... }`.
- **Branching (`if / else`) & Locals (`let` / `set`)**: SSA path-merging with `ite_sym` and branch-guarded side conditions preserves total decidability without introducing quantifiers.
- **Bounded Folds (`List<T, 1..32>` + `for`)**: unrolling fixed-cap collections in Z3 (`step_guard = idx < length`) avoids inductive loop-invariant synthesis while proving fixed-point sums overflow-free (`test_craftsman_ergonomics.py`).

### WorldDiff: Semantic Merge Over Admissible Worlds

Syntactic three-way merges (`git merge-file`) only see line diffs. [`encode_contract_world`](../src/skylang/loom/verify/symbolic.py) encodes accept-path premises, canonical post-state entity columns, and outbox payloads into Z3 so [`merge_contract_worlds`](../src/skylang/loom/worlds/merge.py) and [`compare_contract_worlds`](../src/skylang/loom/worlds/compare.py) decide semantic compatibility directly.

In [`examples/laser_forge/worlddiff/`](../examples/laser_forge/worlddiff/), `ours.lx` caps authorization amounts at `<= 500.00` near the top of `AuthorizeCharge`, while `theirs.lx` sets a wholesale floor `>= 1000.00` further down. `git merge-file` exits `0` with no conflicts, silently creating a dead policy contract. `skylang merge` returns `exclusive` and prints a witness violating compatibility.

### Verified Database Schema Evolution

`transition` declarations verify `PreInvariants /\ BackfillExprs => PostInvariants` in Z3 before [`emit_transition_sql`](../src/skylang/loom/emitters/sql.py) generates transactional PostgreSQL DDL (`BEGIN ... ALTER TABLE ... ADD COLUMN ... UPDATE ... SET NOT NULL ... ADD CONSTRAINT ... COMMIT`). Safe evolutions generate ready-to-apply SQL under `migrations/`; unsafe backfills fail closed (`LXV001`) with zero emitted DDL ([`tests/test_transition_verification.py`](../tests/test_transition_verification.py)).

## 4. Benchmarks & Empirical Verification

1. **Golden Medusa Kernel ([`examples/golden_medusa/golden.lx`](../examples/golden_medusa/golden.lx))**: models pinned `medusajs/medusa` `v2.18.0` inventory reservation and order placement (`ReserveStock` + bounded 20-item `PlaceOrder`), covering soft-delete timestamps, conditional backorder checks, and exact money folds (`39/141` oracle model fields mapped by `tooling/golden_scout.py`, keeping remaining unmodeled tax/shipping modules documented honestly as gaps).
2. **Real Execution & Typechecking**: emitted TypeScript compiles cleanly under strict `tsc --noEmit` (`tests/test_typescript_typecheck.py`), executes with full atomic rollback, outbox batch dispatch, idempotency conflict handling, and `seam` loops in Node (`tests/test_behavioral_execution.py` against `tooling/tscheck/memory_runtime.ts`), and is verified against live `postgres:16-alpine` in GitHub Actions CI (`tests/test_postgres_integration.py`, `tests/test_postgres_laser_forge.py`).
3. **Minimal-TCB Research Preservation (Plane A)**: [`bootstrap/y0/`](../bootstrap/y0/) and [`kernel/`](../kernel/) preserve a distinct self-hosting research track (compiling a tiny Clay/Forge subset through an AArch64 native seed without host parsing on the witness path), intentionally isolated from Plane B's production Z3 + PostgreSQL/TypeScript target.

## 5. Honest Tradeoffs & Explicit Limits

- **No unbounded queries (`set_query`) or cross-transaction temporal logic inside closed contracts:** contracts requiring arbitrary dynamic filtering or external HTTP orchestrations must delegate across explicit `seam` / `patch` boundaries.
- **Proof scope vs execution guarantees:** Z3 certifies single-transaction sequential semantics over machine bounds; isolation (`FOR UPDATE`) and crash-recovery idempotency (`lx_contract_executions`, `lx_outbox`) rely on PostgreSQL transactional semantics tested empirically rather than TLA+/linearizability proofs inside Z3.
- **No parity claim with full MedusaJS:** Golden Medusa covers inventory reservation and core order subtotal placement; promotions, tax providers, and shipping calculators remain outside the extracted spine.

## 6. v0.2 Architecture & Helios Grid Control Tower

SkyLang v0.2 unifies the Loom, Forge, and Clay triad under `src/skylang/{loom,forge,clay}` and pairs the compiler with a disk-synced local workbench (`studio/` + `src/skylang/studio_server.py`, strictly outside the TCB):

- **End-to-End Triad Joint**: Loom contracts call verified Forge `.z` compute kernels lowered to Clay `.ly` and compiled to Wasm 1.0 (`ForgeWasmCompiler`), eliminating floating-point drift and off-by-one arithmetic inside embedded runtime binaries (`tests/test_forge_wasm_joint.py`).
- **Multi-File Relational & Auth Core**: `HeliosGridControlTower` (`examples/grid_control_tower/`) spans five `.lx` modules and `packing.z` with `ref<Entity>` foreign keys, `unique` constraints, `principal Actor`, entity/field `policy` obligations, bounded `Db.where(..., limit: N)` queries, canonical lock ordering, SHA-256 `ProofCache`, and `skylang.lock.json` migration gating (`LXM001`).
- **Full-Stack Verification**: verified in CI against `tsc --noEmit`, Node `.wasm` execution (`tests/test_grid_control_tower.py`), live `postgres:16-alpine` with Day-2 verified DDL migrations (`tests/test_postgres_grid_control_tower.py`), and Studio HTTP/SSE end-to-end tests (`tests/test_studio_server.py`).
