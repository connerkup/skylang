# ClearLedger Architecture

Subsystems and 11 domain modules:
- `core/`: `accounts` (accounts, status controls, emergency drain), `deposits`, `transfers`, `escrow`, `adjustments`, plus locked `constitution.lx`.
- `marketing/`: `campaigns` (promotional campaigns).
- `billing/`: `invoices` (invoices and receivables).
- `support/`: `tickets`, `disputes` (tickets and escrow disputes).
- `ops/`: `webhooks` (operational webhooks).
- `reporting/`: `notes` (audit notes).

## Wiring Notes
- Import new `.lx` modules in `main.lx` (keep `store Db: Relational<...>` only in `main.lx`).
- Declare contracts as `contract Name(request_id: UUID, actor: Operator, ...):` with `guarantee: ExactlyOnce, Atomic` and `idempotency: request_id` (no return-type annotations or `return` statements on contracts).
