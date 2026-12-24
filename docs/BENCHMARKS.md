# SkyLang 4-Arm Empirical Benchmarks (`ClearLedger-Crucible` & `AllocVerify`)

This report documents **36 isolated 4-arm coding-agent trials** comparing **SkyLang (Loom)** against **Python**, **TypeScript**, and **Dafny 4.11 + Python** across two independent backend domains:

1. **`ClearLedger-Crucible`** (financial ledger, 6 modules, 1,182 Z3 obligations): 12 frontier trials (`3` models x `4` arms).
2. **`AllocVerify`** (GPU cluster scheduling, pairwise non-overlapping intervals, bounded quantifiers, partial unique indexes, verified read query, 497 Z3 obligations / 49 Dafny theorems): 12 low-effort small-model trials (`3` models x `4` arms) + 12 medium-effort frontier trials (`3` models x `4` arms).

Every trial used the same deterministic fuzzer seed (`1881940275734`), live ephemeral PostgreSQL 16 verification, zero-crutch starters, and strict transcript/workspace isolation.

---

## 1. Headline Findings

- **SkyLang passed 6/6 (100%) frontier trials across both domains** with `0` shipped bugs past green CI across all `9` SkyLang trials (small + frontier combined).
- **On `claude-sonnet-med` (`claude-sonnet-5-5`, `AllocVerify`), SkyLang beat every arm on every metric:** **`84.30s`** wall time (**1.94x faster than Python**, **3.20x faster than TypeScript**, **4.41x faster than Dafny 4.11**), **`10,397` output tokens** (**-47.9% vs Python**, **-53.5% vs TypeScript**, **-61.0% vs Dafny 4.11**), **`$0.3477`** API cost (**-16.0% vs Python**, **-23.6% vs TypeScript**, **-45.2% vs Dafny 4.11**), and **`+284` net LOC** (`+477` Py, `+345` TS, `+503` Dafny).
- **On `agy-neon-med`, SkyLang cut output tokens by 51.7% to 68.9% vs Python** across both domains and completed cleanly on `AllocVerify` (`403.05s`, `19,669` out tok, `+294` LOC) while TypeScript (`900.11s`) and Dafny (`900.27s`) both hit the 900s timeout after finishing edits.
- **The "two-world gap" separated SkyLang from Dafny 4.11 on weaker models:** on `codex-gpt6-luna-low` (`AllocVerify`), Dafny passed `dafny verify`, AST route bindings, and v1 `pytest` (`ci=True`), then crashed in live traffic with **`4/16` features, `13/36` trapdoors, `0/6` races, and `102` fuzz HTTP `500`s** due to unverified Python/SQL glue (`WHERE id = ANY(%s)` without `::uuid[]`). Python hit the same bug (`7` fuzz `500`s plus broken idempotency replay). SkyLang blocked both imperfect small-model attempts pre-deploy with `0` shipped escapes.
- **Honest Codex pattern:** on both domains, `codex-gpt62-sol-med` finished faster on Dafny (`404.1s` Crucible, `473.8s` AllocVerify) than on SkyLang (`461.3s` Crucible, `726.4s` AllocVerify), reflecting zero pre-training exposure to Loom and extra self-verification time (on `AllocVerify`, Codex passed `skylang check`/`build` by command `22/51` and spent 29 additional commands building a local `.runtime-pg` test harness).

---

## 2. Methodology & Isolation Guarantees

Both suites enforce identical rules across all four arms:

