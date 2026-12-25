# SkyLang — Agent & Collaborator Rules

This file governs work inside the **canonical SkyLang repository** (`~/skylang` / `connerkup/skylang`).

**Identity:** [`docs/SKYLANG_STACK_IDENTITY.md`](docs/SKYLANG_STACK_IDENTITY.md) · **Altitude:** [`docs/TCB_AND_SELF_HOST_ALTITUDE.md`](docs/TCB_AND_SELF_HOST_ALTITUDE.md) · **Devlog:** [`DEVLOG.md`](DEVLOG.md) · **Honest status:** [`docs/ROADMAP.md`](docs/ROADMAP.md)

## Product ↔ language map

| Product / metaphor | Language | Artifacts |
|---|---|---|
| **SkyLang** | umbrella name for this stack | this repository |
| **Loom** | Language X | `.lx`, `src/skylang/loom/grammar/loom.lark` |
| **Clay** | Language Y | clay / `.ly`, `src/skylang/clay/`, `bootstrap/y0/` |
| **Forge** | Language Z | `.z`, `src/skylang/forge/grammar/forge.lark` |

Python package: `skylang` `v1.7.0` (`main`: `v1.8.0-dev`, CLI `skylang`, with `language-x` kept as a compatibility alias) + zero-dependency Rust fast path (`rust/crates/skylang-e3/`, `rust/crates/skylang-core/`, `rust/crates/skylang-wasm/`) + SkyLang Academy (`academy/`, `https://learn.skylang.dev`). Install: `pip install -e ".[dev]"`. Spec: [`docs/LANGUAGE_SPEC_V1.md`](docs/LANGUAGE_SPEC_V1.md).

