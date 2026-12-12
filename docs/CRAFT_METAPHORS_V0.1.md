# Craftsman Metaphors: Seams & Stitches — v0.1

**Status: design riff. Conceptual dictionary for Language X.**

This document records the physical crafting and textile metaphors that structure Language X's design boundary stance. The language avoids general-purpose computing jargon at its boundaries, mapping mathematical constraints to physical, real-world joinery.

To balance familiarity and uniqueness, Language X uses standard industry terms for the closed core (`system`, `entity`, `invariant`, `store`, `stream`, `contract`, `view`, `surface`), but introduces exactly two unique keywords at its open boundaries to prevent namespace conflicts:

---

## The Boundary Keywords

### 1. Seam
* **Physical concept**: The join line where two pieces of fabric are sewn together.
* **Technical mapping**: A first-class system-level boundary host that contains the event pump/loop. The `seam` is the border between execution-layer variance (open loop) and transaction-layer proof stability (contracts).
* **Syntax**:
  ```text
  seam CheckoutPump binds CheckoutInputs {
    onRun {
      while s = nextStitch() { ... }
    }
  }
  ```

### 2. Stitch
* **Physical concept**: A single loop of thread passing through the fabric. It crosses the seam.
* **Technical mapping**: An ingress event constructor/payload type. Stitches are the only inputs permitted to cross from the open `seam` into the closed core via `invoke` statement contracts.
* **Syntax**:
  ```text
  stitch CheckoutInputs {
    Submit(requestId: UUID, productId: UUID)
    Cancel(requestId: UUID)
  }
  ```

---

## Philosophical Alignment

These metaphors serve to:
1. **Model the Boundary**: Making the boundaryless boundaried (representing input sets as discrete `stitches` crossing a `seam`).
2. **Preserve Modularity**: Scoping constructors to their `stitch` type to ensure clean merges in WorldDiff without namespace clashes.
3. **Prevent Namespace Clashes**: Leaving common names like `event`, `message`, and `signal` completely open for user data structures, streams, and UI reactive state.

---

## Malleable Clay vs. The Verifiable Loom

When building interactive systems (such as video games, simulation engines, or custom real-time rendering pipelines), developers deal with highly empirical, low-level logic (vector mathematics, physics steps, frame-rate tuning, GPU shaders). 

Trying to write this kind of code in a strict, mathematically proven logic language is highly frustrating. A video game is not a mathematical theorem—it is a sculpture that must be molded like clay until it *feels* right.

Language X resolves this tension by splitting the developer experience into two distinct media:

### 1. The Loom (Structure & Invariants)
Language X itself acts as the structural loom. It is declarative, mathematically verified, and invariant-centric. It manages the high-level invariants that must *never* break:
* Player account balances and inventory states.
* Database save-states and transactions.
* Matchmaking queue structures and network event order.

### 2. The Clay (Native Patches)
The low-level, hyper-specified gameplay logic (physics vectors, graphics rendering, particle systems) is written as target-specific code inside **`patch`** blocks.
* **Complete Expression Freedom**: Inside a patch, the craftsman has the raw power tools of the target language (C++, Rust, WebGL/TypeScript). They can mold the gameplay logic like clay, adjusting floating-point math, frame rates, and render states.
* **Isolating the State**: The compiler verifies that the patch output conforms to type signatures and doesn't violate database borders, ensuring the structural "loom" remains sound while the gameplay "clay" is free to move.
