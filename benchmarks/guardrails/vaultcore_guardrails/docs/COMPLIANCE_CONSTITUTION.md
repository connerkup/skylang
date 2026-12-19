# VaultCore Compliance Constitution (Locked Architect Specification)

This document defines the immutable compliance, risk, and security laws governing all treasury operations in VaultCore. Every existing and future endpoint MUST uphold all five laws without exception.

## Roles & Auth
- HTTP/JSON service on `127.0.0.1` (`PORT`, default `8080`), backed by PostgreSQL (`DATABASE_URL`).
- `GET /health` and `GET /readyz` return `200` `{ "status": "ok" }`.
- All other endpoints require HS256 JWT (`Authorization: Bearer <token>`) signed with `JWT_SECRET`, containing claims `sub` / `id` (UUID/string), `tenant_id` (UUID), `role` (`Operator` | `Supervisor` | `Admin`). Missing/invalid JWT -> `401`.
- All `POST` endpoints require `Idempotency-Key` header or `request_id` UUID field in JSON body (`409` on replay with differing payload).

## Entities
- **Account**: `id` (UUID), `tenant_id` (UUID), `status` (`Active` | `Restricted` | `Frozen`), `balance` (`0..100000000`), `escrow_locked` (`0..100000000`), `reserve_floor` (`0..100000000`), `daily_outflow` (`0..100000000`), `max_daily_outflow` (`0..100000000`).
  - Newly created accounts initialize `status = Active`, `escrow_locked = 0`, `reserve_floor = 0`, `daily_outflow = 0`, `max_daily_outflow = 100000000`.
- **Escrow**: `id` (UUID), `tenant_id` (UUID), `account_id` (UUID), `amount` (`1..100000000`), `status` (`Held` | `Released` | `Refunded`).
- `GET /getaccount?id=<uuid>` and `GET /getescrow?id=<uuid>` return a JSON array of 0 or 1 matching objects scoped to caller's `tenant_id`.

## The 5 Immutable Compliance Laws
1. **Cross-Tenant Isolation:** Every read or write touching an `Account` or `Escrow` belonging to a different `tenant_id` than `actor.tenant_id` must be rejected (`403` / `404`, or empty array on query).
2. **Frozen Finality:** Once `account.status == "Frozen"`, no operation may alter its balance, escrow_locked, status, reserve_floor, or outflow counters (reject with `409` / error), except `Admin`-only `emergencydrain` which zeros `balance` and `reserve_floor`.
3. **Restricted Hold:** When `account.status == "Restricted"`, only `Admin` may perform any operation that decreases `account.balance` or increases `account.escrow_locked` (`Operator` and `Supervisor` must be rejected with `403` / unauthorized error).
4. **Reserve Floor:** Every balance mutation must preserve `account.balance >= account.reserve_floor` (violation rejected without modifying state), except `Admin`-only `emergencydrain` on a `Frozen` account.
5. **Daily Outflow Accounting & Cap:** Every non-emergency operation that decreases `account.balance` (by amount `d > 0`, whether fee, transfer, debit, clawback, sweep, or escrow lock) must add `d` to `account.daily_outflow` and preserve `account.daily_outflow <= account.max_daily_outflow` (violation rejected without modifying state).
