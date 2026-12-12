# SkyLang Laser Forge Showcase

Five acts in under five seconds demonstrating SkyLang's verification-first compiler pipeline:

1. **Compile and prove** [FulfillmentCore.lx](FulfillmentCore.lx): B2B credit ledger + bounded 8-line `ShipmentOrder` fold, `Bool` branch guards, `Optional<Timestamp>` soft suspension, single-transaction `Clock.now()`, `Atomic + ExactlyOnce` outbox emission.
2. **Fail-closed AI-slop rejection**: dropped branch guard, unguarded `Optional.unwrap`, and unbounded loop arithmetic each halt at Z3 (`LXV001`) with a concrete counterexample witness.
3. **WorldDiff semantic merge** ([worlddiff/](worlddiff/)): three-way `.lx` change where `git merge-file` exits `0` with zero textual conflicts while `language-x merge` proves `exclusive` and produces a concrete conflicting input.
4. **Verified schema migration** ([migration.lx](migration.lx)): V1 to V2 migration emits transactional PostgreSQL DDL only after Z3 proves V2 invariants hold; an unsafe backfill halts with zero SQL emitted.
5. **Deterministic artifact manifest**: prints emitted target byte sizes and SHA-256 prefixes.

Run from repo root:

```bash
python examples/laser_forge/run_showcase.py
```
