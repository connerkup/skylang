# SkyLang Frontier Benchmark Results

Summary of empirical multi-arm evaluations run across `claude-sonnet`, `codex` (`gpt-6.2-sol`, `effort=medium`), and `agy` (`gemini-4-neon-medium`) — plus fast-model pilots (`claude-haiku`, `codex` `gpt-6-luna` `low`, `agy` `gemini-4-hydrogen-low`) — comparing `python`, `typescript`, and `skylang` under identical specifications and prompts.

## Suite Matrix

| Suite | Path | Scope | Python / TypeScript | SkyLang | Key Finding |
|---|---|---|---|---|---|
| **ClearLedger-10** | `benchmarks/drift/clearledger10/` | Sequential PR drift (fast pilot: 3 PRs × 3 drivers × 3 arms) | Fast: **73 cumulative escapes** across 18 merged PRs; Frontier: 0 escapes (208/208 guardrails) | Fast: **0 escapes** (4 `CI_FAIL`s from syntax friction) | Fast models silently drop guards in Python/TS; SkyLang blocks unverified merges. |
| **ClearLedger-Amend** | `benchmarks/frontier_amend/` | 40-endpoint retroactive v2 amendment | Frontier: 0 escapes (28/28 guardrails) | Frontier: 0 escapes (28/28 guardrails) | SkyLang cut `claude-sonnet` cost by **52%** (`$0.2305` vs `$0.4843`/`$0.4732`), turns by **3.6×**, and `agy-neon-med` output tokens by **39%**. |
| **ClearLedger-Merge** | `benchmarks/frontier_merge/` | Disjoint-file zero-conflict parallel-branch merge | Gate 1 CI: **6/6 false green (`PASS`) → 36/36 cross-branch escapes shipped**; Gate 2 repair: 0 escapes | Gate 1 CI: **3/3 blocked by Z3 (`0` shipped escapes)**; Gate 2 repair: 0 escapes | Standard CI cannot catch cross-branch semantic conflicts; SkyLang catches all 6 Z3 obligations deterministically. |
| **ScaleGen** | `benchmarks/scale_gen/` | Procedural multi-subsystem scale generator (up to `xlarge`: 560 endpoints, 66 subsystems, 12,972 Python LOC) | 27/27 Stage 0 / benchmark matrix cells validated | 3,031 Z3 obligations proved cold in `134.02s` | Confirms multi-subsystem verification scales cleanly to realistic repository sizes. |
| **ClearLedger-Trapdoor** | `benchmarks/trapdoor/` | Single-file declarative spec, 52 Z3-derived trapdoors, 600-step differential fuzzer | `0` security escapes; `codex` Py/TS had **5 fuzz over-rejections** on `Frozen`-owner `/opendispute` & `/resolvedispute` | `0` security escapes; `0` over-rejections across all 3 models | Formal `constitution.lx` removed prose ambiguity; pre-baked `infra` wrappers cushioned Py/TS. |
| **ClearLedger-Crucible** | `benchmarks/crucible/` | Multi-module feature sprint (6 domain modules, **zero pre-baked tx/locking/idempotency/DDL crutches**), 18 features, 48 trapdoors, 6 live PG16 concurrency races, 500-step fuzzer | `claude-sonnet`: Py `520.33s` / `59,599` out tok / `$2.3247`; TS `586.77s` / `55,085` out tok / `$2.0746`<br>`codex/ts`: **`GET /health` returned `401`** (auth middleware mounted above health routes)<br>`agy-neon-med`: Py `589.47s` / `58,159` out tok; TS `900.12s` timeout | `claude-sonnet`: **`417.48s` / `22,926` out tok / `$1.4555`** (**20–29% faster, 58–62% fewer out tok, 30–37% cheaper**)<br>`agy-neon-med`: **`326.08s` / `18,089` out tok** (**44.7% faster, 68.9% fewer out tok**) | Without free transactional/DDL crutches, frontier models match correctness in Py/TS only by spending 2.4–3.2× more output tokens hand-building infrastructure SkyLang compiles automatically. |

## Compiler & DX Gaps Surfaced

1. **Same-table runtime lock ordering** (`src/skylang/loom/emitters/typescript.py`): static binding-name lock ordering should be upgraded to runtime sorted key order for bidirectional concurrent updates.
2. **Cross-process `ProofCache` & Farkas witness reuse** (`src/skylang/loom/verify/cache.py`, `src/skylang/loom/verify/smt.py`): avoid cold re-solving between `skylang check` and `skylang build`.
3. **Actionable `LXS001` / `LXP001` diagnostic hints** (`src/skylang/loom/ir/transition.py`, `src/skylang/loom/parser.py`): eliminate the fast-model Loom syntax cliff seen in `ClearLedger-10`.
4. **RFC 7519 JWT `sub` fallback** (`src/skylang/build.py`): `codex` on `ClearLedger-Crucible` exposed that generated `dist/auth.ts` required `claims.id` without falling back to `claims.sub`.

All benchmark suites are strictly non-TCB external harnesses; SkyLang's core compiler contains zero LLMs.
