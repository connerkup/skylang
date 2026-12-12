# Language Y Specification: The Verified Systems Clay

> Original design spec (2026-07-29).
> Companion: [`SKYSCRAPER_THESIS_V0.1.md`](SKYSCRAPER_THESIS_V0.1.md).

## 1. Core Philosophy

Language Y is a low-level verified systems programming language designed to serve as the "malleable clay" of the Language X skyscraper. It is designed from the ground up to be:

1. **Airtight by Construction**: Eliminates runtime garbage collection (GC) and raw pointer manipulation. Uses static linear typing and SMT boundary verification to guarantee memory and mathematical safety.
2. **Type-Preserving compiler**: The compiler is a mathematically proven function translating Language Y AST to Strongly-Typed Assembly, removing the need for a separate runtime verification module.
3. **Hardware Aligned**: Compiles directly to a minimal, register-based VM bytecode or WebAssembly.

---

## 2. Syntax & Primitives

### 2.1 Algebraic Data Types (Sum Types)
Allows describing recursive structures (such as compiler ASTs) natively:

```text
type Expr =
  | Num(value: Int)
  | Add(left: Expr, right: Expr)
  | Var(name: String)
```

### 2.2 Pattern Matching
Enforces compile-time exhaustiveness checks (compilation halts if a variant is not handled):

```text
fn eval(e: Expr) -> Int {
  match e {
    Num(v)    => v
    Add(l, r) => eval(l) + eval(r)
    Var(n)    => lookup_symbol(n)
  }
}
```

### 2.3 Linear Types (GC-Free Resource Management)
Variables representing unique system resources (memory buffers, file descriptors, network ports) are marked as `linear`. The compiler's grammar and resolver enforce that linear variables are consumed exactly once:

```text
fn process(linear buf: Buffer) {
  let len = buf.length
  write_to_stdout(buf) // 'buf' is consumed here and is now dead
  
  // Compiling the next line would fail:
  // let x = buf[0] 
}
```

---

## 3. The Target VM ISA (Bytecode)

The VM is a 16-register, 64-bit machine. 

* **Registers**: `r0` through `r15` (general purpose), `pc` (program counter).
* **Memory**: Flat linear array of bytes (RAM).
* **Frames**: A separate stack for return pointers and local variables.

### Instruction Set:

| Opcode | Arguments | Description |
|---|---|---|
| `LOAD` | `dest_reg, addr_reg` | Load 64-bit value from memory at `addr_reg` into `dest_reg`. |
| `STORE` | `addr_reg, src_reg` | Store 64-bit value from `src_reg` into memory at `addr_reg`. |
| `ADD` | `dest, src1, src2` | Add `src1 + src2` and store in `dest`. |
| `SUB` | `dest, src1, src2` | Subtract `src1 - src2` and store in `dest`. |
| `JUMP` | `label` | Jump unconditionally to PC label. |
| `JEQ` | `reg1, reg2, label` | Jump to label if `reg1 == reg2`. |
| `CALL` | `label` | Push PC to call stack and jump to label. |
| `RET` | | Pop PC from call stack and return. |
| `SYSCALL`| `id` | Trigger host I/O or system environment hooks. |

---

## 4. Verification & Type-Preserving Map

To avoid a separate runtime proof checker, we prove that the compiler preserves types and safety bounds:

1. **Static Preconditions**: Array index accesses (e.g. `arr[i]`) generate Z3 obligations: $0 \le i < \text{arr.length}$. If the solver cannot prove this holds for all paths, the compilation fails-closed.
2. **Translation Verification**: The compiler is modeled as a functional mapping of typed nodes. During bootstrapping, we verify the compiler code itself, proving that any valid source type structure maps to a valid, crash-free sequence of VM instructions.
