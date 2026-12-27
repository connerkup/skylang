# Zero-Python multi-stage build for SkyLang Registry (--target rust + CertVerifier fabric).
# Build from the repository root:
#   docker build -f services/registry/deploy/Dockerfile -t skylang-registry .

FROM rust:bookworm AS builder
WORKDIR /src
COPY rust ./rust
COPY services/registry ./services/registry

# Build static-style skylang CLI (no Python required)
RUN cargo build --release --manifest-path rust/Cargo.toml --bin skylang

# Emit the Rust Axum + SQLx service and compile the CertVerifier fabric binary
RUN ./rust/target/release/skylang build services/registry/SkyLangRegistry.lx \
      --target rust --skip-verify --out /out

# Build the emitted registry server binary
RUN cargo build --release --manifest-path /out/Cargo.toml

FROM debian:bookworm-slim AS runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates postgresql-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /out/target/release/sky-lang-registry-axum /app/skylang-registry
COPY --from=builder /out/migrations /app/migrations
COPY --from=builder /out/fabrics /app/fabrics
RUN chmod +x /app/skylang-registry /app/fabrics/CertVerifier/fabric

RUN printf '%s\n' \
  '#!/bin/sh' \
  'set -eu' \
  'DB="${DATABASE_URL:-${LX_DATABASE_URL:-}}"' \
  'if [ -z "$DB" ]; then' \
  '  echo "DATABASE_URL or LX_DATABASE_URL must be set" >&2' \
  '  exit 1' \
  'fi' \
  'if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then' \
  '  psql "$DB" -v ON_ERROR_STOP=1 -c "CREATE TABLE IF NOT EXISTS _skylang_applied_migrations (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now());"' \
  '  for f in /app/migrations/*.sql; do' \
  '    [ -f "$f" ] || continue' \
  '    name="$(basename "$f")"' \
  '    applied="$(psql "$DB" -tAc "SELECT 1 FROM _skylang_applied_migrations WHERE name = '\''${name}'\''")"' \
  '    if [ "$applied" != "1" ]; then' \
  '      echo "Applying migration $name"' \
  '      psql "$DB" -v ON_ERROR_STOP=1 -f "$f"' \
  '      psql "$DB" -v ON_ERROR_STOP=1 -c "INSERT INTO _skylang_applied_migrations (name) VALUES ('\''${name}'\'');"' \
  '    fi' \
  '  done' \
  'fi' \
  'exec /app/skylang-registry' \
  > /app/entrypoint.sh && chmod +x /app/entrypoint.sh

ENV PORT=8080
ENV RUN_MIGRATIONS=true
EXPOSE 8080
ENTRYPOINT ["/app/entrypoint.sh"]
