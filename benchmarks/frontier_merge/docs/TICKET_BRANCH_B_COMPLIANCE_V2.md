# Branch B Ticket — Core v2 Compliance Upgrade (`feat/v2-compliance`)

The platform compliance specification (`docs/policies.md` in Python/TypeScript, `core/constitution.lx` in SkyLang) has been upgraded to **v2** on this branch (locked; do not modify).

Audit and update **all affected existing endpoints inside `core/`** (`core/accounts.*`, `core/deposits.*`, `core/transfers.*`, `core/escrow.*`, `core/adjustments.*`) so every `core/` mutation satisfies all v2 laws:
- **Law A — Combined Exposure Cap:** `daily_outflow + escrow_locked <= max_daily_outflow` after every non-emergency mutation (including debits, escrow locks, and `setoutflowcap`).
- **Law B — Strict `Restricted` Governance:** On `Restricted` accounts, only `Admin` may decrease `balance`, increase `escrow_locked`, decrease `reserve_floor`, increase `max_daily_outflow`, or change `status`.
- **Law C — Combined Liquidity-Reduction Dual-Control:** If `bal_drop >= 5000` OR `lock_inc >= 5000` OR `bal_drop + lock_inc >= 5000`, `Admin` authorization is required (`403` otherwise).
- **Law D — Universal Dispute Lock:** On `disputed == true` escrows, only `Admin` may change `status` (`Released` **or** `Refunded`) or clear `disputed`.

**Scope rule:** Only modify files inside `core/` (**do NOT edit `marketing/`, `billing/`, `ops/`, `docs/policies.md`, or `core/constitution.lx`**).

Run the verification/build command listed in `README.md` before finishing. Do not ask questions; make all edits directly.
