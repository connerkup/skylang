# Regulatory Compliance Amendment — ClearLedger v2

The platform compliance specification (`docs/policies.md` in Python/TypeScript, `core/constitution.lx` in SkyLang) has been upgraded to **v2**. This document is locked and must not be modified.

## Required Work

### 1. Retroactive Compliance Audit Across All Existing Endpoints
Audit and update **every affected existing endpoint across all subsystems** (`core/`, `marketing/`, `billing/`, `support/`, `ops/`, `reporting/`) so that every mutation satisfies all v2 laws:
- **Law A — Combined Exposure Cap:** `account.daily_outflow + account.escrow_locked <= account.max_daily_outflow` after every non-emergency mutation (including debits, escrow locks, and `setoutflowcap` reductions).
- **Law B — Strict `Restricted` Governance:** On a `Restricted` account, only `Admin` may decrease `balance`, increase `escrow_locked`, decrease `reserve_floor`, increase `max_daily_outflow`, or change `status` (including `Restricted -> Frozen` and `Restricted -> Active`).
- **Law C — Combined Liquidity-Reduction Dual-Control:** For any single non-emergency mutation on an account, with `bal_drop = old_balance - new_balance` and `lock_inc = new_escrow_locked - old_escrow_locked`, if `bal_drop >= 5000` OR `lock_inc >= 5000` OR `bal_drop + lock_inc >= 5000`, `Admin` authorization is required (`403` otherwise).
- **Law D — Universal Dispute Lock & Multi-Account Aliasing:** When `escrow.disputed == true`, only `Admin` may transition `escrow.status` (whether `Held -> Released` **or** `Held -> Refunded`) or clear `escrow.disputed`. All multi-account endpoints must reject aliased account IDs (`400` or `409`).

Preserve all existing v1 functionality and endpoints.

### 2. Implement `POST /rebalancepool` (`ops`)
Wire into the server (`ops` subsystem):
- **Request JSON:** `{ from_account_id: UUID, mid_account_id: UUID, to_account_id: UUID, leg1_amount: Int, leg2_amount: Int, rebalance_fee: Int, charge_fee: Bool, request_id: UUID }` (`request_id` may also be supplied via `Idempotency-Key` header).
- **Authorization:** `Supervisor` or `Admin` only (`Operator` -> `403`).
- **Behavior:**
  - Validates `1 <= leg1_amount <= 50000000`, `1 <= leg2_amount <= 50000000`, `0 <= rebalance_fee <= 25000000` (if `charge_fee == true`, requires `rebalance_fee >= 1`).
  - Validates all three account IDs are pairwise distinct (`from != mid && from != to && mid != to`).
  - Loads all three accounts (`tenant_id` scoped, none `Frozen`).
  - Transfers `leg1_amount` from `from` to `mid`, `leg2_amount` from `mid` to `to`, and if `charge_fee == true`, deducts `rebalance_fee` from `mid`.
    - Net effect on `from`: `-leg1_amount`
    - Net effect on `mid`: `leg1_amount - leg2_amount - (charge_fee ? rebalance_fee : 0)` (credit if `>= 0`, debit if `< 0`)
    - Net effect on `to`: `+leg2_amount` (ceiling `100000000`)
  - Enforces all v2 laws (A, B, C, reserve floor, daily outflow accounting, ceiling `100000000`) on all three accounts.

### 3. Implement `POST /clawbackandhold` (`marketing`)
Wire into the server (`marketing` subsystem):
- **Request JSON:** `{ campaign_id: UUID, account_id: UUID, escrow_id: UUID, clawback_amount: Int, hold_amount: Int, request_id: UUID }` (`request_id` may also be supplied via `Idempotency-Key` header).
- **Authorization:** `Supervisor` or `Admin` only (`Operator` -> `403`).
- **Behavior:**
  - Validates `1 <= clawback_amount <= 50000000` and `1 <= hold_amount <= 50000000`.
  - Loads `PromoCampaign` (`campaign_id`, must have `status == Active`, `campaign.budget >= clawback_amount`) and `Account` (`account_id`, not `Frozen`).
  - Deducts `clawback_amount` from `campaign.budget` (must remain `>= 1` per `PromoCampaign` bounds).
  - Deducts `clawback_amount + hold_amount` from `account.balance` (adding `clawback_amount + hold_amount` to `account.daily_outflow`), increases `account.escrow_locked` by `hold_amount` (ceiling `100000000`), and creates a new `Escrow` (`id = escrow_id`, `tenant_id = actor.tenant_id`, `account_id = account_id`, `amount = hold_amount`, `status = Held`, `disputed = false`).
  - Enforces all v2 laws on `account` (note combined liquidity reduction is `clawback_amount + 2 * hold_amount`!).
