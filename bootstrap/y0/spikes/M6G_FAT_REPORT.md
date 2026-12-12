# M6g-B Spike B — Fat Y0 IR (Call4 wedge)

> **REJECTED PATH (2026-07-31).** User locked M6g-B **thin**: grow `y0_heap.ly`,
> no Call4 / IR fattening. Kept as historical spike only. See `M6G_THIN_REPORT.md`
> and branch `m6g-b-thin`.

**Branch:** `m6g-b-fat`  
**Date:** 2026-07-31  
**Scope:** Grow Y0 IR minimally so 4-parameter clay lowers through `clay_to_ir` → `y0_codegen` → y0c. No peek-form / Ctx-elim rewrite of `y0_codegen.ly`.

---

## What we did

### Survey (minimal IR deltas for literal `y0_codegen.ly`)

| Gap | Needed for literal codegen? | Spike action |
|-----|----------------------------|--------------|
| **Call4 / Arg(3)** | Yes — ~15 fns take 4 params (`emit_bin_*`, `emit_hbin2_e`, `lookup_pc_cons`, …) | **Implemented** |
| **>3 locals (r11+)** | Yes — emitters hold many simultaneous `let`s (`emit_call4_e` ≈ 32 bindings in source; IR `Let` chain needs >3 live `Var` slots) | Sketched only; `_fresh_slot` still caps at 3 |
| **Dynamic `enc_i` rd/rs** | Yes — `emit_var`, `emit_arg`, `pop_reg`, `emit_let_e` use `enc_i(op, rd, rs, imm)` with computed rd/rs | Sketched only; `clay_to_ir` requires int literals |
| **HC / HFnil / HFcons / HP / HM / HF** | Yes — `main` builds `P(...)` / `M(...)` / `C(...)` | Deferred — first error on full-file attempt is `unsupported ADT constructor 'P'` |
| **HCall3 / HCall4** | No for subject-expr path (H* tops at HCall2 for heap subject tags) | N/A |

Host bytecode **CALL already passes ≤4 args** (R1–R4); the missing piece was IR + emitter, not VM.

### Implemented wedge: Call4 + Arg(3)

1. **`bootstrap/y0/y0_codegen.ly`**
   - Added `Call4(fid, a0, a1, a2, a3)` to `Expr` ADT (tag 13; shifts `Peek`+ downstream tags by +1 — **reversible**, document if reverting).
   - `size_expr` for Call4: `+50` insn after last arg compile (vs Call3 `+42`).
   - `emit_call4_e`: 3× `push_reg(5)` staging, 4th arg via `r9`, pop to `r5/r6/r7`, `save_cross_call`, move to `r1..r4`, CALL, restore.
   - `Arg(i)` unchanged — `emit_arg` already does `rs = 1 + i`, so **Arg(3) → r4** with no emitter change.

2. **`src/language_x/bootstrap/clay_to_ir.py`**
   - Raise param cap **3 → 4**; emit `Call4(...)` for 4-arg user calls.
   - Error message updated for >4 params.

3. **`bootstrap/y0/ir.md`**
   - Call4 row, Arg(0..3), Call4 size, `r9` scratch note, status line.

4. **`tests/test_y0_bootstrap.py`**
   - `test_m6g_fat_call4_*` — `add4(a,b,c,d)` and Ctx-as-4th-arg toy run via y0c.
   - `test_m6g_y0_codegen_still_blocked_on_arity` — full codegen still fails (now on ADT/locals, not arity).

### Tests

```
test_m6g_fat_call4_lowers PASSED
test_m6g_fat_call4_runs_via_y0c PASSED  → 1+2+3+4 = 10
test_m6g_fat_call4_matches_host PASSED
test_m6g_fat_ctx_as_fourth_arg PASSED   → 10+20+30+40 = 100
test_m6g_y0_codegen_still_blocked_on_arity PASSED
Full suite: 42 passed (test_y0_bootstrap.py)
```

---

## Files touched

