# SkyLang WorldDiff Git Merge Driver

`skylang git-merge` packages SkyLang's three-way `WorldDiff` composition and Z3 verification engine as a drop-in Git custom merge driver for `.lx` files.

A standard line-based 3-way merge accepts concurrent edits that touch different lines even when they contradict each other semantically (for example, tightening an invariant in one contract while leaving another contract violating it, or making two branches' constraints mutually exclusive under the same observation profile). `skylang git-merge` catches both textual and semantic conflicts before a merge completes.

## Setup

Install the driver into the current Git repository:

```bash
skylang git-merge --install .
```

This configures:

- `.gitattributes` with `*.lx merge=skylang`
- local `git config merge.skylang.name`
- local `git config merge.skylang.driver "\"<python>\" -m skylang git-merge %O %A %B %L %P"`

To also verify multi-file cross-module merges that touch completely separate `.lx` files (which Git never passes to the per-file merge driver), pass `--hook`:

```bash
skylang git-merge --install . --hook
```

This installs a `pre-merge-commit` hook running `skylang check` on the repository root. Existing hooks not managed by SkyLang are left untouched unless `--force` is passed.

## How It Works

For each merged `.lx` file (`%O` base, `%A` ours, `%B` theirs, `%L` marker size, `%P` path):

1. **Textual 3-way merge** via `git merge-file -p`. If there are line-level conflicts, standard conflict markers are written to `%A` and the driver exits `1`.
2. **Parse check** on the merged output. Syntax failures fail closed with conflict markers and exit `1`.
3. **WorldDiff three-way adjudication** (`merge_program_worlds`) across shared, concurrently added, and deleted-vs-modified contracts. Mutually exclusive verdicts (`exclusive`) write semantic conflict markers wrapping the exact `ours` and `theirs` revisions to `%A`, print the conflict witness summary to `stderr`, and exit `1`.
4. **Full Z3 verification** (`compile_source` for standalone files or `compile_project` with in-memory overlays for multi-file projects). Failed invariants, policies, transitions, or `DoF = 0` conflicts fail closed with counterexamples/`unsat_core` printed to `stderr` and exit `1`.
5. **Clean merge**: writes the merged `.lx` text to `%A` and exits `0`.

## Multi-Contract CLI Merge

`skylang merge base.lx ours.lx theirs.lx` works on both single-contract and multi-contract `.lx` files:

- Single shared contract (or explicit `--contract C`) emits the existing `language_x.worlddiff.v0.1` `kind: "three_way"` artifact.
- Multi-contract systems (without `--contract`) emit `kind: "three_way_program"`, cleanly handling one-sided added/deleted contracts alongside per-contract `WorldDiff` verdicts.

Exit codes: `0` for `clean`, `1` for `exclusive`, `2` for `non_adjudicable`.
