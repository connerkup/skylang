# Stitch (Named Ingress Event Set) — v0.1

**Status: design spec. Nothing in this document is enforced.**

**Baby step 2** under the guarantee-boundary ladder
([`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md)).

Depends on: [`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md),
[`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md),
[`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md),
[`INVOKE_V0.1.md`](INVOKE_V0.1.md) (crossing semantics; not required to *use*
a stitch yet).

Consumers (later steps, not this one): system-level `seam` boundaries,
trace / safety claims over declared stitches, WorldDiff membrane keys,
finite callee sets / meta-pointers ([`META_POINTER_V0.1.md`](META_POINTER_V0.1.md)).

## Sieve test

North star: *a claim is illegal unless its bound is declared.*

A **stitch** declaration exists so later boundary regions (**seams**) can say **"only these ingress event kinds may cross this seam"** without inventing an inferred or decorative interface.

| Claim someone might want | Bound that must exist | Stitch alone enough? |
| --- | --- | --- |
| "these are the discrete event kinds" | named stitch declaration | **yes** — this step |
| "payloads stay in type bounds" | field types + numeric tower | yes, via payload fields |
| "seam code only reacts to $\Sigma$" | stitch **referenced** by a `seam` host | **no** — needs step 3+ |
| "no sequence of $\Sigma$ reaches bad state" | stitch + analysis / checks | **no** — later; not promised here |
| "latency under N ms" | (none admissible) | **no** — never via stitch; `sla:` removed |
| "broker delivers exactly once" | (runtime note, not stitch) | **no** |

If a proposed rule would let a program advertise trace/safety properties merely
by naming a stitch, with no `seam` host that *uses* it and no check, it fails the
sieve. **This step admits the type; it does not admit the claim.**

## 1. What a stitch is

A **named, finite set of event constructors** (each matching a specific crossing shape), each with a typed payload of Language X field types (same tower / sorts as entity fields).

It is a **declaration**, not a runtime queue and not a contract. It does not
mutate stores, emit outbox rows, or discharge proofs by existing.

Illustrative spelling:

```text
stitch CheckoutEvents {
  Submit(requestId: UUID, productId: UUID, quantity: Int)
  Cancel(requestId: UUID)
  Restock(productId: UUID, quantity: Int)
}
```

The name of the type is `CheckoutEvents`, and each item inside is a constructor for a `stitch` crossing the membrane.

## 2. Locked decisions (baby step 2)

1. **Where it lives:** a **named system-level declaration** (interface /
   event-union type), not only an inline clause on a `seam`. Locks
   [`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md) open question 4.
2. **Reuse:** multiple `seam` hosts / boundary regions may **reference** the same
   stitch type by name. WorldDiff can key seams by stitch ID later.
3. **No seam execution in this step:** declaring a stitch does not create an open
   seam, weaken totality, or allow unmarked durable effects.
4. **No inference:** the compiler must not invent stitch constructors from
   contracts, views, or handlers. What is not listed is not in $\Sigma$.
5. **Closed core unchanged:** programs that never declare a stitch keep
   today's story (progressive disclosure).

## 3. What this step deliberately excludes

- System-level `seam` hosts that *consume* a stitch (step 3)
- Orchestrator / `invoke` wiring to events (steps 4–6)
- Grammar / parser / IR implementation (step 7)
- Trace model checking or temporal claims as discharged proofs
- Inferred stitches from `view` actions or HTTP routes
- Time / SLA / latency members or annotations
- Broker delivery guarantees as stitch properties
- Divergent branching / optional sorts (envelope candidates — separate track)

## 4. Relationship to existing finite tag sets

Language X already has finite **value** stitches:

| Construct | Role | Same as a stitch? |
| --- | --- | --- |
| `Enum(Pending, Fulfilled, …)` | Finite tags on a field | **No** — data domain, not seam events |
| Reject string codes | Abort labels on a transition | **No** — per-contract exits |
| `guarantee:` names | Execution capability tags | **No** — claim category 2 |

A **stitch** represents the finite set of **inputs/messages crossing at a seam**. We keep these mechanisms distinct to prevent overloading and keep namespaces clean.

## 5. Static shape (when eventually implemented)

Fail closed:

1. **Name unique** within the `system` (same resolution discipline as
   entity / contract).
2. **Constructors unique** within the stitch type.
3. **Payload fields** use admitted types only (`Int`, `Currency`, `UUID`,
   `String`, `Email`, `Bool`, `Enum(…)`, …). No store handles, no entity
   references as live objects — **identifiers and values only** (aligns with
   the answer to guarantee-boundary open question 1).
4. **No empty stitch** — a zero-constructor $\Sigma$ cannot bound a meaningful
   "only these events" claim; refuse or treat as non-referenceable (**refuse**).
5. **No duplicate stitch names** across merged programs without an explicit
   composition story (WorldDiff later; v0.1: unique per system).

## 6. Payloads and cardinality (honest limits)

From the guarantee-boundary stance:

- **Stitch kinds are cheap** — finite discrete $\Sigma$ is the point.
- **Payload spaces are the hard part** — unbounded `String` content is not a
  finite state space; the numeric tower already bounds `Int` / `Currency`.
- This spec **does not** claim that declaring a stitch makes the reachable state
  space enumerable or that trace properties are discharged. It only makes $\Sigma$
  **nameable** so later checks have a bound to cite.

Opaque sorts (`String`, `Email`) remain opaque in Z3
([`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md) §5). Putting them in a
payload does not create string theorems.

