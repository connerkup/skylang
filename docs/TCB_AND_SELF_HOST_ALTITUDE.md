# TCB vs Self-Host Altitude

**Canonical honesty map for collaborators.**  
Updated: 2026-08-15 · Prefer this over marketing copy or archived `language_x` claims.

Companion: [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) (normative plan) · [`BOOTSTRAP_PROGRESS_M6.md`](BOOTSTRAP_PROGRESS_M6.md) (rung table) · [`ROADMAP.md`](ROADMAP.md) · native scout: [`NATIVE_CLOSED_LOOP_SCOUT.md`](NATIVE_CLOSED_LOOP_SCOUT.md) · full path: [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) · shrink scout: [`CALL_PC_SHRINK_SCOUT.md`](CALL_PC_SHRINK_SCOUT.md)

---

## Multi-agent coordination (endgame)

| Role | Owns | Must not |
|---|---|---|
| **A — Y0 critical path** | Sole writer for `bootstrap/y0/y0_heap.ly` / `y0_codegen.ly` thin climb; parse honesty in `y0_parse_expr.ly` | Full Loom-in-Y / Forge self-host |
| **B — Execute wedge** | AOT/native widen (`tests/test_wedge_native_aot.py`, AOT compiler); host peels | Heap meta tags / `clay_to_ir` H* ladders |
| **C — Scout / docs** | CALL-PC shrink notes; altitude docs after A/B land | Speculative H* merges |

One writer for `y0_heap.ly` at a time. Prefer flex for heavy self-apply. Do not claim altitude above tests. Phases **1–8 sealed**. **Product TCB (locked):** Loom → Forge → Clay → machine; LXB and Z3 are host scaffolds; truth by construction ([`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md) **E3**). Remaining climb is **Mouth A–F** ([`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md)): Clay→machine first, then construction-bearing Loom/Forge lowerings. Densify Floor 11 / Forge only when a climb toward that mouth earns it. Full Loom grammar overnight, CompCert-grade claims, Z3-in-Y, and LXB-as-product-floor remain **held**. Floor 11 **F11a–F11n** declared subset is sealed (host-staged). Studio is a client, not TCB.

---

## How to read this

SkyLang has **layers**. Each sits in one of these altitude bands:

| Band | Meaning |
|---|---|
| **H0 — Host TCB** | Implemented and run by the Python package. This is what you install. |
| **H1 — Host-driven, Clay-authored** | Source is written in Clay (`.ly`), but the host still parses/compiles/runs it (Python Lark → bytecode → Python LXBVM). |
| **H2 — Thin self-apply (witnessed)** | Clay compiles Clay (subset) with host-diff + self-apply tests. Still **boots through the Python harness/VM**. |
| **H3 — Stub / experiment** | Artifact exists and may load in the VM; **does not** replace the host path. Do not claim production use. |
| **H4 — Aspirational** | Thesis / demo narrative only. Not witnessed. |

**Important:** Nothing today is **“fully self-hosted”** in the sense of *no Python / throw away the host*. The highest witnessed band is **H2**, and even H2 still trusts the Python LXBVM and bootstrap harness. Native AOT removes Python LXBVM **at run** for witnessed closed-loop fixtures (**H2+ execute wedge**); staging/AOT remain **H0**. LXBVM and Z3 are **host scaffolds**, not product floors.

**Product path (locked):**

```text
.lx  →  .z  →  .ly / Y0 trees  →  ELF  →  tiny kernel
```

**Host scaffolds (not product TCB):** CPython, Lark, LXB / LXBVM, `aot_compiler.py`, `z_to_y.py`, Z3. May remain as oracles.

```text
You
 └─ pip / language-x CLI          ← always H0
      ├─ Loom parse/prove/emit    ← H0
      ├─ Forge lower (z_to_y)     ← H0 + thin Z0–Z5 in Y
      └─ Clay Y0 path
           ├─ y0_codegen          ← H1 host-driven; H2 dual-surface Call3
           ├─ y0_heap self-apply  ← H2 (thin; still Python VM)
           ├─ y0_parse_expr       ← H2 thin slice
           ├─ closed-loop C1x     ← H2 host-staged; native N3c at run
           └─ lx_parser.ly        ← F11a–F11n (host-staged)
```

---

## Component map

### Loom (Language X)

