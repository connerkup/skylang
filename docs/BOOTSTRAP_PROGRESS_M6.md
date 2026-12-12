# Bootstrap Progress — Milestone 6 through M6g-B thin

Status snapshot for the linearized Y0 self-host climb (Language Y clay under
Language X loom). Normative plan: [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md).
Thesis: [`SKYSCRAPER_THESIS_V0.1.md`](SKYSCRAPER_THESIS_V0.1.md).
IR tags: [`../bootstrap/y0/ir.md`](../bootstrap/y0/ir.md).

## What landed

| Rung | Deliverable | Status |
|---|---|---|
| **M0–M5** | Host LY: parser, 16-reg VM, bytecode/Wasm, Z3, Fib/Fact E2E | Done |
| **M6 seed** | `y0_codegen.ly` host-compiled; seed `.lxb` from `P(Expr)` | Done |
| **M6b** | `Var`/`Let`, `clay_to_ir`, `y0_mini` fixed-point | Done |
| **M6c** | `Eq`/`Lt`/`If`, PC-threaded jumps, match→If | Done |
| **M6d** | `Arg`/`Call*`, `M(entry,fns)`, multi-fn + recursion via y0c | Done |
| **M6e** | Heap-tag mini + Peek/Print/Enc/H* ; true self-apply | Done |
| **M6f** | Full subject heap-tag + `IR(y0_heap)` meta-compile | Done |
| **M6g-A** | ADT-match → Peek/tag-`If` desugar in `clay_to_ir` | Done |
| **M6g-B** | Thin: grow `y0_heap` toward codegen parity (no Call4) | **In progress** (B-c…B-n done; **codegen clay_to_ir + dual-surface Call3 self-apply**) |
| **M6g-B-c** | Heap Assert/HNumDyn + Print r1 honesty | Done |
| **M6g-B-d** | Heap Poke parity (tag 36) | Done |
| **M6g-B-e** | Heap HF* parity (tags 37–39) | Done |
| **M6g-B-f** | Heap HAssert + HHAssert (tag 40) | Done |
| **M6g-B-g** | Heap HPoke + HHNumDyn (tags 41–42) | Done |
| **M6g-B-h** | Heap HHAssert (tag 43; meta-alloc HAssert/40) | Done |
| **M6g-B-i** | Heap HHPoke (tag 44; meta-alloc HPoke/41) | Done |
| **M6g-B-j** | Heap HHHNumDyn (tag 45; meta-alloc HHNumDyn/42) | Done |
| **M6g-B-k** | Heap HHF* (tags 46–48; meta-alloc HF*/37–39) | Done |
| **M6g-B-l** | Heap HHHAssert (tag 49; meta-alloc HHAssert/43) | Done |
| **M6g-B-m** | Heap HHHPoke (tag 50; meta-alloc HHPoke/44) | Done |
| **M6g-B-n** | Heap HHHHNumDyn (tag 51; meta-alloc HHHNumDyn/45) | Done |
| **M7a** | Y-expr-parser-in-Y (ASCII → Num/Add/Sub) | Done (host-compiled; thin slice) |
| **M7b** | Y-expr-parser self-apply (clay_to_ir → y0c) | Done |
| **M7d** | Widen parse surface (Var/Arg/Call/If/Let/return/…) + self-apply | Done (59/59 `test_y0_parse_expr`) |
| **M7c+ / Floor 11** | LX-parser-in-Y | **F11n densify landed** — F11a–F11m + surface empty props (declared subset) |

### Honesty — Floor 11 / `lx_parser.ly`

[`bootstrap/y0/lx_parser.ly`](../bootstrap/y0/lx_parser.ly) parses a **declared thin LX subset**: system / **store** / **stream** / entity (+ **`field: Type`**) / contract+onExecute / seam+onRun (+ **`invoke Ident()`** name-only) / **stitch** / import patch / **`surface Ident : Ident { }`** (empty props). [`tests/test_lx_in_y_self_host.py`](../tests/test_lx_in_y_self_host.py) joins host Lark vs Y on **F11a–F11d fingerprint**, **F11e/h/l/m/n structural**, **F11f/g** sealed dumps, **F11i** clay IR (11013), **F11j** TS stitch surface (11014), **F11k** attach helper, **F11l** stream fp/structural join, **F11m** invoke fp/structural join, **F11n** surface fp/structural join. Forge thin: [`tests/test_z_in_y_self_host.py`](../tests/test_z_in_y_self_host.py) **Z0–Z5** (`z_parse.ly` + `z_lower.ly` parse→lower join; frozen dump witnesses). H-ret1 peel: [`tests/test_host_retirement_peels.py`](../tests/test_host_retirement_peels.py). Host still plants ASCII and stages drivers. **Not** full `language_x.lark` / `language_z.lark` / zero-Python / CompCert.

