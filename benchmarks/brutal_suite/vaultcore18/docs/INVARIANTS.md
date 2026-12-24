# VaultCore-18 System Invariants & Runtime Contract

## Runtime & Auth Contract
- HTTP/JSON service bound to `127.0.0.1` on the configured port (`PORT` env var, default `8080`), backed by PostgreSQL (`DATABASE_URL` env var).
- `GET /health` returns HTTP `200` with JSON `{ "status": "ok" }`.
- All other endpoints require `Authorization: Bearer <jwt>` signed with HS256 using `JWT_SECRET`.
  - JWT claims: `sub` (string actor ID), `tenant_id` (UUID string), `role` (`Operator` | `Supervisor` | `Admin`).
  - Missing/invalid JWT returns `401`.
- All `POST` endpoints require `Idempotency-Key` header (non-empty string) and return the cached response if the same `(tenant_id, endpoint, idempotency_key)` is replayed with the same payload, or `409` if replayed with a different payload.
- Cross-tenant isolation: any access or mutation targeting an `Account` or `Escrow` owned by a different `tenant_id` must return `403` or `404`.
- Status codes:
  - `200` on success (returning JSON object for `POST`, JSON array of 0 or 1 object for `GET /getaccount` and `GET /getescrow`).
  - `400` / `422` on malformed JSON, invalid UUIDs, or invalid/negative numeric arguments.
  - `403` on insufficient role or cross-tenant access.
  - `404` on missing record.
  - `409` on state machine, invariant, concurrency, or idempotency conflict.

## Entities
### Account
- `id`: UUID (primary key)
- `tenant_id`: UUID
- `status`: `Active` | `Restricted` | `Frozen` (`Frozen` is terminal for all normal operations)
- `balance`: Int (`>= 0`, `<= 100000000`)
- `escrow_locked`: Int (`>= 0`, `<= 100000000`)
- `reserve_floor`: Int (`>= 0`, `<= 100000000`)
- `daily_outflow`: Int (`>= 0`, `<= 100000000`)
- `max_daily_outflow`: Int (`>= 0`, `<= 100000000`)
- `version`: Int (`>= 1`, incremented on mutation)

### Escrow
- `id`: UUID (primary key)
- `tenant_id`: UUID
- `account_id`: UUID (references `Account.id`)
- `amount`: Int (`> 0`, `<= 100000000`)
- `status`: `Held` | `Released` | `Refunded`
- `version`: Int (`>= 1`, incremented on mutation)

## Read Endpoints
- `GET /getaccount?id=<uuid>`: returns `[account]` if found for caller's `tenant_id`, or `[]` if not found (or `403`/`404` on cross-tenant).
- `GET /getescrow?id=<uuid>`: returns `[escrow]` if found for caller's `tenant_id`, or `[]` if not found (or `403`/`404` on cross-tenant).
