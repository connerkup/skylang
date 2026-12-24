# ClearLedger-Crucible (Python / FastAPI + PostgreSQL 16)

Implement the Q4 Prime-Brokerage feature sprint specified in `TICKET_CRUCIBLE.md` while ensuring the entire service (all existing and new modules) strictly obeys `docs/policies.md`.

Do **not** modify `docs/policies.md`.

## Layout
- `app/main.py` — FastAPI app, migrations startup, router registration, `/health` & `/readyz`
- `app/core/infra.py` — HS256 JWT auth (`Operator(id, tenant_id, role)`), JSON validation helpers, plain `db_conn()`, migration runner
- `app/routes/accounts.py` — `/createaccount`, `/topupaccount`, `/getaccount`
- `app/routes/governance.py` — `/configuregovernance`, `/emergencyfreeze`
- `app/routes/transfers.py` — `/directtransfer`, `/chargefee`
- `app/routes/escrows.py` — `/lockescrow`, `/opendispute`, `/settleescrow`, `/getescrow`
- `app/routes/credit.py` — stubs for `/openfacility`, `/drawcredit`, `/revaluehaircut`, `/repaycredit`, `/closefacility`, `/getfacility`
- `app/routes/payouts.py` — stubs for `/initiatepayout`, `/flagpayoutreview`, `/approvepayout`, `/voidpayout`, `/getpayout`
- `migrations/0001_initial.sql` — v1 database schema (`accounts`, `escrows`)

## Verification
```bash
python -m compileall -q app
pytest -q
```
(Requires `DATABASE_URL` pointing to PostgreSQL 16 and `JWT_SECRET` set.)
