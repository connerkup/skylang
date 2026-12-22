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
