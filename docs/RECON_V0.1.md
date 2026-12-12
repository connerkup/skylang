# Language X Liftability Recon — v0.1

**Status:** measurement complete / vocabulary decisions deferred  
**Depends on:** [`WORLDDIFF_V0.1.md`](WORLDDIFF_V0.1.md) (WorldDiff kernel is **not** exercised here)  
**Artifacts:** [`recon/report.json`](../recon/report.json), [`tooling/recon/`](../tooling/recon/)

This document reports how far real transaction-scoped mutators sit from the
current six Language X statement forms. It ranks blocking constructs by
**marginal unlock value**. It does **not** propose grammar changes, generate
`.lx`, or run WorldDiff on foreign code.

## 1. Unit of analysis

A **transaction-scoped mutator**: a function containing at least one durable
write inside an explicit transaction boundary (decorator or with/call).

| Language | Boundaries detected |
|---|---|
| Python | `@transaction.atomic`, `with transaction.atomic()`, `*atomic*()` wrappers (e.g. Saleor `traced_atomic_transaction`), `session.begin()` / `engine.begin()` / `db.atomic()` |
| TypeScript | `prisma.$transaction`, `knex.transaction`, TypeORM `dataSource`/`manager.transaction`, `@Transactional()`, `startTransaction` / `beginTransaction` |

Durable writes: allowlisted ORM methods (`save`, `create`, `update`, `delete`,
`bulk_*`, …) and raw DML strings. IndexedDB / browser `db.transaction` is
excluded.

## 2. Method

```text
manifest.jsonl (pinned owner/repo@sha)
  → shallow clone to ~/.cache/lx-recon/clones/   (never vendored)
  → detect_python.py / detect_ts.mjs
  → classify.py  (blocking taxonomy vs six LX statement forms)
  → recon/report.json
```

Candidate records store **shape only** (path, qualname, line, stmt counts,
blocking classes). No third-party source text is committed.

### Sampling

29 permissively licensed repos (BSD/MIT/Apache), stratified across Django,
SQLAlchemy, Prisma, TypeORM, and domains (ecommerce, cms, analytics, api,
admin, scheduling, marketplace, infra, support). Tips were pinned at clone
time; see `tooling/recon/manifest.jsonl`.

This is **not** a random sample of GitHub. Ecommerce/Django dominates
candidate volume (Saleor alone contributes heavily). Mix is published so the
bias is visible.

### Taxonomy

Blocking classes (stable keys): `branching_divergent`, `iteration`,
`set_query`, `aggregate_join`, `external_io`, `exception_control`,
`optional_null`, `time`, `locking`, `async_concurrency`, `raw_sql`,
`bulk_ops`, `string_manip`, `other`.

Classification is heuristic and **conservative**: any `if`/ternary counts as
`branching_divergent` / `mid_body_branch`. Some of those are pure
preconditions that LX `ensure` could express — the guard-shape split reports
this tension explicitly.

## 3. Headline results

From [`recon/report.json`](../recon/report.json) (regenerate with
`python tooling/recon/run.py --skip-clone`):

| Metric | Value |
|---|---|
| Repos scanned | 29 |
| Candidates | 386 |
| Shape-compatible with current LX (distance 0) | 20 (5.2%) |
| Parse failures | 0 (after skipping Jinja cookiecutter templates) |
| Ground-truth precision / recall | 0.96 / 1.00 on 33 hand labels |

**Percent fully shape-compatible is not the headline.** It is near-floor by
design. The decision input is the marginal unlock curve.

### Near-miss distance

| Distance | Count |
|---|---|
| 0 | 20 |
| 1 | 64 |
| 2 | 80 |
| 3 | 65 |
| 4+ | 157 |

Distance-1 candidates (64) are the highest-value vocabulary targets: one
construct class away from shape compatibility.

### Guard-shape split

| Shape | Count |
|---|---|
| `mid_body_branch` | 253 |
| `none` | 108 |
| `precondition` | 25 |

LX's `ensure … else reject(…)` assumption fits a minority of error paths under
this conservative classifier. Many `mid_body_branch` cases are still
top-of-body guards; refining that distinction is future detector work, not a
grammar claim.

### Marginal unlock curve (top singles)

