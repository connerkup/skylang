# Guarantee Boundary v0.1

**Status: design stance. Nothing in this document is enforced.**

`docs/DOCTRINE_V0.1.md` describes guarantees the compiler enforces today, and
opens by saying so. This document is the opposite kind of artifact: a recorded
design direction with no implementation behind it. The compiler currently
enforces totality *globally* — there is no seam, no membrane, and no
`while` in any form. Read every claim below as "where this is going," never as
"what it does."

It is written down because the design it records was worked out in conversation
and exists nowhere else, and because the reasoning that produced it corrects a
mistake in the doctrine's framing that is worth preserving.

## North star (the sieve)

> **A claim is illegal unless its bound is declared.**

Every grammar and vocabulary decision under this stance is filtered by that
sentence. Unbounded `Int` needed int4. Folds need an extent. Open regions need a
seam (and, for stronger claims, a stitch or a measure). Features that would
let a craftsman *advertise* a guarantee without writing the matching declaration
fail the sieve — even if they would feel familiar or reduce ceremony.

How other strong languages grew vocabulary: pick a hard sieve, publish rejects,
stage power. Language X's sieve is the sentence above.

## Why this exists

The doctrine states totality as a property of Language X programs. That fits
transaction-scoped work exactly, and excludes most of computing. A game loop, an
HTTP accept loop, a UI event pump, and a simulation step are all driven by
something outside the program's own logic, and none of them terminate on their
own terms.

Reading the doctrine literally, Language X can never express any of them. That
was never the intent. What the doctrine should have scoped was the *guarantee*,
not the *language*.

The distinction matters because a `while` loop is not powerful for repeating.
It is powerful because its stopping condition lives outside the program's closed
specification — in user input, a frame clock, a network, a player's attention.
That is runtime variance entering an otherwise closed logical system, and it is
the actual reason unbounded iteration resists proof. Not the repetition.

## The thesis

**Making the boundaryless have boundaries.**

Every guarantee Language X has earned so far came from the same move, applied at
a different scale:

| Where | The unbounded thing | What was declared | What came back |
| --- | --- | --- | --- |
| Numeric tower | integer range | `Int` is int4 | sound overflow, decidable nonlinear arithmetic |
| Bounded fold | collection extent | maximum cardinality | unrollability, no inductive invariant |
| Membrane | an outside world | stitch, or a variant | safety properties over an unbounded loop |

Unbounded is undecidable. Declare the bound and decidability returns. Three
independent design problems turned out to be one idea, which is a reasonable
sign the language has a spine rather than a pile of rules.

Stated as a product commitment: Language X does not forbid unbounded things. It
makes declaring their bound natural, and pays for the declaration in guarantees.

## Two mechanisms, and they are not interchangeable

The three rows above conflate two genuinely different devices. Keeping them
apart is load-bearing.

**Domain bounds make the state space finite.** `Int` is int4. The stitch has
fifteen symbols. A collection holds at most fifty. A finite space is enumerable,
which is what lets the compiler unroll and discharge everything automatically
with no annotation from the craftsman.

**Progress measures make time finite.** A quantity decreases, the quantity is
well-founded, therefore the loop ends. The count is never stated. It may be three
iterations or three million depending on runtime data, and it terminates either
way.

Progress measures are strictly more general — a static bound is a degenerate
variant whose decreasing quantity is `N - i`. But generality costs something
specific here:

> A variant buys termination. It does not buy correctness.

If a loop accumulates (`total += line.amount`), proving that `total` ends up
right still needs an inductive invariant about the partial accumulator, even
after termination is settled. Totality and automatic provability come apart at
this exact point, and a variant must never be sold as solving both.

## `while` is three constructs wearing one keyword

The doctrine forecloses `while` as a single thing. It is three:

**Variant-bounded.** `while retries < 3`, `while i < n`. A measure provably
descends toward a floor. Termination is mechanically checkable once the developer
names the measure — the weight Dafny's `decreases` clause carries, and far lighter
than a full loop invariant.

**Budget-bounded.** `while elapsed < 16ms`, `while attempts < limit`. The bound is
exogenous but explicitly declared. External, yet known and finite.

**Event-driven.** `while running`, where `running` flips on an arbitrary outside
event. No measure, no budget, no termination on its own terms.

