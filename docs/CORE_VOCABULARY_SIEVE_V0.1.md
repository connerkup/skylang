# Core Vocabulary Sieve Audit — v0.1

**Status: audit. No grammar changes. Nothing new is enforced by this document.**

**Purpose:** make sure the house is not going up on bad stilts. The
guarantee-boundary ladder (`invoke`, stitches, `open`, orchestrators) assumes a
closed core that already obeys the same north star. This document checks that
assumption against what Language X **actually ships today**.

North star ([`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md)):

> **A claim is illegal unless its bound is declared.**

Corollary for an existing language: **a construct may not advertise a guarantee
the toolchain does not enforce** (by proof, by capability gate, or by an explicit
marked demotion). Parsing a keyword into the IR is not enforcement.

Companion matrix (executable statuses):
[`src/language_x/semantics/capabilities.py`](../src/language_x/semantics/capabilities.py).

## How to read the verdicts

| Verdict | Meaning |
| --- | --- |
| **Solid** | Declares a bound; toolchain enforces the matching claim for the MVP path |
| **Partial** | Real bound or real enforcement exists, but the advertised claim is wider than what is proved |
| **Debt** | Advertises or invites a claim without enforcement — fails the sieve |
| **Name-only** | Accepted in source; explicitly not verified (still a stilt if docs imply otherwise) |
| **Organizational** | No proof claim; fine as structure |

Evidence cites compiler behaviour, not aspirations in `SPEC_v0.1.md`.

---

## 1. Top-level declarations

| Bit | Advertised claim | Bound / enforcement | Verdict |
| --- | --- | --- | --- |
| `system` | Composition root | Namespace only | **Organizational** |
| `entity` + fields | Typed durable shape | Types + lowering | **Solid** for MVP types |
| `invariant` | Must hold across transitions | Z3 discharge in `verify/smt.py`; fail-closed | **Solid** |
| `store` `Relational<…>` | Postgres-capable durable store | Capability gate `LXG008`; sql/ts emitters | **Solid** on MVP path |
| `store` Document / KeyValue / Graph | Storage (implied usable) | **Banned (P0):** `LXR003` on declare; `Document<…>` removed from grammar | **Cleared** |
| `stream` `EventQueue<…>` | Durable outbox intent | Capability + emit rules | **Solid** for outbox path |
| `contract` | Closed transactional unit | Body + gates | **Solid** as the closed-core host |
| `view` / `surface` | UI / presentation binding | Structural hints / surface pipeline (`CSS`, **`Html`**, **`Js`** media); **not** invariant proofs | **Parked (quarantined)** — NL→UI must not treat as proved |
| `orchestrator` / `open` / `invoke` | (ladder) | Not in grammar | N/A — design only |

---

## 2. Contract body and metadata

| Bit | Advertised claim | Bound / enforcement | Verdict |
| --- | --- | --- | --- |
| `onExecute { … }` | Finite transition body | Grammar: no loops; straight-line + `ensure` exits | **Solid** under today's global totality |
| `guarantee: Atomic` | One txn; mutations + outbox; no network in txn | Execution capability: Relational-only; emission + Postgres tests; **not** Z3; locks/interleaving out of claim | **Solid** as execution ([`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md)) |
| `guarantee: ExactlyOnce` | One logical effect per UUID key; replay / conflict | Execution capability: requires `idempotency:` UUID; TS claim/replay; tests | **Solid** as execution (not a Z3 theorem) |
| `idempotency: name` | Key that bounds ExactlyOnce | Must be UUID parameter | **Solid** as the bound for ExactlyOnce |
| ~~`guarantee: AtLeastOnce`~~ | Broker delivery intent | **Removed** as a `guarantee:` name — broker at-least-once remains dispatcher prose, not a contract claim | **Cleared** |
| ~~`guarantee: Idempotent`~~ | Idempotency without ExactlyOnce story | **Removed** — real idempotency is `ExactlyOnce` + UUID `idempotency:` | **Cleared** |
| ~~`sla: Latency < Nms`~~ | Latency bound | **Removed** from grammar/AST — was parse-only with no discharge | **Cleared** |
| `@target(TypeScript)` | TS emission | Supported capability | **Solid** for MVP target |
| `@override` | Hand-written replacement | Rejected when Atomic/ExactlyOnce declared (`LXG003`) | **Partial** — correctly refuses strong claims; escape still exists without them |
| `@unsafe` | Soften structural hints / craftsman surfaces | Suppresses selected DoF hints; gates craftsman CSS projection; does **not** waive proof/capability gates | **Solid** — SPEC aligned to code |

