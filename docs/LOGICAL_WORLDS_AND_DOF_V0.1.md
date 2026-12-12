# Language X Logical Worlds & Degree of Freedom — v0.1

**Status:** draft / normative for the contract-transition kernel  
**Depends on:** [`PARSER_AND_BLOCK_SEMANTICS_V0.1.md`](PARSER_AND_BLOCK_SEMANTICS_V0.1.md)

This document defines admissible worlds, observation profiles, revision
relations, and adjudication failures. It replaces heuristic structural entropy
as the semantic meaning of Degree of Freedom (DoF).

## 1. Worlds

A **specification scope** \(S\) is a parsed, source-located Language X block
(or composition of blocks) together with its resolved symbols.

The **admissible world set** \(W(S)\) is the set of models that satisfy every
constraint declared by \(S\) under the executable semantics of the resolved
Semantic IR.

Whole-system worlds are **compositional**. Domains contribute state variables
and constraints; the composed world is their joint model:

| Domain | State / constraints (current kernel) |
|---|---|
| `contract` | Inputs, pre-state, guards, post-state, durable events, accept/reject |
| `view` | Seam only — interaction observations not yet executable |
| `infrastructure` | Seam only |
| `surface` | Seam only (bind failures are adjudication, not DoF) |
| `emission` | Seam only — Level-2 artifact observations deferred |

## 2. Observations

An **observation profile** \(O\) selects which differences between worlds are
material. Two worlds \(w_1 \sim_O w_2\) when they agree on every observation in
\(O\).

**Declared-plus-baseline policy:**

1. Outcomes and guarantees explicitly declared in Language X are observable.
2. The compiler safety baseline is always observable for contract domains:
   - invariant preservation
   - accept vs reject class (including reject code)
   - durable state delta for mutated/created bindings
   - durable event identity and payload fields
   - declared guarantee scope
3. Target formatting, instruction order, and other mechanistic choices are
   **not** observable unless a profile explicitly promotes them.

Meaningful freedom is the quotient \(W(S)/{\sim_O}\), not a count of omitted
syntax.

## 3. Degree of Freedom

DoF is a **structured measure** over \(W(S)/{\sim_O}\):

- `status`: `finite` | `unbounded` | `unknown` | `empty`
- `cardinality`: when finite and provable
- `dimensions`: named observational axes
- witnesses: concrete models when useful

A large quotient is **valid freedom**. It does not by itself halt emission.
Emitters may choose any deterministic realization that preserves observations.

The legacy structural-hint report (`unassigned_layout`, missing labels, …)
remains available for IDE guidance. It is **not** semantic DoF and does not
gate emission.

## 4. Revision relations

Given scopes \(S_{\mathrm{old}}\) and \(S_{\mathrm{new}}\) under the same
profile \(O\), let \(A = W(S_{\mathrm{old}})/{\sim_O}\) and
\(B = W(S_{\mathrm{new}})/{\sim_O}\). The compiler classifies:

| Relation | Meaning |
|---|---|
| `equivalent` | \(A = B\) |
| `narrowed` | \(B \subset A\) (proper) |
| `expanded` | \(A \subset B\) (proper) |
| `overlapping` | \(A \cap B \neq \emptyset\) and both differences nonempty |
| `disjoint` | \(A \cap B = \emptyset\) |

When the two scopes do not observe the same axes, the relation is computed on
the **shared projection** and the signature difference is reported separately
as a refinement, rather than collapsing to `disjoint`. Input vocabulary is not
projectable — parameters are the quantification domain — so an unalignable
request surface fails closed instead of yielding an artifact relation. See
[`WORLDDIFF_V0.1.md`](WORLDDIFF_V0.1.md) §3.1–3.2.

Policy decides pass/fail for each relation. Classification itself is
policy-neutral and always reports witnesses for nonempty regions when
adjudicable.

The stable artifact for pairwise relations, span-linked witnesses, and
**three-way composition** (base / ours / theirs → `clean` | `exclusive` |
`non_adjudicable`) is `language_x.worlddiff.v0.1`, specified in
[`WORLDDIFF_V0.1.md`](WORLDDIFF_V0.1.md) and implemented by
`language_x.worlds.diff_ir` / `language_x.worlds.merge`. Observation keys are
canonicalised per entity and introduction order, so renaming a local binding
is observationally invisible; parameter names and stream names remain
observable identity.

## 5. Adjudication failures

These are **not** DoF:

| Failure | Meaning |
|---|---|
| Undefined semantics | Construct has no executable meaning in the capability matrix |
| Non-evaluable observation | Profile asks for an observation the kernel cannot project |
| Solver `unknown` | SMT could not decide membership of a region |
| Ambiguous syntax | Rejected by the parser / Earley audit |
| Unresolved symbols | Rejected by Semantic IR resolution |
| Unalignable inputs | Request surfaces differ, so the worlds quantify over different domains |
| Empty projection | The scopes share no observation axis, so no relation is claimable |

Non-adjudicable results must never be treated as proof of compatibility.

## 6. Contract-transition kernel

The executable kernel encodes the accept path of a contract transition as:

- free variables: parameters and pre-state fields
- premises: pre-invariants and ensure-guards
- observations: post-state fields and emit payload fields
- discrete reject-code vocabulary

Set membership checks use satisfiability of \(A \cap B\), \(A \setminus B\),
and \(B \setminus A\).

## 7. Progressive typing (non-normative intent)

Future progressive defaults may *select* a world from \(W(S)\) for novices.
Defaults refine freedom; they do not redefine validity. Experts may leave
larger quotients when the selected emitter can still realize one observational
class deterministically.

## 8. Deferred: unsupervised code-first intake

Using public OSS repositories as an *oracle* for golden/poison WorldDiff pairs
is still deferred. A measurement-only **liftability recon** against real
transaction-scoped mutators has been completed — see
[`RECON_V0.1.md`](RECON_V0.1.md) and `recon/report.json`. That recon ranks
blocking constructs; it does not expand the grammar and does not emit WorldDiff
verdicts on foreign code.

A subsequent **vocabulary envelope** audit adds the two axes that actually bind —
decidability and proof transfer — and demotes recon frequency to a tiebreaker
within the region those two permit. See
[`VOCABULARY_ENVELOPE_V0.1.md`](VOCABULARY_ENVELOPE_V0.1.md) and
`envelope/report.json`, with the guarantees themselves in
[`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md).

Unsupervised WorldDiff intake remains gated on:

1. deliberate vocabulary decisions informed by the envelope, not by frequency
   alone, and
2. a lifter for the subset those decisions unlock.

When intake starts, git-merge conflict status may be used only as a
*prioritisation heuristic* for which revision pairs to adjudicate first. It is
never a DoF measure and never a semantic verdict.
