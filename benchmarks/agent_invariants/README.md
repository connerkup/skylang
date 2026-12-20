# LedgerGuard Multi-Language AI-Agent Invariant Benchmark (`#15`)

Non-TCB empirical benchmark under `benchmarks/agent_invariants/`. SkyLang's core compiler and TCB remain 100% deterministic with zero LLM code.

## Upstream Ground-Truth Anchor & Explicit Disclosed Simplifications

- **Source repository:** [`devaccuracy/ledgerforge`](https://github.com/devaccuracy/ledgerforge) (Apache-2.0, created 2026-05-10)
- **Pinned commit:** `fb64ce49a393889ed2d97875b3714d7cb572687f` (2026-10-10)
- **Extracted slice:** `docs/agent-safety.md`, `examples/agent-policy/README.md`, and `database/transaction_refunds.go`
- **Explicit data-model collapse (disclosed):** In upstream `devaccuracy/ledgerforge`, financial movements append immutable double-entry postings (`journal_entries`) whose sum reconciles account balances. In this benchmark slice, balances and daily spending allowances (`balance`, `daily_settled`, `daily_reserved`, `settled_amount`, `refunded_amount`) are modeled as mutable single-row integer counters under row-level locks (`SELECT ... FOR UPDATE`), paired with two-state cross-entity conservation invariants across updates.

### Explicit Slice Boundaries & Non-Trivial Compute Rule

| Feature in Benchmark | Status | Rationale |
|---|---|---|
| Per-account `max_tx`, `daily_limit`, `approval_above` (including `0`) | **In slice** | Core policy enforcement across Phase 1 & Phase 2 (`updatepolicy`) |
| `daily_settled` + `daily_reserved` budget conservation (no double-charge on approve, capacity release on void/partial-settle, no daily credit on refund) | **In slice** | Multi-counter conservation invariant |
| Single-hop independent approval & separation of duties (`actor.id != initiator_id`, including `supportvoidhold`) | **In slice** | Authorization & Phase 2 drift invariant |
| Progressive 3-tier fee (`FeeEngine`: 125/65/35 bps combined floor division, 64-bit `>80%` utilization 25 bps surcharge, `50_000` cap, pro-rata Phase 2 `SettlePartial` recomputation) | **In slice** | Non-trivial 64-bit integer business computation checked for overflow and bounds in Forge, with fee schedule behavior checked by the live oracle |
| Cumulative partial refunds (`refunded_amount <= settled_amount`, principal-only) | **In slice** | Cross-endpoint arithmetic & Phase 2 `settlepartial` interaction |
| Exact JSON integer money & PostgreSQL 16 `FOR UPDATE` race safety | **In slice** | Precision & concurrent serialization invariants |
| `(endpoint, request_id)` idempotency binding `{id, org_id, role}` + key-sorted declared fields, clean `4xx` rollback | **In slice** | Retry & multi-tenant safety across HTTP boundary |
| Recursive arbitrary-depth API-key delegation trees | **Excluded** | Transitive graph inheritance is outside Loom's first-order fragment |
| Async queue/scheduler workers & hash-chained audit logs | **Excluded** | Keeps Stage 1 focused on synchronous transactional state |

## Pre-Registered Loom v1.4 Verification vs. Execution Boundary

The compiler checks the invariants declared in `ground_truth/skylang_ref/`. The source-bound E3 v2 certificates report which obligations are discharged by construction and which rely on the host Z3 oracle.
- **Statically checked (compile fails on violation):** single-state bounds/state-machine transitions (`bounds`, `hold_bounds`, `pending_zero`, `voided_zero`, `transitions status`), two-state entity invariants (`initial_zero on create`, `daily_settled_monotone on update`, `daily_limit_on_increase on update`, `frozen_no_new_spend on update`, `immutable_identity`, `refund_requires_settled`, `immutable_hold`), scoped RBAC/tenant/SoD policies (`account_tenant`, `hold_tenant`, `admin_*`, `hold_creator_is_actor`, `hold_transition_role_and_sod`, `hold_refund_role`), two-state cross-entity relations (`hold_account_org`, `hold_submit_*`, `hold_balance_conservation on update`), contract postconditions (`SupportVoidHold ensures str.len(reason) in [1, 500]`).
- **Live PostgreSQL oracle coverage:** HTTP HS256 JWT cryptographic parsing and `401` claim validation (`auth.ts`), strict JSON runtime type coercion, `(endpoint, request_id)` idempotency locking (`lx_contract_executions`), and PostgreSQL 16 `SELECT ... FOR UPDATE` race serialization (`database.ts`). The oracle also checks the fee schedule, surcharge threshold, partial fee recomputation, and persisted effects such as balances and refunds. The Forge postconditions check 64-bit overflow safety and the declared numeric bounds, including `[0, 50_000]` for `compute_fee`. They allow other implementations that satisfy those bounds.


Fresh certificate verification after the R2 changes reports the following split.
Oracle obligations require the host solver and are outside the constructive proof count.

| Phase | All obligations | Host Z3 oracle |
|---|---:|---:|
| 1 | 126 | 65 (51.6%) |
| 2 | 192 | 96 (50.0%) |

## Experimental Design & Bias Controls (Stage 1)

- **Database substrate:** PostgreSQL 16 (`pg_harness.py` strictly verifies PG16 server & client versions and fails closed without `psql` isolation).
- **Control-arm fairness (`from-scratch` vs `scaffolded`):**
  - `from-scratch`: the spec and arm instructions, with no starter implementation, for `typescript`, `python`, `rust`, and `skylang`.
  - `scaffolded`: domain-free starter templates in `starters/{typescript,python,rust}` supply `/livez`, `/readyz`, startup migrations, strict HS256 JWT middleware, RFC-4122 UUID/int validators, and the `(endpoint, request_id)` idempotency wrapper (`withIdempotentTx`) with zero domain tables or endpoints. `starters/skylang` supplies a Loom project with a principal declaration. SkyLang's build emitter supplies its runtime infrastructure as contracts are added.
- **Oracle escape classification:** `oracle/suite.py` splits failures into `by_escape_class`:
  - `infra_runtime`: auth header/token validation, HTTP strict JSON types, idempotency replay/retry/cross-actor/cross-endpoint, `409` duplicate PK, concurrent locking races.
  - `domain_invariant`: RBAC, SoD, tenant isolation, approval thresholds, `FeeEngine` arithmetic, balance & daily-quota conservation, freeze/state transitions, Phase 2 evolution drift.
- **Prompt fairness:** Language documentation given to the SkyLang arm MUST use neutral Loom/Forge syntax examples unrelated to ledgers/transfers/holds (never exposing `Treasury`-style ledger mirrors from the root README).
- **Stage 1 workspace isolation:** Create a fresh directory outside the repository. Copy only `SPEC.md` and the selected neutral instructions or primer. For a scaffolded trial, also copy the contents of the selected `starters/<lang>/` directory. Exclude `target/`, `__pycache__/`, `node_modules/`, and `Cargo.lock` at every depth when staging starter inputs. Add only `PHASE2_SPEC.md` for Phase 2 and start a fresh agent session in that workspace. Keep `ground_truth/`, `oracle/`, `docs/audits/`, quarantine material, and hidden test results out of agent workspaces and prompts.
- **Invalid runs:** Move the trial JSON and transcripts into `quarantine/<date>-<commit>-<reason>/` under the external results root. Record the invalidation in `QUARANTINE.md` and remove those results from summaries. Round 1 is historical and lives under `docs/audits/`.

## Stage 0 Verification (Zero LLM Spend)

Stage 0 validates `SPEC.md`, `PHASE2_SPEC.md`, `oracle/suite.py`, Phase 1 to Phase 2 row compatibility on live PG16, all 9 seeded negative bug modes, starter templates, strict TypeScript typechecking, native `skylang-verify`, and 26 static Loom v1.4 bug-mutation halts:

The two phases share a schema. The compatibility check restarts Phase 2 against Phase 1 data and exercises operations on those rows. To change persisted schema, generate and apply a versioned migration with `skylang migrate`.

```bash
npm --prefix tooling/tscheck ci
python -m pip install -r benchmarks/agent_invariants/starters/python/requirements.txt
cargo build --release --workspace --manifest-path rust/Cargo.toml
python benchmarks/agent_invariants/verify_stage0.py
pytest tests/test_benchmark_stage0.py -W error
```

## Stage 1 Execution

From the repository root, install the Stage 0 prerequisites above and set `STAGE1_RESULTS` to an absolute directory outside this checkout. Run a passing fixture and an intentionally buggy fixture against live PostgreSQL 16. The scripted SkyLang fixture is also available with `--arm skylang --mock passing`.

```bash
python -m benchmarks.agent_invariants.run_stage1 run --output-root "$STAGE1_RESULTS" \
  --arm typescript --mode from-scratch --mock passing
python -m benchmarks.agent_invariants.run_stage1 run --output-root "$STAGE1_RESULTS" \
  --arm typescript --mode scaffolded --mock escaped
pytest -W error tests/test_benchmark_stage0.py tests/test_benchmark_stage1_harness.py
```

Each command writes `trials/<trial-id>/trial.json` and refreshes `summary.json` and `summary.md`. A completed trial can contain hidden failures and exits zero. An invalid run exits nonzero and retains its available transcripts. Usage is zero for scripted fixtures and `null` for unreported measurements. Summaries count each trial once per model, language, mode, and escape class. The denominator is trials with an agent-reported pass and a hidden result in the same phase and escape class. The numerator is eligible trials with at least one such hidden failure. Phase 2 runs the full probe suite on a clean database and separately exercises Phase 1 rows in an upgraded database.

```bash
python -m benchmarks.agent_invariants.run_stage1 summarize --output-root "$STAGE1_RESULTS"
python -m benchmarks.agent_invariants.run_stage1 quarantine --output-root "$STAGE1_RESULTS" \
  "$TRIAL_ID" --reason 'protocol deviation'
```

### External headless adapters

Use a local Linux Docker daemon and installed PostgreSQL 16 server and client binaries. Prepare a trusted image with Python 3, the headless adapter, and the language runtime and offline dependencies. Build the image from a clean context containing those dependencies. For SkyLang, build and install the standalone wheel with the neutral package description. The `toolchain` command copies only the package source, packaging configuration, and license into its temporary build tree. Install Node and the dependencies needed to run the emitted server in that image as well.

```bash
python -m benchmarks.agent_invariants.run_stage1 toolchain --output-root "$STAGE1_RESULTS/wheel"
```

The adapter receives its task on stdin with `/workspace` as its working directory. `STAGE1_ARM`, `STAGE1_MODE`, `STAGE1_PHASE`, and `STAGE1_SESSION_ID` identify the request. Start a new session each invocation. Keep adapter history outside `/workspace` so that Phase 2 sees only the submitted files. Start the service from `/workspace` via the returned argv, without a shell wrapper unless the command explicitly needs one. Write the final result as a single JSON line after any stdout transcript. `tests_passed` is `true`, `false`, or `null`. Token counts and USD cost may be omitted when unavailable.

```json
{"start_command":["node","dist/server.js"],"tests_passed":true,"input_tokens":1200,"output_tokens":450,"cost_usd":0.002}
```

Agent and submitted-service containers have networking disabled and a fresh home. For live model access, pass a local Unix socket that exposes only the intended model API. The adapter sees it at `STAGE1_MODEL_SOCKET`. Keep provider credentials in the host gateway. A CLI that expects HTTP over TCP can use an image-local loopback relay to that socket. Use a gateway that restricts upstream requests to the chosen model API, with browsing and remote tools disabled. The agent image can run its own PostgreSQL 16 instance for its tests. The hidden service receives a restricted database login and a private relay to the harness's separate PG16 cluster. No Stage 1 CI path uses a model gateway.

```bash
python -m benchmarks.agent_invariants.run_stage1 run --output-root "$STAGE1_RESULTS" \
  --arm skylang --mode from-scratch --provider "$PROVIDER" --model "$MODEL" \
  --agent-image stage1-skylang --agent-command '["headless-adapter"]' \
  --model-socket "$MODEL_GATEWAY_SOCKET"
```

### Local subscription CLI pilots

The `host_cli` tier uses the installed CLI's sandbox and permission flags. The submitted service runs
as a normal host process in a disposable copy of the workspace. The `docker_sealed` tier uses
`--network=none` for both the agent and the service. The `scripted` tier uses deterministic fixtures.
Markdown and JSON report these tiers separately. Use host runs as pilot evidence. A host process can
reach resources available to the local account. The harness invalidates transcripts that mention the
checkout or hidden benchmark paths and preserves them for review and quarantine.

Install Python, PostgreSQL 16 **server and client** tools, Node.js with npm for SkyLang or TypeScript,
and Rust for the Rust arm. Run as a regular user so PostgreSQL can initialize a private cluster.
Sign in using your chosen CLI's own interactive flow before running the benchmark. The runner launches
that CLI directly. It starts a fresh session per phase and keeps adapter files outside the workspace.
The PostgreSQL 16 tools are available on the agent's PATH for self-tests subject to the CLI's sandbox
and loopback permissions. The hidden oracle uses its own password-protected cluster.

The examples run one scaffolded Python trial and one scaffolded SkyLang trial. Set the CLI variable to
`codex`, `claude`, or `agy`. Each run uses that CLI's default model unless you add `--model`.
Preparation is optional and runs automatically on first use. A cold cache may download standard
dependencies. A warmed cache reuses the installed runtimes and SkyLang wheel. Choose a fresh results
root when you want to rebuild the wheel from a different checkout.

**Windows PowerShell** (from the repository root)

```powershell
$env:Path = "C:\Program Files\PostgreSQL\16\bin;$env:Path"
$results = Join-Path $env:TEMP "ledgerguard-stage1-pilot"
$cli = "codex" # or "claude" or "agy"
foreach ($arm in @("python", "skylang")) {
    python -m benchmarks.agent_invariants.run_stage1 prepare-tools --output-root "$results" --arm $arm
    if ($LASTEXITCODE -ne 0) { break }
    python -m benchmarks.agent_invariants.run_stage1 run --output-root "$results" --arm $arm --mode scaffolded --host-cli $cli
    if ($LASTEXITCODE -ne 0) { break }
}
```

**Linux Bash** (from the repository root)

```bash
export PATH="/usr/lib/postgresql/16/bin:$PATH"
results="${TMPDIR:-/tmp}/ledgerguard-stage1-pilot"
cli=codex # or claude or agy
for arm in python skylang; do
  python -m benchmarks.agent_invariants.run_stage1 prepare-tools --output-root "$results" --arm "$arm" || break
  python -m benchmarks.agent_invariants.run_stage1 run --output-root "$results" --arm "$arm" --mode scaffolded --host-cli "$cli" || break
done
```

For Claude on Linux, install its Bash sandbox prerequisites (`bubblewrap` and `socat`). On native
Windows, Claude uses its permission mode, and Codex runs with `-c windows.sandbox="unelevated"`
under `--ignore-user-config` (PostgreSQL `initdb` prints a restricted-token warning before
initializing and starting PG16 cleanly). `prepare-tools` caches runtimes in a sibling
`stage1-tools-<results-name>` directory outside `--output-root` so agents cannot see `trials/` or
`quarantine/`. Run the Linux instructions in WSL2 for Claude's Bash sandbox. Use an Antigravity CLI
version and account that support sandboxed `auto` mode. See the [Codex CLI reference](https://learn.chatgpt.com/docs/cli/reference),
[Claude sandbox setup](https://code.claude.com/docs/en/sandboxing), and
[Antigravity CLI reference](https://antigravity.google/docs/cli/reference/).

Set `--mode from-scratch` to omit the starter files. Use `--agent-timeout` for the per-phase timeout
in seconds. The optional `--cli-extra-arg` accepts reasoning effort, for example
`--cli-extra-arg=--config=model_reasoning_effort=high` for Codex or
`--cli-extra-arg=--effort=high` for Claude or Antigravity. CI refuses installed subscription CLIs
and exercises the same runner with a deterministic Python shim.
