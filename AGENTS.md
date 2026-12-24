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

Python package: `skylang` `v1.4.0` (CLI `skylang`, with `language-x` kept as a compatibility alias) + zero-dependency Rust fast path (`rust/crates/skylang-e3/`, `rust/crates/skylang-core/`, `rust/crates/skylang-wasm/`) + SkyLang Academy (`academy/`, `https://learn.skylang.dev`). Install: `pip install -e ".[dev]"`. Spec: [`docs/LANGUAGE_SPEC_V1.md`](docs/LANGUAGE_SPEC_V1.md).

**Product TCB (user-locked 2026-08-15):** Loom → Forge → Clay → machine. LXB and Z3 are host scaffolds. Truth is by construction, not by solver. Detail: [`docs/SKYLANG_STACK_IDENTITY.md`](docs/SKYLANG_STACK_IDENTITY.md) · [`docs/MOUTH_E_Z3_TCB.md`](docs/MOUTH_E_Z3_TCB.md).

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

- **Plane B (`v1.5.0`):** Close remaining native Rust/Wasm Loom surface gaps ([`#9`](https://github.com/connerkup/skylang/issues/9), [`docs/ROADMAP.md`](docs/ROADMAP.md#measured-rust-parser-gap)). The Plane A items below are the frozen research track.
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
5. **Honest Status Split (`v1.4.0` built vs. next & long-horizon targets):**
   - **Built (`v1.1.0`–`v1.4.0`):** Everything in `v1.0.0` plus re-locked zero-dependency Rust E3 v2 certificate verifier (`rust/crates/skylang-e3/` -> `skylang-verify`, `skylang.proof_cert.v2` + Contract IR `v1.4` incl. C2 `ir_non_vacuity`), zero-dependency Rust Loom parser (20/20 example structural parity, multi-file `project.rs`, fail-closed `LXE303`), constructive E3 prover, stdio JSON-RPC 2.0 LSP (`skylang-native`), `skylang-wasm` virtual file map + Live Run + Forge `.z` / Clay `.ly`, SkyLang Academy (`learn.skylang.dev`), Loom Expressiveness Waves 1–5 (`distinct`, `==>`, `if-then-else`, `-x`/`%`, `forall`/`exists`/`sum`/`count`, `xs[i]`, `pairwise`, partial unique indexes, verified `query ... ensures`), `skylang.repair.v1` + `skylang mcp`, `skylang git-merge`, `skylang init`/`doctor`, release automation, `site/`, and the 36-trial 4-arm benchmark suite (`docs/BENCHMARKS.md`).
   - **Next (`v1.5.0`):** Remaining `v1.3-4` native Rust/Wasm Loom constructs (`#9`: `stream`, `fabrics`, `seam`/`stitch`, bounded loops, filtered comprehensions) and 60s interactive browser demo (`#16`, PR `#28`).
   - **Not built yet (long-horizon):** **H0** Python host retirement (`docs/TCB_MVP.md`), and automatic synthesis of arbitrary non-linear/temporal Z3 proofs into E3 certificates (currently explicitly disclosed as `proved_by_z3_oracle`).

When choosing between Loom and a fabric, see [the fabrics guide](docs/FABRICS.md).
