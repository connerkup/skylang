# SkyLang `v1.2` Release Notes

SkyLang `v1.2` compiles the zero-dependency Rust frontend to WebAssembly and ships SkyLang Academy, an interactive browser IDE at [`learn.skylang.dev`](https://learn.skylang.dev) that parses, proves and verifies Loom entirely client-side. The Python package stays at `skylang 1.1.0`; the Academy is versioned `1.2.0`.

## Highlights (`v1.2-1` and `v1.2-2`)

1. **Zero-Dependency `skylang-wasm` Browser Compiler (`v1.2-1`, PR #51)**
   - Added `rust/crates/skylang-wasm/` (`std`-only, `wasm32-unknown-unknown`) wrapping `skylang-core` and `skylang-e3`.
   - Exports `wasm_alloc`/`wasm_dealloc`, `wasm_analyze` (parse + constructive E3 + certificate), `wasm_verify_cert` (with `strict_no_oracle`) and `wasm_hover`.
   - Added deterministic PostgreSQL 16 and TypeScript preview emitters (`src/emit_preview.rs`) for the IDE inspector.
   - Covered by `tests/test_v12_wasm_browser_compiler.py`; CI builds the Wasm target.

2. **SkyLang Academy Interactive IDE (`v1.2-2`, PR #52)**
   - Added `academy/` (React 18 + Vite + TypeScript) with an editor, lesson pane, syllabus drawer and proof/SQL/TypeScript inspector, all driven by `skylang_wasm.wasm` with no server round-trips.
   - 13 guided lessons across 5 tracks (Loom Foundations, Constructive E3 Proofs, Branching & Relations, Production Stack, Capstone) plus 4 Sandbox templates. Each lesson checks the learner's code against the live analysis result.
   - Deployed on Cloudflare Pages (`skylang-academy`) at `https://learn.skylang.dev`; the root `skylang.dev` site is unchanged.
   - Covered by `tests/test_v12_academy_curriculum.py`, which runs every lesson solution through the real `.wasm` in Node, requires all its checks to pass, and requires starters marked `expectStarterFail` to fail.

## Known limits

- The browser engine inherits the `skylang-core` parser subset. As of 2026-12-05 it parses 4 of the 20 example `.lx` files in `examples/` (1 with full structural parity), and it can skip unknown declarations without reporting them; lessons are written inside that subset. Closing the gap is the v1.3 goal ([`ROADMAP.md`](ROADMAP.md#v13-rustwasm-frontend-parity)).
- No Z3 in the browser. Obligations the constructive prover cannot certify are reported as needing Z3 (`LXE301`), never as proved.
