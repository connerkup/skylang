# SkyLang `v1.0` Language Specification

SkyLang is a **deterministic, zero-LLM formal specification compiler and runtime generator** built around the Loom specification language (`.lx`), the Forge verified compute language (`.z`), and the Clay / Wasm / TypeScript / PostgreSQL 16 emission pipeline.

## 1. Determinism & Trusted Computing Base

- **Zero LLMs in the compiler/runtime**: All parsing, semantic resolution, DoF collapse (`skylang collapse`), verification (`E3` + `Z3`), and artifact generation (`server.ts`, `routers.ts`, `schema.sql`, `auth.ts`, `client.ts`, `outbox_worker.ts`, `Dockerfile`, `docker-compose.yml`, React UI) are 100% deterministic.
- **Constructive Kernel E3 (`src/skylang/kernel_e3/`)**: Zero-Z3 proof checker (line budgets per the E3 v2 charter in `docs/MOUTH_E_Z3_TCB.md`) validating self-contained certificates (`proof_cert.json`) across five constructive witness kinds:
  - `linear_farkas` (linear Farkas / polyhedral infeasibility witnesses)
  - `interval_eval` (sound interval arithmetic tree evaluation)
  - `inductive_loop` (Forge loop invariant / variant discharge)
  - `finite_state` (finite enum / state transition exhaustiveness)
  - `congruence_case` (exact equality / congruence case splits)
- **Z3 SMT Fallback**: Complex non-linear or quantified obligations fall back to Z3 (`proved_by_z3_oracle`). Strict high-assurance builds pass `--require-e3` (halting with `LXE302` if any oracle fallback occurs) or `--no-z3` (E3-only mode).
- **Plane A Self-Hosting Status**: Plane A (`H0` host retirement) remains held per `docs/TCB_MVP.md`.

## 2. Loom Language (`.lx`)

Loom supports both brace (`{ ... }`) and Pythonic indentation (`:`) syntax:

- `system <Name>:` / `system <Name> refines <Spec>:` — Top-level bounded-DoF system module.
- `dof: <N>` — Explicit degrees-of-freedom budget (`dof: 0` halts resolution with `LXD002`; open `dof > 0` systems compile for exploration/collapse and halt production `build` until collapsed).
- `entity <Name>:` — Persistent domain entity with typed fields (`UUID`, `String`, `Quantity`, `Money`, `Currency(...)`, `Int`, `Boolean`, `Timestamp`, `JSON`, `Enum(...)`, `ref<Entity>`), `invariant <name>: <expr>`, `unique (...)`, and `index (...)`.
- `store <Name>: Relational<Entity>` — PostgreSQL 16-backed transactional store.
- `principal <Name>:` & `policy <Name>:` — HS256 JWT principal binding and RBAC / tenant isolation rules.
- `contract <Name>(...):` — Transactional state-machine endpoint with `guarantee: Atomic | Idempotent | ReadOnly | Durable`, `outcomes: [...]`, `require <cond> else "<CODE>"`, and deterministic entity lock ordering.
- `workflow <Name>(...):` — Durable saga persisted in `lx_workflow_runs` and `lx_workflow_steps` with LIFO compensation (`compensate <Contract>(...)`) and `FOR UPDATE SKIP LOCKED` multi-replica lease claiming.
- `surface <Name>:` — Typed React/Vite UI projection bound to verified contracts and checked by `verify_ui_surface_bindings` (`LXU001`).
- `forge <Name> from "./path.z"` — Verified pure compute joint compiled via Clay to WebAssembly (`.wasm`).
- `fabric <Name> from "./entry"` — Production polyglot worker (`python`, `node`, `rust`, `go`) with `lang`, `manifest`, `pool_size`, and `memory_mb` pinned by SHA-256 digest in `skylang.lock.json` (`LXF001` / `LXF002`).
- `stitch` / `seam` / `import` — Typed cross-system bindings and multi-file composition.

## 3. Diagnostic Code Families

| Prefix | Stage | Meaning |
|---|---|---|
| `LXP*` | Parse | Syntax or indentation/brace grammar error |
| `LXR*` / `LXS*` | Resolve | Unresolved entity, store, type, or symbol |
| `LXV*` | Verify | Invariant or arithmetic obligation falsified (with counterexample) |
| `LXD*` | DoF / Refine | `dof: 0` halt (`LXD002`) or refinement failure (`LXD001`) |
| `LXF*` | Fabric / Surface | Missing manifest (`LXF001`) or lockfile digest drift (`LXF002`) |
| `LXE302` | E3 Gate | `--require-e3` rejected `proved_by_z3_oracle` obligation |
| `LXE303` | Native Subset | `skylang-native` / Academy Wasm met a declaration outside the Rust subset; the file is never reported as passed (check it with the Python compiler) |
| `LXU001` | UI Binding | Emitted or custom UI calls an undeclared contract route |
| `LXM*` / `LZF*` | Migrate / Forge | Unsafe schema migration or Forge verification failure |

## 4. CLI Reference

- `skylang compile <source>` — Parse, verify, and emit IR/SQL/TS/OpenAPI/Wasm artifacts.
- `skylang check [target] [--refines SPEC] [--no-z3] [--require-e3] [--json]` — Multi-file project check with `ProofCache` & lockfile verification.
- `skylang verify-cert <proof_cert.json> [--source <dir|file.lx>] [--strict-no-oracle] [--native]` — Zero-Z3 independent certificate verification. `--source` requires the certificate's contract IR to equal the source's; pass `--native` to delegate to the zero-dependency Rust `skylang-verify` binary in `rust/crates/skylang-e3/` (`--ir <contract_ir.json>`).
- `skylang worlds [target] [--max-worlds N]` — Enumerate Z3 AllSAT logical worlds and free dimensions.
- `skylang collapse [target] [--plan | --defaults | --choices FILE] [--out FILE]` — Deterministically collapse an open-DoF spec into a verified realization.
- `skylang lock [target]` / `skylang migrate [target] [--apply]` — Pin lockfile digests (`skylang.lock.json`) and generate Z3-verified numbered SQL migrations.
- `skylang build [target] [--out dist]` — Emit deployable Express/PG16 server (`/livez`, `/readyz`, `/metrics`, `traceparent`, `SIGTERM` drain), `outbox_worker.ts`, `Dockerfile`, `docker-compose.yml`, Wasm modules, and React UI.
- `skylang studio [target]` — Launch local disk-synced SkyLang Studio workbench.
- `skylang lsp [--no-z3] [--native]` — Run stdlib JSON-RPC 2.0 Language Server over stdio (or pass `--native` to delegate to the zero-dependency Rust `skylang-native` server in `rust/crates/skylang-core/`).
