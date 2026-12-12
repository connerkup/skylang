# Invoke — v0.1

**Status: design spec. Nothing in this document is enforced.**

**Baby step 1** under the guarantee-boundary ladder
([`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md)).

Depends on: [`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md),
[`WORLDDIFF_V0.1.md`](WORLDDIFF_V0.1.md).

Consumers (later steps, not this one):
[`VARIANT_BOUNDED_WHILE_V0.1.md`](VARIANT_BOUNDED_WHILE_V0.1.md),
[`STITCH_V0.1.md`](STITCH_V0.1.md),
[`META_POINTER_V0.1.md`](META_POINTER_V0.1.md), system-level `open`.

## Sieve test

North star: *a claim is illegal unless its bound is declared.*

`invoke` exists so a non-contract host can cause durable effects **only** by
crossing into a contract whose bounds and proofs already exist. It must not
become a second, quieter way to mutate the store.

| Claim someone might want | Bound that must exist | `invoke` allowed? |
| --- | --- | --- |
| "this call preserves entity invariants" | callee contract + its discharged proofs | yes — reuses callee |
| "this call is Atomic / ExactlyOnce" | callee's declared guarantees | yes — per invocation |
| "I mutated stock in the host" | (none — host has no field assigns) | **no** — not an invoke |
| "the sequence of calls terminates" | a variant / budget (later step) | not this document's job |
| "only these events cause calls" | a named stitch ([`STITCH_V0.1.md`](STITCH_V0.1.md)) | not this document's job |

If a proposed rule would let a host advertise callee-level guarantees without an
actual callee declaration, it fails the sieve.

## 1. What `invoke` is

A statement that runs one named **contract** in the same system with named
arguments.

It is a **crossing**, not a macro. The callee is not inlined into the caller's
proof. The unit of effect is the callee's transition: its ensures, rejects,
mutations, emits, and observation axes.

Illustrative spelling (non-normative):

```text
invoke ProcessNext(requestId: requestId, itemId: headId)
```

## 2. What this step deliberately excludes

Baby step: define the crossing only.

Out of scope here (later ladder rungs):

- `orchestrator` / `onRun` grammar
- `while` / `decreases`
- `open` / stitches
- contract-calls-contract (nested invoke inside `onExecute`)
- orchestrator-calls-orchestrator
- recursion of any kind

This document may *name* the future host ("orchestrator body") so rules are
checkable, without specifying that host's full grammar.

## 3. Where `invoke` may appear (v0.1)

**Decided for the ladder:** only in hosts that are not contracts — initially the
orchestrator body once that host exists
([`VARIANT_BOUNDED_WHILE_V0.1.md`](VARIANT_BOUNDED_WHILE_V0.1.md) §3).

**Forbidden in v0.1:**

- inside `contract` … `onExecute` (would reopen nested-transaction design)
- at system top level outside a host body
- inside entity / view / surface blocks

Until an orchestrator (or later `open`) host exists in the grammar, `invoke`
cannot parse anywhere. Specifying it first still matters: the static and semantic
rules below are what those hosts will be checked against.

## 4. Static checks (fail closed)

1. **Callee exists** — name refers to a `contract` in the same `system`.
2. **Arity and names** — every callee parameter is supplied exactly once by name;
   no extras.
3. **Types** — each argument expression is compatible with the parameter type
   under the existing numeric-tower / type rules
   (`src/language_x/ir/transition.py` and
   `src/language_x/semantics/numeric.py` once wired).
4. **No cycles** — the callee must not invoke anything in v0.1 (contracts still
   have no invoke). Host→contract is one-way.
5. **No store verbs in the same breath** — this is a host rule, restated here so
   invoke cannot be paired with a loophole: the host body that contains invoke
   must not perform `assign` / `construct` / `save` / `emit` / `lookup` that
   mutates durable state. Host-local `Int` bookkeeping and `ensure` are the
   variant-while doc's concern; invoke itself never mutates.

Error posture: refuse compilation with a message that names the missing or
illegal piece (unknown contract, bad argument type, invoke inside `onExecute`).

## 5. Dynamic / transactional meaning

Each successful execution of `invoke C(...)` is one entry into `C` as if `C`
were called from the outside world:

- new transition boundary for `C`
- `C`'s Atomic applies to that transition alone
- `C`'s ExactlyOnce applies under `C`'s idempotency declaration alone
- `C`'s reject aborts **that** invocation; whether the host continues is a host
  policy (orchestrator doc — default abort recommended there)

The host does **not** automatically gain ExactlyOnce over a *sequence* of
invokes. That claim would need its own declaration (host idempotency +
per-iteration key story in the variant-while spec). Undeclared sequence
ExactlyOnce fails the sieve.

## 6. Proof obligations

`invoke` adds no new theory.

- Discharge obligations for `C` exactly as when compiling `C` standalone
  (invariants, arithmetic side conditions, guards).
- At the call site, prove argument expressions meet `C`'s parameter types and
  any numeric bounds those types imply.
- Do **not** ask the host author for a loop invariant or a callee invariant
  restatement — preservation is generic over crossings once hosts exist.

Solver results remain fail-closed: `sat` / `unknown` / `timeout` refuse the
build.

## 7. WorldDiff / observations

An `invoke C` site contributes **projection through `C`**:

- observable: that `C` is a possible effect of the host; reject codes that can
  escape; argument equalities/premises implied by the call site
- not observable: host-local names used only to build arguments; mechanistic
  call instruction shape

Full host-level WorldDiff keys (`system/orchestrator`, later `system/open`)
arrive with those hosts. This step only fixes what a single crossing means for
observation: **the callee's axes under the call-site premises.**

## 8. Emission sketch (non-normative, not a claim)

Emit as a call into the already-emitted router/executor for contract `C`,
including that contract's idempotency headers and transaction boundary.

No SQL loop. No merging host and callee into one transaction in v0.1.

Proof transfer: the emitted call must not widen `C`'s accepted domain beyond
what was proved (same tower rules as today's contract entry).

## 9. Envelope note

When taxonomy grows, `invoke` is a candidate construct of its own
(`quantifier_free` at the call boundary; cost of the callee stays the callee's).
It must not be filed under `unbounded_iteration` or `external_io`.

`external_io` is a black-box far side. `invoke` is a **specified** closed
contract in the same system. Different envelope rows; do not merge them.

## 10. Acceptance for leaving baby step 1

This step is "done" as a *spec* when:

1. The sieve table in this document is agreed (no silent host mutation path).
2. Nested invoke inside `onExecute` stays explicitly forbidden for v0.1.
3. Later steps (`orchestrator`, [`STITCH_V0.1.md`](STITCH_V0.1.md), `open`)
   reference this document rather than redefining crossing semantics.

This step is **not** done as *implementation* until ladder step 5. No pressure to
implement before steps 2–4 are at least sketched.

## 11. Open questions (only what invoke itself still needs)

1. **Result binding.** Can a host write `result = invoke C(...)` and read
   returned fields, or is invoke statement-only with effects limited to callee
   side effects / rejects? v0.1 lean: **statement-only** (smaller; forces data
   back through the store or explicit out-params later).
2. **Reject surfacing.** Does a callee reject become a host reject with the same
   code, or a distinct host-level failure? Lean: **same code propagates** unless
   the host declares a mapping (mapping is later).
3. **Surface spelling.** `invoke C(...)` vs `C(...)` vs `run C(...)` —
   deferred; semantics above are the admission criteria for any spelling.

## 12. What changed in the project by adding this doc

- The membrane has a named, sieve-tested crossing.
- Variant-bounded while and future `open` no longer need to invent call
  semantics ad hoc.
- No compiler or grammar change yet.
