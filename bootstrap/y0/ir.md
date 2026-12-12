# Y0 IR Tag Table

Trees consumed by [`y0_codegen.ly`](y0_codegen.ly) (Language Y ADTs).
Host: [`ir_builder.py`](../../src/language_x/bootstrap/ir_builder.py), [`clay_to_ir.py`](../../src/language_x/bootstrap/clay_to_ir.py).

## Expression nodes

| Tag | ADT | Fields | Meaning |
|---:|---|---|---|
| 0 | `Num` | `v` | Integer literal |
| 1 | `Add` | `l`, `r` | `l + r` |
| 2 | `Sub` | `l`, `r` | `l - r` |
| 3 | `Var` | `id` | Local in emitted reg `r8+id` (id ∈ 0..2) |
| 4 | `Let` | `id`, `val`, `body` | Bind reg `r8+id` to `val`, then `body` |
| 5 | `Eq` | `l`, `r` | `l == r` → 0/1 in `r5` |
| 6 | `Lt` | `l`, `r` | `l < r` → 0/1 in `r5` (via `SYS_ISNEG`) |
| 7 | `If` | `c`, `t`, `f` | If `c != 0` then `t` else `f` |
| 8 | `Arg` | `i` | Parameter `r(1+i)` → `r5` (i ∈ 0..2 → `r1`..`r3`) |
| 9 | `Call0` | `fid` | Call function `fid` (no args) |
| 10 | `Call1` | `fid`, `a0` | Call function `fid` |
| 11 | `Call2` | `fid`, `a0`, `a1` | Call function `fid` |
| 12 | `Call3` | `fid`, `a0`, `a1`, `a2` | Call function `fid` |
| 13 | `Peek` | `base`, `off` | `LOAD` at `base+off` (off is `Int` bytes) → `r5` |
| 14 | `Print` | `v` | `SYS_PRINT` of `v`; result `0` in `r5` |
| 15 | `EncI` | `op`, `rd`, `rs`, `imm` | `op/rd/rs: Int`; `imm: Expr` → `SYS_ENC` is_imm=1 → word in `r5` |
| 16 | `EncR` | `op`, `rd`, `rs`, `rt` | all `Int` → `SYS_ENC` is_imm=0 → word in `r5` |
| — | `Poke` | `base`, `off`, `val` | Runtime store `[base+off]=val` (clay `poke`; module scratch). Codegen after `HEncR`; **heap tag 36** (M6g-B-d). |
| — | `HF` | `id`, `arity`, `body` | Emit: alloc `F` cell (Fn-tag 0). On `y0_heap` Expr ADT tag **37** (M6g-B-e). |
| — | `HFnil` | — | Emit: alloc `Fnil` (Fns-tag 0). Heap Expr ADT tag **38**. |
| — | `HFcons` | `hd`, `tl` | Emit: alloc `Fcons` (Fns-tag 1). Heap Expr ADT tag **39**. |
| — | `HHNum`…`HHEncR` | (mirror H*) | Meta: alloc H* cells tags **17–33** (append after `HFcons`; host codegen only) |
| — | `HP` | `body` | Meta: alloc Prog `P` cell tag **0**, body @8 |
| — | `HM` | `entry`, `fns` | Meta: alloc Prog `M` cell tag **1**, entry @8, fns @16 |
| — | `HC` | `fns`, `base` | Meta: alloc Ctx `C` cell tag **0**, fns @8, base @16 |
| — | `Assert` | `c`, `code` | Runtime `SYS_ASSERT` (imm 3): eval `c`→r1, `code`→r2; result 0 in r5. Codegen append after `HC`; **heap tag 34**. M7b/M6g-B-c. |
| — | `HNumDyn` | `v` | Runtime Num cell from dynamic `v` (alloc 16, tag 0, value @8). Codegen append; **heap tag 35**. |
| — | `HAssert` | `c`, `code` | Meta-alloc Assert cell (writes tag **34**). Heap Expr ADT tag **40** (M6g-B-f); clay_to_ir `Assert`→`HAssert`. |
| — | `HHNumDyn` | `v` | Meta-alloc HNumDyn cell (writes tag **35**). Heap Expr ADT tag **42** (M6g-B-g); clay_to_ir `HNumDyn`→`HHNumDyn`. |
| — | `HPoke` | `base`, `off`, `val` | Meta-alloc Poke cell (writes tag **36**). Heap Expr ADT tag **41** (M6g-B-g); clay_to_ir `Poke`→`HPoke`. |
| — | `HHF` | `id`, `arity`, `body` | Meta-alloc heap Expr `HF` cell (writes tag **37**). Codegen only; clay_to_ir ADT `HF`→`HHF`. M6g-B-e. |
| — | `HHFnil` | — | Meta-alloc heap Expr `HFnil` cell (tag **38**). clay_to_ir `HFnil`→`HHFnil`. |
| — | `HHFcons` | `hd`, `tl` | Meta-alloc heap Expr `HFcons` cell (tag **39**). clay_to_ir `HFcons`→`HHFcons`. |
| — | `HHAssert` | `c`, `code` | Meta-alloc heap Expr `HAssert` cell (writes tag **40**). Codegen only; clay_to_ir `HAssert`→`HHAssert`. |
| — | `HHPoke` | `base`, `off`, `val` | Meta-alloc heap Expr `HPoke` cell (tag **41**). clay_to_ir `HPoke`→`HHPoke`. |
| — | `HHHNumDyn` | `v` | Meta-alloc heap Expr `HHNumDyn` cell (tag **42**). clay_to_ir `HHNumDyn`→`HHHNumDyn`. |
| 17 | `HNum` | `v` | Heap `Num`: `SYS_ALLOC` 16 B, tag 0 @0, `v` @8 → ptr in `r5` |
| 18 | `HAdd` | `l`, `r` | Heap `Add`: compile children, `SYS_ALLOC` 24 B, tag 1 @0, ptrs @8/@16 |
| 19 | `HSub` | `l`, `r` | Heap `Sub`: same as `HAdd` with tag 2 |
| 20 | `HVar` | `id` | Heap `Var`: tag 3, `id` @8 |
| 21 | `HLet` | `id`, `val`, `body` | Heap `Let`: tag 4, `id` @8, ptrs @16/@24 |
| 22 | `HEq` | `l`, `r` | Heap `Eq`: tag 5 (same layout as `HAdd`) |
| 23 | `HLt` | `l`, `r` | Heap `Lt`: tag 6 |
| 24 | `HIf` | `c`, `t`, `f` | Heap `If`: tag 7, three ptrs |
| 25 | `HArg` | `i` | Heap `Arg`: tag 8 |
| 26 | `HCall0` | `fid` | Heap `Call0`: tag 9 |
| 27 | `HCall1` | `fid`, `a0` | Heap `Call1`: tag 10 |
| 28 | `HCall2` | `fid`, `a0`, `a1` | Heap `Call2`: tag 11 |
| 29 | `HCall3` | `fid`, `a0`, `a1`, `a2` | Heap `Call3`: tag 12 |
| 30 | `HPeek` | `base`, `off` | Heap `Peek`: tag 13 |
| 31 | `HPrint` | `v` | Heap `Print`: tag 14 |
| 32 | `HEncI` | `op`, `rd`, `rs`, `imm` | Heap `EncI`: tag 15 |
| 33 | `HEncR` | `op`, `rd`, `rs`, `rt` | Heap `EncR`: tag 16 |

