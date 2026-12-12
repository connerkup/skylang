# Product TCB MVP

**Status:** **W landed** (2026-08-16) — sealed `mvp.lx`+`mvp.z` **compiles** via tarball `bin/skylang compile` (native seed; no CPython / `VirtualMachine` / triad `parse_clay` on the witness). Mouths **A–F** + **G1–G3** + **H1–H3** landed. Full host retirement / full Lark / Z3-in-Y still **not** witnessed. **Next:** hold densify; grow forms only when a lowering can bear them.  
**Product TCB (user-locked):** Loom → Forge → Clay → machine. LXB and Z3 are **host scaffolds**. Truth is **by construction**, not by solver (**E3**).

Identity: [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md) · E3: [`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md) · Doctrine: [`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md) · Living map: [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md)

Do **not** invent a Phase 9 form-densify auto-fab. This MVP is **not** a replica of host Lark / Z3 / LXBVM.

**Autofab (Mouths, not densify):** `kind: tcb_mvp` sprints `A-n1d` → `A-seed` → `B1` → `D1` → `C1` → `F1` **landed**. Produce **G1–G3** and peel **H1–H3** → **W** **landed**. Do **not** replay A–F. E3 stays locked.

---

## Exit (witnessed)

One sealed program runs this path with **no** `import z3` and **no** Python LXBVM **on the product witness**:

```text
bootstrap/y0/mvp/mvp.lx  →  bootstrap/y0/mvp/mvp.z  →  Clay / Y0 trees  →  ELF  →  kernel/hret2_run
```

Machine witness: native stdout/eval **42** (same spirit as [`native_wedge_n1d.ly`](../bootstrap/y0/native_wedge_n1d.ly): `return 20 + 22`).

Host Lark / `z_to_y.py` / LXBVM / `aot_compiler.py` may exist as **oracles** (bit-diff or run-match). They are not on the product witness path.

```text
mvp.lx (Loom) → mvp.z (Forge) → Y0 trees (Clay) → ELF → tiny kernel
```

Host oracles sit **beside** this chain. They do not sit on it.

**W (TCB MVP witnessed):** the F1 tarball (or kernel CLI) **compiles** `mvp.lx` + `mvp.z` to ELF eval 42 with no `import z3`, no `VirtualMachine`, no `parse_clay`. Run path already has no CPython; compile path must match. F1 **runs** a prebuilt ELF ≠ W **compiles**.

---

## What A–F bought (landed; W closes the sealed witness)

A collaborator can **run** a sealed ELF (exit **42**) without CPython. That alone was **not** TCB MVP witnessed — **W** is the sealed-mvp compile witness.

| Mouth | Landed | Still true |
|---|---|---|
| **A-n1d** | Clay `y0_elf_gen` ELF exits 42 for a 4-insn 20+22 fixture | Host `parse_clay` + LXBVM stages elf_gen (oracle / non-W path) |
| **A-seed** | Named seed streams that ELF on stdout | Seed still built by Python AOT once |
| **B1** | Disk `.ly` → Y pipeline → elf_gen 42; no `parse_clay` on the **subject** | **H1** peels LXBVM off the elf_gen **exec** step |
| **D1** | `mvp.z` parse/lower/emit → Clay | **G1:** host-differential `f1`; ELF 42 from this Clay is **G2** |
| **C1** | Y-parsed `mvp.lx` F11i hinge → Forge `f1` + Loom Call2 harness → ELF 42 | **H2** seals product Clay/words; live C1 may still host-stage |
| **F1** | Tarball + non-CPython `bin/skylang` **runs** prebuilt `fixtures/mvp_eval42.elf` | **W** adds `compile`; Studio not included |

Historical A–F compile paths (`run_b1_*`, `run_d1_*`, `run_c1_*`) may still use host `parse_clay` + LXBVM as oracles. Product **W** witness uses sealed insn words + native seed (`run_h1_*` / `run_h2_*` / `run_w_*`).

A–F landed ≠ TCB MVP witnessed (historical). **W** is the sealed-mvp witness.

---

## Honesty hole: canned emit ≠ produce

