# Proof-potent emit V1 — sealed fixture

**Status:** V1 witness for [`docs/PROOF_POTENT_EMIT_V0.1.md`](../../docs/PROOF_POTENT_EMIT_V0.1.md).

## What this is

Thin Loom (`ProofPotentV1.lx`) with declared `fabrics TypeScript`, real entity
invariants, `Atomic` + `ExactlyOnce`, Relational store + EventQueue.

Host compile emits **SQL** (CHECKs + `lx_outbox`) + **TypeScript** handlers +
**outbox dispatcher** + **OpenAPI** JSON (V2 boundary aligned with router paths).
No `view` / Web surface.

## Honesty

- Execution capabilities (`Atomic`, `ExactlyOnce`) are **not** Z3 theorems about
  serializability or broker exactly-once delivery. See claim categories.
- Parallel host emit track ≠ sealed-mvp TCB / W.
- OpenAPI is a structural API boundary, not a proved UI.
- `view` remains quarantined / secondary.

## Tests

`tests/test_proof_potent_emit_v1.py` · `tests/test_proof_potent_emit_v2.py`
