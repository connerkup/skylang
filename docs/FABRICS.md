# Loom and fabrics

| What you need | Where it belongs |
|---|---|
| A business rule, invariant, access policy, query, or atomic update | Use Loom so the compiler can reason about the rule and its interaction with other contracts. |
| A deterministic calculation that relies on a library or existing implementation | Use a pure fabric. Declare the input and output types and write `requires` and `ensures` clauses for the guarantees Loom needs. The runtime checks those clauses at the fabric boundary. |
| An API call, email, payment, or other external effect | Declare an `effect fn` fabric function and call it from a durable workflow step. |
| A multi-step operation that combines database changes and external effects | Use a Loom workflow. Use `invoke` for contracts and `call` for fabrics. Define compensation for completed steps where the application can reverse their effects. |

## Scaffold a fabric

```sh
skylang fabric new Payments --lang python --effect --fn charge --dir .
```

Paste the printed declarations inside the `system` in the project entry `.lx` file. The snippets use the indentation syntax from `skylang init`. In a brace-style system, use braces around the fabric and workflow bodies. Source paths are relative to the `.lx` file containing the declarations. The stub returns its integer argument. Replace it with your implementation and update the Loom signature and conditions to match. Run `skylang check .` and `skylang build . --out dist`.

The CLI defaults to `--fn run` and the current directory. Use `--json` to get `files` (paths relative to the project), `lx_snippet`, and `workflow_snippet` (`null` for a pure scaffold). The MCP tool `fabric_scaffold` takes `name`, `lang`, and optional `fn`, `effect`, and `dir`. It returns the same fields as structured JSON. Both entry points create source files and print snippets for you to add to Loom.

## Languages and declarations

| Support | Fabric language | Implementation |
|---|---|---|
| First-class | `python` | A named Python function with parameters in Loom order. |
| First-class | `typescript` or `ts` | A named TypeScript export, optionally `async`, with parameters in Loom order. |
| First-class | `rust` | A typed Rust function compiled with an adapter-generated wrapper or a binary entry point that handles the adapter's JSON request. The scaffolder creates a binary crate. |
| Maintained | `go`, `cpp`, `java` | Go, C++, and Java adapters. |
| Additional | `native`, `forge` | A native executable using the JSON CLI protocol, or a Forge `.z` module. |

Functions are pure by default. Keep pure functions deterministic and free of external effects. Verified Loom code can call a pure function using the declared boundary contract. Mark functions that perform external effects with `effect fn`. Effect functions can run in workflow `call` steps and seam handlers. Calls from verified Loom code, including atomic contracts, produce `LXF003`.

Place options after the source path and before the body. Numeric options take positive integers.

| Option | Default | Meaning |
|---|---|---|
| `manifest` | None | Quoted dependency manifest path relative to the project's Loom entry file. Use a Python requirements file or TypeScript `package.json` for generated Docker builds. |
| `timeout` | 5000 | Call timeout in milliseconds. A workflow step can override it. |
| `pool_size` | 1 | Worker pool size for Python fabrics. The bridge caps it at eight workers. |
| `memory_mb` | 256 | Memory budget in MB passed to Python workers as `SKYLANG_FABRIC_MEMORY_MB`. |
| `max_payload_kb` | 1024 | Maximum request or response size in KiB. |
| `breaker_failures` | 5 | Consecutive runtime failures that open the fabric circuit. |
| `breaker_cooldown_ms` | 10000 | Time in milliseconds before an open circuit allows a probe. |

Unknown options produce `LXF001`.

## Workflow calls and idempotency

```text
  workflow CollectPayment(value: Int):
    charge: call Payments.charge(value: value) -> receipt retries 3 timeout 3000
```

A `call` step accepts named arguments and runs outside the database transaction. It can call a pure or effect function. Bind the result with `-> name` to use it in later steps. Use `retries` for transient runtime failures and timeouts. Use `timeout` in milliseconds to override the fabric default. Add `compensate ContractName(arg: value)` after those options to compensate a completed step if a later step fails.

Delivery is **at least once**. Retries and recovery reuse the same idempotency key for a given workflow run and step. Use the key in your fabric or downstream service to deduplicate effects and recover the original result. Python exposes it as `SKYLANG_IDEMPOTENCY_KEY`. TypeScript passes it in an optional final `context?: { idempotencyKey: string }` argument. Rust functions using the generated wrapper can read it via `crate::skylang_idempotency_key()`. A Rust binary with its own entry point receives it in the request's `idempotency_key` field.

## Runtime errors

| Code | HTTP status | Meaning |
|---|---:|---|
| `FABRIC_PRECONDITION_FAILED` | 400 | Arguments failed the fabric's `requires` clause. |
| `FABRIC_POSTCONDITION_FAILED` | 500 | The result failed the fabric's `ensures` clause. |
| `FABRIC_RETURN_TYPE_MISMATCH` | 502 | The result did not match the declared Loom type. |
| `FABRIC_RUNTIME_ERROR` | 502 | The fabric failed to execute or the bridge received an invalid response. |
| `FABRIC_TIMEOUT` | 504 | The call exceeded its time limit. |
| `FABRIC_PAYLOAD_TOO_LARGE` | 413 / 502 | The request (413) or response (502) exceeded the payload limit. |
| `FABRIC_CIRCUIT_OPEN` | 503 | Repeated failures opened the circuit. |
