# Variant-Bounded While — v0.1

**Status: design spec. Nothing in this document is enforced.**

Depends on:
[`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md),
[`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md),
[`WORLDDIFF_V0.1.md`](WORLDDIFF_V0.1.md),
[`VOCABULARY_ENVELOPE_V0.1.md`](VOCABULARY_ENVELOPE_V0.1.md).

This document specifies the closed-core candidate locked in the guarantee
boundary: a `while` whose termination is witnessed by a declared progress
measure, and whose every durable effect goes through a contract call.

It does **not** admit general `while`, event-driven loops, or loops that mutate
entity fields directly. Those remain foreclosed in the closed core.

Surface spelling is illustrative. Normative claims are about static checks,
proof obligations, transaction shape, and WorldDiff composition.

## 1. Why this construct exists

A progress measure buys termination. It does not buy automatic correctness of
an accumulator. That catch dissolves when the loop body has no local durable
mutation of its own:

> If every durable effect of the body is a call to a contract that already
> preserves invariant `I`, then `I` is preserved after every iteration, and the
> variant proves the iteration stops.

The craftsman writes neither a loop invariant nor a fabricated cardinality.
Per-contract proofs already in the compiler do the correctness work; the variant
does the termination work.

This is the membrane preservation property from
`GUARANTEE_BOUNDARY_V0.1.md`, applied *inside* a loop rather than at a process
edge.

## 2. Prerequisite the grammar does not have yet

Today's statement set is flat and closed:

```text
lookup | ensure | assign | construct | save | emit
```

There is no form that invokes another contract. Without one, "body is contract
calls" cannot be stated in the language.

This construct therefore depends on admitting a sibling statement specified in
[`INVOKE_V0.1.md`](INVOKE_V0.1.md) (baby step 1 of the guarantee-boundary ladder):

```text
invoke_stmt  —  call a named contract with named arguments
```

`invoke` is not sugar for inlining the callee's body. It is a crossing: the
callee's guarantees, rejects, and observation axes are the unit of effect.

Until `invoke` exists, variant-bounded `while` cannot land. Specifying the loop
without specifying the call would smuggle vocabulary in through a side door.

## 3. Where the loop may appear

**Decided: system-level orchestrator, not inside `onExecute`.**

The loop sequences contracts; each `invoke` keeps its own Atomic / ExactlyOnce
unit. That matches batch drain, budgeted retry, and "run closed jobs until the
measure hits zero" without reopening nested-transaction semantics. Loop-inside-
`onExecute` (same-txn repetition or nested invoke) is a different construct and
stays deferred.

Reasons this was preferred:

1. Existing contracts are the atomic / ExactlyOnce unit. Nesting contract
   invocation *inside* another contract's transaction forces a decision about
   nested transactions that this construct does not need to settle.
2. The shapes this unlocks — batch drain, retry with a decreasing budget, "until
   the work queue is empty" — are orchestration shapes, not single-transition
   shapes.
3. WorldDiff already keys results by `system/contract`. Orchestrators become a
   new adjudicable domain (`system/orchestrator`) whose world is the composition
   of the contracts they invoke.

Illustrative shape (non-normative spelling):

```text
system Warehouse {
  // ... entities, stores, contracts ProcessNext, Shutdown ...

  orchestrator DrainQueue(requestId: UUID, budget: Int) {
    guarantee: Atomic          // each invoke is its own atomic unit; see §6
    idempotency: requestId
    decreases budget
    onRun {
      while budget > 0 {
        invoke ProcessNext(requestId: requestId)
        budget -= 1
      }
    }
  }
}
```

**Deferred (not chosen):** placing the same loop inside `onExecute` with
same-transaction nested invoke. That remains a larger change to Atomic /
ExactlyOnce and is out of scope. The body restriction and variant rules below
are still written so they could transfer later if that construct is ever
specified on its own.

## 4. Normative shape

A variant-bounded while in the closed core has four parts:

| Part | Requirement |
| --- | --- |
| **Header** | A boolean condition over in-scope names |
| **Variant** | A declared progress measure (see §5) |
| **Body** | A sequence of statements obeying the body restriction (§6) |
| **Host** | An orchestrator (v0.1) whose only loop form is this one |