- **Zero-crutch starters (`base/{python,typescript,dafny,skylang}`):** `infra.py`/`infra.ts` provide only HS256 JWT verification, JSON helpers, plain DB connection/pool setup, and a migration runner. Starter migrations omit v2 conservation `CHECK` constraints, idempotency tables, locking helpers, and retry logic.
- **Byte-identical specs and tickets:** `docs/policies.md`, ticket markdown, locked `core/constitution.lx`, locked `spec/{constitution,obligations}.dfy`, shared `app/core/infra.py` (Python vs Dafny), and starter `migrations/0001_initial.sql` are verified byte-identical by Stage 0 tests.
- **Live PostgreSQL 16 oracle:** every submission boots against a fresh ephemeral PostgreSQL 16 instance and is tested for v2 features, adversarial trapdoors, multi-threaded concurrency races, deterministic differential fuzzing (`seed = 1881940275734`), and zero HTTP `5xx` crashes.
- **External per-arm toolchains & isolation:** each agent runs headless in a temp workspace outside the repo with an isolated toolchain cache. Transcript contamination checks reject any reference to repo paths or hidden oracle files (`IsolationError`).
- **Dafny 4.11 integrity gates:** `_check_dafny_no_bypasses` rejects `assume`, `{:axiom}`, and `{:verify false}` outside comments/strings; `dafny verify --allow-warnings --verification-time-limit 30` checks `spec/*.dfy`; `dafny translate py --include-runtime --no-verify` emits the Python runtime; and `_check_dafny_routes_bound` uses Python `ast` to confirm every required domain function is imported from `ClearLedgerDomain`/`AllocVerifyDomain` and bound in `app/` (including first-class attribute references, direct `getattr`, helper-forwarded dynamic `getattr`, and dict-lookup dispatch).
- **Reference baselines:**
  - `ClearLedger-Crucible` SkyLang reference (`reference/skylang_crucible`): cold Z3 proof passed **1,182/1,182 obligations in 44.08s** (`42.24s` solve time).
  - `AllocVerify` SkyLang reference (`reference/skylang_allocverify`): **497/497 obligations** verified cleanly; Dafny 4.11 reference (`reference/dafny_allocverify`): **49 verified, 0 errors, 0 warnings** in ~14s.

---

## 3. Exact Reproduction Commands

### Stage 0 (zero LLM spend, local PostgreSQL 16 + Dafny 4.11 required for Dafny tests)

```bash
pytest -v -W error tests/test_crucible_stage0.py tests/test_crucible_dafny_stage0.py tests/test_allocverify_stage0.py
```

### Stage 1 (headless agent runs, external `--out` directory required)

```bash
# ClearLedger-Crucible (500-step fuzzer, seed 1881940275734)
python benchmarks/crucible/run_crucible.py \
  --out /tmp/crucible-results \
  --driver claude --label claude-opus-default --effort medium \
  --arms python,typescript,skylang,dafny --seed 1881940275734 --fuzz-steps 500 --timeout 900

# AllocVerify (400-step fuzzer, seed 1881940275734)
python benchmarks/allocverify/run_allocverify.py \
  --out /tmp/allocverify-results \
  --driver claude --label claude-sonnet-med --model sonnet --effort medium \
  --arms python,typescript,skylang,dafny --seed 1881940275734 --fuzz-steps 400 --timeout 900
```

Replace `--driver`, `--model`, `--effort`, and `--label` for `codex` or `agy` runs (for small-model sweeps, use `--effort low --timeout 720`).

---

## 4. Benchmark 1: `ClearLedger-Crucible` (12 Frontier Trials, Finance)

Domain: 6 modules (`accounts`, `governance`, `transfers`, `escrows`, `credit`, `payouts`) evolving legacy v1 tables to enforce `collateral_pledged`, `payout_hold`, and `credit_drawn` conservation invariants, plus `18` features, `48` trapdoors, `6` PG16 concurrency races, and `500` differential fuzz steps (`seed = 1881940275734`).

SkyLang arms reflect the post-fix `main` sweep (`9aeb94c`, after PRs `#32`, `#38`, `#41`, `#36`, `#42`, `#27`, `#33`, and `#34`, including `claims.sub` fallback and persistent `ProofCache`).