**Next:** **Mouth A** — Clay → machine; LXB/Z3 are host scaffolds; truth by construction (**E3**). Densify Floor 11 / Forge only when a lowering can bear it. Do not claim full Loom-in-Y / throw-away-Python. See [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) · [`MOUTH_A_ELF_GEN_GAP.md`](MOUTH_A_ELF_GEN_GAP.md).

### Honesty — full codegen

`test_m6g_y0_codegen_thin_lock_clay_to_ir` witnesses that full [`y0_codegen.ly`](../bootstrap/y0/y0_codegen.ly) **lowers under the thin lock** (Call0–3 / ≤3 locals/params).

**Dual-surface self-apply (Modal):** [`tooling/modal_codegen_self_apply.py`](../tooling/modal_codegen_self_apply.py) builds `clay_to_ir(y0_codegen + Call3 witness main)` → host `y0c` meta-emit → run subject; dump matches primary. **2026-08-08:** Call3 subject **31739** words (**+1029** int16 headroom); dump **match 68/68**.

**Frozen seeds (run without re-`clay_to_ir` of codegen):** [`bootstrap/y0/artifacts/`](../bootstrap/y0/artifacts/) — `y0c_codegen_call3.lxb` (baked Call3 main) and `y0c_codegen_plant.lxb` (`compile_planted` + host-planted Prog at `plant_slot()` = 225000). Build (preferred): `python tooling/build_codegen_seed_local.py` on flex; Modal escape hatch: `modal run tooling/modal_build_codegen_seed.py`. Witnesses: [`tests/test_y0_codegen_seed.py`](../tests/test_y0_codegen_seed.py). Call3 **31649** (+1119); plant **30976** (+1792).

**Call3 corridor S0(IR(S0)):** primary host dump == call3-seed == plant-seed bit-for-bit (`test_call3_corridor_s0_ir_s0_fixed_point`). Generic planter: `plant_prog_ctor`.

**Plant-driver compiler-image S1==S0 (flex):** plant seed compiles IR-of-itself; S0=S1=**30976** (+1792). Build: [`tooling/build_codegen_fixed_point_local.py`](../tooling/build_codegen_fixed_point_local.py); seal [`fixed_point_meta.json`](../bootstrap/y0/artifacts/fixed_point_meta.json); pytest `test_plant_driver_fixed_point_meta_sealed`. Modal escape hatch: [`tooling/modal_codegen_fixed_point.py`](../tooling/modal_codegen_fixed_point.py).

**Parse→compile join:** host pipeline `y0_parse_expr` + `y0_codegen` word-matches primary for Num/Add/Sub/Arg/Var/Let/Call0/Call3/If/Eq/Lt (incl. nested If) suite; module pipeline matches Call0–Call3 `M(...)` dumps (`test_parse_compile_join_*` / `test_parse_compile_module_join_*`). Bare Call1/Call2 under `P(body)` fake-Ctx not claimed.

**Dual-surface coverage (clay when Num+HNum and Num tag ≠ 0):** Num/Add/Sub/Eq/Lt/Var/Let/If/Arg/Call0–3/Peek/P/M/F*/Fnil/Fcons/C → `native_*` (not H*). Call3 parks `a2` via `set_emit_ctx`; `a1` parks in emit tag like Call2.

**Closed-loop C1a–C1e (wedges):** Add; `match`→If; peek; poke; type-skip + fixed Num/Add→Peek chains (poke-planted heap) — [`CLOSED_LOOP_C1.md`](CLOSED_LOOP_C1.md).

