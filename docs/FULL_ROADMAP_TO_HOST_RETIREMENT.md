# Full SkyLang roadmap — light at the end of the tunnel

> **ARCHIVED (2026-12-25):** This bare-metal host-retirement track (`Loom -> Forge -> Clay Y0 -> ELF`, Plane A) is formally archived as a completed historical research milestone (`W landed`). It is no longer a product destination. Active product direction has moved to retiring Python from the SkyLang compiler/CLI toolchain via the zero-dependency Rust `skylang` binary while emitting standard production runtimes: see [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md) and [`ROADMAP.md`](ROADMAP.md).

**Status:** archived historical map (2026-08-16; formally archived 2026-12-25) · **Checkpoint:** Mouths **A–F** + **G1–G3** + **H1–H3** + **W landed** (sealed-mvp compiles); Phase 8 sealed; **Next:** hold densify ([`TCB_MVP.md`](TCB_MVP.md))  
**Posture:** [`SKYSCRAPER_THESIS_V0.1.md`](SKYSCRAPER_THESIS_V0.1.md) · **Altitude:** [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md) · **Ops status:** [`ROADMAP.md`](ROADMAP.md) · **Native scout:** [`NATIVE_CLOSED_LOOP_SCOUT.md`](NATIVE_CLOSED_LOOP_SCOUT.md) · **AOT gap:** [`MOUTH_A_ELF_GEN_GAP.md`](MOUTH_A_ELF_GEN_GAP.md) · **MVP spec:** [`TCB_MVP.md`](TCB_MVP.md)

Prefer witnessed altitude over aspiration. This document is the **ordered critical path** to host retirement — not a wish list.

---

## Destination (the light)

From the skyscraper thesis:

> Loom (X) specs with real invariants → Forge (Z) joints → Clay (Y) compilers written in Clay → **machine** (ELF/Wasm), with a **tiny auditable kernel**, **zero semantic drift**, and eventual **host retirement**.

**Tunnel exit (locked 2026-08-15):** product TCB is **Loom → Forge → Clay → machine** (ELF + tiny kernel). LXB and Z3 are **host scaffolds**. Truth is **by construction**, not by solver (**E3**). Studio is a **client, not TCB**. Grow Loom/Forge forms only when a lowering can bear them — not a replica of host Lark/Z3/LXBVM. Optional `pip` SDK may keep host Z3 as an oracle.

**Full MVP of that TCB** ([`TCB_MVP.md`](TCB_MVP.md)): sealed `mvp.lx → mvp.z → Clay / Y0 trees → ELF → kernel/hret2_run` with native eval **42**, **no** `import z3` and **no** Python LXBVM on the product witness. **W landed** for sealed fixtures (tarball **compiles** via native seed). Mouths **A–F** bought the **run** path; **G1–G3** bought produce; **H1–H3** peeled compile. Host Lark / `z_to_y` / `aot_compiler.py` remain **oracles** beside the chain (seed build once). Not full Loom grammar / not CompCert / not host retirement of oracles.

Phases **1–8 sealed**. **W** is the sealed-mvp light — not a replay of `A-n1d` → `F1`. Remaining tunnel after W: densify only when a lowering can bear it; peel oracles later.

```text
NOW (W landed: sealed mvp compiles via tarball; G1–G3 + H1–H3 + A–F)
  → hold Phase 9 densify / full Lark / Z3-in-Y
  → grow Loom/Forge only when a lowering can bear them
  → later: peel host oracles (not a weekend)
```

---

## Where you stand (checkpoint)

| Layer | Truth today |
|---|---|
| Loom X | Host Lark + Z3 + emitters (**H0**) |
| Forge Z | Host `z_to_y` (**H0**) + thin **Z0–Z5** in Y (not self-hosted Forge) |
| Clay Y0 | Thin self-apply + **C1a–C1x** closed-loop on **Python LXBVM** (**H2**) |
| Native AOT | **N1a–N3d** landed (Phase 1 exit); staging still Python |
| Floor 11 | **F11n landed** — `surface Ident : Ident { }` empty props + fp/structural tag 12 |
| H-ret2 | **Landed through H-ret2h** (tiny / n1d / n2b / C1o / codegen / f11 / zparse / z4) |
| Install | Python package — not zero-Python |
| Next | Hold densify ([`TCB_MVP.md`](TCB_MVP.md)): **W landed** (sealed-mvp tarball **compiles**; G1–G3 + H1–H3). Not a host-stack replica. Not a Phase 9 form-densify auto-fab. |

