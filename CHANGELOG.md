# Changelog

All notable changes to SkyLang are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.8.0] - 2026-12-26

Ships the zero-Python static `skylang` toolchain (`R1` through `R12`), brownfield importers, `--target rust` and `--target go` production backends, native `skylang studio`, zero-dependency Rust Forge `.z -> .wasm` compilation, fabric bundling, and the SkyLang-built Registry control plane. Full release notes: [`docs/V1_8_RELEASE_NOTES.md`](docs/V1_8_RELEASE_NOTES.md).

### Added

- Multi-target full expressiveness and live Registry fabric (`#155`, `R12`): Added `List<T>`, indexing, `.length`, `null` lowering, bounded `for`/`while` loops (`LOOP_LIMIT_EXCEEDED`), principal-field SQL predicate pushdown, policy-checked FK `include:` joins, SSE `seam` routes, and live subprocess `fabric` dispatch (retries, `SKYLANG_IDEMPOTENCY_KEY`, compensation) across `--target rust` and `--target go`; wired compiled Rust `CertVerifier` live into `services/registry/SkyLangRegistry.lx`.
- Zero-Python `ui-conformance`, Rust Forge-Wasm compiler, and fabric bundling (`#154`, `R11`): Embedded `ui_conformance.mjs` for native `skylang ui-conformance`, emitted `skylang.ui_ir.v0.1`, added zero-dep Wasm-safe `forge_wasm.rs` (`.z -> .wasm`), and bundled compiled native fabrics and Wasm assets in `skylang build` (with `--no-compile-fabrics` opt-out).
- SkyLang-built Registry and cert attestation control plane (`#153`, `R10`): Added `services/registry/` (`SkyLangRegistryCore.lx`, `SkyLangRegistry.lx`, `fabrics/CertVerifier/`) verified across `node`, `rust`, and `go` targets with live PostgreSQL 16 conformance tests.
- Zero-Python `skylang studio` server and Loom UI membrane dogfooding (`#152`, `R9`): Added native Rust HTTP/1.1 + SSE `studio.rs` and dogfooded `StudioWorkbench.lx` inside `studio/`.
- `--target rust` (Axum + SQLx) and `--target go` (`net/http` + `pgx/v5`) emitters with full policy, transition, outbox, query, workflow, `cron`, and observability parity (`#147`, `#148`, `#150`, `#151`, `R6`/`R7`).
- Native zero-Python `check-ui`, `fabric new`, `merge`/`git-merge-driver`, and expanded Z3 obligations (`#149`, `R8`).
- Brownfield importers (`#145`, `#146`, `R5`): Zero-Python `skylang import sql|prisma|express|project` and MCP tool hardened against 8 open-source repositories.
- Unified static `skylang` binary, native LSP, native MCP, and zero-Python Alpine 3.20 CI (`#144`, `R4`).
- Optional external `z3` SMT-LIB2 subprocess bridge (`#143`, `R3`).
- Native zero-dependency Rust production emitters (`#139` to `#142`, `R2-A`, `R2-B`, `R2-C1`, `R2-C2`): SQL DDL, OpenAPI 3.0.3, screens, lockfile schema-diff migrations, TypeScript/Express routers, `server.ts`, `client.ts`, outbox, Terraform, and build bundle.
- Full Loom AST and corpus parity (`#136` to `#138`, `R1-A`, `R1-B`, `R1-C`): Replaced skip stubs with structured parsers, `ergonomics.rs` desugaring, `skylang.contract_ir.v1.5` parity, and `skylang-native parse --detail [--desugar]`.
- Loom `v1.8` expressiveness (`#125` to `#134`): `Db.where` `||`/`!`/column comparisons/`contains`/`starts_with`/`in_list`, multi-file hardening, `skylang migrate` index/unique/enum evolution, typed `error` and reusable `guard`/`uses`, XState-style `when` and exhaustive `on reject Target.Case`, `default principal` + implicit `caller`, `retry_policy`, unbounded `Text`, `Db.delete`, `workflow if/else`, screen-to-workflow `send`, `cron` triggers, and `CreateAppOptions`.

### Changed