## 7. Claims the stitch enables *later* (not now)

Once a `seam` **references** a stitch type (step 3+), admissible *directions* for claims:

| Future claim class | Bound |
| --- | --- |
| Exhaustiveness | every handled stitch is in $\Sigma$; every $\Sigma$ member is handled or explicitly ignored |
| Closed effects | durable mutation only via `invoke` of contracts (step 1), not by seam body verbs |
| Trace / safety sketches | properties quantified over sequences drawn from $\Sigma$ (analysis TBD; not Z3 contract proofs) |

None of these are part of baby step 2's acceptance. Listing them prevents the
stitch from being mistaken for a decorative keyword.

## 8. WorldDiff (forward pointer)

Stitches are **membrane keys**: comparing two systems includes whether
$\Sigma$ grew, shrank, or changed payloads. Exact IR shape is deferred to WorldDiff
evolution when `seam` exists. This step only requires that stitches have
**stable names and constructor signatures** worth diffing.

## 9. Envelope note

A named stitch declaration is organisational / type-level, closer to
`module_structure` than to `async_concurrency` or `external_io`. It must not be
filed as admitting `unbounded_iteration` or as discharging temporal logic.

Consuming a stitch inside an open `seam` is a **different** construct (membrane), to be
classified when step 3 is specified.

## 10. Acceptance for leaving baby step 2

This step is "done" as a *spec* when:

1. Stitch is locked as a **named system-level** declaration (not inline-only).
2. This document forbids claiming trace/safety solely from declaration.
3. `Enum` / reject codes / `guarantee:` names stay distinct mechanisms.
4. Later steps (`seam`, orchestrator) **reference** this document for $\Sigma$ rather
   than redefining it.
5. No grammar change is required for the *spec* to be complete.

This step is **not** done as *implementation* until ladder step 7 (or an
earlier deliberate "types-only parse" experiment). Prefer specifying the `seam`
(step 3) before parsing stitches that nothing can reference.

## 11. Open questions (stitch-specific)

1. **Spelling.** **Locked:** `stitch` for the crossing payload types; `seam` for the open boundary host.
2. **Shared constructors across stitches.** May two different stitch declarations both contain
   `Cancel(requestId: UUID)`, or must constructor names be system-unique?
   **Locked:** Constructor names are scoped to the stitch type (e.g., `CheckoutEvents.Cancel`), permitting modular composition and merging.
3. **Unit events.** Allow `Tick` with empty payload? **Locked: yes** (empty field list), still a constructor.
4. **Relation to `stream` / `EventQueue`.** Outbox streams carry *entity*
   payloads today; stitches name *ingress* events. Keep separate unless a
   later spec unifies them with an explicit map.

## 12. What this document changes in the project

- Baby step 2 has a normative design target: **named stitch declaration as type**.
- Guarantee-boundary open question 4 is **locked** (named declaration).
- No compiler, grammar, or claim-category enforcement change yet.
- Closed-core MVP path remains Relational + contracts; stitches are optional
  vocabulary for the membrane ladder.