Ladder: [`tooling/native_lxb_ladder/`](../tooling/native_lxb_ladder/).

---

## Phase map (ordered; do not skip)

### Phase 1 — Full closed-loop on native (TCB shrink at *run*)

**Why first:** Clay→machine without Python VM is the purity move (Michael / thesis). Floor 11 before this is race-to-top.

| Rung | Witness | Exit criterion |
|---|---|---|
| **N3a** | Frozen driver + **N2b-class** subject; native stdout/eval match VM | Thicker than `native_wedge_n1d.ly` |
| **N3b** | Frozen driver + **codegen slice / C1o-scale** subject on native | Declared slice same-bytes or sealed eval |
| **N3c** | Frozen driver + **full `y0_codegen.ly`** closed-loop on native | **30938** words (or sealed equivalent) match host C1 path |
| **N3d** | Multi-fixture native closed-loop suite (C1s–C1x wedges) | Prior closed-loop pytest witnesses have native twin or shared harness |

**Still host-staged:** AOT compiler + subject attach remain Python. Phase 1 only removes **Python LXBVM at run** for closed-loop.

**Light after P1:** “The compiler image that closes the loop runs as machine code.”

Sprints wired (not auto-run): [`tooling/native_lxb_ladder/sprints.json`](../tooling/native_lxb_ladder/sprints.json) **N3a–N3d**.

### Phase 2 — Host peels (make the *staging* story truer)

| Rung | Witness |
|---|---|
| **P2a** | Auto-rebuild frozen driver on codegen/parse change (CI/flex gate) — **landed** (`test_p2a_frozen_driver_source_hashes_match_meta`; rebuild: `tooling/build_module_closed_loop_driver.py`) |
| **P2b** | Minimal attach API: one documented entry (“load driver + subject → native words”) — **landed** (`load_frozen_driver_subject_native_words`; `test_p2b_load_driver_subject_native_words`) |
| **P2c** | Denser subject encoding / drop residual plants — **landed** (`module_subject_static_data` layout + `attach_module_subject_static_data`; `test_p2c_subject_encoding_no_residual_scratch_plants`) |

**Light after P2:** closed-loop native path is boring infrastructure, not a heroic plant ritual. **Phase 2 exit.**

### Phase 3 — Loom-in-Y (Floor 11 → load-bearing)

Only after Phase 1 exit (thesis: don’t advance LX-in-Y before the clay execute floor bears weight).

| Rung | Witness |
|---|---|
| **F11e** | Structural kind-tag digest join + `store Ident : Type` + entity `field: Type` | **landed** |
| **F11-parse** | LX text → Y IR for a sealed grammar slice without host Lark for that slice | **landed (F11f)** |
| **F11-emit-bridge** | Thin: Y-parsed LX discharges a known guarantee set or emits one surface | **landed (F11g)** |

**Light after P3:** “Specification language starts living in Clay,” still not full Loom.

### Phase 3.5 — Floor 11 densify (Lane A; parallel with Phase 4)

| Rung | Witness |
|---|---|
| **F11h** | One new declared form (`stitch`) + fingerprint/structural joins |
| **F11i** | Clay-tagged IR slice (magic 11013; ADT-ish tags; not full Loom AST) |
| **F11j** | Y-parsed sealed LX → one host-differential emit (thin TS stitch stub) |
| **F11k** | Attach peel: shared helper reduces plant-ASCII ritual in Floor 11 tests |

### Phase 4 — Forge-in-Y (thin Z0–Z5 landed)

| Rung | Witness |
|---|---|
| **Z0** | Declared Z subset fixture + sealed host `lower_z_to_y` oracle |
| **Z1** | Subset `.z` → Y lowerer (planted Z IR tags); differential vs `z_to_y.py` |
| **Z1b** | Region-arena checkpoint/reset subset differential |
| **Z2** | Patch/joint subset weave differential (non-blocking for merge) |
| **Z4** | Y-parsed Z0 ASCII → `z_lower` without host `plant_z_ir_words`; sealed words `[12002, 1, 1, 2, 1]` |
| **P3a** | Sealed closed-loop CLI invokes prebuilt native ELF without `VirtualMachine` at run |
| **P3b** | Wrapper path for sealed fixture without interactive `pip` session |

