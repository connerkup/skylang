# Language X — Draft Specification v0.1

An AI-Native, Deterministic Super Language for Intent-Driven Systems Engineering

## 1. System overview & design philosophy

Language X is a high-density, super-declarative specification language designed
for Software Engineering 3.0. It unifies application logic, domain state
invariants, infrastructure topologies, and user interaction contracts into a
single executable specification.

### Core principles

- **Intent as primary source of truth.** Human engineers define system
  boundaries, invariants, and operational goals. Source code syntax,
  infrastructure manifests, and database schemas are deterministic compilation
  artifacts.
- **Gradual specification & Degree of Freedom (DoF) gating.** Specifications
  express degrees of freedom. The compiler measures structural entropy and
  enforces deterministic resolution before emitting target code.
- **Compile-once, run-many execution.** Generative AI is restricted to the
  parsing and translation phase via Grammar-Constrained Decoding (GCD).
  Execution, compilation, and formal verification are 100% deterministic.
- **Canonical Graph Intermediate Representation (IR).** Language X compiles into
  a target-agnostic Graph IR before emitting downstream code for Python,
  TypeScript, Rust, SQL, or Terraform.
- **Craftsman agency & escape hatches.** High-level abstractions preserve direct
  developer control through first-class Foreign Function Interfaces (FFIs) and
  target-specific overrides.

## 2. MVP core primitives

Language X replaces imperative execution mechanics with six unified primitives.

### Domain & state

| Primitive | Role |
|---|---|
| `entity` | Core domain object, fields, and explicit type system |
| `invariant` | First-class mathematical constraint on an entity or workflow; must hold across all state transitions |

### Infrastructure & pipelines

| Primitive | Role |
|---|---|
| `store` | Declarative durable state. **Admitted kind today:** `Relational<…>` (Postgres). Document / Key-Value / Graph are not admitted (resolution `LXR003`; `Document<…>` removed from the grammar) |
| `stream` | Event queue / async pipeline replacing explicit pub/sub and thread orchestration |

### Logic & interface

| Primitive | Role |
|---|---|
| `contract` | Transactional workflow / API unit: guarantees, inputs, mutations |
| `view` | **Non-kernel / structural only.** Presentation binding to a contract (UI hints). Not closed-core verification; programs compile without views |
| `surface` | **Non-kernel / structural only.** Declares a presentation artifact (e.g. CSS / Html / Js path). Not an invariant proof; optional relative to the txn path |

### Craftsman modifiers

| Modifier | Role |
|---|---|
| `@unsafe` | Suppresses selected structural DoF hints (e.g. missing `Atomic`) and permits craftsman-authority surface projection. Does **not** waive proof, capability, or ExactlyOnce gates |
| `@target(Language)` | Pins a module/contract to a designated runtime |
| `@override` | Replaces compiler-generated target code with hand-crafted native code while keeping the AST contract intact |

## 3. Mathematical verification & DoF linter

### Structural hints vs semantic DoF

The toolchain still computes a **structural-hint** report (legacy \(H\)) for IDE
guidance: missing layouts, unbound styles, empty contracts, and similar
omissions. These hints are **not** the semantic Degree of Freedom measure.

Semantic DoF is the quotient \(W(S)/{\sim_O}\) over admissible worlds under an
observation profile. See [`LOGICAL_WORLDS_AND_DOF_V0.1.md`](LOGICAL_WORLDS_AND_DOF_V0.1.md).
Legitimate freedom does not halt emission; adjudication, capability, proof, and
surface failures do.

| Band (structural hints only) | Meaning |
|---|---|
| \(H = 0\) | No structural omissions flagged |
| \(0 < H \le H_{\max}\) | IDE may offer guided exploration; emission still allowed |
| \(H > H_{\max}\) | IDE halt recommendation; compiler does not gate on this alone |

Default draft \(H_{\max} = 8\) for MVP modules (configurable per compile call).
## 4. Compilation architecture

Five-stage deterministic pipeline:

1. **Natural language translation (inference).** Spoken/NL intent parsed by an
   LLM bound by GCD to Language X's EBNF grammar.