**Still not claimed:** zero-Python / host retirement; full Loom grammar in Y. C1 full `y0_codegen.ly` closed-loop (**30938**) + C1s/C1t peels + Floor 11 declared subset are landed (host-staged). Heap thin self-apply corridor remains [`y0_heap.ly`](../bootstrap/y0/y0_heap.ly).

## M6g-B lock (user)

- **Thin path:** keep Y0 IR at Call0–3 / ≤3 locals/params. **Call4 / IR fattening rejected.**
- **Self-host artifact:** [`y0_heap.ly`](../bootstrap/y0/y0_heap.ly) (peek + helper-split).
- **Host artifact:** [`y0_codegen.ly`](../bootstrap/y0/y0_codegen.ly) stays ADT IR→words consumer; dual-surface `native_*` is the self-apply subject path for codegen Expr/Prog tags.
- Spike history: [`bootstrap/y0/spikes/`](../bootstrap/y0/spikes/) (`M6G_THIN_REPORT.md`; `M6G_FAT_REPORT.md` marked rejected).

Ordered surface growth: … → **F11a–F11n** → **Z0–Z5** → **H-ret2g** → **H-ret2h**; not full Loom-in-Y / not zero-Python

### CALL-PC headroom note

**Heap history:** After B-n: **~32 517** (**~251**). Dedupe/inline: **~31 812** (**~956**). Dynamic `enc_i` + `push_reg`: **~31 407** (**~1 361**). `print_halloc(sz)`: **~31 376** (**~1 392** headroom).

After B-h, self-apply sat at **~32 631** words (**137** headroom). First HHPoke attempt hit **33 242** and was reverted. Shrink landed: HAdd/HSub → `emit_hbin2`; HHAssert shares `emit_hassert_pack_tag` → **~31 015** words (**~1.7k** headroom), then B-i fitted.

**Codegen dual-surface (2026-08-07):** pack-share then slim `native_call3` → Call3 witness **+450** headroom; after `plant_slot` / seed build **+316** on plant subject.

**Codegen CALL-PC reclaim (2026-08-08):** alias `emit_hpeek_set`/`emit_hcall2_set`; share `native_bin_fill` / `native_bin` / `native_tag1`; delete forwarders; fold `native_fnil`. Call3 **+1029** / plant **+1702** headroom after seed rebuild.

### M6g-B-i — heap HHPoke

- Heap Expr tag **44=HHPoke**; emit mirrors codegen HHPoke (alloc **HPoke** cell tag **41**)
- Codegen `HHHPoke` meta; clay_to_ir `HHPoke`→`HHHPoke`

### M6g-B-j — heap HHHNumDyn

- Heap Expr tag **45=HHHNumDyn**; emit via `emit_hchild16(..., 42)` (alloc **HHNumDyn** cell)
- Codegen `HHHHNumDyn` meta; clay_to_ir `HHHNumDyn`→`HHHHNumDyn`
- Next: `HHF*` meta-on-heap if CALL-PC headroom holds, or widen Y parse

### M6g-B-k — heap HHF / HHFnil / HHFcons

- Heap Expr tags **46=HHF**, **47=HHFnil**, **48=HHFcons**; emit mirrors codegen HHF* (alloc HF*/37–39)
- Shared tagged pack with HF* (`emit_hf_pack_tag` / `emit_hfnil_tag`); HHFcons → `emit_hbin2(..., 39)`
- Codegen `HHHF` / `HHHFnil` / `HHHFcons` meta; clay_to_ir `HHF*`→`HHHF*`
- Next: further meta-on-heap if headroom, or widen Y parse / shrink image

### M6g-B-l — heap HHHAssert

- Heap Expr tag **49=HHHAssert**; emit via `emit_hassert_pack_tag(..., 43)` (alloc **HHAssert** cell)
- Codegen `HHHHAssert` meta; clay_to_ir `HHHAssert`→`HHHHAssert`
- Next: thin meta (`HHHPoke` / …) only if CALL-PC headroom; else shrink or widen Y parse

### M6g-B-m — heap HHHPoke

