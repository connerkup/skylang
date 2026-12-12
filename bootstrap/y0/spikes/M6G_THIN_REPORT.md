# M6g-B Spike A — Thin IR + Reshape Strategy Report

**Branch:** `main` (isolated worktree; spike artifacts only, no commits)  
**Date:** 2026-07-31

## What we did / files touched

| File | Role |
|---|---|
| `bootstrap/y0/spikes/m6g_thin_slice.ly` | Prototype: Num/Add/Sub only, Ctx-free, y0_heap-style peek dispatch + helper-split |
| `bootstrap/y0/spikes/test_m6g_thin_slice.py` | Differential harness: host words vs primary `y0_codegen.ly`; self-apply via `clay_to_ir` |
| `bootstrap/y0/spikes/M6G_THIN_REPORT.md` | This report |

**Not modified:** `y0_codegen.ly`, `clay_to_ir.py`, plan files.

### Spike strategy (minimal reshape)

Original `y0_codegen.ly` pattern (blocked):

```ly
fn emit_bin_add(l: Expr, r: Expr, pc: Int, ctx: Ctx) {  // 4 params
  let pc1 = compile_expr(l, pc, ctx)   // ADT match + Ctx threading
  let m = enc_i(17, 7, 5, 0)           // 4 lets in one fn
  ...
}
fn compile_expr(e: Expr, pc: Int, ctx: Ctx) {
  return match e { Add(l,r) => emit_bin_add(l,r,pc,ctx), ... }
}
```

Thin slice pattern (works):

```ly
fn compile_expr(e: Int, pc: Int) {           // heap ptr, no Ctx
  let tag = peek(e, 0)
  return compile_dispatch(tag, e, pc)       // literal-tag If chain (M6g-A desugar)
}
fn emit_add(e: Int, pc: Int) {               // 2 params; children via peek
  let base = e
  let pc1 = compile_bin_left(base, pc)      // ≤2 lets → split to emit_add_right
  return emit_add_right(base, pc1)
}
```

**Ctx elimination (for this slice):** not needed — Num/Add/Sub have no cross-fn `CALL`. Full compiler would replace `Ctx` with module-level `base: Int` + `fns: Int` heap pointers (or globals), matching `y0_heap`'s module path later.

**finish() split:** copied from `y0_heap.ly` (`print_move_r1` / `print_syscall1` / `finish_tail`) so `clay_to_ir` stays ≤3 locals per fn.

### Test results (all pass)

```
bootstrap/y0/spikes/test_m6g_thin_slice.py — 9/9 passed
```

- **Host differential:** spike driver prints identical insn words to primary `y0_codegen.ly` for Num(42), Add(20,22), Sub(50,8), nested Add.
- **clay_to_ir shape:** desugars to `M(...)` with `Peek(` / `If(` / `HAdd(` / `HNum(`.
- **Self-apply:** `clay_to_ir(slice+main) → y0c → LXB → stdout` matches primary on all four fixtures.

---

## Survey: concrete blockers in `bootstrap/y0/y0_codegen.ly`

Automated scan + targeted `clay_to_ir` probes on isolated snippets.

### Counts (790 lines, 53 functions)

| Blocker class | Count | Evidence |
|---|---:|---|
| **4-parameter functions** | **7** | `lookup_pc_cons`, `emit_bin_add`, `emit_bin_sub`, `emit_bin_eq`, `emit_bin_lt`, `emit_hbin2_e`, `emit_fns_cons` — probe: `ClayToIRError: at most 3 parameters … got 4 on 'emit_bin_add'` |
| **Functions taking `ctx: Ctx`** | **28** | All emitters + `compile_expr` + module emit path thread Ctx as 4th arg or 3rd ADT field |
| **Functions with >3 `let` locals** | **31** | Worst: `emit_hif_e` (28), `emit_hlet_e` (27), `emit_call3_e` (26); probe: unsplit `emit_bin_add` body → `at most 3 locals` |
| **Dynamic `enc_i` operands** | **30 lines** | e.g. `enc_i(17, rd, 5, 0)`, `enc_i(48, 0, 0, target)`, `enc_i(33, 5, 6, else_pc)` — probe: `enc_i rd must be an integer literal` |
| **`C` / `Fnil` / `Fcons` construction** | **4 each** | `compile_module`, `compile_p`, `lookup_pc` walk — probe: `unsupported ADT constructor 'C'/'P' (Prog/Fn/Fns/Ctx heap ctors deferred)` |
| **ADT `match` on subject `Expr`** | **6** | `size_expr`, `compile_expr`, `emit_fn_body`, `emit_fns`, `compile_prog`, `ctx_target` — OK after M6g-A desugar *if* body is otherwise thin; combined with above still fails |