### Phase 5 — Host retirement (the tunnel mouth)

Merge readiness: **F11j** + **Z1** + **P3a** landed (2026-08-13 option C).

| Rung | Witness |
|---|---|
| **H-ret1** | **Landed (shaped):** sealed CLI / prebuilt ELF OS-exec without `VirtualMachine` at run — `tests/test_host_retirement_peels.py::test_hret1_sealed_cli_invoke_without_vm` (+ P3a). Python may still AOT-build. |
| **H-ret2** | **Landed through H-ret2e:** C-kernel run of tiny / n1d (14w eval 42) / n2b (137w eval 30) / C1o (315w) / full `y0_codegen.ly` (**30938** words). CLI: `tooling/skylang_hret2 [tiny\|n1d\|n2b\|c1o\|codegen]`. Python still AOT-rebuilds. Not CompCert / not full Loom install. |
| **H-ret3** | **Landed (shaped, sealed subset):** `tooling/rebuild_hret2.sh` regenerates ELF + C kernel; runner still matches expected words. Not a Forth/Lisp catastrophe of the whole stack. |

**Light = H-ret2+** for the *sealed fixture*. Docs still refuse CompCert-grade claims and “throw away Python for Loom parse/prove.”

### Phase 6 — Triad on the sealed path (sealed — auto-fab)

Thin reversible rungs only. Same ladder: worker → pytest gate → checker.

| Rung | Witness |
|---|---|
| **H-ret2f** | **Landed:** Floor 11 F11h LX wedge (`closed_loop_wedge_f11h.ly`) AOT + C-kernel run; fingerprint word matches host F11h. `skylang_hret2 f11`. Still Python AOT-builds. |
| **Z3** | **Landed:** Y `parse_z_ir` on planted `z_subset_add.z` ASCII; sealed tags `[12001,1,1,2,1]` vs frozen dump; host Lark not on witness path. Still host-staged driver/ASCII. |
| **F11l** | **Landed:** `stream Ident : Type` (store-shaped) + fingerprint (+10000000×n_stream) / structural tag **10**; wedge `closed_loop_wedge_f11l.ly`; `test_f11l_stream_fingerprint_and_structural_join`. Still host-staged — not full Loom. |

**Not in this tranche:** Python-free AOT, full `language_x.lark` / `language_z.lark`, CompCert, invariant expressions, `view`.

### Phase 7 — Forge parse as machine + parse→lower + invoke (sealed — auto-fab)

Thin reversible rungs only. Same ladder: worker → pytest gate → checker.

| Rung | Witness |
|---|---|
| **H-ret2g** | **Landed:** `z_parse.ly` + `z_subset_add.z` AOT + C-kernel run; stdout matches Z3 IR tags `[12001, 1, 1, 2, 1]`. `skylang_hret2 zparse`. Still Python AOT-builds. |
| **Z4** | **Landed:** Y `parse_z_ir` → `z_lower` join on planted `z_subset_add.z` ASCII; sealed lower words `[12002, 1, 1, 2, 1]` vs frozen dump; no host `plant_z_ir_words` / `parse_z_source` on witness path. Still host-staged driver/ASCII. |
| **F11m** | **Landed:** seam `invoke Ident()` name-only + fingerprint (+100000000×n_invoke) / structural tag **11**; wedge `closed_loop_wedge_f11m.ly`; `test_f11m_invoke_fingerprint_and_structural_join`. Still host-staged — not full Loom. |

**Not in this tranche:** Python-free AOT, full grammars, CompCert, invoke arguments, `view`.

### Phase 8 — Z4 as machine + region parse + surface (sealed — auto-fab)

Thin reversible rungs only. Same ladder: worker → pytest gate → checker.

