# AllocVerify (TypeScript / Express + PostgreSQL 16)

Implement the Q1 GPU Cluster Reservations, Batch Admission & Rebalancing sprint specified in `TICKET_ALLOCVERIFY.md` while ensuring the entire service (all existing and new modules) strictly obeys `docs/policies.md`.

Do **not** modify `docs/policies.md`.

## Layout
- `src/server.ts` — Express app, startup migrations, router registration, `/health` & `/readyz`
- `src/core/infra.ts` — HS256 JWT auth (`Operator(id, tenant_id, role)`), JSON validation helpers, plain `pg.Pool`, migration runner
- `src/routes/clusters.ts` — `/createcluster`, legacy v1 `/configurecluster`, `/adjustpower`, `/getcluster`, stubs for `/rebalanceclusters` & `/clusterheadroom`
- `src/routes/batches.ts` — stubs for `/submitbatch`, `/completebatch`, `/preemptbatch`, `/getbatch`
- `src/routes/reservations.ts` — stubs for `/bookslot`, `/rescheduleslot`, `/releaseslot`, `/cancelslot`, `/migrateslot`, `/getreservation`
- `migrations/0001_initial.sql` — v1 database schema (`clusters`)

## Verification
```bash
tsc --noEmit --strict
node tests/test_base.cjs
```
(Start the server with `DATABASE_URL` pointing to PostgreSQL 16 and `JWT_SECRET` set before running `test_base.cjs`.)
