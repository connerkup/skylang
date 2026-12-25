# SkyLang Stack Identity & Isolation

**Status:** identity + honesty (2026-08-15; updated 2026-12-25)  
**Canonical repo:** [`connerkup/skylang`](https://github.com/connerkup/skylang)  
**Companion:** [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md), [`ARCHITECTURE_SPECIFICATION.md`](ARCHITECTURE_SPECIFICATION.md), [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md), [`ROADMAP.md`](ROADMAP.md)

> **Superseding Product Decision (2026-12-25):** The bare-metal `Clay Y0 -> ELF` product-TCB destination recorded on `2026-08-15` below is **formally archived as historical research (`W landed`)**. The active product architecture is **Loom** (verified specification/control plane + `screen`) + **locked zero-dependency Rust `skylang-e3` verifier** (proof-checking TCB) + **standard production targets** (PostgreSQL + TypeScript/Express today; optional Rust/Workers later) + **Polyglot Fabrics** (with **Forge `.z` -> Clay `.ly` -> Wasm 1.0** as the built-in sandboxed compute-kernel fabric). The active toolchain retirement goal is graduating the zero-dependency Rust compiler (`skylang-core` + `skylang-e3` + `skylang-emit`) to retire Python from the CLI/toolchain. See [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md).

---

*Historical identity record (2026-08-15, Plane A archived 2026-12-25) preserved below:*


## 1. What SkyLang is

**SkyLang** is the product name for the **skyscraper triad**.

**Product TCB (user-locked 2026-08-15):** Loom → Forge → Clay → machine. LXB and Z3 are **host scaffolds**. Truth is **by construction**, not by solver.

```
Loom (Language X)  →  Forge (Language Z)  →  Clay (Language Y)  →  machine (ELF)
   .lx specs              .z joints/patches        .ly / Y0 trees      tiny kernel
```

Y0 tagged trees (`bootstrap/y0/ir.md`) are Clay’s subject IR. **LXB bytecode**, the Python LXBVM, host `aot_compiler.py` (LXB→ELF), and **Z3** are how the Python host climbed; they are **not** floors to re-host. Host LXB word-dumps and host Z3 may remain **oracles / witnesses**. Craftsman SMT, if any, stays on the optional `pip` SDK.

Today that stack is still **driven** by a **Python host package** (`language-x`):

- Lark grammars, semantic IR, Z3 discharge (scaffold), fail-closed emitters
- Clay Y0 climb under the **M6g-B thin lock** (≤3 params / Call0–3), executed inside a **Python LXBVM** (scaffold)
- Downstream emissions (SQL, TypeScript, …) as *artifacts* / Studio **client**, not the definition of the stack
## 2. What SkyLang is not

| Confusable thing | Correct boundary |
|---|---|
| **World-model / ML runtimes** | Separate systems; SkyLang is strictly a deterministic specification and compiler stack. |
| **LLM / prompt system** | Compilation and proofs are deterministic and host-bound. |
| **“Entire skyscraper / zero Python”** | **Not true today.** Host retirement is a future witnessed rung. |
| **“All The Way Down” demos** | Product surfaces. Claim only what tests witness. |

## 3. Naming

| Say this | Means |
|---|---|
| SkyLang | Product / stack umbrella |
| Loom / Language X | Spec language (`.lx`) |
| Clay / Language Y | Thin IR + `bootstrap/y0/` |
| Forge / Language Z | Systems / patch layer (host-lowered today) |
| Skyscraper honesty | Witnessed rungs only |

## 4. Load-bearing vs aspirational

**Load-bearing today:** see the band table in [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md) (H0 host TCB → H2 thin self-apply).

Short version:

- Python host: `src/language_x/` (parser, semantics, verify, VM, emitters, CLI) — **H0**
- Y0 thin self-apply on `y0_heap` — **H2** (still boots via Python VM)
- `y0_codegen.ly` clay_to_ir + dual-surface Call3 + frozen seed/plant-IR + Call3 corridor + plant-driver S1==S0 + **C1 closed-loop** (**30938** words; **C1s–C1x** peels) + **N1a–N3d** native execute + **P2a–P2c** peels — **H2** / H2+ (host attaches subject `static_data`; AOT staging Python; not zero-Python)
- LX-in-Y / Floor 11 — **declared subset F11a–F11n** (`stream` + `invoke` name-only + `surface` empty props); still host-staged; not full grammar / not load-bearing Loom
- Zero-Python **full** install / self-hosted Forge — **H4 aspirational**; Phase 4 thin Z0–Z5 landed; **H-ret2** is a sealed-fixture run path only

## 5. Current priorities

- **Next:** hold densify / full Lark / Z3-in-Y on the **machine** path. Parallel emit track: [`PROOF_POTENT_EMIT_V0.1.md`](PROOF_POTENT_EMIT_V0.1.md) (**V0–V2 landed**; **V3** optional Python parity). Grow Loom/Forge forms only when a lowering can bear them. Not a replica of full `language_x.lark` / Z3-in-Y / LXBVM-in-Y. [`TCB_MVP.md`](TCB_MVP.md) · [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md).
- **Landed (option C + Phases 5–8 sealed + W):** **F11h–F11n**; **Z0–Z5**; **P3a–P3b**; **H-ret1-shaped**; **H-ret2** through **H-ret2h**; **H-ret3** seed rebuild; Mouths **A–F**; **G1–G3**; **H1–H3**; **W** sealed-mvp tarball **compiles** (G2 Call2); **B3-lite** named compile seed. Host oracles beside the chain; not CompCert / not full Loom.
- **Hold:** guarantee vocabulary expansion; NL → Loom GCD; full Loom grammar in Y overnight; CompCert-grade claims; Z3-in-Y; LXB as a product floor; UI-first as the product story.
- **Locked (emit track):** SQL + outbox + TypeScript + OpenAPI (V2); `view`/Web quarantined secondary — [`PROOF_POTENT_EMIT_V0.1.md`](PROOF_POTENT_EMIT_V0.1.md).

## 6. Cross-links

| Need | Doc |
|---|---|
| **Active toolchain & Y0 archive ADR** | [`ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md`](ADR_RUST_TOOLCHAIN_AND_Y0_ARCHIVE.md) |
| **Product TCB MVP** | [`TCB_MVP.md`](TCB_MVP.md) |
| **Proof-potent emit (host)** | [`PROOF_POTENT_EMIT_V0.1.md`](PROOF_POTENT_EMIT_V0.1.md) |
| **Golden scout harness** | [`GOLDEN_SCOUT_HARNESS_V0.1.md`](GOLDEN_SCOUT_HARNESS_V0.1.md) |
| **Golden subject (dual-plane)** | [`GOLDEN_SUBJECT_V0.1.md`](GOLDEN_SUBJECT_V0.1.md) · Medusa pin [`GOLDEN_KERNEL_MEDUSA.md`](GOLDEN_KERNEL_MEDUSA.md) · G4 [`GOLDEN_MEDUSA_G4.md`](GOLDEN_MEDUSA_G4.md) |
| **Golden autofab** | [`GOLDEN_AUTOFAB_V0.1.md`](GOLDEN_AUTOFAB_V0.1.md) |
| **Full path to host retirement** | [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) |
| **Mouth A elf_gen gap** | [`MOUTH_A_ELF_GEN_GAP.md`](MOUTH_A_ELF_GEN_GAP.md) |
| **Mouth E Z3 TCB (locked E3)** | [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md) |
| **Mouth F install sketch** | [`ZERO_PYTHON_INSTALL_V0.1.md`](ZERO_PYTHON_INSTALL_V0.1.md) |
| **TCB vs self-host degrees** | [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md) |
| Devlog / decisions | [`../DEVLOG.md`](../DEVLOG.md) |
| Honest status | [`ROADMAP.md`](ROADMAP.md) |
| Bootstrap plan | [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) |
| Progress table | [`BOOTSTRAP_PROGRESS_M6.md`](BOOTSTRAP_PROGRESS_M6.md) |
| Architecture | [`ARCHITECTURE_SPECIFICATION.md`](ARCHITECTURE_SPECIFICATION.md) |
| Thesis (posture) | [`SKYSCRAPER_THESIS_V0.1.md`](SKYSCRAPER_THESIS_V0.1.md) |