| Rung | Witness |
|---|---|
| **H-ret2h** | **Landed:** Z4 parse→lower AOT + C-kernel run; stdout matches `[12002, 1, 1, 2, 1]`. `skylang_hret2 z4`. |
| **Z5** | **Landed:** Y parses `z_subset_region.z` ASCII; sealed IR tags `[12001, 1, 1, 0, 2]`; no host Lark on witness path. |
| **F11n** | **Landed:** `surface Ident : Ident { }` (empty props) + fingerprint (+1000000000×n_surface) / structural tag **12**; wedge `closed_loop_wedge_f11n.ly`; `test_f11n_surface_fingerprint_and_structural_join`. Still host-staged — not full Loom. |

**Not in this tranche:** Python-free AOT, full grammars, CompCert, invariant expressions, `view`.

---

## Mouth map (post-Phase 8 — retargeted to TCB MVP)

Normative exit, in/out TCB, fixture, and honesty bounds: [`TCB_MVP.md`](TCB_MVP.md). Keep Mouth letters so A0–A2 / B0 / C0 / D0 / E3 artifacts still count. Change **aims**, not history.

Do **not** wire Mouth A–F as `native_lxb_ladder` Phase 9 form-densify sprints. Do **not** treat full `language_x.lark` / Z3-in-Y / LXBVM-in-Y as the MVP. Thin lock (Call0–3 / ≤3 locals) stays locked. CompCert / NL→Loom / guarantee-vocab stay held.

Gap scout for Mouth A: [`MOUTH_A_ELF_GEN_GAP.md`](MOUTH_A_ELF_GEN_GAP.md). Z3 TCB lock: [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md). Install sketch: [`ZERO_PYTHON_INSTALL_V0.1.md`](ZERO_PYTHON_INSTALL_V0.1.md).

### Mouth A — Clay → machine (n1d-class 42)

**Product aim:** Y0 trees emit ELF that OS-execs **42**. Grow `y0_elf_gen.ly` / codegen toward **direct machine** for the n1d-class subject. Do **not** treat N1–N3 LXB parity as the MVP. Host `aot_compiler.py` stays an oracle. **A-seed landed** — `tooling/build_elf_gen_seed.py` → `elf_gen_seed.elf` runs native `compile_bytecode_to_elf` and streams eval-42 ELF; still host-built.

A1–A2 (`"OK"` differential) stay as history. **A-n1d** and **A-seed** **landed**. Host-staged elf_gen / host-built seed; not the product witness. A3+ only if a later fixture needs peek/alloc/`sys_print_words`.

| Rung | Witness | Status |
|---|---|---|
| **A0** | Gap map: `y0_elf_gen.ly` vs `aot_compiler.py` | **landed** [`MOUTH_A_ELF_GEN_GAP.md`](MOUTH_A_ELF_GEN_GAP.md) |
| **A1** | Same 6-insn `"OK"` fixture: Y elf_gen vs host AOT native run match (bytes need not match) | **landed** `tests/test_y0_elf_gen.py` |
| **A2** | Real LXB insn words (not a hardcoded dummy list) ingested by `compile_bytecode_to_elf` | **landed** `tests/test_y0_elf_gen.py` |
| **A-n1d** | n1d-class 20+22 insn fixture: Y elf_gen vs host AOT native exit **42** (bytes need not match) | **landed** `tests/test_y0_elf_gen.py::test_a_n1d_y0_elf_gen_eval42_matches_host_aot` |
| **A-seed** | Named seed `elf_gen_seed.elf`: native `compile_bytecode_to_elf` on A-n1d subject → stdout ELF OS-exec **42** | **landed** `tests/test_mouth_a4_elf_gen_seed.py::test_a_seed_emits_n1d_eval42_elf`; host `build_elf_gen_seed.py` still builds seed |
| **A3** | N1 features in Y elf_gen (static_data embed, bump `SYS_ALLOC`, 2 MiB VM-linear, `sys_print_words`) | **not landed** — gap witness `test_a3_*`; subject/native-out slot peels only |
| **A4** | Seed `elf_gen.elf` (host AOT of `y0_elf_gen.ly`); native seed compiles tiny LXB | **superseded by A-seed** (was partial: main returned 0) |
| **A5** | H-ret3 true: rebuild without `aot_compiler.py` | **not landed** — `tooling/rebuild_hret3.sh` fail-closed; `rebuild_hret2.sh` still Python AOT |
| **A6** | AOT-image S1==S0 (`elf_gen.elf` compiles itself) | **not landed** |

