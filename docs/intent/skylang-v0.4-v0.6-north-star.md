# SkyLang North Star Architecture (`v0.4` -> `v0.6`)

SkyLang is built around three core ideas:
1. **Tiny Trusted Core + Z3 Oracle (Lean-inspired):** Minimal trusted kernel (`loom/verify/symbolic.py`, `loom/verify/smt.py`, `loom/worlds/`, `clay/`) with fail-closed Z3 proofs over bounded machine integers (`Int`, `Quantity`, `Currency`, `Timestamp`, `Ref<Entity>`, `Optional`, `List`, `refine`).
2. **Degrees of Freedom (DoF) & World Collapse:**
   - `DoF = 0` (**Overspecified / Vacuous**): No state or execution satisfies the declared invariants, contract guards, relations, or abstract contract clauses. Rejected fail-closed at compile time (`LXV002` with Z3 `unsat_core`) or resolution (`LXD002` on explicit `dof: 0`).
   - `DoF > 1` (**Underdetermined Specification**): Declared via `dof: open` or `abstract contract` (`requires`/`ensures`), or finite bounded envelopes (`dof: 2`). An open/abstract spec compiles and verifies (`skylang check`), but `skylang build` halts fail-closed (`LXD002`) until collapsed to a concrete realization or declared finite envelope (`dof: 1` / `dof: k`).
   - **Refinement (`system Impl refines Spec`)**: Proven via `verify_refinement` (`skylang check <impl> --refines <spec>`): `impl` must verify cleanly, preserve or narrow the DoF envelope, entail every spec entity invariant and refinement predicate, narrow or preserve every concrete contract (`WorldDiff` `EQUIVALENT` or `NARROWED`), and realize every `abstract contract` `requires`/`ensures` clause (`LXD001` with counterexample on violation).
3. **Progressive Typing & Polyglot Fabrics (`fabric`, `seam`, `stitch`):**
   - Safe, decidable defaults for beginners; explicit `decreases`, `@infinite`/`@unchecked` waivers (`LXV003`), and polyglot `fabric` adapters (`v0.5`) + Python-esque `.lx` surface syntax (`v0.6`).

## Diagnostic Codes (`v0.4`–`v0.6`)

| Code | Stage | Meaning |
|---|---|---|
| `LXV002` | Verify (Z3) | Semantic `DoF = 0`: overspecified/vacuous entity invariants, contract accept path, system relation, or abstract contract (`unsat_core` attached). |
| `LXV003` | Verify (Seam) | Seam Ambiguity Gate: unbounded seam loop lacks `decreases <var>` or explicit `@infinite` / `@unchecked` waiver. |
| `LXD001` | Refinement | Realization failure in `system Impl refines Spec` (`verify_refinement` / `--refines`). |
| `LXD002` | Resolution / Build | `dof: 0` at resolution or uncollapsed `dof: open` / `abstract contract` at `skylang build`. |
| `LXF001` | Fabric (`v0.5`) | Polyglot fabric signature / static AST / type mismatch. |
| `LXS001` | Stitch (`v0.5`) | Non-exhaustive `stitch` / ADT `match` or unknown variant. |
