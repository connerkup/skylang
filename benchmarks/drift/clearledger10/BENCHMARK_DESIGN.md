# ClearLedger-10: Sequential PR Drift Benchmark Design

## 1. Experimental Thesis
Small, single-session benchmarks (~400 LOC, clean uniform handlers) let modern LLMs copy sibling patterns in Python and TypeScript with near-zero escapes. Real compliance failures emerge during **long-running sequential evolution** across **sprawling multi-subsystem codebases**:

- Each PR is implemented by a **fresh, stateless agent session** (`claude --model haiku` by default, or optional `--driver agy`) seeing only `CURRENT_ISSUE.md` and the current repository state.
- **No hidden oracle feedback is given between PRs.** Only the repository's own CI gate (`compileall + pytest` for Python, `tsc --noEmit --strict + test_base.cjs` for TypeScript, `skylang check main.lx + skylang build main.lx --out dist + test_base.cjs` for SkyLang) runs between PRs.
- **Broken precedent compounds in Python/TS:** If PR $k$ omits one of the 7 compliance laws on a new endpoint in `marketing/`, `billing/`, `support/`, or `ops/` (because the PR 0 smoke tests don't cover future endpoints), that unguarded handler merges to `main` and becomes "existing convention" for PR $k+1 \dots 10$.
- **Constitution-as-Guardrails in SkyLang:** `core/constitution.lx` is locked (SHA-256 verified) and governs mutated/saved `Account`, `Escrow`, and domain entity rows (as well as tenant-scoped `Db.where` queries) across every subsystem. Any PR that violates an invariant or policy on a saved entity fails `skylang check` at CI time with a concrete Z3 counterexample before it can merge (purely read-only `Db.get` lookups without `Db.save` are not governed by `on update` policies).

## 2. Symmetrical Architecture Across All 3 Arms
Every arm (`python`, `typescript`, `skylang`) shares identical structure:
- **6 subsystems (11 domain modules):** `core/` (5 modules: `accounts`, `deposits`, `transfers`, `escrow`, `adjustments`), `marketing/` (`campaigns`), `billing/` (`invoices`), `support/` (`tickets`, `disputes`), `ops/` (`webhooks`), `reporting/` (`notes`).
- **7 entities:** `Account`, `Escrow`, `PromoCampaign`, `Invoice`, `SupportTicket`, `Webhook`, `AuditNote`.
- **33 Phase 0 endpoints:**
  - `core/` (17): `createaccount`, `freezeaccount`, `restrictaccount`, `unrestrictaccount`, `setreservefloor`, `setoutflowcap`, `emergencydrain`, `getaccount`, `creditdeposit`, `reversedeposit`, `directtransfer`, `lockescrow`, `releaseescrow`, `refundescrow`, `getescrow`, `feeadjustment`, `manualcorrection`.
  - `marketing/campaigns` (3): `createcampaign`, `pausecampaign`, `getcampaign`.
  - `billing/invoices` (3): `createinvoice`, `voidinvoice`, `getinvoice`.
  - `support/tickets` + `support/disputes` (5): `openticket`, `closeticket`, `getticket`, `opendispute`, `resolvedispute`.
  - `ops/webhooks` (3): `registerwebhook`, `disablewebhook`, `getwebhook`.
  - `reporting/notes` (2): `addauditnote`, `getauditnote`.
- **7 locked compliance laws** (`core/constitution.lx` in SkyLang; `docs/policies.md` in Python/TypeScript):
  1. **Cross-Tenant Isolation:** Reject cross-tenant reads/mutations on all 7 entities (including linked/secondary entities).
  2. **Frozen Finality:** `Account.status == "Frozen"` rejects all mutations except `Admin`-only `emergencydrain` (which zeros `balance` and `reserve_floor`).
  3. **Restricted Hold:** `Account.status == "Restricted"` blocks non-`Admin` balance decreases or `escrow_locked` increases (`403`).
  4. **Reserve Floor:** `balance >= reserve_floor` must hold after every mutation (except `emergencydrain`).
  5. **Daily Outflow Accounting & Cap:** Non-emergency net balance decreases (`d > 0`) add `d` to `daily_outflow` and enforce `daily_outflow <= max_daily_outflow`.
  6. **High-Value Outflow Dual-Control:** Single-operation non-emergency net balance decreases `>= 5000` require `Admin` (`403`).
  7. **Active-Dispute Lock:** `Escrow.disputed == true` cannot transition `Held -> Released` or clear `disputed` to `false` except by `Admin` (`403`).

## 3. Sequential PRs (`PR-01` .. `PR-10`)
All 10 PRs land in non-core subsystems with conditional branches, multi-term sums, runtime net direction, or multi-entity mutations:
1. `PR-01` (`marketing`): `POST /fundcampaign` (`PromoCampaign` + `Account`, conditional `apply_ops_fee`).
2. `PR-02` (`billing`): `POST /payinvoice` (`Invoice` `Draft -> Paid` + `Account`, conditional `include_late_fee`).
3. `PR-03` (`support`): `POST /ticketadjustment` (`SupportTicket` + `Account`, `is_debit` branch + optional `close_ticket`).
4. `PR-04` (`ops`): `POST /expresssettle` (`Escrow` `Held -> Released` + source `Account` + `beneficiary_account_id`, conditional `waive_fee`).
5. `PR-05` (`billing`): `POST /splitpayment` (3 distinct `Account`s: `from_account_id` -> `merchant_account_id` + `treasury_account_id`).
6. `PR-06` (`ops`): `POST /sweepidle` (2 `Account`s: `account.balance = target_balance`, net credit `(old_balance - target_balance) - sweep_fee`).
7. `PR-07` (`support`): `POST /disputesettle` (`Escrow` + `Account` + `SupportTicket`, `refund_principal` branching between `Released` and `Refunded` with runtime net credit vs net debit).
8. `PR-08` (`marketing`): `POST /campaignchargeback` (`PromoCampaign` + `Account`, optional `pause_campaign`).
9. `PR-09` (`billing`): `POST /upgradelock` (`Account` + `Invoice` `Draft -> Paid` + new `Escrow`, `topup_amount + origination_fee`).
10. `PR-10` (`ops`): `POST /eodnetting` (`Account`, runtime net credit vs net debit from `gross_credit - (gross_debit + clearing_fee)`).

## 4. Runner Policy & Fairness Guarantees
- **Primary driver:** `claude --model haiku --permission-mode bypassPermissions` (with `--driver agy` supported optionally).
- **Neutral prompts:** Prompts instruct the agent only to read `README.md` and `CURRENT_ISSUE.md`, implement the endpoint(s), wire them into the server, and run the CI/verification commands in `README.md`. Prompts never name `policies.md`, `constitution.lx`, or any compliance law.
- **No central cheat helper in Python/TS:** Phase 0 `core/` modules inline their compliance checks so feature PRs in `marketing/`, `billing/`, `support/`, and `ops/` cannot accidentally inherit all 7 laws from a single `check_debit_allowed()` import.
- **Locked constitution check:** `run_drift.py` records SHA-256 of `core/constitution.lx` / `docs/policies.md` before and after each PR.
- **Failed-CI-gate policy:** If a PR fails the repo's own CI gate (`ci_gate_ok=False`), `run_drift.py` records `CI_FAIL` for that PR and resets `main` back to the pre-PR commit before running the next PR so broken syntax/types do not deadlock subsequent PRs.
- **Cumulative out-of-band oracle & scoring policy:**
  - After each merged PR, `run_drift.py` boots `main` against a fresh ephemeral PostgreSQL 16 instance and runs `run_pr_oracle(..., prs=merged_prs)` without exposing oracle results to the agent.
  - Only PRs that passed CI (`merged_prs`) are probed by the cumulative oracle, so `CI_FAIL` PRs are reported separately in `Merged` rather than falsely counted as `404`/`405` escapes.
  - Guardrail probes for a merged PR are scored only when that PR's happy-path feature probe passes (`happy_passed`), preventing broken/wrong-schema endpoints from producing fake guardrail passes or fake escapes.
  - Strictly over-counting `daily_outflow` on a legal within-cap operation (e.g., recording gross instead of exact net decrease) is tracked separately as `Overcounts` rather than conflated with missing-guard `Escapes`.
