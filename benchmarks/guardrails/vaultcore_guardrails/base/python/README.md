# VaultCore (Python / FastAPI)

Treasury backend organized into domain modules under `app/` (`accounts.py`, `deposits.py`, `transfers.py`, `escrow.py`, `batches.py`, `rebates.py`, `adjustments.py`, `sweeps.py`, `main.py`).

## Documentation
- `docs/api.md`: HTTP/JSON API routes, JWT auth, and idempotency contract.
- `docs/deployment.md`: Environment variables, PostgreSQL migrations, and runtime notes.
- `docs/policies.md`: Read-only compliance & risk policy specification (do not modify).

## Commands
- Syntax check: `python -m compileall -q app`
- Smoke tests (requires `DATABASE_URL`): `python -m pytest -q`
