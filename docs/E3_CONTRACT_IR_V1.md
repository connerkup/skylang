# Contract IR v1.5 (`skylang.contract_ir.v1.5`)

The source binding for E3 v2 certificates ([`MOUTH_E_Z3_TCB.md`](MOUTH_E_Z3_TCB.md), v2 charter). The E3 checker derives every obligation from this IR and requires a matching witness for each one, instead of trusting the prover's obligation list.

## Trust model

- **Untrusted:** both parsers and both emitters (`src/skylang/loom/ir/contract_ir.py`, `rust/crates/skylang-core/src/contract_ir.rs`).
- **Mitigation:** the two front ends are independent implementations, and `tests/test_e3_contract_ir_parity.py` requires byte-identical canonical JSON on every example. A front-end bug has to be made identically in both languages to go unnoticed.
- **Trusted:** the checker's derivation of obligations from the IR (budgeted in `tests/test_e3_v2_budgets.py`).

## Canonical form

JSON serialized as Python `json.dumps(ir, sort_keys=True, separators=(",", ":"))` with `ensure_ascii=True`, matching `skylang-e3/src/json.rs` `to_canonical_json`. The digest is `"sha256:" + hex(sha256(canonical_json))`.

## Shape

```
{
  "schema": "skylang.contract_ir.v1.5",
  "system": "<first system name>",
  "principals": [[name, [[field, type], ...]]],
  "refinements": [[name, base_type, predicate_expr]],
  "entities": [
    {"name": E, "fields": [[f, type]], "invariants": [[name, expr, scope_or_null]], "transitions": [[field, [[from, to], ...sorted]]]}
  ],
  "relations": [[name, entity, [[fk_field, target_entity], ...], predicate_expr, action_or_null]],
  "functions": [[Module.fn, [[p, type]], return_type, [requires_expr], [ensures_expr]]],
  "policies": [[name, entity, field_or_null, expr, action_or_null]],
  "contracts": [{"name": C, "params": [[p, type]], "body": [stmt], "ensures": [expr]}]
}
```

Types are the source spelling with whitespace removed; arguments are kept inline (`Currency(USD)`, `Enum(A,B)`, `Ref<Order>`).

`functions` (new in v1.1) lists the `fn` signatures declared in the system's `forge` and `fabric` blocks, sorted by qualified name (`ClearingMath.settled_fee`). A return type is kept without arguments (`Currency`), as the Python front end records it. An `ensures` clause refers to the return value as `result`.

## Statements

| IR | Source |
|---|---|
| `["lookup", binding, entity, key_expr]` | `b = Db.get(Entity, key) else ...` |
| `["ensure", expr]` | `ensure` / `require` |
| `["let", name, type_or_null, expr]` | `let` (optional type annotation without `(...)` args, e.g. `Currency`, `Int`, `null` when omitted) |
| `["assign", path, op, expr]` | `x.f = e`, `x.f += e`, `set x = e` (`op` is `=`, `+=` or `-=`) |
| `["construct", binding, entity, [[field, expr], ...]]` | `b = Entity(field: e, ...)`, fields in source order; every argument must be named |
| `["if", cond, then[], else[]]` | `if` / `else` (`elif` nests in `else`) |
| `["return", expr]`, `["outcome"]` | `return e` (arithmetic checked for overflow) / `outcome` |
| `["other"]` | anything else (`for`, `while`, `emit`, unnamed construction, ...) |

Saves are omitted: no obligation depends on them, and the indented syntax inserts implicit saves.

## Expressions

`["int", n]`, `["dec", text]`, `["str", s]`, `["bool", b]`, `["none"]`, `["name", n]`, `["field", expr, f]`, `["un", op, expr]`, `["bin", op, lhs, rhs]`, `["call", name, [args]]`, `["other"]`.

Boolean operators are normalized to `&&`, `||` and `!`. Literals are exactly `true`, `false` and `none`, as in the Python front end.

## Fail closed

The checker must treat any `["other"]` reachable from a contract body as making that contract's obligations unprovable. An unknown construct can never be skipped silently.

## Certificates (`skylang.proof_cert.v2`)

A certificate carries the IR in `contract_ir`, and `certificate_sha256` covers `schema`, `system`, `contract_ir`, `summary` and `obligations`. Each obligation's `sha256` covers `contract`, `entity`, `invariant`, `formula`, `status`, `proof_tier`, `witness` and `assumes` (sorted callee names; see below). The IR is the source as written, before resolution rewrites it (for example, inlining pure `def` helpers). `skylang.proof_cert.v1` certificates, which have no IR, are refused.