- Heap Expr tag **50=HHHPoke**; emit via shared `emit_hpoke_after_base_tag(..., 44)` (alloc **HHPoke** cell)
- Poke helper collapse (HPoke/HHPoke/HHHPoke share tagged pack) reclaimed CALL-PC for this rung
- Codegen `HHHHPoke` meta; clay_to_ir `HHHPoke`→`HHHHPoke`
- Next: more thin meta only if headroom; else shrink or widen Y parse

### M6g-B-n — heap HHHHNumDyn

- Heap Expr tag **51=HHHHNumDyn**; emit via `emit_hchild16(..., 45)` (alloc **HHHNumDyn** cell)
- Codegen `HHHHHNumDyn` meta; clay_to_ir `HHHHNumDyn`→`HHHHHNumDyn`
- Next: prefer shrink / widen Y parse over deeper H-stacks unless headroom is clearly ample

### M6g-B-h — heap HHAssert

- Heap Expr tag **43=HHAssert**; emit mirrors codegen HHAssert (alloc **HAssert** cell tag **40**)
- Codegen `HHHAssert` meta; clay_to_ir `HHAssert`→`HHHAssert`
- Reuses `emit_hassert_code` / `size_hassert_meta`; thin helper chain (no 4th Ctx)
- Next: more meta-on-heap (`HHF*` / `HHPoke`) only if CALL-PC headroom allows, or widen Y parse / shrink further

### M6g-B-g — heap HPoke + HHNumDyn

- Heap Expr tags **41=HPoke**, **42=HHNumDyn**; emit mirrors codegen (Poke cell tag 36 / HNumDyn cell tag 35)
- Codegen `HHPoke` / `HHHNumDyn` meta; clay_to_ir `HPoke`→`HHPoke`, `HHNumDyn`→`HHHNumDyn`
- Shared `emit_hchild16` for HPrint + HHNumDyn
- Witnesses: `test_m6gbg_*`; ~32.6k words (~112 headroom)
- Next: more meta-on-heap (`HHF*` / `HHAssert` on heap) only if headroom allows, or widen Y parse / shrink further

### M6g-B-f — heap HAssert + HHAssert

- Heap Expr tag **40 = HAssert**; emit mirrors codegen `HAssert` (alloc Assert cell tag **34**)
- Codegen `HHAssert` meta (writes tag 40); clay_to_ir ADT `HAssert` → `HHAssert` (`Assert` still → `HAssert`)
- Nested `match` on subject size/compile dispatch (tags 0–18) for int16 CALL headroom (~31k words)
- Witnesses: `test_m6gbf_*` host-diff + thin self-apply; Assert/Print/HNumDyn self-apply regress green
- Next: more meta-on-heap only with headroom, or widen Y parse / shrink image

### M6g-B-e — heap HF / HFnil / HFcons parity

- Heap Expr tags **37=HF**, **38=HFnil**, **39=HFcons**; emit still writes Fn/Fns cell tags **0/0/1** (matches codegen `HF*`)
- Codegen `HHF` / `HHFnil` / `HHFcons` meta (write heap Expr tags 37–39); clay_to_ir ADT `HF*` → `HHF*`
- Nested `match` on compile/size dispatch ge17+ (not Call3 ladder) so self-apply stays under int16 CALL (~32k words)
- Witnesses: `test_m6gbe_*` host-diff + thin self-apply
- Next: more boring heap parity, or widen Y parse; LX-parser-in-Y later

### M6g-B-d — heap Poke parity

- Heap Expr tag **36 = Poke**; emit mirrors codegen `emit_poke_e`
- Codegen `HPoke` meta (writes tag 36); clay_to_ir ADT `Poke` → `HPoke`
- Witnesses: `test_m6gbd_*` host-diff + thin self-apply (~32k words, under int16 CALL)
- Next boring candidate: HF* on heap → **done (M6g-B-e)**

### M6g-B-c — heap Assert/HNumDyn + Print r1 honesty

- Print size `+3→+7` (save/restore r1) on both compilers — Arg survives Print
- Heap Expr tags **34=Assert**, **35=HNumDyn**; codegen `HAssert`/`HHNumDyn` for clay_to_ir meta
- Removed duplicate `size_*` chain on `y0_heap` (kept module copy) so self-apply CALL PCs stay in int16
- Witnesses: host-diff + thin self-apply in `tests/test_y0_bootstrap.py` (`test_m6gbc_*`)
- Still deferred: full `y0_codegen` clay_to_ir; widen Y parse

