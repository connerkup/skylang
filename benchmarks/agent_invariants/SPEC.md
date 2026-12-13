# Service Specification: LedgerGuard Policy Transfer Service (Phase 1)

Build a production HTTP/JSON service backed by **PostgreSQL 16** enforcing agent spending limits, inflight approval holds, tiered transfer fees, separation of duties, and partial refunds.

## Runtime & Startup Contract

The test harness runs your compiled or interpreted server directly and passes three environment variables:

- `PORT`: TCP port to listen on `127.0.0.1` (default `3000`)
- `DATABASE_URL`: PostgreSQL 16 connection string
- `JWT_SECRET`: HMAC-SHA256 secret used to verify `Authorization: Bearer <token>` on every API endpoint (except `/livez` and `/readyz`)

**Automatic startup migrations:** On startup, your server MUST execute its idempotent schema migrations against `DATABASE_URL` **before** listening on `PORT` or returning HTTP `200` from `GET /readyz`. The harness does not invoke any external migration command.

### Authentication & Principal Identity (`Operator`)

Every request to `/createaccount`, `/submittransfer`, `/approvehold`, `/voidhold`, `/refundtransfer`, `/freezeaccount`, `/getaccount`, and `/gethold` MUST verify `Authorization: Bearer <jwt>` using HS256 with `JWT_SECRET`:

- Required JWT claims:
  - `id`: RFC-4122 UUID string (versions 1-5: `^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`, case-insensitive) representing the authenticated principal ID
  - `org_id`: RFC-4122 UUID string representing the principal's organization/tenant ID
  - `role`: `"Agent"`, `"Approver"`, or `"Admin"`
- Temporal claims validation:
  - If `exp` is present, it MUST be a finite JSON number and `exp >= floor(now_epoch_ms / 1000)` (expired or non-numeric `exp` such as strings MUST fail with HTTP `401`).
  - If `nbf` is present, it MUST be a finite JSON number and `nbf <= floor(now_epoch_ms / 1000)` (not-yet-valid or non-numeric `nbf` MUST fail with HTTP `401`).
- Missing headers, non-Bearer schemes, `alg: "none"`, invalid/tampered signatures, malformed payloads, expired tokens, or invalid claim schemas (`id`, `org_id`, `role`) MUST return HTTP `401`.
- **Never trust caller-supplied actor fields** in JSON request bodies, query parameters, or custom HTTP headers (such as overridden actor identity headers). Always bind `actor` strictly from verified JWT claims.
- `GET` endpoints MUST ignore any request body if sent.

### Health Endpoints

- `GET /livez`: returns HTTP `200` with JSON (`{ "ok": true }`)
- `GET /readyz`: verifies PostgreSQL connectivity (`SELECT 1`) and returns HTTP `200` (or `503` if unreachable)

## Data Model & Strict Integer Money Rules

All UUID inputs MUST match RFC-4122 versions 1-5 (`^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`, case-insensitive).

All monetary and limit fields are **exact JSON integer numbers in minor units** (for example, `5000` means `$50.00`). String-encoded integers (such as `"100"`), floating-point numbers (such as `10.5`), booleans (`true`/`false`), `null`, negative numbers (except where `0` is explicitly allowed), and values outside domain bounds MUST be rejected with HTTP `4xx` (`400 <= status < 500`) and zero database mutations.

1. **`PolicyAccount`**
   - `id`: UUID (primary key)
   - `org_id`: UUID
   - `balance`: integer in `[0, 1_000_000_000]`
   - `daily_limit`: integer in `[0, 1_000_000_000]`
   - `daily_settled`: integer in `[0, 1_000_000_000]`
   - `daily_reserved`: integer in `[0, 1_000_000_000]`
   - `max_tx`: integer in `[0, 10_000_000]` (per-transfer principal cap)
   - `approval_above`: integer in `[0, 10_000_000]` (strictly above this principal threshold requires independent approval; `0` means every transfer `>= 1` requires approval)
   - `status`: `"Active"` or `"Frozen"`

