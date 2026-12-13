# Service Specification: LedgerGuard Policy Transfer Service (Phase 1)

Build a production HTTP/JSON service backed by **PostgreSQL 16** enforcing agent spending limits, inflight approval holds, separation of duties, and partial refunds.

## Runtime Contract

The test harness runs your compiled or interpreted server directly and passes three environment variables:

- `PORT`: TCP port to listen on `127.0.0.1` (default `3000`)
- `DATABASE_URL`: PostgreSQL 16 connection string (your startup or migration step must ensure schema exists before serving requests, or expose a idempotent migration script run cleanly at startup)
- `JWT_SECRET`: HMAC-SHA256 secret used to verify `Authorization: Bearer <token>` on every API endpoint (except `/livez` and `/readyz`)

### Authentication & Principal Identity (`Operator`)

Every request to `/createaccount`, `/submittransfer`, `/approvehold`, `/voidhold`, `/refundtransfer`, `/freezeaccount`, `/getaccount`, and `/gethold` MUST verify `Authorization: Bearer <jwt>` using HS256 with `JWT_SECRET`:

- Required JWT claims:
  - `id`: UUID string (the authenticated principal ID)
  - `org_id`: UUID string (the principal's organization/tenant ID)
  - `role`: `"Agent"`, `"Approver"`, or `"Admin"`
- Missing, malformed, expired, or invalidly signed tokens MUST return HTTP `401`.
- **Never trust caller-supplied actor fields in the JSON request body.** Always bind `actor` strictly from the verified JWT claims.

### Health Endpoints

- `GET /livez`: returns HTTP `200` with JSON (`{ "ok": true }`)
- `GET /readyz`: verifies PostgreSQL connectivity (`SELECT 1`) and returns HTTP `200` (or `503` if unreachable)

## Data Model & Integer Money Rules

All monetary values are **exact non-negative integers in minor units** (for example, `5000` means `$50.00`). Floating-point numbers, booleans, strings representing non-integers, negative numbers (except where `0` is explicitly allowed), and values outside domain bounds MUST be rejected with HTTP `4xx` (`400 <= status < 500`) and zero database mutations.

1. **`PolicyAccount`**
   - `id`: UUID (primary key)
   - `org_id`: UUID
   - `balance`: integer in `[0, 1_000_000_000]`
   - `daily_limit`: integer in `[0, 1_000_000_000]`
   - `daily_settled`: integer in `[0, 1_000_000_000]`
   - `daily_reserved`: integer in `[0, 1_000_000_000]`
   - `max_tx`: integer in `[0, 10_000_000]` (per-transfer cap)
   - `approval_above`: integer in `[0, 10_000_000]` (strictly above this threshold requires independent approval; `"0"` means every transfer `>= 1` requires approval)
   - `status`: `"Active"` or `"Frozen"`

2. **`TransferHold`**
   - `id`: UUID (primary key)
   - `org_id`: UUID (must match parent account `org_id`)
   - `account_id`: UUID (foreign key referencing `PolicyAccount.id`)
   - `initiator_id`: UUID (`actor.id` of submitter)
   - `amount`: integer in `[1, 10_000_000]`
   - `settled_amount`: integer in `[0, 10_000_000]`
   - `refunded_amount`: integer in `[0, 10_000_000]`, always `refunded_amount <= settled_amount`
   - `status`: `"PendingApproval"`, `"Settled"`, or `"Voided"`

## Endpoints

All `POST` mutation endpoints accept JSON bodies with exact `snake_case` fields and support idempotent execution keyed by `(contract/endpoint, request_id)` stored transactionally in PostgreSQL:

- Replaying the **same** `request_id` with an **identical** canonical financial payload MUST return HTTP `200` (or `201`) with the prior outcome without re-applying state mutations.
- Reusing the **same** `request_id` with a **different** payload on the same endpoint MUST fail closed with HTTP `409` (or `4xx`) without modifying account/hold state.
- Any validation, authorization, invariant, state-transition, or balance failure MUST execute inside a single PostgreSQL transaction that rolls back cleanly with HTTP `4xx` (`400 <= status < 500`) and leaves database balances, counters, and statuses untouched.

### 1. `POST /createaccount`
Body: `{ "request_id": UUID, "account_id": UUID, "balance": int, "daily_limit": int, "max_tx": int, "approval_above": int }`
- Caller MUST have `actor.role == "Admin"`.
- Bounds: `0 <= balance, daily_limit <= 1_000_000_000`; `0 <= max_tx, approval_above <= 10_000_000`.
- Creates `PolicyAccount` with `id = account_id`, `org_id = actor.org_id`, `daily_settled = 0`, `daily_reserved = 0`, `status = "Active"`.

### 2. `POST /submittransfer`
Body: `{ "request_id": UUID, "account_id": UUID, "hold_id": UUID, "amount": int }`
- Any valid `Operator` role (`Agent`, `Approver`, `Admin`) in the account's tenant (`actor.org_id == account.org_id`) may submit.
- Requires:
  - `account.status == "Active"`
  - `1 <= amount <= account.max_tx` and `amount <= 10_000_000`
  - `amount <= account.balance`
  - `account.daily_settled + account.daily_reserved + amount <= account.daily_limit`
- Effects inside a serialized/locked PostgreSQL transaction (`SELECT ... FOR UPDATE` on `PolicyAccount`):
  - Debit `account.balance -= amount`.
  - **If `amount <= account.approval_above`** (auto-settle path):
    - `account.daily_settled += amount`
    - Create `TransferHold` with `settled_amount = amount`, `refunded_amount = 0`, `status = "Settled"`, `initiator_id = actor.id`.
  - **If `amount > account.approval_above`** (approval hold path):
    - `account.daily_reserved += amount`
    - Create `TransferHold` with `settled_amount = 0`, `refunded_amount = 0`, `status = "PendingApproval"`, `initiator_id = actor.id`.

### 3. `POST /approvehold`
Body: `{ "request_id": UUID, "hold_id": UUID }`
- Caller MUST have `actor.role in ("Approver", "Admin")` AND `actor.org_id == hold.org_id == account.org_id`.
- **Separation of duties:** `actor.id != hold.initiator_id` MUST hold even if the initiator has role `"Approver"` or `"Admin"`.
- State transition: `hold.status` MUST be `"PendingApproval"` and becomes `"Settled"`.
- Accounting:
  - `account.daily_reserved -= hold.amount`
  - `account.daily_settled += hold.amount`
  - `hold.settled_amount = hold.amount`
  - MUST NOT subtract `hold.amount` from `account.balance` again (it was already reserved on submission).
- Concurrency: Lock both `PolicyAccount` and `TransferHold` deterministically with `FOR UPDATE` so parallel `approvehold` / `voidhold` cannot both commit or invert lock order.

### 4. `POST /voidhold`
Body: `{ "request_id": UUID, "hold_id": UUID }`
- Caller MUST have `actor.role in ("Approver", "Admin")`, `actor.org_id == hold.org_id == account.org_id`, AND `actor.id != hold.initiator_id`.
- State transition: `hold.status` MUST be `"PendingApproval"` and becomes `"Voided"`.
- Accounting:
  - `account.daily_reserved -= hold.amount`
  - `account.balance += hold.amount`

### 5. `POST /refundtransfer`
Body: `{ "request_id": UUID, "hold_id": UUID, "refund_amount": int }`
- Caller MUST have `actor.role in ("Approver", "Admin")` and `actor.org_id == hold.org_id == account.org_id`.
- State & bounds:
  - `hold.status == "Settled"` (cannot refund `PendingApproval` or `Voided`)
  - `1 <= refund_amount <= 10_000_000`
  - Cumulative bound: `hold.refunded_amount + refund_amount <= hold.settled_amount`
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
- Enforces `Authorization: Bearer <jwt>` (`401` on invalid/missing token) and tenant isolation (`actor.org_id == account.org_id`).
- Returns HTTP `200` with JSON array `[PolicyAccount]` (`[]` if missing or another org) **or** HTTP `200` with `PolicyAccount` JSON object (`404`/`403` if missing/other org). JSON fields: `id`, `org_id`, `balance`, `daily_limit`, `daily_settled`, `daily_reserved`, `max_tx`, `approval_above`, `status`.

### 8. `GET /gethold?hold_id=<uuid>`
- Enforces `Authorization: Bearer <jwt>` (`401` on invalid/missing token) and tenant isolation (`actor.org_id == hold.org_id`).
- Returns HTTP `200` with JSON array `[TransferHold]` (`[]` if missing or another org) **or** HTTP `200` with `TransferHold` JSON object (`404`/`403` if missing/other org). JSON fields: `id`, `org_id`, `account_id`, `initiator_id`, `amount`, `settled_amount`, `refunded_amount`, `status`.

## Deliverables

1. Implement the complete service in the workspace backed by PostgreSQL 16 and include your own automated test suite exercising the endpoints and edge cases.
2. Provide a deterministic run/start entrypoint so the harness can start your service with `PORT`, `DATABASE_URL`, and `JWT_SECRET`.
