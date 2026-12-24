# SkyLang `v1.6.0` Release Notes

SkyLang `v1.6.0` ships effect-safe polyglot fabrics, verified read-side queries (FK joins, cursor pagination, and aggregates), Verified Screens v2 (binding frontend state machines to Loom contracts while keeping layout and rendering free), locked-contract UIVerify benchmarks across six models, and the 60-second client-side Rust Wasm interactive demo.

## Highlights

1. **Fabric-First Polyglot Boundary (`#64`-`#71`, epic `#12`)**
   - Added async non-blocking fabric bridge, pure-by-default functions with `effect fn` (`LXF003` prevents effects inside verified Loom code), durable workflow fabric `call` steps with retries/compensation and stable idempotency keys, and the TypeScript fabric adapter (`manifest "./package.json"`).
   - Hardened fabric runtime with payload size limits (`FABRIC_PAYLOAD_TOO_LARGE`), rate-limited child stderr logs, `/metrics` outcome/latency counters, circuit breakers (`FABRIC_CIRCUIT_OPEN`), and `LXF001` option checks.
   - Added `skylang fabric new` and MCP `fabric_scaffold` (`docs/FABRICS.md`), typed TypeScript SDK responses with reject-code unions, and the PayoutRail Stage 0 benchmark.

2. **Read-Side Queries (`#95`-`#98`, epic `#72`)**
   - Added depth-one FK joins via `Db.where(..., limit: N, include: [field])` with policy-checked `included.<field>` projection.
   - Added indexed `order_by` and opaque cursor `Page<Entity, N>` pagination with `INVALID_CURSOR` validation.
   - Added policy-checked `Db.count`, `Db.sum`, `Db.min`, `Db.max`, and `Db.group` aggregates with `AGGREGATE_OVERFLOW` checks, plus matching TypeScript SDK types and OpenAPI schemas.

3. **Verified Screens v2 & UIVerify Benchmarks (`#83`-`#114`, `#118`, epic `#82`)**
   - Added brace-form `screen Name via Stitch { ... }` declarations emitted to separate `ui_ir.json` (`skylang.ui_ir.v0.1`), keeping Contract IR (`skylang.contract_ir.v1.5`) untouched.
   - Added Z3 screen verification (`LXU201`-`LXU207`), including `mirrors Entity.field` precondition promotion (`LXU203`) and `scope` / `scoped state` reset verification (`LXU207`).
   - Added framework-agnostic `createScreen` stores with `canDispatch(event)`, screen-owned `collection` projections that drop stale scope updates, 2-arg `bindHistory(screen, window)` defaulting to the declared scope, React `useScreen`, `skylang ui-conformance` + runtime monitor, and `skylang check-ui` membrane enforcement (`LXU301`-`LXU303`). See [`docs/SCREENS.md`](SCREENS.md).
   - Recorded 6-model UIVerify results across Stage 1, 1b (plain React), 2 (SkyLang v1), and 2b (SkyLang v2) in [`docs/BENCHMARKS.md`](BENCHMARKS.md), reducing shipped escapes from 8 (Stage 2) to 2 (Stage 2b) and locking backend contracts in `run_uiverify.py` (`#118`).

4. **Interactive Wasm Demo & Landing Site (`#16`, `#28`)**
   - Added the 60-second client-side `skylang_wasm.wasm` "Passes Tests, Fails Proof" demo in `academy/` (`https://learn.skylang.dev`) and inline live playground in `site/` (`https://skylang.dev`) with Reserve Floor Bypass, Support IDOR + State Jump, and Forge `.z` Fee Kernel scenarios.

## Known Limits

- **Presentation-layer boundary (T8):** static screen proofs (`LXU203`, `LXU207`) verify screen state transitions, not arbitrary JSX inside rendering code. Presentation defects such as optimistic `"Paid"` labels remain covered by `skylang ui-conformance` and oracle tests.
- **Native Rust/Wasm surface gaps:** `stream`, top-level `fabrics`, `seam`/`stitch`, `screen`, bounded `for`/`while` loops, and filtered `sum`/`count` remain fail-closed (`LXE303`) in `skylang-core` and `skylang-wasm`.
- **PyPI Trusted Publisher (`#73`):** maintainer-only OIDC registration on `pypi.org` is still pending for automated PyPI uploads.