### First-failure order on full file (with `main { compile_prog(P(...)) }`)

1. **`P` / `M` / `C` / `Fnil` / `Fcons` not in clay_to_ir H* set** — meta-compiler cannot build module context or prog wrappers yet.
2. **4-param helpers** — even after ADT-match desugar on `compile_expr`.
3. **>3 locals per function** — monolithic emitters (`emit_if_e`, `emit_call2_e`, all `H*` emitters).
4. **Non-literal `enc_i`/`enc_r` operands** — needs y0_heap-style per-register/per-offset print helpers + id dispatch.

### Ctx-specific note

`Ctx = C(fns, base)` exists because host CALL passes ≤4 args and `lookup_pc(fns, fid, base)` needs both fields. Thin path: **drop Ctx ADT entirely**; pass `(fns_ptr, base)` as two ints through a **call chain** (2 params each), or store in fixed scratch regs during module emit — same semantics as `y0_heap` module path, no IR fattening.

---

## Effort estimate to finish full `y0_codegen` via this path

**Size: L (large)** — ~2–3 weeks focused, not XL, because `y0_heap.ly` (991 lines) is already a existence proof for the full expr surface under thin constraints.

| Phase | Work | Relative effort |
|---|---|---|
| A | Replace ADT `compile_expr` + all emitters with peek dispatch + helper-split (copy/adapt `y0_heap` patterns) | 40% |
| B | Ctx → `(fns, base)` int threading or scratch-reg module state; split `lookup_pc_cons` / `emit_fns_cons` | 15% |
| C | Literalize all dynamic `enc_i` (var/arg/reg dispatch trees like `emit_var`/`emit_arg`) | 20% |
| D | `H*` emitters (already in heap form in codegen — double split to ≤3 locals) | 15% |
| E | Module path: `compile_module` without `C`/`Fnil`/`Fcons` ctors in source — heap ints + peek | 10% |
| F | Extend `clay_to_ir` for Prog/Fn/Fns/Ctx **or** keep module driver host-staged (defer meta-module self-apply) | ? |

Why not S/M: 790 lines × pervasive Ctx + 31 oversized fns + 30 dynamic enc sites. Why not XL: no new IR ops; pattern library exists in `y0_heap.ly`.

---

## Risks / ugly next rungs

1. **Line count inflation:** helper-split can ~1.5–2× source lines (heap is 991 vs codegen 790 already with fat fns).
2. **`clay_to_ir` Prog/Fn/Fns gap:** self-apply of full module compiler may require extending H* ctor set or staging `M(...)` from host (same gap as today).
3. **Dynamic PC labels:** `else_pc = pc1 + 2 + size_expr(t) + 1` needs either staged `size_expr` on heap ints (heap has this) or host-folded constants — fragile if size walk stays ADT-match-shaped.
4. **Call save/restore explosion:** `emit_call2_e` / `emit_call3_e` already 20–26 locals — highest split cost, easy to get wrong.
5. **Dual codebase drift:** literal `y0_codegen.ly` vs reshaped heap-style source until cutover; spike proves equivalence only for Num/Add/Sub slice.
6. **`enc_i` literal rule:** every computed register slot becomes a dispatch tree — tedious, mechanical, easy to miss one path.

---

## Scorecard (1 = best, 5 = worst)

| Criterion | Score | Notes |
|---|---:|---|
| **Rewrite size** | **3** | Full file rewrite ~800→~1200 LOC helper-split; not a small diff, but mechanical |
| **IR surface growth** | **1** | Spike adds zero IR nodes; stays Call0–3, ≤3 locals in emitted Y0 |
| **Self-apply confidence** | **3** | Num/Add/Sub slice self-applies today; full compiler blocked on Prog/Ctx ctors + volume of splits |
| **Path clarity to full self-host** | **2** | `y0_heap.ly` is the map; spike confirms codegen semantics preserved; remaining work is port + module ctor policy |

---

## Recommendation (one-liner)

**Proceed on the thin branch by porting `y0_codegen.ly` → `y0_heap`-style peek dispatch in place (Ctx → int pair, helper-split emitters), using `m6g_thin_slice.ly` as the conformance template — do not widen Y0 IR with Call4; defer Prog/Fn/Fns meta-construction to a small clay_to_ir extension or host staging once the reshaped source compiles.**
