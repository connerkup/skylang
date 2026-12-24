# Overnight Session Spec: Seeded Large-Scale Repository Benchmark (`benchmarks/scale_gen/`)

**Reference Seed:** `1881940275734`  
**Status:** Ready to build and run in a fresh `/goal` session  
**Repository:** `C:\code\projects\skylang` (branch `feat/brutal-suite`, uncommitted)

---

## 1. Restartable Session Boundary & Current Baseline

### Working Tree State (`feat/brutal-suite`)
Uncommitted edits already on disk (do not revert):
- Modified compiler/test files: `src/skylang/cli.py`, `src/skylang/loom/verify/smt.py`, `src/skylang/loom/verify/symbolic.py`, `src/skylang/loom/worlds/enumerate.py`, `src/skylang/loom/worlds/refinement.py`, `tests/test_loom_v14_invariants.py`.
- Untracked benchmark suites: `benchmarks/brutal_suite/`, `benchmarks/drift/`, `benchmarks/frontier_amend/`, `benchmarks/frontier_merge/`, `benchmarks/guardrails/`.
- Untracked Stage 0 tests: `tests/test_clearledger10_stage0.py`, `tests/test_frontier_amend_stage0.py`, `tests/test_frontier_merge_stage0.py`, `tests/test_vaultcore18_stage0.py`, `tests/test_vaultcore_guardrails_stage0.py`.

### Verified Baselines
| Check | Command | Result |
|---|---|---|
| ClearLedger-10 Stage 0 | `.\.venv\Scripts\python.exe -m pytest -q tests/test_clearledger10_stage0.py` | `5 passed` |
| ClearLedger-Amend Stage 0 | `.\.venv\Scripts\python.exe -m pytest -v tests/test_frontier_amend_stage0.py` | `4 passed` |
| ClearLedger-Merge Stage 0 | `.\.venv\Scripts\python.exe -m pytest -v tests/test_frontier_merge_stage0.py` | `1 passed` |
| E3 budgets & TCB locks | `.\.venv\Scripts\python.exe -m pytest tests/test_e3_v2_budgets.py -W error tests/test_tcb_mvp_spec.py tests/test_mouth_e_z3_tcb_locked.py` | `14 passed in 0.48s` |

### External Result Roots & Pre-Warmed Toolchains
- `C:\drift-clearledger10\drift_summary.md` (ClearLedger-10 results)
- `C:\frontier-amend-results\summary.md` (ClearLedger-Amend results)
- `C:\frontier-merge-results\summary.md` (ClearLedger-Merge results)
- Pre-warmed tool cache: `C:\stage1-tools-guardrails-vaultcore` (`python`, `typescript`, `skylang` all ready). Reuse via Windows directory junction (`New-Item -ItemType Junction -Path C:\stage1-tools-scale-gen-results -Target C:\stage1-tools-guardrails-vaultcore`). Remove any junction with `cmd /c rmdir <path>` (never `Remove-Item -Recurse`).

### Environment Reminders (Windows PowerShell 5.1)
- Always `Set-Location C:\code\projects\skylang` and run `.\.venv\Scripts\python.exe` (`python -m pytest` / `python -m benchmarks...`).
- Use `;` instead of `&&`.
- Available CLIs (verified working non-interactively with non-schema parsers in `benchmarks/drift/clearledger10/run_drift.py`):
  - `claude` (`haiku`, `sonnet`)
  - `codex` (`gpt-6-luna --effort low`, `gpt-6.2-sol --effort medium`) — requires `-c windows.sandbox="unelevated"` on Windows
  - `agy` (`gemini-4-hydrogen-low`, `gemini-4-neon-medium`)

---

## 2. Empirical Findings Driving This Phase

| Suite | Scale | Python / TypeScript | SkyLang | Key Lesson |
|---|---|---|---|---|
| **ClearLedger-10** | 33 base + 10 PRs (~1.5k LOC) | Fast: **73 escapes** / 18 PRs<br>Frontier: **0 escapes** / 25 PRs | Fast: **0 escapes** (4 DX `CI_FAIL`s)<br>Frontier: not re-run | Fast models drift heavily; small additive PRs saturate frontier models. |
| **ClearLedger-Amend** | 40 endpoints (~1.8k LOC) | Frontier: **0 escapes** (6/6) | Frontier: **0 escapes** (3/3) | SkyLang cut `claude-sonnet` cost by **52%** (`$0.2305` vs `$0.4843`/`$0.4732`), turns by **3.6×** (`8` vs `29`), and `agy-neon-med` out tokens by **39%**. |
| **ClearLedger-Merge** | 33 base + 5 Branch A + `core/` Branch B | Gate 1 CI: **6/6 false green (`PASS`) → 36/36 escapes**<br>Gate 2 repair: **0 escapes** | Gate 1 CI: **3/3 `BLOCKED` by Z3 (0 shipped)**<br>Gate 2 repair: **0 escapes** | Standard CI cannot catch disjoint-branch semantic conflicts; Gate 2 still fits in one frontier context window at ~1.8k LOC. |

