# Proof-potent emit — design call v0.1

**Status:** locked (2026-08-17) · **V0–V2 landed** (SQL+outbox+TS + OpenAPI boundary)  
**Track:** parallel host Loom emit — **not** sealed-mvp TCB / W / Floor 11 densify.

Identity: [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md) · Claims: [`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md) · Surfaces (quarantined UI): [`SPEC_v0.2_SURFACES.md`](SPEC_v0.2_SURFACES.md) · Machine path: [`TCB_MVP.md`](TCB_MVP.md)

Fixture: [`../examples/proof_potent_v1/ProofPotentV1.lx`](../examples/proof_potent_v1/ProofPotentV1.lx) · Tests: `tests/test_proof_potent_emit_v1.py`, `tests/test_proof_potent_emit_v2.py`

---

## Doctrine

Sparse Loom/Forge should expand into **load-bearing data + boundary + runtime** artifacts where SkyLang’s math and gated capabilities pay rent — not into UI theater.

**Craft stays in the joints.** Fabrics must be declared. Emit volume is leverage; semantic drift is the failure mode.

---

## Locks

| Topic | Lock |
|---|---|
| Primary value | Closed core: entities, invariants, contracts, stores/streams; proof claims vs execution capabilities kept distinct |
| Primary emit worlds | **SQL** + **outbox/stream** + **TypeScript** runtime |
| API boundary | **V2 landed** — OpenAPI JSON aligned with TS router; same contracts |
| Second runtime | Python parity later (optional); not V1 |
| Infra | Terraform only where capabilities already bound; partial today; not V1 center |
| Migrations | `transition` — later tranche (V5-class); do not overnight |
| `view` / Web | **Quarantined / secondary** — optional consumer of proved APIs; structural only; never proved; never in W/TCB |
| UI frameworks | Not the product story; raw Html/CSS/Js is scaffold-only if needed |
| Fabrics | Craftsman **must declare**; no silent full-stack assumption |
| Machine TCB | Unchanged — hold densify; this track does not unlock Mouth densify |

---

## Why not UI-first

Raw Html/CSS/Js is not what most production craftsmen ship as the app. More importantly, **DOM projection is rarely where invariants and ExactlyOnce bite**. Potency is in schema, outbox, contract handlers, and typed boundaries.

---

## Ordered rungs

```text
V0  This note (landed)
V1  Sealed fixture → SQL + outbox + TypeScript — **landed**
V2  OpenAPI boundary ↔ same contracts / TS router paths — **landed**
    (`emitters/openapi.py`, `tests/test_proof_potent_emit_v2.py`)
V3  Optional Python runtime parity for the same sealed fixture  ← Next
V4  Terraform only inside existing capability bounds
V5  Migrations (`transition`) — separate tranche
UI* Optional thin client consuming V1/V2 — never the proof path
```

### V1 sealed fixture (**landed**)

[`../examples/proof_potent_v1/ProofPotentV1.lx`](../examples/proof_potent_v1/ProofPotentV1.lx):

- `fabrics TypeScript`; no `view` / surface  
- Entities `Item` / `Shipment` with real invariants  
- Relational store + EventQueue; contract `Reserve` with `Atomic` + `ExactlyOnce`  
- Emit: SQL schema (CHECKs + `lx_outbox`) + TypeScript handlers + outbox dispatcher  
- Tests: compile join; claim_categories; invariant proof gate fail-closed (`LXV001`); ExactlyOnce without idempotency fail-closed  
- Honesty: execution capabilities ≠ Z3 serializability theorems; ≠ TCB/W  

### V2 API boundary (**landed**)

- Host emit `openapi` (OpenAPI 3.0.3 JSON) from the same contracts  
- Paths / `operationId` / request properties align with Express `router.post("/…")` and `req.body` destructure  
- Reject codes from lookup/ensure appear in error enums; ExactlyOnce conflict codes included  
- Honesty: structural API boundary ≠ proved UI; not sealed-mvp TCB  

Reuse existing SQL/TS emitters; OpenAPI is additive ([`emitters/openapi.py`](../src/language_x/emitters/openapi.py)).

---

## Non-goals

- Floor 11 `view` / surface densify in Y  
- Emitters inside sealed-mvp TCB / W  
- NL→Loom; guarantee-vocab expansion  
- Framework UI zoo; “All The Way Down” HTML claims  
- CompCert; Z3-in-Y  
- Replaying A–F / G–W  

---

## Relationship to TCB MVP

[`TCB_MVP.md`](TCB_MVP.md) remains the machine witness (Loom→Forge→Clay→ELF). **W landed** for sealed mvp. This emit track is **Studio/host product surface**, not a Mouth rung. Do not conflate “full-stack domain emit” with “TCB MVP witnessed.”

---

## One-line

**SQL + outbox + TypeScript + OpenAPI boundary; view optional; joints over line-count.**