| Construct | Unlocks (distance-1 only) | Share of candidates |
|---|---|---|
| `async_concurrency` | 25 | 6.5% |
| `set_query` | 16 | 4.2% |
| `branching_divergent` | 10 | 2.6% |
| `raw_sql` | 5 | 1.3% |
| `optional_null` | 4 | 1.0% |

### Best pair

| Constructs | Unlocks (exact set) | Share |
|---|---|---|
| `branching_divergent` + `optional_null` | 33 | 8.6% |

That pair outranks every singleton: real mutators that branch *and* null-check
are the densest near-miss cluster.

### Blocking frequency (any distance)

Most common co-occurring blockers: `branching_divergent` (253),
`optional_null` (212), `set_query` (174), `iteration` (143),
`exception_control` (108).

## 4. Detector trustworthiness

Hand-labeled set: 33 cases in `tooling/recon/ground_truth.jsonl`
(24 positives, 9 negatives including one known false positive).

| | Predicted + | Predicted − |
|---|---|---|
| Actual + | TP 24 | FN 0 |
| Actual − | FP 1 | TN 8 |

The labeled FP is Payload's Mongo `connect()` — a connection bootstrap that
mentions `beginTransaction` / `deleteMany` without being a domain mutator.
TS write/txn matching was tightened (IndexedDB excluded; bare `execute`/`set`
gated on ORM receivers) after early false positives.

**Limit on recall:** positives were drawn primarily from detector hits, so
recall here validates label consistency more than population completeness.
Population recall is unknown; under-detection of unusual ORM APIs remains a
risk and is listed below.

## 5. Explicit limits

1. Detectors are AST/shape matchers, not semantic analyzers.
2. Branching is conservatively `mid_body_branch`; precondition share is a lower bound.
3. Sampling is stratified convenience, not random; ecommerce/Django overweight.
4. ORM write allowlists under-count unusual APIs.
5. Test fixtures that wrap `IntegrityError` inside `atomic()` match the unit
   definition and inflate counts; production-only filtering is a future cut.
6. `shape_compatible` ≠ proven liftable — no `.lx` is generated.
7. SQLAlchemy apps that only `session.commit()` without an explicit begin are
   out of scope by design (Redash → 0 candidates).

## 6. What this does *not* decide

Recon ranks. Humans decide. No construct is approved for the grammar by this
document. The next vocabulary conversation should start from:

1. the distance-1 histogram,
2. the `branching_divergent` + `optional_null` pair,
3. the guard-shape split against LX's `ensure` model,

and should still refuse to invent syntax until those choices are made
deliberately.

### Superseded as the basis for vocabulary decisions

Frequency is the weakest of the three axes that govern admission, and this
document reports only that one. Two limits in particular matter:

- The categories here were invented rather than derived, so this document cannot
  report what it missed. It missed `abstraction` entirely, because it treated each
  mutator as a closed unit and never asked what it called.
- The marginal unlock curve ranks `async_concurrency` first, which is misleading:
  it leads partly because it is frequently the *last* remaining blocker, and
  admitting it would mean replacing the single-transition proof model with a
  concurrent one rather than paying a higher price inside the current model.
- Aggregate blocking frequencies in section 5 must not be added together to
  estimate how much code is out of reach. The classes overlap heavily, so a
  candidate blocked by four constructs is counted four times. `envelope/report.json`
  computes the unions from the per-candidate records instead.
- The `iteration` class is too coarse to cost, and its 143 is the most misleading
  number in this document. It merges folds over collections with `while` loops,
  which the doctrine treats as opposites — one preserves totality, the other
  forfeits it. The split is 141 to 2. The envelope refines this label per candidate
  from the recorded shape; do not use the merged figure to price totality.

[`VOCABULARY_ENVELOPE_V0.1.md`](VOCABULARY_ENVELOPE_V0.1.md) supersedes this
document for admission decisions. It adds decidability and proof transfer as
higher-priority axes, and anchors the taxonomy to Python's ASDL so exhaustiveness
is checkable. Encouragingly, all three axes converge on the pair this document
already identified.

## 7. Reproduce

```bash
cd language_x/tooling/recon
python clone.py          # → ~/.cache/lx-recon/clones/
python run.py --skip-clone
# → ../../recon/report.json
```

Requires Node + `tooling/tscheck/node_modules` (TypeScript) for TS detection.
No new Python dependencies.
