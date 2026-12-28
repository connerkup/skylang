# SkyLang Registry & Cert Attestation Control Plane

Dogfood control-plane service defined in Loom (`.lx`) and compiled directly to Rust (`--target rust`), Go (`--target go`), or Node (`--target node`) on PostgreSQL 16 using the zero-Python `skylang` binary.

Status: Live at https://registry.skylang.dev (`--target rust` + compiled `CertVerifier` fabric on Google Cloud Run behind a Cloudflare Worker custom-domain proxy, backed by an isolated PostgreSQL 16 schema) and CI-verified against live PostgreSQL 16 across Node, Rust, and Go targets.

## Files

- `SkyLangRegistryCore.lx`: Constructive-E3-verifiable core (`skylang check --no-z3` + `skylang verify-cert --strict-no-oracle --source`).
- `SkyLangRegistry.lx`: Full service adding `RegistryEvents` atomic outbox emits, cursor-paginated queries, aggregates, live `CertVerifier` fabric invocation, and the durable `VerifyAndPublish` saga workflow with reverse compensation via `YankRelease`.
- `fabrics/CertVerifier/`: Compiled Rust fabric executable linking `skylang-e3` and `skylang-core` (zero external crates). Invoked live by `VerifyAndPublish`'s `cert_step` to run strict no-oracle, source-bound proof certificate verification (`verify_proof_certificate(cert, true, Some(&expected_ir))`). Rejects invalid JSON, missing source, oracle fallbacks (`ORACLE_TIER_REJECTED`), hash tampering (`CERT_HASH_MISMATCH`), and source/IR mismatches (`SOURCE_IR_MISMATCH`), triggering automatic compensation of `verify_step` via `YankRelease`.
- `deploy/`: Ready-to-run zero-Python `Dockerfile`, `docker-compose.yml`, `fly.toml`, and `deploy/cf-proxy/` (Cloudflare Worker custom-domain proxy with CORS and 32 KB snippet guard for `registry.skylang.dev`).

## CLI Usage (`skylang publish` & `skylang registry`)

```sh
# Local strict E3 preflight check (zero Python)
skylang publish services/registry/SkyLangRegistryCore.lx --name skylang-registry-core --version 1.8.2 --dry-run --json

# Publish to live registry (reads SKYLANG_REGISTRY_TOKEN and auto-extracts orgId from JWT)
skylang publish services/registry/SkyLangRegistryCore.lx --name skylang-registry-core --version 1.8.2 --registry https://registry.skylang.dev --json

# Inspect published releases and shared playground snippets
skylang registry health
skylang registry list --limit 20
skylang registry snippet <snippet-uuid>
```

## Public Snippet Sharing

`skylang.dev` and `learn.skylang.dev` (sandbox mode) call `POST https://registry.skylang.dev/api/sharepublicsnippet` (no JWT required, capped at 32 KB at the Cloudflare edge) and reload shared snippets via `GET https://registry.skylang.dev/api/getsnippet?id=<uuid>`.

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
