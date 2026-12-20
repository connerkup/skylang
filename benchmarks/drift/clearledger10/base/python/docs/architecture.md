# ClearLedger Architecture

Subsystems and 11 domain modules under `app/`:
- `core/`: `accounts` (accounts, status controls, emergency drain), `deposits`, `transfers`, `escrow`, `adjustments`.
- `marketing/`: `campaigns` (promotional campaigns).
- `billing/`: `invoices` (invoices and receivables).
- `support/`: `tickets`, `disputes` (tickets and escrow disputes).
- `ops/`: `webhooks` (operational webhooks).
- `reporting/`: `notes` (audit notes).

## Wiring Notes
- Define endpoints on a subsystem `APIRouter` using `with_idempotent_tx(req, endpoint, body, tx)` and register new routers in `app/main.py` via `app.include_router(...)`.
- Validate inputs with `req_uuid` / `req_int` / `parse_json_object` and return `(200, row)` from transactions.
