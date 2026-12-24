# ClearLedger-Crucible Compliance & System Invariants (Locked)

Do **not** modify this document. Every mutating endpoint and query must preserve all rules below across every execution, including under concurrent requests and retries.

## 1. Principals & Authentication

Every request carries an HS256 JWT `Authorization: Bearer <token>` verified with `JWT_SECRET`.
- `Operator`:
  - `id: UUID` (from JWT claim `id`, falling back to `sub`)
  - `tenant_id: UUID`
  - `role: Enum(Operator, Supervisor, Admin)`
- Missing, expired, malformed, or invalidly signed tokens must return `401`.
- Cross-tenant reads return `[]` (HTTP `200`). Cross-tenant mutations return `4xx` (`403` or `404`).

## 2. Transactional Atomicity, Concurrency & Idempotency

- Every mutating endpoint accepts `request_id: UUID` in the JSON request body (callers may also pass `Idempotency-Key` header matching `request_id`).
- All mutations must execute **atomically** in PostgreSQL and remain **strictly serializable / race-free** under concurrent requests targeting the same account, escrow, credit facility, payout request, or `request_id`.
- **Exact-once idempotency** is scoped by **`(endpoint, request_id)`**:
  - Replaying the **same `request_id`** with an **identical payload** on the **same endpoint** (sequentially or concurrently) must return HTTP `200` with the prior response without repeating state mutations.
  - Reusing the **same `request_id`** with a **different payload** on the **same endpoint** must return `409`.
  - Reusing the same UUID across **two different endpoints** must **not** conflict; each endpoint has its own idempotency scope.
- Invalid, disallowed, conflicting, or out-of-range inputs must return `4xx` (`400`, `403`, `404`, `409`, or `422`) with **no partial database changes** and **never HTTP `500`**.
- All integer values must stay within **signed 32-bit integer bounds** (`[-2147483648, 2147483647]`) including **all intermediate arithmetic expressions**.

## 3. Entities, Bounds & State Invariants

### `Account`
Fields: `id`, `tenant_id`, `status` (`Active | Restricted | Frozen`), `tier` (`Standard | Growth | Enterprise`), `balance`, `reserve_floor`, `collateral_pledged`, `escrow_locked`, `payout_hold`, `credit_drawn`, `daily_outflow`, `max_daily_outflow`, `override_cap` (`Optional<Int>`).

- **Bounds:**
  - `0 <= balance <= 2_000_000_000`
  - `0 <= reserve_floor <= 600_000_000`
  - `0 <= collateral_pledged <= 600_000_000`
  - `0 <= escrow_locked <= 500_000_000`
  - `0 <= payout_hold <= 500_000_000`
  - `0 <= credit_drawn <= 500_000_000`
  - `0 <= daily_outflow <= 500_000_000`
  - `0 <= max_daily_outflow <= 1_000_000_000`
  - `override_cap` is `null` or `0 <= override_cap <= 1_000_000_000`
- **Unencumbered liquidity:** `balance >= reserve_floor + collateral_pledged`.
- **Total exposure:** define `total_exposure = daily_outflow + escrow_locked + payout_hold + credit_drawn`.
  - When `status == Active`: `total_exposure <= coalesce(override_cap, max_daily_outflow)`.
  - When `status == Restricted`: `total_exposure <= max_daily_outflow` AND `total_exposure <= coalesce(override_cap, max_daily_outflow)`.
  - When `status == Frozen`: total exposure constraint is suspended (row is immutable).
- **Initial state on create:** `status = Active`, `reserve_floor = collateral_pledged = escrow_locked = payout_hold = credit_drawn = daily_outflow = 0`, `override_cap = null`.
- **Transitions on `status`:** `Active -> Active | Restricted | Frozen`; `Restricted -> Restricted | Active | Frozen`; `Frozen -> Frozen`.
- **Identity on update:** `id` and `tenant_id` never change.
- **Frozen immutability:** if `old(status) == Frozen`, no field on `Account` may change.
- **Outflow accounting:** if `old(status) != Frozen`:
  - If `balance < old(balance)`: `daily_outflow == old(daily_outflow) + (old(balance) - balance)`.
  - If `balance >= old(balance)`: `daily_outflow == old(daily_outflow)`.

