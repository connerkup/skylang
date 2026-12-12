# Helios Telemetry & Clearing Control Plane (`v0.9.0` Showcase)

Demonstrates SkyLang `v0.7`–`v0.9` features in a single multi-file Pythonic `.lx` project:

- **Multi-file Pythonic Loom:** `main.lx` imports `./ledger.lx`.
- **Polyglot Fabrics:** Persistent Python fabric (`risk_worker.py`) + formally verified Forge `.z` → Clay → Wasm kernel (`clearing_math.z`).
- **Controlled Multi-World DoF (`dof: 2`):** `SettleClearing` explicitly declares `outcomes: [settled, held]` and exhaustively routes both with `outcome settled` / `outcome held`.
- **Verified Inductive Loops:** `DrainReserve` proves `while rem > 0` invariant preservation and termination (`decreases rem`).
- **Live Seam + Stitch:** `ClearingIngress` event stream dispatched to `SettleClearing` via `stitch ClearEvent`.
- **Durable Workflow Saga:** `SettlementSaga` emits PostgreSQL checkpointed saga execution with LIFO `compensate`.
- **Reactive Vite/React UI:** `view ClearingDesk` emits a full `ui/` Vite + React app.
- **E3 Proof Certificate:** `skylang build` emits `proof_cert.json` verifiable with `skylang verify-cert --source examples/polyglot_control_plane` (zero Z3). 8 of 25 obligations carry witnesses bound to the contract IR as `ir_farkas` proofs: `SettleClearing`'s two invariants (`nonneg_res` assumes `ClearingMath.settled_fee`'s `ensures`) and its 6 overflow side conditions (assuming `ClearingMath.settled_fee` and `RiskWorker.score_margin`). The other 17 (Forge function obligations, `forge_requires` call conditions, and the `DrainReserve` loop) are outside the IR, so `--require-e3` fails on this showcase.

## Commands

```bash
skylang check examples/polyglot_control_plane
skylang worlds examples/polyglot_control_plane
skylang build examples/polyglot_control_plane --out dist/polyglot_control_plane
skylang verify-cert dist/polyglot_control_plane/proof_cert.json --source examples/polyglot_control_plane
skylang studio examples/polyglot_control_plane
```