2. **AST construction & DoF analysis.** Build AST; compute \(H\).
3. **Canonical Transition IR.** Typed ordered reads, guards, mutations,
   constructors, saves, and durable event intents are lowered once.
4. **Capability and formal verification gates.** Atomic/ExactlyOnce
   capabilities are checked, then Z3 proves that pre-invariants plus guards and
   the transition imply every post-invariant by finding the negation `unsat`.
   `sat`, `unknown`, and unsupported operations halt emission.
5. **Canonical Graph IR.** Nodes = entities/contracts; edges = typed data
   flows/dependencies.
6. **Surface validation planning and pluggable emitter synthesis.**
   - Database → SQL DDL + CHECK constraints
   - Backend → Python / Node.js / Rust handlers
   - Frontend → React / TypeScript components & hooks
   - Infrastructure → Terraform / AWS CDK

## 5. Multi-target emission mappings

When a program compiles at \(H = 0\), emitters produce standard artifacts. See
`examples/ecommerce/emissions/` for the MVP reference mappings (PostgreSQL DDL,
TypeScript/Express checkout router, Terraform HCL).

## 6. IDE & tooling (Design-Space Navigator)

Projectional environment with three panels:

1. **Language X Editor** — high-density text with live SMT checks and DoF
   indicators.
2. **Design-Space Navigator** — in-memory simulation; when \(H > 0\) for UI,
   a Branch Carousel previews visual variants. Selecting a variant injects
   explicit layout constraints and locks DoF toward \(H = 0\).
3. **Target Code & AST Inspector** — emitted TypeScript / Rust / SQL /
   Terraform with bidirectional highlight to intent blocks.

## 7. Transaction and delivery claims

Claims fall into categories — see [`CLAIM_CATEGORIES_V0.1.md`](CLAIM_CATEGORIES_V0.1.md).
**Proof claims** (invariants, numeric side conditions, totality) are discharged by
Z3 or the grammar. **Execution capabilities** are the only legal `guarantee:`
names:

- **`Atomic`** (execution, **supported**) covers PostgreSQL mutations and durable
  event intent written to the outbox in the same transaction. Network effects
  are forbidden inside that transaction. Bound is the Relational store plus
  emission shape; enforcement is capability gates and Postgres execution tests —
  not Z3. **Non-claims:** no Z3 theorem about row locks, interleaving, or
  serializability beyond that single Postgres transaction. This is the permanent
  v0.1 product stance (execution-only), not an unfinished proof gap.
- **`ExactlyOnce`** (execution) covers one logical durable state transition and
  one logical outbox effect for an explicit UUID idempotency key. The execution
  row stores a deterministic request hash and response. An identical retry
  returns the response; different input with the same key is a 409 conflict.
  Bound is the declared key; enforcement is claim/replay plus tests — not Z3.
- **Abandoned claims are recoverable.** The claim and its completion commit in
  the same transaction, so a committed claim without a completion means the
  earlier attempt rolled back. The handler re-executes the transition under the
  claim's row lock rather than replaying a null response.
- **Broker delivery is at least once** (runtime note, not a `guarantee:` name).
  Dispatch uses a stable `eventId` and a send-then-mark protocol. Consumers must
  persistently deduplicate by `eventId`. This specification does not claim
  physical exactly-once SQS delivery.

All semantic, capability, proof, graph, and surface-validation gates complete
before target or surface files are written.

Emission claims are validated by execution: generated modules are compiled with
the real TypeScript compiler against `express` and `knex` typings, and the
reference program's SQL and router run against PostgreSQL to exercise retries,
key reuse, guard rollback, concurrent contention, abandoned-claim recovery, and
outbox dispatch.

## 8. Non-goals for v0.1

- Production-grade GCD NL front-end
- Complete React/Terraform emitters
- Distributed consensus / multi-region runtime semantics

This remains a draft reference compiler, not a production runtime. Its covered
subset proves typed contract transitions and emits a PostgreSQL-oriented
idempotency/outbox implementation; unsupported operations halt.
