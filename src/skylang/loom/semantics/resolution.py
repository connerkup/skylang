"""Namespaced symbol resolution for Language X programs."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

from skylang.forge.ast.z_nodes import ZFnDecl
from skylang.forge.parser import parse_z_source
from skylang.loom.ast.nodes import (
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ConstructStatement,
    Contract,
    EmitStatement,
    Entity,
    FieldExpr,
    ForgeJointDecl,
    ForStatement,
    IfStatement,
    IfExpr,
    LiteralExpr,
    NameExpr,
    PolicyDecl,
    PrincipalDecl,
    Program,
    QueryDecl,
    RecordDecl,
    RefinementDecl,
    ReturnStatement,
    SaveStatement,
    DeleteStatement,
    SourceSpan,
    Store,
    Stream,
    SurfaceDecl,
    System,
    View,
    StitchDecl,
    SeamDecl,
    InvokeStatement,
    SeamWhileStatement,
    TransitionDecl,
    UnaryExpr,
    WorkflowCallStep,
    WorkflowIfStep,
    MigrateForEach,
    MigrateAssign,
    MigratePatch,
)
from skylang.loom.semantics.capabilities import (
    store_capability,
    stream_capability,
)


@dataclass
class ResolvedStitch:
    system: str
    stitch: StitchDecl

    @property
    def id(self) -> str:
        return _qid(self.system, "stitch", self.stitch.name)


@dataclass
class ResolvedSeam:
    system: str
    seam: SeamDecl
    stitch_id: Optional[str] = None

    @property
    def id(self) -> str:
        return _qid(self.system, "seam", self.seam.name)


class ResolutionError(ValueError):
    """Duplicate or dangling symbol; non-adjudicable without a unique model."""

    def __init__(self, message: str, *, code: str = "LXR001", span: Optional[SourceSpan] = None):
        super().__init__(message)
        self.code = code
        self.span = span

    def as_dict(self) -> dict:
        payload = {"stage": "resolve", "code": self.code, "message": str(self)}
        if self.span is not None:
            payload["span"] = self.span.as_dict()
        return payload


def _qid(system: str, kind: str, name: str) -> str:
    return f"{system}/{kind}:{name}"


@dataclass
class ResolvedEntity:
    system: str
    entity: Entity

    @property
    def id(self) -> str:
        return _qid(self.system, "entity", self.entity.name)


@dataclass
class ResolvedRecord:
    system: str
    record: RecordDecl

    @property
    def id(self) -> str:
        return _qid(self.system, "record", self.record.name)


@dataclass
class ResolvedStore:
    system: str
    store: Store
    entity_ids: List[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return _qid(self.system, "store", self.store.name)


@dataclass
class ResolvedStream:
    system: str
    stream: Stream
    payload_id: Optional[str] = None

    @property
    def id(self) -> str:
        return _qid(self.system, "stream", self.stream.name)


@dataclass
class ResolvedContract:
    system: str
    contract: Contract

    @property
    def id(self) -> str:
        return _qid(self.system, "contract", self.contract.name)


@dataclass
class ResolvedView:
    system: str
    view: View
    contract_id: str

    @property
    def id(self) -> str:
        return _qid(self.system, "view", self.view.name)


@dataclass
class ResolvedSurface:
    system: str
    surface: SurfaceDecl

    @property
    def id(self) -> str:
        return _qid(self.system, "surface", self.surface.name)


@dataclass
class ResolvedForgeJoint:
    system: str
    joint: ForgeJointDecl
    source_path: Path

    @property
    def id(self) -> str:
        return _qid(self.system, "forge", self.joint.name)


@dataclass
class ResolvedPrincipal:
    system: str
    principal: PrincipalDecl

    @property
    def id(self) -> str:
        return _qid(self.system, "principal", self.principal.name)


@dataclass
class ResolvedPolicy:
    system: str
    policy: PolicyDecl

    @property
    def id(self) -> str:
        return _qid(self.system, "policy", self.policy.name)


@dataclass
class ResolvedQuery:
    system: str
    query: QueryDecl

    @property
    def id(self) -> str:
        return _qid(self.system, "query", self.query.name)


@dataclass
class ResolvedSystem:
    system: System
    entities: Dict[str, ResolvedEntity] = field(default_factory=dict)
    records: Dict[str, ResolvedRecord] = field(default_factory=dict)
    principals: Dict[str, ResolvedPrincipal] = field(default_factory=dict)
    refinements: Dict[str, RefinementDecl] = field(default_factory=dict)
    policies: Dict[str, ResolvedPolicy] = field(default_factory=dict)
    queries: Dict[str, ResolvedQuery] = field(default_factory=dict)
    adts: Dict[str, Any] = field(default_factory=dict)
    defs: Dict[str, Any] = field(default_factory=dict)
    stores: Dict[str, ResolvedStore] = field(default_factory=dict)
    streams: Dict[str, ResolvedStream] = field(default_factory=dict)
    contracts: Dict[str, ResolvedContract] = field(default_factory=dict)
    views: Dict[str, ResolvedView] = field(default_factory=dict)
    surfaces: Dict[str, ResolvedSurface] = field(default_factory=dict)
    stitches: Dict[str, ResolvedStitch] = field(default_factory=dict)
    seams: Dict[str, ResolvedSeam] = field(default_factory=dict)
    forge_joints: Dict[str, ResolvedForgeJoint] = field(default_factory=dict)
    fabrics: Dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.system.name


@dataclass
class ResolvedProgram:
    program: Program
    systems: Dict[str, ResolvedSystem] = field(default_factory=dict)
    by_id: Dict[str, object] = field(default_factory=dict)

    def system(self, name: str) -> ResolvedSystem:
        try:
            return self.systems[name]
        except KeyError as exc:
            raise ResolutionError(f"unknown system {name!r}") from exc

    def contract(self, system: str, name: str) -> ResolvedContract:
        try:
            return self.systems[system].contracts[name]
        except KeyError as exc:
            raise ResolutionError(
                f"unknown contract {system}/{name}"
            ) from exc


def _validate_old_expr(expr: Any, *, allow_old: bool, context: str, span: Optional[SourceSpan]) -> None:
    from skylang.loom.ast.nodes import BinaryExpr, CallExpr, FieldExpr, MatchExpr, UnaryExpr

    if expr is None:
        return
    if isinstance(expr, CallExpr):
        if expr.function == "old":
            if not allow_old:
                raise ResolutionError(f"old() is not allowed in {context}", code="LXR004", span=getattr(expr, "span", None) or span)
            if len(expr.args) != 1:
                raise ResolutionError(f"old() expects 1 argument in {context}", code="LXR004", span=getattr(expr, "span", None) or span)
            _validate_old_expr(expr.args[0], allow_old=False, context=f"nested old() in {context}", span=span)
            return
        for a in expr.args:
            _validate_old_expr(a, allow_old=allow_old, context=context, span=span)
    elif isinstance(expr, UnaryExpr):
        _validate_old_expr(expr.operand, allow_old=allow_old, context=context, span=span)
    elif isinstance(expr, FieldExpr):
        _validate_old_expr(expr.target, allow_old=allow_old, context=context, span=span)
    elif isinstance(expr, BinaryExpr):
        _validate_old_expr(expr.left, allow_old=allow_old, context=context, span=span)
        _validate_old_expr(expr.right, allow_old=allow_old, context=context, span=span)
    elif isinstance(expr, MatchExpr):
        _validate_old_expr(expr.expr, allow_old=allow_old, context=context, span=span)
        for arm in expr.arms:
            _validate_old_expr(arm.guard, allow_old=allow_old, context=context, span=span)
            _validate_old_expr(arm.body, allow_old=allow_old, context=context, span=span)


def _register(table: Dict[str, object], key: str, value: object, *, span: Optional[SourceSpan], kind: str) -> None:
    if key in table:
        raise ResolutionError(f"duplicate {kind} {key}", span=span)
    table[key] = value


_SCALAR_FIELD_TYPES = frozenset(
    {"UUID", "String", "Text", "Int", "Quantity", "Currency", "Bool", "Timestamp", "Enum"}
)
MAX_BOUNDED_LIST_LEN = 32
MAX_PAGE_LEN = 100


def _workflow_expr_type(expr, scope, resolved, expected=None):
    if isinstance(expr, NameExpr):
        return scope.get(expr.name)
    if isinstance(expr, LiteralExpr):
        if expected:
            name, _ = expected
            if expr.value is None and name.startswith("Optional<"):
                return expected
            if type(expr.value) is int and name == "Quantity" and expr.value >= 0:
                return expected
            if isinstance(expr.value, Decimal) and name == "Currency":
                return expected
        name = {bool: "Bool", int: "Int", str: "String"}.get(type(expr.value))
        return (name, []) if name else None
    if isinstance(expr, FieldExpr):
        target = _workflow_expr_type(expr.target, scope, resolved)
        if target and target[0] in resolved.records:
            record = resolved.records[target[0]].record
            return next(((f.type_name, f.type_args) for f in record.fields if f.name == expr.field), None)
        if target and target[0] in resolved.principals:
            principal = resolved.principals[target[0]].principal
            return next(((f.type_name, f.type_args) for f in principal.fields if f.name == expr.field), None)
        if target and target[0] in resolved.entities:
            entity = resolved.entities[target[0]].entity
            return next(((f.type_name, f.type_args) for f in entity.fields if f.name == expr.field), None)
        if target and target[0].startswith("Optional<"):
            if expr.field in {"isSome", "isNone"}:
                return ("Bool", [])
            if expr.field == "unwrap":
                return (target[0][9:-1], target[1])
        if target and target[0].startswith("List<") and expr.field == "length":
            return ("Int", [])
    if isinstance(expr, ArrayAccess):
        target = _workflow_expr_type(expr.array, scope, resolved)
        index = _workflow_expr_type(expr.index, scope, resolved)
        if target and target[0].startswith("List<") and index in [("Int", []), ("Quantity", [])]:
            return (target[1][0], target[1][2:])
    if isinstance(expr, IfExpr):
        condition = _workflow_expr_type(expr.condition, scope, resolved)
        left = _workflow_expr_type(expr.then_expr, scope, resolved, expected)
        right = _workflow_expr_type(expr.else_expr, scope, resolved, expected)
        if condition == ("Bool", []) and left == right:
            return left
    if isinstance(expr, UnaryExpr):
        operand = _workflow_expr_type(expr.operand, scope, resolved, expected)
        if expr.op == "!" and operand == ("Bool", []):
            return operand
        if expr.op == "-" and operand and operand[0] in {"Int", "Currency"}:
            return operand
    if isinstance(expr, BinaryExpr):
        arithmetic = expr.op in {"+", "-", "*", "/", "%"}
        left = _workflow_expr_type(expr.left, scope, resolved, expected if arithmetic else None)
        right = _workflow_expr_type(expr.right, scope, resolved, left)
        if left and left == right:
            if left[0] in {"Int", "Quantity", "Currency", "Timestamp"}:
                if arithmetic:
                    return left
                if expr.op in {"<", "<=", ">", ">="}:
                    return ("Bool", [])
            if expr.op in {"==", "!="} or (left[0] == "Bool" and expr.op in {"&&", "||", "==>"}):
                return ("Bool", [])
    if isinstance(expr, CallExpr) and not expr.args:
        if expr.function == "UUID.generate":
            return ("UUID", [])
        if expr.function == "Clock.now":
            return ("Timestamp", [])
    return None


def _fk_as_uuid(type_name: str) -> str:
    if type_name.startswith("Ref<") and type_name.endswith(">"):
        return "UUID"
    if type_name.startswith("Optional<Ref<") and type_name.endswith(">>"):
        return "Optional<UUID>"
    return type_name


def _check_workflow_arg_types(args, params, scope, resolved, *, context, code, span):
    for param in params:
        expr = args[param.name]
        expected = (param.type_name, param.type_args)
        actual = _workflow_expr_type(expr, scope, resolved, expected)
        compatible = actual == expected or (
            actual is not None
            and not expected[1]
            and _fk_as_uuid(actual[0]) == expected[0]
        )
        if not compatible:
            hint = "; hint: pass a value matching the fabric parameter type" if code == "LXF001" else ""
            raise ResolutionError(
                f"{context} argument {param.name!r} expects {expected}, got "
                f"{actual if actual is not None else 'an unresolved or ill-typed expression'}{hint}",
                code=code,
                span=expr.span or span,
            )


def _validate_type_ref(
    type_name: str,
    type_args: List[str],
    resolved: ResolvedSystem,
    *,
    span: Optional[SourceSpan],
    allow_collection: bool = True,
    strict_scalar: bool = False,
    allow_principal: bool = False,
    allow_entity_list: bool = False,
) -> None:
    if type_name.startswith("Ref<") and type_name.endswith(">"):
        target = type_name[4:-1]
        if target not in resolved.entities:
            raise ResolutionError(
                f"ref<{target}> references unknown entity {target}",
                code="LXR001",
                span=span,
            )
        return
    if type_name.startswith("Optional<") and type_name.endswith(">"):
        if not allow_collection:
            raise ResolutionError(
                f"nested optional/collection type {type_name!r} is not allowed here",
                code="LXR004",
                span=span,
            )
        inner = type_name[len("Optional<") : -1]
        if inner.startswith("Ref<") and inner.endswith(">"):
            target = inner[4:-1]
            if target not in resolved.entities:
                raise ResolutionError(
                    f"Optional<ref<{target}>> references unknown entity {target}",
                    code="LXR001",
                    span=span,
                )
            return
        if inner not in _SCALAR_FIELD_TYPES and inner not in resolved.refinements:
            raise ResolutionError(
                f"Optional<{inner}> requires a scalar or ref inner type",
                code="LXR004",
                span=span,
            )
        return
    if type_name.startswith("List<") and type_name.endswith(">"):
        if not allow_collection:
            raise ResolutionError(
                f"nested list type {type_name!r} is not allowed here",
                code="LXR004",
                span=span,
            )
        if len(type_args) < 2:
            raise ResolutionError(
                f"malformed List type {type_name!r}",
                code="LXR004",
                span=span,
            )
        elem_name, bound_str = type_args[0], type_args[1]
        valid_elem = (
            elem_name in _SCALAR_FIELD_TYPES
            or elem_name in resolved.records
            or elem_name in resolved.refinements
            or (allow_entity_list and elem_name in resolved.entities)
        )
        if not valid_elem:
            raise ResolutionError(
                f"List element type {elem_name!r} must be a scalar or declared record",
                code="LXR004",
                span=span,
            )
        try:
            bound = int(bound_str)
        except ValueError as exc:
            raise ResolutionError(
                f"List bound {bound_str!r} must be an integer literal",
                code="LXR004",
                span=span,
            ) from exc
        if bound < 1 or bound > MAX_BOUNDED_LIST_LEN:
            raise ResolutionError(
                f"List bound {bound} must be between 1 and {MAX_BOUNDED_LIST_LEN}",
                code="LXR004",
                span=span,
            )
        return
    if type_name.startswith("Map<") and type_name.endswith(">"):
        if not allow_collection:
            raise ResolutionError(
                f"nested map type {type_name!r} is not allowed here",
                code="LXR004",
                span=span,
            )
        if len(type_args) < 3:
            raise ResolutionError(
                f"malformed Map type {type_name!r}",
                code="LXR004",
                span=span,
            )
        k_t, v_t, bound_str = type_args[0], type_args[1], type_args[2]
        if k_t not in {"String", "Text", "UUID", "Email", "Int"}:
            raise ResolutionError(
                f"Map key type {k_t!r} must be String, UUID, Email, or Int",
                code="LXR004",
                span=span,
            )
        if v_t not in _SCALAR_FIELD_TYPES and v_t not in resolved.records and v_t not in resolved.refinements:
            raise ResolutionError(
                f"Map value type {v_t!r} must be a scalar or record type",
                code="LXR004",
                span=span,
            )
        try:
            bound = int(bound_str)
        except ValueError as exc:
            raise ResolutionError(f"Map bound {bound_str!r} must be an integer", code="LXR004", span=span) from exc
        if bound < 1 or bound > MAX_BOUNDED_LIST_LEN:
            raise ResolutionError(
                f"Map bound {bound} must be between 1 and {MAX_BOUNDED_LIST_LEN}",
                code="LXR004",
                span=span,
            )
        return
    if type_name in getattr(resolved, "adts", {}):
        return
    if allow_principal and type_name in resolved.principals:
        return
    if strict_scalar and type_name not in _SCALAR_FIELD_TYPES and type_name not in resolved.refinements:
        raise ResolutionError(
            f"record field type {type_name!r} must be a scalar type",
            code="LXR004",
            span=span,
        )


def _effect_fabric_functions(*systems: System) -> set[str]:
    return {
        f"{fabric.name}.{sig.name}"
        for system in systems
        for fabric in system.fabric_decls
        for sig in fabric.functions
        if sig.is_effect
    }


def _reject_effect_calls(node: Any, effects: set[str], context: str) -> None:
    if isinstance(node, CallExpr) and node.function in effects:
        name = node.function
        raise ResolutionError(
            f"effect fabric call is forbidden here; hint: effect fabric function {name} "
            f"cannot run inside {context}; call it from a workflow step: 's: call {name}(...) -> r'",
            code="LXF003",
            span=node.span,
        )
    # Walk the AST fields, including expression dictionaries such as constructor arguments.
    if isinstance(node, dict):
        children = node.values()
    elif isinstance(node, (list, tuple)):
        children = node
    elif is_dataclass(node):
        children = (getattr(node, f.name) for f in fields(node) if f.compare)
    else:
        return
    for child in children:
        _reject_effect_calls(child, effects, context)


def _validate_effect_functions(system: System) -> None:
    for joint in system.forge_joints:
        for sig in joint.functions:
            if sig.is_effect:
                raise ResolutionError(
                    "effect functions are only allowed in fabric declarations"
                    "; hint: remove effect from the Forge signature or move the function into a fabric",
                    code="LXF001",
                    span=sig.span or joint.span,
                )

    effects = _effect_fabric_functions(system)
    if not effects:
        return
    for contract in system.contracts:
        context = f"contract {contract.name}"
        if "Atomic" in contract.guarantees:
            context += " (Atomic transaction)"
        _reject_effect_calls(contract, effects, context)

    for kind, declarations in (
        ("abstract contract", system.abstract_contracts),
        ("query", system.queries),
        ("def", system.defs),
        ("entity", system.entities),
        ("policy", system.policies),
        ("relation", system.relations),
        ("refinement", system.refinements),
        ("forge", system.forge_joints),
        ("fabric", system.fabric_decls),
        ("workflow", system.workflows),
    ):
        for decl in declarations:
            _reject_effect_calls(decl, effects, f"{kind} {decl.name}")


def resolve_system(system: System, *, source_dir: Optional[Path] = None) -> ResolvedSystem:
    resolved = ResolvedSystem(system=system)
    local: Dict[str, object] = {}

    _validate_effect_functions(system)

    if getattr(system, "dof_spec", None) == 0:
        raise ResolutionError(
            f"system {system.name} declares dof: 0 (overspecified / empty world set)",
            code="LXD002",
            span=system.span,
        )

    for adt in getattr(system, "adts", []):
        _register(resolved.adts, adt.name, adt, span=adt.span, kind="adt")

    def_map = {d.name: d for d in getattr(system, "defs", [])}
    for df in getattr(system, "defs", []):
        _register(resolved.defs, df.name, df, span=df.span, kind="def")
    # Detect direct/mutual recursion in `def` helpers (`LXR005`)
    def _call_names(e: Any) -> set[str]:
        from skylang.loom.ast.nodes import BinaryExpr as BE, CallExpr as CE, FieldExpr as FE, MatchExpr as ME, UnaryExpr as UE
        if isinstance(e, CE):
            out = {e.function} if e.function in def_map else set()
            for a in e.args:
                out |= _call_names(a)
            return out
        if isinstance(e, UE):
            return _call_names(e.operand)
        if isinstance(e, FE):
            return _call_names(e.target)
        if isinstance(e, BE):
            return _call_names(e.left) | _call_names(e.right)
        if isinstance(e, ME):
            out = _call_names(e.expr)
            for arm in e.arms:
                out |= _call_names(arm.body)
            return out
        return set()

    for df in getattr(system, "defs", []):
        visiting: set[str] = set()
        def _dfs_def(cur: str) -> None:
            if cur in visiting:
                raise ResolutionError(
                    f"recursive pure helper def {cur!r} is not allowed in Loom",
                    code="LXR005",
                    span=df.span,
                )
            visiting.add(cur)
            body = def_map[cur].body
            if body is not None:
                for nxt in _call_names(body):
                    _dfs_def(nxt)
            visiting.remove(cur)
        _dfs_def(df.name)

    for ref in getattr(system, "refinements", []):
        if (
            ref.name in {e.name for e in system.entities}
            or ref.name in {r.name for r in system.records}
            or ref.name in {p.name for p in getattr(system, "principals", [])}
        ):
            raise ResolutionError(
                f"refinement {ref.name} collides with existing entity, record, or principal",
                code="LXR001",
                span=ref.span,
            )
        if ref.base_type not in _SCALAR_FIELD_TYPES:
            raise ResolutionError(
                f"refinement {ref.name} base type {ref.base_type!r} must be a scalar type",
                code="LXR004",
                span=ref.span,
            )
        _register(resolved.refinements, ref.name, ref, span=ref.span, kind="refinement")

    # Pass 1: register all entity names so forward ref<Target> references resolve
    # in both entities and records.
    for entity in system.entities:
        item = ResolvedEntity(system.name, entity)
        _register(resolved.entities, entity.name, item, span=entity.span, kind="entity")
        _register(local, item.id, item, span=entity.span, kind="entity")

    for record in system.records:
        if record.name in {e.name for e in system.entities}:
            raise ResolutionError(
                f"record {record.name} collides with entity {record.name}",
                span=record.span,
            )
        item = ResolvedRecord(system.name, record)
        _register(resolved.records, record.name, item, span=record.span, kind="record")
        _register(local, item.id, item, span=record.span, kind="record")

    for record in system.records:
        for fld in record.fields:
            _validate_type_ref(
                fld.type_name,
                fld.type_args,
                resolved,
                span=fld.span or record.span,
                allow_collection=False,
                strict_scalar=True,
            )

    for principal in getattr(system, "principals", []):
        if principal.name in {e.name for e in system.entities} or principal.name in resolved.records:
            raise ResolutionError(
                f"principal {principal.name} collides with entity or record",
                span=principal.span,
            )
        p_item = ResolvedPrincipal(system.name, principal)
        _register(resolved.principals, principal.name, p_item, span=principal.span, kind="principal")
        _register(local, p_item.id, p_item, span=principal.span, kind="principal")
        for fld in principal.fields:
            _validate_type_ref(
                fld.type_name,
                fld.type_args,
                resolved,
                span=fld.span or principal.span,
                allow_collection=False,
                strict_scalar=True,
            )

    # Pass 2: validate entity fields and unique constraints.
    for entity in system.entities:
        field_names = {f.name for f in entity.fields}
        for inv in entity.invariants:
            _validate_old_expr(
                inv.expression,
                allow_old=(getattr(inv, "scope", None) == "update"),
                context=f"invariant {entity.name}.{inv.name}",
                span=inv.span or entity.span,
            )
        for fld in entity.fields:
            _validate_type_ref(
                fld.type_name,
                fld.type_args,
                resolved,
                span=fld.span or entity.span,
                allow_collection=True,
            )
        for uq in getattr(entity, "uniques", []):
            for ufield in uq.fields:
                if ufield not in field_names:
                    raise ResolutionError(
                        f"unique constraint on {entity.name} references unknown field {ufield!r}",
                        code="LXR002",
                        span=uq.span or entity.span,
                    )
        for idx_c in getattr(entity, "indexes", []):
            for ifield in idx_c.fields:
                if ifield not in field_names:
                    raise ResolutionError(
                        f"index on {entity.name} references unknown field {ifield!r}",
                        code="LXR002",
                        span=idx_c.span or entity.span,
                    )
        seen_trans_fields: set[str] = set()
        for tdecl in getattr(entity, "transitions", []):
            if tdecl.field_name not in field_names:
                raise ResolutionError(
                    f"transitions on {entity.name} references unknown field {tdecl.field_name!r}",
                    code="LXR002",
                    span=tdecl.span or entity.span,
                )
            if tdecl.field_name in seen_trans_fields:
                raise ResolutionError(
                    f"duplicate transitions declaration for {entity.name}.{tdecl.field_name}",
                    code="LXR001",
                    span=tdecl.span or entity.span,
                )
            seen_trans_fields.add(tdecl.field_name)
            tfield = next(f for f in entity.fields if f.name == tdecl.field_name)
            if tfield.type_name != "Enum":
                raise ResolutionError(
                    f"transitions field {entity.name}.{tdecl.field_name} must be an Enum, got {tfield.type_name}",
                    code="LXR004",
                    span=tdecl.span or entity.span,
                )
            allowed_states = set(tfield.type_args)
            for rule in tdecl.rules:
                if rule.from_state not in allowed_states:
                    raise ResolutionError(
                        f"transitions on {entity.name}.{tdecl.field_name} references unknown state {rule.from_state!r}",
                        code="LXR002",
                        span=rule.span or tdecl.span,
                    )
                for to_state in rule.to_states:
                    if to_state not in allowed_states:
                        raise ResolutionError(
                            f"transitions on {entity.name}.{tdecl.field_name} references unknown state {to_state!r}",
                            code="LXR002",
                            span=rule.span or tdecl.span,
                        )

    from skylang.loom.ir.transition import _unwrap_optional

    seen_relations: set[str] = set()
    for rel in getattr(system, "relations", []):
        if rel.name in seen_relations:
            raise ResolutionError(
                f"duplicate relation {rel.name!r} in system {system.name}",
                code="LXR001",
                span=rel.span,
            )
        seen_relations.add(rel.name)
        if rel.entity not in resolved.entities:
            raise ResolutionError(
                f"relation {rel.name} targets unknown entity {rel.entity}",
                code="LXR002",
                span=rel.span,
            )
        src_entity = resolved.entities[rel.entity].entity
        src_fields = {f.name: f for f in src_entity.fields}
        for rb in rel.bindings:
            if rb.fk_field not in src_fields:
                raise ResolutionError(
                    f"relation {rel.name} references unknown field {rel.entity}.{rb.fk_field}",
                    code="LXR002",
                    span=rb.span or rel.span,
                )
            if rb.target_entity not in resolved.entities:
                raise ResolutionError(
                    f"relation {rel.name} references unknown target entity {rb.target_entity}",
                    code="LXR002",
                    span=rb.span or rel.span,
                )
            fk_type = _unwrap_optional(src_fields[rb.fk_field].type_name) or src_fields[rb.fk_field].type_name
            expected_ref = f"Ref<{rb.target_entity}>"
            if fk_type != expected_ref:
                raise ResolutionError(
                    f"relation {rel.name} binding {rb.fk_field} -> {rb.target_entity} requires {expected_ref} (or Optional<{expected_ref}>), got {src_fields[rb.fk_field].type_name}",
                    code="LXR004",
                    span=rb.span or rel.span,
                )

        if rel.expression is not None:
            _validate_old_expr(
                rel.expression,
                allow_old=(getattr(rel, "scope", None) in ("create", "update")),
                context=f"relation {rel.name}",
                span=rel.span,
            )

    for policy in getattr(system, "policies", []):
        if getattr(policy, "action", None) in ("create", "read", "delete") and policy.field_name is not None:
            raise ResolutionError(
                f"policy {policy.name} with action {policy.action!r} cannot target a specific field {policy.entity}.{policy.field_name}",
                code="LXR004",
                span=policy.span,
            )
        _validate_old_expr(
            policy.expression,
            allow_old=(getattr(policy, "action", None) == "update"),
            context=f"policy {policy.name}",
            span=policy.span,
        )
        if policy.entity not in resolved.entities:
            raise ResolutionError(
                f"policy {policy.name} targets unknown entity {policy.entity}",
                span=policy.span,
            )
        if policy.field_name is not None:
            ent = resolved.entities[policy.entity].entity
            if not any(f.name == policy.field_name for f in ent.fields):
                raise ResolutionError(
                    f"policy {policy.name} targets unknown field {policy.entity}.{policy.field_name}",
                    span=policy.span,
                )
        pol_item = ResolvedPolicy(system.name, policy)
        _register(resolved.policies, policy.name, pol_item, span=policy.span, kind="policy")
        _register(local, pol_item.id, pol_item, span=policy.span, kind="policy")

    for store in system.stores:
        cap = store_capability(store.kind)
        if cap is None:
            raise ResolutionError(
                f"unknown store kind {store.kind!r}",
                code="LXR002",
                span=store.span,
            )
        # P0: unsupported store kinds are banned entirely (not merely ungated
        # for Atomic). Decorative Document/KV/Graph decls must not compile.
        if cap.status != "supported":
            raise ResolutionError(
                f"store kind {store.kind!r} is not admitted; only Relational "
                f"stores are supported",
                code="LXR003",
                span=store.span,
            )
        entity_ids = []
        for entity_name in store.entities:
            if entity_name not in resolved.entities:
                raise ResolutionError(
                    f"store {store.name} references unknown entity {entity_name}",
                    span=store.span,
                )
            entity_ids.append(resolved.entities[entity_name].id)
        item = ResolvedStore(system.name, store, entity_ids=entity_ids)
        _register(resolved.stores, store.name, item, span=store.span, kind="store")
        _register(local, item.id, item, span=store.span, kind="store")

    for stream in system.streams:
        cap = stream_capability(stream.kind)
        if cap is None:
            raise ResolutionError(
                f"unknown stream kind {stream.kind!r}",
                code="LXR002",
                span=stream.span,
            )
        payload_id = None
        if stream.payload:
            if stream.payload not in resolved.entities:
                raise ResolutionError(
                    f"stream {stream.name} references unknown payload {stream.payload}",
                    span=stream.span,
                )
            payload_id = resolved.entities[stream.payload].id
        item = ResolvedStream(system.name, stream, payload_id=payload_id)
        _register(resolved.streams, stream.name, item, span=stream.span, kind="stream")
        _register(local, item.id, item, span=stream.span, kind="stream")

    for surface in system.surfaces:
        item = ResolvedSurface(system.name, surface)
        _register(resolved.surfaces, surface.name, item, span=surface.span, kind="surface")
        _register(local, item.id, item, span=surface.span, kind="surface")

    for contract in system.contracts:
        seen_params: set[str] = set()
        for param in contract.params:
            _validate_type_ref(
                param.type_name,
                param.type_args,
                resolved,
                span=param.span or contract.span,
                allow_collection=True,
                allow_principal=True,
            )
            if param.name in seen_params:
                raise ResolutionError(
                    f"duplicate parameter {param.name} in contract {contract.name}",
                    span=param.span or contract.span,
                )
            seen_params.add(param.name)
        if contract.idempotency and contract.idempotency not in seen_params:
            raise ResolutionError(
                f"idempotency key {contract.idempotency!r} is not a parameter of "
                f"{contract.name}",
                span=contract.span,
            )
        if getattr(contract, "dof_spec", None) == 0:
            raise ResolutionError(
                f"contract {contract.name} declares dof: 0 (overspecified / empty world set)",
                code="LXD002",
                span=contract.span,
            )
        for ens in getattr(contract, "ensures", []):
            _validate_old_expr(
                ens,
                allow_old=True,
                context=f"ensures clause on contract {contract.name}",
                span=contract.span,
            )
        item = ResolvedContract(system.name, contract)
        _register(resolved.contracts, contract.name, item, span=contract.span, kind="contract")
        _register(local, item.id, item, span=contract.span, kind="contract")

    seen_abstract: set[str] = set()
    for abs_c in getattr(system, "abstract_contracts", []):
        if getattr(abs_c, "dof_spec", None) == 0:
            raise ResolutionError(
                f"abstract contract {abs_c.name} declares dof: 0 (overspecified / empty world set)",
                code="LXD002",
                span=abs_c.span,
            )
        if abs_c.name in seen_abstract or abs_c.name in resolved.contracts:
            raise ResolutionError(
                f"duplicate contract or abstract contract name {abs_c.name!r}",
                code="LXR001",
                span=abs_c.span,
            )
        seen_abstract.add(abs_c.name)
        seen_abs_params: set[str] = set()
        for param in abs_c.params:
            _validate_type_ref(
                param.type_name,
                param.type_args,
                resolved,
                span=param.span or abs_c.span,
                allow_collection=True,
                allow_principal=True,
            )
            if param.name in seen_abs_params:
                raise ResolutionError(
                    f"duplicate parameter {param.name} in abstract contract {abs_c.name}",
                    span=param.span or abs_c.span,
                )
            seen_abs_params.add(param.name)

    def _check_query_stmts(stmts: list) -> bool:
        has_return = False
        for s in stmts:
            if isinstance(
                s,
                (
                    AssignmentStatement,
                    ConstructStatement,
                    SaveStatement,
                    DeleteStatement,
                    EmitStatement,
                ),
            ):
                raise ResolutionError(
                    f"query cannot perform mutation statement {type(s).__name__}",
                    code="LXR005",
                    span=getattr(s, "span", None),
                )
            if isinstance(s, ReturnStatement):
                has_return = True
            elif isinstance(s, IfStatement):
                r1 = _check_query_stmts(s.then_body)
                r2 = _check_query_stmts(s.else_body)
                has_return = has_return or r1 or r2
            elif isinstance(s, ForStatement):
                r_loop = _check_query_stmts(s.body)
                has_return = has_return or r_loop
        return has_return

    for query in getattr(system, "queries", []):
        is_page = query.return_type.startswith("Page<")
        seen_q_params: set[str] = set()
        for param in query.params:
            if is_page and param.name in {"cursor", "limit"}:
                raise ResolutionError(
                    f"Page query {query.name} reserves {param.name!r} for pagination input",
                    code="LXR005",
                    span=param.span or query.span,
                )
            _validate_type_ref(
                param.type_name,
                param.type_args,
                resolved,
                span=param.span or query.span,
                allow_collection=True,
                allow_principal=True,
            )
            if param.name in seen_q_params:
                raise ResolutionError(
                    f"duplicate parameter {param.name} in query {query.name}",
                    span=param.span or query.span,
                )
            seen_q_params.add(param.name)
        ret_args: List[str] = []
        if is_page:
            entity, bound = query.return_type[5:-1].split(",", 1)
            if entity not in resolved.entities or not bound.isdecimal() or not 1 <= int(bound) <= MAX_PAGE_LEN:
                raise ResolutionError(
                    f"Page<E, N> requires a declared entity and an integer bound in 1..{MAX_PAGE_LEN}",
                    code="LXR004",
                    span=query.span,
                )
        elif query.return_type.startswith("List<") and query.return_type.endswith(">"):
            inner = query.return_type[5:-1]
            if "," in inner:
                e_part, b_part = inner.split(",", 1)
                ret_args = [e_part.strip(), b_part.strip()]
        if not is_page:
            _validate_type_ref(
                query.return_type,
                ret_args,
                resolved,
                span=query.span,
                allow_collection=True,
                allow_entity_list=True,
            )
        if not _check_query_stmts(query.body):
            raise ResolutionError(
                f"query {query.name} must contain a return statement",
                code="LXR005",
                span=query.span,
            )
        q_item = ResolvedQuery(system.name, query)
        _register(resolved.queries, query.name, q_item, span=query.span, kind="query")
        _register(local, q_item.id, q_item, span=query.span, kind="query")

    for view in system.views:
        if view.binds not in resolved.contracts:
            raise ResolutionError(
                f"view {view.name} binds unknown contract {view.binds}",
                span=view.span,
            )
        if view.style:
            surface_name = view.style.split(".", 1)[0]
            if surface_name not in resolved.surfaces:
                raise ResolutionError(
                    f"view {view.name} style references unknown surface {surface_name}",
                    span=view.span,
                )
        item = ResolvedView(
            system.name,
            view,
            contract_id=resolved.contracts[view.binds].id,
        )
        bound_c = resolved.contracts[view.binds].contract
        declared_outcomes = list(getattr(bound_c, "outcomes", []))
        view_outcomes = list(getattr(view, "outcomes", []))
        seen_vo: set[str] = set()
        for vo in view_outcomes:
            if vo.name in seen_vo:
                raise ResolutionError(
                    f"view {view.name} duplicates onOutcome({vo.name})",
                    code="LXD003",
                    span=vo.span or view.span,
                )
            seen_vo.add(vo.name)
            if declared_outcomes and vo.name not in declared_outcomes:
                raise ResolutionError(
                    f"view {view.name} handles undeclared outcome {vo.name!r} for contract {bound_c.name}",
                    code="LXD003",
                    span=vo.span or view.span,
                )
        if len(declared_outcomes) >= 2:
            missing_vo = [o for o in declared_outcomes if o not in seen_vo]
            if missing_vo:
                raise ResolutionError(
                    f"view {view.name} binding {len(declared_outcomes)}-outcome contract {bound_c.name} is missing onOutcome handler(s): {', '.join(missing_vo)}",
                    code="LXD003",
                    span=view.span,
                )
        _register(resolved.views, view.name, item, span=view.span, kind="view")
        _register(local, item.id, item, span=view.span, kind="view")

    for stitch in system.stitches:
        item = ResolvedStitch(system.name, stitch)
        _register(resolved.stitches, stitch.name, item, span=stitch.span, kind="stitch")
        _register(local, item.id, item, span=stitch.span, kind="stitch")

    for seam in system.seams:
        stitch_id = None
        if seam.binds:
            if seam.binds not in resolved.stitches:
                raise ResolutionError(
                    f"seam {seam.name} binds unknown stitch {seam.binds}",
                    span=seam.span,
                )
            stitch_id = resolved.stitches[seam.binds].id

        seen_params = set()
        for param in seam.params:
            _validate_type_ref(
                param.type_name,
                param.type_args,
                resolved,
                span=param.span or seam.span,
                allow_collection=True,
            )
            if param.name in seen_params:
                raise ResolutionError(
                    f"duplicate parameter {param.name} in seam {seam.name}",
                    span=param.span or seam.span,
                )
            seen_params.add(param.name)

        if seam.idempotency and seam.idempotency not in seen_params:
            raise ResolutionError(
                f"idempotency key {seam.idempotency!r} is not a parameter of seam {seam.name}",
                span=seam.span,
            )

        # Validate invoke parameters, stitch match exhaustiveness (LXS001), and fabric calls
        from skylang.loom.ast.nodes import (
            BinaryExpr,
            FieldExpr,
            NameExpr,
            SeamIfStatement,
            SeamMatchStatement,
            UnaryExpr,
        )

        bound_stitch = resolved.stitches[seam.binds].stitch if seam.binds else None
        if getattr(seam, "on_stitch_body", []) and bound_stitch is None:
            raise ResolutionError(
                f"seam {seam.name} defines 'on stitch' without 'binds <Stitch>'",
                code="LXS001",
                span=seam.span,
            )

        known_callables = {
            f"{fd.name}.{fn.name}": len(fn.params)
            for fd in getattr(system, "fabric_decls", [])
            for fn in fd.functions
        }
        for fj in getattr(system, "forge_joints", []):
            for fn in fj.functions:
                known_callables.setdefault(f"{fj.name}.{fn.name}", len(fn.params))

        def _check_seam_expr(expr: Any, span_hint: Any) -> None:
            if isinstance(expr, CallExpr):
                if "." in expr.function and expr.function not in {"UUID.generate", "Clock.now"}:
                    if expr.function not in known_callables:
                        raise ResolutionError(
                            f"seam {seam.name} calls unknown fabric function {expr.function!r}"
                            "; hint: declare the function in a fabric or correct the qualified name",
                            code="LXF001",
                            span=getattr(expr, "span", None) or span_hint,
                        )
                    exp_arity = known_callables[expr.function]
                    if len(expr.args) != exp_arity:
                        raise ResolutionError(
                            f"seam {seam.name} call to {expr.function!r} expects {exp_arity} args, got {len(expr.args)}"
                            "; hint: pass one argument for each parameter in the declaration",
                            code="LXF001",
                            span=getattr(expr, "span", None) or span_hint,
                        )
                for a in expr.args:
                    _check_seam_expr(a, span_hint)
            elif isinstance(expr, UnaryExpr):
                _check_seam_expr(expr.operand, span_hint)
            elif isinstance(expr, FieldExpr):
                _check_seam_expr(expr.target, span_hint)
            elif isinstance(expr, BinaryExpr):
                _check_seam_expr(expr.left, span_hint)
                _check_seam_expr(expr.right, span_hint)

        def check_statement(s: Any) -> None:
            if isinstance(s, InvokeStatement):
                if s.contract not in resolved.contracts:
                    raise ResolutionError(
                        f"seam {seam.name} invokes unknown contract {s.contract}",
                        span=s.span,
                    )
                target_contract = resolved.contracts[s.contract].contract
                param_names = {p.name for p in target_contract.params}
                arg_names = set(s.args.keys())
                extra = arg_names - param_names
                if extra:
                    raise ResolutionError(
                        f"invoke of contract {s.contract} supplies undeclared arguments: {sorted(extra)}",
                        span=s.span,
                    )
                missing = param_names - arg_names
                if missing:
                    raise ResolutionError(
                        f"invoke of contract {s.contract} is missing required arguments: {sorted(missing)}",
                        span=s.span,
                    )
                for v in s.args.values():
                    _check_seam_expr(v, s.span or seam.span)
            elif isinstance(s, SeamWhileStatement):
                _check_seam_expr(s.condition, s.span or seam.span)
                for child in s.body:
                    check_statement(child)
            elif isinstance(s, SeamIfStatement):
                _check_seam_expr(s.condition, s.span or seam.span)
                for child in s.then_body:
                    check_statement(child)
                for child in s.else_body:
                    check_statement(child)
            elif isinstance(s, SeamMatchStatement):
                _check_seam_expr(s.subject, s.span or seam.span)
                if bound_stitch is not None and isinstance(s.subject, NameExpr) and s.subject.name == getattr(seam, "stitch_param", None):
                    stitch_items = {it.name: it for it in bound_stitch.items}
                    covered: set[str] = set()
                    has_wildcard = False
                    for arm in s.arms:
                        if arm.pattern_kind == "wildcard":
                            has_wildcard = True
                        else:
                            vname = arm.name or ""
                            if vname not in stitch_items:
                                raise ResolutionError(
                                    f"seam {seam.name} match arm references unknown variant {vname!r} of stitch {bound_stitch.name}",
                                    code="LXS001",
                                    span=arm.span or s.span,
                                )
                            if vname in covered:
                                raise ResolutionError(
                                    f"seam {seam.name} match arm duplicates variant {vname!r}",
                                    code="LXS001",
                                    span=arm.span or s.span,
                                )
                            exp_len = len(stitch_items[vname].params)
                            if len(arm.bindings) != exp_len:
                                raise ResolutionError(
                                    f"seam {seam.name} match arm {vname} expects {exp_len} bindings, got {len(arm.bindings)}",
                                    code="LXS001",
                                    span=arm.span or s.span,
                                )
                            covered.add(vname)
                    if not has_wildcard:
                        missing_variants = [it.name for it in bound_stitch.items if it.name not in covered]
                        if missing_variants:
                            raise ResolutionError(
                                f"non-exhaustive stitch match in seam {seam.name} over {bound_stitch.name}; missing: {', '.join(missing_variants)}",
                                code="LXS001",
                                span=s.span or seam.span,
                            )
                for arm in s.arms:
                    for child in arm.body:
                        check_statement(child)
            elif hasattr(s, "value"):
                _check_seam_expr(s.value, getattr(s, "span", None) or seam.span)
            elif hasattr(s, "condition"):
                _check_seam_expr(s.condition, getattr(s, "span", None) or seam.span)

        for stmt in seam.body:
            check_statement(stmt)
        for stmt in getattr(seam, "on_stitch_body", []):
            check_statement(stmt)

        item = ResolvedSeam(system.name, seam, stitch_id=stitch_id)
        _register(resolved.seams, seam.name, item, span=seam.span, kind="seam")
        _register(local, item.id, item, span=seam.span, kind="seam")

    base_dir = Path(source_dir or ".")
    for joint in system.forge_joints:
        z_path = Path(joint.path)
        if not z_path.is_absolute():
            z_path = (base_dir / z_path).resolve()
        if not z_path.is_file():
            raise ResolutionError(
                f"forge joint {joint.name} missing .z module at {joint.path}",
                code="LXR001",
                span=joint.span,
            )
        try:
            z_mod = parse_z_source(z_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ResolutionError(
                f"forge joint {joint.name} failed parsing {joint.path}: {exc}",
                code="LXR001",
                span=joint.span,
            ) from exc
        _validate_forge_joint_sigs(joint, z_mod, resolved)
        joint.resolved_z_module = z_mod
        j_item = ResolvedForgeJoint(system.name, joint, z_path)
        _register(resolved.forge_joints, joint.name, j_item, span=joint.span, kind="forge")
        _register(local, j_item.id, j_item, span=joint.span, kind="forge")

    from skylang.fabrics import FabricValidationError, get_adapter, list_adapters

    for fd in getattr(system, "fabric_decls", []):
        if fd.name in resolved.forge_joints or fd.name in resolved.fabrics:
            raise ResolutionError(
                f"duplicate fabric name {fd.name!r}",
                code="LXR001",
                span=fd.span,
            )
        if fd.lang == "forge":
            from skylang.loom.ast.nodes import ForgeJointDecl

            f_path = Path(fd.path)
            if not f_path.is_absolute():
                f_path = (base_dir / f_path).resolve()
            if not f_path.is_file():
                raise ResolutionError(
                    f"forge fabric {fd.name} missing .z module at {fd.path}"
                    "; hint: set the source path relative to the Loom file or create the module",
                    code="LXF001",
                    span=fd.span,
                )
            try:
                z_mod = parse_z_source(f_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ResolutionError(
                    f"forge fabric {fd.name} failed parsing {fd.path}: {exc}"
                    "; hint: fix the Forge syntax at the reported location",
                    code="LXF001",
                    span=fd.span,
                ) from exc
            synth_joint = ForgeJointDecl(
                name=fd.name,
                path=str(f_path),
                functions=list(fd.functions),
                span=fd.span,
                resolved_z_module=z_mod,
            )
            _validate_forge_joint_sigs(synth_joint, z_mod, resolved)
            if not any(j.name == fd.name for j in system.forge_joints):
                system.forge_joints.append(synth_joint)
            j_item = ResolvedForgeJoint(system.name, synth_joint, f_path)
            _register(resolved.forge_joints, fd.name, j_item, span=fd.span, kind="forge")
            _register(resolved.fabrics, fd.name, j_item, span=fd.span, kind="fabric")
            continue

        adapter = get_adapter(fd.lang)
        if adapter is None:
            raise ResolutionError(
                f"unknown fabric language {fd.lang!r} in fabric {fd.name}"
                f"; hint: choose a registered fabric language: {', '.join(list_adapters())}",
                code="LXF001",
                span=fd.span,
            )
        for sig in fd.functions:
            for p in sig.params:
                _validate_type_ref(
                    p.type_name,
                    p.type_args,
                    resolved,
                    span=p.span or sig.span or fd.span,
                    allow_collection=True,
                )
            _validate_type_ref(
                sig.return_type,
                [],
                resolved,
                span=sig.span or fd.span,
                allow_collection=True,
            )
        try:
            meta = adapter.validate(fd, base_dir, resolved)
        except FabricValidationError as exc:
            message = exc.message
            if exc.code == "LXF001" and "; hint: " not in message:
                message += "; hint: check the source path and match the implementation to the fabric declaration"
            raise ResolutionError(message, code=exc.code, span=fd.span) from exc
        if getattr(fd, "manifest_path", None):
            m_path = Path(fd.manifest_path)
            if not m_path.is_absolute():
                m_path = (base_dir / m_path).resolve()
            if not m_path.is_file():
                raise ResolutionError(
                    f"fabric {fd.name} missing manifest file at {fd.manifest_path}"
                    "; hint: provide an existing manifest path relative to the project's Loom entry file",
                    code="LXF001",
                    span=fd.span,
                )
            import hashlib as _hl

            meta.extra["manifest_path"] = str(m_path)
            meta.extra["manifest_sha256"] = "sha256:" + _hl.sha256(m_path.read_bytes()).hexdigest()
        meta.extra["pool_size"] = getattr(fd, "pool_size", 1)
        meta.extra["memory_mb"] = getattr(fd, "memory_mb", 256)
        fd.resolved_meta = meta
        _register(resolved.fabrics, fd.name, meta, span=fd.span, kind="fabric")

    _check_craftsman_boundary(system, resolved)

    # Validate MatchExpr exhaustiveness over declared ADTs (`LXS001`)
    if resolved.adts:
        from skylang.loom.ast.nodes import (
            AssignmentStatement as AS,
            BinaryExpr as BE,
            CallExpr as CE,
            ConstructorPattern as CP,
            ConstructStatement as CS,
            EnsureStatement as ES,
            OutcomeStatement as OS,
            FieldExpr as FE,
            ForStatement as FS,
            IfStatement as IS,
            LetStatement as LS,
            MatchExpr as ME,
            ReturnStatement as RS,
            SetStatement as SS,
            UnaryExpr as UE,
            WildcardPattern as WP,
        )

        variant_to_adt: Dict[str, Any] = {
            v.name: adt
            for adt in resolved.adts.values()
            for v in adt.variants
        }

        def _check_match_expr(e: Any) -> None:
            if isinstance(e, ME):
                _check_match_expr(e.expr)
                has_wild = False
                matched_adt = None
                covered: set[str] = set()
                for arm in e.arms:
                    _check_match_expr(arm.body)
                    if isinstance(arm.pattern, WP):
                        has_wild = True
                    elif isinstance(arm.pattern, CP):
                        vname = arm.pattern.name
                        if vname not in variant_to_adt:
                            raise ResolutionError(
                                f"match expression references unknown ADT variant {vname!r}",
                                code="LXS001",
                                span=arm.span or e.span,
                            )
                        adt = variant_to_adt[vname]
                        matched_adt = matched_adt or adt
                        vdef = next(v for v in adt.variants if v.name == vname)
                        if len(arm.pattern.args) != len(vdef.fields):
                            raise ResolutionError(
                                f"ADT variant {vname} expects {len(vdef.fields)} bindings, got {len(arm.pattern.args)}",
                                code="LXS001",
                                span=arm.span or e.span,
                            )
                        covered.add(vname)
                if matched_adt is not None and not has_wild:
                    missing = [v.name for v in matched_adt.variants if v.name not in covered]
                    if missing:
                        raise ResolutionError(
                            f"non-exhaustive ADT match over {matched_adt.name}; missing: {', '.join(missing)}",
                            code="LXS001",
                            span=e.span,
                        )
            elif isinstance(e, (BE,)):
                _check_match_expr(e.left)
                _check_match_expr(e.right)
            elif isinstance(e, UE):
                _check_match_expr(e.operand)
            elif isinstance(e, FE):
                _check_match_expr(e.target)
            elif isinstance(e, CE):
                for a in e.args:
                    _check_match_expr(a)

        def _check_match_stmts(stmts: list) -> None:
            for st in stmts:
                if isinstance(st, (ES, IS)):
                    _check_match_expr(st.condition)
                    if isinstance(st, IS):
                        _check_match_stmts(st.then_body)
                        _check_match_stmts(st.else_body)
                elif isinstance(st, (LS, SS, AS, RS)):
                    _check_match_expr(st.value)
                elif isinstance(st, CS):
                    for v in st.fields.values():
                        _check_match_expr(v)
                elif isinstance(st, FS):
                    _check_match_stmts(st.body)

        for c in system.contracts:
            _check_match_stmts(c.body)
        for q in getattr(system, "queries", []):
            _check_match_stmts(q.body)

    for ac in getattr(system, "abstract_contracts", []):
        ac_outcomes = list(getattr(ac, "outcomes", []))
        if isinstance(ac.dof_spec, int) and ac.dof_spec >= 2 and len(ac_outcomes) != ac.dof_spec:
            raise ResolutionError(
                f"abstract contract {ac.name} declares dof: {ac.dof_spec} and must declare exactly {ac.dof_spec} outcomes (got {len(ac_outcomes)})",
                code="LXD003",
                span=ac.span,
            )

    def _walk_outcomes(stmts):
        from skylang.loom.ast.nodes import OutcomeStatement as _OutcomeStmt

        found = []
        for s in stmts:
            if isinstance(s, _OutcomeStmt):
                found.append(s)
            elif hasattr(s, "then_body"):
                found.extend(_walk_outcomes(s.then_body))
                found.extend(_walk_outcomes(getattr(s, "else_body", [])))
            elif hasattr(s, "body"):
                found.extend(_walk_outcomes(s.body))
        return found

    for c in system.contracts:
        c_outcomes = list(getattr(c, "outcomes", []))
        if len(set(c_outcomes)) != len(c_outcomes):
            raise ResolutionError(
                f"contract {c.name} has duplicate declared outcomes",
                code="LXD003",
                span=c.span,
            )
        if isinstance(c.dof_spec, int) and c.dof_spec >= 2 and len(c_outcomes) != c.dof_spec:
            raise ResolutionError(
                f"contract {c.name} declares dof: {c.dof_spec} and must declare exactly {c.dof_spec} outcomes (got {len(c_outcomes)})",
                code="LXD003",
                span=c.span,
            )
        for ost in _walk_outcomes(c.body):
            if not c_outcomes or ost.name not in c_outcomes:
                raise ResolutionError(
                    f"contract {c.name} emits undeclared outcome {ost.name!r}",
                    code="LXD003",
                    span=ost.span or c.span,
                )

    seen_workflows: set[str] = set()
    workflow_callables = {
        f"{fabric.name}.{sig.name}": sig
        for fabric in system.fabric_decls if fabric.lang != "forge"
        for sig in fabric.functions
    }
    for wf in getattr(system, "workflows", []):
        if wf.name in seen_workflows:
            raise ResolutionError(f"duplicate workflow {wf.name!r}", code="LXR001", span=wf.span)
        seen_workflows.add(wf.name)
        for p in wf.params:
            _validate_type_ref(p.type_name, p.type_args, resolved, span=p.span or wf.span, allow_collection=True)
        def _walk_has_call(steps) -> bool:
            for item in steps:
                if isinstance(item, WorkflowCallStep):
                    return True
                if isinstance(item, WorkflowIfStep) and (_walk_has_call(item.then_steps) or _walk_has_call(item.else_steps)):
                    return True
            return False

        has_calls = _walk_has_call(wf.steps)
        scope = {p.name: (p.type_name, p.type_args) for p in wf.params}
        seen_steps: set[str] = set()

        def _validate_steps(steps, cur_scope) -> None:
            for st in steps:
                if isinstance(st, WorkflowIfStep):
                    cond_t = _workflow_expr_type(st.condition, cur_scope, resolved)
                    if not cond_t or cond_t[0] != "Bool":
                        raise ResolutionError(
                            f"workflow {wf.name} if condition must be Bool, got {cond_t}",
                            code="LXR001",
                            span=st.span or wf.span,
                        )
                    _validate_steps(st.then_steps, dict(cur_scope))
                    _validate_steps(st.else_steps, dict(cur_scope))
                    continue
                _validate_single_step(st, cur_scope)

        def _validate_single_step(st, scope) -> None:
            context = f"workflow {wf.name} step {st.name}"
            span = st.span or wf.span
            if has_calls and st.name in seen_steps:
                raise ResolutionError(f"{context} is duplicated", span=span)
            seen_steps.add(st.name)
            if isinstance(st, WorkflowCallStep):
                sig = workflow_callables.get(st.function)
                if sig is None:
                    raise ResolutionError(
                        f"{context} must call a fabric function, got {st.function!r}"
                        "; hint: use FabricName.function for a function declared in a fabric",
                        code="LXF001", span=span,
                    )
                args = dict(st.args)
                if len(args) != len(st.args) or set(args) != {p.name for p in sig.params}:
                    raise ResolutionError(
                        f"{context} expects named arguments {[p.name for p in sig.params]} for {st.function}"
                        "; hint: pass each listed argument exactly once as name: value",
                        code="LXF001", span=span,
                    )
                _check_workflow_arg_types(args, sig.params, scope, resolved, context=context, code="LXF001", span=span)
                if st.timeout_ms == 0:
                    raise ResolutionError(
                        f"{context} timeout must be positive; hint: specify a positive timeout in milliseconds",
                        code="LXF001", span=span,
                    )
                if st.result is not None:
                    if st.result in scope:
                        raise ResolutionError(
                            f"{context} redeclares {st.result!r}; hint: bind the result to an unused name",
                            code="LXF001", span=span,
                        )
                    scope[st.result] = (sig.return_type, sig.return_type_args)
                st.resolved_sig = sig
            else:
                if st.contract not in resolved.contracts:
                    raise ResolutionError(f"{context} invokes unknown contract {st.contract!r}", span=span)
                step_contract = resolved.contracts[st.contract].contract
                c_params = {p.name for p in step_contract.params}
                if set(st.args) != c_params:
                    raise ResolutionError(
                        f"{context} args mismatch for {st.contract}: expected {sorted(c_params)}, got {sorted(st.args)}",
                        span=span,
                    )
                if has_calls:
                    _check_workflow_arg_types(st.args, step_contract.params, scope, resolved,
                                              context=context, code="LXR001", span=span)
            if st.compensate_contract is not None:
                if st.compensate_contract not in resolved.contracts:
                    raise ResolutionError(
                        f"workflow {wf.name} step {st.name} compensate references unknown contract {st.compensate_contract!r}",
                        code="LXR001",
                        span=st.span or wf.span,
                    )
                comp_params = {p.name for p in resolved.contracts[st.compensate_contract].contract.params}
                if set(st.compensate_args.keys()) != comp_params:
                    raise ResolutionError(
                        f"workflow {wf.name} step {st.name} compensate args mismatch for {st.compensate_contract}: expected {sorted(comp_params)}, got {sorted(st.compensate_args.keys())}",
                        code="LXR001",
                        span=st.span or wf.span,
                    )
                if has_calls:
                    _check_workflow_arg_types(st.compensate_args, resolved.contracts[st.compensate_contract].contract.params,
                                              scope, resolved, context=f"{context} compensate", code="LXR001", span=span)
            if isinstance(st, WorkflowCallStep):
                return
            step_outcomes = list(getattr(step_contract, "outcomes", []))
            routes = list(getattr(st, "outcome_routes", []))
            seen_routes: set[str] = set()
            for r in routes:
                if r.outcome in seen_routes:
                    raise ResolutionError(
                        f"workflow {wf.name} step {st.name} duplicates outcome route {r.outcome!r}",
                        code="LXD003",
                        span=r.span or st.span or wf.span,
                    )
                seen_routes.add(r.outcome)
                if step_outcomes and r.outcome not in step_outcomes:
                    raise ResolutionError(
                        f"workflow {wf.name} step {st.name} routes undeclared outcome {r.outcome!r} for {step_contract.name}",
                        code="LXD003",
                        span=r.span or st.span or wf.span,
                    )
                if r.contract not in resolved.contracts:
                    raise ResolutionError(
                        f"workflow {wf.name} step {st.name} outcome {r.outcome} invokes unknown contract {r.contract!r}",
                        code="LXR001",
                        span=r.span or st.span or wf.span,
                    )
                r_params = {p.name for p in resolved.contracts[r.contract].contract.params}
                if set(r.args.keys()) != r_params:
                    raise ResolutionError(
                        f"workflow {wf.name} step {st.name} outcome {r.outcome} args mismatch for {r.contract}: expected {sorted(r_params)}, got {sorted(r.args.keys())}",
                        code="LXR001",
                        span=r.span or st.span or wf.span,
                    )
                if has_calls:
                    _check_workflow_arg_types(r.args, resolved.contracts[r.contract].contract.params, scope, resolved,
                                              context=f"{context} outcome {r.outcome}", code="LXR001", span=r.span or span)
            if len(step_outcomes) >= 2:
                missing_outcomes = [o for o in step_outcomes if o not in seen_routes]
                if missing_outcomes:
                    raise ResolutionError(
                        f"workflow {wf.name} step {st.name} invoking {len(step_outcomes)}-outcome contract {step_contract.name} must handle outcome(s): {', '.join(missing_outcomes)}",
                        code="LXD003",
                        span=st.span or wf.span,
                    )

        _validate_steps(wf.steps, scope)

    import re as _re

    _CRON_FIELD_RE = _re.compile(r"^\*(?:/\d+)?$|^\d+(?:-\d+)?(?:/\d+)?(?:,\d+(?:-\d+)?(?:/\d+)?)*$")
    seen_crons: set[str] = set()
    wf_by_name = {w.name: w for w in getattr(system, "workflows", [])}
    for cr in getattr(system, "crons", []):
        if cr.name in seen_crons:
            raise ResolutionError(f"duplicate cron {cr.name!r}", code="LXR001", span=cr.span)
        seen_crons.add(cr.name)
        fields_parts = cr.schedule.strip().split()
        if len(fields_parts) != 5 or not all(_CRON_FIELD_RE.match(fp) for fp in fields_parts):
            raise ResolutionError(
                f"cron {cr.name!r} has invalid 5-field schedule {cr.schedule!r}",
                code="LXR008",
                span=cr.span,
            )
        if cr.action_kind == "invoke":
            if cr.target not in resolved.contracts:
                raise ResolutionError(
                    f"cron {cr.name!r} invokes unknown contract {cr.target!r}",
                    code="LXR002",
                    span=cr.span,
                )
            target_obj = resolved.contracts[cr.target].contract
        else:
            if cr.target not in wf_by_name:
                raise ResolutionError(
                    f"cron {cr.name!r} triggers unknown workflow {cr.target!r}",
                    code="LXR002",
                    span=cr.span,
                )
            target_obj = wf_by_name[cr.target]
        principal_p = [p for p in target_obj.params if p.type_name in resolved.principals]
        if principal_p:
            raise ResolutionError(
                f"cron {cr.name!r} cannot target principal-gated {cr.target!r} (requires {principal_p[0].name}: {principal_p[0].type_name})",
                code="LXR008",
                span=cr.span,
            )
        expected_params = {p.name for p in target_obj.params}
        if set(cr.args.keys()) != expected_params:
            raise ResolutionError(
                f"cron {cr.name!r} args mismatch for {cr.target!r}: expected {sorted(expected_params)}, got {sorted(cr.args.keys())}",
                code="LXR008",
                span=cr.span,
            )

    if system.screens:
        from skylang.loom.semantics.screens import resolve_screens

        resolve_screens(resolved)
    return resolved


_WASM_SCALAR_TYPES = frozenset({"Int", "Quantity", "Currency", "Bool", "Timestamp"})


def _wasm_param_arity(
    type_name: str,
    resolved: ResolvedSystem,
    *,
    span: Optional[SourceSpan],
    is_return: bool = False,
) -> int:
    if type_name in _WASM_SCALAR_TYPES:
        return 1
    if type_name in resolved.records:
        rec = resolved.records[type_name].record
        for fld in rec.fields:
            if fld.type_name not in _WASM_SCALAR_TYPES:
                raise ResolutionError(
                    f"record {type_name} field {fld.name}:{fld.type_name} cannot cross Wasm linear-memory ABI (numeric/Bool only)",
                    code="LXR004",
                    span=span,
                )
        return 1
    from skylang.loom.ir.transition import _unwrap_list

    list_info = _unwrap_list(type_name)
    if list_info is not None and not is_return:
        elem_t, _bound = list_info
        _wasm_param_arity(elem_t, resolved, span=span, is_return=False)
        return 2
    raise ResolutionError(
        f"unsupported type {type_name!r} on Forge Wasm boundary",
        code="LXR004",
        span=span,
    )


def _validate_forge_joint_sigs(joint: Any, z_mod: Any, resolved: ResolvedSystem) -> None:
    from skylang.forge.ast.z_nodes import ZFnDecl, ZStructDecl
    from skylang.loom.ir.transition import _unwrap_list

    z_fns = {
        item.name: item
        for item in z_mod.items
        if isinstance(item, ZFnDecl) and item.is_public
    }
    z_structs = {
        item.name: item
        for item in z_mod.items
        if isinstance(item, ZStructDecl)
    }
    for sig in joint.functions:
        z_fn = z_fns.get(sig.name)
        if z_fn is None:
            raise ResolutionError(
                f"forge joint {joint.name} declares unknown pub fn {sig.name}",
                code="LXR001",
                span=sig.span or joint.span,
            )
        expected_arity = sum(
            _wasm_param_arity(p.type_name, resolved, span=p.span or sig.span or joint.span)
            for p in sig.params
        )
        _wasm_param_arity(sig.return_type, resolved, span=sig.span or joint.span, is_return=True)
        if len(z_fn.params) != expected_arity:
            raise ResolutionError(
                f"forge fn {joint.name}.{sig.name} arity mismatch: "
                f"Loom ABI expects {expected_arity} i64 params, Forge defines {len(z_fn.params)}",
                code="LXR001",
                span=sig.span or joint.span,
            )
        z_idx = 0
        for p in sig.params:
            li = _unwrap_list(p.type_name)
            rec_name = li[0] if li is not None else p.type_name
            if rec_name in resolved.records and z_idx < len(z_fn.params):
                zp = z_fn.params[z_idx]
                if zp.type_ref.name in z_structs:
                    zf_count = len(z_structs[zp.type_ref.name].fields)
                    lf_count = len(resolved.records[rec_name].record.fields)
                    if zf_count != lf_count:
                        raise ResolutionError(
                            f"forge struct {zp.type_ref.name} has {zf_count} fields, Loom record {rec_name} has {lf_count}",
                            code="LXR004",
                            span=p.span or sig.span or joint.span,
                        )
            z_idx += 2 if li is not None else 1
        if bool(getattr(sig, "is_unbounded", False)) != bool(getattr(z_fn, "is_unbounded", False)):
            raise ResolutionError(
                f"forge fn {joint.name}.{sig.name} unbounded mismatch: "
                f"Loom unbounded={getattr(sig, 'is_unbounded', False)}, "
                f"Forge unbounded={getattr(z_fn, 'is_unbounded', False)}",
                code="LXR004",
                span=sig.span or joint.span,
            )


def _check_craftsman_boundary(system: System, resolved: ResolvedSystem) -> None:
    """Enforce Progressive Typing Dual-Tier Guardrails & Craftsman Gate."""
    has_explicit_seams = len(system.seams) > 0 and len(system.stitches) > 0

    from skylang.loom.ast.nodes import PatchExpr, PatchStatement

    def contains_patch(statements: list) -> bool:
        for stmt in statements:
            if isinstance(stmt, (PatchExpr, PatchStatement)):
                return True
            val = getattr(stmt, "value", None)
            if isinstance(val, PatchExpr):
                return True
            if hasattr(stmt, "patch_expr") and stmt.patch_expr is not None:
                return True
            for sub_attr in ("body", "then_body", "else_body"):
                sub = getattr(stmt, sub_attr, None)
                if isinstance(sub, list) and contains_patch(sub):
                    return True
        return False

    for contract in system.contracts:
        uses_power_tools = "@unsafe" in contract.modifiers or contains_patch(contract.body)
        if uses_power_tools and not has_explicit_seams:
            raise ResolutionError(
                f"Level 2 craftsman power tools (@unsafe or patch) used in contract {contract.name!r} without explicit seam & stitch declarations. Craftsmen must explicitly declare seams and stitches to use fabrics or patches.",
                code="LXR010",
                span=contract.span,
            )

    for seam in system.seams:
        if contains_patch(seam.body) and not seam.binds:
            raise ResolutionError(
                f"Level 2 craftsman power tools (patch) used in seam {seam.name!r} without explicit stitch binding.",
                code="LXR011",
                span=seam.span,
            )


def resolve_transition(transition: TransitionDecl, resolved_systems: Dict[str, ResolvedSystem]) -> None:
    if transition.from_system not in resolved_systems:
        raise ResolutionError(
            f"transition source system {transition.from_system} not found",
            span=transition.span,
        )
    if transition.to_system not in resolved_systems:
        raise ResolutionError(
            f"transition target system {transition.to_system} not found",
            span=transition.span,
        )
    from_sys = resolved_systems[transition.from_system]
    to_sys = resolved_systems[transition.to_system]
    effects = _effect_fabric_functions(from_sys.system, to_sys.system)
    if effects:
        _reject_effect_calls(transition.body, effects, f"transition {transition.name}")
    bindings: Dict[str, str] = {}

    def resolve_stmt(stmt) -> None:
        if isinstance(stmt, MigrateForEach):
            if stmt.entity not in from_sys.entities:
                raise ResolutionError(
                    f"entity {stmt.entity} not found in system {from_sys.name}",
                    span=stmt.span,
                )
            if stmt.binding in bindings:
                raise ResolutionError(
                    f"duplicate loop variable {stmt.binding}",
                    span=stmt.span,
                )
            bindings[stmt.binding] = stmt.entity
            for s in stmt.body:
                resolve_stmt(s)
            del bindings[stmt.binding]
        elif isinstance(stmt, MigrateAssign):
            if stmt.target not in bindings:
                raise ResolutionError(
                    f"undefined loop variable {stmt.target}",
                    span=stmt.span,
                )
            entity_name = bindings[stmt.target]
            if entity_name not in to_sys.entities:
                raise ResolutionError(
                    f"entity {entity_name} not found in system {to_sys.name}",
                    span=stmt.span,
                )
            target_entity = to_sys.entities[entity_name]
            field_names = {f.name for f in target_entity.entity.fields}
            if stmt.field not in field_names:
                raise ResolutionError(
                    f"field {stmt.field} not found on entity {entity_name} in system {to_sys.name}",
                    span=stmt.span,
                )
        elif isinstance(stmt, MigratePatch):
            pass

    for stmt in transition.body:
        resolve_stmt(stmt)


def resolve_program(program: Program, *, source_dir: Optional[Path] = None) -> ResolvedProgram:
    from skylang.loom.semantics.ergonomics import desugar_ergonomics

    desugar_ergonomics(program)
    result = ResolvedProgram(program=program)
    for system in program.systems:
        if system.name in result.systems:
            raise ResolutionError(
                f"duplicate system {system.name}",
                span=system.span,
            )
        resolved = resolve_system(system, source_dir=source_dir)
        result.systems[system.name] = resolved
        for collection in (
            resolved.entities,
            resolved.records,
            resolved.principals,
            resolved.policies,
            resolved.queries,
            resolved.stores,
            resolved.streams,
            resolved.contracts,
            resolved.views,
            resolved.surfaces,
            resolved.stitches,
            resolved.seams,
            resolved.forge_joints,
        ):
            for item in collection.values():
                result.by_id[item.id] = item
    
    for transition in program.transitions:
        resolve_transition(transition, result.systems)

    from skylang.loom.ir.transition import inline_defs_in_program

    inline_defs_in_program(program)
    return result
