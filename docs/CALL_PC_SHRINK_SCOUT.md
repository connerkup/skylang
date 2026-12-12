# CALL-PC shrink scout (Agent C)

**Date:** 2026-08-07  
**Baseline:** post M6g-B-n subject self-apply ~**32 517** words (~**251** headroom to int16 CALL 32768).  
**Measure:** `clay_to_ir_ctor(_heap_driver("let e = HHHHNumDyn(Add(Num(20), Num(22)))"))` → `emit_words_via_y0c(ir, max_steps=400_000_000)`; `len(subject)`.  
**Scope:** read-mostly on `bootstrap/y0/y0_heap.ly`. No H* rung merges. No Floor 11 / Forge / `lx_parser`.

---

## Status stamp (2026-08-08, flex reclaim)

**Live Call3 subject (flex, no Modal):** **31649** words (**+1119** headroom). Frozen `meta.json` still Call3 **32483** / plant **31810** until seed rebuild.

**Codegen reclaim landed:** alias delete `emit_hpeek_set` / `emit_hcall2_set`; `native_call1_fill`→`native_bin_fill`; `native_m`/`native_c`/`native_p` share `native_bin`/`native_tag1`; delete `emit_var`/`emit_arg`/`emit_bin_arith_right`/`compile_expr_stash`/`native_peek3`/`native_fnil_store`; **2026-08-08 flex:** nest/delete bin/eq/lt/var/arg forwarders, halloc nests, call-epilogue `print_call` nest, `emit_fns_after`/`size_fns_cons`/`pc_add_fn`.

**Still open / useful:** further deletes only if needed; EncIDyn both-rd+rs and shared `print_imm_rd` ladder grow subject — avoid. Hold Floor 11.

---

## Already spent (do not redo)

| Pattern | Status |
|--------|--------|
| HAdd/HSub → `emit_hbin2` | Done (wrappers remain; bodies shared) |
| HEq/HLt → `emit_hbin2` | Done |
| HF*/HHF*, HFnil*, assert*, poke* tagged packs | Done |
| HH*NumDyn / HPrint → `emit_hchild16` | Done |
| Duplicate `size_*` subject chain | Removed (M6g-B-c) |
| Nested `match` compile/size dispatch (not Call3 ladder) | Locked for CALL-PC |
| `size_dispatch` tags 19–33 fall into `size_dispatch_ge34` else/`size_hbin` | Already compressed (compile side still has full ge17 ladder) |

---

## Top 3 candidates

### 1. Inline delete tagged one-liner wrappers at `compile_dispatch*` — **est. ~500–900 words**

**Safe under current clay_to_ir** (Call3 with **literal** tag).

Single-return wrappers still each cost a subject fn + CALL target:

| Wrapper | Forward |
|---------|---------|
| `emit_hadd` / `emit_hsub` / `emit_heq` / `emit_hlt` | `emit_hbin2(e, pc, {1,2,5,6})` |
| `emit_hfcons` / `emit_hhfcons` | `emit_hbin2(e, pc, {1,39})` |
| `emit_hhnum_dyn` / `emit_hhhnum_dyn` / `emit_hhhhnum_dyn` / `emit_hprint` | `emit_hchild16(e, pc, {35,42,45,14})` |
| `emit_hfnil` / `emit_hhfnil` | `emit_hfnil_tag(pc, {0,38})` |
| `emit_hvar` / `emit_harg` / `emit_hcall0` | `emit_htag1(_, tag, pc)` |

**Approach for A:**

1. Change `compile_dispatch` / `compile_dispatch_ge17` / `compile_dispatch_ge34` arms to call the shared pack directly (`emit_hbin2(e, pc, 1)`, etc.).
2. Delete the wrapper fns.
3. Re-measure subject len; host-diff + thin self-apply regress.

**Risk:** Call2→Call3 at arms grows call sites slightly; net still win if wrappers die. Keep nested `match` (do not rebuild Call3 dispatch ladder).

---

### 2. clay_to_ir dynamic `enc_i` rd/rs → `push_reg` / `pop_reg` (+ finish A’s move helper) — **est. ~1.0–2.0k words**

**Largest remaining chunk; needs clay_to_ir + IR honesty first.**

Today heap has 9× `push_rN` + 10× `pop_rN` nearly identical to codegen’s:

```ly
fn push_reg(r: Int) { … enc_i(3, 12, r, 0) … }
fn pop_reg(r: Int)  { … enc_i(1, r, 12, 0) … }
```

**Approach for A:**

1. Widen `clay_to_ir` so `enc_i` rd/rs may be thin Expr (Arg/Var/Add…), not only literals — and ensure subject `emit_enci` / size path can emit those words (may already via dynamic imm-only; rd/rs are the gap).
2. Port codegen shape: `push_reg` / `pop_reg`; collapse `save_cross_call*` / `restore_cross_call*` toward codegen’s flatter form if locals allow.
3. Land `print_move_r5_from` (or fold into the same dynamic-rs move) **after** step 1.
4. Measure; expect the bulk of the reclaim here (prior pack-share shrink was ~1.6k).

**Risk:** EncI observational honesty — do not claim dynamic rd/rs until host-diff + self-apply agree. Coordinate with whoever owns `clay_to_ir.py` (not scout). Prefer this **before** more H* depth.

---

### 3. Alloc / meta-entry helper collapse — **est. ~250–600 words**

**Mostly safe under current clay_to_ir.**

| Merge | Detail |
|-------|--------|
| `print_halloc(n)` | `enc_i` **imm** is already dynamic in clay_to_ir. Replace `print_halloc16/24/32/40` with one `print_halloc(sz)`; call sites pass literals 16/24/32/40. |
| Alias alloc bodies | `print_hpoke_alloc` ≡ `print_hf_alloc_body` (identical). Keep one name. |
| Meta entries | `emit_hf`/`emit_hhf` → `emit_hf_tag(e, pc, tag)`; same for `emit_hassert*` → `emit_hassert_tag`; `emit_hpoke*` → `emit_hpoke_tag` (compile child + pack). Then dispatch Call3 with literal tag; delete 2–3-line duplicates. |
| Tiny dupe | `print_move_r7` ≡ `print_move_r7_r5` — delete one. |

**Approach for A:** land after or with candidate 1; low semantic risk; medium word reclaim.

---

## Explicit non-candidates / low yield

- **Native `emit_poke` ↔ `emit_hpoke_*`:** different machine sequences (in-place store vs heap cell); do not force-share.
- **`emit_add`/`emit_sub`:** only right-half insn differs; `enc_r` still literal-only → small win (~50–150w) unless dynamic `enc_r` op unlocks.
- **Flattening `emit_eq`/`emit_lt` tails or `emit_if_*` chains:** needed for ≤3 locals; merging often **increases** image.
- **Replacing nested dispatch `match` with Call3 ladder:** historically blows CALL-PC; keep nested match.
- **Deeper H\* / speculative rungs:** out of scout scope; headroom too thin (~251).

---

## Suggested order for Agent A

1. **Candidate 1** (wrapper delete) — no clay_to_ir change; quick reclaim; unblocks a few hundred words of headroom.
2. Decide **candidate 2** with clay_to_ir owner — if unlocked, do it next (largest).
3. **Candidate 3** anytime as glue; stack with 1.
4. Revert or park dirty `print_move_r5_from` until candidate 2’s clay_to_ir gate lands.

**Do not merge speculative H\* rungs** until headroom is clearly ample again (target: ≥1k words after shrink, matching post–B-h→B-i history).
