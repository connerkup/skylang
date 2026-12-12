# SkyLang

**A verification-first compiler and workbench for deterministic backend kernels ("The Laser Forge").**

AI coding tools made boilerplate cheap, shifting the bottleneck from typing code to trusting what changed: subtle integer/float mismatches, unguarded null dereferences, dropped authorization or tenant checks, silent three-way `git merge` conflicts, off-by-one arithmetic in compute kernels, and unsafe schema backfills. SkyLang is built as a precision power tool for backend engineers: you write modular Loom specifications (`.lx`) paired with verified Forge compute kernels (`.z`), Z3 tries to falsify every transition, policy, and arithmetic invariant before code generation runs, and a single verified pass emits PostgreSQL DDL, TypeScript Express/Knex routers, embedded WebAssembly 1.0 binaries lowered through Clay (`.ly -> .wasm`), an idempotent outbox dispatcher, OpenAPI 3.0.3 specs, and transactional SQL migrations.

Status: `v1.3.0` (MIT licensed, [`connerkup/skylang`](https://github.com/connerkup/skylang)). Python package: `skylang` `v1.3.0` (`skylang` CLI, with `language-x` kept as a compatibility alias) + zero-dependency Rust fast path (`rust/crates/skylang-e3`, `rust/crates/skylang-core`, `rust/crates/skylang-wasm`) + live browser IDE at [`https://learn.skylang.dev`](https://learn.skylang.dev). Determinism and SMT adjudication only: SkyLang is not an LLM wrapper. See [`docs/LANGUAGE_SPEC_V1.md`](docs/LANGUAGE_SPEC_V1.md), [`docs/V1_3_RELEASE_NOTES.md`](docs/V1_3_RELEASE_NOTES.md), [`docs/ROADMAP.md`](docs/ROADMAP.md), [`LICENSE`](LICENSE), and [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Interactive SkyLang Academy (`https://learn.skylang.dev`)

Learn Loom (`.lx`), Forge (`.z`), Clay (`.ly`), and the E3 constructive proof kernel directly in the browser with zero server round-trips: [`https://learn.skylang.dev`](https://learn.skylang.dev) runs `skylang-wasm` (`rust/crates/skylang-wasm/`, compiled to `wasm32-unknown-unknown` with zero external crates) inside the `academy/` React + Vite workbench. Includes 22 guided lessons across 8 tracks (starting from Track 0 *Hello, SkyLang!* through Loom v1.3, Live Run execution, Forge `.z`, and Clay `.ly`) plus a multi-language Sandbox (`Loom .lx`, `Forge .z`, `Clay .ly`) with deterministic Live Run execution.

## Using SkyLang with AI Coding Agents (2-Minute Workflow)

SkyLang acts as a deterministic verification guardrail and backend compiler underneath AI coding agents (Claude Code, Cursor, Codex):

1. **Edit with live verification:** Run `skylang lsp --native` (or enable `skylang.useNativeLsp` in `editors/vscode/`) so diagnostics and E3 invariant checks update in sub-millisecond time while an agent edits `.lx` files.
2. **Collapse & verify:** Run `skylang collapse <dir> --defaults` (if open-DoF) and `skylang check <dir> --require-e3` (or Z3 fallback) before any codegen runs.
3. **Emit & independently verify TCB:** Run `skylang build <dir> --out dist` to emit PostgreSQL 16 migrations, Express server (`/livez`, `/readyz`, `/metrics`, `traceparent`), `Dockerfile`, and `proof_cert.json`, then run the zero-dependency Rust verifier `skylang verify-cert dist/proof_cert.json --native --source <dir>`, which also checks that the certificate covers every obligation derived from the source's contract IR. Add `--strict-no-oracle` to refuse any `z3_oracle` entry.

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

npm --prefix tooling/tscheck install
npm --prefix studio install
npm --prefix studio run build

skylang studio examples/grid_control_tower
```

Open `http://127.0.0.1:4173` (or pass `--db-url postgresql://...` / `LX_DATABASE_URL` to run against live PostgreSQL 16 instead of the default transactional in-memory runtime). Inside Studio:

1. **Seven deterministic scenarios**: inspect the clean `01_baseline` Control Tower (`HeliosGridControlTower` across `catalog.lx`, `credit_ledger.lx`, `depot_qc.lx`, `fulfillment.lx`, `main.lx`, and `packing.z`), then trigger five agent-slop traps (`02_slop_qc_and_tenant_bypass` [`LXV001`], `03_slop_forge_offbyone` [`LZF001`], `04_slop_unbackfilled_reserve_floor` [`LXM001`], `06_slop_illegal_lifecycle_jump` [`LXV001` on `transitions.status`], `07_slop_cross_org_relation_bypass` [`LXV001` on `relation.order_org_integrity`]) and one Day-2 schema evolution (`05_day2_verified_migration` -> transactional `0002_addreservefloor.sql`).
2. **Live disk-sync via SSE**: edit `.lx` or `.z` files in the workbench or from an external editor/agent on disk; Studio recompiles incrementally with the SHA-256 `ProofCache` and updates Z3 obligations, WorldDiff results, and `.wasm` outputs live.
3. **Browser-native Triad & Runtime**: evaluate the real compiled `.wasm` binary directly inside the browser (`WebAssembly.Module` + `BigInt64Array` linear-memory marshaling across `pack_crates`, `tier_quote_minor`, `plan_multi_line`, and `unbounded` fuel-trapped `bin_pack_crates`) or cross-check in Node, inspect `index`/`transitions`/`relation` proofs, seed demo data, execute contracts against transactional tables, and inspect `lx_outbox`.

## Three-Minute CLI Showcase

Run the self-contained five-act Laser Forge demo locally (under 25 seconds, zero external services required):

```bash
python examples/laser_forge/run_showcase.py
```

What the five acts demonstrate on real inputs:

1. **Compile and prove** [`FulfillmentCore.lx`](examples/laser_forge/FulfillmentCore.lx): discharges 27 Z3 proof obligations (`unsat` on negated post-invariants and mechanistic side conditions) across structured `record` inputs, a bounded 8-item `for line in lines` fold, `Bool` branch guards, `Optional<Timestamp>` soft suspension, single-transaction `Clock.now()`, and `Atomic, ExactlyOnce` outbox emission.
2. **Catch three classes of AI-slop mechanically (`LXV001`)**: dropping a credit-limit guard in an `else` branch, unguarded `.unwrap` on `Optional<Timestamp>`, and removing a loop-item price bound each halt compilation with a concrete Z3 counterexample witness.
3. **WorldDiff catches a silent `git merge-file` bug**: [`worlddiff/`](examples/laser_forge/worlddiff/) applies non-overlapping textual edits where `git merge-file -p` exits `0` with zero textual conflicts, while `skylang merge` proves `exclusive` and `skylang diff` surfaces a concrete conflicting `amount`.
4. **Verified PostgreSQL schema evolution**: [`migration.lx`](examples/laser_forge/migration.lx) proves V1 to V2 invariants hold under backfill and emits transactional `UpgradeCreditLedger.sql`, while a buggy backfill halts with zero SQL emitted.
5. **Deterministic artifact manifest**: prints byte counts and SHA-256 digests for the emitted targets.

## CLI Quickstart

```bash
# Check a multi-file project with content-addressed Z3 ProofCache and lockfile verification
skylang check examples/grid_control_tower

# Check a constructive-only project without importing Z3 (E3 Tier 1)
skylang check --no-z3 examples/polyglot_control_plane

# Enumerate logical worlds & free dimensions via Z3 AllSAT (DoF explorer)
skylang worlds examples/polyglot_control_plane --max-worlds 4

# Independently verify an emitted proof_cert.json against its source, without Z3 (E3 Tier 2)
skylang verify-cert dist/polyglot_control_plane/proof_cert.json --source examples/polyglot_control_plane

# Fail closed if any obligation relies on Z3 oracle fallback (this showcase fails: 17 of 25
# obligations are outside the contract IR and stay Z3 oracle proofs; see docs/E3_CONTRACT_IR_V1.md)
skylang check --require-e3 examples/polyglot_control_plane

# Deterministically collapse an open-DoF spec into a verified realization
skylang collapse examples/polyglot_control_plane --plan

# Run the stdlib JSON-RPC 2.0 Language Server over stdio (used by editors/vscode/)
skylang lsp

# Run local v1.0.0 benchmarks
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

# Emit a standalone runnable Node/Express + PostgreSQL 16 service + typed client.ts SDK
skylang build examples/grid_control_tower --out dist/helios-service
```

Fail-closed compilation: if resolution, capability checks (`guarantees`), surface checks, Forge verification (`LZF001`), or any Z3 obligation (`LXV001`) fails (`sat`, `timeout`, or `unknown`), compilation halts and emits zero application code.

## Core Design Model: Fabrics, Seams, Stitches & Degrees of Freedom

SkyLang is designed around a four-part architecture that separates *what must never break* from *how arbitrary code executes*:

1. **Loom as a Polyglot Weaving Frame (`fabric`, `seam`, `stitch`):** Loom's goal is a high-level, Python-esque specification and orchestration language that weaves multiple target **fabrics** (Python, Java, C++, TypeScript, Forge/Wasm, SQL) together inside one invariant-preserving frame. Foreign code stays expressive inside its `fabric` as long as its `seam` boundary and typed crossings (`stitch`) are explicitly declared.
2. **Progressive Typing & Progressive Seams:** Beginners get safe bounded types, safe default seams, and automatic invariant/policy/lifecycle proofs by default. Experts who open custom seams, plug in foreign fabrics, opt into `@infinite` / `unbounded` computation, or customize types define correspondingly explicit stitches (`requires`/`ensures`, schemas, marshaling, and runtime boundary assertions).
3. **Degrees of Freedom (`DoF`) & World Collapse:** A Loom specification defines a set of conforming worlds (all implementations that satisfy its invariants module-by-module). An application is ready to ship when open DoF collapses either to **`DoF = 1`** concrete runnable stack or to an upfront-declared **$k$-outcome DoF envelope** that explicitly handles every admissible state outcome. When constraints contradict each other and collapse to **`DoF = 0`** (overspecified), no valid program exists and compilation must reject the contradiction rather than passing vacuously.
4. **Truth by Construction + Z3 Automation:** Long-term core design takes inspiration from Lean's tiny checked core paired with Z3 as the push-button automation engine and counterexample witness generator.

**Honest status (`v1.3.0`):** Shipped across `v0.4` through `v1.3`:
- **Degrees of Freedom (`DoF`) & Refinements (`v0.4`):** semantic `DoF = 0` vacuity/`unsat_core` gate (`LXV002`), named `refine Name: Base where pred`, progressive seam Ambiguity Gate (`LXV003`) + `@infinite`/`@unchecked` waivers, declarable `dof: 1 | k | open`, `abstract contract`, `system Impl refines Spec`, Z3 refinement prover (`skylang check --refines`, `LXD001`), and `LXD002` Collapse Gate in `skylang build`.
- **Polyglot Fabrics & Live Seams (`v0.5`):** pluggable `FabricAdapter` registry (`fabric <Name> (<lang>) from "<path>" [timeout <ms>]`) with Reference Fabric #1 Forge/Wasm, Reference Fabric #2 Python (`ast.parse` signature check `LXF001`, Node JSON-RPC bridge, Z3 rely-guarantee), and Native/C++ stubs; live `stitch` + `on stitch (ev)` + `match` exhaustiveness gate (`LXS001`), Express `POST /api/seams/<camel>` & `GET /api/seams/<camel>/events` SSE ingress, `send<SeamName>` SDK, and `WorldDomain.MEMBRANE`.
- **Pythonic Loom, ADTs, Dynamic Wasm, Workflows & Reactive UI (`v0.6`–`v1.0`):** Python-esque indentation-based `.lx` frontend (`system Name:`), pure `def` helpers (`LXR005`), end-to-end ADT `type`/`match` lowering across Z3/TS/SQL/OpenAPI, `Map<K, V, N>` / `str.len` / `str.contains` / `Duration.*`, dynamic Wasm `memory.grow` (`0x40 0x00`) + `load_u8`/`store_u8`/`memory_pages`, typed async `workflow` sagas with reverse-LIFO `compensate` (`POST /api/workflows/<camel>`), reactive `view` -> Vite/React UI (`out/ui/`), Studio `DoF`/waivers/fabrics inspector, `skylang worlds` / `skylang collapse`, and the `examples/multi_fabric_showcase/` and `examples/polyglot_control_plane/` demos.
- **Zero-Dependency Rust TCB, E3 v2 & Browser Academy (`v1.1`–`v1.3`):** `skylang-e3` (`skylang verify-cert --native`) + `skylang-core` (`skylang lsp --native`, 20/20 structural parser parity, symmetric `ir_farkas` / `ir_transitions` / `ir_policy` / `refine` / `Currency` verification on `skylang.proof_cert.v2` + Contract IR `v1.3`) + `skylang-wasm` (client-side Loom Live Run + Forge `.z` + Clay `.ly`) + SkyLang Academy `v1.3` (`https://learn.skylang.dev`).
- **Remaining targets:** `v1.3-5` multi-file `import` resolution in `skylang-core` and `skylang-wasm`, E3 v2 Charter item C2 non-vacuity witnesses (`docs/MOUTH_E_Z3_TCB.md`), JVM/Java `fabric` runtime, H0 Python host retirement (`docs/TCB_MVP.md`), and package registry releases (PyPI, crates.io, VS Code Marketplace).

## What SkyLang Replaces and Proves

| Guarantee / Artifact | Implementation | Verification Scope |
|---|---|---|
| Schema DDL, FKs & Indexes | [`src/skylang/loom/emitters/sql.py`](src/skylang/loom/emitters/sql.py) | Topological `ref<Entity>` foreign keys, `unique (...)`, `index (...)` `CREATE INDEX`, `INT`, `NUMERIC(16,0)` (`Quantity`), `NUMERIC(12,2)` (`Currency`), `BOOLEAN`, `TIMESTAMPTZ`, nullable `Optional<T>`, bounded `JSONB` arrays |
| Express + Knex Routers + Outbox | [`src/skylang/loom/emitters/typescript.py`](src/skylang/loom/emitters/typescript.py) | Exported `{Contract}Input`, `Principal` validators, `{router}Execute`, canonical deadlock-free `forUpdate()` lock order, `Db.where` queries, composite `.wasm` linear-memory ABI, `lx_contract_executions` idempotency, `dispatchOutboxBatch` |
| Deployable `skylang build` & SDK | [`src/skylang/build.py`](src/skylang/build.py) | Runnable `server.ts` (HS256 JWT `Principal` auth, `/api/health`, `/api/openapi.json`), idempotent `migrate.ts`, `outbox_worker.ts`, `Dockerfile`, `wasm/*.wasm`, and zero-dependency `client.ts` SDK with browser-callable `.wasm` bindings |
| Forge -> Clay -> Wasm 1.0 Joint | [`src/skylang/forge/`](src/skylang/forge/) & [`src/skylang/clay/backend/wasm_compiler.py`](src/skylang/clay/backend/wasm_compiler.py) | Dual-mode Turing-complete `.z` kernels: inductive Z3 `while`/`for` (`invariant` + `decreases`), `forall(...)`, `unbounded fn` fuel traps + boundary `ensures` checks (`LZF001`), composite `record`/`List<T, N>` linear-memory ABI, lowered to Clay (`.ly`) and IEEE Wasm 1.0 |
| OpenAPI 3.0.3 Spec | [`src/skylang/loom/emitters/openapi.py`](src/skylang/loom/emitters/openapi.py) | Request schemas, `Principal` schemas, `x-ref` annotations, `GET` query routes, `components.schemas` for `record`, `maxItems`, `nullable`, reject-code error enums |
| Z3 Proofs, Lifecycles & Relations | [`src/skylang/loom/verify/`](src/skylang/loom/verify/) | Pre/post entity invariants, `Enum` `transitions` state-machine proofs, cross-entity `relation` invariants over `ref<Entity>`, `policy` entity/field RBAC & tenant guards, overflow & division guards, `.unwrap` safety, SHA-256 `ProofCache` |
| Multi-File Modules, Lockfile & WorldDiff | [`src/skylang/project.py`](src/skylang/project.py) & [`src/skylang/loom/worlds/`](src/skylang/loom/worlds/) | Top-level `.lx` `import` resolution (`LXP001`), `skylang.lock.json`, 5-way set relation (`equivalent`, `narrowed`, `expanded`, `overlapping`, `disjoint`), 3-way merge (`clean` / `exclusive`), and `LXM001` migration gating |
| Multi-Fabric Showcase | [`examples/multi_fabric_showcase/`](examples/multi_fabric_showcase/main.lx) | Pythonic Loom + Python `fabric` (`pricing.py`) + Forge Wasm `fabric` (`packing.z`) + ADTs + `seam`/`stitch` + `workflow` sagas + reactive `view` -> `out/ui/` |
| Surgical Escape Hatches & Workflows | [`seam` / `stitch` / `workflow`](examples/multi_fabric_showcase/main.lx) | Live `on stitch` SSE ingress (`LXS001`), `@infinite` / `@unchecked` waivers (`LXV003`), typed async `workflow` sagas with LIFO `compensate`, and polyglot `fabric` bridges (`LXF001`) |

Honesty note: Z3 proves single-transaction invariant preservation, policy compliance, and arithmetic well-definedness over bounded machine domains. Transaction atomicity (`Atomic`) and idempotent replay (`ExactlyOnce`) are **execution capabilities** enforced by the emitted PostgreSQL/Knex transaction structure and verified empirically in live PostgreSQL 16 and Node integration tests, not Z3 serializability theorems. See [`docs/CLAIM_CATEGORIES_V0.1.md`](docs/CLAIM_CATEGORIES_V0.1.md) and the measured construct ledger in [`envelope/report.json`](envelope/report.json) (13 admitted constructs, 54/54 Python ASDL nodes categorized).

## Trinary Monorepo & Workbench Layout

SkyLang organizes its triad cleanly under `src/skylang/` while keeping `studio/` strictly outside the Trusted Computing Base (TCB):

| Layer | Path | Role & Status |
|---|---|---|
| Loom Frontend, Verifier & Emitters | `src/skylang/loom/` | Active compiler pipeline: Lark LALR(1) frontend, multi-file imports, Z3 verifier & `ProofCache`, WorldDiff, SQL/TypeScript/OpenAPI/migration emitters |
| Forge Verified Compute Kernels | `src/skylang/forge/` | `.z` parser, Z3 safe-`i64` kernel verifier (`requires`/`ensures`), and Forge-to-Clay lowering |
| Clay (`Y0`) & Minimal-TCB Research | `src/skylang/clay/`, `bootstrap/y0/`, `kernel/` | Wasm 1.0 backend compiler plus preserved Plane A minimal-TCB self-hosting research (`W landed`, explicit altitude locks in [`docs/TCB_MVP.md`](docs/TCB_MVP.md)) |
| Studio Workbench (Non-TCB) | `studio/`, `src/skylang/studio_server.py` | Zero-new-Python-dep stdlib HTTP/SSE server + Vite/React/TypeScript workbench driving live Control Tower inspection and execution |
| Benchmark & Reference Domains | `examples/grid_control_tower/`, `examples/laser_forge/`, `examples/golden_medusa/` | Multi-file Helios Grid Control Tower (5 modules + `.z` + 7 Studio scenarios), 5-act Laser Forge showcase, and pinned `medusajs/medusa` `v2.18.0` Golden Medusa kernel |
| TypeScript & Behavioral Harness | `tooling/tscheck/` | `tsc` typecheck suite, persistent-snapshot transactional runtime (`memory_runtime.ts`), `studio_runner.ts`, and live PostgreSQL 16 `pg`/`knex` integration harness |

## Docs to Read Next

- [`AGENTS.md`](AGENTS.md): Canonical architectural north star, polyglot fabric/seam/stitch model, DoF rules, and honesty locks.
- [`docs/INDEX.md`](docs/INDEX.md): Complete repository documentation map (active Loom/Forge/Studio docs vs Plane A research archive).
- [`docs/intent/skylang-v0.3-complete-spine.md`](docs/intent/skylang-v0.3-complete-spine.md): v0.3 Statement of Intent (Turing-complete Forge/Wasm, composite ABI, lifecycles/relations, `skylang build`).
- [`docs/intent/skylang-v0.2-studio.md`](docs/intent/skylang-v0.2-studio.md): Confirmed v0.2 Statement of Intent and non-goals.
- [`docs/CRAFT_METAPHORS_V0.1.md`](docs/CRAFT_METAPHORS_V0.1.md), [`docs/GUARANTEE_BOUNDARY_V0.1.md`](docs/GUARANTEE_BOUNDARY_V0.1.md), [`docs/STITCH_V0.1.md`](docs/STITCH_V0.1.md), [`docs/PROGRESSIVE_TYPING_V0.1.md`](docs/PROGRESSIVE_TYPING_V0.1.md), [`docs/LOGICAL_WORLDS_AND_DOF_V0.1.md`](docs/LOGICAL_WORLDS_AND_DOF_V0.1.md): Core design specs for fabrics, seams, stitches, progressive typing, and Degrees of Freedom.
- [`docs/LASER_FORGE_GUIDE.md`](docs/LASER_FORGE_GUIDE.md): Language reference for Loom types, Forge joints, relational policies, lockfile migrations, `WorldDiff`, and `skylang studio`.
- [`docs/PORTFOLIO_CASE_STUDY.md`](docs/PORTFOLIO_CASE_STUDY.md): Engineering case study covering design decisions, verification architecture, benchmarks, and tradeoffs.
- [`SECURITY.md`](SECURITY.md): Security policy and vulnerability reporting.
- [`CHANGELOG.md`](CHANGELOG.md): Versioned release history (`Keep a Changelog`).
- [`DEVLOG.md`](DEVLOG.md): Dated chronological record of decisions and milestones.

## License

MIT. See [`LICENSE`](LICENSE).
