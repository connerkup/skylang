# Closed-loop Y0 checkpoints (C1)

Companion to [`ROADMAP.md`](ROADMAP.md) / [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md).

**Native execute track (separate):** host-staged closed-loop still runs on Python LXBVM. Native AOT wedges **N1a–N3d** are witnessed; public attach entry **P2b** — [`load_frozen_driver_subject_native_words`](../src/language_x/bootstrap/ir_builder.py) — wraps frozen driver + subject → native print-words. See [`NATIVE_CLOSED_LOOP_SCOUT.md`](NATIVE_CLOSED_LOOP_SCOUT.md) · ladder: [`tooling/native_lxb_ladder/`](../tooling/native_lxb_ladder/).

## Definition

**Closed-loop `.ly`:** host-clay subject text is carried as LXB `static_data` (char-word + NUL), **parsed in Y**, and compiled by `y0_codegen` to words that **bit-match** `clay_to_ir` → `y0c`. The Python harness may still *stage* a frozen parse+codegen driver image and plant pack_base / entry_fid; the claim is about replacing `clay_to_ir` for that file’s IR.

Still **not** claimed: zero-Python / throw away the host / full Loom-in-Y. **Floor 11 declared subset** sealed (see below).

## Checkpoints

| ID | Status | Pass predicate |
|---|---|---|
| **C1a** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge.ly`](../bootstrap/y0/closed_loop_wedge.ly) (f0 + `main`, typed params, `//` comments) same-bytes Y-parse → module compile == `clay_to_ir` words (`test_closed_loop_wedge_ly_bytes_match_clay_to_ir`) |
| **C1b** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1b.ly`](../bootstrap/y0/closed_loop_wedge_c1b.ly): host-clay `match` with literal **0/1** arms → `If` (same desugar as `clay_to_ir`), same-bytes witness (`test_closed_loop_wedge_c1b_match_ly_bytes_match_clay_to_ir`) |
| **C1c** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1c.ly`](../bootstrap/y0/closed_loop_wedge_c1c.ly): `peek(base, lit)` → `Peek`, same-bytes (`test_closed_loop_wedge_c1c_peek_ly_bytes_match_clay_to_ir`) |
| **C1d** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1d.ly`](../bootstrap/y0/closed_loop_wedge_c1d.ly): `poke`+`peek`, same-bytes (`test_closed_loop_wedge_c1d_poke_ly_bytes_match_clay_to_ir`) |
| **C1e** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1e.ly`](../bootstrap/y0/closed_loop_wedge_c1e.ly): skip `type`; fixed `Num(v0)`/`Add(l0,r0)` match → Peek/tag `If`; poke-planted heap (`test_closed_loop_wedge_c1e_adt_match_ly_bytes_match_clay_to_ir`) |
| **C1f** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1f.ly`](../bootstrap/y0/closed_loop_wedge_c1f.ly): named binders `pc`/`e`/`_p` → same `Arg`/`Var`/`Let` slots as `clay_to_ir` (`test_closed_loop_wedge_c1f_binders_ly_bytes_match_clay_to_ir`) |
| **C1g** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1g.ly`](../bootstrap/y0/closed_loop_wedge_c1g.ly): `print(enc_i(op, rd, rs, imm))` with literal regs → `Print`/`EncI` name-join, same-bytes (`test_closed_loop_wedge_c1g_print_enci_ly_bytes_match_clay_to_ir`) |
| **C1h** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1h.ly`](../bootstrap/y0/closed_loop_wedge_c1h.ly): one dynamic `enc_i` rd **or** rs → `Eq`/`If` ladder (regs 0..12), same-bytes (`test_closed_loop_wedge_c1h_enci_ladder_ly_bytes_match_clay_to_ir`) |
| **C1i+C1j** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1ij.ly`](../bootstrap/y0/closed_loop_wedge_c1ij.ly): skip param annots `:Expr`/`:Ctx`/`:Prog`/`:Fns`; explicit `Num`/`Add` ctor calls → codegen dual (not Num@0→HNum), same-bytes (`test_closed_loop_wedge_c1ij_annots_dual_ctors_ly_bytes_match_clay_to_ir`) |
| **C1k** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1k.ly`](../bootstrap/y0/closed_loop_wedge_c1k.ly): hardwired `Fnil`/`Fcons` tags; match → Peek/tag `If`/`Let`; poke-planted heap (`test_closed_loop_wedge_c1k_adt_match_ly_bytes_match_clay_to_ir`) |
| **C1l** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1l.ly`](../bootstrap/y0/closed_loop_wedge_c1l.ly): dual Expr match subset Num…Call3/Peek/Poke/Print/EncI/EncR (~18 ctors); same-bytes (`test_closed_loop_wedge_c1l_dual_expr_match_ly_bytes_match_clay_to_ir`) |
| **C1m1** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1m1.ly`](../bootstrap/y0/closed_loop_wedge_c1m1.ly): H* match subset HNum…HCall3/HPeek/HPoke/HPrint/HEncI/HEncR (wedge-local tags 0..17); poke-planted subject; same-bytes (`test_closed_loop_wedge_c1m1_hstar_match_ly_bytes_match_clay_to_ir`) |
| **C1m2** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1m2.ly`](../bootstrap/y0/closed_loop_wedge_c1m2.ly): HH* match subset HHNum…HHCall3/HHPeek/HHPoke/HHPrint/HHEncI/HHEncR (wedge-local tags 0..17); poke-planted subject; same-bytes (`test_closed_loop_wedge_c1m2_hh_match_ly_bytes_match_clay_to_ir`) |
| **C1n** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1n.ly`](../bootstrap/y0/closed_loop_wedge_c1n.ly): named fn decl-order fids + z-prefix `zero()` call; same-bytes (`test_closed_loop_wedge_c1n_named_fns_ly_bytes_match_clay_to_ir`) |
| **C1o** | **Landed** | Declared contiguous slice [`../bootstrap/y0/closed_loop_wedge_c1o_slice.ly`](../bootstrap/y0/closed_loop_wedge_c1o_slice.ly): `y0_codegen.ly` emit_num…emit_reg_move + main harness; same-bytes (`test_closed_loop_wedge_c1o_slice_ly_bytes_match_clay_to_ir`) |
| **C1p** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1p.ly`](../bootstrap/y0/closed_loop_wedge_c1p.ly): named let binder `v` (not legacy `v0`); same-bytes (`test_closed_loop_wedge_c1p_let_v_ly_bytes_match_clay_to_ir`) |
| **C1q** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1q.ly`](../bootstrap/y0/closed_loop_wedge_c1q.ly): hardwired Fn/Ctx/Prog match `F`/`C`/`P`/`M` → Peek/tag `If`; same-bytes (`test_closed_loop_wedge_c1q_fn_ctx_prog_match_ly_bytes_match_clay_to_ir`) |
| **C1r** | **Landed** | Declared wedge [`../bootstrap/y0/closed_loop_wedge_c1r.ly`](../bootstrap/y0/closed_loop_wedge_c1r.ly): `a0` match binder + `HFnil` nf=0 + param `a2`→Arg(1); same-bytes (`test_closed_loop_wedge_c1r_a_star_hfnil_ly_bytes_match_clay_to_ir`) |
| **C1** | **Landed** | Full [`../bootstrap/y0/y0_codegen.ly`](../bootstrap/y0/y0_codegen.ly) same-bytes (**30938** words). Frozen driver (**C1w**); **C1x** baked pack_base + entry_fid header; chars in static_data; **src_end / ctor / fn-reg Y-scanned (C1u/C1t/C1s)**. |
| **C1s** | **Landed** | Fn-name→fid registry filled by Y `scan_fn_registry` (scratch@4600); host no longer plants it. Forward-call wedge [`../bootstrap/y0/closed_loop_wedge_c1s.ly`](../bootstrap/y0/closed_loop_wedge_c1s.ly) (**88** words; `test_closed_loop_wedge_c1s_fn_reg_scan_ly_bytes_match_clay_to_ir`). C1 still **30938**. |
| **C1t** | **Landed** | Expr ctor table + `y0cg_mode` filled by Y `scan_ctor_table` (scratch@2000/1960); host no longer plants them. Dual-surface gate (`| HNum(` + `| Num(`). Wedge [`../bootstrap/y0/closed_loop_wedge_c1t.ly`](../bootstrap/y0/closed_loop_wedge_c1t.ly) (**82** words). C1 still **30938**. |
| **C1u** | **Landed** | `src_end` via Y chunked NUL-scan (`init_parse_planted`); no `plant_parse_src_end`. Wedge [`../bootstrap/y0/closed_loop_wedge_c1u.ly`](../bootstrap/y0/closed_loop_wedge_c1u.ly) (**82** words). C1 still **30938**. |
| **C1v** | **Landed** | Subject ASCII as LXB `static_data` (char-word + NUL); no post-load `plant_ascii_char_words`. (Superseded for pack_base plant by **C1x**.) Wedge [`../bootstrap/y0/closed_loop_wedge_c1v.ly`](../bootstrap/y0/closed_loop_wedge_c1v.ly) (**82** words). |
| **C1w** | **Landed** | Frozen parse+codegen driver LXB ([`../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb`](../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb)); no per-run `parse_clay`/`compile_to_bytecode`. Wedge [`../bootstrap/y0/closed_loop_wedge_c1w.ly`](../bootstrap/y0/closed_loop_wedge_c1w.ly) (**82** words). |
| **C1x** | **Landed** | Bake `pack_base` into driver (`baked_pack_base` via `k25000` chain); `static_data` = `entry_fid` || chars || NUL. No runtime scratch+24/+32 plants. Wedge [`../bootstrap/y0/closed_loop_wedge_c1x.ly`](../bootstrap/y0/closed_loop_wedge_c1x.ly) (**82** words). C1 still **30938**. |

## C1a honesty bounds

- `main` maps to **fid 1** (wedge shape is exactly `f0` then `main`).
- Optional `: Int` param annotations only (not full type grammar).
- `//` line comments skipped in `skip_ws`.
- Host still builds the parse+codegen driver via `parse_clay` / bytecode (H0 staging).

## C1b honesty bounds

- Literal `match` only: exactly two arms, patterns `0` and `1` (any order) → `If(cond, then_1, else_0)`.
- Still not full `y0_codegen.ly`; host staging unchanged.

## C1c honesty bounds

- `peek(<expr>, <lit>)` only; off ladder **0/8/16/24/32/40** (clay_to_ir requires Peek off immediates).
- **Join mechanism (host-staged):** concatenated parse+codegen uses a flat constructor-name → tag registry (**last wins**). Parse writes `Peek(...)` / `Num(...)` by **name**; those bind to codegen **dual** tags (`Peek`@26, `Num`@13, …), not to parse-local ordinals and **not** to `HPeek` (which emits a different path). Padding parse tags to `HPeek` would **not** bit-match `clay_to_ir(Peek)`.

## C1d honesty bounds

- `poke(<expr>, <lit>, <expr>)` with the same off ladder as peek; `let` binders are `v0`.. (not `_p`).
- Name-join to codegen dual `Poke` (same mechanism as C1c).

## C1e honesty bounds

- Leading `type ...` decls are **skipped** until `fn` (crude scan), not interpreted into a registry.
- Constructor `match` is a **fixed** Num-then-Add desugar (`Num(v0)` / `Add(l0, r0)` only) → same Peek/tag `If`/`Let` IR as `clay_to_ir`.
- Wedge **plants** the heap cell with `poke` instead of source `Num(...)` construction: under a subject ADT where `Num` is tag 0, `clay_to_ir` rewrites `Num(lit)` → `HNum`, which would **not** bit-match dual-`Num` construction under host-staged codegen.
- Still not a general ADT/`type` parser; full `y0_codegen.ly` closed-loop open.

## C1f honesty bounds

- Params/locals may use **any identifier** (not only `a0`/`v0`); ≤3 params and ≤3 locals per fn (thin lock).
- Binder env on parse scratch: name start+len recorded per fn; lookup checks **locals before params** (same order as `clay_to_ir`).
- Legacy `a0`/`v0` digit forms and `let v0 = …` still accepted.
- Wedge uses `pc`/`e` params and `_p` local; witness **61 words**. Still not `print`/`enc_i`/general ADT match.

## C1g honesty bounds

- `print(<expr>)` → `Print`; `enc_i(op, rd, rs, imm)` with **literal** `op`/`rd`/`rs` only (imm is any expr). Optional `enc_r(op, rd, rs, rt)` all literals.
- Name-join to codegen dual `Print`/`EncI`/`EncR` (same mechanism as C1c peek).
- Literal `op`/`rd`/`rs` only (dynamic rd/rs is C1h). Wedge witness **65 words**. Still not full `y0_codegen.ly` closed-loop.

## C1h honesty bounds

- One dynamic `enc_i` rd **or** rs (not both): `Eq`/`If` ladder over regs **0..12** (same desugar as `clay_to_ir` `_enc_i_*_ladder`).
- Dynamic reg is a binder ref (`Arg`/`Var`); literal op + the other two literal regs; `imm` any expr.
- Unrolled ladder helpers in parse (≤2 params); scratch **104/108** holds int op/rd|rs only (never Expr — binder scratch overlap).
- Wedge: `enc_i(17, 5, rs, 0)` + `print`; witness **285 words**. Still not full `y0_codegen.ly` closed-loop.

## C1i+C1j honesty bounds

- Param annots **`: Int`** (C1a) plus **`: Expr` / `: Ctx` / `: Prog` / `: Fns`** skipped after params (C1i); not full type grammar.
- Explicit source **`Num(lit)`** / **`Add(l, r)`** ctor calls lower to dual codegen **`Num`/`Add`** (name-join tags 13/14), **not** subject-ADT **`Num@0 → HNum`** (document vs dual path — see C1e).
- `clay_to_ir` builtin **`Num`/`Add`** calls match the same dual IR; ADT **`match`** still uses fixed Num/Add desugar (C1e).
- **`main` fid** = running max of prior explicit `fn fN` ids (not hardcoded 1 when helpers precede `main`).
- **`skip_until_fn`** requires word boundary after **`fn`** (avoids false stop on **`fns`** in type text).
- Wedge: `f0(:Expr match)` + `f1(:Ctx,:Prog,:Fns)` + `main(Add(Num,Num))`; witness **88 words**. Still not full `y0_codegen.ly` closed-loop.

## C1k honesty bounds

- Leading `type ...` decls still **skipped** until `fn` (C1e scan); **no** general ctor registry from source yet.
- **Hardwired Fns match:** first arm `Fnil()` tag **0**; second `Fcons(hd, tl)` tag **1** with Peek/Let binders (pattern `_` wildcard skips bind).
- Same Peek/tag `If`/`Let` desugar as `clay_to_ir` for this wedge; Num/Add fixed path (C1e) unchanged when first arm is not `Fnil`.
- Wedge: `type Fns` + `match fs { Fnil() => 0, Fcons(hd, tl) => 1 }`; poke-planted Fnil subject; witness **89 words**. Still not Prog/Ctx registry / full Expr ADT match / `y0_codegen.ly` closed-loop.

## C1l honesty bounds

- Leading `type ...` decls still **skipped** until `fn` (C1e scan); **no** general ctor registry from source yet.
- **Hardwired dual Expr match:** tags **0..17** for `Num`…`Call3`, `Peek`, `Poke`, `Print`, `EncI`, `EncR` in fixed decl order (must match wedge `type Expr` ordering).
- Multi-arm comma chain + `_` wildcard binders; pattern scratch slots 264/272/280/288 (≤4 fields per arm).
- Same Peek/tag `If`/`Let` desugar as `clay_to_ir`; Fns Fnil/Fcons path (C1k) and literal 0/1 match (C1b) unchanged.
- Wedge: seven dual Expr arms + `main(Num(42))`; witness **160 words**. Still not H*/HH* match arms / full `y0_codegen.ly` closed-loop.

## C1m1 honesty bounds

- Leading `type ...` decls still **skipped** until `fn` (C1e scan); **no** general ctor registry from source yet.
- **Hardwired H* match:** wedge-local tags **0..17** for `HNum`…`HCall3` then `HPeek`/`HPrint`/`HEncI`/`HEncR`/`HPoke` in declared `type Expr` order (not y0_codegen global tags 30/62 — `clay_to_ir` uses wedge ADT ordinals).
- `HNum`…`HCall3` name suffix reuses dual tag detector on bytes after leading `H`; `HPeek`/`HPoke`/`HPrint`/`HEncI`/`HEncR` remapped to wedge tags 13..17 with field-count overrides where dual tag numbers diverge (e.g. tag 14 = `HPrint`/1 field, tag 15 = `HEncI`/4 fields).
- Multi-arm comma chain + `_` wildcard binders; same Peek/tag `If`/`Let` desugar as `clay_to_ir`; dual Expr path (C1l) and Fns path (C1k) unchanged.
- Wedge: seven H* arms + poke-planted `HNum` subject; witness **180 words**. Still not HH* tower / full `y0_codegen.ly` closed-loop.

## C1m2 honesty bounds

- Leading `type ...` decls still **skipped** until `fn` (C1e scan); **no** general ctor registry from source yet.
- **Hardwired HH* match:** wedge-local tags **0..17** for `HHNum`…`HHCall3` then `HHPeek`/`HHPrint`/`HHEncI`/`HHEncR`/`HHPoke` in declared `type Expr` order (same scheme as C1m1 with double-`H` prefix detect: `sk`=8 vs 16).
- `HHNum`…`HHCall3` name suffix reuses dual tag detector after skipping `HH`; `HHPeek`/`HHPoke`/`HHPrint`/`HHEncI`/`HHEncR` remapped to wedge tags 13..17 with field-count overrides (shared `hstar_nfields` with C1m1).
- Multi-arm comma chain + `_` wildcard binders; same Peek/tag `If`/`Let` desugar as `clay_to_ir`; H* path (C1m1) and dual Expr path (C1l) unchanged.
- Wedge: seven HH* arms + poke-planted `HHNum` subject; witness **180 words**. Still not HHH* tower / Prog/Ctx/HF* match / full `y0_codegen.ly` closed-loop.

## C1n honesty bounds

- **Named fn decls:** `fn <ident>` (not only `fn fN`) get sequential fids by declaration order on scratch **136**; legacy `fn fN` + `main` → `fn_max` entry policy unchanged.
- **≤3 params / ≤3 locals** per fn (thin lock); **≤4 fns** per module (`make_m` entry band 0..3).
- **Calls:** z-prefix **`zero()`** only via `parse_prim2` z-hook + `parse_named_zero` (replaces dead `parse_p_reject` — **393** top-level fns, CALL-PC headroom). **`zone`/`ztriple`** declared in wedge for arity 1/3 witness but not called in source yet (no extra call helpers without breaking prior rungs).
- Wedge: `zero`/`zone`/`ztriple`/`main` → entry fid **3**; `main { return zero() + 20 + 22 }`; witness **65 words**. Still not general ident-call registry / full `y0_codegen.ly` closed-loop.

## C1o honesty bounds

- **Contiguous slice** of [`../bootstrap/y0/y0_codegen.ly`](../bootstrap/y0/y0_codegen.ly) lines emit_num…emit_reg_move (bytes match source); **`main { return 0 }` harness** appended (not in y0_codegen.ly) for module entry fid **3**.
- **`print_move_r5_from_rs(...)`** → `Call1(1, …)` via `p`/`r` dispatch (`_` after `print` distinguishes from `print(`); not a general fn-name registry yet.
- **`print`/`enc_i`/`peek`/`poke`** unchanged (C1c–C1g); z-prefix **`zero()`** unchanged (C1n).
- Witness: **315 words** (`test_closed_loop_wedge_c1o_slice_ly_bytes_match_clay_to_ir`). Rehearsal for full C1 (S11); still not zero-Python / Floor 11 / full `y0_codegen.ly` closed-loop.

## C1p honesty bounds

- **Named let binder `v`:** `let v = …` uses the named-binder path; legacy `v0`..`v9` only when a digit follows `v`.
- Host still stages parse+codegen; y0cg plant only when subject has dual-surface `| HNum(` **and** `| Num(` (C1m1 H*-only wedges must not enable mode).
- Companion parse fixes on the full-C1 climb (not separate wedge IDs): binder local1 when n==3; y0cg match arm continuation; `poke` vs `pop_*`; `enc_` vs `end_*`/`else_*`; ident length rewind before `skip_ws` in y0cg call-check; `init_parse_planted` + src@200000/scratch@600000/fnreg@4600 host↔LY agreement.
- Wedge: `f0`/`main` with `let v = e + 1`; witness **57 words**. Full `y0_codegen.ly` **parse** witnessed OK; compile same-bytes still open.

## C1q honesty bounds

- **Hardwired Fn/Ctx/Prog match** (one-char ctor names): `F` → tag **0** / 3 fields; `C` → tag **0** / 2 fields; `P` → tag **0** / 1 field; `M` → tag **1** / 2 fields (per-ADT ordinals, same as `clay_to_ir`).
- Path runs even when `y0cg_mode=0` (no planted Expr ctor table); prior dual/H* dispatch rejected `F`/`C`/`P`/`M` with assert **12**.
- Leading `type ...` still **skipped** until `fn` (C1e); not a general ADT registry from source.
- Wedge: `f0`/`f1`/`f2`/`main` with poke-planted tag-0 cell; witness **213 words**. Still not full `y0_codegen.ly` closed-loop / zero-Python / Floor 11.

## C1r honesty bounds

- **`aN` binder fidelity:** legacy `a0`/`a1`/`a2` → `Arg(digit)` only when the name is **not** in the binder env; match locals (`Call1(fid, a0) => … a0`) and params (`a2` as 2nd param → `Arg(1)`) win via `binder_any_match`.
- **`HFnil` / nf=0:** `adt_expr_apply_binds` short-circuits on `nf==0` (prior fall-through to `apply_binds4` emitted +12 stale Peek words per nil arm — root of the size_* +27 mismatch).
- Pinpointed prior full-compile symptom: `SYS_ASSERT 12` on non-y0cg `F`/`C`/`P`/`M` match (C1q) and size_* word-diff (this rung); full `y0_codegen.ly` `compile_prog` still open (`SYS_ASSERT 12` after `emit_num`).
- Wedge witness **265 words**. Host still stages parse+codegen; not zero-Python / Floor 11.

## C1s honesty bounds

- **Peeled:** host `plant_y0cg_fn_registry`. Under `y0cg_mode`, Y `scan_fn_registry` walks planted subject line-by-line, records `fn <ident>` into scratch@4600 (same layout; chunked fuel to bound VM stack).
- Still planted (as of C1s): ASCII subject, `src_end`, Expr ctor table + `y0cg_mode`. Host still stages parse+codegen driver. **Superseded by C1t** for ctor/mode.
- Forward named calls need the full table before bodies parse — scan runs at `parse_module` start; `fn_reg_add_maybe` still no-ops in y0cg mode.
- Wedge: [`../bootstrap/y0/closed_loop_wedge_c1s.ly`](../bootstrap/y0/closed_loop_wedge_c1s.ly) — `early`→`later` forward call; entry fid **2**; **88** words.
- Not ctor-table peel / zero-Python / Floor 11.

## C1t honesty bounds

- **Peeled:** host `plant_y0cg_ctor_table` (scratch@2000 entries + mode@1960). Y `scan_ctor_table` detects dual-surface (`| HNum(` and `| Num(`), then fills `type Expr` variants in decl order (32-byte entries: name off/len/tag/nfields).
- C1m1 H*-only subjects do **not** enable mode (same gate as former host plant).
- `parse_module` runs ctor scan before fn-reg scan; `set_cur(0)` before `parse_fns`.
- Still planted (pre-C1v): ASCII subject (+ trailing NUL) at `src_region`. Host stages parse+codegen driver.
- Wedge: [`../bootstrap/y0/closed_loop_wedge_c1t.ly`](../bootstrap/y0/closed_loop_wedge_c1t.ly) — dual Num/HNum match; **82** words.
- Not ASCII peel / frozen driver / zero-Python. Floor 11 declared subset is separate (below). **`src_end` peel = C1u; ASCII peel = C1v.**

## C1u honesty bounds

- **Peeled:** host `plant_parse_src_end` (scratch+8 length poke). Y `init_parse_planted` chunked-NUL-scans subject (`scan_src_end_coarse` stride 4096 + fine step 8).
- Char-by-char recursion rejected: deep CALL stack grows into subject memory and false-NUL truncates.
- Wedge: [`../bootstrap/y0/closed_loop_wedge_c1u.ly`](../bootstrap/y0/closed_loop_wedge_c1u.ly) — **82** words. C1 still **30938**.
- Not frozen driver / zero-Python. ASCII post-load plant peeled separately as **C1v**.

## C1v honesty bounds

- **Peeled:** post-load `plant_ascii_char_words` on the module pipeline. Subject char-word blob (+NUL) is LXB `static_data` loaded with the driver image.
- **Still planted:** pack_base (LXB static_data address) at scratch+24 — Y cannot know code size without that thin poke.
- `init_parse_planted` reads pack_base, asserts nonzero, NUL-scans end (C1u).
- Expr-eval / Floor 11 harnesses may still call `plant_ascii_char_words` at `Y0_PARSE_SRC_BASE`.
- Wedge: [`../bootstrap/y0/closed_loop_wedge_c1v.ly`](../bootstrap/y0/closed_loop_wedge_c1v.ly) — **82** words. C1 still **30938**.
- Not frozen/retired host driver / zero-Python / “no host involvement with subject bytes.” **Driver freeze = C1w.**

## C1w honesty bounds

- **Peeled:** per-run host `parse_clay` + `compile_to_bytecode` of the parse+codegen driver. Runtime loads [`../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb`](../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb).
- **Still host:** build/rebuild of that artifact (`tooling/build_module_closed_loop_driver.py`); plant pack_base (scratch+24) + entry_fid (scratch+32); attach subject `static_data`; Python LXBVM.
- Entry fid cannot be baked into a single frozen image (wedges use 1; full C1 uses 235) — planted instead.
- Rebuild required when `y0_parse_expr.ly` / `y0_parse_c1.ly` / `y0_codegen.ly` change (meta records source sha256).
- Wedge: [`../bootstrap/y0/closed_loop_wedge_c1w.ly`](../bootstrap/y0/closed_loop_wedge_c1w.ly) — **82** words. C1 still **30938**.
- Not zero-Python / non-Python LXBVM / “host gone.” Distinct from plant-driver S1==S0 (IR plant corridor, not `.ly` text parse). **Scratch plants peeled as C1x.**

## C1x honesty bounds

- **Peeled:** runtime `plant_parse_pack_base` (scratch+24) and `plant_parse_entry_fid` (scratch+32).
- **Bake:** `baked_pack_base()` = `6*k25000() + rem` (LOAD_IMM is signed 16-bit; no raw 60000 immediates). Fixed-point at driver build.
- **Header:** `static_data` word0 = `entry_fid`; char-words start at `pack_base+8`; trailing NUL; Y NUL-scans end (C1u).
- Host still builds frozen LXB and attaches subject `static_data` bytes.
- Wedge: [`../bootstrap/y0/closed_loop_wedge_c1x.ly`](../bootstrap/y0/closed_loop_wedge_c1x.ly) — **82** words. C1 still **30938**.
- Not zero-Python / non-Python LXBVM.

## Floor audit (2026-08-11)

Witnessed green on local aarch64 (wedges) / flex (full C1 as gated):

| Band | Status | Notes |
|---|---|---|
| C1a–C1r surface wedges | Landed | 18 wedges + tests; same-bytes vs `clay_to_ir` |
| C1s–C1x peels | Landed | fn-reg, ctor, src_end, LXB ASCII, frozen driver, baked pack_base/entry header |
| Full C1 | Landed | **30938** words |
| Floor 11 F11a–d | Landed declared subset | Host Lark fingerprint join; F11 harness still `plant_ascii` |
| Call3 corridor / plant S1==S0 | Landed (separate) | Frozen codegen seeds; **not** closed-loop `.ly` text |
| H0 install / H4 zero-Python | H0 yes / H4 no | Unchanged |

**Drift fixed this seal:** CLOSED_LOOP definition updated for C1v static_data (was “planted as bytes”). No missing wedge tests vs files.

## Floor 11 entry criteria (after C1t)

Y0 closed-loop corridor was load-bearing enough to start Floor 11 wedges when:

- C1a–C1t + full C1 (**30938**) stay green
- Ctor table + fn registry are Y-scanned (no host plants for those)
- ASCII / host driver staging remain **by design** for F11 LX text plant (`src_end` later peeled as C1u; module ASCII as C1v)

## Floor 11 seal (declared subset)

**Landed:** thin LX-in-Y over a declared surface; host-oracle fingerprint join.

| ID | Pass predicate |
|---|---|
| **F11a** | `system Ident { }` |
| **F11b** | + empty `entity Ident { }` |
| **F11c** | + `contract Ident() { onExecute { } }` |
| **F11d** | + `seam Ident { onRun { } }` + `import patch Ident { code STRING }` |
| **F11** | Declared subset sealed; stub `Num(42)` path retired |

- Parser: [`../bootstrap/y0/lx_parser.ly`](../bootstrap/y0/lx_parser.ly) — fingerprint `name_len + 100*e + 1000*c + 10000*s + 100000*p`
- Wedges: `closed_loop_wedge_f11a.ly` … `f11d.ly`
- Witness: [`../tests/test_lx_in_y_self_host.py`](../tests/test_lx_in_y_self_host.py) (host Lark `parse_source` vs Y `parse_lx_fingerprint`)
- Still host-staged: LX ASCII plant for F11 harness + host-compiled driver (module C1 path uses LXB static_data / C1v)
- **Not claimed:** full `language_x.lark`, fabrics/views/stitches/guarantees, progressive typing, NL→LX, Forge-in-Y, zero-Python / **H4**