[`../bootstrap/y0/lx_clay_emit.ly`](../bootstrap/y0/lx_clay_emit.ly) **G3 landed** — shape-gate then prints Call2 harness `fn main() { return f1(20, 22) }` naming the Forge joint (not canned `20 + 22`). [`../bootstrap/y0/z_clay_emit.ly`](../bootstrap/y0/z_clay_emit.ly) **G1 landed** — host-differential `fn f1(a0, a1) { return (a0 + a1) }`. **G2 landed** — Call2 through elf_gen exits 42. Product C1 Clay = Forge `f1` + Loom harness ([`g2_call2.ly`](../bootstrap/y0/mvp/g2_call2.ly) shape).

G0 honesty: C1 was **shape-gate + canned n1d** until G3. Canned emit ≠ produce.

**Locked next:** hold Phase 9 densify / full Lark / Z3-in-Y. Grow Loom/Forge forms only when a lowering can bear them.

---

## In the MVP TCB

- Construction-bearing Loom subset (fixture below) — fail-closed, totality by construction
- Forge lower — **always** in the path (identity joint if no patch, or sealed `mvp.z`)
- Clay Y0 trees ([`../bootstrap/y0/ir.md`](../bootstrap/y0/ir.md)) + emit to **ELF**
- Tiny kernel ([`../kernel/hret2_run.c`](../kernel/hret2_run.c))
- One-time named seed of the Clay→ELF compiler until it rebuilds itself

## Out of the MVP TCB

- Python LXBVM as executor
- Z3 / certificates / foreign solver
- Full `language_x.lark` / `language_z.lark`
- `view`, Studio, SQL/TS emitters
- CompCert, NL→Loom, guarantee-vocab expansion
- N3-complete LXB AOT-in-Y as a product goal

## LXB honesty

Clay may keep a thin insn encoding **inside** the compiler (today: LXB words feeding [`../bootstrap/y0/y0_elf_gen.ly`](../bootstrap/y0/y0_elf_gen.ly)). The **observed** product interface is `.ly` / Y0 trees → ELF. Public `.lxb` and the Python VM are scaffolds, not floors to re-host. Internal LXB encoding ≠ product LXBVM.

---

## Sealed MVP fixture (construction-bearing)

Names locked. Sources live under [`../bootstrap/y0/mvp/`](../bootstrap/y0/mvp/).

| Path | Role |
|---|---|
| `bootstrap/y0/mvp/mvp.lx` | Floor 11–shaped Loom. No `invariant` expressions, no `view`, no invoke args. Totality-safe: nothing for Z3 to decide. **G3** may add a thin `stitch` (F11h) so Loom names the Forge joint. |
| `bootstrap/y0/mvp/mvp.z` | Forge joint. Start from [`../bootstrap/y0/z_subset_add.z`](../bootstrap/y0/z_subset_add.z) (`fast_add`). The lower **always runs**. Identity Forge ≠ skipped Forge. |
| Clay result | Y0 module whose machine behavior is **eval 42** — **G1+** is real `fast_add` plus a named harness, not canned n1d main. |

Example `mvp.lx` shape today (C1; G3 may add stitch):

```text
system Mvp {
  entity E { x: Int }
  store S : E
  contract Run() {
    onExecute {
      ensure true else reject("x")
    }
  }
}
```

`ensure true` ≠ Z3 `invariant` discharge. `mvp.lx` as written cannot denote 20+22. Do **not** invent invoke-args overnight. Use stitch (already F11h) or a named Clay harness.

Fail closed if the `.lx` needs Z3, `@unsafe`, unbounded `while`, or non-adjudicable ambiguity.

The first honest join: Y-parsed LX + Y-lowered Z **produce** that Clay. Not F11j TS-stitch (magic 11014). Not Z4 word-dump `[12002, 1, 1, 2, 1]` alone. F11i clay-tagged IR (magic 11013) is the Loom hinge. Canned emit ≠ produce.

---

## Ordered climb (Mouths A–F history)

Keep Mouth letters so A0–A2 / B0 / C0 / D0 / E3 artifacts still count. Mouths **A-n1d → F1 landed**. Do not wire this as Phase 9 form-densify. TCB MVP mouths were a separate ladder tranche (`kind: tcb_mvp`).

### T0 — this spec

This document. Living maps point **Next** at post-W holds (not replay A–F; not densify overnight).

### Mouth A — Clay → machine

**A-n1d** and **A-seed** **landed**. Host-staged elf_gen / host-built seed; not the product witness. A3+ only if a later fixture needs peek/alloc/`sys_print_words`. **G2 landed** Call2 native (not N3 LXB parity). x86 stack seed still absent.

### Mouth B — Clay text on the path

