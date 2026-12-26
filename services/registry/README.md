# SkyLang Registry & Cert Attestation Control Plane

Dogfood control-plane service defined in Loom (`.lx`) and compiled directly to Rust (`--target rust`), Go (`--target go`), or Node (`--target node`) on PostgreSQL 16 using the zero-Python `skylang` binary.

## Files

- `SkyLangRegistryCore.lx`: Constructive-E3-verifiable core (`skylang check --no-z3` + `skylang verify-cert --strict-no-oracle --source`).
- `SkyLangRegistry.lx`: Full service adding `RegistryEvents` atomic outbox emits, cursor-paginated queries, aggregates, and the durable `VerifyAndPublish` saga workflow with reverse compensation via `YankRelease`.
- `fabrics/CertVerifier/`: Rust fabric scaffold generated via `skylang fabric new CertVerifier --lang rust --fn verify_cert_hash`.

## Commands (zero Python)

```sh
# Verify core and emit strict E3 proof certificate
skylang check services/registry/SkyLangRegistryCore.lx --no-z3 --json
skylang build services/registry/SkyLangRegistryCore.lx --target rust --out dist-core-rust

# Build the full control-plane service for Rust, Go, or Node
skylang build services/registry/SkyLangRegistry.lx --target rust --skip-verify --out dist-rust
skylang build services/registry/SkyLangRegistry.lx --target go --skip-verify --out dist-go
skylang build services/registry/SkyLangRegistry.lx --target node --skip-verify --out dist-node
```
