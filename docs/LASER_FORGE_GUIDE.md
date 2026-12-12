# Laser Forge Practitioner Guide

This guide documents Loom (`.lx`) as shipped on the SkyLang Plane B compiler: type system, control flow, Z3 proof gates, escape hatches, verified PostgreSQL migrations, and WorldDiff CLI workflows.

## 1. Type System and Target Mapping

Every Loom type pairs a bounded Z3 domain with an exact runtime representation in PostgreSQL and TypeScript (`NUMERICS` never touch IEEE-754 `float64` during arithmetic).

| Loom Type | Z3 Sort & Bounds | PostgreSQL DDL | TypeScript In-Memory / DB Wire |
|---|---|---|---|
| `UUID` | `z3.String` | `UUID` | `string` (validated against `UUID_RE`) |
| `String` / `Email` | `z3.String` | `VARCHAR(255)` | `string` (`EMAIL_RE` for `Email`) |
| `Bool` | `z3.Bool` | `BOOLEAN NOT NULL` | `boolean` |
| `Int` | `z3.Int` in `[-2^31, 2^31 - 1]` | `INT NOT NULL` | `number` (`Number.isInteger`) |
| `Quantity` | `z3.Int` in `[-(2^53 - 1), 2^53 - 1]` | `NUMERIC(16,0) NOT NULL` | `number` safe int / `string` at DB boundary |
| `Currency(USD)` | `z3.Int` minor units (`10^-2` scale) | `NUMERIC(12,2) NOT NULL` | `number` minor units / decimal `string` at DB |
| `Timestamp` | `z3.Int` epoch ms `[0, 253_402_300_799_999]` | `TIMESTAMPTZ NOT NULL` | `number` epoch ms / ISO-8601 at DB |
| `Enum(A, B)` | `z3.String` | `VARCHAR(50) CHECK (... IN (...))` | `string` |
| `Optional<T>` | `(Bool is_some, T val)` (`Z3Optional`) | Nullable column of `T` | `T \| null` |
| `List<T, N>` | `(len in 0..N, N slots)` (`Z3List`, `1 <= N <= 32`) | `JSONB CHECK (jsonb_typeof(...) = 'array' AND jsonb_array_length(...) <= N)` | `Array<T>` validated `length <= N` |

Cross-scale safety: `Currency` never silently absorbs an `Int` (only literal `0` widens cleanly across numeric scales because zero carries the same value at every scale). Dividing `Currency` is rejected until an explicit rounding mode is supported; integer `/` is admitted only where Z3 floor division, PostgreSQL truncation, and JS `Math.trunc` agree (`dividend >= 0` and `divisor > 0`).

## 2. Records, Optional Values, Time, and Control Flow

### `record` Declarations and Bounded `for` Folds

Declare lightweight structured payloads with `record` inside a `system`:

```loom
record LineItem {
  sku: String
  qty: Quantity
  unitPrice: Currency(USD)
}
```

Use `List<LineItem, 16>` in contract inputs or entity fields (maximum declared cap `N <= 32` enforced in `src/language_x/semantics/resolution.py`). Iterate deterministically using `for line in lines { ... }` with `let` / `set` accumulators:

```loom
let total: Currency(USD) = 0
for line in lines {
  ensure line.qty > 0 && line.qty <= 500 else reject("INVALID_LINE_QTY")
  ensure line.unitPrice >= 0.00 && line.unitPrice <= 100000.00 else reject("INVALID_LINE_PRICE")
  set total += line.unitPrice * line.qty
}
```

Z3 unrolls `0 .. N - 1` under the symbolic guard `i < lines.length`, proving the accumulator never overflows `NUMERIC(12,2)`. Remove an upper bound inside the loop and compilation halts with `LXV001`.

### `Optional<T>` and Fail-Closed Unwrapping

Construct optional values with `none` or `some(x)`, inspect presence with `.isSome` / `.isNone` (or `== none` / `!= none`), provide a fallback with `unwrapOr(opt, fallback)`, or extract the inner value with `.unwrap`.

Any unguarded `.unwrap` emits a Z3 `SideCondition("optional_unwrap", opt.is_some, ...)` and fails closed (`LXV001`) unless dominated by `ensure opt.isSome` or an enclosing `if opt.isSome { ... }`. In SQL `CHECK` invariants, `.isNone`, `.isSome`, and `unwrapOr(a, b)` compile to `IS NULL`, `IS NOT NULL`, and `COALESCE(a, b)`.

### `if / else` Branches

Contracts admit `if cond { ... } else { ... }` with `&&`, `||`, and `!` boolean operators. Store lookups (`get`), row inserts (`create`), saves (`save`), and outbox emits (`emit`) remain top-level so every contract stays a single atomic transaction. Branch-local mutations and `ensure` statements merge via path-guarded `z3.If` (`ite_sym`) nodes and branch-scoped `Implies(path_guard, premise)` constraints.

### Single-Transaction Time (`Clock.now()`)

