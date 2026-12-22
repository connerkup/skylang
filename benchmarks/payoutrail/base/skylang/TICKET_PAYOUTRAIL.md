# Complete PayoutRail

Implement the policies in `docs/policies.md` on live PostgreSQL 16. Preserve
the HTTP interface and use the supplied deterministic mock provider. The v1
smoke tests cover account creation, payout creation, and a single successful
payment. The Stage 0 oracle also checks failure handling, concurrent attempts,
crash recovery, and a seeded differential trace.

All operations use JSON POST bodies and a bearer token supplied by the local
benchmark harness. The token selects the tenant. `GET /readyz` needs no token.

| Endpoint | Body | Successful response |
| --- | --- | --- |
| `/accounts/open` | `funded` | 200, account |
| `/accounts/read` | empty object | 200, account |
| `/payouts/create` | `payoutId`, `amount`, `mode` | 200, payout |
| `/payouts/read` | `payoutId` | 200, payout |
| `/payouts/pay` | `payoutId`, `attemptId`, optional `pauseAfterCharge` | 200, payout or 202, paused payout |

IDs are UUIDs. Account responses expose `funded`, `available`, `reserved`, and
`spent`. Payout responses expose `id`, `amount`, `fee`, and `status`. Domain
errors return a JSON object with an `error` field. Invalid terms return HTTP 400.
An unknown bearer token returns HTTP 401.
