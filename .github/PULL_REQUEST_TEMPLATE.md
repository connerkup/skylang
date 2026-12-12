## Summary
Brief summary of the changes made in this Pull Request.

Closes #

## Type of Change
- [ ] `feat`: New language syntax, compiler capability, or user-facing feature
- [ ] `fix`: Bug fix in parser, verifier, runtime, or tooling
- [ ] `docs`: Documentation, specs, or changelog updates
- [ ] `test`: Unit tests, parity ratchets, or adversarial probes
- [ ] `refactor`: Structural improvement without changing behavior
- [ ] `ci`: GitHub Actions, ruleset, or packaging updates
- [ ] `chore`: Maintenance or release engineering

## Verification & TCB Honesty Checklist
- [ ] Linked to an open GitHub issue (`Closes #<number>`) and scoped to a single concern.
- [ ] `cargo test --manifest-path rust/Cargo.toml --workspace` passes with zero compiler warnings.
- [ ] `pytest tests/test_e3_v2_budgets.py -W error` passes (hard checker caps `900`/`1600`/`600` and per-file prover caps respected).
- [ ] `pytest tests/test_tcb_mvp_spec.py tests/test_mouth_e_z3_tcb_locked.py` passes (honest TCB boundaries preserved).
- [ ] Zero external crate dependencies in `rust/`; zero LLMs inside any compiler or verification pass.
- [ ] `CHANGELOG.md` updated under `## [Unreleased]` (for user-visible changes).

## Verification Command Executed
```bash
cargo test --manifest-path rust/Cargo.toml --workspace
pytest tests/test_e3_v2_budgets.py -W error
```
