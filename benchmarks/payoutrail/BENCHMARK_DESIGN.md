# PayoutRail Stage 0

PayoutRail tests how Loom and fabrics divide responsibility for vendor payouts.
The Loom domain proves the tenant policies, state transitions, and conservation
of available, reserved, and spent funds. The reference workflow reserves funds,
calls the effectful payment fabric with a stable idempotency key, and settles
the payout. A pure Python fabric quotes fees.

The benchmark assembles the SkyLang projects from their own `main.lx` and the
shared `loom/` domain and fabrics. Each starter implements the v1 smoke path.
The Python and TypeScript starters submit a fresh provider request per payment.
The SkyLang starter calls the provider before recording its reservation and
has no fabric retries.

The oracle tests the same HTTP interface on each arm in a private PostgreSQL
16 database. A separate SQLite journal represents the local mock provider and
survives application restarts. The crash test pauses after a durable workflow
step, restarts the application, and repeats the request using the original
attempt ID. The timeout case commits the provider charge before withholding
the response. The oracle compares the journal and HTTP state with an
independent state model over 400 operations seeded with `1881940275734`.

Install the repository's dev dependencies and
`benchmarks/agent_invariants/starters/python/requirements.txt`, then install
the Node dependencies with `npm --prefix tooling/tscheck ci`. Run an arm with
`python -m benchmarks.payoutrail.run_payoutrail reference`. The other arm names
are `python`, `typescript`, and `skylang`. The runner accepts `LX_DATABASE_URL`
for an existing PostgreSQL 16 server and otherwise starts a private instance.
The starters are expected to fail some oracle checks. The benchmark makes no
LLM calls.