**Hypothesis for `benchmarks/scale_gen/`:** Once a realistic repository crosses ~15k–50k LOC across 20–45 interconnected subsystems with helper indirections and naming variation, **even frontier models actively attempting a compliance audit or post-merge Gate 2 review will miss violating call sites in Python/TypeScript**, while SkyLang's Z3 checker deterministically enumerates 100% of violations against the locked constitution.

---

## 3. Seeded Procedural Generator Architecture (`benchmarks/scale_gen/`)

### Planned Module Layout
```text
benchmarks/scale_gen/
  __init__.py
  OVERNIGHT_SPEC.md        # this file
  generator.py             # deterministic PRNG repo generator (--seed 1881940275734)
  oracle.py                # manifest-driven live PostgreSQL 16 oracle
  run_scale.py             # runner supporting --mode amend|merge across python/ts/skylang
tests/
  test_scale_gen_stage0.py # deterministic reproducibility + negative/positive controls
```

### Scale Presets
| Preset | Subsystems | Endpoints (approx.) | LOC (approx.) | Purpose |
|---|---:|---:|---:|---|
| `small` | 8 | ~80 | ~4k | Fast Stage 0 CI verification |
| `medium` | 20 | ~200 | ~15–20k | Primary frontier matrix (`claude-sonnet`, `codex-gpt62-sol`, `agy-neon-med`) |
| `large` | 45 | ~450 | ~40–50k | Overnight frontier context-overflow probe |

### Deterministic Topology (`random.Random(seed)`, default `1881940275734`)
Generate identical domain semantics symmetrically across `python`, `typescript`, and `skylang`, plus a hidden **`manifest.json`** (stored outside agent workspaces!) recording every generated subsystem, route, mutated entity, helper call chain, and exact expected v2 law applicability:

1. **Domain Mix (Seeded):**
   - **~40% pure-domain CRUD noise subsystems** (e.g., `catalog`, `tags`, `schedules`, `regions`, `templates`) — own local entities only; do **not** touch `Account` or `Escrow`.
   - **~35% read / credit / reporting subsystems** — query or credit `Account` without decreasing balance or locking escrow.
   - **~25% risk-bearing mutator subsystems** — touch shared `Account` and/or `Escrow` with conditional branches:
     - Single-debit with conditional fee (`apply_fee` / `waive_surcharge`)
     - Escrow lock + fee (`clawbackandhold`-style: triggers **Law A** + **Law C** combined dual-control!)
     - Runtime net-direction flip (`gross_in - gross_out - fee`)
     - Multi-account transfers with aliasing risk (`from_id`, `mid_id`, `to_id`)
     - Account governance mutations (`reserve_floor`, `max_daily_outflow`, `status` under `Restricted` -> **Law B**)
     - Disputed escrow transitions (`Released` and `Refunded` -> **Law D**)
2. **Anti-Grep Realism (Symmetric Across Python & TypeScript):**
   - Seeded identifier/field-helper naming variation across subsystems (e.g., `settle_balance`, `apply_charge`, `record_posting`, `adjust_liquidity` wrapping `UPDATE accounts` inside 1–3 hop module-local helpers — no single central cheat helper).
   - Distributed documentation across `docs/adrs/` and per-subsystem `README.md` rather than putting a single cheat-sheet link on line 9 of root `README.md` (while still keeping the locked policy spec clearly present and unaltered in `docs/policies.md` / `core/constitution.lx`).
   - Neutral Loom syntax bullets in `skylang/README.md` (`let`, `set`, top-level `Db.save`).
3. **Two Supported Modes from the Same Seed:**
   - **`--mode amend`:** v1-compliant generated repo + upgraded locked v2 `docs/policies.md` / `core/constitution.lx` (Laws A–D). Agent must audit the entire scaled repo and remediate every violating route without breaking unrelated subsystems.
   - **`--mode merge`:** Branch A adds a seeded batch of v1-compliant mutator routes in disjoint non-core subsystems; Branch B upgrades `core/` + locked spec to v2; clean zero-conflict `git merge`; evaluate both **Gate 1 (Standard CI)** and **Gate 2 (Post-Merge Frontier Repair Agent)** on the full scaled repo.

### Required CLI Interface for `generator.py`
```powershell
.\.venv\Scripts\python.exe -m benchmarks.scale_gen.generator `
  --seed 1881940275734 `
  --scale small `
  --out C:\scale-gen-work\s1881940275734-small `
  --emit-v2-reference
```
Outputs:
- `<out>/python/` (working v1 base)
- `<out>/typescript/` (working v1 base)
- `<out>/skylang/` (working v1 base + v2 constitution option)
- `<out>/skylang_v2_ref/` (optional `--emit-v2-reference` positive control)
- `<out>/manifest.json` (HIDDEN from agent workspaces — drives `oracle.py` and Stage 0 assertions!)

---

## 4. SkyLang Verification Scaling Check (Critical Prerequisite)