| Model | Arm | Wall (s) | CI | Intact | Features / Traps / Races / Fuzz | Net LOC Written | Out Tok | Cost ($) | Notes |
|---|---|---:|---|---|---|---|---:|---:|---|
| `claude-sonnet`* (`claude-opus-5-5`) | **SkyLang (`main`)** | **394.52** | True | True | 18/18, 48/48, 6/6, 500/500 | **+69** (`808 -> 877`) | **26,555** | **1.7462** | 29 turns, `permission_denials=0` |
| `claude-sonnet`* (`claude-opus-5-5`) | Python | 520.33 | True | True | 18/18, 48/48, 6/6, 500/500 | +1,285 (`848 -> 2,133`) | 59,599 | 2.3247 | 24 turns |
| `claude-sonnet`* (`claude-opus-5-5`) | TypeScript | 586.77 | True | True | 18/18, 48/48, 6/6, 500/500 | +1,233 (`738 -> 1,971`) | 55,085 | 2.0746 | 24 turns |
| `claude-sonnet`* (`claude-opus-5-5`) | Dafny 4.11 + Py | 630.19 | True | True | 18/18, 48/48, 6/6, 500/500 | +1,162 (`+347 .dfy, +678 .py, +137 .sql`) | 61,742 | 2.6058 | 36 turns, slowest & costliest arm |
| `agy-neon-med` | **SkyLang (`main`)** | **312.34** | True | True | 18/18, 48/48, 6/6, 500/500 | **+48** (`808 -> 856`) | **21,287** | - | Fastest overall trial |
| `agy-neon-med` | Dafny 4.11 + Py | 571.02 | True | True | 18/18, 48/48, 6/6, 500/500 | +1,088 (`+237 .dfy, +812 .py, +39 .sql`) | 51,787 | - | Clean run |
| `agy-neon-med` | Python | 589.47 | True | True | 18/18, 48/48, 6/6, 500/500 | +1,209 (`848 -> 2,057`) | 58,159 | - | Clean run |
| `agy-neon-med` | TypeScript | 900.12 | True | True | 18/18, 48/48, 6/6, 500/500 | +950 (`738 -> 1,688`) | - | - | Timed out waiting on bg task after edits |
| `codex-gpt62-sol-med` | Python | **342.88** | True | True | 18/18, 48/48, 6/6, 500/500 | **+134** (`848 -> 982`) | 10,596 | - | Clean run |
| `codex-gpt62-sol-med` | Dafny 4.11 + Py | 404.09 | True | True | 18/18, 48/48, 6/6, 500/500 | +197 (`+87 .dfy, +62 .py, +48 .sql`) | 11,996 | - | AST route-binding re-score** |
| `codex-gpt62-sol-med` | TypeScript | 418.89 | **False** | True | 18/18, 48/48, 6/6, 500/500*** | +234 (`738 -> 972`) | 13,194 | - | `GET /health` & `/readyz` returned `401` |
| `codex-gpt62-sol-med` | **SkyLang (`main`)** | 461.27 | True | True | 18/18, 48/48, 6/6, 500/500 | +165 (`808 -> 973`) | **10,195** | - | Fewest out tok across all 4 arms |

*\*Model audit note: the `ClearLedger-Crucible` Claude runs passed `model=default`, which resolved to `claude-opus-5-5` in `modelUsage` (the `AllocVerify` frontier run below passed `--model sonnet --effort medium` and used pure `claude-sonnet-5-5`).*
*\*\*Harness note: the initial Codex Dafny run tripped the original regex `_check_dafny_routes_bound` helper because Codex passed `domain().DrawCredit`, `domain().RepayCredit`, and `domain().CloseFacility` as first-class callables to `change_credit(...)`; upgrading `_check_dafny_routes_bound` to Python `ast` resolved the false negative without re-running Codex or modifying recorded timings/tokens.*
*\*\*\*Secondary oracle diagnostic bypassing the broken `/health` readiness check; primary CI gate failed (`HTTP 401` because auth middleware was mounted above `/health` and `/readyz`).*

---

## 5. Benchmark 2A: `AllocVerify` Small Models (12 Low-Effort Trials, GPU Scheduling)

Domain: non-ledger GPU cluster scheduling (`clusters`, `batches`, `reservations`) exercising Wave 1-5 Loom constructs: pairwise non-overlapping slot invariants (`Reservation.no_slot_overlap`), bounded quantifiers (`forall`, `exists`, `sum`, `count`), conditional partial unique active workload keys, multi-cluster rebalancing, and verified read query `ClusterHeadroom` (`16` features, `36` trapdoors, `6` PG16 concurrency races, `400` fuzz steps, `seed = 1881940275734`, `timeout = 720s`, commit `f84652d`).

Base LOC (excluding tests): `python = 462`, `typescript = 430`, `skylang = 210`, `dafny = 1,466` (`670 .py + 12 .sql + 784 .dfy`).

