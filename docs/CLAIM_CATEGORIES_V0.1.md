# Claim Categories v0.1

**Status: normative for how Language X may advertise claims.**

North star ([`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md)):

> A claim is illegal unless its bound is declared.

Different claims are enforced by different machinery. Mixing them under one word
—"guarantee"—is how decorative stilts appear. This document splits the
categories. Machine-readable copy lives in compile reports under
`guarantees.claim_categories` and in
[`src/language_x/semantics/capabilities.py`](../src/language_x/semantics/capabilities.py).

## Categories

### 1. Proof claims

**Enforcement:** Z3 discharge (fail-closed on `sat` / `unknown` / `timeout`) or
grammar construction.

| Claim | Bound | Where enforced |
| --- | --- | --- |
| Entity `invariant`s hold after the transition | Named predicates on fields | `verify/smt.py` |
| Arithmetic stays in type bounds; guarded division | Numeric tower | `semantics/numeric.py` + SMT side conditions |
| Totality of a closed contract body | No loop forms in grammar (today) | Grammar + lowering |
| Proof transfer to emission targets | Mechanistic Int/Currency | Doctrine + emitters |

These are **not** written as `guarantee: …` on a contract. They are ambient for
every closed-core compile that passes the proof gate.

### 2. Execution capabilities (`guarantee:` keyword)

**Enforcement:** capability gates + emission shape + execution tests against a
real target (Postgres / TypeScript). **Not** Z3 theorems.

| Name | Bound | Status |
| --- | --- | --- |
| `Atomic` | Relational store; one txn for mutations + outbox intent | **supported** (execution) — emission + Postgres tests. **Non-claims:** no Z3 theorem about row locks, interleaving, or serializability beyond that single transaction. Product stance for v0.1: execution-only, not an unfinished proof gap. |
| `ExactlyOnce` | UUID `idempotency:` parameter | **supported** — claim/replay + conflict tests |

Admissible `guarantee:` names today: **only these two**.

Fabric functions are pure by default. Pure fabric calls still run inside
the `Atomic` transaction and are bounded by the fabric's `timeout_ms`.
Declare functions that perform network effects with `effect fn`. Loom
rejects calls to those functions inside contracts (`LXF003`).

### 3. Runtime notes (not `guarantee:` names)

Facts about emitted infrastructure that craftsmen must know, but that must not
be spelled as contract guarantees:

- Outbox **broker delivery is at-least-once**; consumers dedupe by `eventId`.
- Workflow **fabric delivery is at-least-once** with a stable key `<runId>:<stepName>` for every attempt. A call may execute more than once. Fabric implementations use the key to dedupe the effect and return the original result if the workflow crashed before saving it.
  - Python fabric functions read `os.environ.get("SKYLANG_IDEMPOTENCY_KEY")` during the call.
  - TypeScript programs implementing the `native` fabric protocol read `idempotency_key` from the JSON request on stdin.
  - Rust functions using the generated bridge read `crate::skylang_idempotency_key()`. Rust programs implementing their own bridge read `idempotency_key` from the JSON request on stdin.

### 4. Infrastructure kinds

`store: Relational`, `stream: EventQueue`, emitters — lowerable resources that
*enable* execution capabilities. Document / KeyValue / Graph are **banned**
(P0): declaring them is a resolution error (`LXR003`); `Document<…>` is not in
the grammar. Reintroduce only with a real Atomic emission path.

### 5. Opaque data sorts (not proof claims)

`String`, `Email`, and similar text sorts are **opaque** in the Z3 model
(`symbolic.py`). The compiler does not discharge content theorems about their
payloads. `Email` may receive format checks at the TypeScript edge only. Do not
advertise string/content proofs as Language X guarantees.

## Rules

1. A compile report must separate `proof` from `execution` (see
   `GuaranteeReport.as_dict().claim_categories`).
2. Docs and SPEC must not call Atomic/ExactlyOnce "proved" in the Z3 sense.
3. New `guarantee:` names require an `execution` capability entry with a real
   bound and a test; `accepted_name_only` is forbidden.
4. Proof-only improvements (new side conditions, invariants) do not need a
   `guarantee:` keyword.

## Relationship to doctrine

[`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md) states **totality** and **proof transfer** —
both are category-1 (proof) commitments about the language. Atomic and
ExactlyOnce are category-2 product capabilities for the Postgres/TS MVP path.
Both layers matter; they are not interchangeable.