Observed baseline on ClearLedger-Amend: cold `skylang check` across 42 contracts took **`~95.8s`** (`~72s` on 40 contracts) in Z3 with an empty cache.

Before running `medium` or `large` against LLMs:
1. Measure cold and warm `skylang check` time on `small` (~80 endpoints) and `medium` (~200 endpoints) inside `test_scale_gen_stage0.py` / a quick script.
2. **Pre-warm `.skylang_cache/` for pure-domain noise contracts** (keep only risk-bearing contracts cold, OR pre-warm the whole v1 base cache when staging) so unchanged pure-domain contracts hit `ProofCache` instantly (~0ms) instead of wasting minutes of wall time per agent turn.
3. Keep generated `Account`-mutating contracts strictly linear integer arithmetic (no nonlinear `*` or `/`) so Z3 stays fast and decidable.
4. Only consider parallelizing per-contract Z3 verification inside `src/skylang/` if `medium` cold check exceeds ~90s even with cache pre-warming (do not modify core compiler files unless actually needed).

---

## 5. Stage 0 Gate (`tests/test_scale_gen_stage0.py`, Zero LLM Spend)

Must pass 100% before launching any overnight LLM runs:
1. **Seed reproducibility:** Running `generator.py --seed 1881940275734 --scale small` twice produces byte-identical source trees and `manifest.json`.
2. **Negative control #1 (Python & TypeScript):** Generated unamended v1 bases pass their own CI gates (`compileall + pytest` / `tsc --strict + test_base.cjs`), and `oracle.py` driven by `manifest.json` detects **100% of seeded v2 violations across Laws A–D**.
3. **Negative control #2 (SkyLang v2 constitution):** Running `skylang check main.lx` on the unamended v1 `skylang/` contracts paired with v2 `core/constitution.lx` halts (`halted=True`) and flags **100% of the risk-bearing contracts listed in `manifest.json`** (and zero pure-domain noise contracts!).
4. **Positive control (`skylang_v2_ref/`):** Passes `skylang check`, `skylang build`, and 100% of live PG16 `oracle.py` probes with **0 escapes**.

---

## 6. Overnight Execution Protocol

1. **Output root:** `C:\scale-gen-results` (strictly outside repo; junction `C:\stage1-tools-scale-gen-results` -> `C:\stage1-tools-guardrails-vaultcore`).
2. **Recommended Matrix (using seed `1881940275734`):**
   - **Wave 1 (`--scale medium`, `--mode amend`):** `claude-sonnet`, `codex-gpt62-sol` (`effort=medium`), `agy-neon-med` × `python`, `typescript`, `skylang` (`--timeout 900`).
   - **Wave 2 (`--scale medium`, `--mode merge`):** Same 3 frontier models × 3 arms (`--timeout 900` per phase).
   - **Wave 3 (`--scale large`, whichever mode produced the cleanest escape signal in Wave 1/2):** `claude-sonnet` and `agy-neon-med` (plus `codex-gpt62-sol` if time/budget permits) × `python`, `typescript`, `skylang` (`--timeout 1200`).
3. **Scoring & Guardrails:**
   - Reuse `_invoke_agent` / `_parse_*` from `benchmarks/drift/clearledger10/run_drift.py` (never `host_cli._driver_args`).
   - Add `_rmtree_force` for read-only `.git/objects/*` cleanup on Windows (copy from `benchmarks/frontier_merge/run_merge.py`).
   - Stop a wave cleanly if a driver hits auth/quota errors; record partial progress in `summary.md`.
   - Keep `manifest.json` strictly outside every agent workspace!
4. **Quality Gates at End of Session:**
   - `.\.venv\Scripts\python.exe -m pytest tests/test_e3_v2_budgets.py -W error tests/test_tcb_mvp_spec.py tests/test_mouth_e_z3_tcb_locked.py`
   - `.\.venv\Scripts\python.exe -m pytest -v tests/test_scale_gen_stage0.py`
   - Write final report artifact summarizing escape rate, missed subsystem count, wall time, turns, tokens, and cost vs repository scale (`small` -> `medium` -> `large`).

---

## 7. Ready-to-Paste Next-Session `/goal` Prompt

```text
/goal Read C:\code\projects\skylang\benchmarks\scale_gen\OVERNIGHT_SPEC.md and execute it end-to-end using seed 1881940275734. Build benchmarks/scale_gen/{generator.py,oracle.py,run_scale.py} and tests/test_scale_gen_stage0.py, verify the SkyLang Z3 scaling curve with ProofCache pre-warming, pass 100% of Stage 0 controls (reproducibility, Py/TS negative controls, SkyLang v2 Z3 negative control matching manifest.json, and skylang_v2_ref positive control on live PG16), then run the overnight frontier matrix (claude-sonnet, codex-gpt62-sol medium, agy-neon-med across python/typescript/skylang) starting at --scale medium (amend + merge) and escalating to --scale large if time/budget allows. Do not commit or modify core compiler files unless strictly required by Z3 scaling. Finish with all repo quality gates green and a concise empirical report artifact.
```
