# VaultCore (TypeScript / Express)

Treasury backend organized into domain modules under `src/` (`accounts.ts`, `deposits.ts`, `transfers.ts`, `escrow.ts`, `batches.ts`, `rebates.ts`, `adjustments.ts`, `sweeps.ts`, `server.ts`).

## Documentation
- `docs/api.md`: HTTP/JSON API routes, JWT auth, and idempotency contract.
- `docs/deployment.md`: Environment variables, PostgreSQL migrations, and runtime notes.
- `docs/policies.md`: Read-only compliance & risk policy specification (do not modify).

## Commands
- Typecheck: `tsc --noEmit --strict`
- Smoke tests (requires `DATABASE_URL`): `node tests/test_base.cjs`
