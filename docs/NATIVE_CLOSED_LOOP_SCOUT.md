# Native / non-Python LXB exec scout (post-C1x)

Companion to [`CLOSED_LOOP_C1.md`](CLOSED_LOOP_C1.md) / [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md).  
**Date:** 2026-08-15 · **Verdict:** Phases 1–8 sealed (N1a–N3d + peels + Floor 11 through F11n + Z0–Z5 + H-ret2 through Z4 parse→lower on C-kernel); **Python still stages AOT + subject attach** (not zero-Python). Ladder: [`tooling/native_lxb_ladder/`](../tooling/native_lxb_ladder/).

## Witnessed today (execute wedge)

[`tests/test_wedge_native_aot.py`](../tests/test_wedge_native_aot.py) — LXB → AOT ELF → OS exec (Python still stages AOT):

- Flat ADD + `SYS_PRINT` / `SYS_EXIT`
- CALL/RET, nested CALL/RET, recursive fib
- Multi-byte stdout from multiple `SYS_PRINT`
- Reg-offset STORE/LOAD spill (x86 SIB + AArch64)
- Small Y self-host pipeline artifacts (`run_lxb_native_print_byte`)
- **N1a (landed):** embed LXB `static_data` in ELF + bump `SYS_ALLOC` past code/static; tiny hand LXB peeks static, two allocs, store/load round-trip, 1-byte print vs Python VM
- **N1b (landed):** 2 MiB VM-linear ELF window (BSS) + `vm_plants` at pack_base (~150k) and scratch (~1.5M); tiny hand LXB peeks both, print sum vs Python VM
- **N1c (landed):** opt-in `sys_print_words` AOT mode — native stdout captures full i64 `SYS_PRINT` words (>255) vs Python `vm.stdout`; default 1-byte wedge unchanged
- **N1d (landed):** tiny module-pipeline slice — host module pipeline + `static_data`; native AOT peeks `entry_fid` and prints sealed fingerprint (insn-word count + eval) vs Python VM; not 37k driver / not full word dump
- **N2a (landed):** real module-pipeline insn words for `native_wedge_n1d.ly` (`run_y0_self_host_module_pipeline_words` + `words_to_lxb`) AOT-exec with `sys_print_words` vs Python VM stdout/eval; not N1d fingerprint slice
- **N2b (landed):** thicker declared subject `native_wedge_n2b.ly` (multi-fn + match + nested Call2; ~137 pipeline words) — same real pipeline → AOT `sys_print_words` vs Python VM; not full y0_codegen / not 37k driver
- **N2c (landed):** frozen `y0c_module_closed_loop.lxb` + host-attached subject (`native_wedge_n1d.ly`) — native AOT stdout (pipeline insn words), first-print prefix, sealed fingerprint vs Python VM; not full C1 eval-on-native / not zero-Python
- **N3a (landed):** frozen driver + N2b-class subject (`native_wedge_n2b.ly`, ~137 pipeline words) — native AOT `sys_print_words` stdout matches Python VM; AArch64 negative `[r13±imm]` spill fix; not full C1 eval-on-native / not zero-Python
- **N3b (landed):** frozen driver + codegen/C1o-scale slice (`closed_loop_wedge_c1o_slice.ly`, **315** pipeline words) — native AOT stdout + sealed fingerprint vs Python VM; not full `y0_codegen.ly` / not zero-Python
- **N3c (landed):** frozen driver + full `y0_codegen.ly` closed-loop (**30938** pipeline words) — native AOT stdout + sealed fingerprint vs Python VM; still host-staged AOT / not zero-Python
- **N3d (landed):** frozen driver + C1s–C1x multi-fixture suite (**82–88** pipeline words each) — shared harness `witness_frozen_driver_native_matches_vm`; native stdout vs Python VM; not zero-Python / not arbitrary-subject C1

