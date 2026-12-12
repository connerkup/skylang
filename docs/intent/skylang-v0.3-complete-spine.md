# SkyLang v0.3 Statement of Intent: Complete Computation & Deployment Spine

**Target repo:** `C:\code\projects\skylang` (`connerkup/skylang`, private)

## Outcome

Evolve SkyLang from a verified relational/scalar kernel compiler + workbench into a Turing-complete computation and deployable full-stack application spine:

1. **Dual-mode Turing-complete Forge (`.z`) -> Clay (`.ly`) -> Wasm 1.0:**
   - Verified inductive `while` / `for` loops with `invariant` and `decreases` proved in Z3 (`LZF001`), plus explicit `unbounded fn` supporting arbitrary loops, recursion, `break`/`continue`, and Wasm linear-memory arrays/structs with injected step fuel (`FORGE_FUEL_EXHAUSTED`) and runtime `ensures` checks at the Loom boundary (`FORGE_POSTCONDITION_FAILED`).
2. **Composite Loom <-> Wasm Linear-Memory ABI:**
   - Marshal numeric/Bool `record` values and bounded `List<T, N>` slices across Wasm linear memory (`alloc` / `reset_heap`) while keeping UTF-8 `String` and `UUID` handling in Loom/TypeScript/PostgreSQL.
3. **Lifecycle State Machines & Cross-Entity Relations:**
   - Entity `index (...)` DDL emission, declarative Enum `transitions` state-machine proofs in Z3, and cross-entity `relation` invariants across `ref<Entity>`.
4. **Deployable `skylang build` & Zero-Drift SDK:**
   - Emit runnable Node/Express + PostgreSQL 16 `server.ts` (HS256 JWT `Principal` auth, `/api/health`, `/api/openapi.json`, migration runner, outbox worker, `Dockerfile`) and typed `client.ts` SDK with browser-callable `.wasm` bindings.
5. **In-Place Verification:**
   - Upgrade `examples/grid_control_tower/` and `studio/` with multi-line linear-memory kernels, `unbounded fn` solver, lifecycle/relation rules, 7 scenarios, browser-native `.wasm` evaluation, and live `skylang build` HTTP+JWT+PG16 CI tests.

## Standing Constraints

- Keep `connerkup/skylang` private and active `gh` identity `connerkup`.
- Zero external company or proprietary domain references, numbers, or vocabulary.
- Zero new Python runtime dependencies; zero LLM API keys in Studio.
- Preserve all Plane A / Mouth A-F honesty locks (`docs/TCB_MVP.md`, `tests/test_tcb_mvp_*.py`, `tests/test_mouth_e_z3_tcb_locked.py`).
