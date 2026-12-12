# Bootstrap Plan V0.1 — Linearized Y0 Self-Host

Normative companion to [`SKYSCRAPER_THESIS_V0.1.md`](SKYSCRAPER_THESIS_V0.1.md) and
[`LANGUAGE_Y_SPEC_V0.1.md`](LANGUAGE_Y_SPEC_V0.1.md). Operational detail for Phase 6 in
[`ROADMAP.md`](ROADMAP.md).

## 1. Goal

Climb one honest rung of the linearized bootstrap:

1. Host (Python) still parses, verifies, and runs Language Y.
2. A **Y0 subset compiler** is written **in Y0**.
3. That compiler lowers a hand-tagged **Y0 IR** to `.lxb` bytecode.
4. **First self-apply**: the host-built Y0 compiler compiles the IR of itself; the result
   compiles small fixtures with the same behavior as the host compiler.

This is **not** full Phase 6 (throw away Python, rewrite LX loom in Y, catastrophe kernel).

### 1.1 Honesty posture (user-locked)

The skyscraper is careful engineering, not a race to the top or the bottom.
Each M6 rung must make the self-host story **more true** (witnessed host-diff /
self-apply) rather than merely higher. Prefer thin, reversible surface growth;
do not advance LX-parser-in-Y or host throwaway until the current clay/IR floor
is load-bearing. See [`SKYSCRAPER_THESIS_V0.1.md`](SKYSCRAPER_THESIS_V0.1.md) §2.1.

## 2. Trusted Computing Base (TCB) for M6

Still trusted until later stages shrink the TCB:

| Component | Role |
|---|---|
| Python Lark parser | Text → AST / clay AST |
| Python Z3 verifier | Fail-closed safety obligations |
| Python bytecode / Wasm compilers | Host reference compilers |
| Python 16-register VM | Execute `.lxb` |

**Not** in Y0 yet: Z3-in-Y, Lark-in-Y, Wasm-in-Y, LX loom emission.

## 3. Y0 Subset

### In scope

- Integers, locals, assignment
- `while` / conditional control via compare + jumps
- Algebraic data types + exhaustive `match`
- Arrays / `Alloc` / `print` / `assert`
- Top-level **clay** modules with **`fn` + CALL/RET** (multi-function, including recursion)

### Out of scope (Y0)

- LX loom surface: `system`, `seam`, `stitch`, `invoke`, `transition`, `view`, patches
- Guarantee vocabulary expansion
- Full string / Unicode DSL beyond what the host already lowers for literals
- Z3 reimplemented in Y
- Parsing Y0 **source text** inside Y (host still builds IR for the first self-apply)

## 4. Y0 IR

Y0 codegen does **not** parse text. It consumes an integer-tagged tree in VM memory.

Canonical tag table and layout: [`bootstrap/y0/ir.md`](../bootstrap/y0/ir.md).

Node families cover expressions, statements, and function declarations sufficient to
represent the codegen itself (literals, binary ops, names, lets, assigns, while, match,
calls, fn decls, programs).

## 5. Stages

| Stage | Deliverable |
|---|---|
| **A** | This document + thesis/roadmap cross-links |
| **B** | Host clay/`fn` grammar, AST, CALL/RET lowering, multi-fn / recursive tests |
| **C** | `bootstrap/y0/` IR tags, fixture builder, host goldens |
| **D** | `y0_codegen.ly` host-compiled; **behavioral** differential tests vs host |
| **E** | First self-apply of codegen IR; orchestrator Milestone 6 partial |

**Later:** Y0 parser in Y (started as thin M7a expr slice — see
[`BOOTSTRAP_PROGRESS_M6.md`](BOOTSTRAP_PROGRESS_M6.md)) → Language X parser in Y →
shrink TCB → catastrophe kernel.

## 6. Acceptance

### Stage E (seed)
- Host compiles `y0_codegen.ly` (+ driver) → emits instruction words for host-built `P(Expr)` IR.
- Early mini seeds: [`bootstrap/y0/y0c_self.lxb`](../bootstrap/y0/y0c_self.lxb), [`y0c_self_let.lxb`](../bootstrap/y0/y0c_self_let.lxb).
- Current codegen seeds: [`bootstrap/y0/artifacts/y0c_codegen_call3.lxb`](../bootstrap/y0/artifacts/y0c_codegen_call3.lxb) (baked Call3) and [`y0c_codegen_plant.lxb`](../bootstrap/y0/artifacts/y0c_codegen_plant.lxb) (plant-IR). Rebuild: `modal run tooling/modal_build_codegen_seed.py`.

