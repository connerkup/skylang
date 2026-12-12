# Progressive Typing and Craftsman Overrides — v0.1

**Status: design spec. Nothing in this document is enforced.**

Depends on: [`CRAFT_METAPHORS_V0.1.md`](CRAFT_METAPHORS_V0.1.md), [`ROADMAP.md`](ROADMAP.md).

---

## 1. The Core Philosophy

Language X is built around the concept of **Progressive Typing**:
* **The Novice has Guard Rails**: By default, programs are kept in a safe-by-construction regime where invariants and loop termination are strictly and automatically proven.
* **The Craftsman has Power Tools**: Skillful developers can deliberately waive safety bounds or expand degrees of freedom using explicit annotations, taking on the responsibility for manual validation.

This design tension is especially critical in execution boundaries (seams) where loop termination is required for transaction safety, but infinite event loops are required for operational infrastructure (e.g., game loop tickers or message queues).

---

## 2. Loop Typing Levels

To support both safety and infinite loops, Language X defines two progressive levels of verification:

```text
  Level 1 (Default: Guard Rails)      Level 2 (Craftsman: Power Tools)
┌─────────────────────────────────┐  ┌─────────────────────────────────┐
│ • Every loop requires 'decreases'│  │ • Bypasses Z3 termination proof  │
│ • Or must bind a blocking stitch │  │ • Enabled via @infinite / @raw  │
└─────────────────────────────────┘  └─────────────────────────────────┘
```

### Level 1: Default (Safe-by-Construction)
For standard loops (both inside contracts and seams), the compiler enforces strict proof requirements:
1. **Terminating Computations**: Every loop must declare a `decreases` expression. Z3 proves that this value strictly decreases on every iteration and is bounded from below.
2. **Reactive Event Pumps**: If a loop is infinite (`while true`), it is only allowed if it is statically bound to an incoming event source (a `stitch` stream) and contains a blocking read. This prevents accidental infinite spin loops from consuming 100% CPU.

### Level 2: Craftsman Overrides (Power Tools)
When building complex video game loops, custom scheduler threads, or high-performance networking, the craftsman can declare a seam or a specific block as `@infinite` or `@unchecked`:

```text
seam GameLoop binds PlayerInputs {
  @infinite
  onRun {
    // Craftsman waives termination proof. The compiler will not check
    // for a 'decreases' key or enforce blocking stitch reads.
    while true {
      invoke TickPhysics()
      sleep(16)
    }
  }
}
```

* **Verification Treatment**: The compiler type-checks the variables and contract parameters, but it tells the SMT solver to assume the loop is valid, bypassing the termination proof.
* **Visibility**: Any seam utilizing `@infinite` or `@unchecked` is visually marked in the compiler's safety report, making audit trails explicit for security and performance reviews.

---

## 3. The Non-Adjudicable Ambiguity Gate

If a developer writes a loop that cannot be proven to terminate, and does *not* provide the `@infinite` or `@unchecked` annotation, they hit the **Non-Adjudicable Ambiguity Gate**.

The compiler refuses to compile, producing a diagnostic:
> `Error: Loop termination is ambiguous. Provide a 'decreases' clause, or declare the block '@infinite' if this is an intentional infinite execution pump.`
