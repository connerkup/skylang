# SkyLang Architecture Specification

Technical overview of the active **SkyLang product architecture** and the role of Loom, the locked Rust `skylang-e3` proof checker, standard production targets, and polyglot fabrics (including Forge/Clay WebAssembly 1.0 kernels).

**Decision record:** [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md) · **Identity / honesty:** [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md) · **E3 TCB charter:** [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md) · **Status:** [`ROADMAP.md`](ROADMAP.md)

> **Altitude (2026-12-26, `v1.8.0`):** SkyLang's proof-checking TCB is the locked, zero-dependency ~2.1k-LOC Rust `skylang-e3` verifier (`rust/crates/skylang-e3/`). The unified zero-Python static Rust `skylang` binary (`R1` to `R12`) delivers parsing, ergonomics desugaring, constructive E3 proofs, optional external `z3` SMT-LIB2 discharge, brownfield `import`, native `studio`, Forge `.z -> .wasm`, `ui-conformance`, MCP, LSP, and multi-target production emitters (`--target node|rust|go`). The legacy Python compiler (`src/skylang/`) remains solely as an optional differential test oracle. Bare-metal `Clay Y0 -> ELF` host retirement (Plane A) is formally archived historical research (`W landed`), not an active product layer.

---

## 1. Active Four-Layer Product Architecture

| Layer | Component | Responsibility | Current Implementation |
|---|---|---|---|
| **1. Specification & Control Plane** | **Loom (`.lx`)** | Declarative entities, invariants, authorization policies, state-machine transitions, durable workflows, read queries, `cron` triggers, verified `screen` state machines, typed `error`/`guard` preconditions, and `fabric`/`seam`/`stitch` boundaries. | Full surface in zero-dependency Rust `skylang-core` (`v1.8.0`) with Contract IR `v1.5` parity against the legacy Python oracle. |
| **2. Verification Core (TCB + Oracle)** | **`skylang-e3` + optional Z3 oracle** | Locked ~2.1k-LOC zero-dependency Rust `skylang-e3` verifier checks source-bound `skylang.proof_cert.v2` certificates derived from `skylang.contract_ir.v1.5`. Z3 runs outside the proof-checking TCB as an automation oracle, counterexample generator, and `WorldDiff` engine. | Rust `skylang-e3` and `skylang-wasm` shipped and locked; optional external `z3` binary over SMT-LIB2 shipped in `R3` (`--no-z3` and `--strict-no-oracle` need zero external binaries). |
| **3. Production Emitters & Toolchain** | **`skylang` CLI + emitters** | Emits standard production artifacts: PostgreSQL 16 DDL and migrations, TypeScript/Express (`--target node`), Rust Axum + SQLx (`--target rust`), Go `net/http` + `pgx/v5` (`--target go`), OpenAPI 3.0.3, typed `client.ts` SDK, and framework-agnostic `screens/*.ts` reducers + `ui_ir.json`. | Shipped in zero-Python static Rust `skylang` (`v1.8.0`, `R1` to `R12`); Python emitters retained only as differential CI oracle. |
| **4. Polyglot Fabrics & Wasm Compute** | **Fabrics + Forge/Clay Wasm 1.0** | Foreign runtimes (Python, TypeScript, Rust, Go, C++) isolated behind explicit `seam` and `stitch` contracts and bundled/dispatched over subprocess fabric ABI. Built-in **Forge (`.z`) -> Clay (`.ly`) -> Wasm 1.0** compiles deterministic sandboxed numeric/array compute kernels embedded into Node, browser, and Wasm hosts. | Zero-dep Rust Forge `.z -> .wasm` compiler (`forge_wasm.rs`), cross-target fabric bundling, and live Rust/Go fabric dispatch shipped in `v1.8.0`. |

### System Invariants (User-Locked):
1. **Decoupled Isolation**: Canonical repository is [`connerkup/skylang`](https://github.com/connerkup/skylang), maintained independently from external runtime systems.
2. **Zero LLM Conflation**: SkyLang is NOT an LLM, prompt system, or transformer model.
3. **Zero World-Model Conflation**: SkyLang is NOT a neuro-cybernetic world model or reflexive-agency runtime.
4. **Skyscraper Honesty**: Every floor must be witnessed by `pytest`. No unverified "zero host" / "entire skyscraper" claims.

---

## 2. Layer Details

### Layer 1: Loom (`.lx`)
Loom is the specification and orchestration language where intent, invariants, policies, workflows, cron jobs, and verified UI state machines reside.
- **Specification Space:** Families of valid specs quotiented by guarantees (`Atomic`, `NonReentrant`, etc.) and `DoF` world collapse (`W(S)/~_O`).
- **Progressive Typing & Seams:** Safe bounded types (`Int`, `Quantity`, `Currency`, `Text`, `String`, `Timestamp`, `Ref<Entity>`, `Optional<T>`, bounded `List<T, N>`, `Page<E, N>`) and safe default seams out of the box, with explicit opt-ins (`unbounded fn`, `@unchecked`, custom `fabric`/`seam`/`stitch`) when more freedom is needed.
- **Ergonomics:** Typed `error` declarations, reusable `guard` preconditions (`uses`), `default principal` implicit caller injection, `when` screen guards, and exhaustive per-code `on reject Target.Case` handlers.

### Layer 2: Verification Core (`skylang-e3` + Z3 Oracle)
- **Proof-checking TCB:** `rust/crates/skylang-e3/` (`skylang-verify`) verifies `skylang.proof_cert.v2` against obligations derived directly from `skylang.contract_ir.v1.5` within hard checker budgets.
- **Automation Oracle:** Z3 discharges obligations outside the constructive E3 fragment (for example `WorldDiff`, quantifiers, nonlinear/two-state invariants, and `screen` Z3 checks) and produces counterexample witnesses (`LXV001`) and `unsat_core` conflict diagnoses (`LXV002`).

### Layer 3: Production Emitters & Static Rust Toolchain
- **Shipped (`v1.8.0`):** `skylang build` runs inside the zero-Python static Rust binary to produce PostgreSQL 16 DDL/migrations, OpenAPI 3.0.3, `proof_cert.json`, `wasm/*.wasm`, `ui_ir.json`, `screens/*.ts`, and full backend services across `--target node` (Express/Knex + `client.ts`), `--target rust` (Axum + SQLx), and `--target go` (`net/http` + `pgx/v5`).
- **Optional future targets:** `--target workers` (Cloudflare Workers) and in-process Wasm execution of Forge `.z` modules inside Rust/Go runtimes.

### Layer 4: Polyglot Fabrics & Forge/Clay Wasm 1.0
- **Foreign Fabrics:** Python, TypeScript, Rust, Go, and C++ execute outside Loom's proof kernel behind typed `seam` boundaries and runtime `stitch` marshaling.
- **Forge (`.z`) -> Clay (`.ly`) -> Wasm 1.0:** Built-in deterministic compute-kernel fabric for bounded numeric/array logic (`@align`, `@packed`, `region` arenas, inductive loops, and `unbounded fn` fuel traps) targeting WebAssembly 1.0.

---

## 3. Historical Research Archive (Plane A)

The legacy bare-metal self-hosting track (`Loom -> Forge -> Clay Y0 -> bare-metal x86-64 ELF`, `bootstrap/y0/`, `kernel/`, sealed at `W landed`) is preserved intact as historical research and is formally archived as a product goal. See [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md) and [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md).
