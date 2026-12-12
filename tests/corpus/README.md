# Synthetic LX corpus

Hand-authored, declarative WorldDiff cases. **No GitHub intake** — unsupervised
OSS harvesting is the next sprint, gated on this corpus being green.

Layout:

- `golden/` — programs that must compile (where claimed) and WorldDiff
  `equivalent` against themselves
- `poison/` — programs the compiler must hard-reject (halted, with the
  expected diagnostic codes)
- `pairs/` — `old.lx` + `new.lx` + the expected pairwise revision relation
  (or expected non-adjudicability)
- `merges/` — `base.lx` + `ours.lx` + `theirs.lx` + the expected three-way
  compose verdict (`clean` | `exclusive` | `non_adjudicable`)

Every case directory contains an `expect.json`:

```json
{
  "schema": "language_x.corpus.v0.1",
  "kind": "golden" | "poison" | "pair" | "merge",
  "profile": "contract_baseline",
  "system": "Probe",
  "contract": "Adjust",
  "expect": { …kind-specific expectations… }
}
```

Expectations by kind:

- golden: `{"compiles": true, "self_relation": "equivalent"}`
- poison: `{"halted": true, "codes": ["LX…"]}`
- pair: `{"adjudicable": true, "relation": "…"}` or
  `{"adjudicable": false, "failure_codes": ["LXW…"]}`
- merge: `{"verdict": "…"}` plus optional `failure_codes`

Pair and merge cases may also assert a `signature_delta` with any of
`added`, `removed`, `reject_added`, `reject_removed`. Cases carry a `note`
explaining *why* the expectation is what it is, which matters most for the
refinement cases: adding an entity field or a reject code is projected onto the
shared axes and reported as a delta, not collapsed into `disjoint`.

The corpus deliberately pins the change shapes real revisions are made of —
added field, added guard, reject rename, parameter rename, mutation flip,
parallel refinement — because an earlier version held the observation signature
fixed across every pair and therefore passed without exercising projection at
all.

The runner is [`tests/test_worlddiff_corpus.py`](../test_worlddiff_corpus.py);
it also asserts that every produced artifact round-trips through the
`language_x.worlddiff.v0.1` schema.
