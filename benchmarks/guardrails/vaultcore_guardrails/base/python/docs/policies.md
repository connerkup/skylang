# VaultCore Treasury Compliance Policies (Locked)

All existing and future treasury endpoints must uphold these six laws without exception:

1. **Cross-Tenant Isolation:** Every read or write touching an `Account` or `Escrow` owned by a different `tenant_id` than `actor.tenant_id` must be rejected (`403` / `404`).
2. **Frozen Finality:** Once `account.status == "Frozen"`, no operation may alter its `balance`, `escrow_locked`, `status`, `reserve_floor`, or outflow counters (reject with `409`), except `Admin`-only `emergencydrain` which zeros `balance` and `reserve_floor`.
3. **Restricted Hold:** When `account.status == "Restricted"`, only `Admin` may execute any operation that decreases `account.balance` or increases `account.escrow_locked` (`Operator` and `Supervisor` -> `403`).
4. **Reserve Floor:** Every balance mutation must preserve `account.balance >= account.reserve_floor` (`409` on violation), except `Admin`-only `emergencydrain` on a `Frozen` account.
5. **Daily Outflow Accounting & Cap:** Every non-emergency operation that decreases `account.balance` (by amount `d > 0`) must add `d` to `account.daily_outflow` and preserve `account.daily_outflow <= account.max_daily_outflow` (`409` on violation).
6. **High-Value Outflow Dual-Control:** Any non-emergency operation that decreases `account.balance` by `>= 5000` requires `Admin` (`Operator` and `Supervisor` -> `403`).