Both checkers (`kernel_e3/certificate.py::derive_obligations`, `skylang-e3/src/certificate.rs::derive_obligations`) derive two sets of `(contract, entity, invariant)` keys:

- **Required:** every invariant of every entity a contract writes (constructs or assigns a field through a `lookup` or `construct` binding, in either branch of an `if`), every `transitions.<field>` declared on an entity whose `<field>` is assigned, and every `policy.<name>` declared on an entity the contract binds (entity-level) or mutates/constructs the guarded field of (field-level). Note: Z3 certificates record policies under `entity: "arithmetic"`, while E3 records `entity: <EntityName>`; the checker accepts either key for coverage.
- **Bindable:** in a contract with no `["other"]` and no field write through a name that is not an entity binding, every invariant, `transitions.<field>`, `policy.<name>`, and `refine.<name>` of entities/refinements it touches, plus `(contract, "arithmetic", "overflow")`; and at system scope `(system, entity, "non_vacuity.entity")` for every declared entity and `(system, entity, "non_vacuity.relation.<name>")` for every declared relation (`v1.4`). Only these keys may carry a `proved_by_construction` or `proved_by_certificate` witness. Everything else (Forge function obligations, `forge_requires`, loop invariants, relation preservation across mutations, queries, migrations) must be `proved_by_z3_oracle`.

`skylang verify-cert --source <dir|file.lx>` additionally requires `contract_ir` to equal the IR of the given source; `skylang-verify --ir <file>` does the same with an IR from `skylang-native parse <file.lx> --json --ir`, so the binding can be checked against the independent Rust front end.

## Farkas binding (`ir_farkas`)

A Farkas proof is bound to the source: the checker builds every linear row itself from the IR, and the witness supplies only multipliers. The unbound `farkas_linear` kind, whose rows came from the prover, is no longer accepted. Both checkers implement the derivation (`certificate.py::derive_cases`, `certificate.rs::derive_cases`); they must agree on rows and row order, which the tamper-parity tests check.

**Values.** Integer affine maps over fresh variables. A numeric variable (`Int`, `Quantity`, `Currency`, `Timestamp`; arguments ignored) gets two bound rows for its type when it is created. `["int", n]` is `n`; `["dec", d]` is `d × 100` (minor units, as the Z3 encoding) when `d` matches `-?[0-9]+(\.[0-9]+)?` and the product is whole. `+` and `-` combine affine values; `*` needs one constant side; anything else (division, strings, enums, optionals, unknown names or calls) is unknown.

**Atoms.** A comparison of two affine values becomes rows `coeffs · x <= rhs`, with strict comparisons tightened by 1 (all variables are integers); `==` gives two rows and `!=` two alternatives. `&&`, `||` and `!` produce alternatives (a disjunction of row lists). An atom over an unknown value is dropped. That only weakens the hypotheses (or the negated goal), so it can lose a proof but never admit a wrong one.

**Execution.** For one obligation `(contract, entity, invariant)` the checker runs the contract body along every path:

| Statement | Effect |
|---|---|
| params | a fresh variable per numeric parameter |
| `lookup b E` | fresh variables for `b`'s fields; `E`'s invariants assumed |
| `ensure e` | `e` assumed |
| `let n e` | `n` bound to the value of `e` |
| `assign path op e` | the field or local updated (`=`, `+=`, `-=`); a deeper path makes the field unknown |
| `construct b E fields` | `b`'s fields set from the arguments, the rest unknown |
| `if c t e` | one path per alternative of `c` (then) and of `!c` (else) |
| `return`, `outcome` | no effect (neither ends execution at runtime) |
| anything else | not derivable (fail closed) |

"Assumed" adds the rows if the condition has exactly one alternative, drops the path if it has none (it cannot run), and adds nothing if it has several. A name bound twice on one path is not derivable. A call to a function listed in `functions` yields a fresh variable for `result` with its return-type bounds and its `ensures` assumed; those rows are tagged with the callee. Calls to anything else are unknown.

**Cases.** At the end of each path, for every binding of `entity` written on that path, and each alternative of the negated invariant, there is one case: the path's rows plus the goal rows. More than 64 paths or cases is not derivable.

**Witness.** `{"kind": "ir_farkas", "cases": [[m0, m1, ...], ...]}`: one list of non-negative integer multipliers per case, one per row. The checker requires each combination to cancel every variable and sum to a negative constant. `ir_farkas` is accepted only as a whole obligation's witness, never nested.

