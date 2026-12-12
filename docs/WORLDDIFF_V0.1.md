# Language X WorldDiff — v0.1

**Status:** draft / normative for the `language_x.worlddiff.v0.1` artifact  
**Depends on:** [`LOGICAL_WORLDS_AND_DOF_V0.1.md`](LOGICAL_WORLDS_AND_DOF_V0.1.md),
[`PARSER_AND_BLOCK_SEMANTICS_V0.1.md`](PARSER_AND_BLOCK_SEMANTICS_V0.1.md)

WorldDiff is Language X's foundational analogue of `git diff` and three-way
merge. It compares and composes **admissible observable worlds** under an
observation profile — never text.

## 1. Non-claims

These are normative exclusions, not implementation gaps:

- **Textual hunks are not WorldDiff.** Line/byte deltas live in git's domain
  and carry no world semantics.
- **Git conflict is not DoF and not exclusivity.** A textual conflict is at
  most a *candidate heuristic* for prioritising which pairs to adjudicate.
  Clean textual merges can be world-exclusive; dirty merges can be
  world-equivalent.
- **Mechanistic differences outside the profile are unobservable.** Emitted
  formatting, instruction order, and local naming are not part of any verdict
  unless a profile explicitly promotes them.

## 2. Artifact envelope

Every WorldDiff artifact is a JSON document:

```json
{
  "schema": "language_x.worlddiff.v0.1",
  "kind": "pairwise" | "three_way",
  "profile": { … ObservationProfile … },
  …kind-specific payload…
}
```

Serialization is implemented by
[`src/language_x/worlds/diff_ir.py`](../src/language_x/worlds/diff_ir.py).
`to_dict(from_dict(d)) == d` must hold for every valid document.

## 3. Pairwise payload

```json
{
  "kind": "pairwise",
  "results": {
    "<system>/<contract>": {
      "adjudicable": true,
      "relation": "equivalent|narrowed|expanded|overlapping|disjoint",
      "scope": {
        "system": "…", "contract": "…", "domain": "contract",
        "span_old": {…SourceSpan…}, "span_new": {…SourceSpan…}
      },
      "measure_old": {…DoFMeasure…},
      "measure_new": {…DoFMeasure…},
      "witnesses": [{"region": "…", "assignment": {…}, "notes": "…"}],
      "failures": [{"stage": "worlds", "code": "LXW…", "message": "…"}]
    }
  }
}
```

- `relation` follows the five-way algebra of the logical-worlds spec, computed
  on the **shared observation projection** (see §4.1).
- `signature_delta` reports how the two signatures differ:
  `{added, removed, reject_added, reject_removed, shared_axes, projected}`.
- Witness regions are `intersection`, `old_only`, `new_only`, or `signature`.
- Witness assignments are reported in **source binding vocabulary** of the
  side that produced them; canonical solver names never leak.
- A non-adjudicable result has `relation: null` and at least one failure.

### 3.1 Signature refinement by projection

Real revisions add entity fields and reject codes constantly. Treating any
signature change as `disjoint` is technically defensible but nearly
information-free, so v0.1 classifies **refinement by projection**:

1. The relation is computed on the axes both sides observe
   (`shared_axes`).
2. Axes present on only one side are reported in `signature_delta`, never
   folded into the relation.
3. Reject-code changes are signature deltas, not accept-path changes. Renaming
   a reject code leaves the accept-path world set untouched, so classification
   stays `equivalent` while `reject_added` / `reject_removed` carry the
   client-visible change for **policy** to judge. Classification stays
   policy-neutral.

Consequences worth internalising:

| Change | Relation | Delta |
|---|---|---|
| Add unrelated entity field | `equivalent` | `added: [post:Item#0.label]` |
| Add a validation guard | `narrowed` | `reject_added: [TOO_BIG]` |
| Rename a reject code | `equivalent` | `reject_added` + `reject_removed` |
| Flip mutation direction | `disjoint` | empty |

A relation is **never** claimed over an empty projection: if both sides observe
something but share no axis, the result is `LXW007` non-adjudicable rather than
a vacuous `equivalent`.

### 3.2 Input vocabulary must align (fail closed)

Observations can be projected; **free variables cannot**. Parameters are the
quantification domain of the world set, so if the request surface differs
(renamed, added, removed, or retyped parameter) the two worlds range over
different domains. Reporting a relation there would be an artifact of
independently-named variables rather than a claim about behaviour — for example
a bare parameter rename otherwise yields a spurious `overlapping`. Such a
comparison fails closed with `LXW006`.

## 4. Three-way payload

```json
{
  "kind": "three_way",
  "verdict": "clean" | "exclusive" | "non_adjudicable",
  "scope": { "system": "…", "contract": "…", "domain": "contract" },
  "digests": { "base": "sha256:…", "ours": "sha256:…", "theirs": "sha256:…" },
  "relation_ours": "…relation of ours vs base…",
  "relation_theirs": "…relation of theirs vs base…",
  "reject_union": ["…composed reject-code vocabulary…"],
  "witnesses": […],
  "failures": […]
}
```

Verdict semantics:

| Verdict | Meaning |
|---|---|
| `clean` | The conjunction of ours' and theirs' constraints admits a joint observable world consistent with both deltas |
| `exclusive` | Ours and theirs are mutually exclusive under the profile: joint constraints are unsatisfiable or their observation signatures cannot compose — even when text would merge cleanly |
| `non_adjudicable` | A side failed to encode, a contract is missing, the profile requests non-executable domains, or the solver returned `unknown` |

Composition rules (v0.1, contract domain):

1. Observation axes compose by **projection**, exactly as in §3.1: each side
   may refine the base with its own axes, and composition is judged on what
   both sides observe. Parallel refinement (ours adds one field, theirs adds
   another) therefore merges `clean` instead of colliding on shape. The
   resulting `signature_delta` reports ours-vs-theirs axis differences.
2. Reject-code vocabularies compose by **union** (`reject_union`); a
   reject-code addition is never exclusivity.
3. Input vocabularies must align (§3.2). Unalignable request surfaces are
   `non_adjudicable` with `LXW006`, and no shared axes at all is `LXW007`.
4. The joint world set is
   `ours_premises ∧ theirs_premises ∧ same_observations_on_shared_axes`.
   `sat` → clean (with an intersection witness); `unsat` → exclusive;
   `unknown` → non-adjudicable.

Exclusivity is therefore reserved for genuine semantic contradiction — two
sides that admit no common observable world — rather than shape mismatch.

## 5. Canonical binding vocabulary

World encodings canonicalise local binding names by introduction order and
entity (`Item#0`, `Order#1`, …) so that **renaming a local binding is
observationally invisible**: durable state deltas are observed per entity and
field, not per source-local name. Contract parameter names remain observable
(they are the request surface). Stream names remain observable (event
identity).

## 6. Failure codes

| Code | Meaning |
|---|---|
| `LXW001` | Scope mismatch: attempted to compare different contracts |
| `LXW002` | Solver returned `unknown` |
| `LXW003` | Contract missing in one side |
| `LXW004` | Construct without executable symbolic semantics |
| `LXW005` | Profile requests a domain the kernel cannot execute yet |
| `LXW006` | Input vocabulary cannot be aligned; worlds range over different domains |
| `LXW007` | No shared observation axes; the projection is empty |

## 7. Deferred (explicitly out of scope for v0.1)

- Unsupervised GitHub / OSS pair harvesting and the code-first Level-2 test
  oracle. That work starts only after this IR and the synthetic corpus in
  `tests/corpus/` are green.
- View, infrastructure, surface, and emission observation domains (seams).
- Block-granular diff below contract scope.