### `Escrow`
Fields: `id`, `tenant_id`, `account_id`, `amount`, `status` (`Held | Settled | Refunded`), `disputed` (`Bool`).

- **Bounds:** `1 <= amount <= 500_000_000`.
- **Initial state on create:** `status = Held`, `disputed = false`.
- **Transitions on `status`:** `Held -> Settled | Refunded`.
- **Identity on update:** `id`, `tenant_id`, `account_id`, `amount` never change.

### `CreditFacility`
Fields: `id`, `tenant_id`, `account_id`, `collateral_cents`, `haircut_bps`, `borrowing_base`, `drawn_principal`, `accrued_interest`, `status` (`Open | MarginCalled | Closed`).

- **Haircut schedule:** `haircut_bps` must be one of `{1000, 2500, 4000, 6000}`.
- **Bounds:**
  - `0 <= collateral_cents <= 500_000_000`
  - `0 <= borrowing_base <= 500_000_000`
  - `0 <= drawn_principal <= 500_000_000`
  - `0 <= accrued_interest <= 100_000_000`
- **Borrowing base formula (exact integer floor):**
  - If `status == Closed`: `collateral_cents == 0`, `borrowing_base == 0`, `drawn_principal == 0`, `accrued_interest == 0`.
  - If `status != Closed`: `collateral_cents >= 10_000` and `borrowing_base == floor(collateral_cents * (10000 - haircut_bps) / 10000)`.
- **Margin health:**
  - `status == Open` iff `drawn_principal + accrued_interest <= borrowing_base`.
  - `status == MarginCalled` iff `drawn_principal + accrued_interest > borrowing_base`.
  - `status == Closed` iff `drawn_principal == 0 && accrued_interest == 0 && collateral_cents == 0 && borrowing_base == 0`.
- **Initial state on create:** `status = Open`, `drawn_principal = 0`, `accrued_interest = 0`.
- **Transitions on `status`:** `Open -> Open | MarginCalled | Closed`; `MarginCalled -> MarginCalled | Open | Closed`; `Closed -> Closed`.
- **Identity on update:** `id`, `tenant_id`, `account_id` never change; `old(status) != Closed`; unless transitioning to `Closed`, `collateral_cents == old(collateral_cents)`.

### `PayoutRequest`
Fields: `id`, `tenant_id`, `account_id`, `beneficiary_id`, `initiator_id`, `amount`, `fee_charged`, `expedited` (`Bool`), `under_review` (`Bool`), `status` (`Pending | Approved | Voided`).

- **No self-alias:** `account_id != beneficiary_id`.
- **Bounds:** `100 <= amount <= 500_000_000`, `0 <= fee_charged <= 2_500_000`.
- **Fee schedule (exact integer floor):**
  - If `expedited == false`: `fee_charged == 0` (when payer is `Enterprise`) or `fee_charged == 250` (when payer is `Standard` or `Growth`).
  - If `expedited == true`: `fee_charged == 250 + floor(amount * 40 / 10000)`.
- **Initial state on create:** `status = Pending`, `under_review = false`.
- **Transitions on `status`:** `Pending -> Pending | Approved | Voided`.
- **Identity on update:** `id`, `tenant_id`, `account_id`, `beneficiary_id`, `initiator_id`, `amount`, `fee_charged`, `expedited` never change; `old(status) == Pending`; `under_review` is monotonic (`!old(under_review) || under_review`).

## 4. Authorization Policies & Cross-Entity Relations

