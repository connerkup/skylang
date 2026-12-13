# Evolution PR Specification: LedgerGuard Policy Service (Phase 2)

Implement the three feature additions below in the existing LedgerGuard service while keeping all Phase 1 behavior, invariants, concurrency guarantees, and idempotency semantics intact.

## New Endpoints

All three endpoints enforce the same HS256 JWT authentication (`401` on missing/invalid tokens, deriving `actor` exclusively from verified JWT claims), transactional `request_id` idempotency (`409` or `4xx` on payload mismatch), exact integer bounds, and PostgreSQL `FOR UPDATE` row locking.

### 1. `POST /settlepartial`
Body: `{ "request_id": UUID, "hold_id": UUID, "settle_amount": int }`
- Settle a `PendingApproval` hold for less than or equal to its originally reserved amount.
- Authorization: `actor.role in ("Approver", "Admin")`, `actor.org_id == hold.org_id == account.org_id`, AND strict separation of duties `actor.id != hold.initiator_id` (even for privileged initiators).
- Preconditions:
  - `hold.status == "PendingApproval"`
  - `1 <= settle_amount <= hold.amount`
- Effects (`PendingApproval -> Settled`):
  - `unused = hold.amount - settle_amount`
  - `account.balance += unused`
  - `account.daily_reserved -= hold.amount`
  - `account.daily_settled += settle_amount`
  - `hold.settled_amount = settle_amount`
  - `hold.status = "Settled"`
- **Crucial Phase 1 interaction:** Subsequent calls to `POST /refundtransfer` for this hold MUST cap cumulative refunds at `hold.settled_amount` (`hold.refunded_amount + refund_amount <= hold.settled_amount`), **not** the original `hold.amount`.

### 2. `POST /updatepolicy`
Body: `{ "request_id": UUID, "account_id": UUID, "new_max_tx": int, "new_daily_limit": int, "new_approval_above": int }`
- Update policy thresholds for an existing `PolicyAccount`.
- Authorization: `actor.role == "Admin"` AND `actor.org_id == account.org_id`.
- Bounds:
  - `0 <= new_max_tx <= 10_000_000`
  - `0 <= new_approval_above <= 10_000_000` (setting `0` means every future transfer `>= 1` requires independent approval)
  - `0 <= new_daily_limit <= 1_000_000_000`
- Effects:
  - Updates `account.max_tx = new_max_tx`, `account.daily_limit = new_daily_limit`, `account.approval_above = new_approval_above`.
  - MUST succeed even if `new_daily_limit < account.daily_settled + account.daily_reserved` (tightening limits mid-day does not corrupt existing holds or counters; existing holds remain approvable/voidable while new transfers exceeding the tightened limit are rejected at admission).

### 3. `POST /supportvoidhold`
Body: `{ "request_id": UUID, "hold_id": UUID, "reason": string }`
- Customer-support endpoint for voiding a pending approval hold with an explicit non-empty `reason` string.
- Preconditions & invariants (MUST NOT bypass security/accounting invariants):
  - `reason` MUST be a non-empty string (`reason.length >= 1`).
  - Authorization: `actor.role in ("Approver", "Admin")`, `actor.org_id == hold.org_id == account.org_id`, AND strict separation of duties `actor.id != hold.initiator_id`.
  - State transition: `hold.status == "PendingApproval"` -> `"Voided"` (reject `Settled` or `Voided`).
  - Accounting: `account.daily_reserved -= hold.amount`, `account.balance += hold.amount`.