- Synchronized 11 release manifests to `1.8.0` (adding `packaging/homebrew/skylang.rb` and `packaging/npx/package.json` to `tooling/check_release_versions.py`), defaulted `skylang.useNativeLsp` to `true` in `editors/vscode`, expanded Loom TextMate grammar for `v1.5` to `v1.8`, smoke-tested static release binaries across Linux/macOS/Windows, recomputed `SHA256SUMS.txt` across all release assets, and gated PyPI OIDC upload behind `vars.ENABLE_PYPI_PUBLISH == 'true'`.
- Formally archived the legacy Plane A bare-metal host-retirement goal (`Loom -> Forge -> Clay Y0 -> ELF`, sealed at `W landed`) as historical research and adopted the Rust static-binary Python toolchain retirement roadmap (`R1` to `R4`) in [`docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md) (`#135`), updating `docs/ROADMAP.md`, `docs/ARCHITECTURE_SPECIFICATION.md`, `docs/SKYLANG_STACK_IDENTITY.md`, `docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`, `README.md`, and `AGENTS.md`.

## [1.7.0] - 2026-12-24

Closes five Loom compiler gaps surfaced by stress-testing five real full-stack applications (`launchfizz_core`, `vesperspatial_core`, `documenso/documenso`, `calcom/cal.com`, and `dubinc/dub`), and hardens generated workflow HTTP endpoints discovered during live PostgreSQL 16 + Express + fabric dogfooding. Full release notes: [`docs/V1_7_RELEASE_NOTES.md`](docs/V1_7_RELEASE_NOTES.md).

### Added

- Verified screens and `mirrors Entity.field` now support `Quantity`, `Currency`, `Optional<Quantity>`, and `Optional<Currency>`, including expected `Currency(CODE)` propagation for `Decimal` literals and `some(...)` widening (#120).
- Workflow `call` steps now resolve field projections on `principals` and `entities` with FK-to-UUID compatibility (`LXF001`) (#121).
- `Db.group` now supports grouping directly by FK `ref<Entity>` fields with `key: UUID` (or `Optional<UUID>` for optional FKs) alongside `key: ref<Entity>`, and entity names resolve before `record` fields so `ref<Entity>` works inside records (#121).
- Partial unique index SQL emission now accepts the `row.` qualifier (`where row.<field>`, `row.<field>.isNone`, `row.<field>.isSome`) while keeping entity `CHECK` constraints strictly guarded (#121).
- Cursor-paginated `Page<E, N>` queries now support `1 <= N <= 100` (`MAX_PAGE_LEN = 100`, keeping `MAX_BOUNDED_LIST_LEN = 32` for `List` and `Map`) using O(1) symbolic-length Z3 allocation whenever elements are not indexed, quantified, or iterated (#122).

### Security

- Generated `POST /api/workflows/<slug>` routes now mount `requirePrincipalMiddleware` whenever a workflow declares a `principal` parameter and overwrite `wfInput[principal]` from verified JWT claims (`res.locals[SKYLANG_PRINCIPAL_LOCAL]`). Generated `client.ts` now emits `<Workflow>WorkflowClientInput = Omit<<Workflow>WorkflowInput, "<principal>">` for authenticated workflows (#123).

## [1.6.0] - 2026-12-23

Effect-safe polyglot fabrics, read-side queries with FK joins and cursor pagination, Verified Screens v2 (`mirrors`, `scope`, `scoped state`, `collection`, `canDispatch`, `check-ui`, `ui-conformance`), UIVerify Stage 1/1b/2/2b benchmarks with locked backend contracts, and the 60-second client-side Wasm interactive demo. Full release notes: [`docs/V1_6_RELEASE_NOTES.md`](docs/V1_6_RELEASE_NOTES.md). Benchmarks: [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

### Added

- 60-second interactive Rust Wasm "Passes Tests, Fails Proof" demo in `academy/` (`https://learn.skylang.dev`) and inline live playground in `site/` (`https://skylang.dev`), with three live-editable scenarios (Reserve Floor Bypass, Support IDOR + State Jump, Forge `.z` Fee Kernel) (#16, #28).

- Loom screens can declare `scope`, `scoped state`, and `collection` projections. LXU207 requires handlers to restore scoped state to its initial value when the scope changes. Generated stores clear collections on scope changes, ignore collection updates for a different scope, and use the declared scope for browser history (#113).

- Loom screen state can declare `mirrors Entity.field` so the verifier checks fully mirrored contract preconditions at each send. Generated screen stores and the React `useScreen` hook expose `canDispatch(event)` for checking whether a control should be enabled (#112).

- UIVerify has a SkyLang starter and reference console with verified Loom screens, a locked PayoutRail transport, and compiler and UI checks before bundling. See the [screens guide](docs/SCREENS.md) for workflow and examples (#91).

- Run `skylang check-ui <ui_path>` to catch direct generated-client imports and network calls in rendering code. Pass `--build-dir` to also catch browser history mutations when a Loom screen declares a route, `--allow-file` to exempt a transport adapter, or `--json` for structured diagnostics (#89).

- Loom screen builds emit `screens/<Name>.hooks.json` for state, derives, and stitch actions. Use `skylang ui-conformance <build_dir> --bundle <app.js>` to check a browser rendering against the generated core with seeded two-window jsdom sequences. Pass `{ monitor: true }` to `createScreen` to check invariants and include the event trace in failures (#90).

- `skylang build` generates typed TypeScript screen stores, a browser history binding, and a React `useScreen` hook for Loom screens. Dispatch runs screen guards before committing changes and sends requests with a fresh idempotency key per attempt (#88).

- `skylang check` verifies Loom screen invariants, send guards, reject handling, and single-flight behavior. Diagnostics include event traces and server-checked preconditions. Use `check --out` or `build` to write the results to `ui_ir.json` (#87).

- Loom supports brace-form `screen Name via Stitch { ... }` declarations with typed UI state, routes, and handlers. `skylang build` emits a separate `ui_ir.json` artifact for projects with screens (#86).
- `skylang build` generates matching TypeScript SDK types and OpenAPI schemas for joined rows, cursor pages, and scalar and grouped aggregates. SDK type guards expose `INVALID_CURSOR` and `AGGREGATE_OVERFLOW` on the queries that can return them (#98).
- Loom queries support policy-checked `Db.count`, `Db.sum`, `Db.min`, `Db.max`, and `Db.group`. Declare grouped results as a bounded list of records with `key`, `count`, and `sum` fields. Empty counts and sums return zero, empty minima and maxima return `null`, and results outside the Loom numeric range return HTTP 400 `AGGREGATE_OVERFLOW` (#97).
- Loom queries can order indexed fields with `Db.where(..., order_by: [field asc, id desc])`, ending with a unique, non-null field. A `Page<Entity, N>` query returns `items` and an opaque `next_cursor`. Pass that value as `cursor` to continue, and use `limit` to request between 1 and N items per page. Invalid cursors return HTTP 400 `INVALID_CURSOR` (#96).
- Loom queries support depth-one FK joins with `Db.where(..., limit: N, include: [field])`. The original FK stays on the base row, and `included.field` contains the joined row or `null` when it is missing or any target read policy denies access (#95).

- Run headless UIVerify Stage 1 React trials with `python -m benchmarks.uiverify.run_uiverify stage1`. The runner scores agent or mock submissions against the full oracle and writes trial results and a Markdown summary (#94).
- Reproduce UIVerify Stage 1b with `stage1 --ticket product`. Trial JSON and Markdown summaries identify the ticket variant, and the benchmark report records the Stage 1 and Stage 1b baselines (#104).
- UIVerify Stage 0 now scores eight deterministic UI trapdoors and 200 seeded two-window fuzz sequences, with a plain React starter and a reference console (#84).
- UIVerify Stage 0 benchmark with a jsdom driver, deterministic two-tab observations, and a React payout console backed by the PayoutRail reference (#83).
- PayoutRail Stage 0 benchmark for vendor payouts, with Python, TypeScript, and SkyLang starters, a verified Loom reference with fee and payment fabrics, and a seeded PostgreSQL 16 oracle for retries, crash recovery, and concurrent payouts (#71).
- `skylang build` generates typed TypeScript SDK responses for contracts, queries, seams, and workflows, including persisted workflow step results. Contract reject-code unions and type guards narrow errors thrown as `SkyLangApiError`.
- Scaffold Python, TypeScript, and Rust fabrics with `skylang fabric new` or the MCP `fabric_scaffold` tool. Both return pasteable Loom declarations and an optional effect workflow example. See [the fabrics guide](docs/FABRICS.md).
- Generated services return `FABRIC_PAYLOAD_TOO_LARGE` for fabric payloads above `max_payload_kb` (default 1024), with HTTP 413 for requests and 502 for responses. Server logs include rate-limited child stderr with a `[fabric:<Name>]` prefix, and `/metrics` reports calls by outcome and latency per fabric function. Circuits return HTTP 503 with `FABRIC_CIRCUIT_OPEN` after `breaker_failures` consecutive failures (default 5) and admit one probe after `breaker_cooldown_ms` (default 10000). Unknown fabric options report `LXF001`.
- Loom `typescript` (or `ts`) fabrics run in the generated Node service with runtime contract guards and async timeouts. Use `manifest "./package.json"` to install npm dependencies in the generated Docker image. Workflow calls pass the stable idempotency key as a final `context?: { idempotencyKey: string }` argument.
- Durable Loom workflow steps can `call` pure or effect fabric functions outside database transactions, bind their results, retry transient failures, and compensate completed steps on failure. Workflow fabric delivery is at-least-once with a stable idempotency key. Rust fabric functions can read the key with `crate::skylang_idempotency_key()`.
- Loom fabric functions are pure by default. Mark external effects with `effect fn`. Calls to effect functions from contracts and other verified Loom code halt compilation with `LXF003`. Seam handlers can still call them.

### Changed

- UIVerify's SkyLang arm now locks backend entity, store, record, and contract declarations in `console.lx` (by Contract IR digest, stores, records, and reject codes) so agents cannot silence `LXU203` by weakening server preconditions, and `docs/BENCHMARKS.md` records the Stage 2 and Stage 2b 6-model benchmark tables.

- UIVerify's SkyLang arm uses a mirrored balance, tenant-scoped state and payout rows, and generated `canDispatch` checks. The unmodified starter halts before deployment with affordability and scope diagnostics (#114).

- Fabric diagnostics `LXF001` and `LXF003` provide repair hints for invalid declarations and misplaced effect calls.
- Fabric calls await asynchronous child processes, so slow calls no longer block other requests to the generated Node server.

## [1.4.0] - 2026-12-20

Re-locked E3 v2 verification kernel, multi-file native/Wasm resolution, five Loom expressiveness waves, `skylang.repair.v1` + `skylang mcp`, `skylang git-merge`, release automation, and the 36-trial 2-domain benchmark report (`ClearLedger-Crucible` + `AllocVerify`). Full release notes: [`docs/V1_4_RELEASE_NOTES.md`](docs/V1_4_RELEASE_NOTES.md). Benchmarks: [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

### Fixed

- Upgraded `_check_dafny_routes_bound` in `benchmarks/allocverify/run_allocverify.py` and `benchmarks/crucible/run_crucible.py` to soundly handle helper-forwarded dynamic `getattr(domain, fn_name)` and dict-lookup dispatch; removed the obsolete pre-Wave-3 `LXP001` list-indexing hint in `src/skylang/loom/parser.py` and wired `tests/test_diagnostic_hints.py` into `.github/workflows/ci.yml` (#61).
- Synthesize pre-state FK target rows for unconditional `relation` bindings when the target entity is not explicitly loaded (enabling shared-FK congruence in `Db.where` and pairwise proofs without dummy `Db.get` lookups), add targeted `LXP001` remediation hint when `Db.get(...)` omits `else reject(...)`, and catch `IsolationError` per arm in `benchmarks/allocverify/run_allocverify.py` (#59).
- Assume pre-state pairwise and partial-unique induction hypotheses on updates, short-circuit `&&`/`||`/`==>` RHS side-condition checks in symbolic execution, and propagate pre-state `relations_by_entity` onto `Db.where` and pairwise sibling witnesses in Z3 verification (#57).
- Sort same-table top-level row locks by deduplicated runtime key order in the emitted TypeScript runtime to prevent PostgreSQL `40P01` deadlocks under bidirectional concurrent updates (#35).
- Propagate `Enum(...)` `type_args` domain axioms across Z3 verification, world enumeration, and refinement checking; bind `actor` and `row` types inside update-policy scopes; and print failed obligations and counterexamples in `skylang check` output (#29).
- Emitted `requirePrincipalMiddleware` in `auth.ts` now falls back to RFC 7519 `claims.sub` when a Loom `principal` declares `id`, the JWT omits `id`, and no explicit `sub` field is declared; explicit invalid `id` claims still fail closed with `401` (#40).
- Stage 1 trials accept standard dependency and build artifacts in agent workspaces, preserve partial timeout transcripts, and record the Phase 1 database seed as setup metadata. The neutral SkyLang primer covers the Loom syntax and generated service runtime used by both phases.
- Require Loom contracts to finalize constructed and looked-up rows before saving and reject repeat saves of a binding. The Rust frontend checks every binding in a multi-argument save, and the browser runtime persists each one.
- Check Loom creation policies against final row values before commit, and apply state-machine transitions only to looked-up rows.
- LedgerGuard benchmark starters fail when migrations cannot be loaded. Stage 0 verifies all three starter boots against PostgreSQL 16 and checks both baseline certificates with the native verifier.
- R2 core audit: standalone server imports no longer require migration files; scoped update policies agree across compiler/checkers; Contract IR v1.5 versions Loom v1.4 scopes and ensures; browser runtime uses pre-state snapshots and scoped policies/invariants.

### Added
- **Documented benchmarks (`docs/BENCHMARKS.md`):** published complete 36-trial, 2-domain empirical benchmark report covering `ClearLedger-Crucible` (finance) and `AllocVerify` (GPU scheduling) across Python, TypeScript, Dafny 4.11 + Python, and SkyLang (#61).
- `AllocVerify` non-ledger 4-arm benchmark (`benchmarks/allocverify/`, Python, TypeScript, Dafny 4.11, and SkyLang) covering GPU cluster capacity/power invariants, multi-cluster rebalancing, bounded-quantifier batch admission, pairwise non-overlapping reservations, partial unique active workload keys, verified `ClusterHeadroom` query, live PG16 concurrency races, 400-step fuzzer, and zero-spend Stage-0 suite (`tests/test_allocverify_stage0.py`, #57).
- Verified read `query` postconditions (`query Name(...) -> Type ensures expr { ... }` in Core and Pythonic Loom) with definite-return lowering checks, symbolic return-value folding via `ite_sym`, Z3 verification of `ensures` over `result` and `on read` policies, and direct branching `return` emission in TypeScript (#53).
- Pairwise entity invariants (`invariant Name pairwise (a, b): expr`) with Z3 sibling-row + `Db.where` completeness premises, intra-transaction co-write checks, PostgreSQL `pg_advisory_xact_lock` transaction serialization, and conditional partial unique indexes (`unique (...) where expr` -> `CREATE UNIQUE INDEX ... WHERE ...`) (#52).
- Expression-level bounded quantifiers (`forall`, `exists`, `sum`, `count` with `x => expr`) and bounds-checked array indexing (`xs[i]`) across Loom grammar, AST, lowering, Z3 bounded unrolling (with guarded inner side conditions and `sum` overflow checks), and TypeScript emission (#51).
- Pure specification logic operators and helpers: implication `==>`, conditional value expression `if c then a else b` (with guarded side conditions), unary negation `-x` (with overflow check), modulo `%` (with non-negative/positive side conditions), `abs`/`min`/`max` builtins, and complete `def` inlining across invariants, refinements, abstract contracts, SQL emission, and world enumeration/refinement (#49).
- Multi-row PK congruence (`id1 == id2 ==> row1_pre == row2_pre`) in Z3/`WorldDiff`, universal dependent-lookup `ALIASED_ROW_MUTATION` (HTTP `409`) runtime guards with matching Z3 co-mutation non-aliasing premises, and the `distinct(e1, e2, ...)` builtin across lowering, Z3, TypeScript, and SQL (#47).
- Standardized `skylang.repair.v1` JSON repair payloads (`"repair"` key across `check --json`, `compile --json`, `build --json`, `collapse --json`, and `merge`) with exact Core/Pythonic source spans, extracted hints, Z3 counterexamples, and parsed `unsat_core` arrays, plus zero-dependency stdlib MCP guardrail server `skylang mcp` (`docs/AGENT_REPAIR_AND_MCP.md`, #10).
- Multi-contract `WorldDiff` three-way merge (`merge_program_worlds`, `kind="three_way_program"`) and drop-in Git custom merge driver `skylang git-merge` (`%O %A %B [%L] [%P]`, `--install [repo_dir]`, `--hook`) catching both exclusive `WorldDiff` verdicts and silent cross-contract Z3 verification/DoF conflicts (`docs/GIT_MERGE_DRIVER.md`, #11).
- Dafny 4.11 formal-verification comparison arm (`base/dafny`, `reference/dafny_crucible`, AST-checked route bindings, bypass rejection, and `tests/test_crucible_dafny_stage0.py`) for `ClearLedger-Crucible` (#43).
- Frontier multi-module evolution, semantic merge, synthetic scale generator, and concurrency benchmark suites (ClearLedger-Amend, ClearLedger-Merge, ScaleGen, ClearLedger-Trapdoor, and ClearLedger-Crucible) (#31).
- Multi-arm sequential drift and adversarial Stage 0 benchmark suites (ClearLedger-10, VaultCore-18, VaultCore-Guardrails, and LeaseMesh) (#30).
- Stage 1 subscription CLI pilots for Codex, Claude Code, and Antigravity, with external per-arm toolchains, transcript contamination checks, and separate isolation-tier reports (#26).
- Actionable `; hint: ...` remediation guidance on common `LXS001` control-flow/binding lowering errors (`Db.save`, `Db.where`, entity construction, `emit`, `set`) and `LXP001` syntax errors (chained `.is_none()`/`.is_some()`/`.unwrap()`/`.len()` calls and bare local assignments missing `let`/`set`) (#39).
- Deterministic LedgerGuard Stage 1 trial runner with a neutral Loom and Forge primer, isolated headless sessions, hidden PostgreSQL 16 checks, and escape-rate reports (#24).
- **Public landing site for `https://skylang.dev` (`site/`, `#8`):**
  - Added static responsive landing page (`site/index.html`, `site/styles.css`, `site/favicon.svg`, `site/og-card.png`, `site/README.md`) presenting SkyLang's four pillars (Loom, Forge/Clay, DoF/WorldDiff, and re-locked E3 v2), quickstart CLI workflow (`skylang doctor` / `init` / `check` / `build` / `verify-cert`), and direct links to `connerkup/skylang` and `https://learn.skylang.dev` with automated HTML/link validation in `tests/test_site_landing.py`.
- **Packaging & release automation (`#5`):**
  - Added `repository.workspace`, `homepage.workspace`, `keywords`, `categories`, and pinned intra-workspace versions on `skylang-e3`, `skylang-core`, and `skylang-wasm` plus `editors/vscode/{LICENSE,.vscodeignore}` so `cargo publish --dry-run --workspace`, `python -m build`, and `@vscode/vsce package` verify continuously in `.github/workflows/ci.yml`.
  - Added tag-triggered `.github/workflows/release.yml` (PyPI OIDC Trusted Publishing, ordered crates.io upload, VS Code Marketplace upload, GitHub Release assets + `SHA256SUMS.txt`), `tooling/check_release_versions.py`, `docs/RELEASE_PROCESS.md`, and `tests/test_release_packaging.py`.
- **CLI onboarding DX (`skylang init` & `skylang doctor`):**
  - Added `skylang init [dir]` (`loom-forge` default template with Forge `.z` + Loom policies/transitions/invariants, plus pure constructive `e3` template) producing projects that pass `skylang check`, `skylang build`, and `skylang verify-cert` out of the box.
  - Added `skylang doctor` (`--strict`, `--json`) checking Python, Lark, Z3, Node, Rust/Cargo/wasm32, native binaries (`skylang-native`/`skylang-verify`), and PostgreSQL with actionable diagnostics.
- **E3 v2 Charter item C2 (`ir_non_vacuity`) & E3 v2 checker re-lock:**
  - Bumped Contract IR schema to `skylang.contract_ir.v1.4` with canonical `"relations"` encoding (`[name, entity, [[fk_field, target_entity], ...], predicate_expr]`) across Python (`contract_ir.py`) and Rust (`skylang-core`), verified byte-identical on all 20 examples and multi-file projects.
  - Added pure ground non-vacuity checking (`check_ir_non_vacuity`, `non_vacuity.entity`, `non_vacuity.relation.<name>`) in both `kernel_e3/certificate.py` (873/900 code lines) and `skylang-e3/src/certificate.rs` (1,556/1,600 code lines).
  - Added symmetric constructive row witness synthesis in `kernel_e3/constructive.py` and `skylang-core/src/constructive.rs` with 0 Rust-only / 0 Python-only proofs (`tests/test_v13_proof_parity.py`) and bidirectional Python <-> Rust cross-verification (`tests/test_e3_v2_source_binding.py`, `tests/test_v11_rust_e3_verifier.py`), completing Charter v2 and re-locking the checker as E3 v2 (`docs/MOUTH_E_Z3_TCB.md`).
- **Multi-file `.lx` project resolution & virtual file map (`v1.3-5`):**
  - Added zero-dependency `skylang_core::project` (`load_project_from_map` and `load_project_from_disk`) with DFS post-order traversal, cycle/missing-module errors (`LXP001`), per-system merge + duplicate/header-conflict checks (`LXR001`), and fail-closed `unsupported` propagation (`LXE303`).
  - Wired multi-file loading into `skylang-native check` (with `--no-imports` opt-out), `skylang-native parse --project`, and `skylang-native lsp` (cross-file hover, go-to-definition, and live unsaved-buffer diagnostics refresh).
  - Exposed virtual file map exports `wasm_analyze_project`, `wasm_hover_project`, `wasm_seed_project`, and multi-file `wasm_execute` in `skylang-wasm` with typed wrappers in `academy/src/wasmEngine.ts`.
  - Tightened `tooling/contract_ir_parity.py` (`grid_control_tower` and `polyglot_control_plane` byte-identical project IR) and `tooling/proof_parity.py` / `tests/test_v13_proof_parity.py` (98/98 and 4/4 modeled obligations agree, 0 `rust_only_proved`).
- Open-source engineering governance: structured GitHub issue templates (`.github/ISSUE_TEMPLATE/`), updated PR template, `CHANGELOG.md`, and issue-first workflow policy in `CONTRIBUTING.md` and `AGENTS.md`.

### Changed
- Persist the content-addressed `ProofCache` and Farkas LP witness cache across `skylang check` / `skylang build` invocations under `SKYLANG_CACHE_DIR` (defaulting to the OS temp directory) and skip the duplicate `allow_callees=True` Farkas LP pass when no constraint row carries a callee tag (#37).
- Rewrote `README.md` front door around SkyLang's 4-pillar product vision (Polyglot Weaving Frame, DoF & World Collapse, Progressive Typing/Seams, E3 Constructive Core + Z3 Oracle), verified upfront Loom snippet, active `v1.4.0`–`v1.6.0` milestones, and complete monorepo table.
- Upgraded GitHub Actions workflow `.github/workflows/ci.yml` to `actions/checkout@v7`, `actions/setup-python@v7`, and `actions/setup-node@v7` with PR concurrency cancellation.

## [1.3.0] - 2026-12-12

Initial public open-source release on [`connerkup/skylang`](https://github.com/connerkup/skylang). Full release notes: [`docs/V1_3_RELEASE_NOTES.md`](docs/V1_3_RELEASE_NOTES.md).

### Added
- **Rust & Wasm frontend parity (`v1.3-0` through `v1.3-4b`):** `skylang-native` parses 20/20 example `.lx` files with identical structural summaries to the Python reference (`tooling/frontend_parity.py`), failing closed (`LXE303`) on unsupported declarations, with exact decimal literals, Python numeric-tower parity, and 44/44 symmetric zero-Z3 proof parity (`tooling/proof_parity.py`).
- **E3 v2 source-bound proof certificates (`skylang.proof_cert.v2`, Contract IR `v1.3`):** Byte-identical Python/Rust Contract IR (`docs/E3_CONTRACT_IR_V1.md`), `ir_farkas` invariant and overflow binding, and symmetric `ir_transitions`, `ir_policy`, `refine`, `elif`, and `Currency` minor-unit decimal verification.
- **Browser Live Run, Forge & Clay Wasm, and Academy `v1.3`:** Client-side deterministic Loom execution (`wasm_seed_state`, `wasm_execute`), browser Forge (`.z`) and Clay (`.ly`) verification/lowering/VM runtime in `skylang-wasm`, and 22 guided lessons across 8 tracks plus 13 Sandbox templates in `academy/` (`https://learn.skylang.dev`).
- **Baseline tooling & docs:** `skylang --version`, unified `1.3.0` versions across Python/Rust/Studio/Academy/VS Code, `SECURITY.md`, and modularized `skylang-core` constructive prover (`constructive/{domain,predicates}.rs`).

### Historical Milestones (Pre-Public Release)
- [`docs/V1_2_RELEASE_NOTES.md`](docs/V1_2_RELEASE_NOTES.md) (`v1.2`: `skylang-wasm` and SkyLang Academy)
- [`docs/V1_1_RELEASE_NOTES.md`](docs/V1_1_RELEASE_NOTES.md) (`v1.1.0`: zero-dependency Rust `skylang-e3`, `skylang-core`, native LSP, MIT license)
- [`docs/V1_RELEASE_NOTES.md`](docs/V1_RELEASE_NOTES.md) (`v1.0.0`: `--require-e3`, `skylang collapse`, fabrics, scalable runtime, LSP)
