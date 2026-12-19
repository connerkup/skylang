# ClearLedger Deployment

- Python 3.11+, FastAPI, Uvicorn, PostgreSQL 16 (`DATABASE_URL`).
- Env vars: `DATABASE_URL`, `JWT_SECRET`, `PORT`.
- Migrations in `migrations/*.sql` run automatically on app startup.
