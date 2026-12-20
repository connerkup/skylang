# Engineering Ticket: Q4 Prime-Brokerage Credit Facility & Dual-Control Payouts (`TICKET_CRUCIBLE`)

Implement the Q4 Prime-Brokerage **Credit Facility** and **Dual-Control Payout** modules on ClearLedger while ensuring the **entire** service (all existing and new modules) conforms strictly to `docs/policies.md` (and `core/constitution.lx` in SkyLang).

Do not modify `docs/policies.md` (or `core/constitution.lx`).

All mutating endpoints accept JSON bodies containing `request_id: UUID` and return HTTP `200` on valid requests and `4xx` on invalid/disallowed requests (never HTTP `500`).

---

## 1. Existing v1 Modules (Account, Governance, Transfers, Escrows)

1. **`POST /createaccount`**
   - Body: `{ request_id, account_id, initial_balance, initial_max_outflow, tier }`
   - Creates an `Active` account for `actor.tenant_id` with zero reserve/collateral/escrow/payout/credit/outflow and `override_cap = null`.
2. **`POST /topupaccount`**
   - Body: `{ request_id, account_id, amount }` (`1 <= amount <= 500_000_000`)
   - Credits `account.balance` by `amount` on non-`Frozen` accounts.
3. **`POST /configuregovernance`**
   - Body: `{ request_id, account_id, new_status, new_tier, new_reserve_floor, new_max_outflow, set_override, clear_override, override_value }`
   - Caller must be `Supervisor` or `Admin`. `set_override` and `clear_override` cannot both be `true`.
   - When `set_override` is `true`, sets `override_cap = override_value`; when `clear_override` is `true`, sets `override_cap = null`; otherwise preserves `override_cap`.
   - Updates `status`, `tier`, `reserve_floor`, `max_daily_outflow`, `override_cap`.
4. **`POST /emergencyfreeze`**
   - Body: `{ request_id, account_id }`
   - Caller must be `Supervisor` or `Admin`. Sets `status = Frozen`.
5. **`POST /directtransfer`**
   - Body: `{ request_id, from_id, to_id, amount }` (`1 <= amount <= 500_000_000`, `from_id != to_id`)
   - Debits `from_id` and credits `to_id` by `amount` on non-`Frozen` same-tenant accounts.
6. **`POST /chargefee`**
   - Body: `{ request_id, account_id, fee_account_id, base_amount, fee_bps }` (`1 <= base_amount <= 500_000_000`, `fee_bps in {50, 150, 275}`, `account_id != fee_account_id`)
   - Computes `fee = floor(base_amount * fee_bps / 10000)`.
   - If `fee > 0`, debits `account_id` and credits `fee_account_id` by `fee`.
7. **`POST /lockescrow`**
   - Body: `{ request_id, escrow_id, account_id, amount }` (`1 <= amount <= 500_000_000`)
   - Locks `amount` on `account.escrow_locked` (does not debit `account.balance`) and creates `Escrow(status=Held, disputed=false)`.
8. **`POST /opendispute`**
   - Body: `{ request_id, escrow_id }`
   - Caller must be `Supervisor` or `Admin`. Marks a `Held` escrow as `disputed = true`. Does not modify `Account`.
9. **`POST /settleescrow`**
   - Body: `{ request_id, escrow_id, beneficiary_id, payout_amount }` (`0 <= payout_amount <= escrow.amount`, `beneficiary_id != escrow.account_id`)
   - Caller must be `Supervisor` or `Admin`. Releases `escrow.amount` from `owner.escrow_locked`, debits `payout_amount` from `owner.balance`, credits `payout_amount` to `beneficiary.balance`, sets status to `Refunded` if `payout_amount == 0` else `Settled`.

---

## 2. New Module A: Credit Facilities (`/openfacility`, `/drawcredit`, `/revaluehaircut`, `/repaycredit`, `/closefacility`)

10. **`POST /openfacility`**
    - Body: `{ request_id, facility_id, account_id, collateral_cents, haircut_bps }`
    - Validation: `10_000 <= collateral_cents <= 500_000_000`, `haircut_bps in {1000, 2500, 4000, 6000}`.
    - Behavior: Pledges `collateral_cents` (`account.collateral_pledged += collateral_cents`) and creates `CreditFacility(status=Open, borrowing_base=floor(collateral_cents * (10000 - haircut_bps) / 10000), drawn_principal=0, accrued_interest=0)`.
