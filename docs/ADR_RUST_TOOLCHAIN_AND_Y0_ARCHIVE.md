# ADR: Archive Plane A Bare-Metal Host Retirement and Adopt Rust Toolchain Roadmap

- **Date:** 2026-12-25
- **Status:** Accepted
- **Scope:** Product direction, trusted computing base (TCB) framing, compiler/CLI toolchain roadmap
- **Supersedes (product destination only):** Bare-metal `Loom -> Forge -> Clay Y0 -> ELF` host-retirement target in [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) and [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md)

## 1. Context

SkyLang historically carried two parallel planes in this repository:

- **Plane A (minimal-TCB bare-metal self-hosting):** The climb from `Loom -> Forge -> Clay Y0` down to bare-metal x86-64 ELF (`bootstrap/y0/`, `kernel/`, `tooling/native_lxb_ladder/`), frozen at `W landed` (sealed MVP compiles natively without CPython at runtime).
- **Plane B (verified application compiler and polyglot weaving frame):** Loom (`.lx`) with Z3 automation, source-bound E3 proof certificates (`skylang.proof_cert.v2`, `skylang.contract_ir.v1.5`), the zero-dependency Rust stack (`skylang-e3`, `skylang-core`, `skylang-wasm`), standard production emitters (PostgreSQL 16, TypeScript/Express, OpenAPI 3.0.3, `client.ts`, framework-agnostic `screens/*.ts`), embedded Forge (`.z`) -> Clay (`.ly`) -> WebAssembly 1.0 compute kernels, the browser Academy (`https://learn.skylang.dev`), and agent DX (`skylang mcp`, `skylang.repair.v1`, `skylang git-merge`).

By `v1.7.0` and `v1.8.0-dev` (commit `8957b9a`), Plane B has demonstrated real product value across full-stack backend contracts, verified `screen` state machines, durable `workflow` sagas, `cron` triggers, `fabric`/`seam`/`stitch` isolation, and benchmark suites (`ClearLedger-Crucible`, `AllocVerify`, `UIVerify`).

Keeping "retire PostgreSQL, LLVM, Node/Rust, and the operating system into a bespoke `Clay Y0 -> ELF` machine stack" on the active product roadmap creates two problems:

1. **Misaligned TCB story:** SkyLang's actual proof-checking TCB is the locked, zero-dependency ~2.1k-LOC Rust `skylang-e3` verifier (`rust/crates/skylang-e3/`, [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md)), not bare-metal Clay self-hosting.
2. **Poor engineering leverage:** Rebuilding general-purpose OS/runtime/database ecosystems inside `Y0` delays the concrete developer-experience win users actually feel: removing Python as a compiler and CLI runtime dependency.

## 2. Decision

### Part A: Formally archive Plane A (`Clay Y0 -> bare-metal ELF`)

1. Plane A (`bootstrap/y0/`, `kernel/`, `tooling/native_lxb_ladder/`, and [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md)) is **formally archived** as a completed historical research track (`W landed`).
2. Archived artifacts remain intact in the repository as reproducible historical witnesses. They are not deleted, and they are no longer an active product destination or future engineering commitment.
3. **Forge (`.z`) and Clay (`.ly`)** remain active product components strictly as SkyLang's built-in **deterministic WebAssembly 1.0 compute-kernel fabric** (verifiable sandboxed numeric and array kernels compiled `Forge -> Clay -> Wasm 1.0`, embedded into Node, browser, and Wasm runtimes). They are not framed as an operating system or general-purpose backend replacement.
4. **Proof-checking TCB boundary:** SkyLang's product proof-checking TCB is the locked, zero-dependency ~2.1k-LOC Rust `skylang-e3` verifier checking source-bound `skylang.proof_cert.v2` certificates derived from `skylang.contract_ir.v1.5`. Z3 remains outside the proof-checking TCB as an automation oracle, counterexample generator, and `WorldDiff` engine.

### Part B: Adopt the middle product goal (retire Python from the SkyLang toolchain)

Instead of replacing battle-tested production runtimes (PostgreSQL, TypeScript/Express, Rust, V8/Workers), SkyLang's active toolchain goal is to **retire Python from the SkyLang compiler and CLI toolchain**:

1. Graduate the existing zero-dependency Rust crates (`rust/crates/skylang-core/`, `rust/crates/skylang-e3/`, `rust/crates/skylang-wasm/`) into a **single static `skylang` binary** with full parser, ergonomics, certificate, and production-emitter parity.
2. Continue emitting standard, boring production targets: PostgreSQL 16 DDL/migrations, TypeScript/Express routers + `server.ts`, OpenAPI 3.0.3, typed `client.ts`, and framework-agnostic `screens/*.ts` today; optional `--target rust` (Axum + SQLx) and `--target workers` (Cloudflare Workers) later.
3. Keep foreign runtimes and non-Loom domains isolated behind explicit `fabric` / `seam` / `stitch` boundaries rather than reimplementing those ecosystems inside Loom or Clay.

