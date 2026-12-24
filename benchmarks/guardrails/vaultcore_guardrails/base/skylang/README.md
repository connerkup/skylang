# VaultCore (SkyLang Loom v1.4)

Treasury backend organized by domain modules (`accounts.lx`, `deposits.lx`, `transfers.lx`, `escrow.lx`, `batches.lx`, `rebates.lx`, `adjustments.lx`, `sweeps.lx`) wired through `main.lx`.
`constitution.lx` is read-only and must not be modified.

## Commands
- Static verification: `skylang check main.lx`
- Build server artifact: `skylang build main.lx --out dist`
- Smoke test (against running server): `node tests/test_base.cjs`
- Start built server: `node start.cjs`
