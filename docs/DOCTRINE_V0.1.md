# Language X Doctrine v0.1

Two normative **proof** commitments about the language. Both are enforced in the
compiler, not merely described here. A construct that cannot honour them is a
compile error, and the compiler fails closed rather than emitting code it cannot
stand behind.

Contract-level `guarantee: Atomic` / `ExactlyOnce` are a different category —
**execution capabilities** validated by emission and tests, not by Z3. See
[`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md) for the split.

## 1. Totality

**Language X programs terminate by construction.**

Under the structured program theorem (Böhm–Jacopini) a language needs sequence,
selection and iteration to be Turing complete. Language X has sequence and a
*degenerate* selection: `ensure ... else reject(...)` can only abort the
transition, never choose between continuations that both proceed. It has no
iteration at all. A contract body is therefore a straight line of bounded length
whose only branch is an exit.

This is a design commitment rather than an accident of an unfinished grammar.
Totality is what makes the other guarantee affordable: every proof obligation is
discharged over a finite, statically known set of paths, so there is no need for
loop invariants, no fixpoint computation, and no possibility of divergence
inside a transaction boundary.

### What this forecloses

General iteration is permanently inadmissible. `while`, unbounded `for`, and
recursive contract calls would forfeit termination and decidable adjudication in
a single move.

This foreclosure is stated for the language as a whole, which is how the compiler
currently enforces it and is also broader than it should be. `while` is three
constructs sharing a keyword — one bounded by a declared variant, one by a declared
budget, one genuinely driven by an outside event — and only the third resists proof
for the reason given here. A design stance for scoping this guarantee to *regions*
rather than to programs is recorded in
[`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md). Nothing there is
enforced, and nothing in this section has changed.

### What remains open

Bounded iteration over a declared finite collection — a fold or map whose extent
is known from the declaration rather than from control flow — preserves
totality, because the path count stays static. Nothing in this document commits
to adding it, only that it is the sole shape of repetition that could ever be
admitted.

"Known from the declaration" is a load-bearing condition, not a gesture. The
extent must come from a **declared maximum cardinality**, because that bound is
what permits unrolling, and unrolling is what keeps the path count static. A fold
over a collection of runtime-determined size terminates but does not keep the path
count static, so proving anything about its accumulator needs an inductive
invariant — which puts it back under what this section forecloses. This is the
same move as the numeric tower: bounding the domain is what restores decidability.

`Break` and `Continue` are foreclosed for the same reason even inside a fold.
They terminate, but they make the extent depend on control flow, which is the
property this exception is defined against.

### What totality actually costs

Measured against the recon corpus: 2 of 386 transaction-scoped mutators (0.5%)
use `while` anywhere. Everything that is both decidable and total reaches 62.4% of
that corpus, and the step that abandons totality is worth two candidates.

This is worth stating precisely because the number was badly wrong for a while.
The vocabulary taxonomy carried a single `iteration` class blocking 143
candidates, which charged every fold at the price of a `while` loop and made
totality appear to cost 37% of the corpus. Totality is not a coverage tax paid for
elegance; it is the enabling condition for three things Language X depends on. No
loop invariants means the craftsman never writes a proof annotation, which is what
keeps proofs usable by non-specialists. A finite, statically known state space is
what makes Degree of Freedom a measure rather than a metaphor. And world
comparison terminates. Those are bought for half a percent.

### Enforcement

The grammar admits no loop form, and lowering in
`src/language_x/ir/transition.py` rejects any statement it does not recognise
rather than passing it through. `EnsureStatement` lowers to a guard that can only
produce a reject code.

## 2. Proof transfer

**Every discharged proof must hold in every emission target.**

A proof over idealised mathematics is worse than no proof, because it invites
trust the emitted program has not earned. So the proof model is required to be
*mechanistic*: the solver reasons about the arithmetic the target machine
actually performs. Formally, each target's semantics must refine the proof
model's. A construct whose target is more permissive than the model, or narrower
than it, cannot carry a guarantee.

This inverts the usual instinct. Elsewhere in Language X the vocabulary is
deliberately specificational — statements say what must hold, not how to achieve
it. The *types* are the exception: they must be mechanistic, or the proofs say
nothing about the machine.

### What was unsound before this doctrine

Four gaps, each verified rather than assumed:

- `Int` was an unbounded `z3.Int` while the emitted column was Postgres `INT`
  (int4). Z3 discharged `stock >= 0` for `stock = 2147483648`, which Postgres
  rejects with `integer out of range`.
- `Currency` was an exact rational `z3.Real` while the emitted TypeScript
  multiplied JavaScript numbers. In the proof `0.10 * 3 == 0.30` holds; in
  float64 it does not.
- Division was total in Z3, so `x / 0 == 12345` was satisfiable. Postgres raises
  `division_by_zero` and TypeScript yields `Infinity`, so a proof could be
  discharged over a value unreachable at runtime.
- The solver ran without a timeout in a fragment that is undecidable in general,
  so an unbounded hang was reachable.

### The numeric tower

Defined once in `src/language_x/semantics/numeric.py` and shared by the proof
model, the type rules, and every emitter.