> Note: ADT tag indices are 0-based by variant order in `y0_codegen.ly`. Subject Expr tags for heap-tag compilers: `Num=0` … `EncR=16`. `H*` nodes allocate those subject tags; arithmetic `Num`/`Add`/`Sub` remain separate. **M6g-B thin:** no `Call4` in Y0 IR.

## Function / module nodes

| Tag | ADT | Fields | Meaning |
|---:|---|---|---|
| — | `F` | `id`, `arity`, `body` | Function with dense `id` |
| — | `Fnil` / `Fcons` | list | Function list (**construct/match `Fnil()`**) |
| — | `C` | `fns`, `base` | Emission context (host CALL ≤4 args; peek-form eliminates Ctx) |
| — | `P` | `body` | Single-expr program + print/exit |
| — | `M` | `entry`, `fns` | Multi-fn module; prelude `CALL entry` then print/exit |

## Emission sizes (M6e/M6f)

| Node | Size (instructions) |
|---|---|
| `Peek(base, off)` | `size(base) + 1` |
| `Print(v)` | `size(v) + 7` (save/restore r1 around SYS_PRINT; M6g-B-c) |
| `Assert(c, code)` | `size(c) + 8` (save/restore r1 around SYS_ASSERT) |
| `HNumDyn(v)` | `size(v) + 11` |
| `HAssert(c, code)` | `size(c) + 12` — alloc Assert cell (subject tag **34**) |
| `HHNumDyn(v)` | `size(v) + 7` — alloc HNumDyn cell (subject tag **35**) |
| `HPoke(base, off, val)` | `size(base) + 2 + size(val) + 15` — alloc Poke cell (subject tag **36**) |
| `HHF` / `HHFnil` / `HHFcons` | same sizes as `HF` / `HFnil` / `HFcons`; written tags **37 / 38 / 39** (heap Expr ADT, not Fn/Fns tags) |
| `HHAssert(c, code)` | `size(c) + 12` — alloc HAssert cell (heap Expr tag **40**) |
| `HHPoke(...)` / `HHHNumDyn(v)` | same sizes as `HPoke` / `HHNumDyn`; written tags **41 / 42** |
| `EncI(..., imm)` | `size(imm) + 7` |
| `EncR(...)` | `8` |
| `Call0` | `34` |
| `Call1` | `size(a0) + 35` (save before moving arg into `r1`) |
| `Call2` | `size(a0) + 2 + size(a1) + 39` |
| `Call3` | `size(a0) + 2 + size(a1) + 2 + size(a2) + 42` |
| `HNum`/`HVar`/`HArg`/`HCall0` | `8` |
| `HAdd`/`HSub`/`HEq`/`HLt` | `size(l) + 2 + size(r) + 11` |
| `HLet` | `size(val) + 2 + size(body) + 12` |
| `HIf` | `size(c) + 2 + size(t) + 2 + size(f) + 12` |
| `HCall1` | `size(a0) + 10` |
| `HCall2` | `size(a0) + 2 + size(a1) + 12` |
| `HCall3` | `size(a0) + 2 + size(a1) + 2 + size(a2) + 14` |
| `HPeek` | `size(base) + 10` |
| `HPrint` | `size(v) + 7` |
| `HEncI` | `size(imm) + 14` |
| `HEncR` | `13` |
| `Poke` | `size(base) + 2 + size(val) + 5` |
| `HF` | `size(body) + 11` |
| `HFnil` | `5` |
| `HFcons` | `size(hd) + 2 + size(tl) + 11` |
| `HH*` | same sizes as matching `H*`; written tags **17–33** |
| `HP` | `size(body) + 7` (Prog tag 0) |
| `HM` | `size(fns) + 10` (Prog tag 1) |
| `HC` | `size(fns) + 10` (Ctx tag 0) |

