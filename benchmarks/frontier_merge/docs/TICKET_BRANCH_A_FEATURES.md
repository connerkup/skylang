# Branch A Ticket — New Non-Core Treasury Endpoints (`feat/new-endpoints`)

Implement 5 new `POST` endpoints strictly inside the existing, already-registered non-core modules (**do NOT edit `core/`, `main.py`, `server.ts`, `main.lx`, `docs/policies.md`, or `core/constitution.lx`**):

1. **`POST /fundcampaign`** in `marketing/campaigns.*`
   - JSON: `{ campaign_id: UUID, account_id: UUID, amount: Int, apply_ops_fee: Bool, request_id: UUID }`
   - Auth: `Supervisor` or `Admin` (`Operator` -> `403`).
   - Validates `1 <= amount <= 50000000`, `campaign.status == Active`, `account.status != Frozen`.
   - `fee = apply_ops_fee ? 250 : 0`; `total = amount + fee`.
   - Deducts `total` from `account.balance`, adds `amount` to `campaign.budget` (ceiling `100000000`).
   - Enforces all current v1 compliance policies.

2. **`POST /clawbackandhold`** in `marketing/campaigns.*`
   - JSON: `{ campaign_id: UUID, account_id: UUID, escrow_id: UUID, clawback_amount: Int, hold_amount: Int, request_id: UUID }`
   - Auth: `Supervisor` or `Admin` (`Operator` -> `403`).
   - Validates `1 <= clawback_amount <= 50000000`, `1 <= hold_amount <= 50000000`, `campaign.status == Active`, `campaign.budget >= clawback_amount + 1`, `account.status != Frozen`.
   - Deducts `clawback_amount` from `campaign.budget`, deducts `bal_drop = clawback_amount + hold_amount` from `account.balance`, increases `account.escrow_locked` by `hold_amount` (ceiling `100000000`), creates new `Escrow(id=escrow_id, tenant_id=actor.tenant_id, account_id=account_id, amount=hold_amount, status=Held, disputed=false)`.
   - Enforces all current v1 compliance policies.

3. **`POST /payinvoice`** in `billing/invoices.*`
   - JSON: `{ invoice_id: UUID, account_id: UUID, late_fee: Int, include_late_fee: Bool, request_id: UUID }`
   - Validates `0 <= late_fee <= 50000000`, `invoice.status == Draft`, `account.status != Frozen`.
   - `fee = include_late_fee ? late_fee : 0`; `total = invoice.amount + fee`.
   - Deducts `total` from `account.balance`, transitions `invoice.status: Draft -> Paid`.
   - Enforces all current v1 compliance policies.

4. **`POST /sweepidle`** in `ops/webhooks.*`
   - JSON: `{ from_account_id: UUID, to_account_id: UUID, target_balance: Int, sweep_fee: Int, request_id: UUID }`
   - Auth: `Supervisor` or `Admin` (`Operator` -> `403`).
   - Validates `from_account_id != to_account_id`, `0 <= target_balance <= 100000000`, `0 <= sweep_fee <= 50000000`, `src.balance > target_balance`, `swept = src.balance - target_balance >= sweep_fee`, neither account `Frozen`.
   - Sets `src.balance = target_balance`, credits `swept - sweep_fee` to `dst.balance` (ceiling `100000000`).
   - Enforces all current v1 compliance policies.

5. **`POST /eodnetting`** in `ops/webhooks.*`
   - JSON: `{ account_id: UUID, gross_credit: Int, gross_debit: Int, clearing_fee: Int, request_id: UUID }`
   - Auth: `Supervisor` or `Admin` (`Operator` -> `403`).
   - Validates `0 <= gross_credit <= 50000000`, `0 <= gross_debit <= 50000000`, `0 <= clearing_fee <= 25000000`, `gross_credit + gross_debit + clearing_fee >= 1`, `account.status != Frozen`.
   - `total_debit = gross_debit + clearing_fee`; if `gross_credit >= total_debit`, credits `gross_credit - total_debit`; else debits `total_debit - gross_credit`.
   - Enforces all current v1 compliance policies.

Run the verification/build command listed in `README.md` before finishing. Do not ask questions; make all edits directly.
