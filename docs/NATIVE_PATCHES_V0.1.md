# Native Patches and Fabrics — v0.1

**Status: design spec. Nothing in this document is enforced.**

Depends on: [`GUARANTEE_BOUNDARY_V0.1.md`](GUARANTEE_BOUNDARY_V0.1.md), [`CRAFT_METAPHORS_V0.1.md`](CRAFT_METAPHORS_V0.1.md).

---

## 1. Why this exists

Language X is target-independent: it compiles a single intent weave into multiple targets (Postgres SQL, TypeScript servers, dispatchers, etc.). 

However, craftsmen sometimes need to perform specialized, platform-specific computations (such as cryptographic hashing, custom string formatting, or calling native math libraries) that cannot be expressed cleanly in Language X's standard expression syntax.

To enable this while preserving multi-target integrity and mathematical proofs, Language X introduces two concepts:
1. **`fabrics`**: The target languages/mediums to which the system compiles.
2. **`patch`**: An inline native code block that provides target-specific implementations for each declared fabric.

---

## 2. Declaring the Fabrics

At the top of the `.lx` file, the craftsman explicitly declares the intended compilation targets as **fabrics**:

```text
fabrics: Python, TypeScript
```

If not specified, the compiler defaults to a single fabric defined by the local environment configuration (e.g., `fabrics: TypeScript`).

---

## 3. The `patch` Syntax

Inside a contract `onExecute` block or a seam `onRun` block, the craftsman can insert a `patch` block to provide inline code for each declared fabric:

```text
contract HashPayload(data: String) -> String {
  onExecute {
    let result = patch {
      Python {
        import hashlib
        return hashlib.sha256(data.encode()).hexdigest()
      }
      TypeScript {
        import * as crypto from 'crypto';
        return crypto.createHash('sha256').update(data).digest('hex');
      }
    }
  }
}
```

### Strict Compile-Time Constraints
* **Completeness**: If the file header declares $N$ fabrics (e.g. `Python` and `TypeScript`), the `patch` block **must** contain an implementation block for all $N$ fabrics. Omitting a fabric raises a compile-time error.
* **Lexical Scoping**: The variables from the surrounding Language X scope (such as parameters or local variables) are bound and readable inside the patch blocks.

---

## 4. Verification and Type Safety

Because the SMT solver (Z3) cannot parse raw target code, the compiler uses a two-stage verification strategy to keep compilation fail-closed:

### Static Type-Checking (Planning Stage)
Before writing any target files to disk, the compiler extracts the code inside each fabric block and passes it to the respective target type-checker (e.g., `mypy` for Python, `tsc` for TypeScript) in the background. If any syntax error or type mismatch is detected, the build halts.

### SMT Solver Treatment
Z3 treats the return value of a `patch` block as an **uninterpreted value** of the declared target variable's type. 
* The solver does not inspect the logic inside the patch.
* It assumes the output is a valid member of the declared type (e.g., a non-null `String`). This ensures that downstream invariants (e.g., validating that the hash is a string and not an integer) are still mathematically sound.

---

## 5. External Patches (Imports)

To prevent code bloat and encourage reuse, the compiler supports referencing external files inside patch blocks rather than writing all target code inline. This mirrors modern module systems (such as ES Modules or Python imports).

Craftsmen can use two import patterns:

### Pattern A: Inline File References
Instead of providing an inline code body, each fabric specifies a source file to load:

```text
contract ValidateSignature(signature: String, data: String) -> Bool {
  onExecute {
    let isValid = patch {
      Python from "./crypto_helpers.py"
      TypeScript from "./crypto_helpers.ts"
    }
  }
}
```

During target emission, the compiler copies the content of the referenced file directly into the generated module's function block.

### Pattern B: Top-Level Import Declarations
For large libraries or shared helper modules, the craftsman can declare a named `patch` import block at the top of the system or file. This binds a single Language X function name to separate external target files:

```text
import patch GenerateToken {
  Python from "./auth/py_utils.py#generate_token"
  TypeScript from "./auth/ts_utils.ts#generateToken"
}

system Gateway {
  contract Authorize(requestId: UUID) {
    onRun {
      // Named import patch called as a standard function
      let token = GenerateToken(requestId)
      ...
    }
  }
}
```

* **Target Resolving**: The `#symbol` suffix instructs the compiler which function or export symbol to extract from the target file.
* **Modularity**: By mapping imports cleanly at the boundary, the pure `.lx` intent remains decoupled from concrete file systems, making it highly mergeable in WorldDiff.
