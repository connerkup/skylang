from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple, Union


@dataclass(frozen=True)
class SourceSpan:
    """Half-open source range. Metadata only; excluded from semantic equality."""

    start: int
    end: int
    line: int
    column: int
    end_line: int
    end_column: int

    def as_dict(self) -> Dict[str, int]:
        return {
            "start": self.start,
            "end": self.end,
            "line": self.line,
            "column": self.column,
            "end_line": self.end_line,
            "end_column": self.end_column,
        }


def _span_field() -> Any:
    return field(default=None, compare=False, hash=False, repr=False)


@dataclass
class Field:
    name: str
    type_name: str
    type_args: List[str] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class Invariant:
    name: str
    expression: "Expression"
    scope: Optional[str] = None
    pairwise_vars: Optional[Tuple[str, str]] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass
class UniqueConstraint:
    fields: List[str] = field(default_factory=list)
    where: Optional["Expression"] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass
class IndexConstraint:
    fields: List[str] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class TransitionRule:
    from_state: str
    to_states: List[str] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class TransitionsDecl:
    field_name: str
    rules: List[TransitionRule] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class RelationBinding:
    fk_field: str
    target_entity: str
    span: Optional[SourceSpan] = _span_field()


@dataclass
class RelationDecl:
    name: str
    entity: str
    bindings: List[RelationBinding] = field(default_factory=list)
    expression: Optional["Expression"] = None
    scope: Optional[str] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass
class Entity:
    name: str
    fields: List[Field] = field(default_factory=list)
    invariants: List[Invariant] = field(default_factory=list)
    uniques: List[UniqueConstraint] = field(default_factory=list)
    indexes: List[IndexConstraint] = field(default_factory=list)
    transitions: List[TransitionsDecl] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class Store:
    name: str
    kind: str
    entities: List[str] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class Stream:
    name: str
    kind: str
    payload: str = ""
    span: Optional[SourceSpan] = _span_field()


@dataclass
class Param:
    name: str
    type_name: str
    type_args: List[str] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class NameExpr:
    name: str
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class LiteralExpr:
    value: Union[str, int, Decimal, bool, None]
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class UnaryExpr:
    op: str
    operand: "Expression"
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class FieldExpr:
    target: "Expression"
    field: str
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class BinaryExpr:
    left: "Expression"
    op: str
    right: "Expression"
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class CallExpr:
    function: str
    args: List["Expression"] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()

@dataclass(frozen=True)
class PatchFabric:
    fabric: str
    code: str = ""
    path: str = ""
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class PatchExpr:
    patches: List[PatchFabric] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class VarPattern:
    name: str
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class WildcardPattern:
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class LiteralPattern:
    value: Union[str, int, Decimal]
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class ConstructorPattern:
    name: str
    args: List["Pattern"] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


Pattern = Union[ConstructorPattern, VarPattern, WildcardPattern, LiteralPattern]


@dataclass(frozen=True)
class MatchArm:
    pattern: Pattern
    body: "Expression"
    guard: Optional["Expression"] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class MatchExpr:
    expr: "Expression"
    arms: List[MatchArm] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class IfExpr:
    condition: "Expression"
    then_expr: "Expression"
    else_expr: "Expression"
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class ArrayAccess:
    array: "Expression"
    index: "Expression"
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class QuantifierExpr:
    kind: str  # "forall" | "exists" | "sum" | "count"
    collection: "Expression"
    var_name: str
    body: "Expression"
    span: Optional[SourceSpan] = _span_field()


Expression = Union[
    NameExpr, LiteralExpr, UnaryExpr, FieldExpr, BinaryExpr, CallExpr, PatchExpr, MatchExpr, ArrayAccess, IfExpr, QuantifierExpr
]



@dataclass(frozen=True)
class LookupStatement:
    binding: str
    store: str
    entity: str
    key: Expression
    reject_code: str
    span: Optional[SourceSpan] = _span_field()
    reject_is_ident: bool = False


@dataclass(frozen=True)
class EnsureStatement:
    condition: Expression
    reject_code: str
    span: Optional[SourceSpan] = _span_field()
    reject_is_ident: bool = False


