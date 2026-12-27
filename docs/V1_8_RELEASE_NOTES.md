# SkyLang `v1.8.0` Release Notes

SkyLang `v1.8.0` ships the zero-Python static `skylang` toolchain (`R1` through `R12`), completing the transition away from Python as a required compiler or CLI runtime while expanding Loom expressiveness, brownfield onboarding, multi-target backend emission (`node`, `rust`, `go`), native Studio, Forge-to-Wasm compilation, and live dogfooding.

## Highlights

### 1. Loom `v1.8` Ergonomics and Expressiveness (`#125` to `#134`)

- **Query predicates and migrations (`#125` to `#127`):** `Db.where` supports `||`, `!`, bare `Bool` fields, and row-column comparisons; multi-file imports harden screens, fabrics, manifests, and `canonical_lx`; `skylang migrate` handles index, unique/partial unique, and `Enum` variant evolution.
- **Solidity-style errors and reusable guards (`#128`):** Typed `error` declarations and composable hygienic `guard` preconditions (`uses`).
- **XState-style screens and Effect-TS exhaustiveness (`#129`):** `when` screen guard blocks and exhaustive per-code `on reject Target.Case` handlers.
- **Implicit caller and workflow retries (`#130`):** `default principal` with implicit `caller` injection, workflow `retry_policy`, and screen `send` principal omission.
- **Text and search predicates (`#131` to `#132`):** Unbounded `Text` scalar type, `Optional<String|UUID|Text>` in verified screens, `Db.delete(...)`, and `Db.where` `contains`, `starts_with`, and `in_list` predicates.
- **Workflow branching and cron (`#133` to `#134`):** `workflow` `if/else` branching, screen `send` targeting workflows, first-class `cron` triggers with constant-time auth, and `CreateAppOptions` webhook/route hooks.

### 2. Zero-Python Static Rust Toolchain (`#135` to `#144`, `R1` to `R4`)