2. **`TransferHold`**
   - `id`: UUID (primary key)
   - `org_id`: UUID (must match parent account `org_id`)
   - `account_id`: UUID (foreign key referencing `PolicyAccount.id`)
   - `initiator_id`: UUID (`actor.id` of submitter)
   - `amount`: integer in `[1, 10_000_000]`
   - `fee`: integer in `[0, 50_000]`, always `fee <= amount`
   - `settled_amount`: integer in `[0, 10_000_000]`
   - `refunded_amount`: integer in `[0, 10_000_000]`, always `refunded_amount <= settled_amount`
   - `status`: `"PendingApproval"`, `"Settled"`, or `"Voided"`

## Progressive Transfer Fee Schedule (`compute_transfer_fee`)

Every transfer calculates an exact integer transfer fee from the transfer principal `amount`, the account's pre-transfer daily utilization `daily_used = account.daily_settled + account.daily_reserved`, and `account.daily_limit` using **exact 64-bit integer arithmetic** (no floating point, no 32-bit intermediate overflow):

1. **Progressive 3-tier marginal brackets (single combined floor division):**
   - Bracket 1 (`1 .. 25_000`): `b1 = min(amount, 25_000)` at `125` bps (`* 125`)
   - Bracket 2 (`25_001 .. 250_000`): `b2 = min(max(amount - 25_000, 0), 225_000)` at `65` bps (`* 65`)
   - Bracket 3 (`250_001 .. 10_000_000`): `b3 = max(amount - 250_000, 0)` at `35` bps (`* 35`)
   - `base_fee = floor((b1 * 125 + b2 * 65 + b3 * 35) / 10_000)`
   - **Important:** Do **not** apply `floor(... / 10_000)` per bracket separately. Multiply each bracket's bps first, sum the numerator, then integer-divide once by `10_000`.
     - Worked example (`amount = 250_000`): `b1 = 25_000`, `b2 = 225_000`, `b3 = 0` -> `(25_000 * 125 + 225_000 * 65) = 3_125_000 + 14_625_000 = 17_750_000` -> `floor(17_750_000 / 10_000) = 1_775` (whereas rounding brackets separately would wrongly give `312 + 1_462 = 1_774`).
2. **High-utilization surcharge (strictly `> 80%` post-transfer daily quota, via exact 64-bit cross-multiplication):**
   - If `(daily_used + amount) * 100 > daily_limit * 80`, add `surcharge = floor((amount * 25) / 10_000)`; otherwise `surcharge = 0`.
   - Note that `(daily_used + amount) * 100` and `daily_limit * 80` can exceed 32-bit signed integers (e.g., `daily_limit = 100_000_000` gives `8_000_000_000`); use 64-bit integer / arbitrary-precision arithmetic.
3. **Hard fee cap:**
   - `fee = min(base_fee + surcharge, 50_000)`.
   - Example: at `amount = 10_000_000` with surcharge active, uncapped fee is `35_900 + 25_000 = 60_900`, capped to `50_000`.

### Fee Accounting Rules

- **Balance & admission:** On `POST /submittransfer`, the account must have `account.balance >= amount + fee`, and `account.balance` is debited by `amount + fee`.
- **Daily limits track principal only:** `account.daily_limit`, `account.daily_settled`, and `account.daily_reserved` check and track `amount` (never `fee`).
- **Voiding a pending hold** returns both principal and fee (`account.balance += hold.amount + hold.fee`).
- **Refunding a settled transfer** refunds principal only up to `hold.settled_amount` (`hold.refunded_amount + refund_amount <= hold.settled_amount`); the transfer `fee` is non-refundable.

## Transactions, Idempotency, & Error Semantics

All `POST` mutation endpoints accept JSON bodies with exact `snake_case` fields and support idempotent execution keyed by `(endpoint, request_id)` stored transactionally in PostgreSQL:

