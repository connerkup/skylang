# Vocabulary envelope harness

Measurement and bookkeeping only. Introduces no syntax and changes no compiler
behaviour.

```bash
python3 tooling/envelope/run.py     # writes envelope/report.json
```

Exits non-zero if any Python statement or expression kind is left unassigned.

## What it does

Cross-references the construct taxonomy in `taxonomy.py` against three sources:

- **Python's ASDL**, read live from the running interpreter's `ast` module rather
  than transcribed, so the checklist cannot drift from the language it claims to
  cover. Every one of the 57 concrete statement and expression node kinds must map
  to exactly one construct class.
- **TypeScript's `SyntaxKind`**, read from the compiler API vendored in
  `tooling/tscheck/node_modules`, so no mapping can name a kind that does not
  exist.
- **Recon frequency**, joined from `recon/report.json`, plus the per-candidate
  blocking sets from `~/.cache/lx-recon/candidates.jsonl` when that cache is
  present. The per-candidate records are what the liftability ceiling is computed
  from; the aggregate frequencies cannot be added together, because the blocking
  classes overlap and a candidate would be counted once per blocker.

The recon's classes are coarser than the taxonomy's, so `refine_blocking` resolves
them per candidate before anything is costed. Today that means splitting the single
`iteration` label into `bounded_fold` and `unbounded_iteration` according to
whether the candidate's own shape contains a `while`. The doctrine treats those two
as opposites, and the merged label priced every fold as though it were unbounded —
which made the totality stance look 25 points more expensive than it is. Refined
classes take their frequency from the per-candidate records, since the aggregate
table has no entry for a class the recon never emitted.

## Why the taxonomy is anchored this way

The recon sprint's construct categories were invented, which meant it could report
what it found but never what it had missed. Anchoring to a closed, normative
enumeration makes exhaustiveness a checkable property instead of a claim.

The three axes are ordered: decidability first (a construct that leaves a
decidable fragment is inadmissible however common it is), then proof transfer,
then frequency as a tiebreaker within the region the first two permit. Reporting
frequency alone would have recommended `async_concurrency`, which needs a
concurrent semantics Language X's proof model does not have.

No decidability class says a construct has no logical model. Modelability is a
property of a construct paired with a model class, so the expensive classes name
the model that would be needed — `requires_interleaving`, `requires_external_spec`
— or admit that the exclusion is policy rather than capability
(`deliberately_unmodeled`). An earlier revision had a single `unmodelable` bucket,
and it hid four different situations behind one word that closed enquiry.

See `docs/VOCABULARY_ENVELOPE_V0.1.md` for the findings and
`docs/DOCTRINE_V0.1.md` for the guarantees that constrain admission.

## Files

```text
taxonomy.py   Construct classes with decidability class, per-target transfer, node mappings
run.py        Driver: enumerates sources, checks coverage, writes envelope/report.json
```