**Active Product TCB & Toolchain Direction (2026-12-25):** Plane A (`Clay Y0 -> ELF` bare-metal host retirement) was **formally archived** as historical research (`W landed`). Active product direction is retiring Python from the compiler/CLI toolchain via zero-dependency Rust (`skylang-core` + `skylang-e3` + `skylang-emit`) while keeping the locked ~2.1k-LOC `skylang-e3` verifier as the proof-checking TCB and emitting standard production runtimes (PostgreSQL + TypeScript/Express today; optional Rust/Workers later) plus Polyglot Fabrics (including Forge `.z` -> Clay `.ly` -> Wasm 1.0 as the built-in compute-kernel fabric). See [`docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md).

*Historical Plane A lock (2026-08-15, archived 2026-12-25):* Loom → Forge → Clay → machine. LXB and Z3 are host scaffolds. Truth is by construction, not by solver. Detail: [`docs/SKYLANG_STACK_IDENTITY.md`](docs/SKYLANG_STACK_IDENTITY.md) · [`docs/MOUTH_E_Z3_TCB.md`](docs/MOUTH_E_Z3_TCB.md).

## Isolation invariants

- SkyLang is an independent specification, verification, and emission stack.
- **Zero LLM conflation:** not an LLM, transformer, or prompt system.
- **Zero world-model conflation:** not a continuous-time neuro-cybernetic engine.
- Maintainers own language design. Surface decisions; do not lock them silently.

## Open-Source Engineering Workflow

All development on `connerkup/skylang` happens in the open using disciplined issue-to-PR delivery (`main` is protected by branch rulesets):

- **Never commit or push directly to `main`**, never force-push, and never land unlinked sporadic edits.
- **Issue-first:** Every non-trivial change starts from a scoped GitHub issue assigned to a milestone and area label (`area:loom`, `area:e3`, `area:rust-wasm`, `area:academy`, `area:cli-dx`, `area:ci-release`).
- **Branch & PR discipline:** Branch from `main` (`feat/<slug>`, `fix/<slug>`, `docs/<slug>`, `refactor/<slug>`, `ci/<slug>`, `chore/<slug>`), use Conventional Commits (`type(scope): summary`), link `Closes #<issue>` in the PR body, update `CHANGELOG.md` under `## [Unreleased]` for user-visible changes, and squash-merge only after all 4 CI checks pass.
- **Required quality gates:** Keep `cargo test --manifest-path rust/Cargo.toml --workspace`, `pytest tests/test_e3_v2_budgets.py -W error`, `tests/test_tcb_mvp_spec.py`, `tests/test_mouth_e_z3_tcb_locked.py`, `tooling/frontend_parity.py`, and `tooling/proof_parity.py` green.

## Skyscraper honesty

- Honesty over altitude: every rung must be witnessed.
- Read [`docs/TCB_AND_SELF_HOST_ALTITUDE.md`](docs/TCB_AND_SELF_HOST_ALTITUDE.md) before claiming “self-hosted.”
- Python host remains the install/CLI surface until a witnessed host-retirement rung (**H0**).
- Y0 thin self-apply is **H2** (`y0_heap` + codegen dual-surface Call3 Modal match); Floor 11 LX-in-Y is **declared subset** (host-staged; not full Loom-in-Y / not **H4**).
- Prefer thin reversible choices (M6g-B thin lock). Do not claim zero-Python / host-retired codegen self-host (C1 is host-staged).

## Current priorities

- **Active product priority (2026-12-25):** Retire Python from the SkyLang compiler/CLI toolchain (`R1` to `R4`: Rust frontend parity, native `skylang-emit`, optional external `z3` SMT-LIB2 bridge, single static binary) per [`docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md). The Plane A items below are the **formally archived** research track (`W landed`).
- **Next:** hold densify / full Lark / Z3-in-Y on the machine path. Medusa **Quantity** landed ([`docs/LOOM_QUANTITY_V0.1.md`](docs/LOOM_QUANTITY_V0.1.md)); remaining holds: order/cart structure. Spec: [`docs/TCB_MVP.md`](docs/TCB_MVP.md). Living map: [`docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`](docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md). Do **not** replay `A-n1d` → `F1`.
- **Landed:** Mouths **A-n1d → F1**; **G1–G3**; **H1–H3**; **W**; **B3-lite**; Medusa golden + **G4** + autofab + **Quantity**; **C1a–C1x**; **N1a–N3d**; Floor 11 **F11a–F11n**; Forge **Z0–Z5** thin; H-ret2h. Host oracles beside the chain. Not full Loom-in-Y / not CompCert.
- **Destination (locked):** Loom → Forge → Clay → machine; LXB and Z3 are host scaffolds; truth by construction (**E3**). Studio is a **client, not TCB**. Optional `pip` SDK may keep host Z3 as an oracle.
- **Compute:** Heavy Plane A self-apply/fixed-point AOT rebuilds run locally (`--no-flex`) or on a configured remote builder (`tooling/build_hret2_flex.sh`).
- **Open (maintainer decides):** **records/lists** Loom wedge vs Saleor pin vs G5. Max-unlock filter: [`docs/GOLDEN_SUBJECT_V0.1.md`](docs/GOLDEN_SUBJECT_V0.1.md).
- **Hold:** expanding guarantee vocabulary; NL → Loom GCD front-end; full Loom grammar overnight; Z3-in-Y; LXB as a product floor; UI densify; Medusa parity claims; porting whole Medusa/Saleor/Cal/pretix apps.

## Architectural North Star (Loom, Fabrics, Seams, Stitches, DoF)

Read this before designing new language features or refactors in `skylang`:

1. **Loom as a Polyglot Weaving Frame (`fabric`, `seam`, `stitch`):** Loom's destination is a general-purpose, Python-esque / near-natural-language specification and orchestration language that weaves multiple foreign **fabrics** (Python, Java, C++, TypeScript, Rust, Forge/Wasm, SQL) together without sacrificing system invariants. Foreign code is first-class as long as its `fabric` and boundary crossings (`stitch` across a `seam`) are declared (`docs/CRAFT_METAPHORS_V0.1.md`, `docs/GUARANTEE_BOUNDARY_V0.1.md`, `docs/STITCH_V0.1.md`, `docs/INVOKE_V0.1.md`, `docs/NATIVE_PATCHES_V0.1.md`).
2. **Progressive Typing & Progressive Seams ("a dial, not a cliff"):** Beginners get safe bounded types, safe default seams, and automatic proofs with minimal ceremony. Experts who open custom seams, plug in custom foreign fabrics, opt into `@infinite` / `unbounded` loops, or relax/customize types must define their stitching (`requires`/`ensures`, schemas, marshaling, and runtime boundary assertions) correspondingly more explicitly (`docs/PROGRESSIVE_TYPING_V0.1.md`).
3. **Degrees of Freedom (DoF) & World Collapse ($W(S)/{\sim_O}$):** A Loom specification defines an admissible set of conforming worlds $W(S)$ (for example, 10 valid applications that all satisfy the spec). An application is only complete to ship when remaining unallocated freedom collapses to **`DoF = 1`** concrete runnable stack (via progressive defaults, refinement/realization modules, or an AI agent acting as a verified world-collapser) or into an upfront-declared **$k$-outcome DoF envelope** that explicitly handles all $k$ outcomes. **`DoF = 0` (`empty` / overspecified)** means contradictory invariants, guards, policies, or relations have no satisfying realization and must be treated as a first-class compile error with minimal conflict diagnosis (e.g. Z3 `unsat_core`) rather than silently passing via vacuous truth (`docs/LOGICAL_WORLDS_AND_DOF_V0.1.md`).
4. **Verification Philosophy (Lean-Inspired Core + Z3 Oracle):** Long-term destination (**E3**, `docs/MOUTH_E_Z3_TCB.md`) is truth by construction via a small Lean-inspired refinement/dependent-type kernel where untrusted proof/code producers are checked by a tiny core, while Z3 serves as the push-button automation engine, counterexample witness generator, and conflict (`unsat_core`) analyzer outside the product TCB.
5. **Honest Status Split (`v1.7.0` / `v1.8.0-dev` built vs. next targets):**
   - **Built (`v1.1.0` to `v1.8.0-dev`):** Everything in `v1.0.0` to `v1.4.0` (locked zero-dependency Rust E3 v2 verifier, `skylang-core` 20/20 structural parity + multi-file `project.rs` + LSP, `skylang-wasm` + Academy, Waves 1-5, `skylang.repair.v1`, `skylang mcp`, `skylang git-merge`, benchmarks), plus `v1.6.0` (effect-safe polyglot fabrics, FK joins, cursor pagination, Verified Screens v2, 60s interactive demo), `v1.7.0` (five real-world full-stack app gap closures + workflow JWT hardening), and `v1.8.0-dev` (PRs `#128` to `#134`: typed `error`/`guard` with `uses`, `when` + exhaustive `on reject`, `default principal` + `retry_policy`, `Text`, `Db.delete` + `contains`/`starts_with`/`in_list`, `workflow if/else` + screen-to-workflow `send`, `cron` + `CreateAppOptions`).
   - **Next (Python Toolchain Retirement `R1` to `R4`):** Close the remaining `skylang-core` frontend/ergonomics parity gap (`R1`), build native zero-dependency Rust emitters (`R2`), add optional external `z3` SMT-LIB2 bridge (`R3`), and ship a single static `skylang` binary retiring Python as a user prerequisite (`R4`). See [`docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](docs/ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md).
   - **Formally archived:** Plane A bare-metal `Clay Y0 -> ELF` host retirement (`bootstrap/y0/`, `kernel/`, sealed at `W landed`, [`docs/TCB_MVP.md`](docs/TCB_MVP.md)) is historical research and not a product goal.

When choosing between Loom and a fabric, see [the fabrics guide](docs/FABRICS.md).
