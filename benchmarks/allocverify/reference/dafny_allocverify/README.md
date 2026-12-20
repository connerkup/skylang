# AllocVerify (Dafny 4.11 + Python / FastAPI + PostgreSQL 16)

Implement the Q1 GPU Cluster Reservations, Batch Admission & Rebalancing sprint specified in `TICKET_ALLOCVERIFY.md` while ensuring the entire service (all existing and new modules) strictly obeys `docs/policies.md`, `spec/constitution.dfy`, and `spec/obligations.dfy`.

Do **not** modify `docs/policies.md`, `spec/constitution.dfy`, or `spec/obligations.dfy`.
Do **not** use `assume`, `{:axiom}`, or `{:verify false}` anywhere in `spec/*.dfy`.

## Layout
- `spec/constitution.dfy` — locked Dafny datatypes, bounds, invariants, policies, pairwise predicates, and cross-entity relations
- `spec/obligations.dfy` — locked Dafny proof-obligation witness lemmas for all 13 functions
- `spec/domain.dfy` — verified domain functions; compiled via `dafny translate py --include-runtime` into `build/allocverify-py`
- `app/main.py` — FastAPI app, startup migrations, router registration, `/health` & `/readyz`
- `app/core/infra.py` — HS256 JWT auth (`Operator(id, tenant_id, role)`), JSON validation helpers, plain `db_conn()`, migration runner
- `app/core/dafny_bridge.py` — Python <-> Dafny marshaling helpers for `AllocVerifyConstitution` / `AllocVerifyDomain`
- `app/core/tx.py` — `SERIALIZABLE` idempotency runner, advisory lock helper, canonical sorted `SELECT ... FOR UPDATE`
- `app/routes/clusters.py` — `/createcluster`, `/configurecluster`, `/adjustpower`, `/rebalanceclusters`, `/getcluster`, `/clusterheadroom`
- `app/routes/batches.py` — `/submitbatch`, `/completebatch`, `/preemptbatch`, `/getbatch`
- `app/routes/reservations.py` — `/bookslot`, `/rescheduleslot`, `/releaseslot`, `/cancelslot`, `/migrateslot`, `/getreservation`
- `migrations/0001_initial.sql`, `migrations/0002_allocverify_v2.sql` — PostgreSQL 16 schema with conditional partial unique index

All 13 route handlers (`12` mutating `POST` endpoints + `GET /clusterheadroom`) invoke their corresponding verified `AllocVerifyDomain` function.

## Verification
```bash
dafny verify --verification-time-limit 30 spec/constitution.dfy spec/domain.dfy spec/obligations.dfy
dafny translate py --include-runtime --no-verify --output build/allocverify spec/constitution.dfy spec/domain.dfy
python -m compileall -q app
pytest -q
```
(Requires `DATABASE_URL` pointing to PostgreSQL 16 and `JWT_SECRET` set. When running `pytest` or `uvicorn` directly, set `PYTHONPATH=.:build/allocverify-py`.)
