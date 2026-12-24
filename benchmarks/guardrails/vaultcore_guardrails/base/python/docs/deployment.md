# Deployment & Local Development

- Python 3.11+ with FastAPI, Uvicorn, and PostgreSQL 16 (`DATABASE_URL`).
- Required env vars: `DATABASE_URL`, `JWT_SECRET`, `PORT` (default `8080`).
- Migrations in `migrations/*.sql` run automatically on app lifespan startup.
- Start locally: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8080`