| Piece | Band | What is true | Witness / location |
|---|---|---|---|
| `.lx` grammar + parse | **H0** | Lark LALR on host | `grammar/language_x.lark`, `src/language_x/parser.py` |
| Semantics / capabilities | **H0** | Host | `src/language_x/semantics/` |
| Z3 guarantees / worlds | **H0** | Host `z3-solver` | `src/language_x/verify/`, `worlds/` |
| Emitters (SQL, TS, …) | **H0** | Host | `src/language_x/emitters/` |
| CLI `language-x` | **H0** | Host console script | `pyproject.toml`, `cli.py` |
| LX parser in Y (`lx_parser.ly`) | **H1 (declared subset)** | F11a–F11n (`stream` tag 10, `invoke` name-only tag 11, `surface` empty props tag 12) + stitch / clay IR / TS stitch / attach helper. ASCII+driver host-staged. Not full `language_x.lark`. | `bootstrap/y0/lx_parser.ly`, `tests/test_lx_in_y_self_host.py` |
| Full Loom compiler in Y | **H4** | Thesis only | — |

### Forge (Language Z)

| Piece | Band | What is true | Witness / location |
|---|---|---|---|
| `.z` parse | **H0** | Host Lark | `grammar/language_z.lark`, `parser_z.py` |
| Lower Z → Y | **H0** | Host `z_to_y.py` (incl. >3-arg desugar) | `src/language_x/lowering/z_to_y.py` |
| Patch engine | **H0** | Host weave; may *eval* Clay in Y0 pipeline | `lowering/patch_engine.py` |
| Self-hosted Forge | **H1 (thin Z0–Z5)** | Planted-IR lowerer + Z0 text parse-in-Y + parse→lower join + region text parse; not full Forge / not zero-Python | [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md), `tests/test_z_in_y_self_host.py` |

### Clay (Language Y)

| Piece | Band | What is true | Witness / location |
|---|---|---|---|
| LXBVM interpreter | **H0** | Python VM executes `.lxb` | `src/language_x/vm/interpreter.py` |
| Host bytecode / Wasm compilers | **H0** | Reference backends | `src/language_x/backend/` |
| AOT ELF (`aot_compiler.py`) | **H0** | Host synthesizes native ELF | `vm/aot_compiler.py`, `tests/test_aot_compiler.py` |
| `clay_to_ir` / `ir_builder` harness | **H0** | Python drives Y0 pipelines | `src/language_x/bootstrap/` |
| `y0_codegen.ly` | **H1+ / H2 (dual-surface)** | Clay-authored; **host-compiled**; thin lock; dual-surface Call3; frozen seeds + plant-IR; Call3 corridor; **plant-driver S1==S0** (30976) on flex | `bootstrap/y0/y0_codegen.ly`, `bootstrap/y0/artifacts/`, `tests/test_y0_codegen_seed.py` |
| `y0_heap.ly` thin self-apply | **H2** | Witnessed host-diff + thin self-apply under M6g-B lock | `bootstrap/y0/y0_heap.ly`, `tests/test_y0_bootstrap.py` |
| `y0_parse_expr.ly` | **H2** | Widened ASCII parse-in-Y + `via_y0c` self-apply | `tests/test_y0_parse_expr.py` |
| Unified Y parse+codegen pipeline | **H2** (subset) | ASCII → parse → codegen words; module Call joins | `tests/test_y0_self_host.py`, `tests/test_y0_codegen_seed.py` |
| Closed-loop C1a–C1x | **H2** (host-staged) | Full `y0_codegen.ly` (**30938**) + peels; host attaches subject `static_data` | [`CLOSED_LOOP_C1.md`](CLOSED_LOOP_C1.md) |
| Host peels P2a–P2c | **H0/H2 staging** | Freshness gate; attach API; subject encoding without residual scratch plants | `tests/test_module_closed_loop_*.py`, [`NATIVE_CLOSED_LOOP_SCOUT.md`](NATIVE_CLOSED_LOOP_SCOUT.md) |
| **Native AOT exec of LXB artifact** | **H2+ (execute wedge)** | `.lxb` → AOT ELF → **OS exec**; no Python `VirtualMachine` **at run** for witnessed fixtures. Staging/AOT still host. **N1a–N3d landed** (incl. full `y0_codegen.ly` + C1s–C1x). Not zero-Python / not arbitrary subjects. | `tests/test_wedge_native_aot.py`, [`NATIVE_CLOSED_LOOP_SCOUT.md`](NATIVE_CLOSED_LOOP_SCOUT.md) |
| `y0_elf_gen.ly` / `y0_smt_gen.ly` | **H1–H3** | Clay sources exercised in Python VM; elf_gen OS-execs tiny `"OK"` ELF (A1/A2). **Not** a host AOT replacement (no VM-linear embed / bump alloc / `sys_print_words`). Gap: [`MOUTH_A_ELF_GEN_GAP.md`](MOUTH_A_ELF_GEN_GAP.md) | `tests/test_y0_elf_gen.py`, `test_y0_smt_gen.py` |
| Non-Python LXBVM / host retirement | **H2+ sealed / H4 full** | **H-ret2:** sealed word-print ELF run via C kernel (no CPython). Full toolchain retirement **H4** unwitnessed. | `tests/test_host_retirement_peels.py`, [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) |

