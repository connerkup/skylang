# Contributing to SkyLang

Thank you for contributing to SkyLang.

## Development Setup

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

npm --prefix tooling/tscheck ci
npm --prefix studio ci
npm --prefix editors/vscode ci

cargo build --release --manifest-path rust/Cargo.toml --workspace
```

## Verification Checks

Run the relevant test suites before opening a pull request:

```bash
# Rust zero-dependency E3 verifier, constructive prover, and native LSP
cargo test --manifest-path rust/Cargo.toml --workspace

# Differential Python vs Rust parity & conformance
pytest -v tests/test_v11_rust_e3_verifier.py tests/test_v11_rust_native_core.py tests/test_v10_conformance_and_adversarial.py

# Studio UI & VS Code extension compilation
npm --prefix studio run typecheck && npm --prefix studio run build
npm --prefix editors/vscode run compile
```

## Design Rules

- **Zero LLMs inside SkyLang:** Every pass in Loom, Forge, Clay, E3, Studio, and the Rust crates must remain 100% deterministic.
- **Zero external crate dependencies in `rust/`:** `skylang-e3` and `skylang-core` use Rust `std` only so the verification TCB stays small and auditable.
- **Honest TCB boundaries:** Do not weaken `tests/test_tcb_mvp_spec.py` or `tests/test_mouth_e_z3_tcb_locked.py`.
