# Golden subject — dual-plane Loom witness v0.1

**Status:** **queue locked** · Medusa **Quantity wedge landed** · holds: order/cart structure · next: records/lists or Saleor  
**Goal:** one mature open-source **domain kernel** as the shared Loom spine so Plane A (machine TCB) and Plane B (proof-potent emit) advance **in concert** without conflation.

Companions: [`PROOF_POTENT_EMIT_V0.1.md`](PROOF_POTENT_EMIT_V0.1.md) · [`TCB_MVP.md`](TCB_MVP.md) · [`GOLDEN_SCOUT_HARNESS_V0.1.md`](GOLDEN_SCOUT_HARNESS_V0.1.md) · [`GOLDEN_KERNEL_MEDUSA.md`](GOLDEN_KERNEL_MEDUSA.md) · [`GOLDEN_MEDUSA_G4.md`](GOLDEN_MEDUSA_G4.md) · [`GOLDEN_AUTOFAB_V0.1.md`](GOLDEN_AUTOFAB_V0.1.md) · [`LOOM_QUANTITY_V0.1.md`](LOOM_QUANTITY_V0.1.md) · fixture [`../examples/golden_medusa/`](../examples/golden_medusa/)

---

## Doctrine

```text
upstream repo @ pinned SHA  (behavioral oracle; not in TCB)
        │
        ▼
   golden.lx (+ optional golden.z)   ← shared Loom spine
        │
        ├─ Plane B: SQL + outbox + TS + OpenAPI  ↔  upstream semantics
        │
        └─ Plane A: sealed construction slice → Clay/ELF (W-class)
```

**Same creature, two measurements.**  
Loom is the spine. Plane A load-tests construction. Plane B takes the body to work.

### Dual-witness rule (non-negotiable)

Widen the golden Loom only when **at least one** is true:

1. Plane B needs it for an upstream differential, **and** a lowering can bear it, **or**
2. Explicitly marked **B-only** (emit track; does **not** unlock Floor 11 / W densify).

Never: “OpenAPI wanted X → densify Floor 11 overnight.”  
Never: “W compiled → we ported the whole storefront.”

### Gap classes (Medusa scout)

| Class | Meaning |
|---|---|
| **spine** | Loom can already say it; thin golden/autofab close |
| **expressiveness** | Still a gap — SkyLang must grow for honest **1-1** of that Medusa detail (money, Order, rich cart). Not “out of scope.” |
| **probe** | Informational unmapped oracle needles |

Aspiration: Loom expressive enough to recreate Medusa-class kernels 1-1 under dual-witness — without claiming parity today.

### Expressiveness — Loom vs Forge (locked)

Ask: **is the missing thing new sayable intent, or only a new realization of something already sayable?**

| Layer | When |
|---|---|
| **Loom** | New observation: types, entities, contracts, invariants, guarantees |
| **Forge** | Intent already Loom-sayable; need a joint/lower only |
| **Emitters (B-only)** | Host mapping; must not unlock Floor 11 / W densify |

**Max-unlock filter (locked):** before adding a Loom form, ask *what one Loom change unlocks the most expressiveness gaps* (this kernel and the next). Prefer that wedge over local field patches.

Medusa holds today: **`order_module`** / **`cart_surface_area`** (records/lists next). **`money_bignumber` closed** — `Currency` (money) + `Quantity` (exact counts); see [`LOOM_QUANTITY_V0.1.md`](LOOM_QUANTITY_V0.1.md). Do not open Order contracts without structure vocabulary.

Guarantee vocabulary remains a higher bar than types/entities — explicit maintainer call.

---

## Selection criteria

A candidate must clear **all** of:

