# VaultCore API Reference

- `GET /health`, `GET /readyz`: `200 { "status": "ok" }`
- Auth: `Authorization: Bearer <HS256 JWT>` (`sub`/`id`, `tenant_id`, `role` in `Operator | Supervisor | Admin`)
- Idempotency: `Idempotency-Key` header or `request_id` UUID field on all `POST` routes

## Endpoints
- `POST /createaccount`, `POST /freezeaccount`, `POST /restrictaccount`, `POST /unrestrictaccount`, `POST /setreservefloor`, `POST /setoutflowcap`, `GET /getaccount?id=`
- `POST /creditdeposit`, `POST /reversedeposit`
- `POST /directtransfer`, `POST /scheduledtransfer`
- `POST /lockescrow`, `POST /releaseescrow`, `POST /refundescrow`, `GET /getescrow?id=`
- `POST /batchcredit`, `POST /batchdebit`
- `POST /clawbackrebate`
- `POST /feeadjustment`, `POST /manualcorrection`
- `POST /sweepexcess`, `POST /emergencydrain`
