# SkyLang Registry & Cert Attestation Control Plane

Dogfood control-plane service defined in Loom (`.lx`) and compiled directly to Rust (`--target rust`), Go (`--target go`), or Node (`--target node`) on PostgreSQL 16 using the zero-Python `skylang` binary.

Status: Live at https://registry.skylang.dev (`--target rust` + compiled `CertVerifier` fabric on Google Cloud Run behind a Cloudflare Worker custom-domain proxy, backed by an isolated PostgreSQL 16 schema) and CI-verified against live PostgreSQL 16 across Node, Rust, and Go targets.

## Files

- `SkyLangRegistryCore.lx`: Constructive-E3-verifiable core (`skylang check --no-z3` + `skylang verify-cert --strict-no-oracle --source`).
- `SkyLangRegistry.lx`: Full service adding `RegistryEvents` atomic outbox emits, cursor-paginated queries, aggregates, live `CertVerifier` fabric invocation, and the durable `VerifyAndPublish` saga workflow with reverse compensation via `YankRelease`.
- `fabrics/CertVerifier/`: Compiled Rust fabric executable invoked live by `VerifyAndPublish`'s `cert_step`. Rejects `obligationsCount <= 0` with `ZERO_OBLIGATIONS` (triggering compensation of `verify_step` via `YankRelease`) and returns deterministic digest `value * 31 + 7` otherwise.
- `deploy/`: Ready-to-run zero-Python `Dockerfile`, `docker-compose.yml`, `fly.toml`, and `deploy/cf-proxy/` (Cloudflare Worker custom-domain proxy for `registry.skylang.dev`).

## Build Locally (zero Python)

```sh
# Verify core and emit strict E3 proof certificate
skylang check services/registry/SkyLangRegistryCore.lx --no-z3 --json
skylang build services/registry/SkyLangRegistryCore.lx --target rust --out dist-core-rust

# Build the full control-plane service (compiles and bundles fabrics/CertVerifier/fabric)
skylang build services/registry/SkyLangRegistry.lx --target rust --skip-verify --out dist-rust
skylang build services/registry/SkyLangRegistry.lx --target go --skip-verify --out dist-go
skylang build services/registry/SkyLangRegistry.lx --target node --skip-verify --out dist-node
```

## Deploy Options (`services/registry/deploy/`)

- **Local Docker Compose (PG16 + Rust binary + auto-migrations):**
  ```sh
  docker compose -f services/registry/deploy/docker-compose.yml up --build
  ```
- **Fly.io (`fly.toml`):**
  ```sh
  fly launch --no-deploy --config services/registry/deploy/fly.toml --dockerfile services/registry/deploy/Dockerfile
  fly secrets set DATABASE_URL="postgres://..." JWT_SECRET="$(openssl rand -hex 32)" --config services/registry/deploy/fly.toml
  fly deploy --config services/registry/deploy/fly.toml --dockerfile services/registry/deploy/Dockerfile
  ```
- **Google Cloud Run (with Neon/Supabase/Cloud SQL PostgreSQL 16):**
  ```sh
  docker build -f services/registry/deploy/Dockerfile -t gcr.io/<PROJECT>/skylang-registry:v1.8.0 .
  docker push gcr.io/<PROJECT>/skylang-registry:v1.8.0
  gcloud run deploy skylang-registry --image gcr.io/<PROJECT>/skylang-registry:v1.8.0 --port 8080 --set-env-vars RUN_MIGRATIONS=true --set-secrets DATABASE_URL=...,JWT_SECRET=...
  ```

Note: set a strong random `JWT_SECRET` in production; `src/main.rs` falls back to `dev-secret` only if unset.