- **Architecture pivot (`#135`):** Formally archived Plane A bare-metal `Clay Y0 -> ELF` host retirement as historical research (`W landed`) and adopted the static Rust toolchain roadmap in [`docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md).
- **Full Rust frontend and Contract IR parity (`#136` to `#138`):** Zero-dependency `skylang-core` parses and desugars the complete Loom corpus with `skylang.contract_ir.v1.5` parity and fail-closed `LXE303`.
- **Native production emitters (`#139` to `#142`):** Zero-dependency Rust SQL DDL, OpenAPI 3.0.3, lockfile/schema-diff migrations, screen resolver/emitter, TypeScript/Express routers (`server.ts`, `client.ts`, queries, workflows, seams, outbox, Terraform), and full-stack build bundling.
- **Optional external Z3 SMT-LIB2 bridge (`#143`):** Invokes an optional external `z3` binary over SMT-LIB2 pipes for obligations outside the constructive E3 fragment (`WorldDiff`, quantifiers, nonlinear/two-state invariants, screens); `--no-z3` and `--strict-no-oracle` need zero external binaries.
- **Unified static `skylang` CLI and native MCP (`#144`):** Single static binary with native JSON-RPC 2.0 `lsp` and `mcp`, verified end to end on zero-Python Alpine 3.20 CI.

### 3. Brownfield Onboarding (`#145` to `#146`, `R5`)

- Added native zero-Python `skylang import sql|prisma|express|project` and corresponding MCP tooling, hardened against an 8-repo open-source sweep, emitting starter `.lx` specs and deterministic agent lift plans.

### 4. Multi-Target Production Backends (`#147`, `#148`, `#150`, `#151`, `#155`, `R6`, `R7`, `R12`)

- **Rust target (`--target rust`):** Generates Axum + SQLx + PostgreSQL 16 services with policy checks, state transitions, transactional outbox, queries, durable workflows, `cron`, observability, bounded `for`/`while` loops (`LOOP_LIMIT_EXCEEDED`), `List<T>`, `null` lowering, FK `include:` joins, SSE `seam` routes (`tokio::sync::broadcast`), and live subprocess `fabric` dispatch with retry and compensation.
- **Go target (`--target go`):** Generates `net/http` + `pgx/v5` + PostgreSQL 16 services with matching policy, transition, outbox, query, workflow, `cron`, observability, bounded loops, `List<T>`, FK `include:` joins, zero-dep stdlib SSE `seam` routes, and live subprocess `fabric` dispatch.

### 5. Native Tooling, Studio, Forge-Wasm, and Dogfooding (`#149`, `#152` to `#154`, `R8` to `R11`)

- **Zero-Python CLI tooling (`#149`, `#154`):** Native `check-ui`, `fabric new`, `merge`/`git-merge-driver`, expanded Z3 obligations, embedded `ui-conformance` runner, `skylang.ui_ir.v0.1` emission, zero-dependency Rust Forge `.z -> .wasm` compiler (`forge_wasm.rs`) matching linear-memory ABI and fuel-trap semantics, and cross-target fabric bundling (`--no-compile-fabrics` opt-out).
- **Native Studio (`#152`):** Zero-Python Rust HTTP/1.1 + SSE `skylang studio` server with Loom UI membrane dogfooding (`StudioWorkbench.lx`).
- **SkyLang-built Registry control plane (`#153`, `#155`):** `services/registry/` dogfoods `SkyLangRegistryCore.lx`, `SkyLangRegistry.lx`, and a live compiled Rust `CertVerifier` fabric across Node, Rust, and Go targets with live PostgreSQL 16 conformance tests.

### 6. Packaging and Editor Defaults

- All 11 release manifests (including `packaging/homebrew/skylang.rb` and `packaging/npx/package.json`) are synchronized at `1.8.0` and enforced by `tooling/check_release_versions.py`.
- `editors/vscode` now defaults `skylang.useNativeLsp` to `true`, adds `/* ... */` block comment support, and highlights `v1.5` to `v1.8` Loom keywords and types.
- `.github/workflows/release.yml` smoke-tests each standalone OS binary (`x86_64-unknown-linux-musl`, `aarch64-apple-darwin`, `x86_64-pc-windows-msvc`), recomputes `SHA256SUMS.txt` across all uploaded assets, and attaches curated release notes.

## Installing `v1.8.0`

- **GitHub Releases (zero-Python static binaries):** Download `skylang-linux-x86_64-musl.tar.gz`, `skylang-darwin-arm64.tar.gz`, or `skylang-windows-x86_64.zip` from the `v1.8.0` release assets and verify against `SHA256SUMS.txt`.
- **Homebrew:** Install from `packaging/homebrew/skylang.rb`.
- **`npx` launcher:** `packaging/npx` (`@skylang/cli`) resolves `SKYLANG_BIN`, a local `rust/target/release/skylang`, `~/.skylang/bin/skylang`, or `skylang` on `PATH`.
- **Cargo (from source):**
  ```bash
  cargo install --path rust/crates/skylang-core --bin skylang
  ```
- **VS Code extension:** Install `skylang-vscode-1.8.0.vsix` from the release assets (native Rust LSP enabled by default).
- **Optional external solver:** Install `z3` on `PATH` only if you want SMT discharge beyond the built-in constructive E3 verifier.

## Operational Notes

- **Legacy Python package (`src/skylang/`):** Remains in the repository as an optional reference oracle for differential CI checks. PyPI publishing is gated behind `vars.ENABLE_PYPI_PUBLISH == 'true'` until maintainer-only issue `#73` (PyPI Trusted Publisher) is configured.
- **Registry tokens:** `crates.io` (`CARGO_REGISTRY_TOKEN`) and VS Code Marketplace (`VSCE_PAT`) uploads skip cleanly when secrets are absent while GitHub Release assets publish in full.
- **Forge `.wasm` execution across targets:** `skylang build` compiles Forge `.z` modules to `wasm/*.wasm` for all targets; Node and browser runtimes execute them directly, while Rust and Go targets execute compiled native fabrics over the subprocess fabric ABI.