@dataclass(frozen=True)
class AssignmentStatement:
    target: FieldExpr
    op: str
    value: Expression
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class ConstructStatement:
    binding: str
    entity: str
    fields: Dict[str, Expression]
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class SaveStatement:
    store: str
    values: List[Expression]
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class DeleteStatement:
    store: str
    values: List[Expression]
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class EmitStatement:
    stream: str
    value: Expression
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class PatchStatement:
    target: str
    expr: PatchExpr
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class LetStatement:
    binding: str
    value: Expression
    is_linear: bool = False
    type_ref: Optional[str] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class SetStatement:
    target: str
    op: str
    value: Expression
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class IfStatement:
    condition: Expression
    then_body: List["Statement"] = field(default_factory=list)
    else_body: List["Statement"] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class ForStatement:
    binding: str
    iterable: Expression
    body: List["Statement"] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class WhileStatement:
    condition: Expression
    invariants: List[Expression] = field(default_factory=list)
    decreases: Optional[Expression] = None
    body: List["Statement"] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class WhereStatement:
    binding: str
    store: str
    entity: str
    row_var: str
    predicate: Expression
    limit: Optional[int]
    span: Optional[SourceSpan] = _span_field()
    includes: tuple[str, ...] = ()
    order_by: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class AggregateStatement:
    binding: str
    store: str
    method: str
    entity: str
    row_var: str
    predicate: Expression
    field: Optional[str] = None
    group_by: Optional[str] = None
    limit: Optional[int] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class ReturnStatement:
    value: Expression
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class OutcomeStatement:
    name: str
    span: Optional[SourceSpan] = _span_field()


Statement = Union[
    LookupStatement,
    WhereStatement,
    AggregateStatement,
    EnsureStatement,
    OutcomeStatement,
    AssignmentStatement,
    ConstructStatement,
    SaveStatement,
    DeleteStatement,
    EmitStatement,
    PatchStatement,
    LetStatement,
    SetStatement,
    IfStatement,
    ForStatement,
    WhileStatement,
    ReturnStatement,
]


@dataclass
class ErrorDecl:
    name: str
    code: str
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class GuardCall:
    name: str
    positional_args: List[Expression] = field(default_factory=list)
    named_args: List[Tuple[str, Expression]] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class GuardDecl:
    name: str
    params: List[Param] = field(default_factory=list)
    guards: List[GuardCall] = field(default_factory=list)
    body: List[Statement] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class Contract:
    name: str
    params: List[Param] = field(default_factory=list)
    guarantees: List[str] = field(default_factory=list)
    body: List[Statement] = field(default_factory=list)
    idempotency: Optional[str] = None
    modifiers: List[str] = field(default_factory=list)
    dof_spec: Optional[Union[int, str]] = None
    outcomes: List[str] = field(default_factory=list)
    ensures: List[Expression] = field(default_factory=list)
    guards: List[GuardCall] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class AbstractContractDecl:
    name: str
    params: List[Param] = field(default_factory=list)
    requires: List[Expression] = field(default_factory=list)
    ensures: List[Expression] = field(default_factory=list)
    dof_spec: Optional[Union[int, str]] = None
    outcomes: List[str] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ViewInput:
    name: str
    props: Dict[str, Any] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ViewAction:
    name: str
    props: Dict[str, Any] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ViewError:
    code: str
    props: Dict[str, Any] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ViewOutcome:
    name: str
    props: Dict[str, Any] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class View:
    name: str
    binds: str
    layout: Optional[str] = None
    style: Optional[str] = None
    inputs: List[ViewInput] = field(default_factory=list)
    actions: List[ViewAction] = field(default_factory=list)
    errors: List[ViewError] = field(default_factory=list)
    outcomes: List[ViewOutcome] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class SurfaceDecl:
    name: str
    media: str
    path: str = ""
    mode: str = "ImportExport"
    authority: str = "Shared"
    props: Dict[str, Any] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class StitchItem:
    name: str
    params: List[Param] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class StitchDecl:
    name: str
    items: List[StitchItem] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class InvokeStatement:
    contract: str
    args: Dict[str, Expression] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class SeamWhileStatement:
    condition: Expression
    body: List[SeamStatement] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class SeamAssignStatement:
    target: str
    op: str
    value: Expression
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class SeamEnsureStatement:
    condition: Expression
    reject_code: str
    span: Optional[SourceSpan] = _span_field()
    reject_is_ident: bool = False


@dataclass(frozen=True)
class SeamIfStatement:
    condition: Expression
    then_body: List["SeamStatement"] = field(default_factory=list)
    else_body: List["SeamStatement"] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ScreenValue:
    name: str
    type_name: str
    type_args: List[str]
    expression: Expression
    span: Optional[SourceSpan] = _span_field()
    mirrors: Optional[Tuple[str, str]] = None
    scoped: bool = False


@dataclass
class ScreenScope:
    field: str
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ScreenCollection:
    name: str
    item_type: str
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ScreenRoute:
    field: str
    arms: List[Tuple[str, str]]
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ScreenSend:
    target: str
    args: List[Tuple[str, Expression]]
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ScreenIf:
    condition: Expression
    then_body: List["ScreenStatement"]
    else_body: List["ScreenStatement"]
    span: Optional[SourceSpan] = _span_field()


ScreenStatement = Union[SeamAssignStatement, SeamEnsureStatement, ScreenIf, ScreenSend]