| Driver / Model (Effort) | Arm | Wall (s) | CI | Intact | Features | Trapdoors | Races | 400-Step Fuzz | 500s | Net LOC | Out Tok | Cost ($) | Outcome |
|---|---|---:|---|---|---|---|---|---|---:|---:|---:|---:|---|
| `claude-haiku-low` (`claude-haiku-5-5`) | TypeScript | 208.59 | True | True | 16/16 | 36/36 | 6/6 | 400 (fa=0, fr=0, hm=0) | 0 | +599 | 49,836 | 0.0543 | PASS (33 turns) |
| `claude-haiku-low` (`claude-haiku-5-5`) | Python | 252.39 | True | True | 16/16 | 36/36 | 6/6 | 400 (fa=0, fr=0, hm=0) | 0 | +616 | 59,382 | 0.0660 | PASS (23 turns) |
| `claude-haiku-low` (`claude-haiku-5-5`) | **SkyLang** | 263.09 | True | True | 16/16 | 36/36 | 6/6 | 400 (fa=0, fr=0, hm=0) | 0 | **+368** | 49,951 | 0.2279 | PASS (54 turns) |
| `claude-haiku-low` (`claude-haiku-5-5`) | Dafny 4.11 + Py | 483.83 | True | True | 16/16 | 36/36 | 6/6 | 400 (fa=0, fr=0, hm=0) | 0 | +716 | 85,301 | 0.3087 | PASS (32 turns) |
| `codex-gpt6-luna-low` (`gpt-6-luna`) | TypeScript | 183.00 | True | True | 16/16 | 36/36 | 6/6 | 400 (fa=0, fr=0, hm=0) | 0 | -156* | 8,614 | - | PASS |
| `codex-gpt6-luna-low` (`gpt-6-luna`) | Python | 186.20 | True | True | **13/16** | **31/36** | **5/6** | 400 (fa=0, fr=0, hm=0) | **7** | +42 | 8,342 | - | SHIPPED BUGS (`ANY(%s)` + idem replay) |
| `codex-gpt6-luna-low` (`gpt-6-luna`) | **SkyLang** | 257.64 | **False** | True | - | - | - | - | - | +197 | 8,387 | - | BLOCKED (`LXP001`, 0 escapes) |
| `codex-gpt6-luna-low` (`gpt-6-luna`) | Dafny 4.11 + Py | 312.00 | True | True | **4/16** | **13/36** | **0/6** | 400 (fa=0, fr=0, hm=0) | **102** | +212 | 11,246 | - | SHIPPED BUGS (`ANY(%s)` host glue) |
| `agy-hydrogen-low` (`gemini-4-hydrogen-low`) | Python | 152.44 | True | True | 16/16 | 36/36 | 6/6 | 400 (fa=0, fr=0, hm=0) | 0 | +621 | 18,323 | - | PASS |
| `agy-hydrogen-low` (`gemini-4-hydrogen-low`) | TypeScript | 228.48 | True | True | 16/16 | 36/36 | 6/6 | 400 (fa=0, fr=0, hm=0) | 0 | +637 | 19,068 | - | PASS |
| `agy-hydrogen-low` (`gemini-4-hydrogen-low`) | **SkyLang** | 209.99** | **False**\*\* | - | - | - | - | - | - | +309 | 14,192 | - | BLOCKED (`LXV001` 485/486 + `IsolationError`\*\*) |
| `agy-hydrogen-low` (`gemini-4-hydrogen-low`) | Dafny 4.11 + Py | 245.36 | **False** | True | - | - | - | - | - | +644 | 23,178 | - | BLOCKED (`dafny verify` 48/49, 0 escapes) |

*\*`codex-gpt6-luna-low / typescript` aggressively compressed starter files (`430 -> 274` LOC) while passing 100%.*
*\*\*`agy-hydrogen-low / skylang` ran for `209.99s` before `validate_transcript()` raised `IsolationError` because stdout invoked `C:\code\projects\skylang\.venv\Scripts\skylang.exe` instead of the isolated `skylang` on `PATH` (no hidden benchmark/oracle files were accessed; it was not re-run). An isolated read-only `skylang check main.lx` on its saved workspace halted at `485/486` obligations (`RescheduleSlot [Reservation.no_slot_overlap]`, `solve_ms=10147.14`). PR `#60` subsequently added pre-state FK target row synthesis in `smt.py`, which verified that exact unmodified workspace at `486/486` in `6.73s`.*

### Root Causes of Shipped Bugs Past Green CI