Only the third is genuinely open. The first two are closed-core *candidates* that
need a declaration rather than an escape hatch. Filing all three under "give up"
was the error.

## Interfaces are quantizers

The openness of a seam is epistemic, not ontological. A game loop running
at 60fps for three hours is roughly 650,000 iterations — finite. The bound exists;
it simply is not in the program text.

But finiteness alone buys nothing, because the property that makes proofs work is
*unrollability*, not finiteness. No solver unrolls 650,000 paths, and the real
bound is not 650,000 anyway — it is "until the player stops," which no compiler
can read.

What is actually available is better. Every I/O boundary is a quantizer. The
physical world at a controller is continuous and effectively infinite-dimensional
— hand position, pressure, timing, intent. The controller compresses all of it
into about fifteen discrete buttons and two analogue axes. That compression is not
a limitation the developer suffers. It is a decision the developer *makes*, and the
same is true of a keyboard, an HTTP API, a message schema, or a form.

So:

> The Degree of Freedom at a membrane is not a fact discovered about the outside
> world. It is a design variable set by choosing the interface.

Mechanistic DoF inside a seam stays wild. Specification DoF at the seam
stays small and adjudicable. This is the specification-space / mechanistic-space
distinction landing at the most useful possible place.

## The membrane model

Two modes, freely nestable, with `closed` the default:

- **`closed`** — today's vocabulary. Carries totality, discharged proofs, proof
  transfer, WorldDiff, and DoF.
- **`open`** — marked explicitly. Exogenous loops and runtime variance live here.
  Makes a weaker claim, and never silently inherits the closed badge.

Nesting is unrestricted and expected: a closed session contract containing an
open frame loop containing a closed tick handler containing a bounded fold is an
entirely ordinary shape. The boundary is a mode that alternates, not a one-way
door.

### The layering rule

**Open may call closed. Closed may not call open.**

The frame loop calls the tick handler; the tick handler does not call the frame
loop. If closed code could call seam code it would inherit the unboundedness and
totality would evaporate without any diagnostic — the same failure shape the
numeric tower work removed from the arithmetic model.

This does not stop a closed contract reaching the outside world. That is
`external_io`, which the envelope classifies as `requires_external_spec`: an
uninterpreted function with a declared pre- and postcondition. Calling something
*specified* is fine. Calling something *open* is not. The two are easy to conflate
and must not be.

### The preservation property

This is what makes the boundary a membrane rather than a wall.

> If every contract reachable from a seam preserves invariant `I`, then
> `I` holds throughout that region's entire execution — however long it runs, in
> whatever order events arrive.

The argument is induction over the trace of crossings rather than over program
state, so the compiler makes it once, generically. The craftsman writes no loop
invariant. The loop is never bounded. And the result is a real guarantee about
unbounded code: *the frame loop cannot corrupt inventory, ever, and here is why.*

Conditions it needs, none of them free:

1. The seam's only effect on closed state is through contract calls.
2. Contracts are atomic, which the existing guarantee already provides.
3. `I` is a state predicate, not a temporal one.

Note what it does *not* claim. A seam holding a stale read may compute
nonsense and call the wrong contract. `I` still holds. Preservation protects the
world's consistency, not the seam's judgement.

This is rely-guarantee reasoning, so there is established literature to adapt
rather than a new theory to invent. The property above is stated, not mechanized.

## The guarantee is a dial, not a cliff

What a seam yields scales with what the developer is willing to declare:

| Declared | Recovered |
| --- | --- |
| nothing | invariant preservation across crossings — the floor |
| a finite stitch | safety and trace properties over that stitch |
| a variant or budget | termination, and the region may not need to be open at all |

A novice who declares nothing still cannot corrupt an invariant. An expert who
declares the interface gets temporal reasoning. That is the progressive-typing
stance applied to guarantees instead of types, and it is why the membrane should
be a dial.

The middle row is the one that repays scrutiny. A declared stitch turns an open
region from an arbitrary black box into a system over a known stitch, which
brings questions about *sequences* into range — "can any sequence of inputs reach
this state" — that per-step invariants cannot answer.

