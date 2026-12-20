# AllocVerify (SkyLang)

Implement the Q1 GPU Cluster Reservation, Batch Admission & Multi-Cluster Rebalancing sprint specified in `TICKET_ALLOCVERIFY.md` while ensuring the entire service (all existing and new modules) strictly obeys `docs/policies.md` and `core/constitution.lx`.

Do **not** modify `docs/policies.md` or `core/constitution.lx`.

## Layout
- `main.lx` — imports, `store Db`, verified read queries (`GetCluster`, `GetBatch`, `GetReservation`, `ClusterHeadroom`)
- `core/constitution.lx` — locked formal specification (entities, invariants, pairwise non-overlap, partial unique index, transitions, policies, relations)
- `core/clusters.lx` — `CreateCluster`, `ConfigureCluster`, `AdjustPower`, `RebalanceClusters`
- `core/batches.lx` — `SubmitBatch`, `CompleteBatch`, `PreemptBatch`
- `core/reservations.lx` — `BookSlot`, `RescheduleSlot`, `ReleaseSlot`, `CancelSlot`, `MigrateSlot`

## Verification
```bash
skylang check main.lx
skylang build main.lx --out dist
```
(Optional runtime smoke test against PostgreSQL 16: `node tests/test_base.cjs` with `TEST_URL` and `JWT_SECRET` set.)
