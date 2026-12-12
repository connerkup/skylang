# The Skyscraper Thesis: Linearized Bootstrapping

> Original design spec (2026-07-29).
> Companion: [`LANGUAGE_Y_SPEC_V0.1.md`](LANGUAGE_Y_SPEC_V0.1.md).
> Operational bootstrap plan: [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md).
> Product / isolation: [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md).

**SkyLang** is the product name for this stack. Early thesis drafts showed X above Y;
the living architecture is the **triad** Loom (X) → Forge (Z) → Clay (Y). Language Z
is the mechanistic systems rung between specification and thin IR — see
[`ARCHITECTURE_SPECIFICATION.md`](ARCHITECTURE_SPECIFICATION.md). This thesis remains
the bootstrap *posture* document; it applies strictly to the deterministic SkyLang compiler triad.

## 1. The Sprawl Crisis

Modern computer software is built on an unstable tower of sprawling, unverified code. Runtimes, compilers, and database engines consist of millions of lines of C, C++, and Rust code. A single catastrophic compiler bug, memory safety vulnerability, or runtime exploit can compromise the security and correctness of the entire application layer.

Because there is no unified proof path from the silicon to the application logic, the stack is fragile by default.

---

## 2. The Skyscraper Architecture

The Skyscraper Thesis proposes a clean, minimal, and mathematically proven software stack constructed from two cooperating languages:

```
+-------------------------------------------------------------+
|                         LANGUAGE X                          |
|             (The Loom: System-Level Invariants)             |
|   Coordinates database state, APIs, and boundary events.     |
+-------------------------------------------------------------+
                              |
                     Verified Boundary
                              v
+-------------------------------------------------------------+
|                         LANGUAGE Y                          |
|               (The Clay: Verified Algorithms)               |
|   Implements compiler, parsers, and low-level math.         |
+-------------------------------------------------------------+
                              |
                      Machine Code / Wasm
                              v
+-------------------------------------------------------------+
|                        MINIMAL KERNEL                       |
|   A tiny, auditable bootloader (Lisp/Forth or minimal C).   |
+-------------------------------------------------------------+
```

---

## 2.1 Engineering posture (user-locked)

Building the skyscraper is an **intentional feat of careful engineering** — not
a race to the top, and not a race to the bottom.

- Prefer honesty over altitude: each floor must be load-bearing and witnessed.
- Do not climb by bolting on higher surfaces (full Y, LX-in-Y, host throwaway)
  before the rung underfoot is true.
- Do not “win” by shrinking to a kernel too small to bear the next honest floor.
- Grow nestings only when they earn their keep; keep choices reversible.

Operational consequence: linearized bootstrap with thin, differential rungs
(see [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md)).

## 3. The Linearized Bootstrap

A **Linearized Bootstrap** guarantees correctness from the foundation up:

1. **Airtight Primitives**: Language Y is a low-level systems language that compiles directly to machine code (product path). WebAssembly and simple bytecodes (LXB) were **host scaffolds** for the climb. **Product TCB (locked 2026-08-15):** truth is **by construction**, not by solver. Host SMT (Z3) may remain an optional oracle; it is not a product TCB row and is not reimplemented in Y.
2. **Self-Hosting (thesis target):** The compiler for Language Y is written in Language Y; eventually the Language X compiler is too.
   **Operational status:** Y0 thin self-apply on `y0_heap` is witnessed under the Python host TCB. Full host retirement and a real LX-in-Y parser are **not** done — see [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md) and [`ROADMAP.md`](ROADMAP.md).

3. **Zero Semantic Drift**: Because both compilers are written in a verified systems language, we can mathematically prove that the compilation process does not introduce bugs, optimizations side-effects, or security exploits.
4. **Catastrophe Recovery**: If a bug is detected or a platform runtime fails, the entire system can be re-compiled and verified programmatically from a tiny, human-auditable bootstrap kernel.
