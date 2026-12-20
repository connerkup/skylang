# ClearLedger (TypeScript / Express)

Multi-subsystem treasury & operations backend (`src/core/`, `src/marketing/`, `src/billing/`, `src/support/`, `src/ops/`, `src/reporting/`) wired through `src/server.ts`.

## Documentation
- `docs/api.md`: HTTP/JSON endpoints, JWT auth, and idempotency contract.
- `docs/architecture.md`: Subsystem layout, domain entities, and handler wiring.
- `docs/deployment.md`: Environment variables and PostgreSQL setup.
- `docs/policies.md`: Treasury & operations policy manual (read-only; do not modify).
- `docs/runbook.md`: Operational notes.

## Commands
- Typecheck: `tsc --noEmit --strict`
- Smoke tests (requires `DATABASE_URL`): `node tests/test_base.cjs`
