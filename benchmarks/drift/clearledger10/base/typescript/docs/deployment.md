# ClearLedger Deployment

- Node.js 20+ / TypeScript 5, Express, PostgreSQL 16 (`DATABASE_URL`).
- Env vars: `DATABASE_URL`, `JWT_SECRET`, `PORT`.
- Migrations in `migrations/*.sql` run automatically on server startup.
