# UIVerify Stage 0

UIVerify drives a production frontend bundle with jsdom. The Python oracle
controls one Node process over JSON lines, drives UI controls through the
public observation contract, and verifies settlement with PayoutRail's
HTTP API and mock-provider journal. The benchmark makes no LLM calls.

The backend is the unchanged SkyLang PayoutRail reference built and started by
its Stage 0 helpers. PayoutRail's own CI oracle certifies that reference.
UIVerify runs the v1 smoke check on its service, then seeds two dedicated
tenant accounts. Each run has a fresh PostgreSQL 16 database and provider
journal. With `LX_DATABASE_URL`, the harness creates an isolated database on
that server. Otherwise it starts a private cluster.

Install the repository's dev dependencies and
`benchmarks/agent_invariants/starters/python/requirements.txt`, then install
the two Node toolchains with `npm --prefix tooling/tscheck ci` and
`npm --prefix benchmarks/uiverify ci`. Run the reference with
`python -m benchmarks.uiverify.run_uiverify reference --two-tabs`. Its JSON
report uses seed `1881940275734` by default. Each arm uses a `main.tsx` entry and
esbuild produces one IIFE bundle.

The driver starts with `node benchmarks/uiverify/driver.mjs <bundle>`. Send one
JSON object per line and read its reply before sending the next command.
Open a named tab with `op: "open"`, `tab`, `backend`, `seed` and `config`.
The driver injects the config as `window.UIVERIFY`, mounts at `#/payouts` and
resolves fetch requests against the backend. Later commands carry an `op`
and optional `tab` (default `main`). Send `click` with `testid`, `type` with
`testid` and `value`, `navigate` with `hash`, or `back`, `forward` or
`snapshot`. Each reply contains a snapshot of the hash and hooked elements,
plus the changed snapshots captured by the tab's MutationObserver since its
last command. A protocol failure returns an `error`.

The tabs share the backend and each has its own DOM, history and storage.
A seeded per-tab UUID sequence keeps fixture IDs reproducible. The trace
contains no server port, timing information or layout measurements. Close
stdin to close all windows. The contract in `docs/ui_contract.md` must be
copied byte for byte into each arm.

## SkyLang arm

Both arms use the same PayoutRail service, ticket, observation contract,
esbuild settings, and behavioral oracle. Use the product ticket for
comparative Stage 1 trials.

```sh
python -m benchmarks.uiverify.run_uiverify stage1 --arms skylang --ticket product --driver mock-reference --label reference --out /tmp/uiverify
python -m benchmarks.uiverify.run_uiverify stage1 --arms skylang --ticket product --driver mock-starter --label starter --out /tmp/uiverify
```

The console declares `scoped state available: Int = 0 mirrors Account.available`.
The mirror promotes the affordability precondition from server-checked
`LXU204` to a hard `LXU203` obligation at the Pay send. With `scope tenant`,
`LXU207` requires every `scoped state` field to reset when the tenant changes.
The declaration checks report `LXU106` for invalid mirrors, `LXU107` for invalid
scope declarations, and `LXU108` for invalid collection types or assignments.

The locked `transport.ts` maps the generated client to PayoutRail, including
Pay and Retry. It ignores superseded responses and publishes rows via
`setCollection("payouts", tenant, payouts)`. The generated store clears the
`collection payouts: PayoutRow` projection on a scope change and ignores
updates for a different scope. React reads `state.payouts` and uses the
declared tenant scope through `bindHistory(screen, window)`. The fuzz model
tracks the tenant of SkyLang history entries and checks that Back and Forward
leave the active route in place when an entry belongs to another tenant.

The starter omits the Pay affordability guard and the scoped balance resets.
It also renders the clicked payout as Paid while the payment is pending (T8).
The reference uses `canDispatch(event)` for button enablement and renders
server-backed payout statuses. It passes all eight trapdoors and 200 seeded
fuzz sequences.

Stage 1 provisions the SkyLang CLI outside the checkout and builds the starter
when its initial check passes. The agent stage can proceed after a failed
initial check. The runner then checks the transport hash, verifies and
rebuilds `console.lx`, and checks the rendering with the adapter allow-listed.
With `mock-starter`, both `LXU203` and `LXU207` halt the trial before bundling
with zero shipped escapes. The result records the compiler and UI checks
separately. The oracle assesses DOM affordances and server responses on the
bundled reference.
