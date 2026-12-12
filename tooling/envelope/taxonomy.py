"""Construct taxonomy for the Language X vocabulary envelope.

The recon sprint measured how often real code uses constructs Language X cannot
express, but its categories were invented, so it could not say what it had
missed. This taxonomy is anchored differently: every statement and expression
kind in Python's ASDL must map to exactly one construct class, which makes the
enumeration provably exhaustive over Python rather than merely plausible.

Three axes govern whether a construct may enter the language, in priority order.

1. Decidability. Language X's value is a discharged proof, so a construct that
   pushes the solver out of a fragment it can decide is not admissible however
   common it is.
2. Transfer. A proof only means something if every emission target's semantics
   refine the proof model's. A construct whose targets are more permissive than
   the model, or narrower than it, cannot carry a guarantee.
3. Frequency. What real code actually needs. This only prioritises within the
   region the first two axes already permit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

# Escalating distance from what Language X can discharge today, cheapest first.
# The first three keep the solver inside a quantifier-free fragment it decides
# outright.
#
# Only the first six are costs in the solver-fragment sense. The last three are
# not: they say a construct needs a different *model class*, or information
# Language X does not possess, or that it is excluded by policy. Nothing here
# claims a construct has no logical model, because modelability is a property of
# a construct paired with a model class, never of a construct alone.
DECIDABILITY = {
    "quantifier_free": "Stays in quantifier-free linear arithmetic and equality",
    "finite_domain": "Decidable because the numeric tower is bounded",
    "case_split": "Adds proof paths but no new theory",
    "requires_arrays": "Needs the theory of arrays or sets",
    "requires_quantifiers": "Needs explicit quantification",
    "requires_induction": "Needs loop invariants; undecidable in general",
    "requires_interleaving": "Needs a concurrent semantics, not one sequential transition",
    "requires_external_spec": "Modelable only against a supplied specification of the far side",
    "deliberately_unmodeled": "Excluded by policy rather than by any limit of modelling",
}

# Language X's model class: one sequential transition over bounded numerics, with
# no interleaving and no environment. A construct in SOLVER_FRAGMENT is costed
# within that model; a construct in OUTSIDE_MODEL_CLASS is not costed by it at
# all, and admitting one would mean changing the model rather than paying more.
OUTSIDE_MODEL_CLASS = frozenset(
    {"requires_interleaving", "requires_external_spec", "deliberately_unmodeled"}
)
SOLVER_FRAGMENT = frozenset(DECIDABILITY) - OUTSIDE_MODEL_CLASS

# Transfer status of a construct against one emission target.
TRANSFER = {
    "exact": "Target semantics equal the proof model",
    "restricted": "Target is narrower, so the proof is restricted to the region where they agree",
    "absent": "Target cannot express the construct",
    "unproven": "Language X does not admit the construct, so no transfer is claimed",
}

TARGETS = ("python", "typescript", "sql")

# Node kinds that exist in some supported interpreters but not others, so their
# absence is version drift rather than a typo in a mapping. Python's ASDL grows
# over time and the envelope is checked against whichever interpreter runs it.
VERSION_DEPENDENT_NODES = frozenset(
    {
        "TypeAlias",  # 3.12+
        "TemplateStr",  # 3.14+ (PEP 750)
        "Interpolation",  # 3.14+ (PEP 750)
        "TryStar",  # 3.11+
    }
)


@dataclass
class Construct:
    id: str
    summary: str
    admitted: bool
    decidability: str
    transfer: Dict[str, str]
    python_nodes: List[str] = field(default_factory=list)
    ts_kinds: List[str] = field(default_factory=list)
    sql_surface: List[str] = field(default_factory=list)
    recon_class: str | None = None
    notes: str = ""


def _admitted(**transfer: str) -> Dict[str, str]:
    return {target: transfer.get(target, "exact") for target in TARGETS}


_UNPROVEN = {target: "unproven" for target in TARGETS}


CONSTRUCTS: List[Construct] = [
    # ---------------------------------------------------------------- admitted
    Construct(
        id="binding",
        summary="Introduce a named value from a store lookup or a construction",
        admitted=True,
        decidability="quantifier_free",
        transfer=_admitted(),
        python_nodes=["Assign", "AnnAssign", "Name"],
        ts_kinds=["VariableStatement", "VariableDeclaration", "Identifier"],
        sql_surface=["SELECT", "FROM", "WHERE"],
    ),
    Construct(
        id="field_access",
        summary="Read a declared field of a bound entity",
        admitted=True,
        decidability="quantifier_free",
        transfer=_admitted(),
        python_nodes=["Attribute"],
        ts_kinds=["PropertyAccessExpression"],
        sql_surface=["column reference"],
    ),
    Construct(
        id="arithmetic",
        summary="Bounded integer and scaled-currency arithmetic",
        admitted=True,
        decidability="finite_domain",
        transfer=_admitted(typescript="restricted", sql="restricted"),
        python_nodes=["BinOp", "UnaryOp", "Constant"],
        ts_kinds=["BinaryExpression", "PrefixUnaryExpression", "NumericLiteral"],
        sql_surface=["arithmetic operators", "NUMERIC", "INT"],
        notes=(
            "Transfer is restricted rather than exact: division is admitted only "
            "for non-negative operands with a strictly positive divisor, the "
            "region where Z3's flooring division, Postgres truncation and "
            "Math.trunc agree. Currency division is rejected outright because it "
            "needs a rounding mode. Money is carried in minor units so that "
            "TypeScript never multiplies through float64."
        ),
    ),
    Construct(
        id="comparison",
        summary="Ordering and equality over same-scale operands",
        admitted=True,
        decidability="quantifier_free",
        transfer=_admitted(),
        python_nodes=["Compare"],
        ts_kinds=["BinaryExpression"],
        sql_surface=["comparison predicates"],
        notes=(
            "Cross-scale comparison is rejected so that an integer literal can "
            "never be silently read as minor units. Literal zero is the one "
            "exception, being the same value at every scale."
        ),
    ),
    Construct(
        id="boolean_connective",
        summary="Conjunction, disjunction and negation of conditions",
        admitted=True,
        decidability="quantifier_free",
        transfer=_admitted(),
        python_nodes=["BoolOp"],
        ts_kinds=["BinaryExpression"],
        sql_surface=["AND", "OR", "NOT"],
    ),
    Construct(
        id="guarded_exit",
        summary="Precondition that rejects the whole transition when it fails",
        admitted=True,
        decidability="case_split",
        transfer=_admitted(),
        python_nodes=["Assert"],
        ts_kinds=["IfStatement", "ThrowStatement"],
        sql_surface=["CHECK"],
        notes=(
            "This is the degenerate selection that keeps Language X total: a "
            "guard can only exit, never choose between continuations."
        ),
    ),
    Construct(
        id="field_mutation",
        summary="In-memory mutation of a bound entity field",
        admitted=True,
        decidability="finite_domain",
        transfer=_admitted(),
        python_nodes=["AugAssign"],
        ts_kinds=["BinaryExpression"],
        sql_surface=["UPDATE SET"],
    ),
    Construct(
        id="durable_write",
        summary="Persist mutated or constructed bindings inside the transaction",
        admitted=True,
        decidability="quantifier_free",
        transfer=_admitted(),
        python_nodes=["Expr", "Call"],
        ts_kinds=["CallExpression", "AwaitExpression"],
        sql_surface=["INSERT", "UPDATE", "BEGIN", "COMMIT"],
    ),
    Construct(
        id="effect_emit",
        summary="Enqueue exactly-once durable effects through the outbox",
        admitted=True,
        decidability="quantifier_free",
        transfer=_admitted(),
        python_nodes=[],
        ts_kinds=[],
        sql_surface=["INSERT"],
    ),
    # --------------------------------------------------------------- candidates
    Construct(
        id="branching_divergent",
        summary="Select between continuations that both proceed",
        admitted=True,
        decidability="case_split",
        transfer=_admitted(sql="absent"),
        python_nodes=["If", "IfExp", "Match", "match_case"],
        ts_kinds=["IfStatement", "ConditionalExpression", "SwitchStatement", "CaseBlock"],
        sql_surface=["CASE"],
        recon_class="branching_divergent",
        notes=(
            "Admitted via `if / else` blocks inside contracts with Z3 path-guarded "
            "SSA merging (`ite_sym`) and branch-scoped side-condition premises."
        ),
    ),
    Construct(
        id="optional_null",
        summary="Values that may be absent, and tests for absence",
        admitted=True,
        decidability="case_split",
        transfer=_admitted(sql="restricted"),
        python_nodes=[],
        ts_kinds=["QuestionQuestionToken", "NonNullExpression"],
        sql_surface=["NULL", "IS NULL", "COALESCE"],
        recon_class="optional_null",
        notes=(
            "Admitted via `Optional<T>`, `none`, `some(x)`, `.isSome`, `.isNone`, "
            "`unwrapOr(opt, d)`, and fail-closed `.unwrap` (`optional_unwrap` "
            "proof obligation). Maps to nullable SQL columns with explicit IS NULL / "
            "IS NOT NULL / COALESCE predicates and TS `T | null`."
        ),
    ),
    Construct(
        id="set_query",
        summary="Query, filter or project a collection of entities",
        admitted=False,
        decidability="requires_arrays",
        transfer=_UNPROVEN,
        python_nodes=["ListComp", "SetComp", "DictComp", "comprehension", "Subscript", "Slice"],
        ts_kinds=["ArrayLiteralExpression", "ElementAccessExpression"],
        sql_surface=["SELECT", "WHERE", "IN", "EXISTS"],
        recon_class="set_query",
        notes=(
            "Second most frequent blocker in the recon but expensive here: it "
            "leaves the quantifier-free fragment for arrays or quantifiers."
        ),
    ),
    Construct(
        id="aggregate_join",
        summary="Aggregate or relate multiple entity sets",
        admitted=False,
        decidability="requires_quantifiers",
        transfer=_UNPROVEN,
        python_nodes=[],
        ts_kinds=[],
        sql_surface=["GROUP BY", "JOIN", "window functions", "SUM", "COUNT"],
        recon_class="aggregate_join",
    ),
    Construct(
        id="bounded_fold",
        summary="Fold or map over a collection whose extent comes from its declaration",
        admitted=True,
        decidability="requires_arrays",
        transfer=_admitted(sql="restricted"),
        python_nodes=["For"],
        ts_kinds=["ForInStatement", "ForOfStatement"],
        sql_surface=["set-at-a-time evaluation, which needs no loop form"],
        recon_class="bounded_fold",
        notes=(
            "Admitted for statically bounded `List<T, N>` (`1 <= N <= 32`) via `for item in list` "
            "unrolling in Z3, preserving totality without requiring loop invariants or induction.\n\n"
            "Preserves totality, so the doctrine leaves it open where general "
            "repetition is permanently shut. Split out from a single `iteration` "
            "class that priced it as though it were a `while` loop: of the 143 "
            "candidates the recon marked as iteration, 112 use `for` only and 2 "
            "involve `while` at all, so nearly all of the apparent cost of "
            "totality was this construct being misfiled.\n\n"
            "Admissible only over a collection with a declared maximum "
            "cardinality. That bound is what makes the fold unrollable, which "
            "keeps the path count static and keeps this out of "
            "`requires_induction` -- the same move the numeric tower made when "
            "bounding integers restored decidability. Without a declared bound, "
            "proving anything about the accumulator needs an inductive invariant "
            "and the construct collapses back into the class below.\n\n"
            "The corpus does not supply such bounds: real code folds over "
            "unbounded query results. So lifting those candidates requires the "
            "craftsman to declare a cardinality, and the coverage this unlocks "
            "is contingent on that rather than free."
        ),
    ),
    Construct(
        id="unbounded_iteration",
        summary="Repetition whose extent comes from control flow rather than a declaration",
        admitted=False,
        decidability="requires_induction",
        transfer=_UNPROVEN,
        python_nodes=["While", "Break", "Continue"],
        ts_kinds=[
            "ForStatement",
            "WhileStatement",
            "DoStatement",
            "BreakStatement",
            "ContinueStatement",
        ],
        sql_surface=["recursive CTE", "PL/pgSQL LOOP"],
        recon_class="unbounded_iteration",
        notes=(
            "The cliff, and the only construct that forfeits both guarantees at "
            "once: `requires_induction` breaks decidable adjudication and "
            "unbounded repetition breaks totality. Permanently inadmissible in "
            "the closed core.\n\n"
            "That qualifier is deliberate. This class merges a `while` bounded by "
            "a declared variant, which terminates and is mechanically checkable, "
            "with one driven by an arbitrary outside event, which does not. Only "
            "the latter resists proof for the reason above. "
            "docs/GUARANTEE_BOUNDARY_V0.1.md records an unenforced design stance "
            "for scoping the guarantee to regions; until something there is "
            "implemented, every form here stays inadmissible.\n\n"
            "`Break` and `Continue` live here rather than with `bounded_fold` "
            "even though a `for` loop containing them still terminates, because "
            "they make the extent depend on control flow, which is exactly the "
            "property the doctrine requires a fold not to have. C-style "
            "`ForStatement` is here for the same reason: its extent comes from an "
            "arbitrary condition, unlike `for...of` over a collection.\n\n"
            "Measured cost of the totality stance: 2 of 386 recon candidates."
        ),
    ),
    Construct(
        id="exception_control",
        summary="Use raised exceptions as ordinary control flow",
        admitted=False,
        decidability="case_split",
        transfer=_UNPROVEN,
        python_nodes=["Try", "TryStar", "Raise", "ExceptHandler"],
        ts_kinds=["TryStatement", "CatchClause"],
        sql_surface=["EXCEPTION"],
        recon_class="exception_control",
        notes=(
            "Distinct from guarded exit: catching and continuing is a branch, "
            "whereas Language X guards can only abort the transition."
        ),
    ),
    Construct(
        id="async_concurrency",
        summary="Suspend on and interleave concurrent operations",
        admitted=False,
        decidability="requires_interleaving",
        transfer=_UNPROVEN,
        python_nodes=["Await", "AsyncFunctionDef", "AsyncFor", "AsyncWith"],
        ts_kinds=["AwaitExpression"],
        sql_surface=[],
        recon_class="async_concurrency",
        notes=(
            "The largest independent barrier in the recon: sole blocker for 25 "
            "candidates, more than any other class. Concurrency is thoroughly "
            "modelable -- interleaving semantics, Owicki-Gries, linearisability "
            "and TLA+ all do it -- but not in a model of one sequential "
            "transition, and the decision problem is only tractable for finite "
            "state. Note the emitted TypeScript is already async; what is "
            "inadmissible is concurrency observable inside a contract."
        ),
    ),
    Construct(
        id="string_manip",
        summary="Build or transform string values",
        admitted=False,
        decidability="requires_quantifiers",
        transfer=_UNPROVEN,
        python_nodes=["JoinedStr", "FormattedValue", "TemplateStr", "Interpolation"],
        ts_kinds=["TemplateExpression", "TemplateSpan"],
        sql_surface=["||", "concat"],
        recon_class="string_manip",
        notes="Z3's string theory is incomplete beyond equality and disequality.",
    ),
    Construct(
        id="raw_sql",
        summary="Escape into target-language query text",
        admitted=False,
        decidability="deliberately_unmodeled",
        transfer=_UNPROVEN,
        python_nodes=[],
        ts_kinds=[],
        sql_surface=["arbitrary"],
        recon_class="raw_sql",
        notes=(
            "Excluded by policy, not by difficulty: SQL has formal semantics and "
            "tools like Cosette decide equivalence over real fragments. Modelling "
            "it would defeat the purpose, since an escape hatch is what a "
            "craftsman reaches for when asserting authority outside the model. "
            "Treat its frequency as suspect rather than as demand for this "
            "construct: 19 of its 39 recon candidates are also blocked by "
            "set_query or aggregate_join, so much of it is set-query demand in "
            "disguise, and it is the sole blocker for only 5."
        ),
    ),
    Construct(
        id="locking",
        summary="Acquire explicit locks beyond the implicit row lock",
        admitted=False,
        decidability="requires_interleaving",
        transfer=_UNPROVEN,
        sql_surface=["SELECT FOR UPDATE", "LOCK TABLE", "advisory locks"],
        recon_class="locking",
        notes=(
            "Locks are a well-studied subject of verification, not an opaque "
            "one, but reasoning about them means reasoning about interleavings. "
            "Language X already depends on lock semantics -- the emitted router "
            "takes a row lock -- so this is a gap between what the emission "
            "relies on and what the proof model represents, and the exactly-once "
            "guarantee currently rests on execution tests rather than a proof."
        ),
    ),
    Construct(
        id="time",
        summary="Read the clock",
        admitted=True,
        decidability="finite_domain",
        transfer=_admitted(sql="restricted"),
        sql_surface=["now()", "CURRENT_TIMESTAMP"],
        recon_class="time",
        notes=(
            "Admitted for single-transaction `Clock.now()` and bounded `Timestamp` "
            "(epoch ms `0..253_402_300_799_999`), modelled as one constant `tx_now` "
            "per contract transaction and lowered to JS epoch-ms `number` and "
            "PostgreSQL `TIMESTAMPTZ`. Elapsed cross-transaction timing remains "
            "outside the single-transition model."
        ),
    ),
    Construct(
        id="external_io",
        summary="Call across a process or network boundary",
        admitted=False,
        decidability="requires_external_spec",
        transfer=_UNPROVEN,
        recon_class="external_io",
        notes=(
            "The only construct here with a principled impossibility, and it is "
            "an information limit rather than a modelling one: nothing can be "
            "proved about a black box. Given a specification of the far side it "
            "becomes an uninterpreted function with a pre- and postcondition, "
            "which is how modular verification has always treated callees. So "
            "the barrier is a missing specification, not a missing model."
        ),
    ),
    Construct(
        id="bulk_ops",
        summary="Write many rows in one statement",
        admitted=False,
        decidability="requires_quantifiers",
        transfer=_UNPROVEN,
        sql_surface=["INSERT ... SELECT", "UPDATE ... FROM"],
        recon_class="bulk_ops",
    ),
    Construct(
        id="abstraction",
        summary="Define and call user functions, methods and classes",
        admitted=False,
        decidability="requires_quantifiers",
        transfer=_UNPROVEN,
        python_nodes=[
            "FunctionDef",
            "ClassDef",
            "Lambda",
            "Return",
            "arg",
            "arguments",
            "keyword",
        ],
        ts_kinds=["FunctionDeclaration", "ClassDeclaration", "ArrowFunction"],
        sql_surface=["CREATE FUNCTION"],
        notes=(
            "Not measured by the recon because it treated each mutator as a "
            "closed unit. Contracts are Language X's only abstraction today."
        ),
    ),
    Construct(
        id="generator",
        summary="Produce values lazily",
        admitted=False,
        decidability="requires_induction",
        transfer=_UNPROVEN,
        python_nodes=["Yield", "YieldFrom", "GeneratorExp"],
        ts_kinds=["YieldExpression"],
    ),
    Construct(
        id="mutable_container",
        summary="Build in-memory collections",
        admitted=False,
        decidability="requires_arrays",
        transfer=_UNPROVEN,
        python_nodes=["List", "Dict", "Set", "Tuple", "Starred"],
        ts_kinds=["ArrayLiteralExpression", "ObjectLiteralExpression", "SpreadElement"],
        sql_surface=["ARRAY", "ROW"],
    ),
    Construct(
        id="deletion",
        summary="Remove a binding or a durable row",
        admitted=False,
        decidability="quantifier_free",
        transfer=_UNPROVEN,
        python_nodes=["Delete"],
        ts_kinds=["DeleteExpression"],
        sql_surface=["DELETE"],
        notes=(
            "Cheap to decide, but deleting durable state interacts with the "
            "invariant model in ways the world algebra does not yet cover."
        ),
    ),
    Construct(
        id="module_structure",
        summary="Imports, aliases and scope declarations",
        admitted=False,
        decidability="quantifier_free",
        transfer=_UNPROVEN,
        python_nodes=[
            "Import",
            "ImportFrom",
            "Global",
            "Nonlocal",
            "TypeAlias",
            "alias",
        ],
        ts_kinds=["ImportDeclaration", "ExportDeclaration", "ModuleDeclaration"],
        notes=(
            "Organisational rather than semantic. A system block is Language X's "
            "only unit of modularity today."
        ),
    ),
    Construct(
        id="statement_noop",
        summary="Statements with no effect on durable state",
        admitted=False,
        decidability="quantifier_free",
        transfer=_UNPROVEN,
        python_nodes=["Pass", "NamedExpr", "With"],
        ts_kinds=["EmptyStatement", "Block", "ExpressionStatement"],
        notes=(
            "`with` appears here because Language X owns the transaction "
            "boundary itself rather than exposing a context manager."
        ),
    ),
]


def by_id() -> Dict[str, Construct]:
    return {construct.id: construct for construct in CONSTRUCTS}
