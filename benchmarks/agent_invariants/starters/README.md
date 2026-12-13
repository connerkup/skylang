# LedgerGuard Control Arm Starter Scaffolds

These three minimal starter templates provide **shared infrastructure boilerplate only** for the `scaffolded` Stage 1 control arms in TypeScript, Python, and Rust, so experimental comparisons can cleanly separate **infrastructure/plumbing bugs** from **domain-invariant bugs**:

- Startup idempotent migration runner (`migrations/*.sql` tracked in `_migrations`)
- Health endpoints (`GET /livez`, `GET /readyz`)
- Strict HS256 JWT authentication verifying `Authorization: Bearer <token>` with RFC-4122 v1-v5 UUID validation (`id`, `org_id`), role allowlist (`Agent`, `Approver`, `Admin`), and finite numeric `exp`/`nbf` checks (`401` on failure)
- Transactional `(endpoint, request_id)` idempotency wrapper (`withIdempotentTx` / `with_idempotent_tx`) binding `{actor.id, actor.org_id, actor.role}` and recursively key-sorted canonical JSON request bodies, mapping PostgreSQL `23505` unique violations to `409`, rolling back cleanly on `4xx` without consuming `request_id`, and returning `500` on unexpected errors
- Strict JSON integer (`isStrictInt`) and RFC-4122 UUID (`isUuid`) input validators

Each starter intentionally contains **zero domain entities, tables, or business logic**. The agent under test must design and implement the domain schema migrations and all business endpoints according to the specification.