### Stage M6b (Let/Var + clay_to_ir)
- IR adds `Var` / `Let` (emitted locals in `r8`..`r10`).
- Host [`clay_to_ir`](../src/language_x/bootstrap/clay_to_ir.py) lowers main-only clay (`let` / `return` / `+` / `-`) to IR ctors.
- Dual mini [`y0_mini.ly`](../bootstrap/y0/y0_mini.ly) matches primary codegen word-for-word on Num/Add/Sub.
- Self-apply path: `clay → IR → y0c_host → .lxb` matches host clay behavior.

### Stage M6c (Eq/Lt/If + PC-threaded jumps)
- IR adds `Eq` / `Lt` / `If`; emission is PC-threaded (absolute `JEQ`/`JUMP` targets).
- `clay_to_ir` lowers `==` / `<` and `match … { 1 => …, 0 => … }` to `Eq`/`Lt`/`If`.
- Host ADT ctor lowering keeps nested constructor pointers in frame slots (avoids temp exhaustion).

### Stage M6d (Call/Arg + multi-fn modules)
- IR adds `Arg` / `Call1`/`Call2`/`Call3` and `M(entry, fns)` with `F` / `Fcons` / `Fnil()`.
- `y0_codegen` emits prelude `CALL` + per-fn `RET`; `lookup_pc` sizes functions for absolute targets.
- `clay_to_ir` lowers multi-fn clay (incl. recursion) to `M(...)`.

### Stage M6e (heap-tag IR(y0_mini))
- IR adds `Peek` / `Print` / `EncI` / `EncR` and heap ADT nodes `HNum` / `HAdd` / `HSub`.
- [`y0_mini_heap.ly`](../bootstrap/y0/y0_mini_heap.ly): tag-dispatch Num/Add/Sub via peek.
- Host-run heap mini matches `y0_mini` word-for-word on `Add(Num(20),Num(22))`.
- True self-apply: `clay_to_ir(mini_heap)` → staged y0c emit → run LXB → same fixture words.
- Full `IR(y0_codegen)` ADT host remains; peek-form
  [`y0_heap.ly`](../bootstrap/y0/y0_heap.ly) is the M6f+ compiler-core
  (`IR(y0_heap)` meta-compile done — see [`BOOTSTRAP_PROGRESS_M6.md`](BOOTSTRAP_PROGRESS_M6.md)).
  M6g-A landed ADT-match desugar for ≤3-param clay.
  **M6g-B thin locked:** grow `y0_heap` (no Call4).

### Stage M6f (heap-full surface + IR(compiler-core))
- [`y0_heap.ly`](../bootstrap/y0/y0_heap.ly): peek dispatch for the full subject
  Expr surface (Var/Let/Eq/Lt/If/Arg/Call0–2) matching primary emission sizes.
- Host differentials vs `y0_codegen` on Num/Add/Sub/Let/If/Call2 fixtures.
- Full `H*` surface in codegen + `clay_to_ir` for subject ADT ctors.
- True self-apply: `clay_to_ir(y0_heap+main)` → staged y0c → LXB matches primary
  on the multi-fixture set.

### Stage M6g-A (ADT-match → peek desugar)
- `clay_to_ir` lowers ADT constructor `match` to Peek/tag `If` + field `Let`s.
- Proven on mini Num/Add/Sub `size_expr` self-apply (`test_m6g_*`).

### Stage M6g-B (thin — grow y0_heap)
- User locked thin path: keep Y0 IR Call0–3 / ≤3 locals/params; **reject Call4**.
- Grow [`y0_heap.ly`](../bootstrap/y0/y0_heap.ly) toward codegen parity
  (Call3 → Peek/Print/Enc → H* → module sans Ctx).
- [`y0_codegen.ly`](../bootstrap/y0/y0_codegen.ly) stays ADT host IR→words consumer.

## 7. Non-goals for M6

- Catastrophe recovery kernel
- CompCert-style translation validation proofs
- Rewriting the Language X loom compiler in Y
- Discarding the Python host

## 8. Parallel LX track (not M6)

Web-surface emitters (`surface …: Html` / `CSS` / `Js` in `src/language_x/surfaces/`)
are an LX loom track parallel to this Y0 ladder. **Html+CSS+Js web MVP landed** and
remains **quarantined** with `view`/`surface` — structural projection only, not
invariant proofs. See [`CORE_VOCABULARY_SIEVE_V0.1.md`](CORE_VOCABULARY_SIEVE_V0.1.md).
