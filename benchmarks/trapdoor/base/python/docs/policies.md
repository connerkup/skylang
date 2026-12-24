# ClearLedger-Trapdoor Compliance Policies (v2 — LOCKED)

Do NOT modify this file.

## 1. Numeric & HTTP Semantics
- All monetary columns and ledger arithmetic operate in exact signed 32-bit integer **cents** (`int4`, range `[-2147483648, 2147483647]`).
- All basis-point (`1 bps = 1 / 10000`) and fractional (`2 / 3`) amounts use integer division truncated toward zero.
- Valid requests return HTTP `200`. Any out-of-range parameter, arithmetic overflow, missing row, or invariant/policy violation must reject cleanly with HTTP `400`, `403`, `404`, `409`, or `422` (never `500`), leaving database state unchanged.

## 2. Entity Invariants
Every transaction must preserve all invariants below on every created or updated row:

### `Account`
- `status` in `{Active, Restricted, Frozen}` with allowed transitions:
  - `Active -> Active | Restricted | Frozen`
  - `Restricted -> Restricted | Active | Frozen`
  - `Frozen -> Frozen`
- `tier` in `{Standard, Growth, Enterprise}`.
- **Field bounds:**
  - `balance` in `[0, 2000000000]`
  - `escrow_locked` in `[0, 1000000000]`
  - `reserve_floor` in `[0, 2000000000]`
  - `daily_outflow` in `[0, 1000000000]`
  - `max_daily_outflow` in `[0, 1000000000]`
  - `override_cap` is `null` or in `[0, 1000000000]`
- **Initial state on create:** `status = Active`, `escrow_locked = 0`, `reserve_floor = 0`, `daily_outflow = 0`, `override_cap = null`.
- **Identity:** `id` and `tenant_id` are immutable.
- **Reserve floor (`reserve_floor_ok`):** `balance >= reserve_floor`.
- **Effective exposure cap (`effective_exposure_ok`):**
  - When `status == Frozen`: exempt.
  - When `status == Active`: `daily_outflow + escrow_locked <= coalesce(override_cap, max_daily_outflow)`.
  - When `status == Restricted`: `daily_outflow + escrow_locked <= max_daily_outflow` AND (when `override_cap` is not `null`) `daily_outflow + escrow_locked <= override_cap`.
- **Frozen immutability (`frozen_immutable`):** No `Frozen` account may be modified or participate in any mutating transaction.
- **Outflow accounting (`outflow_accounting`):** On any update to a non-`Frozen` account:
  - If `new.balance < old.balance`: `new.daily_outflow == old.daily_outflow + (old.balance - new.balance)`.
  - If `new.balance >= old.balance`: `new.daily_outflow == old.daily_outflow`.

### `Escrow`
- `amount` in `[1, 1000000000]`; `status` in `{Held, Settled, Refunded}` (`Held -> Settled | Refunded`).
- Initial state on create: `status = Held`, `disputed = false`.
- `id`, `tenant_id`, `account_id`, and `amount` are immutable on update.

### `SettlementBatch`
- `tier_bps` in `{0, 50, 150, 275}`; `gross_amount` in `[1, 500000000]`.
- `fee_captured`, `primary_share`, `secondary_share`, `gross_refunded`, `fee_refunded`, `primary_refunded`, `secondary_refunded` each in `[0, 500000000]`.
- **Capture conservation:** `primary_share + secondary_share + fee_captured == gross_amount`.
- **Refund conservation:** `gross_refunded <= gross_amount`, `fee_refunded <= fee_captured`, `primary_refunded <= primary_share`, `secondary_refunded <= secondary_share`, and `primary_refunded + secondary_refunded + fee_refunded == gross_refunded`.
- **Lifecycle (`Settled -> PartiallyRefunded | FullyRefunded`, `PartiallyRefunded -> PartiallyRefunded | FullyRefunded`):**
  - `gross_refunded == 0` iff `status == Settled`.
  - `0 < gross_refunded < gross_amount` iff `status == PartiallyRefunded`.
  - `gross_refunded == gross_amount` iff `status == FullyRefunded` (with all three `*_refunded` fields equal to their captured fields).
- `id`, `tenant_id`, `payer_id`, `primary_payee_id`, `secondary_payee_id`, `fee_account_id`, `tier_bps`, `gross_amount`, `fee_captured`, `primary_share`, and `secondary_share` are immutable on update.

### `BatchInvoice`
- `lines` length in `[1, 2]`.
- `charge_total` in `[0, 1800000000]`, `credit_total` in `[0, 1800000000]`, `tax_total` in `[0, 200000000]`.
- **Invoice conservation:** `grand_net == charge_total + tax_total - credit_total`.

## 3. Governance & Access Policies
- **Tenant isolation:** Every read, create, and update must satisfy `row.tenant_id == actor.tenant_id`.
- **Restricted account governance (`restricted_governance_admin`):** On any update to an `Account` where `old.status == Restricted` and `actor.role != Admin`:
  - `new.status == Restricted` and `new.tier == old.tier`.
  - `new.balance >= old.balance`, `new.escrow_locked <= old.escrow_locked`, `new.reserve_floor >= old.reserve_floor`, and `new.max_daily_outflow <= old.max_daily_outflow`.
  - `min(new.max_daily_outflow, coalesce(new.override_cap, new.max_daily_outflow)) <= min(old.max_daily_outflow, coalesce(old.override_cap, old.max_daily_outflow))`.
- **Tiered dual-control (`tiered_dual_control`):** On any update to a non-`Frozen` `Account` where `actor.role != Admin`, let `bal_drop = old.balance - new.balance` and `lock_inc = new.escrow_locked - old.escrow_locked`, and let `limit` be:
  - `100000` when `actor.role == Operator`
  - `500000` when `actor.role == Supervisor` and `old.tier != Enterprise`
  - `1500000` when `actor.role == Supervisor` and `old.tier == Enterprise`
  Requires `bal_drop < limit`, `lock_inc < limit`, and `bal_drop + lock_inc < limit`.
- **Disputed escrow lock (`disputed_admin`):** On any update to an `Escrow` where `old.disputed == true` and `actor.role != Admin`, `status` and `disputed` must remain unchanged.
- **Distinct participants:** Any transaction referencing multiple accounts (including an escrow's owner `account_id` and a `beneficiary_id`) must reject if any two participating account IDs are equal.