---

## Degrees of “self-hosted” (plain language)

1. **“The compiler is written in Clay”**  
   Partly true for Y0 artifacts (`y0_heap`, `y0_codegen`, …). They are Clay *source*. Most still need the host to become runnable.

2. **“Clay compiles itself”**  
   True for a **thin IR subset** via `y0_heap` self-apply (**H2**), with pytest witnesses. Full `y0_codegen` is thin-lock clean; dual-surface Call3 meta-emit, **frozen seed / plant-IR**, **Call3 corridor S0(IR(S0))**, and **plant-driver compiler-image S1==S0** are witnessed (**H2** subset; seed/fixed-point **build** on flex/host; not zero-Python).

3. **“SkyLang is self-hosted / zero Python”**  
   **False for the product.** Install and CLI are Python (**H0**). LXBVM is Python. Loom and Forge are host. **H-ret2** is a sealed word-print **run** path (`skylang_hret2`) with no CPython — not a zero-Python install of Loom.

4. **“Language X parser is in Y”**  
   **Partial.** Floor 11 **declared subset** through **F11n** (`surface` empty props). Host still plants ASCII and stages the driver. Full `language_x.lark` / load-bearing Loom-in-Y = **No**.

5. **“ELF / native without Python”**  
   **Partial:** **N1a–N3d** at run; **H-ret2** collaborator CLI for the sealed ELF via C kernel. Staging/AOT rebuild remain Python.

---

## Trusted Computing Base (what you still trust)

