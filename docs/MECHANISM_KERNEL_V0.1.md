# Mechanism Kernel v0.1

**Status: grounding. Keywords are provisional.**

Language X is easy to experience as a pile of esoteric names. This document
strips that away. **The product is a small machine that works.** Spellings
(`ensure`, `guarantee`, `onExecute`, …) can be renamed or synonymized later;
that is decorative. What must stay stable is the mechanism stack below.

If a future rename breaks a mechanism, the rename is wrong. If it only changes
surface text, it is fine.

## What “works” means today

There is a closed path that is real:

1. Write a **system** with typed **entities**, **invariants**, a **relational
   store**, an **event queue**, and one or more **contracts**.
2. Each contract is a **finite straight-line transition** (look up → guard →
   mutate → save → optionally emit).
3. The compiler **proves** invariants and numeric safety (Z3, fail closed) and
   **gates** transaction/idempotency **capabilities**.
4. Emitters produce **Postgres DDL + TypeScript router + outbox dispatcher**.
5. Execution tests against real Postgres exercise retries, key conflict, guard
   rollback, contention, and dispatch.

That path is the house. Everything else is scaffolding or paper.

Reference program: `examples/ecommerce/ECommerceStore.lx`.  
Annotated walkthrough: [`ECOMMERCE_MECHANISM_WALKTHROUGH_V0.1.md`](ECOMMERCE_MECHANISM_WALKTHROUGH_V0.1.md).

## Mechanism stack (name-agnostic)

Ordered from the metal up. Current spellings in parentheses are **not** load-bearing.

| # | Mechanism | What it does | Provisional spelling today |
| --- | --- | --- | --- |
| 1 | **Typed durable shape** | Fields have types; money and ints have machine bounds | `entity`, `Int`, `Currency`, … |
| 2 | **State predicates** | Named conditions that must hold after a transition | `invariant` |
| 3 | **Durable places** | Where rows and intents live | `store` / `Relational`, `stream` / `EventQueue` |
| 4 | **Closed transition** | One finite path of reads, guards, mutations, writes | `contract` + `onExecute` |
| 5 | **Abort guard** | Condition fails → whole transition rejects; no divergent continue | `ensure … else reject` |
| 6 | **Bind / mutate / persist / emit** | The six effect forms | `lookup`, `assign`, `construct`, `save`, `emit` |
| 7 | **Proof gate** | Solver discharges invariants + arithmetic side conditions | (no keyword — ambient) |
| 8 | **Txn capability** | Mutations + outbox intent in one DB transaction | `guarantee: Atomic` |
| 9 | **Idempotency capability** | One logical effect per declared key; replay / conflict | `guarantee: ExactlyOnce` + `idempotency:` |
| 10 | **Emission** | Deterministic artifacts for SQL / TS / dispatcher | (emitters) |

**Proof claims** = rows 1–2, 4–7 (and numeric tower inside 1).  
**Execution capabilities** = rows 8–9.  
See `docs/CLAIM_CATEGORIES_V0.1.md`.

## What is *not* the kernel

Treat as optional, parked, or paper until the kernel is boringly solid:

| Item | Why it’s out of the kernel |
| --- | --- |
| `view` / `surface` | Syntax exists; **quarantined** — structural binding only, not on the proved txn path |
| `@unsafe` / `@override` / `@target` | Tooling marks; not the core story |
| Unsupported store kinds (`Document`, …) | **Banned (P0):** resolution `LXR003`; not decorative |
| `invoke`, orchestrator, `open`, stitches | Design ladder — stitch typed in [`STITCH_V0.1.md`](STITCH_V0.1.md); not in grammar |
| Finite callee sets / meta-pointers | Design riff — [`META_POINTER_V0.1.md`](META_POINTER_V0.1.md); compose with stitch + invoke |
| Envelope candidates (branching, null, folds, …) | Measured demand, not admitted |
| NL → LX, synonym tables, pretty keywords | Decorative / front-end |

## Synonyms and renaming (deliberately later)

When we want friendlier or domain-specific words:

- Build a **lexicon map**: external phrase → kernel mechanism id (table above).
- Keep compile/proof/emit keyed by **mechanism id**, not by surface lexeme.
- Do not invent new mechanisms to justify a nicer word.

Example (illustrative only):

```text
"must" / "require" / "ensure"  →  mechanism 5 (abort guard)
"transaction" / "Atomic"       →  mechanism 8 (txn capability)
"once" / "ExactlyOnce"         →  mechanism 9 (idempotency capability)
```

Until that map exists, **one spelling per mechanism** in the grammar is enough.

## Grounding tests (what “works” must keep green)

These are the non-negotiable signals the kernel is alive:

- `examples/ecommerce/ECommerceStore.lx` compiles without halt on the CLI path
- Z3 obligations for that program are `unsat`
- Golden SQL/TS emissions match (or are intentionally refreshed)
- Postgres integration tests for retries, conflict, rollback, contention, money exactness, dispatch

If those fail, stop designing vocabulary and fix the machine.

## Next grounding moves (pick one)

1. **Walk the ecommerce program mechanism-by-mechanism** (annotated cheatsheet).
2. **Mechanism ids in the IR/report** so renames become cheap later.
3. ~~**Cut or quarantine non-kernel syntax**~~ — `view`/`surface` quarantined in
   docs (structural only). Unsupported stores **banned (P0)**.
4. **Resume the design ladder** only after the closed path feels obvious.

The north star for this phase: **a system that works**, then words.
