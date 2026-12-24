# SkyLang `v1.4.0` Release Notes

SkyLang `v1.4.0` completes the E3 v2 verification charter and re-locks the zero-dependency checker, adds multi-file `.lx` resolution across native Rust and browser WebAssembly, ships five Loom expressiveness waves (`distinct`, quantifiers, `pairwise` invariants, partial unique indexes, verified read queries), introduces the `skylang.repair.v1` agent repair loop, stdlib `skylang mcp` server, and drop-in `skylang git-merge` driver, automates multi-registry releases, and publishes a reproducible 36-trial 2-domain benchmark suite against Python, TypeScript, and Dafny 4.11.

## Highlights

1. **E3 v2 Charter Completion & Checker Re-Lock (`#3`)**
   - Bumped Contract IR schema to `skylang.contract_ir.v1.4` (and `v1.5` for Loom `v1.4` scopes and `ensures`) with canonical `relations` encoding byte-identical between Python and Rust across all 20 examples and multi-file projects.
   - Added pure ground non-vacuity checking (`check_ir_non_vacuity`, `non_vacuity.entity`, `non_vacuity.relation.<name>`) in both `kernel_e3/certificate.py` and `rust/crates/skylang-e3/src/certificate.rs`, plus symmetric constructive row witness synthesis (`0` Rust-only / `0` Python-only proofs) and bidirectional Python <-> Rust cross-verification.
   - Re-locked the E3 v2 checker within its hard budgets (`docs/MOUTH_E_Z3_TCB.md`).

2. **Multi-File Native `.lx` Imports & Wasm Virtual File Map (`#2`, `v1.3-5`)**
   - Added zero-dependency `skylang_core::project` (`load_project_from_map` and `load_project_from_disk`) with DFS post-order traversal, cycle/missing-module errors (`LXP001`), per-system merge and conflict checks (`LXR001`), and fail-closed `unsupported` propagation (`LXE303`).
   - Wired multi-file loading into `skylang-native check`, `skylang-native parse --project`, and `skylang-native lsp` (cross-file hover, go-to-definition, and live unsaved-buffer diagnostics).
   - Exposed `wasm_analyze_project`, `wasm_hover_project`, `wasm_seed_project`, and multi-file `wasm_execute` in `skylang-wasm` with typed wrappers in `academy/src/wasmEngine.ts`.

3. **Loom Expressiveness Waves 1-5 & Proof Engine Hardening (`#29`, `#35`, `#37`, `#39`, `#40`, `#47`, `#49`, `#51`, `#52`, `#53`, `#59`)**
   - **Wave 1 (`#47`):** multi-row PK congruence in Z3/`WorldDiff`, universal dependent-lookup `ALIASED_ROW_MUTATION` (HTTP `409`) runtime guards with matching non-aliasing premises, and the `distinct(e1, e2, ...)` builtin across lowering, Z3, TypeScript, and SQL.
   - **Wave 2 (`#49`):** pure specification logic operators (`==>`, `if c then a else b`, unary `-x`, `%`, `abs`/`min`/`max`) and complete `def` inlining across invariants, refinements, abstract contracts, SQL emission, and world enumeration/refinement.
   - **Wave 3 (`#51`):** expression-level bounded quantifiers (`forall`, `exists`, `sum`, `count` with `x => expr`) and bounds-checked array indexing (`xs[i]`) across grammar, AST, lowering, Z3 bounded unrolling, and TypeScript emission.
   - **Wave 4 (`#52`):** pairwise entity invariants (`invariant Name pairwise (a, b): expr`) with Z3 sibling-row + `Db.where` completeness premises, intra-transaction co-write checks, PostgreSQL `pg_advisory_xact_lock` serialization, and conditional partial unique indexes (`unique (...) where expr`).
   - **Wave 5 (`#53`):** verified read `query` postconditions (`query Name(...) -> Type ensures expr { ... }`) with definite-return lowering checks, symbolic `ite_sym` return folding, Z3 verification of `ensures` and `on read` policies, and branching TypeScript `return` emission.
   - **Soundness & performance hardening:** pre-state FK target row synthesis for unconditional `relation` bindings (`#59`), canonical sorted same-table lock ordering to prevent PostgreSQL `40P01` deadlocks (`#35`), persistent content-addressed SHA-256 `ProofCache` (`#37`), `Enum(...)` domain axioms and update-policy scoping (`#29`), RFC 7519 `claims.sub` JWT fallback (`#40`), actionable `LXP001`/`LXS001` remediation hints (`#39`, `#59`), and R2 core audit fixes (browser runtime pre-state snapshots, standalone server imports, final-row creation policy checks).

4. **Agent Repair Loop, MCP Server & Git Semantic Merge Driver (`#10`, `#11`)**
   - Standardized `skylang.repair.v1` JSON repair payloads (`"repair"` key across `check --json`, `compile --json`, `build --json`, `collapse --json`, and `merge`) with exact Core/Pythonic spans, hints, Z3 counterexamples, and `unsat_core` arrays, plus the zero-dependency stdlib MCP server `skylang mcp` (`docs/AGENT_REPAIR_AND_MCP.md`).
   - Added multi-contract `WorldDiff` three-way merge (`merge_program_worlds`) and drop-in Git custom merge driver `skylang git-merge` (`--install`, `--hook`) catching silent cross-contract Z3 verification/DoF conflicts (`docs/GIT_MERGE_DRIVER.md`).

5. **CLI Onboarding DX, Release Automation, Landing Site & 36-Trial Benchmarks (`#4`, `#5`, `#8`, `#31`, `#43`, `#57`, `#61`)**
   - Added `skylang init [dir]` (`loom-forge` and pure constructive `e3` templates) and `skylang doctor` (`--strict`, `--json`).
   - Added tag-triggered `.github/workflows/release.yml` (PyPI OIDC, ordered crates.io upload, VS Code Marketplace, GitHub Release assets + `SHA256SUMS.txt`), `tooling/check_release_versions.py`, `docs/RELEASE_PROCESS.md`, and static landing page `site/` for `https://skylang.dev`.
   - Shipped `ClearLedger-Crucible` and non-ledger `AllocVerify` 4-arm benchmarks (Python, TypeScript, Dafny 4.11 + Python, SkyLang), upgraded `_check_dafny_routes_bound` to soundly track helper-forwarded dynamic `getattr` dispatch, wired `tests/test_diagnostic_hints.py` into CI (removing the obsolete pre-Wave-3 list-indexing hint), and published [`docs/BENCHMARKS.md`](BENCHMARKS.md) covering all 36 isolated trials.

## Known Limits

- **Remaining native Rust/Wasm Loom surface gaps (`v1.5.0`, [`#9`](https://github.com/connerkup/skylang/issues/9)):** `stream`, top-level `fabrics`, `seam`/`stitch`, bounded `for`/`while` loops, and filtered `sum`/`count` remain fail-closed (`LXE303`) in `skylang-core` and `skylang-wasm`.
- **Interactive browser demo (`v1.5.0`, [`#16`](https://github.com/connerkup/skylang/issues/16)):** tracked separately in PR `#28`.
- **Polyglot fabric adapters (`v1.6.0`, [`#12`](https://github.com/connerkup/skylang/issues/12)):** hardened Python/Rust/Go/C++ adapters and planned JVM/Java runtime remain open.
- **Z3 oracle & Plane A scope:** non-linear arithmetic, loops, cross-entity relations, queries, and migrations stay on `proved_by_z3_oracle` in the Python CLI compiler. Plane A minimal-TCB `Y0` host retirement (`H0`) remains frozen at `W landed` (`docs/TCB_MVP.md`).