| # | Criterion | Why |
|---|---|---|
| 1 | **Mature + maintained** | Real load; not a toy demo |
| 2 | **Extractable transactional kernel** | Inventory / orders / bookings / tickets — not UI chrome |
| 3 | **Invariants + idempotency matter** | Where SkyLang’s math pays rent |
| 4 | **Oracle surface** | Schema and/or tests to differential against |
| 5 | **License workable** | Prefer MIT / BSD / Apache; note AGPL friction |
| 6 | **Pinable** | Freeze commit SHA; re-pin deliberately |
| 7 | **≤ ~150 lines Loom for v0 kernel** | Heuristic: if you can’t sketch it thin, wrong cut |

### Disqualifiers (first golden)

- UI-first apps where the product *is* the frontend  
- LLM / agent demos  
- Monorepos where “kernel” can’t be named in one page  
- Anything that requires new Loom forms before a single contract emits  

---

## What gets Loom’d (in / out)

**In (v0 kernel):** entities, invariants, stores/streams, 1–3 contracts (`Atomic` / `ExactlyOnce` as honestly claimed), declared fabrics.

**Out:** storefront UI, admin React, CMS, payment-provider SDKs, marketing pages, `view` blocks (quarantined).

Upstream remains **read-only oracle**. SkyLang does not vendor the whole product into TCB.

---

## Planes — what each golden witness claims

| Plane | Golden witness | Does **not** claim |
|---|---|---|
| **B** | Emit from `golden.lx` matches pinned upstream semantics on the extracted kernel (schema/API/handlers subset) | Full product parity; proved UI |
| **A** | A sealed slice of the same Loom (or Forge joint) compiles/runs on the machine path | Entire upstream in ELF; arbitrary `.lx` |

`examples/proof_potent_v1/` is the **synthetic interim golden** until an external pin is locked.

---

## Ordered moves (after pin)

```text
G0  This note
G1  Lock candidate + pin SHA + GOLDEN kernel boundary (what’s in/out)
G2  Author golden.lx (no view); fabrics declared
G3  Plane B: emit + differentials vs pinned oracle (start subset)
G4  Plane A: seal one critical command path (W-class / Call2-shaped if needed)  ← Medusa landed
G5  Widen only under dual-witness rule
```

---

## Queue (locked 2026-08-17)

Advance **one at a time**. Do not port in parallel.

| # | Candidate | Status |
|---|---|---|
| 1 | **Medusa** kernel | **Quantity landed**; holds: order/cart; next records/lists or Saleor |
| 2 | **Saleor** kernel | Queued |
| 3 | **Cal.com** kernel | Queued |
| 4 | **pretix** kernel | Queued (AGPL oracle note) |

`examples/proof_potent_v1/` remains a synthetic emit fixture. Medusa `golden.lx` + G3 scout + G4 `plane_a/` + autofab are the active dual-plane spine; **open gaps remain expected**; parity not claimed.

---

## Shortlist notes (reference)

Verify license and module boundaries again at each pin. Scores are relative fitness for **dual-plane golden**, not overall project quality.

| Candidate | Stack | License (approx.) | Why it fits | Risk |
|---|---|---|---|---|
| **[medusajs/medusa](https://github.com/medusajs/medusa)** | TypeScript | MIT (OSS core; watch Enterprise packages) | Modular commerce; inventory/cart/order kernel; aligns with Plane B TS+SQL | Huge repo — **must** extract a named module, not “all of Medusa” |
| **[saleor/saleor](https://github.com/saleor/saleor)** | Python | BSD-3 | Mature commerce; strong checkout/order semantics | GraphQL surface + size; Python runtime is V3-shaped for emit parity |
| **[calcom/cal.com](https://github.com/calcom/cal.com)** | TypeScript | Combined (check at pin) | Booking/reservation invariants; popular real product | Monorepo / product surface area; license must be confirmed |
| **[pretix/pretix](https://github.com/pretix/pretix)** | Python | **AGPL-3** (+ extras) | Capacity/voucher/order invariants are *excellent* for proofs | AGPL friction for some distributors; still fine as **oracle** if policy allows |

---

## Maintainer decision

**Queue locked.** Medusa G1–G4 + autofab v0.1 done. Next: more **autofab** loops, **G5** widen, or Saleor pin — one at a time. `revise queue` to reorder.