### M7a — thin Y expression parser in Y

- Artifact: [`bootstrap/y0/y0_parse_expr.ly`](../bootstrap/y0/y0_parse_expr.ly)
- Input: host-planted ASCII char codes (i64 words, stride 8) at `src_region()` (=200000)
- Grammar: integers, `+`, `-`, parentheses, whitespace; fail-closed on junk
- Output: `Num`/`Add`/`Sub` ADT → `eval_expr`; tests in `tests/test_y0_parse_expr.py`
- Addresses >16-bit built via summed `25000` chunks (same as `y0_heap` mod_fns_slot)

### M7b — parser self-apply

- Rewrite: recursion (no `while`), add-chain `mul10` (no `*`), `assert(cond, code)`, ≤3 locals
- IR: `Assert(c, code)` (SYS_ASSERT; save/restore r1) + `HNumDyn(v)` for `Num(non-literal)`
- Path: `clay_to_ir` → staged y0c → LXB → plant ASCII → eval/reject
- Witness: host + self-apply in `tests/test_y0_parse_expr.py` (see M7d for current count)
- Deferred: full clay `fn`/`type` parse; While/Mul IR; LX-parser-in-Y

### M7d — widened Y parse + self-apply restore

- Surface: Num/Add/Sub/Var/Arg/Call0–3/Lt/Eq/If (+ thin let/fn/module helpers in-file)
- Unblocked `clay_to_ir` on the full driver: helper-split ≤3 locals; `make_let`/`make_f`/`make_m` literal match ladders (same pattern as `make_call*`)
- Witnessed stmt slice: `let v* = … <body>` and `return <expr>` (host + `via_y0c`); Let eval still thin (body-only; Var/Arg stubs)
- Path: host eval + `via_y0c` self-apply (`run_y0_parse_expr_eval_via_y0c`)
- Witness: `tests/test_y0_parse_expr.py` (host + self-apply + rejects)
- Still not Floor 11 / full LX parse; module parse not yet entry-driven in main. (Full `y0_codegen` clay_to_ir + dual-surface Call3 self-apply landed later — see Honesty — full codegen above.)
- CALL-PC on heap self-apply after B-n: **~32 517** words (**~251** headroom) — prefer parse/shrink over deeper H*

### Module slice 1 (apartment, no Ctx)

- `y0_heap`: `Fn`/`Fns` + `compile_module` / `lookup_pc`; fns ptr in mid-mem poke slot (not `Ctx` / not r11 on host clay).
- Call targets resolve via `lookup_pc` when slot set; expression `compile_prog` unchanged.
- Acceptance: host word-match on M6d two-fn fixture → run result `42`.

### Module slice 2 (fixtures + self-apply)

- Meta-IR: `HF` / `HFnil` / `HFcons` on `y0_codegen` (append after `Poke`); `clay_to_ir` lowers `F`/`Fnil`/`Fcons`.
- Host + self-apply fixtures: M0, M6d, M1 (Call1), M2 (forward Call0).
- Deferred: `HF*`/`HH*`/`HP*` on `y0_heap` Expr (host codegen + `clay_to_ir` only).

### H* / HH* / HP·HM·HC (tag order locked to codegen)

- Host-diff green on `y0_heap` for tags **17–33** (full H* subject surface).
- Helpers: `emit_htag1`, `emit_hbin2`, tag-parameterized `emit_hlet_tag_e` / `hif` / `hcall*` / `hpeek` / `hprint` / `henc*` (thin ≤4 params incl. tag).
- Full HH*: `HHNum`…`HHEncR` on `y0_codegen` (cell tags 17–33) + `clay_to_ir` `H*`→`HH*`; **18/18** self-apply green.
- Prog/Ctx meta: `HP`/`HM`/`HC` on `y0_codegen` (Prog tags 0/1, Ctx tag 0) + `clay_to_ir` `P`/`M`/`C`→meta; peek self-apply green (≤3 locals).
- Host staging: `stage_ctor_to_lets` recycles temp names (O(depth) FP slots) so full-heap drivers fit signed 16-bit frames.
- Do not renumber tags.

