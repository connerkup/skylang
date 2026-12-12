# Meta-Pointers & Finite Callee Sets — v0.1

**Status: design riff / stance. Nothing in this document is enforced.**

Not a numbered baby-step deliverable yet. It records a composition idea that
sits beside [`STITCH_V0.1.md`](STITCH_V0.1.md) and
[`INVOKE_V0.1.md`](INVOKE_V0.1.md): **craftsman wiring via names and small
universes of values**, without open OO identity.

Depends on: [`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md),
[`STITCH_V0.1.md`](STITCH_V0.1.md), [`INVOKE_V0.1.md`](INVOKE_V0.1.md),
[`MECHANISM_KERNEL_V0.1.md`](MECHANISM_KERNEL_V0.1.md).

## Sieve test

North star: *a claim is illegal unless its bound is declared.*

| Claim someone might want | Bound that must exist | Allowed? |
| --- | --- | --- |
| "invoke this named contract" | callee exists in system | yes — [`INVOKE_V0.1.md`](INVOKE_V0.1.md) |
| "invoke whatever this pointer names" | pointer's type is a **finite callee set** | yes — this doc |
| "invoke any contract in the program" | (open set) | **no** |
| "hold a live entity object across crossings" | (stale / torn world) | **no** — ids only |
| "store a contract value and call later" | value ∈ declared finite callee set | yes, if set is the bound |

If dispatch can resolve outside a declared finite menu, proofs and execution
claims do not close. That fails the sieve.

## 1. The craftsman itch

Mainstream classes/constructors give a **self-harnessing** loop: name a thing,
wire it, refine it. Language X should preserve that *feeling* without making
"define any class" the unit of extension.

Split:

- **Naming the world** (entities, contracts, stitch constructors, callee
  tags) — encouraged.
- **Forking the metal** (new statement verbs, unmarked guarantees, open
  reflection) — rationed.

Meta-pointers are how wiring stays expressive: you pass and store **indices
into a menu you wrote**, not arbitrary objects.

## 2. Finite callee set

A named, finite set of **contracts** in the same `system` (by name).

Illustrative spelling (non-normative):

```text
callees OrderSteps {
  Checkout
  Refund
  CancelOrder
}
```

Mechanism id: **finite callee set**. Distinct from:

| Construct | Menu of… |
| --- | --- |
| Stitch | Ingress messages / events |
| `Enum(…)` | Field value tags |
| Callee set | Contracts that may be `invoke`d via a pointer |

Same *shape* (closed finite names); different role. Do not overload one keyword
for all three unless a later lexicon deliberately unifies spellings.

## 3. Meta-pointer

A value whose type is a callee set (or a future sibling: event-set pointer).
It does **not** hold a live contract object or a mutable entity. It holds a
**stable name / tag** known to inhabit that set.

Illustrative:

```text
// ptr : OrderSteps
ptr = OrderSteps.Checkout
invoke ptr(requestId: id, productId: pid, quantity: q)
```

Static checks (when implemented):

1. `ptr`'s type is a declared callee set Σ_c.
2. Every assignment to `ptr` is a member of Σ_c (exhaustiveness / membership).
3. `invoke ptr(...)` is sugar for invoking the resolved contract; arity/types
   must be a **common valid instantiation** or use per-member checking at
   each assignment site (lean v0.1: **resolve at assignment**, invoke like a
   fixed callee — simpler; dynamic member with heterogeneous signatures needs
   a later story).
4. No pointer to entity rows as objects — only `UUID` / value ids across
   crossings ([`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md) Q1).

## 4. Combining constructs (the interesting stack)

```text
stitch Σ_e          // what may arrive
callees  Σ_c          // what may be invoked
map      Σ_e → Σ_c    // declared routing (optional sugar)
host                 // open / orchestrator
  receive e ∈ Σ_e
  ptr = route(e)      // meta-pointer ∈ Σ_c
  invoke ptr(...)     // closed crossing
```

Composition is **declaration stacking**, not a new kernel verb. Each layer
keeps a bound:

- events ⊆ Σ_e  
- callees ⊆ Σ_c  
- effects only through `invoke`  

That is the self-harness: craftsman authors Σ_e, Σ_c, and the map; the machine
checks the crossings.

## 5. "True values" — how far

**In:** tags in a finite sum; storing `OrderSteps` values in orchestrator
locals; returning a next-step pointer from a policy expression.

**Out (v0.1 stance):**

- contracts as first-class functions with closures over live store handles  
- reflection (`invoke nameFromString(s)`)  
- subclassing / open implementation of "a contract-like thing"  
- pointers that bypass `invoke` and mutate durable state directly  

Higher-order **within a declared finite universe** is the power sweet spot.
Higher-order over an open program is the proof cliff.

## 6. Relation to today's first-class constructs

| First-class *mechanism* | Domain *name* (not a language feature) |
| --- | --- |
| `contract` | `Checkout` |
| `entity` | `Product` |
| stitch (spec) | `Submit`, `CheckoutEvents` |
| callee set (this riff) | `OrderSteps`, tag `Checkout` |
| meta-pointer (this riff) | a local `ptr` inhabiting `OrderSteps` |

`Checkout` is never a Language X keyword. `contract` (and later `invoke`,
stitch, callee set) are.

## 7. Envelope / doctrine notes

- Callee sets and meta-pointers are organisational / finite-domain, not
  `requires_interleaving` by themselves.
- Dynamic invoke over an **unbounded** name space would sit with
  `requires_external_spec` or worse; keep the set finite.
- Totality of hosts that only `invoke` and decrease a variant stays the
  variant-while story; pointers do not add loops by themselves.

## 8. Acceptance / non-goals

**This doc is successful when** it is the cited stance for "contracts as
values" discussions: finite menu + name/tag pointer + invoke crossing.

**Non-goals:** grammar, IR, emission, baby-step renumbering. Promote to a
ladder step only when `open` / orchestrator specs need callee indirection
enough to specify signatures and heterogeneous arity.

## 9. Open questions

1. **Heterogeneous signatures** — one callee set with different param lists:
   require identical signatures; use a shared input entity; or check per
   branch after refining the pointer type.
2. **Persist pointers?** — store `OrderSteps` in Postgres as text/enum? Lean:
   orchestrator-local first; durable pointers need migration/version story.
3. **Event pointers** — same pattern for stitch tags (`ptr : CheckoutEvents`)
   for forwarding without invoking; probably yes, symmetric mechanism.
4. **Spelling** — `callees` / `capability` / `menu` / sealed union of contracts.

## 10. What this changes in the project

- A written stance: **meta-pointer = index into a declared finite set**.
- Combines cleanly with stitches + invoke without inventing OO classes.
- No compiler change.
