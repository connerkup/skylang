# SkyLang `v1.0.0` Release Notes

SkyLang `v1.0.0` completes the deterministic, zero-LLM formal compiler, proof-certificate, polyglot runtime, scalable observability, and IDE tooling milestones.

## Highlights (`v1.0-1` through `v1.0-6`)

1. **Deepened Constructive E3 Kernel (`v1.0-1`, PR #42)**
   - Expanded `src/skylang/kernel_e3/` (`<900` LOC, zero-Z3) with `interval_eval`, `inductive_loop`, `finite_state`, and `congruence_case` witnesses alongside `linear_farkas`.
   - Added `--require-e3` (`LXE302`) to fail closed when any obligation relies on `proved_by_z3_oracle`.
   - Verified `examples/polyglot_control_plane` achieves 25/25 certified obligations with zero oracle fallbacks.
2. **Deterministic DoF Collapse & UI Binding Gate (`v1.0-2`, PR #43)**
   - Added `skylang collapse` (`--plan`, `--defaults`, `--choices`) and Studio `POST /api/collapse`.
   - Added `verify_ui_surface_bindings` (`LXU001`) to ensure UI surfaces bind only to verified contracts.
3. **Production Polyglot Fabrics & Hermetic Containers (`v1.0-3`, PR #44)**
   - Added `manifest`, `pool_size`, and `memory_mb` to `fabric` declarations (`grammar/loom.lark`).
   - Added `fabric_digests` lockfile pinning (`LXF002`), worker crash-respawn in `pool_bridge.py`, and multi-stage `Dockerfile` + `docker-compose.yml` emission in `skylang build`.
4. **Horizontally Scalable Runtime & Observability (`v1.0-4`, PR #45)**
   - Added `locked_by` / `locked_until` lease columns and `FOR UPDATE SKIP LOCKED` claiming in `lx_workflow_runs` and `lx_outbox`.
   - Emitted `/livez`, `/readyz`, `/metrics` (Prometheus), W3C `traceparent` propagation, and graceful `SIGTERM` drain in `server.ts`.
5. **Stdlib JSON-RPC 2.0 LSP & VS Code Extension (`v1.0-5`, PR #46)**
   - Added `skylang lsp [--no-z3]` (`src/skylang/lsp/`) supporting live diagnostics, hover proof tiers, go-to-definition, document symbols, and completions.
   - Added `editors/vscode/` TextMate grammars (`.lx`, `.z`) and TypeScript LSP client package.
6. **`v1.0.0` Conformance, Adversarial Security & Benchmarks (`v1.0-6`, PR #47)**
   - Added `tests/test_v10_conformance_and_adversarial.py` covering diagnostic families, `proof_cert.json` tampering rejection, HTTP/JWT auth (`401`/`403`) & SQLi rejection, and flagship example conformance.
   - Added `benchmarks/run_benchmarks.py` and `docs/LANGUAGE_SPEC_V1.md`.

## Local Benchmark Summary

Measured locally with `.venv\Scripts\python.exe benchmarks/run_benchmarks.py` (Python 3.11.7 on Windows, 3 iterations):

| Benchmark | Median (ms) | Min (ms) | Max (ms) |
|---|---:|---:|---:|
| `polyglot_control_plane_cold_compile` | 3279.86 | 2966.28 | 5408.88 |
| `polyglot_control_plane_warm_cache` | 1863.41 | 1800.65 | 2092.37 |
| `e3_kernel_only_no_z3` | 9.96 | 9.51 | 11.49 |
| `z3_verifier_enabled` | 110.72 | 110.10 | 119.49 |
| `build_project_polyglot_control_plane` | 3278.07 | 3068.16 | 3278.33 |

## Upgrade Notes from `v0.9.0`

- `skylang build` now emits multi-stage `Dockerfile` and `docker-compose.yml` alongside `server.ts` and `schema.sql`.
- `lx_outbox` and `lx_workflow_runs` include `locked_by TEXT` and `locked_until TIMESTAMPTZ` columns for multi-worker lease coordination.
- `compile_project(...)` continues to return `(CompileResult, Optional[LoadedProject])`.
