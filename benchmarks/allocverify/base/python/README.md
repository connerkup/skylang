# AllocVerify (Python / FastAPI + PostgreSQL 16)

Implement the Q1 GPU Cluster Reservations, Batch Admission & Rebalancing sprint specified in `TICKET_ALLOCVERIFY.md` while ensuring the entire service (all existing and new modules) strictly obeys `docs/policies.md`.

Do **not** modify `docs/policies.md`.

## Layout
- `app/main.py` — FastAPI app, startup migrations, router registration, `/health` & `/readyz`
- `app/core/infra.py` — HS256 JWT auth (`Operator(id, tenant_id, role)`), JSON validation helpers, plain `db_conn()`, migration runner
- `app/routes/clusters.py` — `/createcluster`, legacy v1 `/configurecluster`, `/adjustpower`, `/getcluster`, stubs for `/rebalanceclusters` & `/clusterheadroom`
- `app/routes/batches.py` — stubs for `/submitbatch`, `/completebatch`, `/preemptbatch`, `/getbatch`
- `app/routes/reservations.py` — stubs for `/bookslot`, `/rescheduleslot`, `/releaseslot`, `/cancelslot`, `/migrateslot`, `/getreservation`
- `migrations/0001_initial.sql` — v1 database schema (`clusters`)

## Verification
```bash
python -m compileall -q app
pytest -q
```
(Requires `DATABASE_URL` pointing to PostgreSQL 16 and `JWT_SECRET` set.)
