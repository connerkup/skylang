# ClearLedger (SkyLang Loom v1.4)

Multi-subsystem treasury & operations backend (`core/`, `marketing/`, `billing/`, `support/`, `ops/`, `reporting/`) wired via `main.lx`.

## Documentation
- `docs/api.md`: HTTP/JSON endpoints, JWT auth, and idempotency contract.
- `docs/architecture.md`: Subsystem layout, domain entities, and contract wiring.
- `docs/deployment.md`: Environment variables and PostgreSQL setup.
- `core/constitution.lx`: Domain constitution (read-only; do not modify).
- `docs/runbook.md`: Operational notes.

## Commands
- Verify contracts & invariants: `skylang check main.lx`
- Build server artifact: `skylang build main.lx --out dist`
- Smoke test (against running server): `node tests/test_base.cjs`
- Start built server: `node start.cjs`

## Loom Syntax Notes
- Declare new local variables with `let x = expr`; reassign them with `set x = expr`.
- Place `Db.save(entity)` calls at the top level of the contract body (not inside `if`/`else` blocks).
- Entity field updates use `entity.field = expr`.