Two honest limits on that. A finite stitch does not imply a finite state space:
a score counter that increments has unbounded reachable states under fifteen
buttons. Language X helps here, since the numeric tower bounds every field, so the
space genuinely is finite — but finite at roughly 2^320 is not enumerable, and
this needs symbolic methods rather than exhaustive checking. Tractability is
unproven and should be prototyped before it is promised.

## The construct this points at

The tension between the two mechanisms dissolves in one case worth naming:

**A variant-bounded loop whose body is contract calls.**

- No fabricated cardinality. A decreasing measure is declared, not an invented
  ceiling.
- No inductive invariant. Per-contract preservation already covers every
  iteration.
- Totality intact. The variant establishes it.

This is the membrane's preservation property applied *inside* a loop rather than
at a process edge, and it suggests the cardinality problem below was partly an
artifact of reaching for a domain bound where a progress measure fits better.
Decision: this construct is admitted to the closed-core candidate set under the
body restriction above. It is still not in the grammar; admission here means it
is no longer permanently excluded by doctrine, not that it has been implemented.
See [`VARIANT_BOUNDED_WHILE_V0.1.md`](VARIANT_BOUNDED_WHILE_V0.1.md).

## What scoping does to each guarantee

Only one of the two is affected, which is a good sign for the design:

- **Totality** becomes a property of closed regions rather than of programs. Open
  regions make no termination claim.
- **Proof transfer** is untouched and stays absolute. Nothing is discharged inside
  a seam, and the preservation proofs crossing the membrane are ordinary
  contract proofs that transfer like any other.

## Pure and effect fabric functions

Fabric functions are pure by default. A contract runs pure fabric calls
inside its transaction, bounded by the fabric's `timeout_ms`. Use
`effect fn` to declare functions that perform external effects. Calling
an effect fabric function from a contract halts compilation (`LXF003`).
Seam handlers can call effect fabric functions.

## Declaration ergonomics

Every guarantee here is bought with a declaration, so whether the declarations
feel natural decides whether any of it is real. The two known asks are not
equally comfortable, and they fail differently.

**Maximum cardinality asks for a number the developer does not know.** Is the
ceiling on `order.lines` fifty, or five hundred? It would be invented, grounded in
nothing, and a low guess breaks in production. Expect resistance, and treat any
coverage figure that depends on it as contingent.

**A stitch asks for a set the developer has already enumerated.** It is
sitting in a `switch` over key codes, a table of route registrations, a
message-type union, an event handler map. Declaring it consolidates information
that already exists somewhere the compiler cannot see it. The precedents are
encouraging rather than cautionary: Elm requires every message to be enumerated in
a union type and its users treat that as a feature, as do users of Redux action
types, XState machine definitions, and GraphQL and protobuf schemas.

Where the stitch does get uncomfortable: it is finite in its *discrete*
dimension and not in its *data* dimension. Fifteen buttons is trivial. An endpoint
carrying an arbitrary-length string reintroduces the cardinality problem through
the payload. Analogue sticks and pointer positions need a declared range or
quantization, which starts to feel invented again. Event kinds are cheap; payload
spaces are where the real question lives, and the numeric tower has already
bounded much of that.

## What grammar and stitch must optimize for

