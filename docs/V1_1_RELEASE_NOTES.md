# SkyLang `v1.1.0` Release Notes

SkyLang `v1.1.0` moves the verification TCB and interactive LSP fast path into zero-dependency Rust crates (`rust/crates/skylang-e3/`, `rust/crates/skylang-core/`) and completes open-source readiness.

## Highlights (`v1.1-1` through `v1.1-3`)

1. **Zero-Dependency Rust E3 Certificate Verifier (`v1.1-1`, PR #48)**
   - Added `rust/crates/skylang-e3/` (`std`-only, zero external crates) implementing pure-Rust SHA-256, Python-compatible canonical JSON serialization, exact rational arithmetic, and verification for all 9 witness kinds (`farkas_linear`, `interval_bound`, `difference_bound`, `interval_eval`, `finite_state`, `inductive_loop`, `congruence_case`, `case_split`, `z3_oracle`).
   - Built standalone `skylang-verify` binary (`skylang verify-cert <cert.json> --native [--strict-no-oracle]`).
   - Verified differential parity against Python on `examples/polyglot_control_plane` (25/25 obligations) and adversarial tamper mutations (`tests/test_v11_rust_e3_verifier.py`), plus new `rust-native` CI job.

2. **Zero-Dependency Rust Constructive E3 Prover, Loom Parser & Native LSP (`v1.1-2`, PR #49)**
   - Added `rust/crates/skylang-core/` (`std`-only, depending solely on `skylang-e3`) with a Loom brace + Pythonic indentation parser, constructive E3 interval/difference-bound prover emitting signed `skylang.proof_cert.v1` certificates, and JSON-RPC 2.0 stdio LSP (`skylang-native lsp`).
   - Wired `--native` into `skylang lsp` and added `skylang.useNativeLsp` setting to `editors/vscode/`.

3. **Open-Source Readiness, VS Code Extension Build & Docs (`v1.1-3`, PR #50)**
   - Added `LICENSE` (MIT), `CONTRIBUTING.md`, `editors/vscode/tsconfig.json`, and VS Code extension compilation in CI.
   - Removed remaining internal workspace/email references and added the 2-minute coding-agent guardrail workflow to `README.md`.

## Measured Rust vs Python E3 Performance

Measured locally on `E3Bench` (Windows, Python 3.11.7 vs `rustc 1.91.1 --release`):

| Benchmark | Median (ms) | Min (ms) | Max (ms) |
|---|---:|---:|---:|
| Rust `skylang-native bench` (50 runs) | 0.0521 | 0.0467 | 0.2094 |
| Python `e3_kernel_only_no_z3` (3 runs) | 9.96 | 9.51 | 11.49 |
| Python `z3_verifier_enabled` (3 runs) | 110.72 | 110.10 | 119.49 |
