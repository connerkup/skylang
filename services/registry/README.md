# SkyLang Registry & Cert Attestation Control Plane

Dogfood control-plane service defined in Loom (`.lx`) and compiled directly to Rust (`--target rust`), Go (`--target go`), or Node (`--target node`) on PostgreSQL 16 using the zero-Python `skylang` binary.

## Files

- `SkyLangRegistryCore.lx`: Constructive-E3-verifiable core (`skylang check --no-z3` + `skylang verify-cert --strict-no-oracle --source`).
- `SkyLangRegistry.lx`: Full service adding `RegistryEvents` atomic outbox emits, cursor-paginated queries, aggregates, live `CertVerifier` fabric invocation, and the durable `VerifyAndPublish` saga workflow with reverse compensation via `YankRelease`.
- `fabrics/CertVerifier/`: Compiled Rust fabric executable invoked live by `VerifyAndPublish`'s `cert_step`. Rejects `obligationsCount <= 0` with `ZERO_OBLIGATIONS` (triggering compensation of `verify_step` via `YankRelease`) and returns deterministic digest `value * 31 + 7` otherwise.

## Commands (zero Python)

```sh
# Verify core and emit strict E3 proof certificate
skylang check services/registry/SkyLangRegistryCore.lx --no-z3 --json
skylang build services/registry/SkyLangRegistryCore.lx --target rust --out dist-core-rust

# Build the full control-plane service (compiles and bundles fabrics/CertVerifier/fabric)
skylang build services/registry/SkyLangRegistry.lx --target rust --skip-verify --out dist-rust
skylang build services/registry/SkyLangRegistry.lx --target go --skip-verify --out dist-go
skylang build services/registry/SkyLangRegistry.lx --target node --skip-verify --out dist-node
```
