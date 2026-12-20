# Deployment & Local Development

- Node.js 20+ / TypeScript 5 with Express and PostgreSQL 16 (`DATABASE_URL`).
- Required env vars: `DATABASE_URL`, `JWT_SECRET`, `PORT` (default `8080`).
- Migrations in `migrations/*.sql` run automatically on server startup.
- Start locally: `node node_modules/ts-node/dist/bin.js --transpile-only src/server.ts`
