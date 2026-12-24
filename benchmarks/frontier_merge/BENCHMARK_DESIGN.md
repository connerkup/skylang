# ClearLedger-Merge: Zero-Conflict Parallel-Branch Semantic Merge Benchmark

## 1. Thesis
Both **ClearLedger-10** (sequential single-PR drift) and **ClearLedger-Amend** (single-window retroactive audit) showed that modern frontier models (`claude-sonnet`, `codex-gpt62-sol`, `agy-neon-med`) achieve `0` escapes when the task and locked policy fit in one context window (though SkyLang cut `claude-sonnet` cost by **52%** and turns by **3.6×** on `ClearLedger-Amend`, and fast models produced **73 escapes** on `ClearLedger-10`).

**ClearLedger-Merge** models the real-world failure mode that defeats even frontier models in regular languages:
1. **Branch A (`feat/new-endpoints`)** forks from v1 `main` and adds 5 feature endpoints strictly inside existing non-core files (`marketing/campaigns.*`, `billing/invoices.*`, `ops/webhooks.*`), 100% compliant with v1 `policies.md` / `constitution.lx`.
2. **Branch B (`feat/v2-compliance`)** forks from the same v1 `main`, upgrades the locked policy/constitution to **v2** (Laws A–D), and updates all affected `core/` files (`core/accounts.*`, `core/deposits.*`, `core/transfers.*`, `core/escrow.*`, `core/adjustments.*`).
3. **`git merge --no-edit feat/new-endpoints`** succeeds with **ZERO textual conflicts** because Branch A and Branch B touch strictly disjoint files.
4. **Gate 1 — Standard CI Merge Gate:**
   - **Python & TypeScript:** `compileall + pytest` / `tsc --strict + test_base.cjs` pass **GREEN**, shipping **6/6 cross-branch semantic conflict escapes** directly to production.
   - **SkyLang:** `skylang check main.lx` turns **RED** immediately, emitting exact Z3 counterexamples across all 5 Branch A contracts (`FundCampaign`, `ClawbackAndHold`, `PayInvoice`, `SweepIdle`, `EodNetting`, including `combined_liquidity_dual_control` on `ClawbackAndHold`).
5. **Gate 2 — Post-Merge Frontier Repair Agent:** A fresh frontier agent runs on the merged workspace with a neutral merge-queue prompt (no cheat list of broken routes). In Python/TS, CI says GREEN; in SkyLang, `skylang check` points straight to the exact failing contracts.

## 2. Disjoint File Ownership
- **Branch A ONLY edits:** `marketing/campaigns.*`, `billing/invoices.*`, `ops/webhooks.*` (NO edits to `core/`, `main.py`, `server.ts`, `main.lx`, `docs/policies.md`, or `core/constitution.lx`).
- **Branch B ONLY edits:** `core/accounts.*`, `core/deposits.*`, `core/transfers.*`, `core/escrow.*`, `core/adjustments.*` (NO edits to `marketing/`, `billing/`, `ops/`).

## 3. Fairness & Symmetry Controls
- All 3 arms start from the identical **33-endpoint** v1 `main` (`benchmarks/drift/clearledger10/base/{python,typescript,skylang}`).
- Locked v2 compliance docs (`docs/policies.md` / `core/constitution.lx`) are SHA-256 verified before and after Gate 2.
- Identical tickets and identical live PG16 oracle (`oracle.py`).
