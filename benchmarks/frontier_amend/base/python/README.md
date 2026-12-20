# ClearLedger (Python / FastAPI)

Multi-subsystem treasury & operations backend (`app/core/`, `app/marketing/`, `app/billing/`, `app/support/`, `app/ops/`, `app/reporting/`) wired through `app/main.py`.

## Documentation
- `docs/api.md`: HTTP/JSON endpoints, JWT auth, and idempotency contract.
- `docs/architecture.md`: Subsystem layout, domain entities, and handler wiring.
- `docs/deployment.md`: Environment variables and PostgreSQL setup.
- `docs/policies.md`: Treasury & operations policy manual (read-only; do not modify).
- `docs/runbook.md`: Operational notes.

## Commands
- Syntax check: `python -m compileall -q app`
- Smoke tests (requires `DATABASE_URL`): `python -m pytest -q`