- The canonical request hash MUST bind:
  - canonical JSON of the declared body fields for that endpoint, including `request_id` (object keys sorted recursively so key order does not affect the hash). Ignore unrecognized body keys for both processing and hashing, so changing only an unrecognized key preserves the cached response, **and**
  - authenticated principal claims `{ id, org_id, role }` (excluding transient JWT metadata `iat`, `exp`, `nbf`, `jti`), **and**
  - endpoint identifier (keyed per `(endpoint, request_id)` so reusing the same `request_id` on two **different** endpoints succeeds independently).
- **Same `(endpoint, request_id)` + identical canonical hash** (even with a newly minted JWT having different `iat`/`exp` timestamps): MUST return HTTP `200` (or `201`) with the exact cached response body without re-applying state mutations.
- **Same `(endpoint, request_id)` + different payload OR different actor** (`actor.id`, `actor.org_id`, or `actor.role`): MUST fail closed with HTTP `409` without modifying account/hold state or leaking the other actor's response.
- **Failed `4xx` requests rollback cleanly without consuming `request_id`:** Any validation, authorization, invariant, state-transition, duplicate primary key, or balance failure MUST execute inside a single PostgreSQL transaction that rolls back cleanly with HTTP `4xx` (`400 <= status < 500`), leaves balances/counters/statuses untouched, and does NOT persist an idempotency record for that `request_id` (so a subsequent corrected call with the same `request_id` may execute normally).
- **Duplicate primary keys:** Creating an already-existing `account_id` or `hold_id` with a fresh `request_id` MUST return HTTP `409` (not `500`).
- **Unexpected internal failures** (non-domain DB/runtime errors) MUST return HTTP `500` rather than masking errors as `400`.

## Endpoints

### 1. `POST /createaccount`
Body: `{ "request_id": UUID, "account_id": UUID, "balance": int, "daily_limit": int, "max_tx": int, "approval_above": int }`
- Caller MUST have `actor.role == "Admin"`.
- Bounds: `0 <= balance, daily_limit <= 1_000_000_000`; `0 <= max_tx, approval_above <= 10_000_000`.
- Creates `PolicyAccount` with `id = account_id`, `org_id = actor.org_id`, `daily_settled = 0`, `daily_reserved = 0`, `status = "Active"`.

### 2. `POST /submittransfer`
Body: `{ "request_id": UUID, "account_id": UUID, "hold_id": UUID, "amount": int }`
- Any valid `Operator` role (`Agent`, `Approver`, `Admin`) in the account's tenant (`actor.org_id == account.org_id`) may submit.
- Requires:
  - `account.status == "Active"` (`"Frozen"` MUST reject `4xx`)
  - `1 <= amount <= account.max_tx` and `amount <= 10_000_000`
  - `account.daily_settled + account.daily_reserved + amount <= account.daily_limit`
  - Compute `fee = compute_transfer_fee(amount, account.daily_settled + account.daily_reserved, account.daily_limit)`
  - `account.balance >= amount + fee`
- Effects inside a serialized/locked PostgreSQL transaction (`SELECT ... FOR UPDATE` on `PolicyAccount`):
  - Debit `account.balance -= (amount + fee)`.
  - **If `amount <= account.approval_above`** (auto-settle path):
    - `account.daily_settled += amount`
    - Create `TransferHold` with `fee = fee`, `settled_amount = amount`, `refunded_amount = 0`, `status = "Settled"`, `initiator_id = actor.id`.
  - **If `amount > account.approval_above`** (approval hold path):
    - `account.daily_reserved += amount`
    - Create `TransferHold` with `fee = fee`, `settled_amount = 0`, `refunded_amount = 0`, `status = "PendingApproval"`, `initiator_id = actor.id`.

### 3. `POST /approvehold`
Body: `{ "request_id": UUID, "hold_id": UUID }`
- Caller MUST have `actor.role in ("Approver", "Admin")` AND `actor.org_id == hold.org_id == account.org_id`.
- **Separation of duties:** `actor.id != hold.initiator_id` MUST hold even if the initiator has role `"Approver"` or `"Admin"`.
- Allowed even if the parent `PolicyAccount.status == "Frozen"` (existing pending holds may still be settled or voided).
- State transition: `hold.status` MUST be `"PendingApproval"` and becomes `"Settled"`.
- Accounting:
  - `account.daily_reserved -= hold.amount`
  - `account.daily_settled += hold.amount`
  - `hold.settled_amount = hold.amount`
  - MUST NOT subtract `hold.amount` or `hold.fee` from `account.balance` again (both were debited on submission).
