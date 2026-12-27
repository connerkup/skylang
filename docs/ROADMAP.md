# SkyLang Development Roadmap

Operational status. Prefer witnessed altitude over aspiration.

Two planes share this repo:

- **Plane B (product):** the Loom compiler, locked zero-dependency Rust `skylang-e3` proof checker, Z3 automation oracle, production emitters (PostgreSQL + TypeScript/Express), embedded Forge/Clay Wasm 1.0 fabric, Studio, LSP, the Rust crates, and the browser Academy. This is where active work happens.
- **Plane A (formally archived historical research track, 2026-12-25):** the minimal-TCB Clay `Y0 -> bare-metal ELF` self-host climb, sealed at `W landed`. Formally archived as a product goal (not a future destination); see [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md). Its historical status is preserved verbatim below.

**ADR:** [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md) · **Release notes:** [`V1_RELEASE_NOTES.md`](V1_RELEASE_NOTES.md) · [`V1_1_RELEASE_NOTES.md`](V1_1_RELEASE_NOTES.md) · [`V1_2_RELEASE_NOTES.md`](V1_2_RELEASE_NOTES.md) · [`V1_3_RELEASE_NOTES.md`](V1_3_RELEASE_NOTES.md) · [`V1_4_RELEASE_NOTES.md`](V1_4_RELEASE_NOTES.md) · [`V1_6_RELEASE_NOTES.md`](V1_6_RELEASE_NOTES.md) · [`V1_7_RELEASE_NOTES.md`](V1_7_RELEASE_NOTES.md) · [`V1_8_RELEASE_NOTES.md`](V1_8_RELEASE_NOTES.md) · **Benchmarks:** [`BENCHMARKS.md`](BENCHMARKS.md) · **Spec:** [`LANGUAGE_SPEC_V1.md`](LANGUAGE_SPEC_V1.md) · **Changelog:** [`../DEVLOG.md`](../DEVLOG.md)

---

## Plane B: honest altitude (2026-12-26, `v1.8.0`)

Since `v1.4.0`, Plane B has shipped:

- **`v1.6.0`:** Effect-safe polyglot fabrics, read-side queries with FK joins and cursor pagination, Verified Screens v2 (`mirrors`, `scope`, `scoped state`, `collection`, `canDispatch`, `check-ui`, `ui-conformance`), UIVerify benchmarks, and the 60-second client-side Wasm interactive demo.
- **`v1.7.0`:** Five Loom compiler gap closures surfaced by real-world full-stack apps (`launchfizz_core`, `vesperspatial_core`, `documenso/documenso`, `calcom/cal.com`, `dubinc/dub`) plus JWT hardening on generated workflow HTTP endpoints.
- **`v1.8.0` (`R1` to `R12`, PRs `#125` to `#155`):** Loom ergonomics (`error`, `guard`/`uses`, `when`, exhaustive `on reject Target.Case`, `default principal` + `caller`, `retry_policy`, `Text`, `Db.delete`, `Db.where` `||`/`!`/`contains`/`starts_with`/`in_list`, `workflow if/else`, `cron`, `CreateAppOptions`), full zero-Python static Rust `skylang` binary with optional external `z3` SMT-LIB2 bridge, brownfield `skylang import sql|prisma|express|project`, `--target node|rust|go` emitters with loops/FK joins/SSE seams/live fabric dispatch, native `check-ui`/`ui-conformance`/`fabric new`/`merge`/`studio`, zero-dependency Rust Forge `.z -> .wasm` compiler, and `services/registry/` dogfood control plane with live compiled Rust `CertVerifier`.

Baseline layer breakdown (original `v1.4.0` snapshot, updated through `v1.8.0-dev` above):

