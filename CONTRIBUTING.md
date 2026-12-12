# Contributing to SkyLang

Thank you for contributing to SkyLang. All ongoing development happens in the open on [`connerkup/skylang`](https://github.com/connerkup/skylang) via scoped issues and CI-verified pull requests (`main` is protected by branch rulesets).

## Workflow: Issue -> Branch -> PR -> Squash-Merge

1. **Start from an issue:** Pick an existing issue (under the active milestone) or open a new bug report / feature proposal using `.github/ISSUE_TEMPLATE/`.
2. **Branch from `main`:** Create a focused branch using a Conventional Commit prefix:
   - `feat/<short-slug>`, `fix/<short-slug>`, `docs/<short-slug>`, `refactor/<short-slug>`, `test/<short-slug>`, `ci/<short-slug>`, `chore/<short-slug>`
3. **Use Conventional Commits:** Format commit and PR titles as `type(scope): summary` (e.g., `feat(e3): add C2 concrete non-vacuity witness`).
4. **Update `CHANGELOG.md`:** Add a concise entry under `## [Unreleased]` for any user-visible feature, fix, or breaking change.
5. **Open a Pull Request:** Fill out `.github/PULL_REQUEST_TEMPLATE.md`, include `Closes #<issue-number>`, and wait for all 4 CI status checks to pass before squash-merging.

## Development Setup

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

rustup target add wasm32-unknown-unknown
cargo build --release --manifest-path rust/Cargo.toml --workspace
cargo build --release --target wasm32-unknown-unknown --manifest-path rust/Cargo.toml -p skylang-wasm

npm --prefix tooling/tscheck ci
npm --prefix studio ci
npm --prefix academy ci
npm --prefix editors/vscode ci
```

## Verification Checks

Run the relevant checks locally before opening a pull request:

```bash
# Rust zero-dependency E3 verifier, constructive prover, Wasm compiler, and native LSP
cargo test --manifest-path rust/Cargo.toml --workspace

# E3 v2 checker/prover line budgets (must pass with zero warnings) & TCB honesty locks
pytest tests/test_e3_v2_budgets.py -W error
pytest tests/test_tcb_mvp_spec.py tests/test_mouth_e_z3_tcb_locked.py

# Differential Python vs Rust parity, Contract IR parity & conformance
pytest -v tests/test_v11_rust_e3_verifier.py tests/test_v11_rust_native_core.py tests/test_e3_contract_ir_parity.py tests/test_e3_v2_source_binding.py tests/test_v13_frontend_parity.py tests/test_v13_proof_parity.py tests/test_v10_conformance_and_adversarial.py
python tooling/frontend_parity.py
python tooling/proof_parity.py

# 5-act Laser Forge flagship showcase
python examples/laser_forge/run_showcase.py

# Academy, Studio UI & VS Code extension compilation
npm --prefix academy run typecheck && npm --prefix academy run build
npm --prefix studio run typecheck && npm --prefix studio run build
npm --prefix editors/vscode run compile
```

## Design Rules

- **Zero LLMs inside SkyLang:** Every pass in Loom, Forge, Clay, E3, Studio, Academy, and the Rust crates must remain 100% deterministic.
- **Zero external crate dependencies in `rust/`:** `skylang-e3`, `skylang-core`, and `skylang-wasm` use Rust `std` only so the verification TCB stays small and auditable.
- **Honest TCB boundaries:** Do not weaken `tests/test_tcb_mvp_spec.py`, `tests/test_mouth_e_z3_tcb_locked.py`, or `tests/test_e3_v2_budgets.py`.