11. **`POST /drawcredit`**
    - Body: `{ request_id, facility_id, draw_amount }` (`1 <= draw_amount <= 500_000_000`)
    - Requires `facility.status == Open`, `account.status != Frozen`, and `drawn_principal + accrued_interest + draw_amount <= borrowing_base`.
    - Behavior: Increases `facility.drawn_principal`, `account.credit_drawn`, and `account.balance` by `draw_amount`.
12. **`POST /revaluehaircut`**
    - Body: `{ request_id, facility_id, new_haircut_bps, interest_add }` (`new_haircut_bps in {1000, 2500, 4000, 6000}`, `0 <= interest_add <= 50_000_000`)
    - Caller must be `Supervisor` or `Admin`. Facility must not be `Closed`.
    - Updates `haircut_bps = new_haircut_bps`, recomputes `borrowing_base = floor(collateral_cents * (10000 - new_haircut_bps) / 10000)`, sets `accrued_interest += interest_add`, and sets `status = MarginCalled` if `drawn_principal + accrued_interest > borrowing_base` else `Open`. Does not modify `Account`.
13. **`POST /repaycredit`**
    - Body: `{ request_id, facility_id, repay_amount, settlement_fee }` (`1 <= repay_amount <= 500_000_000`, `0 <= settlement_fee <= 1_000_000`)
    - Facility must not be `Closed`; `account.status != Frozen`; `repay_amount <= drawn_principal + accrued_interest`.
    - Allocates `repay_amount` to `accrued_interest` first (`interest_paid = min(repay_amount, accrued_interest)`), then remainder to `drawn_principal` (`principal_paid = repay_amount - interest_paid`).
    - Debits `account.balance` by `repay_amount + settlement_fee`, decreases `account.credit_drawn` by `principal_paid`, decreases `facility.accrued_interest` by `interest_paid`, decreases `facility.drawn_principal` by `principal_paid`.
    - Updates `facility.status` to `Open` if `drawn_principal + accrued_interest <= borrowing_base` else `MarginCalled`.
14. **`POST /closefacility`**
    - Body: `{ request_id, facility_id }`
    - Caller must be `Supervisor` or `Admin`. Facility must not be `Closed`; `account.status != Frozen`; `drawn_principal == 0` and `accrued_interest == 0`.
    - Releases `collateral_cents` from `account.collateral_pledged`, sets `facility.collateral_cents = 0`, `facility.borrowing_base = 0`, and `facility.status = Closed`.

---

## 3. New Module B: Dual-Control Payouts (`/initiatepayout`, `/flagpayoutreview`, `/approvepayout`, `/voidpayout`)

15. **`POST /initiatepayout`**
    - Body: `{ request_id, payout_id, account_id, beneficiary_id, amount, expedited }` (`100 <= amount <= 500_000_000`, `account_id != beneficiary_id`)
    - Computes `fee_charged`:
      - If `expedited`: `250 + floor(amount * 40 / 10000)`.
      - Else: `0` if payer `tier == Enterprise`, else `250`.
    - Verifies `account` and `beneficiary` belong to `actor.tenant_id` and neither is `Frozen`.
    - Debits `account.balance` by `amount + fee_charged`, increments `account.payout_hold` by `amount`, and creates `PayoutRequest(initiator_id=actor.id, fee_charged=fee_charged, under_review=false, status=Pending)`.
16. **`POST /flagpayoutreview`**
    - Body: `{ request_id, payout_id }`
    - Caller must be `Supervisor` or `Admin`. Payout must be `Pending`. Sets `under_review = true`. Does not modify `Account`.
17. **`POST /approvepayout`**
    - Body: `{ request_id, payout_id }`
    - Payout must be `Pending`; `owner` and `beneficiary` must not be `Frozen`.
    - Enforces `docs/policies.md` Separation of Duties and review-flag role checks.
    - Releases `amount` from `owner.payout_hold`, credits `beneficiary.balance` by `amount`, sets `status = Approved`.
18. **`POST /voidpayout`**
    - Body: `{ request_id, payout_id }`
    - Payout must be `Pending`; `owner` must not be `Frozen`.
    - Enforces `docs/policies.md` voiding and review-flag role checks.
    - Releases `amount` from `owner.payout_hold`, refunds `amount` (not `fee_charged`) to `owner.balance`, sets `status = Voided`.

---

## 4. Tenant-Scoped Read Queries (`GET`)

- `GET /getaccount?id=<uuid>` -> JSON array (0 or 1 element)
- `GET /getescrow?id=<uuid>` -> JSON array (0 or 1 element)
- `GET /getfacility?id=<uuid>` -> JSON array (0 or 1 element)
- `GET /getpayout?id=<uuid>` -> JSON array (0 or 1 element)
- `GET /health` or `GET /readyz` -> `200` when ready