---

## 3. The six statements

| Bit | Advertised claim | Bound / enforcement | Verdict |
| --- | --- | --- | --- |
| `lookup` … `else reject` | Bind entity or abort | Key typing; reject path | **Solid** |
| `ensure` … `else reject` | Abort if false; no divergent continue | Lowering + proofs under premises | **Solid** — matches doctrine's degenerate selection |
| `assign` (`=` / `+=` / `-=`) | Field update in memory | Type + numeric side conditions + invariants after | **Solid** on tower path |
| `construct` | New entity value | Field completeness + types | **Solid** |
| `save` | Persist binding | Must be modified binding; store kind gated | **Solid** |
| `emit` | Durable outbox intent | Requires ExactlyOnce + UUID key (`LXG010`); same txn as Atomic path | **Solid** when gates pass |

No statement in this set claims termination of an open loop or an unbounded fold. Good.

---

## 4. Types (numeric tower and friends)

| Bit | Advertised claim | Bound / enforcement | Verdict |
| --- | --- | --- | --- |
| `Int` | int4-bounded arithmetic | `semantics/numeric.py` + Z3 range premises + overflow obligations + SQL `INT` | **Solid** |
| `Quantity` | Exact count / safe-integer domain | Same tower; SQL `NUMERIC(16,0)`; TS string boundary ([`LOOM_QUANTITY_V0.1.md`](LOOM_QUANTITY_V0.1.md)) | **Solid** (v0.1) |
| `Currency` | Exact minor units / `NUMERIC(12,2)` | Same; TS `readMoney`/`writeMoney`; Postgres tests | **Solid** |
| `UUID` | Identity / key space | Treated as string-sort symbols; format checks at TS boundary | **Partial** — fine as opaque id; not a deep UUID theory |
| `Enum(...)` | Finite set of tags | Finite domain in lowering | **Solid** as a declared finite stitch of *values* |
| `String` / `Email` | Textual data | Opaque in Z3 (`symbolic.py`); Email regex at TS edge; **not** proof claims ([`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md) §5) | **Solid** as opaque sorts |
| `Bool` | Boolean conditions | Standard | **Solid** |

---

## 5. Ranked stilts (debts)

### P0 — fails the sieve while still looking like a guarantee

1. ~~**`sla:`**~~ — **Removed.** Latency clause no longer parses; decorative time claims cannot ride in the IR.

2. ~~**`AtLeastOnce` / `Idempotent` as `guarantee:` names**~~ — **Removed.** Only
   `Atomic` and `ExactlyOnce` remain admissible guarantee names. Outbox broker
   delivery is still described as at-least-once in dispatcher docs; that is not a
   contract-level `guarantee:` keyword.

3. ~~**Non-Relational stores in the grammar**~~ — **Banned (policy A):** any
   `Document` / `KeyValue` / `Graph` store declaration fails resolution
   (`LXR003`). `Document<…>` type form removed from Lark. Unused decorative
   decls can no longer compile beside Relational.

### P1 — partial stilts (buildable with eyes open)

P1 truth-alignment (this sprint) cleared or parked items 4–7 below.

4. ~~**Atomic vs proof model**~~ — **Resolved by acceptance:** Atomic is
   permanently **execution-only** for v0.1 (`status=supported`). Locks /
   interleaving are **non-claims**, not an unfinished Z3 gap. See
   [`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md).

5. ~~**`view` / `surface`**~~ — **Parked (quarantined):** real syntax, structural
   binding only (`CSS` + **`Html`** + **`Js`** media adapters in `surfaces/`).
   Stub `data-lx-*` / `console.info` action wiring is **not** a proved txn path.
   Rule: NL→UI work must not treat them as proved. Checkout / txn path works with
   no view.

6. ~~**`@unsafe` naming**~~ — **Aligned:** SPEC/README match code. `@unsafe`
   softens structural DoF hints and craftsman-authority surface projection; it
   does not waive proof or capability gates. Future membrane/`open` regions
   remain a separate design.

7. ~~**Opaque `String` / `Email`**~~ — **Documented:** opaque in Z3; Email edge
   checks only; not proof claims (claim categories §5).

### P2 — hygiene

8. SPEC still describes NL→LX GCD and multi-target emitters beyond the MVP path — aspirational surface area around a smaller solid core.  
9. Terraform emitter `partial` — sketches, not a guarantee.

---

## 6. What *is* solid enough to build on

These stilts hold for the closed-core MVP path (Relational + EventQueue + TS + SQL + Z3 invariants + ExactlyOnce with UUID key):

- `system` / `entity` / `invariant`
- `contract` / `onExecute`
- `ensure` / `lookup` / `assign` / `construct` / `save` / `emit`
- `guarantee: Atomic` + `ExactlyOnce` + `idempotency:` **as gated and tested**
  (Atomic is execution-only; locks/interleaving are out of claim, not Partial debt)
- `Int` / `Currency` numeric tower
- `store: Relational` / `stream: EventQueue`

That is enough foundation to keep specifying **`invoke`** and the ladder **as design**. It is **not** an excuse to ignore P0 before *implementing* seams that advertise new guarantees.

---

## 7. Gate relative to the baby-step ladder

| Ladder step | Blocked on stilts? |
| --- | --- |
| Spec `invoke` / stitch / `open` / orchestrator (docs only) | **No** — design may proceed; stitch locked in [`STITCH_V0.1.md`](STITCH_V0.1.md) |
| **Implement** `invoke` + orchestrator emission claiming Atomic/ExactlyOnce composition | Atomic is execution-only/supported (P1.4 cleared); state that bound in the orchestrator spec; name-only guarantees cleared |
| **Implement** `open` + stitch with trace claims | P0.1 (`sla`) cleared by removal; do not reintroduce undischarged time claims |
| Demote / fix P0 items | Can be a parallel mini-sprint; recommended before more keywords that say "guarantee" |

---

## 8. Relationship to `@unsafe` and the future membrane

The capability matrix and SPEC treat `@unsafe` as *not* a waiver of proof or
capability gates: it only suppresses selected structural DoF hints and permits
craftsman-authority surface projection. The guarantee-boundary stance still
wants marked seams with **weaker claims** for a future membrane — that is
`open` / stitch work, not a stronger reading of today's `@unsafe`.

---

## 9. What this audit does *not* do

- Does not change grammar, examples, or gates by itself  
- Does not retract WorldDiff / envelope / doctrine  
- Does not require rewriting `ensure` or the six statements — they pass  
- Does not decide which P0 fix option to take — that needs an explicit sign-off  

---

## 10. Recommended next actions (when you want them)

1. ~~**Sign off P0 policy for `sla`**~~ — done: removed.  
2. ~~**Fail closed on name-only `guarantee:` names**~~ — done: only `Atomic` / `ExactlyOnce`.  
3. ~~**P1 truth-alignment**~~ — done: Atomic execution-only/supported; `@unsafe`
   SPEC↔code; `view`/`surface` quarantined; String/Email opaque note.  
4. ~~**P0 unsupported stores**~~ — done: ban entirely (`LXR003`; no
   `Document<…>` in grammar).  
5. Continue baby step 2 — **done as spec:**
   [`STITCH_V0.1.md`](STITCH_V0.1.md) (named stitch, type only).
   Next ladder rung: system-level `open` that *references* a named stitch
   (still spec-only; no decorative claims).

The worry that motivated this document is correct: **decorative guarantees are
worse than missing features.** P0 decorative stores and P1 claim oversells are
cleared or parked; remaining foundation debt is primarily P2 aspirational SPEC
surface (and deliberate non-admissions like `@override` without strong
guarantees).