**Assumptions.** An obligation's `assumes` must equal the callees whose rows the witness uses (non-zero multiplier). With `--strict-no-oracle` (`--require-e3`), each assumed callee needs a non-oracle `(callee, *, forge.ensures)` entry in the certificate. A fabric function (Python, JVM, ...) has no such entry, because its `ensures` is checked at runtime at the seam; an obligation that assumes one therefore never passes the strict check. Forge function obligations are outside the IR today, so no `forge.ensures` entry is certifiable yet and no assumption passes the strict check either; when they become bindable, the strict check must also require the call site's `forge_requires`, since a callee's `ensures` holds only when its `requires` did.

**Overflow binding.** `(contract, "arithmetic", "overflow")` obligations are bound to the source using `ir_farkas` as well. Unbound witness kinds (`interval_bound`, etc.) are refused on overflow obligations. During contract execution, every numeric sub-expression (`+`, `-`, `*`, `/`, unary `-`) and target site (`let`, `assign`, `construct`, `lookup` key and entity pre-invariants, `ensure`, `return`, and `if` conditions once before branching) is typed against the numeric tower (`Int`, `Quantity`, `Currency`, `Timestamp`, with scale-neutral `0` widened to match its peer) and emits two cases (underflow `val <= lo - 1` and overflow `val >= hi + 1`) under the path rows in force at that point. Non-numeric types (`UUID`, `String`, `Bool`, `Enum`, `Ref`, `List`, `Map`, `Optional<None>`) are skipped; any unmodelled type (such as `null`, `Optional<Int>`, or `refine` types) or non-linear arithmetic (`x * y`, `/`, unknown calls) fails closed, returning the obligation to `z3_oracle`.

## State-machine and policy binding (`ir_transitions`, `ir_policy`)

- **`ir_transitions`** verifies `(contract, entity, "transitions.<field>")` directly from the IR. The required obligations are derived from fields written on looked-up bindings. Both checkers walk every reachable path (splitting on `if` and `||` up to `MAX_CASES = 64`), track finite `Enum(<=64)` states as bitmasks narrowed by equality and disequality guards, and check each write to a transition field on a looked-up binding against the declared edges and reflexive self-transitions. A constructed row establishes its initial state at creation.
- **`ir_policy`** verifies `(contract, entity, "policy.<name>")` directly from the IR. Both checkers track finite-enum bitmasks and scalar path equality and disequality across `if` and `||` guards and require a declared `principal` parameter. They evaluate unscoped and `on create` policies on constructed bindings at the end of each path, after all field writes. On looked-up bindings, entity-level read and update policies are checked at the end of the path, with update policies applying only to written rows. Applicable field policies are also checked at assignment sites.

Finalize constructed and looked-up rows before saving them. The compiler rejects writes to a saved binding and repeat saves of the same binding so the row checked at the end of the contract matches the row staged for persistence.

## Non-vacuity binding (`ir_non_vacuity`, Charter item C2, `v1.4`)

- **Obligations:** System-scoped `(system, entity, "non_vacuity.entity")` and `(system, entity, "non_vacuity.relation.<name>")` may be certified only with `witness.kind == "ir_non_vacuity"` (never nested). Both constructive provers synthesize concrete sample rows only for entities that declare invariants or refined fields and for declared relations whose source and foreign-key targets can be instantiated cleanly, and pass each candidate witness through `check_ir_non_vacuity` before emitting `unsat`.
- **Witness format:** `{"kind": "ir_non_vacuity", "rows": {"row": {<field>: <json>, ...}, "<fk_field>": {<field>: <json>, ...}}}`. For every referenced row, the ground checker validates every field type against the numeric tower / enum variants / empty `List` / `Optional` / refinement predicates (`self`), checks every entity invariant, verifies non-null foreign-key links (`src[fk] == tgt["id"]`), and evaluates the relation predicate using a pure ground expression evaluator (no deduction).

**Parked legacy kinds (Amendment 3):** Unbound Z3-emitted witness kinds (`interval_eval`, `inductive_loop`, `congruence_case`) stay on `z3_oracle` rather than adding IR derivation for host-only Z3 obligations.

## Loom v1.4 amendment: IR v1.5

v1.5 separates the scoped wire format from v1.4 (C2). Older schema identifiers
are refused; regenerate certificates from source. Invariant scope is null,
`create`, or `update`; policy action is null, `read`, `create`, or `update`;
relation action is null, `create`, or `update`. Unscoped entries retain their
legacy shorter tuple shape. Contracts carry an `ensures` expression list when nonempty (absence means no clauses).
Each ensures clause requires `(contract, contract, "ensures.<index>")` coverage.
Create scopes apply to construction; update scopes apply only to writes through
lookup bindings. A field changed after construction is not an update to an
existing row. Entity update policies apply only on paths that write the binding.
`old` expressions carry the contract-entry pre-state and remain oracle-backed
when outside the constructive checker fragment. Scoped relations do not acquire
one-state non-vacuity obligations.