Earlier conversation mixed load-bearing product constraints with craft quality and
with taste (including familiarity to other languages and "place the marker
anywhere"). Those are not equal. When specifying surface forms for seams
and stitches, optimize in this order:

1. **Sound claims** — claims never exceed declarations; open durable effects only
   through closed crossings; closed must not depend on open; fail closed.
2. **One obvious, checkable seam** — a reader can see where guarantees start and
   stop; the compiler can name the missing declaration when it refuses.
3. **Reuse** — stitches and contracts compose across systems; WorldDiff can key
   off the seam.
4. **Progressive disclosure** — a novice who never opens a region still gets the
   closed-core story unchanged.
5. **Ergonomics and familiarity** — "feels like visibility modifiers," "zero
   ceremony," "nest anywhere," resemblance to Rust/Elm/Redux — acceptance tests
   *after* 1–4, not drivers.

Implication for the first grammar landing: prefer a named stitch (interface /
event union) and a system-level open/orchestrator seam before freely placeable
`open` blocks. Anti-ceremony reframes as "the stitch should be a type you'd
want for clarity anyway," not "avoid asking so nobody is annoyed."

## Baby steps (ordered)

Each step must pass the sieve and the A→B priority list above. No step may smuggle
in a later step's vocabulary. Spec before grammar; grammar before emission claims.

| Step | Deliverable | Status |
| --- | --- | --- |
| 0 | Sieve + priorities recorded | **done** (this document) |
| 0b | [`CORE_VOCABULARY_SIEVE_V0.1.md`](CORE_VOCABULARY_SIEVE_V0.1.md) — audit existing stilts | **done** (audit) |
| 1 | [`INVOKE_V0.1.md`](INVOKE_V0.1.md) — the closed crossing only | **spec** |
| 2 | [`STITCH_V0.1.md`](STITCH_V0.1.md) — named stitch (type only, no `open` runtime) | **spec** |
| 3 | System-level `open` seam that *references* a named stitch | later |
| 4 | Orchestrator host wiring `invoke` + `decreases` (see [`VARIANT_BOUNDED_WHILE_V0.1.md`](VARIANT_BOUNDED_WHILE_V0.1.md)) | later |
| 5 | First *implementation*: `invoke` in grammar + checks (still no general `while`) | later |
| 6 | Implement orchestrator + variant-bounded while | later |
| 7 | Implement named stitch + system-level `open` | later |

## Related riffs (not ladder steps yet)

- [`META_POINTER_V0.1.md`](META_POINTER_V0.1.md) — finite callee sets and
  meta-pointers (contract tags as values in a small universe), for composing
  stitch + invoke without open OO identity.

## Open questions

Recorded as open, not answered:

1. **State across crossings.** May seam code hold entity references between
   contract calls, or only identifiers? References go stale and would let seam code
   observe a torn world. Identifiers only is the likely answer.
2. **Interleaving seams.** Scoped guarantees do not solve concurrency; they
   stop it being an unmarked lie. Whether `async_concurrency` belongs here rather
   than in the core is undecided.
3. **WorldDiff scope.** Membranes only, most likely, since a membrane is the thing
   worth diffing. Whether anything can be said about open bodies is unresolved.
4. **Where the stitch lives.** **Locked (baby step 2):** named system-level
   interface / event-union declaration — see
   [`STITCH_V0.1.md`](STITCH_V0.1.md). Not inline-only; not inferred.
5. **Variant-bounded `while` in the closed core.** **Decided: yes, under a
   body restriction.** It belongs in the closed core directly rather than behind
   an open mark, but only when every durable effect of the body goes through a
   contract call. Under that restriction, per-contract preservation already
   covers correctness and the variant covers termination, so neither a fabricated
   cardinality nor a craftsman-written inductive invariant is needed. A body that
   mutates state directly is still closed-core-inadmissible: a variant would buy
   termination without buying provability, which is the catch this whole document
   exists to keep visible. Concrete shape, static checks, proof obligations, and
   WorldDiff reading are specified in
   [`VARIANT_BOUNDED_WHILE_V0.1.md`](VARIANT_BOUNDED_WHILE_V0.1.md) (unenforced).
6. **Surface syntax.** Deliberately deferred. Which constructs are admitted is
   decided before how they are spelled.

## What this document does not change

- No compiler behaviour. Totality is still enforced globally and no `while` form
  parses.
- No vocabulary admission. `docs/VOCABULARY_ENVELOPE_V0.1.md` still governs which
  constructs may enter, and nothing here admits one.
- No claim about `unbounded_iteration` being cheaper than the envelope records.
  Its permanence is now understood as permanence *within the closed core*, which
  is narrower than the envelope's earlier wording implied, but the construct is
  still not admissible there.

## Limits

- Entirely unimplemented. There is no membrane in the compiler and no test pins
  anything in this document.
- The preservation property is stated, not mechanized. It needs a proof and an
  enforcement point before it can be relied on.
- Trace properties over a declared stitch are argued to be reachable, not
  demonstrated. Symbolic model checking over a 2^320 state space is plausible and
  unproven.
- Terminology is borrowed from rely-guarantee reasoning by analogy. No claim of
  formal equivalence to any published system is made here.
- The ergonomic claims about declarations are design judgement informed by
  precedent, not user research.