`Clock.now()` yields a `Timestamp` (`epoch ms`). Within one transaction, every call to `Clock.now()` binds to the same symbolic constant `tx_now`, so ordering and equality guarantees (`createdAt == Clock.now()`) hold monotonically in Z3 and runtime (`const txNow = Date.now()`).

## 3. Code Generation and Programmatic Execution (`{router}Execute`)

For each contract, `src/language_x/emitters/typescript.py` emits:

- An input interface `{ContractName}Input` (plus `export interface` definitions for every `record`).
- An async transactional entrypoint `export async function {router}Execute(input: {ContractName}Input)` that validates UUIDs/emails/safe integers/array bounds, claims `lx_contract_executions` on `idempotencyKey`, runs `db.transaction`, saves rows, queues `lx_outbox` intents, and throws typed `HttpError`.
- An Express router `export const {router} = Router()` delegating HTTP `POST /{contract}` to `{router}Execute`.

Both HTTP requests and in-process callers (such as `seam` orchestrators) share the exact same transactional executor.

## 4. Surgical Escape Hatches (`stitch` / `seam` / `fabrics`)

When logic requires bounded iteration (`while` loops over batches) or custom host code:

1. Declare typed external events in a `stitch` block (emitted as TypeScript discriminated unions).
2. Declare a `seam` with `decreases <var>` to get a Z3 termination proof (`progress` + `boundedness`), invoking verified Loom contracts via `invoke ContractName(...)` which compiles directly to `await contractNameRouterExecute(...)`.
3. Any `patch { ... }` or `@unsafe` contract requires explicit `seam` and `stitch` declarations (`LXR010`/`LXR011`), keeping unverified imperative code isolated behind typed boundaries.

## 5. Verified Schema Evolution (`transition`)

Define a `transition` between two `system` revisions:

```loom
transition UpgradeCreditLedger(from: FulfillmentV1, to: FulfillmentV2) {
  onMigrate {
    for each CustomerAccount a {
      a.creditLimit = a.creditLimit + 100.00
      a.creditHold = false
      a.suspendedAt = none
    }
  }
}
```

Z3 verifies `PreInvariants /\ Backfill => PostInvariants`. On pass, [`emit_transition_sql`](../src/language_x/emitters/sql.py) emits `<out>/migrations/<Name>.sql` wrapped in `BEGIN; ... COMMIT;`: creating new tables, dropping changed constraints, adding new columns nullable before `UPDATE`, applying `SET NOT NULL` to non-`Optional` columns, and attaching hardened V2 `CHECK` constraints. If a backfill violates a V2 invariant, compilation halts (`LXV001`) and emits no migration SQL.

## 6. Semantic Diff and Merge (`WorldDiff`)

`language-x diff` and `language-x merge` compare **admissible observable worlds** via [`encode_contract_world`](../src/language_x/verify/symbolic.py) rather than comparing syntax trees or lines of text:

- Pairwise verdicts: `equivalent`, `tightening`, `widening`, `overlapping`, `disjoint` (with concrete Z3 witness assignments).
- Three-way merge verdicts: `clean` or `exclusive` (exit code `1` with witness when two branches admit no common post-state under the active profile).

## 7. v0.2 Additions: Forge-Wasm Joints, Relational Policies, Lockfiles & Studio

SkyLang v0.2 restructures the package into `src/skylang/{loom,forge,clay}` plus the non-TCB `studio/` workbench:

- **Compositional Forge -> Clay -> Wasm 1.0 Joints**: declare `forge Packing from "./packing.z" { fn pack_crates(...) -> Quantity requires ... ensures ... }` inside Loom. [`verify_forge_module`](../src/skylang/forge/verify.py) discharges `.z` `requires`/`ensures`, division/modulo, and safe-`i64` bounds (`LZF001`), lowers verified `.z` functions to Clay (`.ly`) and compiles them to embedded IEEE WebAssembly 1.0 binaries executed synchronously by emitted TypeScript routers.
- **Relational Foreign Keys, Uniques & Canonical Lock Ordering**: entities support `ref<Entity>` (`REFERENCES ...`) and `unique (field1, field2)`, emitted in topological `CREATE TABLE` order with deterministic sorted `FOR UPDATE` locking in TypeScript transactions.
- **Principals, Policies & Read-Only Queries**: declare `principal Actor { ... }` and `policy <name> on <Entity>[.<field>]: <expr>`, plus `query <Name>(...) -> List<Entity, N>` using bounded `Db.where(..., limit: N)`. Missing tenant or role guards halt compilation with `LXV001` counterexamples.
- **Multi-File Imports, Sound ProofCache & Lockfiles**: split systems across modules using `import "./module.lx"`, cache verified obligations in `ProofCache`, and manage schema evolution with `skylang check`, `skylang lock`, `skylang diff --lock`, and `skylang migrate --apply` (`LXM001`).
- **Disk-Synced Workbench (`skylang studio`)**: run `skylang studio examples/grid_control_tower` to inspect Z3 proofs, WorldDiff results, lowered Clay/Wasm binaries, and live transactional execution over SSE.