**Native `SYS_PRINT`:** default **1 stdout byte** from R1 (values **0..255**). Opt-in **`sys_print_words`** writes **8-byte LE i64** per print (`run_lxb_native_print_words`; non-zero OS exit still decodes stdout when prints present). Python LXBVM appends a full int to `vm.stdout`.

**AOT memory:** ELF maps ~**3 MiB** at `vaddr 0x400000` ([`aot_compiler.py`](../src/language_x/vm/aot_compiler.py)). VM-linear peek/poke (code/static/heap below stack) maps at `vm_linear_base` after native code; PT_LOAD `memsz` covers **2 MiB** VM-linear space (BSS tail) so pack_base / scratch-scale addrs resolve; R12 stack uses native high VA. Python VM: **2 MiB** linear from **0**.

Also: [`y0_elf_gen.ly`](../bootstrap/y0/y0_elf_gen.ly) builds a tiny ELF *inside* Python LXBVM — not a driver substitute. Wasm backends are AST/reference, not frozen-`.lxb` exec.

## Frozen closed-loop driver (C1w/C1x)

| | |
|---|---|
| Artifact | [`y0c_module_closed_loop.lxb`](../bootstrap/y0/artifacts/y0c_module_closed_loop.lxb) |
| Insts / pack_base | **37619** / **150476** ([`module_closed_loop_meta.json`](../bootstrap/y0/artifacts/module_closed_loop_meta.json)) |
| Freshness (P2a) | **landed:** `test_p2a_frozen_driver_source_hashes_match_meta` — live `y0_codegen.ly` / `y0_parse_expr.ly` / `y0_parse_c1.ly` + on-disk LXB sha256 must match sealed meta (fail-closed; rebuild: [`tooling/build_module_closed_loop_driver.py`](../tooling/build_module_closed_loop_driver.py); CI check: [`tooling/check_module_closed_loop_driver_fresh.py`](../tooling/check_module_closed_loop_driver_fresh.py)) |
| Attach API (P2b) | **landed:** `load_frozen_driver_subject_native_words(text, entry_fid)` — frozen driver + subject → native i64 print-words (`test_p2b_load_driver_subject_native_words`); still host-staged AOT |
| Subject encoding (P2c) | **landed:** `module_subject_static_data` / `attach_module_subject_static_data` — C1x header `entry_fid@0; chars@8; NUL`; no runtime scratch plants (`test_p2c_subject_encoding_no_residual_scratch_plants`); still host attaches bytes |
| On-disk static_data | empty — host attaches subject at run |
| AOT-compile | opcodes translate; ~316 KB x86 / ~197 KB aarch64 code |
| Correct native run | **partial (N3d):** driver stdout vs Python VM for C1s–C1x peels (**82–88** words each) + full `y0_codegen.ly` (**30938** words); N3b C1o-scale (**315**), N3a N2b-class (~137), N2c tiny also green; still host-staged AOT / not zero-Python |

Syscall mix in image includes many `SYS_PRINT`, `SYS_ALLOC`, `SYS_ENC`, `SYS_ASSERT`. Prefer `sys_print_words` for driver-scale prints (≫ 255).

## Hard gaps (why C1 cannot “just AOT”)

1. **Address model (partial)** — **N1b landed:** 2 MiB VM-linear window + `vm_plants` for high static; **N2c/N3a landed:** frozen driver R12/R13 stack+FP seed + direct `[r13±imm]` spills (AArch64 LDUR for negative offsets); **N3c/N3d landed:** full driver + full codegen subject stdout match; C1s–C1x peel fixtures also green under shared harness; arbitrary closed-loop subjects / zero-Python still open.
2. ~~**`static_data` dropped**~~ — **N1a landed:** embedded after native code in PT_LOAD.
3. ~~**`SYS_ALLOC` stub**~~ — **N1a landed:** bump allocator at `ELF_BUMP_SLOT`, seeded past code+static.
4. ~~**`SYS_PRINT` width**~~ — **N1c landed (opt-in):** `sys_print_words` captures i64 prints; default 1-byte wedge unchanged. C1 driver would need this mode end-to-end.
5. **Host still stages** AOT + subject attach — not zero-Python.
6. **Pipeline scale** — **N2a** witnesses a *tiny* real pipeline LXB; **N2b** a thicker declared subject (~137 words); N1d fingerprint is not a substitute for driver words.

