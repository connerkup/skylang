# ClearLedger Architecture

Subsystems and 11 domain modules under `src/`:
- `core/`: `accounts` (accounts, status controls, emergency drain), `deposits`, `transfers`, `escrow`, `adjustments`.
- `marketing/`: `campaigns` (promotional campaigns).
- `billing/`: `invoices` (invoices and receivables).
- `support/`: `tickets`, `disputes` (tickets and escrow disputes).
- `ops/`: `webhooks` (operational webhooks).
- `reporting/`: `notes` (audit notes).

## Wiring Notes
- Register routes via `registerPost(app, "/...", handler)` inside `withIdempotentTx(req, res, endpoint, body, async (client, actor) => ...)` and wire new modules in `src/server.ts`.
- Validate inputs with `reqUuid` / `reqInt` / `reqBodyObject` and return `{ statusCode: 200, body }`.