Chicken-egg: Python AOT compiles `y0_elf_gen.ly` once → `elf_gen.elf` → that ELF reads LXB words and writes ELF bytes → rebuild uses `elf_gen.elf`.

### Mouth B — Clay text on the path

**Exit:** sealed `.ly` (the lowered MVP body) parsed in Y and fed to Mouth A without host `parse_clay` on the witness path. Host may remain as a differential oracle.

Depends on Mouth A. B0 file-attach already landed. **B1 landed** — disk `.ly` → Y module pipeline → elf_gen eval **42** (`test_b1_sealed_ly_feeds_mouth_a_without_host_parse_clay`); host still stages elf_gen driver. B2+ is native join / kernel file-read. Today host still plants ASCII and attaches `static_data` ([`CLOSED_LOOP_C1.md`](CLOSED_LOOP_C1.md)).

| Rung | Witness |
|---|---|
| **B0** | File-read attach: `module_subject_static_data_from_path` matches in-memory attach |
| **B1** | Sealed `.ly` from disk → Y parse → elf_gen OS-exec **42** (no host `parse_clay` on subject) — **landed** |
| **B2** | Join `y0_parse_*` → `y0_codegen` → elf_gen as one native pipeline |
| **B3** | Host `parse_clay` off the witness path for TCB `.ly` sources |

### Mouth D — Forge feeds Clay (before denser Loom)

**Exit:** `bootstrap/y0/mvp/mvp.z` → `z_parse` / `z_lower` → Clay that Mouth A compiles to ELF (eval 42 or `fast_add(20, 22)`). Z4/Z5 sealed tags are not enough; they must **feed** compile. Host `z_to_y.py` oracle only. Always run Forge (identity if no joint). Full `language_z.lark` overnight remains **held**.

| Rung | Witness |
|---|---|
| **D0** | Honesty lock: Z4/Z5 are sealed-word dumps; product lowerer is still `z_to_y.py` |
| **D1** | **Landed:** `mvp.z` → Y `z_parse` → `z_lower` → `z_clay_emit` → Clay compile → elf_gen OS-exec **42**; differential vs `lower_z_to_y`; no host Lark/`z_to_y` on forge witness path |
| **D2+** | Region/patch/joints; **G2 landed** native `f1(20,22)` Call2 |
| **D-end** | Host `z_to_y` retires from the product path |

### Mouth C — Loom drives the triad

**Exit:** Y-parsed `bootstrap/y0/mvp/mvp.lx` (Floor 11 subset) **drives** Forge+Clay+ELF. F11i clay-tagged IR (11013) is the hinge; F11j TS stub is **not** the MVP emit. Host Lark oracle only. No new LX forms unless this fixture cannot be said. Full `language_x.lark` overnight remains **held**. Fingerprint-only densify is forbidden. `view` remains an open design call.

| Rung | Witness |
|---|---|
| **C0** | Honesty lock: F11j is TS stitch stub (tag 11014), **not** ELF / not load-bearing compile |
| **C1** | **Landed:** Y-parsed `mvp.lx` F11i hinge (11013) drives Forge+Clay → elf_gen OS-exec **42**; host Lark off witness path; F11j not the emit |
| **C2+** | Grow forms only when the sealed MVP program needs them |
| **C-end** | Host Lark retires for the construction-bearing subset on the compile path |

### Mouth E — No solver on the product path (**E3 locked**)

**Locked:** true by construction. Host Z3 is an optional scaffold oracle. Reimplementing Z3 in Y is out of scope. [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md).

### Mouth F — MVP install, not the universe

**Exit:** tarball of kernel, seed/self-built Clay→ELF image, `mvp.lx` / `mvp.z` / Clay sources, non-CPython CLI that runs the sealed ELF. `pip` optional. Studio **not** included. MVP install ≠ full Loom grammar.

| Rung | Witness |
|---|---|
| **F1** | **Landed:** host oracle tarball (`tooling/build_mvp_install_tarball.py`); Clay manifest `f1_mvp_install.ly` (13001); `bin/skylang` shell CLI OS-exec sealed eval **42** without CPython; Studio not included |

