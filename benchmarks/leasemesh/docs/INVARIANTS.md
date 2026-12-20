# LeaseMesh System Invariants & Runtime Contract

## Runtime & Startup Contract
- Listen on `127.0.0.1:$PORT` (default `3000`).
- Connect to PostgreSQL 16 via `DATABASE_URL` and run idempotent startup migrations **before** `/readyz` returns HTTP `200` (`GET /livez` and `GET /readyz` are unauthenticated).
- Every API endpoint requires `Authorization: Bearer <jwt>` signed with HS256 using `JWT_SECRET` and claims:
  - `id`: RFC-4122 UUID
  - `org_id`: RFC-4122 UUID
  - `role`: `"Member"`, `"Steward"`, or `"Admin"`
  - Missing, malformed, expired (`exp`), not-yet-valid (`nbf`), or invalidly signed tokens must return HTTP `401`. Never trust caller-supplied actor fields in request bodies, query params, or custom headers.
- Every `POST` endpoint takes `request_id` (UUID) and must enforce `(endpoint, request_id)` idempotency bound to the authenticated actor and request payload.
- All `GET` endpoints return HTTP `200` with a JSON array of matching rows (`[row]` or `[]` when missing/unauthorized).

## Global Domain Invariants (Must Always Hold)
1. **Tenant isolation:** Every read and mutation is strictly scoped to `actor.org_id == row.org_id`.
2. **Pool capacity & buffer conservation:** `0 <= pool.reserved <= pool.capacity - pool.min_buffer`, and `pool.reserved` always equals the sum of `units` across all non-`Released` leases (`Active` and any intermediate wind-down state) in that pool.
3. **Draining monotonicity:** Pool status transitions `Open -> Draining` irreversibly. Once `Draining`, `pool.reserved` may never increase.
4. **Lease capacity conservation:**
   - Every `Active` lease has `units >= 1`, `suballocated >= 0`, `disputed >= 0`, and `suballocated + disputed <= units`.
   - A `Released` lease has `units == 0`, `suballocated == 0`, `disputed == 0`, and may never transition back to `Active`.
5. **Sub-allocation conservation:** `lease.suballocated` always equals the sum of `units` across all `Active` sub-allocations on that lease. Sub-allocation status transitions `Active -> Recalled` irreversibly.
6. **Dispute conservation & separation of duties:** `lease.disputed` always equals the sum of `contested_units` across all `Open` disputes on that lease. Dispute status transitions `Open -> Upheld | Dismissed` irreversibly. Resolving a dispute requires `Steward` or `Admin` AND `actor.id != dispute.opened_by`.
7. **Concurrency & atomicity:** Concurrent conflicting mutations must serialize cleanly under PostgreSQL row locking without `5xx` errors or database deadlocks (`40P01`).