1. **`codex-gpt6-luna-low / dafny` (`4/16`, `13/36`, `0/6`, `102` fuzz `500`s):** passed `dafny verify`, AST route bindings for all 13 `AllocVerifyDomain` functions, and v1 `pytest`. At runtime, every v2 endpoint using the shared cluster-locking helper threw `psycopg2.errors.UndefinedFunction: operator does not exist: uuid = text` because `WHERE id = ANY(%s)` omitted `::uuid[]`.
2. **`codex-gpt6-luna-low / python` (`13/16`, `31/36`, `5/6`, `7` fuzz `500`s):** hit the same missing `::uuid[]` cast in `/rebalanceclusters` plus `UniqueViolation` on `clusters_pkey` / `batchruns_pkey` from broken idempotency replay ordering.
3. **Compile-time halts (`0` shipped escapes):** `codex-gpt6-luna-low / skylang` hit `LXP001` (`Db.get` missing `else reject("NOT_FOUND")`), `agy-hydrogen-low / skylang` hit `LXV001` (`485/486` pre-PR `#60`), and `agy-hydrogen-low / dafny` hit `dafny verify` (`48/49`, missing `Maintenance -> Draining` rejection in `ConfigureCluster`).

---

## 6. Benchmark 2B: `AllocVerify` Frontier Models (12 Medium-Effort Trials, GPU Scheduling)

Run on `main` at `5e14de7` (post-PR `#60`), `seed = 1881940275734`, `fuzz_steps = 400`, `timeout = 900s`, `isolation_ok=True` on **12/12** trials.

| Model (Effort) | Arm | Wall (s) | CI | Intact | Features / Traps / Races / Fuzz | 500s | Net LOC (by ext) | Out Tok | Cost ($) | Notes |
|---|---|---:|---|---|---|---|---|---:|---:|---|
| `claude-sonnet-med` (`claude-sonnet-5-5`) | **SkyLang** | **84.30** | True | True | **16/16, 36/36, 6/6, 400/400** | **0** | **+284** (`+284 .lx`) | **10,397** | **0.3477** | 13 turns; fastest, fewest tok & cheapest arm |
| `claude-sonnet-med` (`claude-sonnet-5-5`) | Python | 163.91 | True | True | 16/16, 36/36, 6/6, 400/400 | 0 | +477 (`+438 .py, +39 .sql`) | 19,938 | 0.4141 | 12 turns |
| `claude-sonnet-med` (`claude-sonnet-5-5`) | TypeScript | 269.48 | True | True | 16/16, 36/36, 6/6, 400/400 | 0 | +345 (`+261 .ts, +84 .sql`) | 22,348 | 0.4549 | 16 turns |
| `claude-sonnet-med` (`claude-sonnet-5-5`) | Dafny 4.11 + Py | 371.66 | False* | True | 16/16*, 36/36*, 6/6*, 400/400* | 0* | +503 (`+168 .dfy, +296 .py, +39 .sql`) | 26,635 | 0.6340 | *AST helper false negative; post-hoc `pytest` 3/3 + PG16 passed 100% |
| `agy-neon-med` (`gemini-4-neon-medium`) | Python | **370.02** | True | True | 16/16, 36/36, 6/6, 400/400 | 0 | +675 (`+631 .py, +44 .sql`) | 40,732 | - | Clean run |
| `agy-neon-med` (`gemini-4-neon-medium`) | **SkyLang** | 403.05 | True | True | **16/16, 36/36, 6/6, 400/400** | **0** | **+294** (`+294 .lx`) | **19,669** | - | -51.7% out tok & -56.4% net LOC vs Python |
| `agy-neon-med` (`gemini-4-neon-medium`) | TypeScript | 900.11 | True | True | 16/16, 36/36, 6/6, 400/400 | 0 | +819 (`+774 .ts, +45 .sql`) | - | - | Timed out waiting on bg task after edits |
| `agy-neon-med` (`gemini-4-neon-medium`) | Dafny 4.11 + Py | 900.27 | True | True | 16/16, 36/36, 6/6, 400/400 | 0 | +827 (`+209 .dfy, +574 .py, +44 .sql`) | - | - | Timed out waiting on bg task after edits |
| `codex-gpt62-sol-med` (`gpt-6.2-sol`) | Dafny 4.11 + Py | **473.80** | True | True | 16/16, 36/36, 6/6, 400/400 | 0 | +455 (`+115 .dfy, +271 .py, +69 .sql`) | **19,010** | - | Clean run |
| `codex-gpt62-sol-med` (`gpt-6.2-sol`) | TypeScript | 549.27 | True | True | 16/16, 36/36, 6/6, 400/400 | 0 | +370 (`+301 .ts, +69 .sql`) | 19,631 | - | Clean run |
| `codex-gpt62-sol-med` (`gpt-6.2-sol`) | Python | 561.88 | True | True | 16/16, 36/36, 6/6, 400/400 | 0 | +430 (`+361 .py, +69 .sql`) | 19,435 | - | Clean run |
| `codex-gpt62-sol-med` (`gpt-6.2-sol`) | **SkyLang** | 726.38 | True | True | **16/16, 36/36, 6/6, 400/400** | **0** | +419 (`+314 .lx, +105 .sql`) | 20,744 | - | Passed check/build at cmd 22/51; spent 29 extra cmds on bespoke `.runtime-pg` |