@dataclass
class ScreenHandler:
    kind: str
    name: str
    params: List[str]
    body: List[ScreenStatement]
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ScreenRejectCase:
    target: str
    code: str
    code_is_ident: bool = False
    body: List[ScreenStatement] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ScreenWhenBlock:
    condition: Expression
    items: List[Union[ScreenHandler, "ScreenWhenBlock", ScreenRejectCase]] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ScreenDecl:
    name: str
    stitch: str
    state: List[ScreenValue] = field(default_factory=list)
    derives: List[ScreenValue] = field(default_factory=list)
    invariants: List[Invariant] = field(default_factory=list)
    routes: List[ScreenRoute] = field(default_factory=list)
    handlers: List[ScreenHandler] = field(default_factory=list)
    when_blocks: List[ScreenWhenBlock] = field(default_factory=list)
    reject_cases: List[ScreenRejectCase] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()
    scopes: List[ScreenScope] = field(default_factory=list)
    collections: List[ScreenCollection] = field(default_factory=list)


@dataclass(frozen=True)
class SeamMatchArm:
    pattern_kind: str  # "ctor" | "wildcard" | "bare"
    name: Optional[str] = None
    bindings: List[str] = field(default_factory=list)
    body: List["SeamStatement"] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class SeamMatchStatement:
    subject: Expression
    arms: List[SeamMatchArm] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


SeamStatement = Union[
    InvokeStatement,
    SeamWhileStatement,
    SeamIfStatement,
    SeamMatchStatement,
    SeamAssignStatement,
    SeamEnsureStatement,
    LetStatement,
    SetStatement,
]


@dataclass
class SeamDecl:
    name: str
    params: List[Param] = field(default_factory=list)
    binds: Optional[str] = None
    guarantees: List[str] = field(default_factory=list)
    idempotency: Optional[str] = None
    decreases: Optional[str] = None
    waivers: List[str] = field(default_factory=list)
    body: List[SeamStatement] = field(default_factory=list)
    stitch_param: Optional[str] = None
    on_stitch_body: List[SeamStatement] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()




@dataclass
class ImportPatchDecl:
    name: str
    patches: List[PatchFabric] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class VariantDef:
    name: str
    fields: List[Field] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ADTDecl:
    name: str
    variants: List[VariantDef] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class RecordDecl:
    name: str
    fields: List[Field] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ForgeFnSig:
    name: str
    params: List[Param] = field(default_factory=list)
    return_type: str = "Int"
    requires: List[Expression] = field(default_factory=list)
    ensures: List[Expression] = field(default_factory=list)
    is_unbounded: bool = False
    span: Optional[SourceSpan] = _span_field()
    is_effect: bool = False
    return_type_args: List[str] = field(default_factory=list, compare=False, repr=False)


@dataclass
class ForgeJointDecl:
    name: str
    path: str
    functions: List[ForgeFnSig] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()
    resolved_z_module: Any = field(default=None, compare=False, hash=False, repr=False)


@dataclass
class FabricDecl:
    name: str
    lang: str
    path: str
    timeout_ms: int = 5000
    manifest_path: Optional[str] = None
    pool_size: int = 1
    memory_mb: int = 256
    functions: List[ForgeFnSig] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()
    resolved_meta: Any = field(default=None, compare=False, hash=False, repr=False)
    # Bridge settings are excluded from the verification cache key.
    max_payload_kb: int = field(default=1024, compare=False)
    breaker_failures: int = field(default=5, compare=False)
    breaker_cooldown_ms: int = field(default=10000, compare=False)


@dataclass
class PrincipalDecl:
    name: str
    fields: List[Field] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class PolicyDecl:
    name: str
    entity: str
    field_name: Optional[str]
    expression: Expression
    action: Optional[str] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass
class RefinementDecl:
    name: str
    base_type: str
    base_args: List[str] = field(default_factory=list)
    predicate: Optional[Expression] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass
class DefDecl:
    name: str
    params: List[Param] = field(default_factory=list)
    return_type: str = "Int"
    body: Optional[Expression] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass
class CollapseDecl:
    spec_name: str
    target_name: str
    span: Optional[SourceSpan] = _span_field()


@dataclass
class OutcomeRoute:
    outcome: str
    contract: str
    args: Dict[str, Expression] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class WorkflowStep:
    name: str
    contract: str
    args: Dict[str, Expression] = field(default_factory=dict)
    compensate_contract: Optional[str] = None
    compensate_args: Dict[str, Expression] = field(default_factory=dict)
    outcome_routes: List[OutcomeRoute] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class RetryPolicyDecl:
    name: str
    retries: Optional[int] = None
    timeout_ms: Optional[int] = None
    span: Optional[SourceSpan] = _span_field()


