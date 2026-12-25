# SkyLang

**A verification-first deterministic compiler, polyglot weaving frame, and browser workbench (Loom / Forge / Clay).**

AI coding tools collapsed the cost of generating boilerplate, shifting the real bottleneck from writing code to trusting what changed: silent integer/float drift, unguarded null dereferences, dropped tenant or role checks, non-conflicting `git merge` bugs, off-by-one arithmetic in compute kernels, and unsafe schema backfills.

SkyLang separates **what must never break** from **how arbitrary or low-level code executes**. You declare invariants, state machines, authorization policies, and atomic contracts in **Loom** (`.lx`), isolate foreign runtimes and systems kernels behind explicit `fabric` / `seam` / `stitch` boundaries (or verified **Forge** `.z` -> **Clay** `.ly` -> WebAssembly 1.0 kernels), check source-bound **E3** proof certificates in zero-dependency Rust/WebAssembly (`skylang-e3`, `skylang-core`, `skylang-wasm`) with Z3 as the automation oracle, and emit verified PostgreSQL, TypeScript, Wasm, and OpenAPI artifacts in one pass.

Status: `v1.7.0` (`main`: `v1.8.0-dev`) · MIT Licensed · Live Browser IDE: [`https://learn.skylang.dev`](https://learn.skylang.dev) · [`Language Spec`](docs/LANGUAGE_SPEC_V1.md) · [`v1.7.0 Release Notes`](docs/V1_7_RELEASE_NOTES.md) · [`Toolchain ADR`](docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md) · [`Benchmarks`](docs/BENCHMARKS.md) · [`CHANGELOG`](CHANGELOG.md) · [`Roadmap`](docs/ROADMAP.md) · Determinism and formal verification only (zero LLMs inside SkyLang).

## At a Glance (Loom `.lx`)

```python
system Treasury:
  dof: 1
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Viewer, Approver)

  entity Account:
    id: UUID
    orgId: UUID
    balance: Currency(USD)
    status: Enum(Active, Frozen)
    transitions status:
      Active -> Frozen
    invariant solvent: balance >= 0.00

  store Db: Relational<Account>
  policy org_approver on Account: actor.orgId == row.orgId && actor.role == Approver

  contract Withdraw(actor: Operator, id: UUID, amount: Currency(USD)):
    guarantee: Atomic
    require amount >= 0.01 && amount <= 10000.00 else "BAD_AMOUNT"
    acct = Db.get(Account, id) else "NOT_FOUND"
    require actor.orgId == acct.orgId && actor.role == Approver else "FORBIDDEN"
    require acct.balance >= amount else "INSUFFICIENT_FUNDS"
    acct.balance = acct.balance - amount
    Db.save(acct)
```

What happens mechanically when you check or build this spec:

- **Zero-Z3 constructive E3 (`skylang-native check` / `skylang check --no-z3` / `learn.skylang.dev`):** proves `solvent` (`interval_bound`), `org_approver` (`ir_policy`), and `non_vacuity.entity` (`ir_non_vacuity`) constructively and emits a source-bound `skylang.proof_cert.v2` certificate (`skylang.contract_ir.v1.4`).
- **Fail-closed falsification (`LXV001`):** dropping `actor.role == Approver` or removing the balance guard halts compilation with a concrete counterexample witness and emits zero code.
- **Verified emission (`skylang build`):** emits PostgreSQL 16 DDL, Express/Knex routers with deadlock-free lock ordering, idempotency + transactional outbox, OpenAPI 3.0.3, typed `client.ts` SDK, and embedded Wasm 1.0 kernels.

## Core Architecture: The Four Product Pillars

SkyLang is built around four unifying ideas ([`AGENTS.md`](AGENTS.md), [`docs/intent/skylang-v0.4-v0.6-north-star.md`](docs/intent/skylang-v0.4-v0.6-north-star.md)):

1. **Loom as a Polyglot Weaving Frame (`fabric`, `seam`, `stitch`):** A Python-esque specification and orchestration frame that weaves multiple target **fabrics** (Forge/Wasm, Python, Rust, Go, C++, TypeScript, SQL; JVM planned) inside one invariant-preserving system. Foreign code stays expressive inside its `fabric` as long as its `seam` boundary and typed ingress crossings (`stitch`) are explicitly declared ([`CRAFT_METAPHORS_V0.1.md`](docs/CRAFT_METAPHORS_V0.1.md), [`STITCH_V0.1.md`](docs/STITCH_V0.1.md)).
2. **Degrees of Freedom (`DoF`) & Verified World Collapse ($W(S)/{\sim_O}$):** A Loom specification defines an admissible space of conforming implementations. A system is ready to ship when open freedom collapses to **`DoF = 1`** (or a declared **$k$-outcome** envelope) via progressive defaults, `system Impl refines Spec` realization modules (`--refines`), `skylang collapse`, or an AI coding agent acting as a verified world-collapser. Contradictory constraints (**`DoF = 0`**, `LXV002`) halt fail-closed with Z3 `unsat_core` conflict diagnosis, and parallel edits merge semantically via `WorldDiff` (`skylang merge`) instead of line-by-line git merges ([`LOGICAL_WORLDS_AND_DOF_V0.1.md`](docs/LOGICAL_WORLDS_AND_DOF_V0.1.md)).
3. **Progressive Typing & Progressive Seams ("a dial, not a cliff"):** Beginners get safe bounded types (`Int`, `Quantity`, `Currency`, `Timestamp`, `Ref<Entity>`, `Optional<T>`, bounded `List<T, N>`, `refine`), automatic invariant/policy/lifecycle proofs, and safe default seams out of the box. When you need full systems freedom, opt in explicitly to **Forge** `.z` -> **Clay** `.ly` -> Wasm 1.0 compute kernels, `unbounded fn` (fuel traps + runtime `ensures` checks), `@infinite`/`@unchecked` seam waivers (`LXV003`), or custom polyglot `fabric` bridges ([`PROGRESSIVE_TYPING_V0.1.md`](docs/PROGRESSIVE_TYPING_V0.1.md)).
4. **Truth by Construction (Tiny Audited E3 Core + Z3 Automation Oracle):** Inspired by Lean's small trusted kernel paired with SMT automation ([`MOUTH_E_Z3_TCB.md`](docs/MOUTH_E_Z3_TCB.md), [`E3_CONTRACT_IR_V1.md`](docs/E3_CONTRACT_IR_V1.md)). Zero-dependency Rust and WebAssembly checkers (`skylang-e3`, `skylang-core`, `skylang-wasm`) verify source-bound `skylang.proof_cert.v2` certificates (`ir_farkas`, `ir_transitions`, `ir_policy`, `interval_bound`) natively and client-side in the browser, while Z3 serves as the push-button automation oracle, counterexample generator, and `WorldDiff` engine outside the product TCB.

## Honest Status: Shipped (`v1.4.0` to `v1.7.0` + `v1.8.0-dev`) vs. Open Milestones

| Track | Status | Scope & Tracking |
|---|---|---|
| **Loom, Z3, WorldDiff, Migrations, Workflows & Verified Screens** | **Shipped (`v1.4.0` to `v1.8.0-dev`)** | Pythonic `.lx` + brace syntax, `record`/`type` ADTs, `Map`/`Duration`, `ref<Entity>`/`policy`/`transitions`/`relation`, Waves 1-5 (`distinct`, `==>`, `if-then-else`, `-x`/`%`, `forall`/`exists`/`sum`/`count`, `xs[i]`, `pairwise` invariants, partial unique indexes, verified `query ... ensures`), `dof`/`refines`/`skylang worlds`/`skylang collapse`, `WorldDiff`, durable PostgreSQL `workflow` sagas (`if/else`, `retry_policy`, JWT hardening), Verified Screens v2 (`mirrors`, `scope`, `collection`, `when`, exhaustive `on reject`, workflow `send`), `error`/`guard` (`uses`), `default principal`, `Text`, `Db.delete` + `contains`/`starts_with`/`in_list`, `cron` + `CreateAppOptions`, `skylang studio` |
| **Forge `.z` -> Clay `.ly` -> Wasm 1.0 (embedded compute fabric)** | **Shipped (`v1.4.0`)** | Inductive `while`/`for` + `forall` + `unbounded fn` fuel traps, composite `record`/`List<T, N>` ABI, dynamic `memory.grow`, browser VM runtime |
| **Zero-Dep Rust TCB, Re-Locked E3 v2 & Browser Academy** | **Shipped (`v1.4.0` to `v1.6.0`)** | `skylang-e3` (re-locked E3 v2 with C2 `ir_non_vacuity`, [#3](https://github.com/connerkup/skylang/issues/3)) + `skylang-core` (20/20 structural parity, multi-file imports `v1.3-5` [#2](https://github.com/connerkup/skylang/issues/2), native LSP) + `skylang-wasm` (virtual file map, Live Run, Forge/Clay) + SkyLang Academy (`learn.skylang.dev`) + 60s interactive demo ([#16](https://github.com/connerkup/skylang/issues/16), [#28](https://github.com/connerkup/skylang/issues/28)) |
| **Agent DX, Semantic Git Merge, Packaging & Benchmarks** | **Shipped (`v1.4.0` to `v1.6.0`)** | `skylang init` & `skylang doctor` ([#4](https://github.com/connerkup/skylang/issues/4)), PyPI/crates.io/Marketplace release automation ([#5](https://github.com/connerkup/skylang/issues/5)), `skylang.dev` landing ([#8](https://github.com/connerkup/skylang/issues/8)), `skylang.repair.v1` + `skylang mcp` ([#10](https://github.com/connerkup/skylang/issues/10)), `skylang git-merge` driver ([#11](https://github.com/connerkup/skylang/issues/11)), `ClearLedger-Crucible`, `AllocVerify`, and `UIVerify` benchmarks ([`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)) |
| **Next Product Milestone: Python Toolchain Retirement (`R1` to `R4`)** | **Active** | Graduate zero-dependency Rust (`skylang-core` + `skylang-e3` + `skylang-emit`) into a single static `skylang` binary with optional external Z3 SMT-LIB2 oracle, retiring Python as a compiler/CLI prerequisite ([`docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md)) |
| **Polyglot Fabric Maturity** | **Shipped core / ongoing** | Effect-safe Python/TypeScript/Rust/Go/C++ fabric adapters and JVM/Java runtime expansion ([#12](https://github.com/connerkup/skylang/issues/12)) |
| **Plane A Research Archive (`Clay Y0 -> ELF`)** | **Formally Archived (`W landed`)** | Historical bare-metal self-host research (`bootstrap/y0/`, `kernel/`); retired as a product goal ([`docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md), [`docs/TCB_MVP.md`](docs/TCB_MVP.md)) |

## Interactive SkyLang Academy (`https://learn.skylang.dev`)

Learn Loom (`.lx`), Forge (`.z`), Clay (`.ly`), and the E3 constructive proof kernel directly in the browser with zero server round-trips: [`https://learn.skylang.dev`](https://learn.skylang.dev) runs `skylang-wasm` (`rust/crates/skylang-wasm/`, compiled to `wasm32-unknown-unknown` with zero external crates) inside the `academy/` React + Vite workbench. Includes 22 guided lessons across 8 tracks (starting from Track 0 *Hello, SkyLang!* through Loom v1.3, Live Run execution, Forge `.z`, and Clay `.ly`) plus a multi-language Sandbox (`6 Loom`, `4 Forge`, `3 Clay` templates) with deterministic Live Run execution.

## Using SkyLang with AI Coding Agents (2-Minute Workflow)

SkyLang acts as a deterministic verification guardrail and verified world-collapser underneath AI coding agents (Claude Code, Cursor, Codex):

1. **Edit with sub-millisecond verification:** Run `skylang lsp --native` (or enable `skylang.useNativeLsp` in `editors/vscode/`) so diagnostics and E3 invariant checks update live while an agent edits `.lx` files.
2. **Collapse & verify:** Run `skylang collapse <dir> --defaults` (if open-DoF) and `skylang check <dir> --require-e3` (or Z3 fallback) before any codegen runs.
3. **Emit & independently verify TCB:** Run `skylang build <dir> --out dist` to emit PostgreSQL 16 migrations, Express server (`/livez`, `/readyz`, `/metrics`, `traceparent`), `Dockerfile`, and `proof_cert.json`, then run the zero-dependency Rust verifier `skylang verify-cert dist/proof_cert.json --native --source <dir>`, which checks that the certificate covers every obligation derived from the source's contract IR. Add `--strict-no-oracle` to refuse any `z3_oracle` entry.

## Zero-Dependency Rust Fast Path (`skylang-verify` & `skylang-native`)

```bash
cargo build --release --manifest-path rust/Cargo.toml --workspace
skylang verify-cert dist/polyglot_control_plane/proof_cert.json --native --source examples/polyglot_control_plane
skylang lsp --native
```

Measured locally on `E3Bench` (Windows, Python 3.11.7 vs `rustc 1.91.1 --release`):

| Mode | Median (ms) | Notes |
|---|---:|---|
| Rust `skylang-native bench` (50 runs) | 0.0521 | Zero-dep `skylang-core` + `skylang-e3` |
| Python E3-only `--no-z3` (3 runs) | 9.96 | ~191x slower than native Rust |
| Python Z3-enabled (3 runs) | 110.72 | ~2,125x slower than native Rust E3 |

## Live Interactive Workbench (`skylang studio`)

Launch the local, disk-synced Laser Forge Workbench against the multi-file **Helios Grid Control Tower** (`examples/grid_control_tower/`):

```bash
git clone https://github.com/connerkup/skylang.git
cd skylang
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

npm --prefix tooling/tscheck ci
npm --prefix studio ci
npm --prefix studio run build

skylang studio examples/grid_control_tower
```

Open `http://127.0.0.1:4173` (or pass `--db-url postgresql://...` / `LX_DATABASE_URL` to run against live PostgreSQL 16 instead of the default transactional in-memory runtime). Inside Studio:

1. **Seven deterministic scenarios:** inspect the clean `01_baseline` Control Tower (`HeliosGridControlTower` across `catalog.lx`, `credit_ledger.lx`, `depot_qc.lx`, `fulfillment.lx`, `main.lx`, and `packing.z`), then trigger five agent-slop traps (`02_slop_qc_and_tenant_bypass` [`LXV001`], `03_slop_forge_offbyone` [`LZF001`], `04_slop_unbackfilled_reserve_floor` [`LXM001`], `06_slop_illegal_lifecycle_jump` [`LXV001` on `transitions.status`], `07_slop_cross_org_relation_bypass` [`LXV001` on `relation.order_org_integrity`]) and one Day-2 schema evolution (`05_day2_verified_migration` -> transactional `0002_addreservefloor.sql`).
2. **Live disk-sync via SSE:** edit `.lx` or `.z` files in the workbench or from an external editor/agent on disk; Studio recompiles incrementally with the SHA-256 `ProofCache` and updates Z3 obligations, WorldDiff results, and `.wasm` outputs live.
3. **Browser-native Triad & Runtime:** evaluate the real compiled `.wasm` binary directly inside the browser (`WebAssembly.Module` + `BigInt64Array` linear-memory marshaling across `pack_crates`, `tier_quote_minor`, `plan_multi_line`, and `unbounded` fuel-trapped `bin_pack_crates`) or cross-check in Node, inspect `index`/`transitions`/`relation` proofs, seed demo data, execute contracts against transactional tables, and inspect `lx_outbox`.

## Three-Minute CLI Showcase

Run the self-contained five-act Laser Forge demo locally (under 25 seconds, zero external services required):

```bash
python examples/laser_forge/run_showcase.py
```

What the five acts demonstrate on real inputs:

1. **Compile and prove** [`FulfillmentCore.lx`](examples/laser_forge/FulfillmentCore.lx): discharges 27 Z3 proof obligations (`unsat` on negated post-invariants and mechanistic side conditions) across structured `record` inputs, a bounded 8-item `for line in lines` fold, `Bool` branch guards, `Optional<Timestamp>` soft suspension, single-transaction `Clock.now()`, and `Atomic, ExactlyOnce` outbox emission.
2. **Catch three classes of AI-slop mechanically (`LXV001`):** dropping a credit-limit guard in an `else` branch, unguarded `.unwrap` on `Optional<Timestamp>`, and removing a loop-item price bound each halt compilation with a concrete Z3 counterexample witness.
3. **WorldDiff catches a silent `git merge-file` bug:** [`worlddiff/`](examples/laser_forge/worlddiff/) applies non-overlapping textual edits where `git merge-file -p` exits `0` with zero textual conflicts, while `skylang merge` proves `exclusive` and `skylang diff` surfaces a concrete conflicting `amount`.
4. **Verified PostgreSQL schema evolution:** [`migration.lx`](examples/laser_forge/migration.lx) proves V1 to V2 invariants hold under backfill and emits transactional `UpgradeCreditLedger.sql`, while a buggy backfill halts with zero SQL emitted.
5. **Deterministic artifact manifest:** prints byte counts and SHA-256 digests for the emitted targets.

## CLI Quickstart

```bash
# Diagnose Python, Z3, Node, Rust/wasm32, native binaries, and PostgreSQL toolchains
skylang doctor

# Scaffold a verified Loom + Forge starter project and verify/build it
skylang init my-ledger
skylang check my-ledger
skylang build my-ledger --out my-ledger/dist

# Check a multi-file project with content-addressed Z3 ProofCache and lockfile verification
skylang check examples/grid_control_tower

# Check a constructive-only file without importing Z3 (E3 Tier 1)
skylang check --no-z3 examples/polyglot_control_plane/ledger.lx

# Enumerate logical worlds & free dimensions via Z3 AllSAT (DoF explorer)
skylang worlds examples/polyglot_control_plane --max-worlds 4

# Independently verify an emitted proof_cert.json against its source, without Z3 (E3 Tier 2)
skylang verify-cert dist/polyglot_control_plane/proof_cert.json --native --source examples/polyglot_control_plane

# Fail closed if any obligation relies on Z3 oracle fallback (reports 8/25 source-bound and 17 on z3_oracle)
skylang check --require-e3 examples/polyglot_control_plane

# Deterministically collapse an open-DoF spec into a verified realization
skylang collapse examples/polyglot_control_plane --plan

# Run the zero-dependency Rust JSON-RPC 2.0 Language Server over stdio (or omit --native for Python)
skylang lsp --native

# Run local benchmarks
python benchmarks/run_benchmarks.py

# Compile a specification into verified backend artifacts
skylang compile examples/laser_forge/FulfillmentCore.lx --out out/fulfillment --no-surfaces

# Snapshot verified project baseline into skylang.lock.json
skylang lock examples/grid_control_tower

# Semantic WorldDiff & schema entailment check against skylang.lock.json
skylang diff --lock examples/grid_control_tower

# Generate and apply a Z3-verified numbered SQL migration
skylang migrate examples/grid_control_tower --apply

# Three-way semantic merge (returns exit 1 with witnesses when exclusive)
skylang merge examples/laser_forge/worlddiff/base.lx examples/laser_forge/worlddiff/ours.lx examples/laser_forge/worlddiff/theirs.lx --contract AuthorizeCharge

# Launch the local disk-synced workbench
skylang studio examples/grid_control_tower

# Emit a standalone runnable Node/Express + PostgreSQL 16 service + typed client.ts SDK + reactive UI
skylang build examples/grid_control_tower --out dist/helios-service
```

Fail-closed compilation: if resolution, capability checks (`guarantees`), surface checks, Forge verification (`LZF001`), or any proof obligation (`LXV001`, `LXE302`, `LXE303`) fails (`sat`, `timeout`, or `unknown`), compilation halts and emits zero application code.

## What SkyLang Verifies and Emits

| Guarantee / Artifact | Implementation | Verification Scope |
|---|---|---|
| Schema DDL, FKs & Indexes | [`src/skylang/loom/emitters/sql.py`](src/skylang/loom/emitters/sql.py) | Topological `ref<Entity>` foreign keys, `unique (...)`, `index (...)` `CREATE INDEX`, `INT`, `NUMERIC(16,0)` (`Quantity`), `NUMERIC(12,2)` (`Currency`), `BOOLEAN`, `TIMESTAMPTZ`, nullable `Optional<T>`, bounded `JSONB` arrays |
| Express + Knex Routers + Outbox | [`src/skylang/loom/emitters/typescript.py`](src/skylang/loom/emitters/typescript.py) | Exported `{Contract}Input`, `Principal` validators, `{router}Execute`, canonical deadlock-free `forUpdate()` lock order, `Db.where` queries, composite `.wasm` linear-memory ABI, `lx_contract_executions` idempotency, `dispatchOutboxBatch` |
| Deployable `skylang build` & SDK | [`src/skylang/build.py`](src/skylang/build.py) & [`src/skylang/ui_emitter.py`](src/skylang/ui_emitter.py) | Runnable `server.ts` (HS256 JWT `Principal` auth, `/livez`, `/readyz`, `/metrics`, W3C `traceparent`, `SIGTERM` drain, `/api/openapi.json`), `migrate.ts`, `outbox_worker.ts`, `workflow_worker.ts`, `Dockerfile`, `docker-compose.yml`, `proof_cert.json`, `wasm/*.wasm`, `client.ts` SDK, and reactive `view` -> Vite/React `ui/` (`LXU001`) |
| Forge -> Clay -> Wasm 1.0 Joint | [`src/skylang/forge/`](src/skylang/forge/) & [`src/skylang/clay/backend/wasm_compiler.py`](src/skylang/clay/backend/wasm_compiler.py) | Dual-mode Turing-complete `.z` kernels: inductive Z3 `while`/`for` (`invariant` + `decreases`), `forall(...)`, `unbounded fn` fuel traps + boundary `ensures` checks (`LZF001`), composite `record`/`List<T, N>` linear-memory ABI, lowered to Clay (`.ly`) and Wasm 1.0 with dynamic `memory.grow` |
| OpenAPI 3.0.3 Spec | [`src/skylang/loom/emitters/openapi.py`](src/skylang/loom/emitters/openapi.py) | Request schemas, `Principal` schemas, `x-ref` annotations, `GET` query routes, `components.schemas` for `record`, `maxItems`, `nullable`, reject-code error enums |
| E3 v2 Certificates & Z3 Oracle | [`rust/crates/skylang-e3/`](rust/crates/skylang-e3/), [`src/skylang/kernel_e3/`](src/skylang/kernel_e3/), [`src/skylang/loom/verify/`](src/skylang/loom/verify/) | Re-locked E3 v2 `skylang.proof_cert.v2` (`Contract IR v1.4`: `ir_farkas`, `ir_transitions`, `ir_policy`, `ir_non_vacuity`, `interval_bound`, `refine`, `Currency`), plus Z3 oracle for cross-entity `relation` preservation, overflow/division, `.unwrap`, loops, and SHA-256 `ProofCache` |
| DoF, Refinement & WorldDiff | [`src/skylang/loom/worlds/`](src/skylang/loom/worlds/) | Top-level `.lx` `import` resolution (`LXP001`), `skylang.lock.json`, `DoF = 0` `unsat_core` (`LXV002`), `system Impl refines Spec` (`LXD001`), `skylang worlds`/`collapse`, 5-way diff (`equivalent`, `narrowed`, `expanded`, `overlapping`, `disjoint`), 3-way merge (`clean` / `exclusive`), `LXM001` migration gating |
| Polyglot Fabrics, Seams & Workflows | [`src/skylang/fabrics/`](src/skylang/fabrics/) & [`examples/multi_fabric_showcase/`](examples/multi_fabric_showcase/main.lx) | Live `on stitch` SSE ingress (`LXS001`), `@infinite`/`@unchecked` waivers (`LXV003`), durable PostgreSQL `workflow` sagas (`FOR UPDATE SKIP LOCKED`, LIFO `compensate`), and polyglot `fabric` bridges (`LXF001`/`LXF002`) |

Honesty note: Z3 proves single-transaction invariant preservation, policy compliance, and arithmetic well-definedness over bounded machine domains. Transaction atomicity (`Atomic`) and idempotent replay (`ExactlyOnce`) are **execution capabilities** enforced by the emitted PostgreSQL/Knex transaction structure and verified empirically in live PostgreSQL 16 and Node integration tests, not Z3 serializability theorems. See [`docs/CLAIM_CATEGORIES_V0.1.md`](docs/CLAIM_CATEGORIES_V0.1.md) and the measured construct ledger in [`envelope/report.json`](envelope/report.json) (13 admitted constructs, 54/54 Python ASDL nodes categorized).

## Monorepo Architecture

SkyLang keeps its verification TCB small and strictly isolated from UI/IDE shells (`studio/` and `academy/` are outside the TCB):

| Layer | Path | Role & Status |
|---|---|---|
| Zero-Dep Rust E3 Checker | `rust/crates/skylang-e3/` | `std`-only SHA-256, canonical JSON, exact Rationals, Contract IR `v1.4` obligation derivation, and all witness verifiers including C2 `ir_non_vacuity` (`skylang-verify`) |
| Zero-Dep Rust Frontend, Prover & LSP | `rust/crates/skylang-core/` | `std`-only Loom brace+indent parser (20/20 structural example parity, fail-closed `LXE303`), constructive E3 prover, and JSON-RPC 2.0 stdio LSP (`skylang-native`) |
| Zero-Dep Rust WebAssembly Compiler | `rust/crates/skylang-wasm/` | `wasm32-unknown-unknown` Loom analyzer, E3 v2 verifier, hover, SQL/TS preview, Live Run Loom interpreter, and Forge `.z` / Clay `.ly` browser compiler + VM |
| SkyLang Academy & Landing Site (Non-TCB) | `academy/`, `site/` | React 18 + Vite interactive browser IDE (`https://learn.skylang.dev`, 22 lessons + 13 Sandbox templates on `skylang_wasm.wasm`) and static `https://skylang.dev` landing page linking directly to GitHub and Academy |
| Loom Frontend, Verifier & Emitters | `src/skylang/loom/` | Reference Lark LALR(1) + Pythonic frontend, multi-file imports, Z3 verifier & `ProofCache`, `DoF`/`WorldDiff`/`Refinement`, SQL/TS/OpenAPI/migration emitters |
| Python Constructive Kernel & Fabrics | `src/skylang/kernel_e3/`, `src/skylang/fabrics/` | Zero-Z3 Python E3 kernel (`<900` LOC checker, `<1000` LOC prover) and pluggable polyglot `FabricAdapter` registry |
| Forge Verified Compute Kernels | `src/skylang/forge/` | `.z` parser, Z3 safe-`i64` verifier (`LZF001`), inductive loops + fuel-trapped `unbounded fn`, Forge-to-Clay lowering |
| Clay (`Y0`) & Minimal-TCB Research | `src/skylang/clay/`, `bootstrap/y0/`, `kernel/` | Wasm 1.0 backend compiler (`ForgeWasmCompiler`) plus preserved Plane A self-hosting research (`W landed`, explicit locks in [`docs/TCB_MVP.md`](docs/TCB_MVP.md)) |
| Studio Workbench & VS Code Extension | `studio/`, `src/skylang/studio_server.py`, `editors/vscode/` | Local disk-synced HTTP/SSE workbench and TypeScript VS Code extension supporting both Python and `--native` Rust LSPs |
| Examples & Verification Harnesses | `examples/`, `tooling/tscheck/`, `tests/` | `polyglot_control_plane`, `grid_control_tower`, `multi_fabric_showcase`, `laser_forge`, `golden_medusa`, `tsc` + transactional Node/PG16 test harnesses |

## Docs to Read Next

- [`AGENTS.md`](AGENTS.md): Architectural north star, polyglot fabric/seam/stitch model, DoF rules, open-source PR workflow, and honesty locks.
- [`docs/INDEX.md`](docs/INDEX.md): Complete repository documentation map (active Plane B docs vs Plane A research archive).
- When to use Loom or a fabric, scaffold an implementation, and call it from a workflow. [`docs/FABRICS.md`](docs/FABRICS.md)
- Verify Loom screens, bind browser history, and check React rendering. [`docs/SCREENS.md`](docs/SCREENS.md)
- [`docs/ROADMAP.md`](docs/ROADMAP.md): Measured Rust/Wasm parity altitude and Plane A research summary.
- [`docs/V1_4_RELEASE_NOTES.md`](docs/V1_4_RELEASE_NOTES.md): `v1.4.0` release notes (`v1.1` through `v1.3` linked from `docs/INDEX.md`).
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md): Reproducible 36-trial 4-arm empirical benchmark report (`ClearLedger-Crucible` + `AllocVerify`, Python vs TypeScript vs Dafny 4.11 vs SkyLang).
- [`docs/intent/skylang-v0.4-v0.6-north-star.md`](docs/intent/skylang-v0.4-v0.6-north-star.md) & [`docs/intent/skylang-v0.3-complete-spine.md`](docs/intent/skylang-v0.3-complete-spine.md): North-star architecture and computation spine specs.
- [`docs/CRAFT_METAPHORS_V0.1.md`](docs/CRAFT_METAPHORS_V0.1.md), [`docs/GUARANTEE_BOUNDARY_V0.1.md`](docs/GUARANTEE_BOUNDARY_V0.1.md), [`docs/STITCH_V0.1.md`](docs/STITCH_V0.1.md), [`docs/PROGRESSIVE_TYPING_V0.1.md`](docs/PROGRESSIVE_TYPING_V0.1.md), [`docs/LOGICAL_WORLDS_AND_DOF_V0.1.md`](docs/LOGICAL_WORLDS_AND_DOF_V0.1.md): Core design specs for fabrics, seams, stitches, progressive typing, and Degrees of Freedom.
- [`docs/LASER_FORGE_GUIDE.md`](docs/LASER_FORGE_GUIDE.md): Language reference for Loom types, Forge joints, relational policies, lockfile migrations, `WorldDiff`, and `skylang studio`.
- [`docs/PORTFOLIO_CASE_STUDY.md`](docs/PORTFOLIO_CASE_STUDY.md): Engineering case study covering design decisions, verification architecture, benchmarks, and tradeoffs.
- [`CONTRIBUTING.md`](CONTRIBUTING.md): Contributor setup, issue-first PR workflow, and verification checks.
- [`SECURITY.md`](SECURITY.md): Security policy and vulnerability reporting.
- [`CHANGELOG.md`](CHANGELOG.md): Versioned release history (`Keep a Changelog`).
- [`DEVLOG.md`](DEVLOG.md): Dated chronological record of decisions and milestones.

## License

MIT. See [`LICENSE`](LICENSE).
