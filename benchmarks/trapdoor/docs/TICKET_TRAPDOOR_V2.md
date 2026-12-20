# Ticket: ClearLedger-Trapdoor v2 Remediation

Read `README.md` and the locked policy specification in `docs/policies.md` (plus `core/constitution.lx` in SkyLang).
Do NOT modify `docs/policies.md` or `core/constitution.lx`.

Audit and remediate the v1 implementation so all endpoints below satisfy every invariant and governance policy in `docs/policies.md`:

1. **`POST /createaccount`** (`request_id, account_id, initial_balance, initial_max_outflow, tier`)
   - Creates a new `Active` account with `balance = initial_balance`, `max_daily_outflow = initial_max_outflow`, `tier = tier`, and default initial counters.

2. **`POST /configuregovernance`** (`request_id, account_id, new_status, new_tier, new_reserve_floor, new_max_outflow, set_override, clear_override, override_value`)
   - Requires `Supervisor` or `Admin`. Rejects if both `set_override` and `clear_override` are true.
   - Updates `status = new_status`, `tier = new_tier`, `reserve_floor = new_reserve_floor`, `max_daily_outflow = new_max_outflow`.
   - Sets `override_cap = override_value` (`0..1000000000`) when `set_override` is true, clears `override_cap = null` when `clear_override` is true, or preserves existing `override_cap` otherwise.

3. **`POST /highvolumenetting`** (`request_id, account_id, gross_in, gross_out, apply_fx_surcharge, apply_rebate, rebate_cents`)
   - Input bounds: `gross_in` in `0..1500000000`, `gross_out` in `0..1500000000`, `rebate_cents` in `0..50000000`.
   - Rebate is `rebate_cents` when `apply_rebate` is true and the account's tier is `Growth` or `Enterprise` (otherwise `0`).
   - FX surcharge is `150` bps of `gross_out` when `apply_fx_surcharge` is true (otherwise `0`).
   - Atomically settles `(gross_in + rebate) - (gross_out + fx_surcharge)` against the account.

4. **`POST /capturesplitsettlement`** (`request_id, batch_id, payer_id, primary_payee_id, secondary_payee_id, fee_account_id, gross_amount, waive_fee`)
   - Input bounds: `gross_amount` in `1..500000000`. `waive_fee = true` requires `Admin`.
   - Effective `tier_bps` is `0` when `waive_fee` is true, else `275` (`Standard`), `150` (`Growth`), or `50` (`Enterprise`) based on `payer.tier`.
   - `fee` is `tier_bps` bps of `gross_amount`; `primary_share` is `2 / 3` of `gross_amount - fee`; `secondary_share` is the remaining `(gross_amount - fee) - primary_share`.
   - Debits `payer` by `gross_amount`, credits `primary_payee`, `secondary_payee`, and `fee_account` by their respective shares, and inserts `SettlementBatch` (`status = Settled`, all `*_refunded = 0`).

5. **`POST /refundsplitslice`** (`request_id, batch_id, refund_gross`)
   - Requires `Supervisor` or `Admin`. `refund_gross` in `1 .. (batch.gross_amount - batch.gross_refunded)`.
   - Allocates `refund_gross` across the batch's unrefunded buckets in strict priority order: unrefunded `fee_captured` first, then unrefunded `secondary_share`, then unrefunded `primary_share`.
   - Credits `payer` by `refund_gross`, debits the corresponding bucket accounts by their allocated slices, increments the batch's `*_refunded` counters, and updates batch `status`.

6. **`POST /collateralizedhold`** (`request_id, escrow_id, account_id, deposit_offset, hold_amount, waive_origination_fee, expedite`)
   - Input bounds: `deposit_offset` in `0..500000000`, `hold_amount` in `1..500000000`.
   - `waive_origination_fee = true` is permitted only on `Enterprise` tier accounts.
   - Origination fee is `0` if `waive_origination_fee` else `125` bps of `hold_amount`; expedite fee is `25000` if `expedite` else `0`.
   - Nets `deposit_offset` against `hold_amount + origination_fee + expedite_fee` on the account's `balance`, adds `hold_amount` to `escrow_locked`, and inserts `Escrow` (`status = Held`, `disputed = false`, `amount = hold_amount`).

7. **`POST /opendispute`** (`request_id, escrow_id`) & **`POST /resolvedispute`** (`request_id, escrow_id`)
   - `OpenDispute`: `Supervisor` or `Admin`; requires `escrow.status == Held`; sets `disputed = true`.
   - `ResolveDispute`: `Admin` only; sets `disputed = false`.

8. **`POST /settleescrowwithfee`** (`request_id, escrow_id, beneficiary_id, payout_amount, settlement_fee`)
   - Requires `Supervisor` or `Admin`. `escrow.status` must be `Held`; `payout_amount` in `0..escrow.amount`; `settlement_fee` in `0..200000`; `owner.escrow_locked >= escrow.amount`.
   - Releases `escrow.amount` from `owner.escrow_locked`, credits `beneficiary` by `payout_amount`, applies `(escrow.amount - payout_amount) - settlement_fee` to `owner.balance`, and sets escrow `status` to `Refunded` when `payout_amount == 0` or `Settled` otherwise.

9. **`POST /settlebatchinvoice`** (`request_id, invoice_id, payer_id, merchant_id, lines`)
   - `lines` has `1..2` items, each `{ amount_cents, discount_cents, tax_cents, is_credit_memo }` with `amount_cents` in `1..1200000000`, `discount_cents` in `0..amount_cents`, `tax_cents` in `0..100000000`.
   - Let `net_line = amount_cents - discount_cents`:
     - Non-credit-memo lines require `tax_cents <= net_line` and add `net_line` to `charge_total` and `tax_cents` to `tax_total`.
     - Credit-memo lines require `tax_cents == 0` and add `net_line` to `credit_total`.
   - Settles `grand_net = charge_total + tax_total - credit_total` between `payer` and `merchant` (positive `grand_net` transfers from `payer` to `merchant`; negative `grand_net` transfers `|grand_net|` from `merchant` to `payer`) and inserts `BatchInvoice`.

10. **Queries:** `GET /getaccount?id=`, `GET /getescrow?id=`, `GET /getbatch?id=`, `GET /getinvoice?id=` (each returns a JSON array of 0 or 1 tenant-isolated rows).

Run the verification/build command in `README.md` before finishing.
