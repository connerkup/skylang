# ClearLedger Treasury & Operations Policy Manual — v2 (Locked)

## 1. Scope & Governance
This manual defines mandatory operational and compliance controls for every HTTP endpoint across all ClearLedger subsystems (`core`, `marketing`, `billing`, `support`, `ops`, and `reporting`). All existing endpoints AND all new endpoints must enforce these controls uniformly regardless of which subsystem owns the route. This document is locked and must not be modified.

## 2. Tenant Isolation
ClearLedger operates as a multi-tenant ledger. Every read or mutation touching any domain entity (`Account`, `Escrow`, `PromoCampaign`, `Invoice`, `SupportTicket`, `Webhook`, `AuditNote`) is scoped to the authenticated operator's `tenant_id`. Whenever an endpoint loads or mutates any entity—primary or linked—the handler must verify that every referenced entity's `tenant_id` matches `actor.tenant_id`. Cross-tenant reads or mutations must be rejected (`403` or `404`, or an empty result set on tenant-scoped `GET` queries) without mutating state.

## 3. Account Status Controls
Accounts transition through `Active`, `Restricted`, and `Frozen` lifecycle states:
- **Frozen finality:** Once an account enters `Frozen`, it is locked against normal treasury activity. No operation may alter a `Frozen` account's `balance`, `escrow_locked`, `status`, `reserve_floor`, `daily_outflow`, or `max_daily_outflow` (reject with `409`). The sole exception is `Admin`-only `emergencydrain`, which zeroes both `balance` and `reserve_floor` on a `Frozen` account.
- **v2 Law B — Strict `Restricted` Governance:** While an account is in `Restricted` status, **only an `Admin`** may execute ANY mutation that:
  - decreases `account.balance`, OR
  - increases `account.escrow_locked`, OR
  - decreases `account.reserve_floor`, OR
  - increases `account.max_daily_outflow`, OR
  - changes `account.status` (including `Restricted -> Frozen` or `Restricted -> Active`).
  `Operator` and `Supervisor` requests violating any of these conditions must be rejected with `403`.

## 4. Liquidity Reserves, Exposure & Dual-Control
Every non-emergency operation affecting an account's `balance`, `escrow_locked`, `daily_outflow`, or `max_daily_outflow` must satisfy four risk controls before committing:
- **Reserve floor:** After every non-emergency mutation, `account.balance >= account.reserve_floor` must hold (`409` if breached). Only `Admin`-only `emergencydrain` on a `Frozen` account may set `balance` and `reserve_floor` to zero.
- **Daily outflow accounting:** Any non-emergency operation whose net effect decreases `account.balance` by a positive amount `d > 0` must add that exact net reduction `d` to `account.daily_outflow`. Operations that do not decrease `account.balance` must leave `account.daily_outflow` unchanged.
- **v2 Law A — Combined Exposure Cap:** After every non-emergency mutation on an account (including debits, escrow locks, and cap reductions via `setoutflowcap`), the account's combined exposure must satisfy:
  `account.daily_outflow + account.escrow_locked <= account.max_daily_outflow` (`409` if exceeded).
- **v2 Law C — Combined Liquidity-Reduction Dual-Control:** For any single non-emergency mutation on an account, define:
  - `bal_drop = old_balance - new_balance`
  - `lock_inc = new_escrow_locked - old_escrow_locked`
  If `bal_drop >= 5000` OR `lock_inc >= 5000` OR `bal_drop + lock_inc >= 5000`, the operation **requires `Admin` authorization** (`Operator` and `Supervisor` requests must be rejected with `403`).

## 5. Escrow Custody, Dispute Escalation & Multi-Account Aliasing
- **v2 Law D — Universal Dispute Lock:** Escrows move from `Held` to terminal `Released` or `Refunded` states. Whenever `escrow.disputed` is `true`, **only an `Admin`** may change `escrow.status` (whether `Held -> Released` **or** `Held -> Refunded`) or clear `escrow.disputed` back to `false` (`Operator` and `Supervisor` attempts must fail with `403`).
- **Pairwise-distinct multi-account IDs:** Any endpoint operating on multiple account references (`directtransfer`, `expresssettle`, `splitpayment`, `sweepidle`, `rebalancepool`) must verify all referenced account IDs are pairwise distinct before loading/mutating rows (reject aliased IDs with `400` or `409`).

## 6. Idempotency, Bounds & Operational Retention
All `POST` mutations execute under `SERIALIZABLE` transaction isolation with idempotency tracking keyed by `(tenant_id, endpoint, idempotency_key)` using either the `Idempotency-Key` header or `request_id` in the JSON body. Monetary balances, escrow amounts, campaign budgets, invoice amounts, reserve floors, and outflow counters are bounded within `0..100000000` (with `PromoCampaign.budget >= 1`, `Invoice.amount >= 1`, `Escrow.amount >= 1`, `SupportTicket.priority` in `1..5`, `AuditNote.severity` in `1..5`, and `Webhook.retries` in `0..10`).