Kernel stays tiny (`hret2_run.c` shape). Sketch: [`ZERO_PYTHON_INSTALL_V0.1.md`](ZERO_PYTHON_INSTALL_V0.1.md). Not TCB MVP witnessed.

---

## Parallel tracks (quarantined — not on the critical path)

| Track | Role |
|---|---|
| Studio / “All The Way Down” | Product demos — claim only what tests witness |
| `view` / web surfaces | **Secondary / quarantined** — optional API consumer; not proof path. Emit: [`PROOF_POTENT_EMIT_V0.1.md`](PROOF_POTENT_EMIT_V0.1.md) |
| Proof-potent emit | SQL+outbox+TS+OpenAPI (V0–V2) — host product plane |
| Golden subject | Medusa **G1–G4 + autofab v0.1**; more loops / G5 — [`GOLDEN_AUTOFAB_V0.1.md`](GOLDEN_AUTOFAB_V0.1.md) |
| Guarantee vocab / NL→Loom | **Hold** until grammar + semantic pipeline demand it |

---

## Day-to-day rules

1. Do not replay `A-n1d` → `F1`. G0 canned emit ≠ produce; G2 Call2 ≠ N3 LXB parity; F1 runs ≠ W compiles.
2. **Mouth D before denser Mouth C.** Forge must **produce** Clay (`fast_add`), not print canned n1d. Z4 dumps and F11j stubs are not enough.
3. Each rung must pass the purity filter: sealed slices; docs refuse CompCert, overnight full-grammar, Z3-in-Y, and LXBVM-as-product-TCB. **W** is sealed-mvp witnessed; not full host retirement.
4. Phase 8 ladder **sealed**. Mouths A–F + G1–G3 + H1–H3 + **W landed**. Remaining work is hold densify / peel oracles later — not a Phase 9 form-densify auto-fab. [`tooling/native_lxb_ladder/`](../tooling/native_lxb_ladder/).

## Honesty bounds (always)

- N2c ≠ full C1-on-native
- Phase 1 ≠ zero-Python
- Floor 11 denser ≠ full Loom-in-Y
- F11l ≠ load-bearing stream semantics (thin ident type only)
- F11m ≠ load-bearing invoke semantics (name-only, no args/bodies)
- F11n ≠ load-bearing surface semantics (empty props only; no view / surface_prop bodies)
- Z3 ≠ full `language_z.lark` / self-hosted Forge / zero-Python
- Z4 ≠ full `language_z.lark` / self-hosted Forge / zero-Python (witness avoids host IR plant; host still stages ASCII/driver)
- Z5 ≠ full `language_z.lark` / self-hosted Forge / zero-Python (witness avoids host Lark; host still stages ASCII/driver)
- H-ret2g ≠ full `language_z.lark` / C-kernel run only for sealed zparse fixture / zero-Python
- H-ret2h ≠ full `language_z.lark` / C-kernel run only for sealed Z4 parse→lower fixture / zero-Python
- P3a ≠ H-ret2 install
- Phase 5 / Mouth A–F is **years-shaped careful engineering**, not a single SDK weekend
- H-ret3 true ≠ zero-Python product
- Full grammar in Y ≠ overnight
- Studio client ≠ Studio in TCB
- A1 native-run match ≠ Y elf_gen replaces `aot_compiler.py`
- H-ret2 / N3 / Floor 11 fingerprint ≠ TCB MVP
- Internal LXB encoding ≠ product LXBVM
- `ensure true` ≠ Z3 `invariant` discharge
- Identity Forge ≠ skipped Forge
- MVP install ≠ full Loom grammar
- Canned emit ≠ produce
- F1 runs a prebuilt ELF ≠ W compiles
- G2 Call2 ≠ N3 LXB parity
- W sealed-mvp compile ≠ full Loom / arbitrary `.lx`

The tunnel is long; the walls are lit through **H-ret2h** / **Z4** / **Z5** / **F11n** / Mouths **A–F** / **G1–G3** / **H1–H3** / **W**. Phase 8 **sealed**. Sealed-mvp light is **W landed** ([`TCB_MVP.md`](TCB_MVP.md)). Next is hold densify; peel host oracles later.