- `Int` is int4-bounded: `[-2147483648, 2147483647]`. int4 is the *intersection*
  bound. It is exactly Postgres `INT`, and it sits inside float64's exactly
  representable integer range, so TypeScript loses nothing. int8 would not
  transfer to TypeScript, whose safe integers stop at 2^53.
- `Quantity` is an exact dimensionless count bounded to
  `±(2^53 - 1)` (`Number.MAX_SAFE_INTEGER`). SQL `NUMERIC(16,0)`; TypeScript
  reads/writes decimal strings at the DB boundary (same fail-closed pattern as
  money). Medusa-style `bigNumber` stock counts land here. See
  [`LOOM_QUANTITY_V0.1.md`](LOOM_QUANTITY_V0.1.md).
- `Currency` is an exact count of minor units bounded to `NUMERIC(12,2)`. Money
  never touches binary floating point in any target: the emitted TypeScript
  parses the decimal string Postgres returns using integer arithmetic and fails
  closed if it is handed anything other than a string.
- Bounding the domain also *restores decidability*. Nonlinear multiplication over
  unbounded integers is undecidable; over a finite domain it is decidable. The
  fix for soundness and the fix for decidability turned out to be the same move.

### Dimensional rules

`Int` / `Quantity` are dimensionless counts (`Quantity` is the wider domain) and
`Currency` carries a scale, so money does not mix freely with counts:

- `Currency * Int` / `Currency * Quantity` (and the reverse) yield `Currency`.
- `Currency * Currency` is rejected — it is not money.
- `Currency / anything` is rejected, because dividing money requires a rounding
  mode and Language X has no vocabulary for one.
- `Currency + Int` and cross-scale comparison are rejected, so an integer can
  never be silently read as minor units. Literal `0` is the sole exception,
  being the same value at every scale.
- `Int` / `Quantity` may mix; results widen to `Quantity`.
- `Int / Int` is admitted only where the divisor is provably positive and the
  dividend provably non-negative. That is the region where Z3's flooring
  division, Postgres truncation, and `Math.trunc` all agree; outside it they
  disagree, so it fails closed.

### Obligations

Arithmetic raises its own obligations, separately from entity invariants:

- **Overflow.** Every arithmetic result and every value assigned to a field must
  be proven inside its declared type. This is what caught the reference
  example's latent bug: `item.price * quantity` could exceed `NUMERIC(12,2)`
  with only `quantity > 0` in scope, so the contract now carries a quantity
  ceiling and `Product` carries a price ceiling.
- **Division.** Divisor positive, dividend non-negative, as above.

Range facts on *free* variables are premises rather than obligations: a value
already resident in the store is bounded by its column type, and the emitted DDL
enforces it. Range facts on *derived* values are obligations.

Each obligation is discharged against the premises in force where the expression
appears, in program order, so a later guard cannot retroactively justify
arithmetic that already happened.

### Enforcement

- `src/language_x/semantics/numeric.py` holds the bounds and the dimensional
  algebra, and is the only place they are defined.
- `src/language_x/verify/symbolic.py` emits bounded symbols, converts currency
  literals to minor units, and collects side conditions.
- `src/language_x/verify/smt.py` discharges them with a 10 second solver
  timeout. `unsat` is the only passing result; `sat`, `unknown`, and `timeout`
  all fail the gate.
- `src/language_x/emitters/typescript.py` carries money in minor units and
  converts at the database boundary with integer arithmetic only.
- `src/language_x/emitters/sql.py` needs no bound checks of its own: `INT` and
  `NUMERIC(12,2)` enforce exactly the ranges the proof model assumes, which is
  why those column types were chosen.

## Scope of these guarantees

Both guarantees are claimed for the statement forms Language X has today, not
for every program the target languages can express. `docs/VOCABULARY_ENVELOPE_V0.1.md`
records which constructs are admitted, which are candidates, and what each would
cost against these two guarantees.

### Scope claims, not impossibility claims

A third discipline follows from the first two, and it constrains how exclusions
may be *described* rather than what the compiler does.

Language X's model class is narrow by choice: one sequential transition over
bounded numerics, with no interleaving and no environment. When a construct
cannot be admitted, the reason must name the model that would be needed. It may
not be recorded as having no logical model, because modelability is a property of
a construct paired with a model class and never of a construct alone.

This is not pedantry about wording. An earlier revision of the envelope filed
five constructs under a single `unmodelable` class, and the label was load-bearing
in the wrong direction — it made a scope boundary look like a theorem and stopped
anyone asking further. It was wrong about `time`, which is a symbolic constant
within a transaction and needs no theory the numeric tower lacks; overstated for
`async_concurrency` and `locking`, which need a concurrent semantics that
verification has studied for decades; and miscategorised `raw_sql`, which is
excluded by policy. Only `external_io` involved a real impossibility, and an
epistemic one: nothing can be proved about a black box, though a specification of
the far side dissolves even that into an uninterpreted function with a contract.

The cost of the mislabel was a roadmap that hid its own cheapest available move
and a ceiling figure inflated by a third. Exclusions are therefore stated as
scope, with the required model named, and `tests/test_envelope.py` fails if a
blanket impossibility class reappears.

Level-2 observability — which materially different emitted files count as
equivalent — is a separate question addressed by
`docs/LOGICAL_WORLDS_AND_DOF_V0.1.md` and `docs/WORLDDIFF_V0.1.md`, not here.