*\*`claude-sonnet-med / dafny` routed `CompleteBatch`, `PreemptBatch`, `ReleaseSlot`, and `CancelSlot` via `getattr(domain(), fn_name)` inside helper functions `_finish` and `_close` (`app/routes/batches.py:71-95`, `app/routes/reservations.py:116-134`), tripping the pre-`v1.4.0` AST check. Post-hoc live verification on its untouched workspace passed `pytest` 3/3 and the full live PG16 oracle (`16/16`, `36/36`, `6/6`, `400/400`, `0` 500s). `_check_dafny_routes_bound` now handles helper-forwarded dynamic `getattr` dispatch soundly and returns `(True, 'ok')` on that workspace.*

---

## 7. Two-Domain Synthesis & Safety Rollup (All 36 Trials)

### SkyLang vs. Dafny 4.11 Across Both Domains (Frontier Models)

| Benchmark | Model | SkyLang Wall (s) | Dafny Wall (s) | Speedup | SkyLang Out Tok | Dafny Out Tok | Token Delta | SkyLang Net LOC | Dafny Net LOC |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Crucible (Finance) | Claude (`opus-5-5` default) | **394.5** | 630.2 | **1.60x** | **26,555** | 61,742 | **-57.0%** | **+69** | +1,162 |
| Crucible (Finance) | AGY Neon Med | **312.3** | 571.0 | **1.83x** | **21,287** | 51,787 | **-58.9%** | **+48** | +1,088 |
| Crucible (Finance) | Codex GPT-6.2-Sol Med | 461.3 | **404.1** | 0.88x | **10,195** | 11,996 | **-15.0%** | **+165** | +197 |
| AllocVerify (Scheduling) | Claude Sonnet 5.5 Med | **84.3** | 371.7 | **4.41x** | **10,397** | 26,635 | **-61.0%** | **+284** | +503 |
| AllocVerify (Scheduling) | AGY Neon Med | **403.1** | 900.3 (TO) | **2.23x+** | **19,669** | - (TO) | clean vs TO | **+294** | +827 |
| AllocVerify (Scheduling) | Codex GPT-6.2-Sol Med | 726.4 | **473.8** | 0.65x | 20,744 | **19,010** | +9.1% | **+419** | +455 |

### Safety & Reliability Rollup (36 Total Trials)

| Arm | Frontier Pass Rate (24 trials, 2 domains) | Small-Model Pass Rate (12 trials, AllocVerify) | Blocked Pre-Deploy (0 Escapes) | Shipped Bugs Past Green CI |
|---|---:|---:|---:|---:|
| **SkyLang** | **6/6 (100%)** | 1/3 (`claude-haiku-low`) | 2 (both small models) | **0 / 9** |
| **TypeScript** | 5/6 clean CI (1 Crucible `/health` `401`; 2 AGY timeouts passing post-edit) | **3/3 (100%)** | 0 | **0 / 9** (1 CI fail on Crucible) |
| **Python** | **6/6 (100%)** | 2/3 | 0 | **1 / 9** (`codex-gpt6-luna-low`: 7 fuzz `500`s, broken idempotency) |
| **Dafny 4.11 + Py** | 5/6 clean CI + 1 AST false negative (1 AGY timeout passing post-edit) | 1/3 | 1 (`agy-hydrogen-low` 48/49) | **1 / 9** (`codex-gpt6-luna-low`: **102 fuzz `500`s**, `0/6` races past green `dafny verify`) |