**B0** / **B1 landed**. **H1 / B2 landed** — native elf_gen seed compile (`test_h1_*`); module-driver LXB may still emit insn words as oracle for non-sealed subjects.

### Mouth D — Forge feeds Clay

**D1 landed** — parse/lower/emit feeds Clay. **G1 landed** — `z_clay_emit` is host-differential `fn f1(a0, a1) { return (a0 + a1) }`, not canned n1d (`test_g1_z_clay_emit_fast_add_matches_host`). **G2 landed** — named harness `main { return f1(20, 22) }` through elf_gen exits 42 (`test_g2_fast_add_call2_elf_eval42`).

### Mouth C — Loom drives the triad

**C1 landed** — F11i hinge; F11j is **not** the MVP emit. **G3 landed** — Loom harness names Forge `f1`; product Clay is Call2 (not canned n1d).

### Mouth E — E3 locked

True by construction. MVP pytest: product witness module does not `import z3`. Host `src/language_x/verify/` may still exist unused.

### Mouth F — MVP install

**F1 landed** — tarball CLI **runs** a prebuilt ELF without CPython. **W landed** — tarball **compiles** sealed mvp via `bin/mvp_compile.elf` (`test_w_tarball_skylang_compile_writes_eval42`). Studio not included. MVP install ≠ full Loom grammar.

---

## Produce then peel — landed through W

Do **not** replay `A-n1d` → `F1`. **G1–G3** and **H1–H3** → **W landed** for sealed mvp.

### Produce (landed)

- **G0** — Honesty lock: C1 Loom canned emit ≠ produce. Pytest/docs say so.
- **G1** — **Landed:** `z_clay_emit` emits host-differential `fast_add` Clay (`fn f1(a0, a1) { return (a0 + a1) }`), not canned main (`test_g1_z_clay_emit_fast_add_matches_host`).
- **G2** — **Landed:** elf_gen native `main { return f1(20, 22) }` / `fast_add(20, 22)` exit 42 (**Call2**) (`test_g2_fast_add_call2_elf_eval42`). AArch64 x12 stack seed + CALL/RET match host convention. Not N3 LXB parity. Host-staged elf_gen VM.
- **G3** — **Landed:** Loom names the joint. `lx_clay_emit` prints Call2 harness `return f1(20, 22)` (not canned `20 + 22`); C1 product Clay = Forge `f1` + harness (`test_c1_mvp_lx_drives_triad_elf_eval42`).

### Peel Python off compile (landed)

- **H1 / B2** — **Landed:** native elf_gen seed compile of insn words (no LXBVM on elf_gen step) (`test_h1_*`).
- **H2** — **Landed:** sealed `g2_call2` Clay + insn words → native seed; no triad `parse_clay` / no LXBVM on witness (`test_h2_*`). **B3-lite:** named `mvp_compile_seed.elf` (no fresh AOT on H2/W) (`test_b3_lite_*`).
- **H3 / A5** — **Landed:** `rebuild_hret3.sh` rebuilds n1d eval-42 via `elf_gen_seed.elf` (no `aot_compiler` on rebuild path).
- **W** — **TCB MVP witnessed** (sealed fixtures): F1 tarball `bin/skylang compile` OS-execs named `mvp_compile.elf` → ELF eval 42 with no `import z3`, no `VirtualMachine`, no `parse_clay`, no fresh AOT (`test_w_tarball_skylang_compile_writes_eval42`).

Host Lark / `z_to_y` / `aot_compiler.py` stay **oracles** beside the chain (seed build once).

Hold: Phase 9 densify, Z3-in-Y, LXBVM-in-Y, full Lark, CompCert, Studio in TCB.

---

## Honesty bounds (always)

- H-ret2 / N3 / Floor 11 fingerprint ≠ TCB MVP
- Internal LXB encoding ≠ product LXBVM
- `ensure true` ≠ Z3 `invariant` discharge
- Identity Forge ≠ skipped Forge
- MVP install ≠ full Loom grammar
- This spec ≠ Clay→ELF landed as *full* host AOT retirement (W uses sealed insn + native seed)
- A–F landed ≠ TCB MVP witnessed (historical; **W** is the sealed-mvp witness)
- Canned emit ≠ produce
- F1 runs a prebuilt ELF ≠ W compiles
- G2 Call2 ≠ N3 LXB parity
- W sealed-mvp compile ≠ full Loom grammar / arbitrary `.lx`

Witness for the spec itself: `tests/test_tcb_mvp_spec.py`.