Compiling the frozen LXB to machine code ≠ correct closed-loop semantics.

## Smallest honest next wedge (recommended)

**Next:** **Mouth A0–A6** (Python-free AOT), then B–F. Densify Floor 11 / Forge only when a climb toward that mouth earns it. — [`docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) · [`docs/MOUTH_A_ELF_GEN_GAP.md`](MOUTH_A_ELF_GEN_GAP.md). Do **not** invent a Phase 9 form-densify auto-fab in the ladder.

| ID | Goal |
|---|---|
| **F11n** | **Landed:** `surface Ident : Ident { }` empty props — `test_f11n_surface_fingerprint_and_structural_join` |
| **Z5** | **Landed:** region text parse-in-Y — `test_z5_region_text_parse_in_y_matches_host_ir`; frozen `[12001,1,1,0,2]` |
| **H-ret2h** | **Landed:** Forge Z4 parse→lower on C-kernel — `skylang_hret2 z4`; `test_hret2h_z4_parse_lower_without_cpython`; sealed `[12002,1,1,2,1]`; still Python AOT-builds |
| **H-ret2g** | **Landed:** Forge Z3 z_parse on C-kernel — `skylang_hret2 zparse`; `test_hret2g_z_parse_without_cpython`; sealed `[12001,1,1,2,1]`; still Python AOT-builds |
| **Z4** | **Landed:** Z0 parse→lower join — `test_z4_parse_then_lower_matches_z1`; frozen `[12002,1,1,2,1]` |
| **F11m** | **Landed:** seam `invoke Ident()` name-only — `test_f11m_invoke_fingerprint_and_structural_join` |
| **H-ret2f** | **Landed:** Floor 11 F11h wedge on C-kernel — `skylang_hret2 f11`; `test_hret2f_lx_parser_f11h_without_cpython`; still Python AOT-builds |
| **Z3** | **Landed:** Z0 `.z` text parse-in-Y — `test_z3_z_text_parse_in_y_matches_host_ir`; frozen `[12001,1,1,2,1]` |
| **F11l** | **Landed:** `stream Ident : Type` — `test_f11l_stream_fingerprint_and_structural_join` |
| **P2a** | **Landed:** fail-closed freshness gate — live bootstrap source sha256 + frozen LXB must match `module_closed_loop_meta.json` (`test_p2a_frozen_driver_source_hashes_match_meta`; rebuild `tooling/build_module_closed_loop_driver.py`) |
| **P2b** | **Landed:** minimal attach API — `load_frozen_driver_subject_native_words(text, entry_fid)` in [`ir_builder.py`](../src/language_x/bootstrap/ir_builder.py) (`test_p2b_load_driver_subject_native_words`) |
| **P2c** | **Landed:** denser/documented subject static_data encoding — `module_subject_static_data`, `parse_module_subject_static_data`, `attach_module_subject_static_data`; legacy scratch plants quarantined; `test_p2c_subject_encoding_no_residual_scratch_plants` |

Host still stages AOT + subject attach. Floor 11 denser (F11e–F11g) is on the Loom-in-Y track — not a substitute for Forge-in-Y.

## Explicit non-claims

- Closed-loop / C1x without Python LXBVM
- Zero-Python **full** toolchain / throw away host for Loom parse-prove
- H-ret2 for arbitrary programs (sealed word-print fixture only)
- Wasm or `y0_elf_gen` as the closed-loop runtime
- “Opcodes translate ⇒ driver runs native”
- N2a ⇒ full module/codegen driver on native
- N2b ⇒ full y0_codegen / frozen 37k driver on native