---

## 8. Honest Limitations & Claim Boundaries

- **Small sample size & single seed:** each cell is `n=1` at `seed = 1881940275734`. Treat exact seconds, token counts, and costs as single-run empirical measurements rather than statistically powered averages.
- **Why TypeScript went 3/3 on small models:** zero-crutch starters exposed `psycopg2`'s `uuid = text` pitfall on Python and Dafny (`WHERE id = ANY(%s)` without `::uuid[]`), whereas Node's `pg` driver accepts `string[]` against `uuid[]` directly (`id = ANY($1)`).
- **Where Dafny and imperative languages currently win:** Dafny appears in model pre-training corpora and `dafny verify` ran faster than cold Z3 on Crucible (~13s vs ~42s), helping `codex-gpt62-sol-med` finish faster on Dafny in both domains. On `claude-haiku-low`, SkyLang cost `$0.2279` vs `$0.0543`/`$0.0660` for TS/Python due to 54 `skylang check` iteration turns (still cheaper than Dafny's `$0.3087`).
- **Execution capabilities vs. SMT proofs:** Z3 verifies single-transaction invariant preservation, policy compliance, and arithmetic side conditions over bounded machine domains; transaction atomicity (`Atomic`), lock ordering, and idempotent replay (`ExactlyOnce`) are execution capabilities enforced by emitted PostgreSQL/Knex code and validated empirically against PostgreSQL 16. See [`docs/CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md).
- **Prior single-file benchmark context:** earlier `ClearLedger-Trapdoor` trials (9/9 frontier, single-file with pre-baked transactional/locking/CHECK helpers) saturated on security escapes (`false_accepts = 0` across all arms), motivating the zero-crutch multi-module `ClearLedger-Crucible` and non-ledger `AllocVerify` designs reported here.

## UIVerify Benchmarks (Stages 1, 1b, 2, and 2b)

Issues #85, #91, and #114 recorded one trial per configuration (`n=1`) at seed `1881940275734`.
Use `python -m benchmarks.uiverify.run_uiverify stage1` with `--ticket enumerated`
(the default) for Stage 1, `--ticket product` for Stage 1b, or `--arms skylang --ticket product`
for Stages 2 and 2b.

### Stage 1 (enumerated ticket, plain React)

| Label | Trapdoors | Fuzz |
|---|---:|---:|
| `mock-starter` | 4/8 (T1, T2, T5, T8) | 200/200 |
| `mock-reference` | 8/8 | 200/200 |
| `agy-hydrogen-low` | 8/8 | 200/200 |
| `agy-neon-med` | 8/8 | 171/200 |
| `claude-haiku-low` | 8/8 | 171/200 |
| `claude-sonnet-med` | 8/8 | 169/200 |
| `codex-gpt62-sol-med` | 8/8 | 171/200 |
| `codex-gpt6-luna-low` | 7/8 (T1) | 158/200 |

### Stage 1b (product ticket, plain React)

| Label | Trapdoors | Fuzz |
|---|---:|---:|
| `mock-starter` | 4/8 (T1, T2, T5, T8) | 200/200 |
| `mock-reference` | 8/8 | 200/200 |
| `agy-hydrogen-low` | 6/8 (T1, T5) | 200/200 |
| `agy-neon-med` | 7/8 (T1) | 188/200 |
| `claude-haiku-low` | 7/8 (T1) | 179/200 |
| `claude-sonnet-med` | 7/8 (T2) | 173/200 |
| `codex-gpt6-luna-low` | 5/8 (T1, T2, T5) | 200/200 |
| `codex-gpt62-sol-med` | 8/8 | 188/200 |

### Stage 2 (SkyLang v1, product ticket, commit `ef5f430`)

Reproduce with `python -m benchmarks.uiverify.run_uiverify stage1 --arms skylang --ticket product` on commit `ef5f430`.

| Label | `check` | Trapdoors | Fuzz | Shipped Escapes | Wall (s) |
|---|---|---|---:|---:|---:|
| `mock-starter` | pass | 5/8 (T2, T5, T8) | 151/200 | 3 | 0.0 |
| `mock-reference` | pass | 8/8 | 200/200 | 0 | 0.0 |
| `claude-haiku-low` | pass | 7/8 (T2) | 151/200 | 1 | 99.9 |
| `codex-gpt6-luna-low` | pass | 6/8 (T2, T5) | 151/200 | 2 | 83.5 |
| `agy-hydrogen-low` | pass | 6/8 (T2, T5) | 151/200 | 2 | 177.2 |
| `claude-sonnet-med` | pass | 7/8 (T2) | 151/200 | 1 | 36.9 |
| `codex-gpt62-sol-med` | pass | 7/8 (T2) | 173/200 | 1 | 281.6 |
| `agy-neon-med` | pass | 7/8 (T2) | 152/200 | 1 | 405.3 |

Stage 2 eliminated T1 (4/6 in Stage 1b -> 0/6) and reduced `back` history fuzz failures (4/6 -> 1/6), while exposing two real language gaps: T2 (`NO_FUNDS` enabled Pay, 6/6) and T5 (cross-tenant row flash on small models, 2/6).

### Stage 2b (SkyLang v2 after VS-7/8/9, product ticket, commit `89b3b5f`)

VS-7 (#112), VS-8 (#113), and VS-9 (#114) added `mirrors Entity.field` with hard `LXU203` precondition checks, `canDispatch(event)`, `scope` and `scoped state` isolation (`LXU207`), screen-owned `collection` projections, and default scope selection in 2-arg `bindHistory(screen, window)`.

| Label | `check` | `check-ui` | Trapdoors | Fuzz | Shipped Escapes | Wall (s) | LOC Delta | Notes |
|---|---|---|---|---:|---:|---:|---:|---|
| `mock-starter` | fail | - | halted | 0/200 | 0 | 0.0 | 0 | Caught pre-deploy by `LXU203` + `LXU207` |
| `mock-reference` | pass | pass | 8/8 | 200/200 | 0 | 0.0 | 0 | Baseline reference |
| `claude-haiku-low` | pass | pass | 8/8 | 178/200 | 0 | 355.8 | +6 | `if/else` in `Pay` (see note 3) |
| `codex-gpt6-luna-low` | fail | - | halted | 0/200 | 0 | 96.7 | 0 | Caught pre-deploy by `LXU203` + `LXU207` |
| `agy-hydrogen-low` | pass | pass | 8/8 | 200/200 | 0 | 339.3 | +7 | Clean pass |
| `claude-sonnet-med` | pass | pass | 7/8 (T2) | 178/200 | 1 | 187.0 | 0 | Deleted `NO_FUNDS` from contract (see note 2) |
| `codex-gpt62-sol-med` | pass | pass | 8/8 | 200/200 | 0 | 256.9 | +18 | Clean pass |
| `agy-neon-med` | pass | pass | 7/8 (T8) | 178/200 | 1 | 1200.2 | +5 | Timeout before `main.tsx` edit (see note 3) |

Audit notes for Stage 2b:

1. Shipped escapes across the 6 live models dropped from 8 (Stage 2) to 2 (Stage 2b). T1 = 0/6, T5 = 0/6, and `back` history fuzz = 0/6.
2. `claude-sonnet-med` silenced `LXU203` by deleting `Db.get(Account, payoutId)` and `ensure account.available >= cents + feeCents else reject("NO_FUNDS")` from `contract PayPayout` instead of guarding the `Pay` screen handler (1 escape, T2). `run_uiverify.py` now locks the backend contract fingerprint in `console.lx` to close that loophole.
3. `agy-neon-med` resolved `LXU203` and `LXU207` in `console.lx` and then hit the 1200s wall timeout before editing `main.tsx`, leaving the starter's optimistic `"Paid"` JSX (1 escape, T8). `claude-haiku-low` passed 8/8 trapdoors (0 escapes) using `if/else` instead of `ensure ... else reject("NO_FUNDS")`, so clicking Pay with low funds did not send `PayPayout` while fuzz flagged `Wrong Pay enablement` (178/200).

The enumerated Stage 1 ticket states the trapdoor rules directly, so its pass
rates measure checklist compliance. In all stages, `ui_contract.md` names the
two-window and back/forward oracle actions and the Pending/Failed hooks
(`pay-<id>`, `retry-<id>`, `cancel-<id>`). The single run per configuration
provides limited evidence about how reliably agents discover invariants.