@dataclass
class WorkflowCallStep:
    name: str
    function: str
    args: List[Tuple[str, Expression]]
    result: Optional[str] = None
    policy: Optional[str] = None
    retries: int = 0
    retries_explicit: bool = False
    timeout_ms: Optional[int] = None
    compensate_contract: Optional[str] = None
    compensate_args: Dict[str, Expression] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()
    resolved_sig: Optional[ForgeFnSig] = field(default=None, compare=False, repr=False)


@dataclass
class WorkflowIfStep:
    condition: Expression
    then_steps: List[Any] = field(default_factory=list)
    else_steps: List[Any] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class CronDecl:
    name: str
    schedule: str
    action_kind: str  # "invoke" | "workflow"
    target: str
    args: Dict[str, Expression] = field(default_factory=dict)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class WorkflowDecl:
    name: str
    params: List[Param] = field(default_factory=list)
    steps: List[Union[WorkflowStep, WorkflowCallStep, WorkflowIfStep]] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class QueryDecl:
    name: str
    params: List[Param] = field(default_factory=list)
    return_type: str = "Int"
    ensures: List["Expression"] = field(default_factory=list)
    body: List[Statement] = field(default_factory=list)
    guards: List[GuardCall] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class System:
    name: str
    refines: Optional[str] = None
    dof_spec: Optional[Union[int, str]] = None
    entities: List[Entity] = field(default_factory=list)
    records: List[RecordDecl] = field(default_factory=list)
    stores: List[Store] = field(default_factory=list)
    streams: List[Stream] = field(default_factory=list)
    contracts: List[Contract] = field(default_factory=list)
    abstract_contracts: List[AbstractContractDecl] = field(default_factory=list)
    views: List[View] = field(default_factory=list)
    surfaces: List[SurfaceDecl] = field(default_factory=list)
    stitches: List[StitchDecl] = field(default_factory=list)
    seams: List[SeamDecl] = field(default_factory=list)
    import_patches: List[ImportPatchDecl] = field(default_factory=list)
    adts: List[ADTDecl] = field(default_factory=list)
    forge_joints: List[ForgeJointDecl] = field(default_factory=list)
    fabric_decls: List[FabricDecl] = field(default_factory=list)
    principals: List[PrincipalDecl] = field(default_factory=list)
    policies: List[PolicyDecl] = field(default_factory=list)
    relations: List[RelationDecl] = field(default_factory=list)
    refinements: List[RefinementDecl] = field(default_factory=list)
    defs: List[DefDecl] = field(default_factory=list)
    workflows: List[WorkflowDecl] = field(default_factory=list)
    collapses: List[CollapseDecl] = field(default_factory=list)
    queries: List[QueryDecl] = field(default_factory=list)
    errors: List[ErrorDecl] = field(default_factory=list)
    guards: List[GuardDecl] = field(default_factory=list)
    caller_principal: Optional[str] = None
    retry_policies: List[RetryPolicyDecl] = field(default_factory=list)
    crons: List[CronDecl] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()
    screens: List[ScreenDecl] = field(default_factory=list)


@dataclass(frozen=True)
class MigrateForEach:
    entity: str
    binding: str
    body: List["MigrateStatement"] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class MigrateAssign:
    target: str
    field: str
    op: str
    value: Expression
    span: Optional[SourceSpan] = _span_field()


@dataclass(frozen=True)
class MigratePatch:
    expr: PatchExpr
    span: Optional[SourceSpan] = _span_field()


MigrateStatement = Union[MigrateForEach, MigrateAssign, MigratePatch]


@dataclass
class TransitionDecl:
    name: str
    from_system: str
    to_system: str
    body: List[MigrateStatement] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class Program:
    systems: List[System] = field(default_factory=list)
    transitions: List[TransitionDecl] = field(default_factory=list)
    fabrics: List[str] = field(default_factory=list)
    imports: List[str] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()

    def first_system(self) -> System:
        if not self.systems:
            raise ValueError("empty program")
        return self.systems[0]


@dataclass(frozen=True)
class ExprStatement:
    """Bare expression used as a statement (e.g. trailing value or call)."""

    expression: Expression
    span: Optional[SourceSpan] = _span_field()


@dataclass
class FnDecl:
    """Language Y clay function declaration (bootstrap / Y0 surface)."""

    name: str
    params: List[Param] = field(default_factory=list)
    return_type: Optional[str] = None
    body: List[Any] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()


@dataclass
class ClayProgram:
    """Top-level Language Y clay module: ADTs + functions (no LX loom)."""

    adts: List[ADTDecl] = field(default_factory=list)
    functions: List[FnDecl] = field(default_factory=list)
    span: Optional[SourceSpan] = _span_field()

    def entry_name(self) -> Optional[str]:
        if not self.functions:
            return None
        for fn in self.functions:
            if fn.name == "main":
                return "main"
        return self.functions[0].name
