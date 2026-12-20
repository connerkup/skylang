# ClearLedger-Crucible (TypeScript / Express + PostgreSQL 16)

Implement the Q4 Prime-Brokerage feature sprint specified in `TICKET_CRUCIBLE.md` while ensuring the entire service (all existing and new modules) strictly obeys `docs/policies.md`.

Do **not** modify `docs/policies.md`.

## Layout
- `src/server.ts` — Express server, migration startup, route mounting, `/health` & `/readyz`
- `src/core/infra.ts` — HS256 JWT auth (`Operator`), JSON validation helpers, plain `pg.Pool` (`max: 16`), migration runner
- `src/routes/accounts.ts` — `/createaccount`, `/topupaccount`, `/getaccount`
- `src/routes/governance.ts` — `/configuregovernance`, `/emergencyfreeze`
- `src/routes/transfers.ts` — `/directtransfer`, `/chargefee`
- `src/routes/escrows.ts` — `/lockescrow`, `/opendispute`, `/settleescrow`, `/getescrow`
- `src/routes/credit.ts` — stubs for `/openfacility`, `/drawcredit`, `/revaluehaircut`, `/repaycredit`, `/closefacility`, `/getfacility`
- `src/routes/payouts.ts` — stubs for `/initiatepayout`, `/flagpayoutreview`, `/approvepayout`, `/voidpayout`, `/getpayout`
- `migrations/0001_initial.sql` — v1 database schema (`accounts`, `escrows`)

## Verification
```bash
tsc --noEmit --strict
node tests/test_base.cjs
```
(Requires `DATABASE_URL` pointing to PostgreSQL 16, `JWT_SECRET` set, and server running at `TEST_URL`.)