Admitting this does **not** admit:

- `while` without a variant
- `while` whose condition is an opaque host flag (`running`, `connected`)
- `break` / `continue` (extent must come from the variant, not control flow)
- Direct field assignment, `save`, `construct`, or `emit` inside the body
- Recursion (orchestrator or contract calling itself, directly or indirectly)

## 5. The variant

### 5.1 What may be a measure

A variant is an expression of type `Int` that is interpreted as a natural-number
rank. Because `Int` is int4-bounded, the well-founded order is the usual order on
`{0, 1, …, INT_MAX}` with anything negative rejected at the gate (see §7).

Allowed ingredients of a variant expression in v0.1:

- orchestrator parameters of type `Int`
- local `Int` bindings introduced only by `name = <Int expression>` forms that
  are themselves subject to the body restriction (no durable store writes)
- integer literals
- `+`, `-`, and field projections off *immutable snapshots* taken before the
  loop (see §5.3)

Not allowed in v0.1:

- `Currency` measures (scale is not a iteration rank)
- measures that read durable store state that the body may change through an
  invoke (the rank would not be a function of the orchestrator's own locals)
- lexicographic / tuple variants (real, deferred — one `Int` measure first)

### 5.2 What must be proven about the measure

For a loop

```text
decreases V
while C {
  body
}
```

the compiler discharges three obligations, each fail-closed:

1. **Non-negative entry.** On every path that reaches the loop with `C` true,
   `V >= 0` holds.
2. **Strict decrease.** After one execution of `body`, the value of `V` is
   strictly smaller than on entry to that iteration, under the premises in force
   at the start of the body (including `C`).
3. **Exit when exhausted.** `V == 0` implies `!C` — otherwise the loop can
   spin with a zero measure. Equivalent and acceptable: prove that every
   iteration that enters with `C` has `V > 0`, and that decrease is strict into
   the naturals.

Obligation 3 is the one easy to miss. A loop `while true { budget -= 1 }` with
`decreases budget` terminates only if the body cannot run at `budget == 0`.
Either the condition must imply `budget > 0`, or the body must be unreachable
there. Prefer requiring `C => V > 0` as a discharged obligation at loop entry.

### 5.3 Snapshots

If a variant mentions entity state, that state must be bound *before* the loop
into a local that the body cannot reassign, and no invoke in the body may be
aliased as writing that entity in a way the orchestrator claims to observe mid
-loop. v0.1's simpler rule avoids the alias problem entirely:

> Variants may mention only orchestrator parameters and locals. They may not
> mention store-backed fields.

That is stricter than necessary and deliberately so. Extending to store-backed
variants is a later sprint once invoke effect summaries exist.

## 6. Body restriction

### 6.1 Allowed statements inside the loop

| Statement | Allowed? | Notes |
| --- | --- | --- |
| `invoke Contract(...)` | yes | the only durable effect |
| `ensure ... else reject(...)` | yes | abort the orchestrator; does not mutate |
| local `Int` binding / update used only for the variant or conditions | yes | not store-backed |
| `lookup` / `assign` / `construct` / `save` / `emit` | **no** | durable or binding effects outside invoke |
| nested `while` / `for` | **no** in v0.1 | one loop depth first |
| `break` / `continue` | **no** | control-flow extent |

### 6.2 Static check

Let `body` be the statement list of the loop. The check is syntactic and
fail-closed:

1. Every statement is in the allowed set above.
2. Every `invoke` names a contract declared in the same system.
3. Argument expressions type-check against the callee's parameters.
4. No invoked contract appears in a call cycle with the host orchestrator
   (orchestrators do not invoke orchestrators in v0.1; contracts do not invoke
   anything yet).
5. Locals updated in the body are `Int` (or `Bool` derived from them) and are
   not used as invoke arguments unless their values are proven in-range for the
   callee's parameter types — same numeric-tower obligations as today.

A single `assign` to `item.stock` anywhere in the body is a compile error, even
if a variant is present. The error code should say why: *variant-bounded while
forbids direct durable mutation; route the effect through a contract.*

### 6.3 Semantic reading of `invoke`

Each `invoke C(...)` is one closed-core transition of `C`:

- `C`'s `ensure`/`reject` paths are `C`'s paths.
- `C`'s entity invariants are discharged exactly as when `C` is entered from the
  outside.
- `C`'s Atomic / ExactlyOnce apply to that invocation as their own unit.

The orchestrator does **not** inherit ExactlyOnce across the whole loop unless
it declares its own idempotency story covering the sequence (see §8). Atomicity
of the loop as a whole is **not** claimed in v0.1 — only per-invoke atomicity.
That matches batch-drain reality and avoids pretending a multi-transaction loop
is one transaction.

## 7. Proof obligations (summary)

Discharged by the existing solver stack, fail-closed on `sat` / `unknown` /
`timeout`:

| Obligation | Where |
| --- | --- |
| Callee invariant preservation | each `invoke`, identical to compiling that contract alone |
| Numeric side conditions on variant arithmetic | body locals / `budget -= 1` etc. |
| `C => V > 0` at loop head | §5.2 |
| Strict decrease of `V` across body | §5.2 |
| Body restriction | static, before SMT |

No loop invariant is asked of the craftsman. The inductive step is generic:
*assume `I` on entry to the body; each invoke preserves `I`; conclude `I` on
exit from the body.* Instantiated for every declared entity invariant of every
entity any callee mutates.

## 8. Idempotency and retries

An orchestrator may declare `idempotency: requestId`. Meaning in v0.1:

- Replaying the *orchestrator* with the same key does not double-invoke beyond
  what the first run performed. Enforcement mechanism is left to the emission
  sprint (likely an orchestrator execution row plus per-invoke keys derived from
  `(requestId, iteration_index)` or callee-declared keys).
- It does **not** erase the callee's own idempotency. If `ProcessNext` keys on
  `requestId` alone, two iterations would collide — that is a craftsman error
  the compiler should diagnose when the same idempotency value is passed to two
  invokes without a distinguishing component.

Diagnostic to emit when detectable: *invoke passes an idempotency key that does
not vary with the variant; successive iterations are not distinguishable.*

## 9. WorldDiff and DoF

### 9.1 Observation domain

Add an adjudicable domain `orchestrator` alongside `contract`. A pairwise
WorldDiff key becomes `system/orchestrator` for these hosts.

### 9.2 What is observed

An orchestrator's observable world is not "the loop ran N times." It is the
**set of closed-core worlds of the contracts it can invoke**, under the
conditions and argument relationships the orchestrator establishes.

Concretely, for v0.1:

- **Always observable:** which contracts are invoked, reject codes that can
  escape the orchestrator, and the declared variant expression's type.
- **Projected through callees:** each invoke contributes the callee's
  observation axes (post-state fields, emits) under the premises implied by the
  call site (argument equalities, ensures before the call).
- **Not observable:** iteration count as a free number, instruction order inside
  the body, local names used only for the variant.

### 9.3 Relations between revisions

| Change | Expected relation sketch |
| --- | --- |
| Same invokes, stronger ensures before call | narrowed (fewer admitting traces) |
| Same invokes, weaker variant precondition | expanded or overlapping |
| Replace callee `A` with callee `B` of disjoint effects | disjoint or non-adjudicable if axes do not align |
| Rename local used only in the variant | equivalent (local names unobservable) |
| Change `decreases budget` to `decreases retries` with different decrease proof | equivalent *if* the induced callee worlds coincide; otherwise narrowed/expanded by reachable call patterns |

If two orchestrators invoke disjoint contract sets and share no observation axis
after projection, WorldDiff reports non-adjudicable / empty projection — same
failure family as today's `LXW006` input alignment cases, not a fake `disjoint`.

### 9.4 DoF

DoF of an orchestrator is measured at its **call membrane**: the finite set of
invoke sites, their parameter domains (already tower-bounded), and escaping
reject codes. Internal iteration structure is mechanistic and unobservable
unless a profile promotes it.

This matches the guarantee-boundary claim that specification DoF lives at the
seam.

## 10. Emission sketch (non-normative)

Emit as ordinary host code in the target:

- TypeScript / Python: a `while` with the condition and an assertion or checked
  decrement matching the variant obligations already discharged.
- Each `invoke` becomes a call into the already-emitted contract router /
  executor for that contract, including its idempotency header behaviour.
- SQL: no direct encoding of the loop; the loop lives in the application
  emitter, contracts keep emitting their transactional SQL as today.

Proof transfer still applies: the emitted loop must refine the discharged
decrease obligations (no silent wrapping arithmetic, same int4 bounds).

## 11. Envelope classification

When this lands in the taxonomy it is **not** filed under
`unbounded_iteration`. Proposed placement:

| Construct id | Decidability | Notes |
| --- | --- | --- |
| `variant_bounded_while` | `finite_domain` (measure) + reuse of callee proofs | closed-core candidate |
| `invoke` | `quantifier_free` at the call boundary; callee costs are the callee's | prerequisite |

`unbounded_iteration` remains the event-driven / measureless residual, still
inadmissible in the closed core.

A refinement step like the fold/`while` split will be required in
`tooling/envelope` so recon hits tagged `iteration` can be reclassified when
shape data shows a decreasing local versus an opaque flag.

## 12. Worked example

Intent: drain at most `budget` work items, each item handled by an existing
closed contract.

```text
contract ProcessNext(requestId: UUID, itemId: UUID) {
  guarantee: Atomic, ExactlyOnce
  idempotency: requestId
  onExecute {
    item = Db.get(Item, itemId) else reject("MISSING")
    ensure item.pending else reject("NOT_PENDING")
    item.pending = false
    Db.save(item)
    Outbox.emit(Processed(itemId: itemId))
  }
}

orchestrator Drain(requestId: UUID, budget: Int, headId: UUID) {
  decreases budget
  onRun {
    ensure budget >= 0 else reject("BAD_BUDGET")
    while budget > 0 {
      invoke ProcessNext(
        requestId: requestId,   // see §8 — needs per-iteration distinction
        itemId: headId
      )
      budget -= 1
    }
  }
}
```

What the compiler must catch in this sketch: `requestId` reused across
iterations collides with `ProcessNext`'s ExactlyOnce key. Fix shape (illustrative):

```text
invoke ProcessNext(requestId: derive(requestId, budget), itemId: headId)
```

or require the callee to take `(batchId, index)`. The exact derivation helper is
an open syntax question; the *diagnostic* is normative.

## 13. Open questions

1. **Orchestrator vs in-contract loop.** **Decided: orchestrator.**
   In-contract / nested-invoke loops are deferred as a separate design.
2. **Idempotency derivation.** Is a built-in `derive(key, variant)` provided, or
   must the craftsman pass an explicit per-iteration key?
3. **Partial failure mid-loop.** After invoke *k* rejects, does the orchestrator
   abort (recommended default) or continue? Abort preserves a simple WorldDiff
   story; continue needs a declared policy.
4. **Multiple invokes per iteration.** Allowed by §6; ordering and observation
   composition need a deterministic rule (source order).
5. **Budget-bounded time.** `while elapsed < 16ms` is a sibling construct from
   the guarantee boundary and is **not** specified here. It needs a clock read
   (`time`) and a different measure sort.
6. **Recon refinement.** How to detect variant-shaped loops in Python/TS for
   envelope frequency — heuristic only until a lifter exists.

## 14. Admission gate for an implementation sprint

Do not open a grammar PR until all of the following are true:

1. Orchestrator-first is decided (§3); do not open an in-contract loop grammar
   in the same sprint.
2. `invoke` is specified at the same level of detail as §6–§7 (can be the first
   half of the same sprint).
3. Envelope taxonomy gains `variant_bounded_while` and `invoke` without claiming
   recon frequency it cannot measure.
4. Golden / poison corpus cases exist for: missing variant, non-decreasing
   body, direct mutation in body, idempotency collision across iterations,
   WorldDiff rename-of-local-only equivalence.
5. No event-driven `while` grammar form is introduced "for free" alongside this
   one.

## 15. What this document changes right now

- Records the construct shape, checks, and WorldDiff reading decided in design.
- Narrows implementation order: `invoke` before the loop, orchestrator before
  in-contract nesting.
- Does **not** change the compiler, grammar, or envelope admission sets.
- Does **not** weaken `unbounded_iteration`'s closed-core ban.
