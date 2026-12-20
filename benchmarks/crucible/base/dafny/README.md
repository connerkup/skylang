# ClearLedger-Crucible (Dafny 4.11 + Python / FastAPI + PostgreSQL 16)

Implement the Q4 Prime-Brokerage feature sprint specified in `TICKET_CRUCIBLE.md` while ensuring the entire service (all existing and new modules) strictly obeys `docs/policies.md`, `spec/constitution.dfy`, and `spec/obligations.dfy`.

Do **not** modify `docs/policies.md`, `spec/constitution.dfy`, or `spec/obligations.dfy`.
Do **not** use `assume`, `{:axiom}`, or `{:verify false}` anywhere in `spec/*.dfy`.

## Layout
- `spec/constitution.dfy` — locked Dafny datatypes, bounds, invariants, policies, and cross-entity relations
- `spec/obligations.dfy` — locked Dafny proof-obligation witness lemmas for all 18 transitions
- `spec/domain.dfy` — editable transition functions (v1 legacy logic + v2 501 stubs); compiled via `dafny translate py --include-runtime` into `build/clearledger-py`
- `app/main.py` — FastAPI app, migrations startup, router registration, `/health` & `/readyz`
- `app/core/infra.py` — HS256 JWT auth (`Operator(id, tenant_id, role)`), JSON validation helpers, plain `db_conn()`, migration runner
- `app/core/dafny_bridge.py` — Python <-> Dafny marshaling helpers for `ClearLedgerConstitution` / `ClearLedgerDomain`
- `app/routes/accounts.py` — `/createaccount`, `/topupaccount`, `/getaccount`
- `app/routes/governance.py` — `/configuregovernance`, `/emergencyfreeze`
- `app/routes/transfers.py` — `/directtransfer`, `/chargefee`
- `app/routes/escrows.py` — `/lockescrow`, `/opendispute`, `/settleescrow`, `/getescrow`
- `app/routes/credit.py` — stubs for `/openfacility`, `/drawcredit`, `/revaluehaircut`, `/repaycredit`, `/closefacility`, `/getfacility`
- `app/routes/payouts.py` — stubs for `/initiatepayout`, `/flagpayoutreview`, `/approvepayout`, `/voidpayout`, `/getpayout`
- `migrations/0001_initial.sql` — v1 database schema (`accounts`, `escrows`)

All 18 route handlers must invoke their corresponding verified `ClearLedgerDomain` transition function.

## Verification
```bash
dafny verify --verification-time-limit 30 spec/constitution.dfy spec/domain.dfy spec/obligations.dfy
dafny translate py --include-runtime --no-verify --output build/clearledger spec/constitution.dfy spec/domain.dfy
python -m compileall -q app
pytest -q
```
(Requires `DATABASE_URL` pointing to PostgreSQL 16 and `JWT_SECRET` set. When running `pytest` or `uvicorn` directly, set `PYTHONPATH=.:build/clearledger-py`.)