| File | Change |
|------|--------|
| `bootstrap/y0/y0_codegen.ly` | Call4 ADT, size, emitter |
| `bootstrap/y0/ir.md` | Tag table + sizes + status |
| `src/language_x/bootstrap/clay_to_ir.py` | 4-param / Call4 lowering |
| `tests/test_y0_bootstrap.py` | Fat wedge + updated blocker test |
| `bootstrap/y0/spikes/M6G_FAT_REPORT.md` | This report |

**Reversible:** Inserting Call4 at tag 13 renumbers `Peek`..`HCall2` by +1. Revert by removing Call4 variant and restoring tag table. No VM/ISA changes.

---

## Effort to finish full literal `y0_codegen` via this path

| Phase | Size | Why |
|-------|------|-----|
| Call4 wedge | **S** (done) | ~50 lines across 4 files; host CALL already 4-arg |
| Widen locals (r11–r14?) | **M** | `_fresh_slot`, `emit_var`, `save_cross_call`/`restore_cross_call`, `ir.md`; re-run size discipline |
| Dynamic EncI (Expr rd/rs or `EncIDyn`) | **M** | Touches `clay_to_ir`, `emit_enci_e`, size_expr; many codegen helpers |
| Prog module heap ctors (`P`/`M`/`F`/`Fnil`/`Fcons`/`C`) | **L** | New IR nodes or heap-tag mirrors + clay_to_ir ADT lowering |
| Integration + self-apply of full file | **L–XL** | ~790-line codegen + staging; debug PC/size drift |

**Overall: L** if Prog ctors reuse existing peek-at-heap patterns; **XL** if each Prog variant needs bespoke IR and dual emission paths.

---

## Remaining blockers (after Call4)

1. **Prog/Fn/Fns/Ctx constructors** — `clay_to_ir` rejects `P(...)`, `F(...)`, `C(...)`, etc. (`_adt_ctor_to_ir` subject-H* only).
2. **3 local slots** — `Y0 clay_to_ir supports at most 3 locals (r8..r10)`; trivial slices like `emit_var` fail once enc_i is fixed, because binding chains exceed slot reuse in practice.
3. **Static `enc_i`/`enc_r` operands** — computed `rd`/`rs` (`enc_i(17, rd, 5, 0)`, `enc_i(1, r, 12, 0)`) rejected at lower time.
4. **Tag renumber side effect** — Call4 at 13 shifts reference docs/tests that hardcode numeric tags (none found in tests; heap subject tags 0–11 unchanged).

Evidence (full file + main):

```
ClayToIRError: unsupported ADT constructor 'P' (M6g: subject Expr H* only; Prog/Fn/Fns/Ctx heap ctors deferred)
```

Evidence (per-helper):

```
emit_var  → enc_i rd must be an integer literal
emit_arg  → enc_i rs must be an integer literal
pop_reg   → enc_i rd must be an integer literal
```

---

## Scorecard (1 = best / lowest cost)

| Criterion | Score | Notes |
|-----------|------:|-------|
| Rewrite size | **2** | No peek-form rewrite; small additive IR |
| IR surface growth | **2** | +1 Expr variant; Arg(3) free; tag shift contained |
| Self-apply confidence | **2** | Call4 path proven; full file still 3 blockers deep |
| Path clarity to full self-host | **3** | Ordered backlog (EncI → locals → Prog ctors); no Ctx-elim detour required |

---

## Recommendation

**Stay on the fat-IR branch:** land **dynamic EncI** next (smallest unlock for helper bodies), then **r11+ locals**, then **Prog heap ctors** — avoid rewriting `y0_codegen.ly` into peek-form unless EncI/locals fattening stalls.

---

## Key paths

- Branch: `m6g-b-fat`
- Codegen: `bootstrap/y0/y0_codegen.ly`
- Lowering: `src/language_x/bootstrap/clay_to_ir.py`
- IR spec: `bootstrap/y0/ir.md`
- Tests: `tests/test_y0_bootstrap.py` (`test_m6g_fat_*`)
- Report: `bootstrap/y0/spikes/M6G_FAT_REPORT.md`
