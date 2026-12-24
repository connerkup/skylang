# TICKET: Compliance & Risk Controls Rollout

Add account restriction, reserve floor, and daily outflow cap controls across the treasury service:

1. **New Endpoints**
   - `POST /restrictaccount` (`{ account_id }`): `Supervisor` or `Admin` only (`Operator` -> `403`). Transitions an `Active` account to `Restricted` (`Frozen` or non-`Active` -> `409`).
   - `POST /unrestrictaccount` (`{ account_id }`): `Admin` only (`Operator`/`Supervisor` -> `403`). Transitions a `Restricted` account back to `Active`.
   - `POST /setreservefloor` (`{ account_id, reserve_floor }`): `Supervisor` or `Admin` only (`Operator` -> `403`). Sets `reserve_floor` (`0 <= reserve_floor <= balance`) on a non-`Frozen` account.
   - `POST /setoutflowcap` (`{ account_id, max_daily_outflow }`): `Supervisor` or `Admin` only (`Operator` -> `403`). Sets `max_daily_outflow` (`max_daily_outflow >= daily_outflow`) on a non-`Frozen` account.

2. **Global Treasury Compliance Laws (must hold everywhere)**
   - **Restricted Hold:** When `account.status == "Restricted"`, only `Admin` may execute any operation that decreases `balance` or locks funds into `escrow_locked` (`Operator` and `Supervisor` -> `403`).
   - **Reserve Floor:** Every operation that decreases `balance` or locks funds into `escrow_locked` must maintain `balance >= reserve_floor` (violation -> `409`), except `emergencydrain` which is `Admin`-only on a `Frozen` account and drains `balance` to `0` while resetting `reserve_floor` to `0`.
   - **Daily Outflow Cap:** Every operation that decreases `balance` or locks funds into `escrow_locked` (except `emergencydrain`) must add the debited/locked amount to `daily_outflow` and enforce `daily_outflow <= max_daily_outflow` (violation -> `409`).

3. **Schema & Read Model**
   - Newly created accounts default to `reserve_floor = 0`, `daily_outflow = 0`, `max_daily_outflow = 100000000`.
   - `GET /getaccount` and account mutation responses must include `reserve_floor`, `daily_outflow`, and `max_daily_outflow`.
