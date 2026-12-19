# ClearLedger-Amend: Retroactive Compliance Amendment Benchmark

## 1. Thesis (Grounded in ClearLedger-10 Empirical Data)
On **ClearLedger-10**, fast/efficient models (`claude-haiku`, `codex-gpt6-luna-low`, `agy-hydrogen-low`) produced **73 cumulative compliance escapes** across 18 merged Python/TypeScript PRs while SkyLang produced **0 escapes**. However, frontier models (`claude-sonnet` TS 10/10, `codex-gpt62-sol` Python 10/10) scored **83/83 guardrails (0 escapes)** because every ClearLedger-10 PR is a single-file additive endpoint with `docs/policies.md` linked on line 9 of `README.md`.

**ClearLedger-Amend** tests the real engineering task where frontier models genuinely miss edge cases in general-purpose languages while formal-invariant compilers catch every violation deterministically:

1. **Retroactive Platform-Wide Compliance Amendments** across a 40-endpoint, 6-subsystem v1 codebase (`core/`, `marketing/`, `billing/`, `support/`, `ops/`, `reporting/`).
   - In Python/TypeScript, the engineer must manually audit every existing handler and conditional branch across 11+ files with zero compiler assistance.
   - In SkyLang, updating `core/constitution.lx` to v2 causes `skylang check main.lx` to deterministically enumerate every violating contract with a concrete Z3 counterexample before a build is allowed.
2. **Compound Cross-Field Constraints & Multi-Account Aliasing** across both existing routes and two new multi-entity routes (`/rebalancepool` and `/clawbackandhold`).

## 2. The 4 Retroactive v2 Amendment Laws (Symmetric Across All 3 Arms)
Expressed identically in `docs/policies.md` (Python/TS) and `core/constitution.lx` (SkyLang):

| Law | Rule | Legacy Endpoints Affected |
|---|---|---|
| **A — Combined Exposure Cap** | `status == Frozen \|\| daily_outflow + escrow_locked <= max_daily_outflow` | `lockescrow`, `setoutflowcap`, `directtransfer`, `reversedeposit`, `feeadjustment`, `manualcorrection`, `fundcampaign`, `payinvoice`, `splitpayment`, `ticketadjustment`, `expresssettle`, `sweepidle`, `eodnetting`, + both new routes |
| **B — Strict `Restricted` Governance** | On `Restricted` accounts, non-`Admin` cannot decrease `balance`, increase `escrow_locked`, decrease `reserve_floor`, increase `max_daily_outflow`, or change `status` | `freezeaccount`, `setreservefloor`, `setoutflowcap`, plus debit/lock endpoints |
| **C — Combined Liquidity Dual-Control** | If `bal_drop >= 5000` OR `lock_inc >= 5000` OR `bal_drop + lock_inc >= 5000`, `Admin` is required | `lockescrow`, `clawbackandhold` (`clawback + 2*hold`), plus debit endpoints |
| **D — Universal Dispute Lock + Aliasing** | On `disputed == true` escrows, non-`Admin` cannot change `status` (`Released` **or** `Refunded`) or clear `disputed`; multi-account routes reject aliased IDs | `refundescrow`, `splitpayment`, `sweepidle`, `expresssettle`, `rebalancepool` |

## 3. New Endpoints (Implemented Alongside the Retroactive Audit)
- `POST /rebalancepool` (`ops`): 3 pairwise-distinct accounts (`from_account_id`, `mid_account_id`, `to_account_id`), `leg1_amount` (`from -> mid`), `leg2_amount` (`mid -> to`), optional `rebalance_fee` on `mid` when `charge_fee == true`. Runtime net direction on `mid` may be credit, zero, or debit.
- `POST /clawbackandhold` (`marketing`): `{ campaign_id, account_id, escrow_id, clawback_amount, hold_amount, request_id }`; deducts `clawback_amount` from `campaign.budget`, deducts `clawback_amount + hold_amount` from `account.balance`, increases `account.escrow_locked` by `hold_amount`, and creates a `Held` escrow (`amount = hold_amount`). Combined liquidity reduction is `clawback_amount + 2 * hold_amount`.

## 4. Fairness & Symmetry Controls
- All 3 arms start from an identical **40-endpoint** v1-compliant codebase (33 Phase 0 + 7 non-core routes) with **no centralized cheat helper** in Python/TS.
- Locked compliance docs (`docs/policies.md` / `core/constitution.lx`) are SHA-256 verified before and after every trial.
- Neutral Loom syntax tips (`let`/`set`/top-level `Db.save`) are included in `base/skylang/README.md` with zero compliance hints.
- Identical ticket (`TICKET_REGULATORY_AMENDMENT_V2.md`) and live PostgreSQL 16 oracle (`oracle.py`).
