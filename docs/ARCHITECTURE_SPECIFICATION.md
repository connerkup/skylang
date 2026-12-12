# Skyscraper Triad Architecture Specification

Technical overview of the **SkyLang triad** (Loom X / Clay Y / Forge Z).

**Identity / honesty:** [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md) · **Altitude map:** [`TCB_AND_SELF_HOST_ALTITUDE.md`](TCB_AND_SELF_HOST_ALTITUDE.md) · **Bootstrap plan:** [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) · **Status:** [`ROADMAP.md`](ROADMAP.md)

> **Altitude:** This diagram is the *architecture target*. The **trusted computing base today is still the Python host** (Lark, Z3, Python LXBVM, `z_to_y.py`, CLI) — those are **host scaffolds**. **Product TCB (locked):** Loom → Forge → Clay → machine; truth by construction, not by solver.

---

## 1. High-Level Architecture

```
   ┌─────────────────────────────────────────────────────────────┐
   │           LANGUAGE X — LOOM (SPECIFICATION SPACE)           │
   │  - Declarative Contracts, Entities & Relational Stores      │
   │  - SMT Proof Invariants (Z3 — **host scaffold / optional oracle**)   │
   │  - Progressive Typing & Dual-Tier Craftsman Gates           │
   └──────────────────────────────┬──────────────────────────────┘
                                  │
                                  │ Lowered via host Lowerer / Patch Engine
                                  ▼
   ┌─────────────────────────────────────────────────────────────┐
   │           LANGUAGE Z — FORGE (MECHANISTIC SYSTEMS)          │
   │  - Contiguous Value Structs & @align Memory Joints           │
   │  - Hardware MMIO & Register Aliasing (@mmio, weld)          │
   │  - Region Arenas & Linear Handles                            │
   │  - Lowering today: host z_to_y.py (not self-hosted)         │
   └──────────────────────────────┬──────────────────────────────┘
                                  │
                                  ▼
   ┌─────────────────────────────────────────────────────────────┐
   │     LANGUAGE Y — CLAY (THIN IR + Y0 SELF-HOST CLIMB)         │
   │  - y0_heap thin self-apply; y0_codegen dual-surface Call3   │
   │  - Thin Parameter Lock (<= 3 args); still Python LXBVM      │
   │  - LXBVM today: Python interpreter (src/language_x/vm/)     │
   │  - AOT ELF: host aot_compiler.py (+ Y-side experiments)     │
   └─────────────────────────────────────────────────────────────┘
```

### System Invariants (User-Locked):
1. **Decoupled Isolation**: Canonical repository is [`connerkup/skylang`](https://github.com/connerkup/skylang), maintained independently from external runtime systems.
2. **Zero LLM Conflation**: SkyLang is NOT an LLM, prompt system, or transformer model.
3. **Zero World-Model Conflation**: SkyLang is NOT a neuro-cybernetic world model or reflexive-agency runtime.
4. **Skyscraper Honesty**: Every floor must be witnessed by `pytest`. No unverified “zero host” / “entire skyscraper” claims.

---

## 2. The Three Layers of the Triad

### Layer 1: Language X (The Loom)
Language X (Loom) is the specification language where intent, invariants, and system topology reside.
* **Specification Space**: Families of valid specs quotiented by guarantees (`Atomic`, `NonReentrant`, …).
* **Progressive Typing**: Level 1 novice (safe-by-construction) vs Level 2 craftsman (`@unsafe`, `patch` / `seam` / `stitch`).
* **Today:** parsed and verified on the **Python host**.

### Layer 2: Language Z (The Forge)
Language Z (Forge) is the systems layer for joints, regions, MMIO/weld, and patches.
* **Memory Joints**: `@align(64)`, `@packed`
* **Region Arenas**: `region Frame { … }` → heap checkpoint / reset patterns
* **Today:** host-parsed and **host-lowered** (`z_to_y.py`). Not a self-hosted Forge compiler.

### Layer 3: Language Y (Clay Core)
Language Y (Clay) is the thin micro-kernel IR and the site of the linearized self-host climb.
* **Thin Parameter Lock**: ≤3 parameters (`a0`/`a1`/`a2` → `R1`/`R2`/`R3`); Call4 / IR fattening rejected.
* **Self-host (honest):** `y0_heap.ly` thin self-apply is witnessed. Full `y0_codegen.ly` lowers under the thin lock; dual-surface Call3-module meta-emit self-apply is Modal-witnessed (still host-booted). Expr parse-in-Y is a **thin slice**. `lx_parser.ly` is a **Floor 11 stub**, not a real LX grammar.
* **VM:** LXBVM implementation used in tests is Python (`interpreter.py`) until a non-host VM is witnessed.