## Emission model

`y0_codegen.ly` prints 32-bit instruction words via `print(enc_i` / `enc_r`).
Emission is **PC-threaded**. Locals in emitted image: `r8`..`r10`.
Scratch: `r5` result, `r6` Lt/If / Call2 staging, `r7` binary left / Call3 staging.
Calls save `r1`..`r4` and `r7`..`r10` across `CALL` (**after** staging args).

Host CALL passes **≤4 arguments**; ADT codegen uses `Ctx` + `peek` in helpers.
Peek-form compilers (`y0_heap.ly`): ≤3 locals / ≤3 params for `clay_to_ir` (M6g-B thin lock).

## Self-apply status

| Rung | Status |
|---|---|
| Seed (`P(Add/Num/…)`) | Done — `y0c_self.lxb`; codegen Call3/plant — `artifacts/y0c_codegen_*.lxb` |
| Let/Var + `clay_to_ir` | Done — M6b |
| Dual mini fixed-point (`y0_mini.ly`) | Done — M6b |
| Eq/Lt/If + PC-threaded jumps | Done — M6c |
| Call/Arg + `M(entry,fns)` | Done — M6d |
| Peek/Print/EncI/EncR + heap-tag `IR(y0_mini)` | Done — M6e |
| `HNum`/`HAdd`/`HSub` heap ADT emission | Done — M6e (codegen); M6g-B thin on `y0_heap` tags 17–19 (host-diff) |
| Full subject heap-tag `y0_heap.ly` + `IR(y0_heap)` | Done — M6f |
| ADT-match → Peek/tag-`If` in `clay_to_ir` | Done — M6g-A |
| Grow `y0_heap` toward codegen parity (thin) | H* host-diff through `HEncR=33` done |
| Module `compile_module` self-apply via `HF`/`HFnil`/`HFcons` | Slice 2 done |
| H* self-apply (HH* meta-ctors) | Done — full `HHNum`…`HHEncR` on codegen + `clay_to_ir`; 18/18 self-apply |
| Prog/Ctx meta-ctors `HP`/`HM`/`HC` | Done — clay expr-position `P`/`M`/`C` → meta; peek self-apply green |
| Y-expr-parser-in-Y (M7a) | Done — `y0_parse_expr.ly` ASCII→Num/Add/Sub; host-compiled |
| Y-expr-parser self-apply (M7b) | Done — clay_to_ir → y0c; `Assert` runtime IR; recursion rewrite |
| Heap Assert/HNumDyn + Print r1 (M6g-B-c) | Done — dual-compiler parity; dedupe size_* for int16 CALL PC |
| Heap Poke (M6g-B-d) | Done — heap tag 36; HPoke meta; host-diff + self-apply |
| Heap HF* (M6g-B-e) | Done — heap tags 37–39; HHF* meta; nested dispatch for int16 CALL; host-diff + self-apply |
| Heap HAssert (M6g-B-f) | Done — heap tag 40; HHAssert meta; nested size/compile dispatch; ~31k words |
| Heap HPoke/HHNumDyn (M6g-B-g) | Done — tags 41–42; HHPoke/HHHNumDyn meta; ~32.6k words |
| Call4 / fatten IR | **Rejected** — laser-forge / thin lock |
