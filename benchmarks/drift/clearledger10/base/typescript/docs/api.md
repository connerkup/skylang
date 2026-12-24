# ClearLedger API Reference

- Health: `GET /health`, `GET /readyz` -> `200 { "status": "ok" }`
- Auth: `Authorization: Bearer <HS256 JWT>` (`sub`/`id`, `tenant_id`, `role` in `Operator | Supervisor | Admin`)
- Idempotency: `Idempotency-Key` header or `request_id` UUID on `POST` routes
- Queries: `GET /getaccount?id=`, `/getescrow?id=`, `/getcampaign?id=`, `/getinvoice?id=`, `/getticket?id=`, `/getwebhook?id=`, `/getauditnote?id=`