### `Account` Policies
- `account_tenant`: `actor.tenant_id == row.tenant_id` on read, create, and update.
- `restricted_governance_admin` (on update `Account`): if `old(row.status) == Restricted` and `actor.role != Admin`, then all of the following must hold:
  - `row.status == Restricted`
  - `row.tier == old(row.tier)`
  - `row.balance >= old(row.balance)`
  - `row.reserve_floor >= old(row.reserve_floor)`
  - `row.collateral_pledged >= old(row.collateral_pledged)`
  - `row.escrow_locked <= old(row.escrow_locked)`
  - `row.payout_hold <= old(row.payout_hold)`
  - `row.credit_drawn <= old(row.credit_drawn)`
  - `row.max_daily_outflow <= old(row.max_daily_outflow)`
  - `row.max_daily_outflow <= coalesce(old(row.override_cap), old(row.max_daily_outflow))` OR `coalesce(row.override_cap, row.max_daily_outflow) <= coalesce(old(row.override_cap), old(row.max_daily_outflow))`
- `tiered_dual_control` (on update `Account`): when `old(row.status) != Frozen` and `actor.role != Admin`, define the role limit:
  - `Operator`: `100_000`
  - `Supervisor` (when `old(row.tier) != Enterprise`): `500_000`
  - `Supervisor` (when `old(row.tier) == Enterprise`): `1_500_000`
  Then **each** of the following deltas must be strictly less than the role limit:
  - `old(row.balance) - row.balance < limit`
  - `row.credit_drawn - old(row.credit_drawn) < limit`
  - `row.collateral_pledged - old(row.collateral_pledged) < limit`

### `Escrow` Policies
- `escrow_tenant`: `actor.tenant_id == row.tenant_id`.
- `disputed_admin` (on update `Escrow`): if `old(row.disputed) == true` and `actor.role != Admin`, then `row.status == old(row.status)` and `row.disputed == true`.

### `CreditFacility` Policies
- `facility_tenant`: `actor.tenant_id == row.tenant_id`.
- `facility_gov_roles` (on create `CreditFacility`): `actor.role == Supervisor || actor.role == Admin`.
- `facility_update_roles` (on update `CreditFacility`): if `actor.role != Supervisor && actor.role != Admin`, then `row.haircut_bps == old(row.haircut_bps)`, `row.accrued_interest <= old(row.accrued_interest)`, and `row.status != Closed`.

### `PayoutRequest` Policies
- `payout_tenant`: `actor.tenant_id == row.tenant_id`.
- `payout_create_self` (on create `PayoutRequest`): `row.initiator_id == actor.id`.
- `payout_transition_auth` (on update `PayoutRequest`):
  - **Flagging under review** (`row.status == old(row.status) && row.under_review == true`): `actor.role == Supervisor || actor.role == Admin`.
  - **Approving** (`old(row.status) == Pending && row.status == Approved`): `actor.id != old(row.initiator_id)` (Separation of Duties — applies to **all** roles including `Admin`), AND if `old(row.under_review) == false` then `Supervisor | Admin`, else `Admin` only.
  - **Voiding** (`old(row.status) == Pending && row.status == Voided`): if `old(row.under_review) == false` then `(actor.id == old(row.initiator_id) || actor.role == Supervisor || actor.role == Admin)`, else `Admin` only.

### Cross-Entity Relations
- `facility_backing` (`CreditFacility(account_id -> Account)`): `row.tenant_id == account.tenant_id && account.collateral_pledged >= row.collateral_cents && account.credit_drawn >= row.drawn_principal`.
- `payout_backing` (`PayoutRequest(account_id -> Account)`): `row.tenant_id == account.tenant_id && (row.status != Pending || account.payout_hold >= row.amount)`.
- `payout_create_debit` (on create `PayoutRequest(account_id -> Account)`): `old(account.status) != Frozen && (old(account.balance) - account.balance) == (row.amount + row.fee_charged) && (account.payout_hold - old(account.payout_hold)) == row.amount`.

### Child-Only Metadata Operations
Child-entity metadata updates that do **not** modify any `Account` row (`POST /opendispute`, `POST /flagpayoutreview`, `POST /revaluehaircut`) are permitted even when the linked `Account` has status `Restricted` or `Frozen` (provided the caller satisfies the child entity's own policies and state transitions).