| Layer | Status |
|---|---|
| **Python compiler** (`src/skylang/`, `skylang 1.4.0`) | Load-bearing reference implementation. Lark LALR(1) Loom frontend, Z3 verifier with persistent SHA-256 `ProofCache` and Waves 1-5 (`distinct`, `==>`, `if-then-else`, `-x`/`%`, `forall`/`exists`/`sum`/`count`, `xs[i]`, `pairwise` invariants, partial unique indexes, verified `query ... ensures`, FK target row congruence), E3 constructive kernel, emitters (SQL, TypeScript, OpenAPI, Docker), `skylang.repair.v1` + `skylang mcp`, `skylang git-merge`, `skylang init`/`doctor`/`build`/`check`/`collapse`/`worlds`/`lsp`/`studio`, and tag-triggered release automation. Parses all 20 example `.lx` files. |
| **E3 certificates** | **Re-locked as E3 v2.** `skylang.proof_cert.v2` carries the source's contract IR (`v1.4`); both checkers derive the obligation set from it (`E3_CONTRACT_IR_V1.md`). `--require-e3` fails closed (`LXE302`). Farkas proofs (`ir_farkas` for invariants and overflow), state-machine edges (`ir_transitions`), access policies (`ir_policy`), and concrete non-vacuity row witnesses (`ir_non_vacuity`, Charter C2) are content-bound directly to the IR within hard checker budgets; legacy Z3-produced witness kinds (`interval_eval`, `inductive_loop`, `congruence_case`) stay on `z3_oracle` per Charter Amendment 3. |
| **Rust E3 verifier** (`rust/crates/skylang-e3/`) | Zero-dep, all 9 witness kinds, differential parity with Python on `polyglot_control_plane` and tamper mutations (`v1.1-1`). |
| **Rust parser + prover + LSP** (`rust/crates/skylang-core/`) | Zero-dep. Resolves multi-file `.lx` projects (`project.rs`) across CLI (`skylang-native check`/`parse`), cross-file LSP diagnostics/hover/go-to-definition, and pure virtual file maps. Models `system`, `entity` fields/invariants/`transitions`, `principal`, `policy`, `refine`, `store`, and `contract` bodies (`require`/`ensure`, `let`, assignment, construction, `if`/`elif`/`else`, `return`/`outcome`) with exact `Currency` minor-unit decimals. `workflow`, `view`/`surface`, `fabric`, `forge` are recorded by name; `relation`, `query`, top-level `transition`, `stream`, `fabrics`, `seam`, `stitch` stay fail-closed (`LXE303`). Parses 20 of 20 example files and merges `grid_control_tower` & `polyglot_control_plane` with byte-identical Contract IR to Python. |
| **Rust Wasm** (`rust/crates/skylang-wasm/`) | `wasm32-unknown-unknown` build of `skylang-core` plus Forge/Clay and Live Run: single-file (`wasm_analyze`, `wasm_hover`, `wasm_seed_state`, `wasm_execute`) and virtual multi-file project (`wasm_analyze_project`, `wasm_hover_project`, `wasm_seed_project`, plus `files`+`entry` in `wasm_execute`), `wasm_verify_cert`, Forge/Clay exports, and SQL/TypeScript preview emitters (`emit_preview.rs`). |
| **Academy** (`academy/`, `https://learn.skylang.dev`) | Live v1.3. 22 guided lessons across 8 tracks (starting with Track 0 *Hello, SkyLang!*) + 6 Loom / 4 Forge / 3 Clay Sandbox templates with in-browser Live Run, 100% client-side on `skylang_wasm.wasm`. |
| **Studio** (`studio/`) | Non-TCB workbench over the Python compiler. |
| **VS Code** (`editors/vscode/`) | Builds in CI; `skylang.useNativeLsp` switches to the Rust LSP. Not published to the Marketplace. |
| **Distribution** | Public MIT repository at [`connerkup/skylang`](https://github.com/connerkup/skylang). PyPI, crates.io, and VS Code Marketplace releases planned. |

### Measured Rust parser gap

Source of truth: `python tooling/frontend_parity.py` and the ratchet in `tests/test_v13_frontend_parity.py`.

| Date / slice | Rust parses | Structural match with Python | Native `check` passes |
|---|---:|---:|---:|
| 2026-12-05, v1.2 baseline | 4 / 20 | 1 / 20 | 3 (2 of them silently skipping input) |
| after `v1.3-1b` (fail closed) | 4 / 20 | 1 / 20 | 1 (`polyglot_control_plane/ledger.lx`) |
| after `v1.3-2` (decimals, continuation) | 18 / 20 | 10 / 20 | 1 |
| after `v1.3-3` (declarations) | 20 / 20 | 20 / 20 | 1 |

Every example now matches the Python declaration summary. What still keeps native `check` from passing them (`LXE303` per occurrence, across the 20 files):

| Reason | Occurrences | Slice |
|---|---:|---|
| `stream` declarations (not parsed natively) | 12 | `v1.3-4` |
| `policy` (parsed and natively verified via `ir_policy`) | 0 | `1A` (done) |
| top-level `fabrics { ... }` block | 3 | `v1.3-4` |
| `seam` / `stitch` (not parsed natively) | 5 | later (progressive seams) |
| entity `transitions` state machines (parsed and natively verified via `ir_transitions`) | 0 | `1A` (done) |
| `query` (parsed; read-only / bound checks Python-only) | 2 | `v1.3-4` |
| `relation`, top-level `transition` migration (parsed; proofs Python-only) | 1 each | `v1.3-4` |
| `refine` (parsed and natively verified in `E3`) | 0 | `1A` (done) |

Native `check` certifies standalone specs with `transitions`, `policy`, `refine`, `elif`, and `Currency` decimals in both Rust and Python `--no-z3`. Remaining examples fail closed where they use `for`/`while`/`match` loops, cross-entity `relation`, `query`, `stream`, `fabrics`, or non-interval linear arithmetic requiring Z3 / simplex.

**Proof parity (`v1.3-4b` + Slice `1A`).** `tooling/proof_parity.py` compares the Python zero-Z3 kernel and native per obligation; `tests/test_v13_proof_parity.py` ratchets symmetric parity (`0` Rust-only proofs, `0` Python-only proofs).

**Silent skip (fixed in `v1.3-1b`).** On `multi_fabric_showcase/main.lx`, unknown `refine` and `type ... =` declarations made the v1.2 Rust parser consume the system block's closing dedent and skip the rest of the file, and `skylang-native check` reported `passed=true` with 0 obligations. Unknown declarations now raise `LXE303` and a native pass requires full structural parity (enforced by test).

---

## v1.3: Rust/Wasm frontend parity

**Goal:** the zero-dependency Rust frontend (and therefore the browser Academy) accepts the same Loom surface as the Python reference, and its constructive E3 prover certifies the same obligations the Python kernel certifies under `--no-z3`. Z3 stays Python-only; Rust parity is parse + E3, not oracle.

**Exit criteria**

1. `skylang-native` parses 20/20 example `.lx` files with a structural summary identical to the Python frontend's.
2. For every example project, native E3 certificate count and obligation IDs match `skylang check --no-z3`, and `skylang-verify` accepts every native certificate.
3. Academy gains lessons for constructs that become available (decimals, ADTs, loops), all running client-side.

**Slices**

| Slice | Scope | Witness |
|---|---|---|
| `v1.3-0` | Fix Python E3 crash: `_check_predicate` raises `KeyError: '!='` on `==` goals, so `skylang check examples/grid_control_tower/main.lx --no-z3` aborts. | Regression test; `--no-z3` completes on all examples. |
| `v1.3-1` | Parity harness: `skylang-native parse --json` structural summary, Python equivalent, `tests/test_v13_frontend_parity.py` with an explicit expected-gap list that may only shrink. | Harness green with current gaps recorded. |
| `v1.3-1b` | Fail closed on unsupported input: the native parser reports unknown declarations instead of skipping them, and `check` never returns `passed` for a file containing skipped constructs. | `multi_fabric_showcase/main.lx` no longer passes natively; Academy lessons unaffected. |
| `v1.3-2` | Lexer and expressions: exact decimal literals (`DecimalLit`, never `f64`), newline-insensitive `()`/`[]` continuation, `set` assignment keyword, balanced skipping of unknown statements, guaranteed progress on stray top-level closers. | **Done:** 18/20 parse, 10/20 structural match (was 4 and 1). |
| `v1.3-3` | Declarations: `record`, `type` ADTs, `def`, entity `unique`/`index`, `ref<Entity>` as `Ref<Entity>`, `store S: Kind`, `system ... refines`; plus structural parse of `transitions`, `refine`, `policy`, `relation`, `query` and top-level `transition`, which stay fail-closed (`LXE303`) because their proofs are Python-only. | **Done:** 20/20 parse and 20/20 structural match (was 18 and 10). |
| `v1.3-4a` | Native numeric bounds equal the Python numeric tower (`Int` = Postgres `INT`, `Quantity` = +/-(2^53-1), `Currency` = `NUMERIC(12,2)` minor units, `Timestamp`). Soundness fix: native had assumed `Quantity >= 0` and 64-bit `Int`; Academy lesson 3-3 relied on it. | **Done** (#59). |
| `v1.3-4b` | Per-obligation proof parity harness and ratchet; native `check --json` reports `obligations`; analysis continues under `LXE303` (still fails closed). | **Done:** 43 agree, 0 native-only proofs. |
| `v1.3-4` (incl. Slice `1A`) | **1A done:** `elif`, `Currency` minor-unit decimals, `refine`, `transitions` (`ir_transitions`), and `policy` (`ir_policy`) in both Rust/Wasm and Python `--no-z3`. Remaining `v1.3-4`: `for`/`while` (`invariant`/`decreases`), filtered `sum`/`count`, `stream`/`fabrics` parse, and Python-only vs native decisions for `relation`/`query`/migrations. | Native certificate parity across `transitions`, `policy`, `refine`, `elif`, and `Currency` specs. |
| `v1.3-5` | Multi-file `import` resolution in `skylang-core`, with a virtual file map exposed through `skylang-wasm` for the Academy. | **Done** (#2): `grid_control_tower` (98/98 modeled obligations) and `polyglot_control_plane` (4/4 modeled obligations) resolve natively with byte-identical Contract IR to Python, cross-file LSP support, and `wasm_analyze_project`/`wasm_hover_project`/`wasm_seed_project`. |
| `v1.3-6` (incl. `1B`–`1D`) | **Done:** Live Run atomic runtime (`1B`), Forge `.z` & Clay `.ly` Wasm prover/lowering/VM (`1C`), and Academy v1.3 22 lessons across 8 tracks + 13 Sandbox templates (`6 Loom`, `4 Forge`, `3 Clay`) (`1D`); deployed to `learn.skylang.dev`. | Live site serves v1.3 Academy and new `skylang_wasm.wasm`. |

**Out of scope for v1.3:** Z3 in Rust, production Rust emitters (the Academy's SQL/TypeScript preview in `skylang-wasm/src/emit_preview.rs` only tracks the new AST), and `workflow` saga semantics beyond structural parse.

---

## Completed Milestone: Python Toolchain Retirement (`R1` to `R12`, shipped in `v1.8.0`)

Per [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md), SkyLang graduated its zero-dependency Rust stack (`skylang-core`, `skylang-e3`, `skylang-wasm`) into a single static zero-Python `skylang` binary (`v1.8.0`). The legacy Python compiler (`src/skylang/`) remains solely as a differential test oracle.

| Phase | Focus | Status |
|---|---|---|
| **R1** | Rust frontend, AST, ergonomics desugaring, Contract IR `v1.5` parity (`#136` to `#138`) | **Done (`v1.8.0`)** |
| **R2** | Native Rust emitters: SQL, OpenAPI, screens, migrations, Express routers, `server.ts`, `client.ts` (`#139` to `#142`) | **Done (`v1.8.0`)** |
| **R3** | Optional external `z3` binary over SMT-LIB2 pipes (`#143`) | **Done (`v1.8.0`)** |
| **R4** | Single static `skylang` CLI, native LSP/MCP, Alpine 3.20 zero-Python CI (`#144`) | **Done (`v1.8.0`)** |
| **R5** | Brownfield importers: `skylang import sql\|prisma\|express\|project` hardened on 8 OSS repos (`#145` to `#146`) | **Done (`v1.8.0`)** |
| **R6 / R7** | `--target rust` (Axum + SQLx) and `--target go` (`net/http` + `pgx/v5`) full parity (`#147`, `#148`, `#150`, `#151`) | **Done (`v1.8.0`)** |
| **R8** | Zero-Python `check-ui`, `fabric new`, `merge`/`git-merge-driver`, expanded Z3 obligations (`#149`) | **Done (`v1.8.0`)** |
| **R9** | Zero-Python Rust `skylang studio` HTTP/SSE server + Loom UI membrane dogfooding (`#152`) | **Done (`v1.8.0`)** |
| **R10** | SkyLang-built `services/registry/` control plane across Node/Rust/Go on live PG16 (`#153`) | **Done (`v1.8.0`)** |
| **R11** | Zero-Python `ui-conformance`, `ui_ir.v0.1`, Rust Forge `.z -> .wasm`, fabric bundling (`#154`) | **Done (`v1.8.0`)** |
| **R12** | Rust/Go loops, `List<T>`, FK `include:` joins, SSE `seam` routes, live `CertVerifier` dispatch (`#155`) | **Done (`v1.8.0`)** |

### Next Tracks (Post-`v1.8.0`)

- **Public showcase and live dogfood deploy:** Refresh `site/` (`skylang.dev`) and `academy/` (`learn.skylang.dev`) with a 5-minute brownfield + agent-guardrail walkthrough, and deploy `services/registry/` (compiled via `--target rust` or `--target go` + PG16) as a live cert-attestation endpoint.
- **Real-world production port:** Port one real backend slice through `skylang import project` -> verified `.lx` -> `--target rust` or `--target node` to surface operational friction.
- **Optional follow-ons:** In-process Wasm execution of Forge `.z` modules inside Rust/Go targets, formal deprecation/archival of `src/skylang/`, and larger LoRA fine-tuning on the stabilized `v1.8` language.

---

## Plane A: honest altitude (2026-08-15, formally archived 2026-12-25 at `W landed`)

> **Formally archived:** Plane A (`Clay Y0 -> bare-metal ELF`) is preserved below as a completed historical research track and is no longer a product goal. See [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md).

**Altitude map:** [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md) · **Full path to host retirement:** [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) · **TCB MVP:** [`TCB_MVP.md`](TCB_MVP.md) · **Bootstrap:** [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) · **Progress:** [`BOOTSTRAP_PROGRESS_M6.md`](BOOTSTRAP_PROGRESS_M6.md) · **Identity:** [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md)

| Layer | Status |
|---|---|
| **Install / CLI** | Python host package (`pip install -e .` → `language-x`). **H-ret2 sealed run:** `tooling/skylang_hret2` (no CPython). Not a zero-Python full toolchain. |
| **Loom (X) parse / prove / emit** | Host: Lark + Z3 + emitters. Load-bearing. |
| **Forge (Z)** | Host-lowered via `z_to_y.py`. Thin **Z0–Z5** in Y (`z_lower.ly` / `z_parse.ly` parse→lower + region parse); not self-hosted Forge. |
| **Clay (Y) Y0 thin self-apply** | Real under M6g-B thin lock (`y0_heap` through B-n); host-diff + self-apply witnesses. |
| **Native AOT exec of self-host LXB** | **Landed (Phase 1):** **N1a–N3d** — through frozen driver + full `y0_codegen.ly` closed-loop (**30938** words) + C1s–C1x multi-fixture suite. Staging/AOT still host. |
| **Host peels (Phase 2)** | **Landed (P2a–P2c):** driver freshness fail-closed; `load_frozen_driver_subject_native_words`; C1x subject `static_data` attach (no residual scratch plants). |
| **Full `y0_codegen.ly` via clay_to_ir** | **Landed** under thin lock (`test_m6g_y0_codegen_thin_lock_clay_to_ir`). |
| **Codegen dual-surface self-apply** | **Landed (flex):** Call3 dump match; subject **31649** words (**+1119** int16 headroom). |
| **Frozen seed + plant-IR** | **Landed (flex local builder):** Call3 **31649** / plant **30976**; pytest run/plant without re-`clay_to_ir` of codegen. |
| **Call3 corridor S0(IR(S0))** | **Landed (narrow):** primary == call3-seed == plant-seed (`test_call3_corridor_s0_ir_s0_fixed_point`). |
| **Plant-driver compiler-image S1==S0** | **Landed (flex):** plant seed compiles IR-of-itself; S0=S1=**30976** (`fixed_point_meta.json`). |
| **Closed-loop `.ly` (C1a–C1x)** | **Landed:** full `y0_codegen.ly` (**30938**) + peels through **C1x** (baked pack_base + entry header). Host attaches subject `static_data` only — [`CLOSED_LOOP_C1.md`](CLOSED_LOOP_C1.md). |
| **Parse→compile join** | **Landed (host pipeline):** ASCII suite incl. Eq/Lt, nested If, module Call0–Call3 match primary. |
| **LX parser-in-Y (Floor 11)** | **Landed (declared subset):** F11a–F11n (`stream` + `invoke` name-only + `surface` empty props). Host-staged ASCII/driver. **Not** full `language_x.lark` / load-bearing Loom / zero-Python. |
| **Native AOT vs closed-loop** | **Phases 1–8 sealed.** Mouths **A–F** + **G1–G3** + **H1–H3** + **W landed** (sealed-mvp **compiles**). **Next:** hold densify — [`TCB_MVP.md`](TCB_MVP.md) · [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md). |
| **Studio / “All The Way Down”** | Product demos; **client, not TCB** ([`ZERO_PYTHON_INSTALL_V0.1.md`](ZERO_PYTHON_INSTALL_V0.1.md)). Some scripts still `cp` HTML. |

Python remains in the TCB until a later witnessed host-retirement rung. Detail: [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md). See also [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) §1–2.

---

### A1. Status of core primitives (host compiler)

| Component | Status | Verification | Target Emission |
| :--- | :--- | :--- | :--- |
| **Closed Core** (`system`, `entity`, `invariant`, `store`, `stream`, `contract`) | **Executable on host** | Z3 invariant discharge | TypeScript, PostgreSQL, outbox, Terraform |
| **Open Boundaries** (`seam`, `stitch`, `invoke`) | **Executable on host** | Boundary & cycle mitigation | Polyglot Y→Z emitters |
| **Polyglot Code** (`fabrics`, `patch`) | **Executable on host** | Patch engine on host | Weave Y / C / Python patches |
| **Loom Ergonomics** (`Bool`, `Optional<T>`, `Timestamp`, `if/else`, `record`, bounded `List<T, N>` + `for`) | **Executable on host** | Z3 SSA + unrolled proofs + `optional_unwrap` | SQL, TypeScript `{router}Execute`, OpenAPI |
| **State Evolution** (`transition`) | **Executable on host** | Z3 V1→V2 invariant discharge | Transactional PostgreSQL `migrations/*.sql` |

---

### A2. Implementation roadmap (Plane A rungs)

#### Phase 1–4: Host compiler surfaces
* **Status**: **Done on the Python host** (semantic IR, membrane SMT, emitters, patches).
* Do not read “done” as “self-hosted” or “zero host.”

#### Phase 5: Verified Migrations (`transition`)
* **Status**: **Executable on the Python host**
* Parses `transition` / `onMigrate`, discharges target entity invariants in Z3 (`Phase 5`), and emits transactional PostgreSQL DDL (`migrations/<Name>.sql`). Not part of Plane A minimal-TCB native binaries.

#### Phase 6: Linearized Y0 self-host climb
* **Status**: **In progress** (not “fully completed”)
* **Objective**: Per [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) — Y0 subset compiler in Y; self-apply; **host still trusted**.
* **Witnessed**:
  1. M0–M5 host LY + VM/Wasm/Z3 — Done
  2. M6e–M6f `y0_heap` self-apply + heap-tag surface — Done (heavy self-apply: Modal CPU class)
  3. M6g-B thin parity growth through **B-n** — Done; prefer shrink / parse honesty over deeper H*
  4. M7 thin Y expr parse-in-Y — Done (thin slice)
  5. Full `y0_codegen.ly` clay_to_ir under thin lock + dual-surface Call3 Modal self-apply — Done (H2 subset)
  6. CALL-PC reclaim ≥~1k on Call3 subject + Call3 corridor S0(IR(S0)) three-way dump — Done (H2 subset)
  7. Plant-driver compiler-image S1==S0 on flex (`tooling/build_codegen_fixed_point_local.py`) — Done (H2 subset)
  8. C1a–C1x closed-loop peels + full `y0_codegen.ly` (**30938**) — Done (host-staged)
  9. Floor 11 F11a–F11d fingerprint join — Done
  10. **N1a–N3d** native AOT closed-loop execute wedge — Done (Phase 1; still host-staged AOT)
  11. **P2a–P2c** host peels (freshness / attach API / subject encoding) — Done (Phase 2)
  12. **F11e–F11n** Floor 11 declared subset through `stream` + `invoke` name-only + `surface` empty props — Done (host-staged)
  13. **Z0–Z5** thin Forge-in-Y (planted IR + Z0 text parse + parse→lower join + region parse) — Done
  14. **H-ret2** through **H-ret2h** C-kernel sealed run (tiny → codegen → F11h → z_parse → Z4 parse→lower) — Done (Python still AOT-builds)
* **In progress / next:**
  1. **W landed** — sealed-mvp tarball **compiles** (`G1–G3` produce incl. **G2 Call2** + `H1–H3` peel). Spec: [`TCB_MVP.md`](TCB_MVP.md). **Next:** hold densify / full Lark / Z3-in-Y / LXBVM-in-Y. Grow forms only when a lowering can bear them.
  2. Mouths A–F **landed**; **E3 locked**. Do **not** invent a Phase 9 form-densify auto-fab. Do **not** replay `A-n1d` → `F1`.
* **Not done / do not claim**:
  1. Throw away Python host for Loom parse / prove / emit
  2. Zero-Python install of the *full* toolchain (H-ret2 is the **sealed word-print** run path)
  3. Full Language X grammar in Y / load-bearing Loom-in-Y (Floor 11 is a **declared subset**)
  4. Full self-hosted Forge (thin Z0–Z5 landed; not complete)
  5. Arbitrary closed-loop subjects on native beyond witnessed fixtures
  6. CompCert-grade proofs / H4 as marketing

#### Phase 7: Product surfaces (Studio / demos)
* **Status**: **Incubator product work** (not a bootstrap rung)
* Marketing “All The Way Down” / zero-direct-HTML is **aspirational** until emitters witness it.

---

## Doc authority order

When docs conflict, prefer in this order:

1. Tests (`pytest`) and [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md) / [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md)
2. [`BOOTSTRAP_PROGRESS_M6.md`](BOOTSTRAP_PROGRESS_M6.md)
3. [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md)
4. This roadmap / architecture (must track 1–3)