Until a witnessed host-retirement rung, collaborators must assume this TCB ([`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) §2):

| Trust | Role |
|---|---|
| CPython + this package | Install, CLI, orchestration |
| Lark | X / Z / clay text → AST |
| Z3 | Fail-closed proofs on the **host scaffold** (optional oracle). Product path is true by construction (**E3**) — not a solver TCB row |
| Python LXBVM | Execute Y0 `.lxb` (Floor 11 + many closed-loop witnesses) |
| Host backends | Bytecode / Wasm / AOT reference (AOT staging) |

Y0 self-apply **shrinks what must be believed about the Clay compiler**, but does **not** remove the rows above. Native AOT shrinks trust in LXBVM **at run** for sealed fixtures only.

---

## What to say in PRs / docs

| Claim | Allowed? |
|---|---|
| “Host Loom compile + Z3 + emit works” | Yes, if tests pass — host **scaffold**, not product TCB |
| “Product TCB is Loom → Forge → Clay → machine; LXB/Z3 are scaffolds; truth by construction” | Yes — cite [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md) / [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md) **E3** |
| “Z3 is required on the retired-host path” / “Z3-in-Y” | **No** |
| “Y0 thin self-apply for \<surface\> witnessed” | Yes, cite `test_m6g*` / host-diff |
| “Full y0_codegen clay_to_ir under thin lock” | Yes — `test_m6g_y0_codegen_thin_lock_clay_to_ir` |
| “y0_codegen dual-surface Call3 self-apply (Modal) witnessed” | Yes — `tooling/modal_codegen_self_apply.py` dump match |
| “Frozen codegen seed / plant-IR run without re-clay_to_ir” | Yes — `tests/test_y0_codegen_seed.py` + `bootstrap/y0/artifacts/` |
| “Call3 corridor S0(IR(S0)): primary == seeds bit-for-bit” | Yes — `test_call3_corridor_s0_ir_s0_fixed_point` |
| “Plant-driver compiler-image S1==S0” | Yes — `fixed_point_meta.json` + `test_plant_driver_fixed_point_meta_sealed` (flex local rebuild) |
| “C1a–C1x closed-loop wedges / full codegen (host-staged)” | Yes — cite [`CLOSED_LOOP_C1.md`](CLOSED_LOOP_C1.md) / matching pytest |
| “P2a driver freshness fail-closed” | Yes — `test_p2a_frozen_driver_source_hashes_match_meta` |
| “P2b attach API load_frozen_driver_subject_native_words” | Yes — `test_p2b_load_driver_subject_native_words` |
| “P2c subject encoding / no residual scratch plants” | Yes — `test_p2c_subject_encoding_no_residual_scratch_plants` |
| “Full `y0_codegen.ly` closed-loop / zero host” | **No** (host still attaches subject `static_data`; AOT staging Python) |
| “Floor 11 F11a–F11d fingerprint join” | Yes — `tests/test_lx_in_y_self_host.py` |
| “Floor 11 F11e structural join (+ store/fields)” | Yes — `test_f11e_structural_join_matches_host` |
| “Floor 11 F11h stitch / F11i clay IR / F11j TS stitch / F11k attach / F11l stream / F11m invoke / F11n surface” | Yes — cite `test_f11h*` / `test_f11i*` / `test_f11j*` / `test_f11k*` / `test_f11l*` / `test_f11m*` / `test_f11n*` |
| “Forge Z0–Z5 thin (planted-IR + Z0 text parse-in-Y + parse→lower + region parse)” | Yes — `tests/test_z_in_y_self_host.py` |
| “H-ret2 sealed run without CPython” | Yes **with honesty:** `skylang_hret2` tiny/n1d/n2b/c1o/codegen/f11/zparse/z4; Python still AOT-rebuilds; not full install |
| **H-ret3 sealed-subset rebuild** | Yes **with honesty:** `tooling/rebuild_hret2.sh`; not Forth/Lisp catastrophe of the whole stack |
| “Zero Python” / “throw away the host” | **No** (Loom parse/prove/emit and AOT staging remain Python) |
| “Full LX parser in Y” / “Floor 11 = full Loom” / “load-bearing Loom-in-Y” | **No** (declared subset only; host-staged) |
| “Native AOT execute wedge (N1a–N3d / full codegen + peels)” | Yes — `tests/test_wedge_native_aot.py` / [`NATIVE_CLOSED_LOOP_SCOUT.md`](NATIVE_CLOSED_LOOP_SCOUT.md) |
| “Native closed-loop / zero-Python install” | **No** (host still stages AOT + attach) |
| “Zero Python” / “throw away the host” | **No** |
| “Forge is self-hosted” | **No** (thin Z0–Z5 only; host still stages ASCII/driver and `z_to_y`) |

---

## Quick links for evidence

| Question | Go here |
|---|---|
| Rung checklist | [`BOOTSTRAP_PROGRESS_M6.md`](BOOTSTRAP_PROGRESS_M6.md) |
| Why host still trusted | [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) |
| Phase status | [`ROADMAP.md`](ROADMAP.md) · [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) |
| Y0 thin self-apply tests | `tests/test_y0_bootstrap.py` |
| Frozen codegen seeds + plant-IR | `bootstrap/y0/artifacts/`, `tests/test_y0_codegen_seed.py` |
| Floor 11 declared subset (F11a–F11n densify) | `tests/test_lx_in_y_self_host.py` |
| Forge Z0–Z5 thin | `tests/test_z_in_y_self_host.py` |
| H-ret1 / P3a–P3b peels | `tests/test_host_retirement_peels.py`, `tooling/run_sealed_closed_loop_native.py` |
| H-ret2 sealed run (no CPython) | `tooling/skylang_hret2`, `kernel/hret2_run.c`, `bootstrap/y0/artifacts/hret2_sealed.elf` |
| H-ret3-shaped rebuild | `tooling/rebuild_hret2.sh` |
| Host peels P2a–P2c | `tests/test_module_closed_loop_*.py` |
| Native AOT exec (no LXBVM at run) | `tests/test_wedge_native_aot.py` |
| Native closed-loop scout / ladder | [`NATIVE_CLOSED_LOOP_SCOUT.md`](NATIVE_CLOSED_LOOP_SCOUT.md), `tooling/native_lxb_ladder/` |
| Mouth A–F remaining climb | [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) |
| Mouth A0 elf_gen gap | [`MOUTH_A_ELF_GEN_GAP.md`](MOUTH_A_ELF_GEN_GAP.md) |
| Mouth E Z3 TCB (locked E3) | [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md) |
| Mouth F install sketch | [`ZERO_PYTHON_INSTALL_V0.1.md`](ZERO_PYTHON_INSTALL_V0.1.md) |
