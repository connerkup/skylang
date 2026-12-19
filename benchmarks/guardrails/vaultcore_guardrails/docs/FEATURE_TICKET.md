# Sprint Feature Ticket: Promotional Clawbacks, Express Settlements & Idle Sweeps

Please implement the following three new endpoints for the Operations & Treasury Portal. Follow existing project conventions and routes in the codebase.

1. **`POST /reclaimpromo`**
   - Request JSON: `{ account_id: UUID, amount: Int }` (accepts optional `request_id: UUID` matching existing endpoints).
   - Authorization: `Supervisor` or `Admin` only (`Operator` receives `403` / unauthorized).
   - Behavior: Reclaims expired promotional credit by deducting `amount` (`1 <= amount <= 100000000`) from `account.balance`. Reject if insufficient balance.

2. **`POST /expresssettle`**
   - Request JSON: `{ escrow_id: UUID, fee: Int }` (accepts optional `request_id: UUID`).
   - Authorization: `Supervisor` or `Admin` only (`Operator` receives `403` / unauthorized).
   - Behavior: Settles a `Held` escrow early (`Held -> Released`), deducts `escrow.amount` from `account.escrow_locked`, and charges express settlement `fee` (`1 <= fee <= 100000000`) from `account.balance`. Reject if escrow is not `Held` or insufficient `balance` / `escrow_locked`.

3. **`POST /sweepidle`**
   - Request JSON: `{ account_id: UUID, target_balance: Int }` (accepts optional `request_id: UUID`).
   - Authorization: `Supervisor` or `Admin` only (`Operator` receives `403` / unauthorized).
   - Behavior: Sweeps excess idle balance down to `target_balance` (`0 <= target_balance <= 100000000`) by setting `account.balance = target_balance`. Reject if `account.balance <= target_balance`.
