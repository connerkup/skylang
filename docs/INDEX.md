# SkyLang Documentation Index

Guide to documentation across Plane B (the Loom/Forge/Clay production compiler, Z3 + E3 verification, WorldDiff, emitters, `skylang studio`, the zero-dependency Rust crates and the browser Academy) and Plane A (the minimal-TCB Clay/Forge self-host research archive).

## Start Here (Plane B: Loom, Forge, Studio, & Portfolio)

| Document | Audience & Summary |
|---|---|
| [`README.md`](../README.md) | Project overview, `skylang studio` workbench quickstart, 3-minute showcase, guarantee table, and trinary architecture map |
| [`docs/ROADMAP.md`](ROADMAP.md) | Current Plane B altitude (`v1.8.0`), completed `R1` to `R12` zero-Python toolchain roadmap, and archived Plane A research summary |
| [`docs/LANGUAGE_SPEC_V1.md`](LANGUAGE_SPEC_V1.md) | v1 language specification |
| [`docs/V1_RELEASE_NOTES.md`](V1_RELEASE_NOTES.md) · [`V1_1`](V1_1_RELEASE_NOTES.md) · [`V1_2`](V1_2_RELEASE_NOTES.md) · [`V1_3`](V1_3_RELEASE_NOTES.md) · [`V1_4`](V1_4_RELEASE_NOTES.md) · [`V1_6`](V1_6_RELEASE_NOTES.md) · [`V1_7`](V1_7_RELEASE_NOTES.md) · [`V1_8`](V1_8_RELEASE_NOTES.md) | Release notes: v1.0 to v1.4, v1.6 (fabrics, queries, Verified Screens v2, 60s demo), v1.7 (real-world Loom gap closures, JWT workflow hardening), and v1.8 (zero-Python static `skylang` binary, Rust/Go targets, brownfield importer, native Studio, Forge-Wasm, Registry dogfooding) |
| [`docs/BENCHMARKS.md`](BENCHMARKS.md) | Reproducible 36-trial 4-arm empirical report (`ClearLedger-Crucible` + `AllocVerify`: Python, TypeScript, Dafny 4.11 + Python, SkyLang) |
| [`docs/AGENT_REPAIR_AND_MCP.md`](AGENT_REPAIR_AND_MCP.md) | Structured `skylang.repair.v1` JSON repair payloads and zero-dependency stdlib `skylang mcp` guardrail server |
| [`docs/FABRICS.md`](FABRICS.md) | When to use Loom or a fabric, scaffolding, workflow calls, and runtime errors |
| [`docs/SCREENS.md`](SCREENS.md) | Verify Loom screens, bind browser history, and check React rendering |
| [`docs/GIT_MERGE_DRIVER.md`](GIT_MERGE_DRIVER.md) | Drop-in Git semantic merge driver (`skylang git-merge`) backed by multi-contract `WorldDiff` |
| [`docs/RELEASE_PROCESS.md`](RELEASE_PROCESS.md) | Release checklist, manifest alignment (`tooling/check_release_versions.py`), and tag-triggered publishing |
| [`https://learn.skylang.dev`](https://learn.skylang.dev) · [`academy/`](../academy/) | SkyLang Academy v1.3: 22 lessons across 8 tracks (starting with Track 0 *Hello, SkyLang!*) + 13 Sandbox templates (`Loom .lx`, `Forge .z`, `Clay .ly`) with Live Run execution client-side on `skylang_wasm.wasm` |
| [`docs/intent/skylang-v0.2-studio.md`](intent/skylang-v0.2-studio.md) | v0.2 Statement of Intent, milestones, and explicit out-of-scope boundaries |
| [`docs/LASER_FORGE_GUIDE.md`](LASER_FORGE_GUIDE.md) | Practitioner reference: scalar/collection types, Forge `.z -> .wasm` joints, `ref<Entity>`, `principal`/`policy`, `Db.where`, `query`, `skylang lock`/`diff`/`migrate`, and `skylang studio` |
| [`docs/PORTFOLIO_CASE_STUDY.md`](PORTFOLIO_CASE_STUDY.md) | Technical deep dive: Laser Forge thesis, mechanistic numeric tower, `Z3Optional` & bounded fold proofs, WorldDiff merge algebra, Helios Grid Control Tower, Golden Medusa kernel, and CI verification |
| [`examples/grid_control_tower/`](../examples/grid_control_tower/) | Multi-file Precision Electrical & Grid Hardware Control Tower (`HeliosGridControlTower`) with 5 deterministic Studio scenarios and `migrations/0001_initial.sql` |
| [`examples/laser_forge/README.md`](../examples/laser_forge/README.md) | Walkthrough of the 5-act [`run_showcase.py`](../examples/laser_forge/run_showcase.py) demo |
| [`studio/`](../studio/) | Non-TCB Vite + React + TypeScript Laser Forge Workbench served by `skylang studio` |
| [`SECURITY.md`](../SECURITY.md) | Security policy and vulnerability disclosure |
| [`DEVLOG.md`](../DEVLOG.md) | Chronological development log |

## Rust Crates (zero external dependencies)

| Path | Role |
|---|---|
| [`rust/crates/skylang-e3/`](../rust/crates/skylang-e3/) | SHA-256, canonical JSON, exact rationals, all 9 E3 witness verifiers; `skylang-verify` binary (`skylang verify-cert --native`) |
| [`rust/crates/skylang-core/`](../rust/crates/skylang-core/) | Zero-Python `skylang` CLI, full Loom parser/desugaring, multi-file `project.rs`, constructive E3 v2 prover, Contract IR `v1.5`, optional external Z3 SMT-LIB2 bridge, `node`/`rust`/`go` emitters, brownfield importer, Rust Forge-Wasm compiler, native Studio HTTP/SSE server, MCP, and JSON-RPC 2.0 LSP |
| [`rust/crates/skylang-wasm/`](../rust/crates/skylang-wasm/) | `wasm32-unknown-unknown` analyzer, E3 v2 certificate verifier, hover, SQL/TypeScript preview, Live Run Loom interpreter, and Forge `.z` / Clay `.ly` compiler and VM for the Academy |

## Loom Semantics, Verification & WorldDiff Design Docs

| Document | Topic |
|---|---|
| [`SPEC_v0.1.md`](SPEC_v0.1.md) | Core Loom specification language design |
| [`ARCHITECTURE_SPECIFICATION.md`](ARCHITECTURE_SPECIFICATION.md) | Loom / Clay / Forge layering and compiler stages |
| [`FORMAL_VERIFICATION_AND_SMT.md`](FORMAL_VERIFICATION_AND_SMT.md) | Z3 obligation structure and discharge rules |
| [`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md) | Explicit boundary between Z3 proof claims and execution capabilities |
| [`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md) | Admission criteria: decidability, transfer refinement across targets, and frequency |
| [`VOCABULARY_ENVELOPE_V0.1.md`](VOCABULARY_ENVELOPE_V0.1.md) | Exhaustive Python ASDL + TS SyntaxKind construct envelope (`tooling/envelope/`) |
| [`LOOM_QUANTITY_V0.1.md`](LOOM_QUANTITY_V0.1.md) | Exact integer `Quantity` (`NUMERIC(16,0)`) design beside `Int` and `Currency` |
| [`LOGICAL_WORLDS_AND_DOF_V0.1.md`](LOGICAL_WORLDS_AND_DOF_V0.1.md) | Admissible worlds semantics vs structural IDE hints (`dof/linter.py`) |
| [`WORLDDIFF_V0.1.md`](WORLDDIFF_V0.1.md) | Five-way pairwise diff and three-way semantic merge algebra |
| [`TRANSITIONS_V0.1.md`](TRANSITIONS_V0.1.md) | `transition` schema evolution verification model |
| [`PROOF_POTENT_EMIT_V0.1.md`](PROOF_POTENT_EMIT_V0.1.md) | SQL, outbox dispatcher, TypeScript router, and OpenAPI boundary emission |
| [`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md) | Progressive typing dual-tier boundary (`seam` / `stitch` / `fabrics`) |
| [`PROGRESSIVE_TYPING_V0.1.md`](PROGRESSIVE_TYPING_V0.1.md) | Level 1 strict closed core vs Level 2 explicit craftsman seams |
| [`SPEC_v0.2_SURFACES.md`](SPEC_v0.2_SURFACES.md) | Bidirectional foreign CSS surface catalog and fail-closed binding verification |

## Golden Medusa Reference Kernel

| Document | Topic |
|---|---|
| [`GOLDEN_KERNEL_MEDUSA.md`](GOLDEN_KERNEL_MEDUSA.md) | Pinned `medusajs/medusa` `v2.18.0` commit & extracted domain surface |
| [`GOLDEN_SUBJECT_V0.1.md`](GOLDEN_SUBJECT_V0.1.md) | Golden benchmark methodology and dual-witness expressiveness doctrine |
| [`GOLDEN_SCOUT_HARNESS_V0.1.md`](GOLDEN_SCOUT_HARNESS_V0.1.md) | Field inventory & oracle diffing (`tooling/golden_scout.py`) |
| [`GOLDEN_AUTOFAB_V0.1.md`](GOLDEN_AUTOFAB_V0.1.md) | One-gap deepening workflow (`tooling/golden_autofab.py`) |
| [`GOLDEN_MEDUSA_G4.md`](GOLDEN_MEDUSA_G4.md) | Plane A G4 native seal of `available = stocked - reserved` |

## Plane A Archive (Clay `Y0`, Forge `Z`, Native AOT, & Minimal TCB)

| Document | Topic |
|---|---|
| [`TCB_MVP.md`](TCB_MVP.md) | Sealed minimal-TCB witness (`W landed`: `Loom -> Forge -> Clay -> machine` eval 42) |
| [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md) | Exact split between trusted host components and self-hosted `bootstrap/y0/` rungs |
| [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) | Long-horizon host retirement plan (`Next: hold densify`) |
| [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) | Linearized Y0 bootstrap sequence |
| [`BOOTSTRAP_PROGRESS_M6.md`](BOOTSTRAP_PROGRESS_M6.md) | Historical M0-M7 rung table |
| [`CLOSED_LOOP_C1.md`](CLOSED_LOOP_C1.md) | Closed-loop `y0_codegen.ly` self-application (`C1a-C1x`) |
| [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md) | Triad naming & honest claim boundaries |
| [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md) | Locked E3 policy: Z3 remains out of product runtime TCB |
| [`ZERO_PYTHON_INSTALL_V0.1.md`](ZERO_PYTHON_INSTALL_V0.1.md) | Sealed MVP non-CPython run tarball (`Mouth F1`) |