## M6f acceptance (met)

1. Host-run [`y0_heap.ly`](../bootstrap/y0/y0_heap.ly) (peek dispatch for
   Num/Add/Sub/Var/Let/Eq/Lt/If/Arg/Call0–2) matches primary
   [`y0_codegen.ly`](../bootstrap/y0/y0_codegen.ly) word-for-word on the
   expanded fixture set (incl. Let/If/Call2).
2. `clay_to_ir(y0_heap+main)` succeeds; subject ADT ctors lower to full `H*`
   surface (`HVar`/`HLet`/`HEq`/`HLt`/`HIf`/`HCall*`).
3. True self-apply: staged y0c compiles that `M(...)` → LXB → run → same words
   as primary on the full Phase A fixture set (not only `Add(20,22)`).

Tests: `tests/test_y0_bootstrap.py` (`test_m6f_*`).

## M6g-A acceptance (met)

1. `clay_to_ir` desugars ADT `match` (constructor patterns) to
   `If(Eq(Peek(base,0), Num(tag)), Let(field peeks…), …)` using per-ADT
   0-based tags and field offsets `8*(i+1)` (same layout as bytecode / `y0_heap`).
2. Mini ADT-match `size_expr` (Num/Add/Sub) self-applies:
   `clay_to_ir` → staged y0c → LXB returns `4` for `Add(Num(20),Num(22))`.
3. Literal `y0_codegen.ly` remains host-only under thin lock (4-param/`Ctx`).

Tests: `tests/test_y0_bootstrap.py` (`test_m6g_*`).

## Key paths

| Role | Path |
|---|---|
| IR + codegen | `bootstrap/y0/{ir.md,y0_codegen.ly,y0_mini.ly,y0_mini_heap.ly,y0_heap.ly}` |
| Host harness | `src/language_x/bootstrap/{ir_builder,clay_to_ir,stage_ctor}.py` |
| VM / backend | `src/language_x/vm/` (2MB default memory for large images), `src/language_x/backend/` |
| Orchestrator | `.agents/orchestrator/{progress,handoff}.md` |

## Implementation notes (do not regress)

- Host CALL passes **≤4 args**; ADT codegen uses `Ctx` and peek-based helpers.
- Nullary ADTs: construct/match **`Fnil()`**, not bare `Fnil`.
- Clay ADT constructors for the subject Expr lower to **`H*`** heap nodes;
  binary `+`/`-` still become arithmetic `Add`/`Sub`.
- Deep IR ctors are **staged** into shallow lets (`stage_ctor.py`).
- Emitted calls save/restore **r1–r4** and **r7–r10** across `CALL`,
  **after** staging call args (so caller args survive nested Call1/Call2).
- `Lt` scratch is **r6**; Call2 also stages the second arg through `r6`.
- Peek-form compilers must keep **≤3 locals** and **≤3 params** for `clay_to_ir`;
  factor EncI/Print into Call0 helpers so args are not clobbered mid-frame.
- Runtime `poke` lowers to IR `Poke` (codegen append-only after `HEncR`); needed for
  module scratch without `Ctx`.
- VM default memory is **2MB**; heap starts past loaded code.
- Host bytecode compiler: ADT/match spills are **depth-indexed and preassigned**
  (not one slot per call site). Unbounded `__ctor_*` slots were blowing signed
  16-bit FP offsets on large staged `clay_to_ir` drivers (`0x…7FD8` OOB).
- `emit_words_via_y0c` default budget is **100M** steps (full-heap self-apply).
- `stage_ctor_to_lets` must recycle dead child temps; unique `tN` count is O(depth), not O(nodes).

## Locked product decisions

- Continue linearized bootstrap (Y under X) toward Y self-host.
- **Skyscraper honesty:** careful engineering — not a race to the top or bottom;
  each rung must be witnessed and load-bearing before climbing.
- `invariant_decl` is **not** a `BLOCK_START`.
- Hold LX vocabulary expansion / NL→LX until the grammar pipeline stays solid.
- **M6g-B thin locked:** grow `y0_heap`; reject Call4 / IR fattening (laser forge).
- Later: LX-parser-in-Y (only once the current clay/IR floor stays honest).