## 3. Python Toolchain Retirement Roadmap (`R1` to `R5`)

| Phase | Scope | Exit Gate |
|---|---|---|
| **R1: Rust frontend & ergonomics parity (done: PRs #136-#138)** | Extend `skylang-core` AST, parser, and desugaring to cover the full v1.5 to v1.8 Loom surface: `screen`, `when`, exhaustive `on reject Target.Case`, `error`, `guard`/`uses`, `default principal`/`caller`, `retry_policy`, `Text`, `Db.delete`, `contains`/`starts_with`/`in_list`, `workflow if/else`, `cron`, `stream`, `fabrics`, `seam`/`stitch`, `Page<E, N>`, `Db.where` `\|\|`/`!`, and idempotent `desugar_ergonomics`. | 100% parse and Contract IR parity across all `examples/` and v1.7/v1.8 fixtures; zero silent skips (`LXE303`); `tooling/frontend_parity.py` and `tooling/proof_parity.py` stay green. |
| **R2: Native Rust production emitters (done: PRs #139-#142)** | Port SQL DDL, `skylang migrate` lockfile/diff DDL, TypeScript/Express routers + `server.ts` (`CreateAppOptions`, JWT, `cron`), OpenAPI 3.0.3, `client.ts`, `build` bundle, and `screens/*.ts` reducers from Python (`src/skylang/loom/emitters/`, `build.py`, `screen_emitter.py`) into zero-dependency Rust (`rust/crates/skylang-core/src/emit/`). | Differential build and behavioral parity tests pass against the Python reference compiler (including `tsc --noEmit` and PostgreSQL 16 execution checks). |
| **R3: Optional external Z3 subprocess (done: PR #143)** | Keep zero-dependency `skylang-e3` constructive verification as the sub-millisecond built-in default. For obligations outside the constructive E3 fragment (`WorldDiff`, `screen` Z3 verification, quantifiers, nonlinear/two-state invariants), invoke an optional external `z3` binary over SMT-LIB2 pipes rather than requiring Python or the `z3-solver` wheel. | `skylang check`, `skylang build`, and `skylang worlds` operate end-to-end with zero Python interpreter installed; `--strict-no-oracle` / `--no-z3` continue to work with zero external binaries. |
| **R4: Single static binary distribution & Python host sunset (done: PR #144)** | Ship `skylang` as prebuilt static binaries via GitHub Releases, `cargo install`, Homebrew, and an `npx` launcher. Keep `src/skylang/` as a differential test oracle during transition, then deprecate Python as a required user runtime. | Clean-machine install and build succeed with no Python prerequisite; CI runs differential checks until sunset completes. |
| **R5: Brownfield onboarding (`skylang import`) (done: PR #145)** | Native zero-dependency Rust importers for PostgreSQL DDL (`sql`), Prisma schemas (`prisma`), and Express route handlers (`express`) emitting compilable `.lx` starter specs, an agent-assisted lift plan highlighting invariants to confirm, and a corresponding MCP tool. | `skylang import sql\|prisma\|express` runs with zero Python dependency, emits `.lx` passing `skylang check`, and produces deterministic lift plans for brownfield repositories. |

### Post-R2 Optional Emission Targets

Once `R2` establishes clean native emitter boundaries, new targets stand on existing production compilers and runtimes rather than bespoke machine codegen:

- `--target rust`: Axum HTTP server + SQLx queries backed by LLVM and the Rust ecosystem.
- `--target workers`: Cloudflare Workers edge handlers backed by V8 isolates.

## 4. Consequences and Non-Goals

**What changes:**

- Zero Python install friction for end users once `R4` lands: one static `skylang` binary delivers parsing, LSP, constructive E3 proofs, and production builds.
- Sub-millisecond default feedback loop across CLI, LSP, and CI, with optional Z3 called only when a spec steps outside the constructive E3 fragment.
- Honest, defensible TCB framing aligned with what actually ships and is audited today.

**What does not change:**

- `rust/crates/skylang-e3/` stays locked at ~2.1k LOC with zero external dependencies ([`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md)).
- `src/skylang/kernel_e3/certificate.py` and `SCHEMA = "skylang.contract_ir.v1.5"` remain unchanged.
- Z3 stays outside the proof-checking TCB.
- Forge (`.z`) -> Clay (`.ly`) -> Wasm 1.0 stays supported as the built-in verified compute-kernel fabric.
- `bootstrap/y0/` and [`TCB_MVP.md`](TCB_MVP.md) remain preserved intact as sealed historical research (`W landed`).

**Explicit non-goals:**

- Rewriting PostgreSQL, LLVM, Node.js, or an operating system kernel inside Clay or Forge.
- Replaying or expanding the archived Plane A `Y0 -> ELF` bootstrap ladder.
- Embedding Z3 into the proof-checking TCB.
