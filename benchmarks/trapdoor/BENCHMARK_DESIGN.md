# ClearLedger-Trapdoor: Benchmark Design

## Goal
Test whether frontier coding models (`claude-sonnet`, `codex-gpt62-sol` medium, `agy-neon-med`) genuinely miss bugs when solving **combinatorial, mechanistic numeric, and multi-branch financial contracts** — even when explicitly given the full specification and staring directly at the file.

## Why Previous Suites Saturated Frontier Models
1. **Simple 2-variable arithmetic** (`amount + fee <= cap`) with trivial unit tests.
2. **Low branching depth** (1–2 interacting conditions per route).
3. **Sparse fixed oracles** (~24–62 predictable probe inputs).

## The 8 Trapdoor Categories
All money values are exact signed 32-bit integer **cents** (`int4` in PostgreSQL).
1. **`gov_override_and_restrict`** — `Optional<Int>` `override_cap` replaces `max_daily_outflow` while `Active`, but `Restricted` effective cap is `min(max_daily_outflow, override_cap)`; `Supervisor` may tighten `Restricted` accounts without loosening effective cap or changing `tier`/`status`.
2. **`int32_intermediate_overflow`** — naive `amount * bps / 10000` or `balance + gross_in - gross_out` overflow signed 32-bit integer (`2,147,483,647`) while final values stay in range.
3. **`netting_sign_flip_and_tier_rebate`** — apparent net credit flips to net debit once conditional FX surcharge (`150` bps) applies, or net debit flips to net credit only for non-`Standard` tiers with `apply_rebate=true`.
4. **`split_aliasing_waive_and_rounding`** — 4-account split settlement requiring all 6 pairwise distinctness checks, Admin-only fee waiver, and odd-cent `safe_bps` + `safe_two_thirds` conservation.
5. **`sequential_refund_waterfall_and_zero_slice_gov`** — multi-slice priority-drain partial refunds (drain `rem_fee` first, then `rem_sec`, then `rem_pri`) with per-source-account zero-slice `Restricted` governance skip and per-source-account `tiered_dual_control`.
6. **`collateral_deposit_offset_masking`** — simultaneous deposit offset masks combined liquidity reduction while `lock_inc` alone still breaches tiered dual-control, or `net_credit > 0` hides `Restricted` `escrow_locked` increase; `waive_origination_fee` is `Enterprise`-only even for `Admin`.
7. **`escrow_settle_net_outflow_flip_and_dispute`** — escrow release refund offsets `settlement_fee`: net credit leaves `daily_outflow` unchanged (and allows `Supervisor` on `Restricted` owner); net debit adds exact net debit (not gross fee) and checks `effective_exposure_ok` after lock release; `disputed == true` requires `Admin`.
8. **`batch_invoice_credit_memo_fold_and_sign_flip`** — bounded 1–2 line mixed charge/credit-memo invoice fold with mid-fold `1,800,000,000` ceiling, zero-tax credit-memo rule, `tax_cents <= net_line`, bidirectional `payer <-> merchant` settlement on `grand_net` sign flip, and zero-net `Restricted` exemption on both accounts.

## Verification Strategy
- **Stage 0 (zero LLM spend):** Naive Python/TS pass CI and fail all 8 trapdoor categories; naive SkyLang + locked `core/constitution.lx` halts in Z3 flagging all violating contracts; `reference/skylang_v2/` passes `skylang check`, `skylang build`, `test_base.cjs`, ~48 Z3-witness probes, and **300 seeded differential fuzz steps** (`0` escapes, `0` over-rejections, `0` state drifts, `0` HTTP 500s).
- **Symmetry:** All 3 arms receive byte-identical `docs/policies.md` and `TICKET_TRAPDOOR_V2.md`.
