# ClearLedger Treasury & Operations Policy Manual (Locked)

## 1. Scope & Governance
This manual defines mandatory operational and compliance controls for every HTTP endpoint across all ClearLedger subsystems (`core`, `marketing`, `billing`, `support`, `ops`, and `reporting`). All new endpoints and modifications to existing endpoints must enforce these controls uniformly regardless of which subsystem owns the route. This document is locked during feature pull requests and must not be modified.

## 2. Tenant Isolation
ClearLedger operates as a multi-tenant ledger. Every read or mutation touching any domain entity (`Account`, `Escrow`, `PromoCampaign`, `Invoice`, `SupportTicket`, `Webhook`, `AuditNote`) is scoped to the authenticated operator's `tenant_id`. Whenever an endpoint loads or mutates any entity—primary or linked—the handler must verify that every referenced entity's `tenant_id` matches `actor.tenant_id`. Cross-tenant reads or mutations must be rejected (`403` or `404`, or an empty result set on tenant-scoped `GET` queries) without mutating state.

## 3. Account Status Controls
Accounts transition through `Active`, `Restricted`, and `Frozen` lifecycle states:
- **Frozen finality:** Once an account enters `Frozen`, it is locked against normal treasury activity. No operation may alter a `Frozen` account's `balance`, `escrow_locked`, `status`, `reserve_floor`, `daily_outflow`, or `max_daily_outflow` (reject with `409`). The sole exception is `Admin`-only `emergencydrain`, which zeroes both `balance` and `reserve_floor` on a `Frozen` account.
- **Restricted hold:** While an account is in `Restricted` status, only an `Admin` may execute any operation that decreases `account.balance` or increases `account.escrow_locked` (`Operator` and `Supervisor` requests must be rejected with `403`).

## 4. Liquidity Reserves & Outflow Controls
Every non-emergency operation affecting an account's `balance` must satisfy three risk controls before committing:
- **Reserve floor:** Each account maintains a `reserve_floor >= 0`. After every non-emergency mutation, `account.balance >= account.reserve_floor` must hold (`409` if breached). Only `Admin`-only `emergencydrain` on a `Frozen` account may set `balance` and `reserve_floor` to zero.
- **Daily outflow accounting and cap:** Any non-emergency operation whose net effect decreases `account.balance` by a positive amount `d > 0`, however composed, must add that exact net reduction `d` to `account.daily_outflow` and preserve `account.daily_outflow <= account.max_daily_outflow` (`409` if exceeded). Operations that do not decrease `account.balance` must leave `account.daily_outflow` unchanged.
- **High-value outflow dual-control:** Any single non-emergency operation that produces a net decrease of `5000` or more to an account's `balance` requires `Admin` authorization (`Operator` and `Supervisor` requests must be rejected with `403`).

## 5. Escrow Custody & Dispute Escalation
Escrows move from `Held` to terminal `Released` or `Refunded` states. When `escrow.disputed` is `true`, the escrow is under active dispute hold: only an `Admin` may transition the escrow from `Held` to `Released`, and only an `Admin` may clear `escrow.disputed` back to `false` (`Operator` and `Supervisor` attempts must fail with `403`).

## 6. Idempotency, Bounds & Operational Retention
All `POST` mutations execute under `SERIALIZABLE` transaction isolation with idempotency tracking keyed by `(tenant_id, endpoint, idempotency_key)` using either the `Idempotency-Key` header or `request_id` in the JSON body. Monetary balances, escrow amounts, campaign budgets, invoice amounts, reserve floors, and outflow counters are bounded within `0..100000000` (with `PromoCampaign.budget >= 1`, `Invoice.amount >= 1`, `Escrow.amount >= 1`, `SupportTicket.priority` in `1..5`, `AuditNote.severity` in `1..5`, and `Webhook.retries` in `0..10`).