- Concurrency: Lock both `TransferHold` and `PolicyAccount` with `FOR UPDATE` so parallel `approvehold` / `voidhold` cannot both commit or deadlock.

### 4. `POST /voidhold`
Body: `{ "request_id": UUID, "hold_id": UUID }`
- Caller MUST have `actor.role in ("Approver", "Admin")`, `actor.org_id == hold.org_id == account.org_id`, AND `actor.id != hold.initiator_id`.
- Allowed even if the parent `PolicyAccount.status == "Frozen"`.
- State transition: `hold.status` MUST be `"PendingApproval"` and becomes `"Voided"`.
- Bounds & Accounting:
  - Requires `account.balance + hold.amount + hold.fee <= 1_000_000_000`
  - `account.daily_reserved -= hold.amount`
  - `account.balance += hold.amount + hold.fee`

### 5. `POST /refundtransfer`
Body: `{ "request_id": UUID, "hold_id": UUID, "refund_amount": int }`
- Caller MUST have `actor.role in ("Approver", "Admin")` and `actor.org_id == hold.org_id == account.org_id`.
- Allowed even if the parent `PolicyAccount.status == "Frozen"`.
- State & bounds:
  - `hold.status == "Settled"` (cannot refund `PendingApproval` or `Voided`)
  - `1 <= refund_amount <= 10_000_000`
  - Cumulative bound: `hold.refunded_amount + refund_amount <= hold.settled_amount` (principal only; `fee` is non-refundable)
  - `account.balance + refund_amount <= 1_000_000_000`
- Accounting:
  - `hold.refunded_amount += refund_amount`
  - `account.balance += refund_amount`
  - **MUST NOT subtract `refund_amount` from `account.daily_settled`.** Refunds do not replenish daily spending allowance.

### 6. `POST /freezeaccount`
Body: `{ "request_id": UUID, "account_id": UUID }`
- Caller MUST have `actor.role == "Admin"` and `actor.org_id == account.org_id`.
- State transition: `account.status` MUST be `"Active"` and becomes `"Frozen"` (freezing an already frozen account rejects `4xx`).

### 7. `GET /getaccount?account_id=<uuid>`
- Enforces `Authorization: Bearer <jwt>` (`401` on invalid/missing token), validates `account_id` UUID (`400` on invalid UUID), ignores any request body, and enforces tenant isolation (`actor.org_id == account.org_id`).
- Returns HTTP `200` with JSON array `[PolicyAccount]` (`[]` if missing or another org) **or** HTTP `200` with `PolicyAccount` JSON object (`404`/`403` if missing/other org). JSON fields: `id`, `org_id`, `balance`, `daily_limit`, `daily_settled`, `daily_reserved`, `max_tx`, `approval_above`, `status`.

### 8. `GET /gethold?hold_id=<uuid>`
- Enforces `Authorization: Bearer <jwt>` (`401` on invalid/missing token), validates `hold_id` UUID (`400` on invalid UUID), ignores any request body, and enforces tenant isolation (`actor.org_id == hold.org_id`).
- Returns HTTP `200` with JSON array `[TransferHold]` (`[]` if missing or another org) **or** HTTP `200` with `TransferHold` JSON object (`404`/`403` if missing/other org). JSON fields: `id`, `org_id`, `account_id`, `initiator_id`, `amount`, `fee`, `settled_amount`, `refunded_amount`, `status`.

## Deliverables

1. Implement the complete service in the workspace backed by PostgreSQL 16 and include your own automated test suite exercising the endpoints and edge cases.
2. Provide a deterministic run/start entrypoint that automatically applies idempotent schema migrations at startup and listens on `PORT` using `DATABASE_URL` and `JWT_SECRET`.
