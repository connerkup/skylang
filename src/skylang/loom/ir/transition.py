from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from skylang.loom.ast.nodes import (
    AggregateStatement,
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ConstructStatement,
    EmitStatement,
    Entity,
    EnsureStatement,
    Expression,
    FieldExpr,
    ForStatement,
    IfExpr,
    IfStatement,
    LetStatement,
    LiteralExpr,
    LookupStatement,
    MatchArm,
    MatchExpr,
    NameExpr,
    OutcomeStatement,
    PolicyDecl,
    PrincipalDecl,
    WhileStatement,
    Program,
    QuantifierExpr,
    QueryDecl,
    RecordDecl,
    RefinementDecl,
    ReturnStatement,
    SaveStatement,
    DeleteStatement,
    SetStatement,
    Statement,
    System,
    UnaryExpr,
    WhereStatement,
)
from skylang.loom.semantics.numeric import (
    NUMERIC_TYPES,
    NumericDomainError,
    arithmetic_result,
    comparison_operands,
    to_minor_units,
)


class TransitionLoweringError(ValueError):
    pass


def expression_to_source(expr: Expression) -> str:
    if isinstance(expr, NameExpr):
        return expr.name
    if isinstance(expr, LiteralExpr):
        if isinstance(expr.value, bool):
            return "true" if expr.value else "false"
        if expr.value is None:
            return "none"
        if isinstance(expr.value, str):
            return repr(expr.value)
        if isinstance(expr.value, Decimal):
            return format(expr.value, "f")
        return str(expr.value)
    if isinstance(expr, UnaryExpr):
        return f"{expr.op}{expression_to_source(expr.operand)}"
    if isinstance(expr, FieldExpr):
        return f"{expression_to_source(expr.target)}.{expr.field}"
    if isinstance(expr, BinaryExpr):
        return (
            f"({expression_to_source(expr.left)} {expr.op} "
            f"{expression_to_source(expr.right)})"
        )
    if isinstance(expr, CallExpr):
        args = ", ".join(expression_to_source(arg) for arg in expr.args)
        return f"{expr.function}({args})"
    if isinstance(expr, ArrayAccess):
        return f"{expression_to_source(expr.array)}[{expression_to_source(expr.index)}]"
    if isinstance(expr, QuantifierExpr):
        return (
            f"{expr.kind}({expression_to_source(expr.collection)}, "
            f"{expr.var_name} => {expression_to_source(expr.body)})"
        )
    if isinstance(expr, IfExpr):
        return (
            f"(if {expression_to_source(expr.condition)} then "
            f"{expression_to_source(expr.then_expr)} else "
            f"{expression_to_source(expr.else_expr)})"
        )
    if isinstance(expr, MatchExpr):
        arms_src = ", ".join(f"... => {expression_to_source(a.body)}" for a in expr.arms)
        return f"match {expression_to_source(expr.expr)} {{ {arms_src} }}"
    raise TransitionLoweringError(f"opaque expression node {type(expr).__name__}")


@dataclass(frozen=True)
class ResourceAccess:
    resource: str
    entity: str
    binding: str = ""
    field: str = ""


@dataclass(frozen=True)
class QueryInclude:
    field: str
    target: str
    policies: tuple[PolicyDecl, ...]


@dataclass
class Transition:
    system: str
    contract: str
    params: Dict[str, str]
    operations: List[Statement]
    bindings: Dict[str, str] = field(default_factory=dict)
    reads: List[ResourceAccess] = field(default_factory=list)
    writes: List[ResourceAccess] = field(default_factory=list)
    creates: List[ResourceAccess] = field(default_factory=list)
    emits: List[ResourceAccess] = field(default_factory=list)
    guards: List[Expression] = field(default_factory=list)
    preconditions: List[str] = field(default_factory=list)
    postconditions: List[str] = field(default_factory=list)
    guarantees: List[str] = field(default_factory=list)
    guarantee_scope: str = "contract"
    idempotency_param: str | None = None
    modifiers: List[str] = field(default_factory=list)
    local_types: Dict[str, str] = field(default_factory=dict)
    lock_order: List[Tuple[str, str, str]] = field(default_factory=list)
    principal_param: Optional[Tuple[str, str]] = None
    is_query: bool = False
    return_type: str = ""
    ensures_exprs: List[Expression] = field(default_factory=list)
    param_type_args: Dict[str, List[str]] = field(default_factory=dict)
    query_includes: Dict[str, List[QueryInclude]] = field(default_factory=dict)
    query_page_binding: str | None = None


@dataclass
class TransitionProgram:
    transitions: List[Transition] = field(default_factory=list)
    queries: List[Transition] = field(default_factory=list)

    def for_contract(self, name: str, system: str | None = None) -> Transition:
        matches = [
            transition
            for transition in self.transitions
            if transition.contract == name
            and (system is None or transition.system == system)
        ]
        if len(matches) != 1:
            scope = f"{system}/{name}" if system else repr(name)
            raise KeyError(f"expected one transition for contract {scope}")
        return matches[0]


def _name(expr: Expression, context: str) -> str:
    if not isinstance(expr, NameExpr):
        raise TransitionLoweringError(f"{context} requires a named value")
    return expr.name


def _is_scale_neutral_zero(expr: Expression) -> bool:
    """Zero is the one integer literal that means the same at any scale."""
    return (
        isinstance(expr, LiteralExpr)
        and isinstance(expr.value, int)
        and not isinstance(expr.value, bool)
        and expr.value == 0
    )


def _widen_zero(expr: Expression, own: str, other: str) -> str:
    if own == "Int" and other in {"Currency", "Quantity", "Timestamp"} and _is_scale_neutral_zero(expr):
        return other
    return own


def _unwrap_optional(type_name: str) -> str | None:
    if type_name.startswith("Optional<") and type_name.endswith(">"):
        return type_name[len("Optional<") : -1]
    return None


def _unwrap_list(type_name: str) -> tuple[str, int] | None:
    if type_name.startswith("List<") and type_name.endswith(">"):
        inner = type_name[len("List<") : -1]
        elem, bound_str = inner.split(",", 1)
        return elem.strip(), int(bound_str.strip())
    return None


def _unwrap_page(type_name: str) -> tuple[str, int] | None:
    if type_name.startswith("Page<") and type_name.endswith(">"):
        entity, bound = type_name[5:-1].split(",", 1)
        return entity, int(bound)
    return None


def _unwrap_map(type_name: str) -> Optional[Tuple[str, str, int]]:
    if type_name.startswith("Map<") and type_name.endswith(">"):
        inner = type_name[4:-1]
        parts = [p.strip() for p in inner.rsplit(",", 2)]
        if len(parts) == 3:
            try:
                return parts[0], parts[1], int(parts[2])
            except ValueError:
                return None
    return None


def _subst_expr(expr: Expression, env: Dict[str, Expression]) -> Expression:
    if isinstance(expr, NameExpr):
        return env.get(expr.name, expr)
    if isinstance(expr, UnaryExpr):
        return UnaryExpr(op=expr.op, operand=_subst_expr(expr.operand, env), span=expr.span)
    if isinstance(expr, FieldExpr):
        return FieldExpr(target=_subst_expr(expr.target, env), field=expr.field, span=expr.span)
    if isinstance(expr, BinaryExpr):
        return BinaryExpr(
            left=_subst_expr(expr.left, env),
            op=expr.op,
            right=_subst_expr(expr.right, env),
            span=expr.span,
        )
    if isinstance(expr, CallExpr):
        return CallExpr(
            function=expr.function,
            args=[_subst_expr(a, env) for a in expr.args],
            span=expr.span,
        )
    if isinstance(expr, ArrayAccess):
        return ArrayAccess(
            array=_subst_expr(expr.array, env),
            index=_subst_expr(expr.index, env),
            span=expr.span,
        )
    if isinstance(expr, QuantifierExpr):
        inner_env = {k: v for k, v in env.items() if k != expr.var_name}
        return QuantifierExpr(
            kind=expr.kind,
            collection=_subst_expr(expr.collection, env),
            var_name=expr.var_name,
            body=_subst_expr(expr.body, inner_env),
            span=expr.span,
        )
    if isinstance(expr, IfExpr):
        return IfExpr(
            condition=_subst_expr(expr.condition, env),
            then_expr=_subst_expr(expr.then_expr, env),
            else_expr=_subst_expr(expr.else_expr, env),
            span=expr.span,
        )
    if isinstance(expr, MatchExpr):
        return MatchExpr(
            expr=_subst_expr(expr.expr, env),
            arms=[
                MatchArm(
                    pattern=arm.pattern,
                    guard=_subst_expr(arm.guard, env) if arm.guard is not None else None,
                    body=_subst_expr(arm.body, env),
                    span=arm.span,
                )
                for arm in expr.arms
            ],
            span=expr.span,
        )
    return expr


def inline_defs_in_program(program: Program) -> None:
    """Expand pure `def` helper calls across AST expressions in place."""
    for sys_item in program.systems:
        defs = {d.name: d for d in getattr(sys_item, "defs", [])}
        if not defs:
            continue

        def _rewrite_expr(expr: Expression, depth: int = 0) -> Expression:
            if depth > 32:
                return expr
            if isinstance(expr, UnaryExpr):
                return UnaryExpr(op=expr.op, operand=_rewrite_expr(expr.operand, depth), span=expr.span)
            if isinstance(expr, FieldExpr):
                return FieldExpr(target=_rewrite_expr(expr.target, depth), field=expr.field, span=expr.span)
            if isinstance(expr, BinaryExpr):
                return BinaryExpr(
                    left=_rewrite_expr(expr.left, depth),
                    op=expr.op,
                    right=_rewrite_expr(expr.right, depth),
                    span=expr.span,
                )
            if isinstance(expr, ArrayAccess):
                return ArrayAccess(
                    array=_rewrite_expr(expr.array, depth),
                    index=_rewrite_expr(expr.index, depth),
                    span=expr.span,
                )
            if isinstance(expr, QuantifierExpr):
                return QuantifierExpr(
                    kind=expr.kind,
                    collection=_rewrite_expr(expr.collection, depth),
                    var_name=expr.var_name,
                    body=_rewrite_expr(expr.body, depth),
                    span=expr.span,
                )
            if isinstance(expr, IfExpr):
                return IfExpr(
                    condition=_rewrite_expr(expr.condition, depth),
                    then_expr=_rewrite_expr(expr.then_expr, depth),
                    else_expr=_rewrite_expr(expr.else_expr, depth),
                    span=expr.span,
                )
            if isinstance(expr, MatchExpr):
                return MatchExpr(
                    expr=_rewrite_expr(expr.expr, depth),
                    arms=[
                        MatchArm(
                            pattern=arm.pattern,
                            guard=_rewrite_expr(arm.guard, depth) if arm.guard is not None else None,
                            body=_rewrite_expr(arm.body, depth),
                            span=arm.span,
                        )
                        for arm in expr.arms
                    ],
                    span=expr.span,
                )
            if isinstance(expr, CallExpr):
                new_args = [_rewrite_expr(a, depth) for a in expr.args]
                if expr.function in defs:
                    df = defs[expr.function]
                    if df.body is not None and len(new_args) == len(df.params):
                        env = {p.name: arg for p, arg in zip(df.params, new_args)}
                        return _rewrite_expr(_subst_expr(df.body, env), depth + 1)
                return CallExpr(function=expr.function, args=new_args, span=expr.span)
            return expr

        def _rewrite_stmts(stmts: list) -> list:
            out = []
            for s in stmts:
                if isinstance(s, EnsureStatement):
                    out.append(EnsureStatement(condition=_rewrite_expr(s.condition), reject_code=s.reject_code, span=s.span))
                elif isinstance(s, OutcomeStatement):
                    out.append(s)
                elif isinstance(s, LetStatement):
                    out.append(LetStatement(binding=s.binding, value=_rewrite_expr(s.value), is_linear=s.is_linear, type_ref=s.type_ref, span=s.span))
                elif isinstance(s, SetStatement):
                    out.append(SetStatement(target=s.target, op=s.op, value=_rewrite_expr(s.value), span=s.span))
                elif isinstance(s, AssignmentStatement):
                    out.append(AssignmentStatement(target=s.target, op=s.op, value=_rewrite_expr(s.value), span=s.span))
                elif isinstance(s, ReturnStatement):
                    out.append(ReturnStatement(value=_rewrite_expr(s.value), span=s.span))
                elif isinstance(s, LookupStatement):
                    out.append(LookupStatement(binding=s.binding, store=s.store, entity=s.entity, key=_rewrite_expr(s.key), reject_code=s.reject_code, span=s.span))
                elif isinstance(s, ConstructStatement):
                    out.append(ConstructStatement(binding=s.binding, entity=s.entity, fields={k: _rewrite_expr(v) for k, v in s.fields.items()}, span=s.span))
                elif isinstance(s, IfStatement):
                    out.append(IfStatement(condition=_rewrite_expr(s.condition), then_body=_rewrite_stmts(s.then_body), else_body=_rewrite_stmts(s.else_body), span=s.span))
                elif isinstance(s, ForStatement):
                    out.append(ForStatement(binding=s.binding, iterable=_rewrite_expr(s.iterable), body=_rewrite_stmts(s.body), span=s.span))
                elif isinstance(s, WhileStatement):
                    out.append(
                        WhileStatement(
                            condition=_rewrite_expr(s.condition),
                            invariants=[_rewrite_expr(iv) for iv in s.invariants],
                            decreases=_rewrite_expr(s.decreases) if s.decreases is not None else None,
                            body=_rewrite_stmts(s.body),
                            span=s.span,
                        )
                    )
                elif isinstance(s, (WhereStatement, AggregateStatement)):
                    out.append(replace(s, predicate=_rewrite_expr(s.predicate)))
                else:
                    out.append(s)
            return out

        for ent in sys_item.entities:
            for inv in ent.invariants:
                inv.expression = _rewrite_expr(inv.expression)
            for uq in getattr(ent, "uniques", []):
                if getattr(uq, "where", None) is not None:
                    uq.where = _rewrite_expr(uq.where)
        for ref in getattr(sys_item, "refinements", []):
            if ref.predicate is not None:
                ref.predicate = _rewrite_expr(ref.predicate)
        for ac in getattr(sys_item, "abstract_contracts", []):
            ac.requires = [_rewrite_expr(e) for e in getattr(ac, "requires", [])]
            ac.ensures = [_rewrite_expr(e) for e in getattr(ac, "ensures", [])]
        for pol in getattr(sys_item, "policies", []):
            pol.expression = _rewrite_expr(pol.expression)
        for rel in getattr(sys_item, "relations", []):
            if rel.expression is not None:
                rel.expression = _rewrite_expr(rel.expression)
        for c in sys_item.contracts:
            c.body = _rewrite_stmts(c.body)
            c.ensures = [_rewrite_expr(e) for e in getattr(c, "ensures", [])]
        for q in getattr(sys_item, "queries", []):
            q.body = _rewrite_stmts(q.body)
            q.ensures = [_rewrite_expr(e) for e in getattr(q, "ensures", [])]


def _unwrap_ref(type_name: str) -> str | None:
    if type_name.startswith("Ref<") and type_name.endswith(">"):
        return type_name[4:-1]
    return None


def _expression_type(
    expr: Expression,
    params: Dict[str, str],
    bindings: Dict[str, str],
    entities: dict,
    enum_values: set[str],
    records: Dict[str, RecordDecl] | None = None,
    forge_sigs: Dict[str, Any] | None = None,
    principals: Dict[str, PrincipalDecl] | None = None,
    refinements: Dict[str, Any] | None = None,
    adts: Dict[str, Any] | None = None,
    *,
    allow_old: bool = False,
) -> str:
    if isinstance(expr, NameExpr):
        if expr.name in params:
            return params[expr.name]
        if expr.name in bindings:
            return bindings[expr.name]
        if expr.name in enum_values:
            return "Enum"
        raise TransitionLoweringError(f"unknown expression name {expr.name!r}")
    if isinstance(expr, LiteralExpr):
        # bool is a subclass of int in Python — check bool and None before int.
        if isinstance(expr.value, bool):
            return "Bool"
        if expr.value is None:
            return "Optional<None>"
        if isinstance(expr.value, str):
            return "String"
        if isinstance(expr.value, Decimal):
            try:
                to_minor_units(expr.value)
            except NumericDomainError as exc:
                raise TransitionLoweringError(str(exc)) from exc
            return "Currency"
        return "Int"
    if isinstance(expr, UnaryExpr):
        operand_t = _expression_type(
            expr.operand, params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
        )
        if expr.op == "!":
            if operand_t != "Bool":
                raise TransitionLoweringError(
                    f"logical '!' requires Bool operand, got {operand_t}"
                )
            return "Bool"
        if expr.op == "-":
            op_base = _resolve_base_type(operand_t, refinements)
            if op_base not in NUMERIC_TYPES:
                raise TransitionLoweringError(
                    f"unary '-' requires numeric operand, got {operand_t}"
                )
            return op_base
        raise TransitionLoweringError(f"unsupported unary operator {expr.op!r}")
    if isinstance(expr, FieldExpr):
        if isinstance(expr.target, NameExpr) and expr.target.name in bindings:
            binding = expr.target.name
            entity_name = bindings[binding]
            field_decl = next(
                (item for item in entities[entity_name].fields if item.name == expr.field),
                None,
            )
            if field_decl is None:
                raise TransitionLoweringError(
                    f"unknown field {binding}.{expr.field}"
                )
            return field_decl.type_name
        if isinstance(expr.target, NameExpr) and expr.target.name not in params:
            raise TransitionLoweringError(f"unknown binding {expr.target.name!r}")
        target_t = _expression_type(
            expr.target, params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
        )
        opt_inner = _unwrap_optional(target_t)
        if opt_inner is not None:
            if expr.field in {"isSome", "isNone"}:
                return "Bool"
            if expr.field == "unwrap":
                if opt_inner == "None":
                    raise TransitionLoweringError("cannot unwrap none literal")
                return opt_inner
            raise TransitionLoweringError(
                f"unknown Optional field {expr.field!r} on {target_t}"
            )
        list_info = _unwrap_list(target_t)
        if list_info is not None:
            if expr.field == "length":
                return "Int"
            raise TransitionLoweringError(
                f"unknown List field {expr.field!r} on {target_t}"
            )
        if expr.field == "items" and (page := _unwrap_page(target_t)):
            return f"List<{page[0]},{page[1]}>"
        if records and target_t in records:
            field_decl = next(
                (item for item in records[target_t].fields if item.name == expr.field),
                None,
            )
            if field_decl is None:
                raise TransitionLoweringError(
                    f"unknown field {expr.field!r} on record {target_t}"
                )
            return field_decl.type_name
        if principals and target_t in principals:
            field_decl = next(
                (item for item in principals[target_t].fields if item.name == expr.field),
                None,
            )
            if field_decl is None:
                raise TransitionLoweringError(
                    f"unknown field {expr.field!r} on principal {target_t}"
                )
            return field_decl.type_name
        if target_t in entities:
            field_decl = next(
                (item for item in entities[target_t].fields if item.name == expr.field),
                None,
            )
            if field_decl is None:
                raise TransitionLoweringError(
                    f"unknown field {expr.field!r} on entity {target_t}"
                )
            return field_decl.type_name
        raise TransitionLoweringError(
            f"field access .{expr.field} not supported on {target_t}"
        )
    if isinstance(expr, CallExpr):
        if expr.function == "old" and len(expr.args) == 1:
            if not allow_old:
                raise TransitionLoweringError("old() is only allowed in two-state invariants, relations, policies, and ensures clauses")
            return _expression_type(
                expr.args[0], params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=False
            )
        if expr.function == "UUID.generate" and not expr.args:
            return "UUID"
        if expr.function == "Clock.now" and not expr.args:
            return "Timestamp"
        if expr.function == "str.len" and len(expr.args) == 1:
            return "Int"
        if expr.function == "str.contains" and len(expr.args) == 2:
            return "Bool"
        if expr.function in {"Duration.seconds", "Duration.minutes", "Duration.hours", "Duration.days"} and len(expr.args) == 1:
            return "Int"
        if expr.function == "abs" and len(expr.args) == 1:
            arg_t = _resolve_base_type(
                _expression_type(
                    expr.args[0], params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
                ),
                refinements,
            )
            if arg_t not in NUMERIC_TYPES:
                raise TransitionLoweringError(f"abs() requires numeric operand, got {arg_t}")
            return arg_t
        if expr.function in {"min", "max"} and len(expr.args) == 2:
            lt = _resolve_base_type(
                _expression_type(
                    expr.args[0], params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
                ),
                refinements,
            )
            rt = _resolve_base_type(
                _expression_type(
                    expr.args[1], params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
                ),
                refinements,
            )
            lt = _widen_zero(expr.args[0], lt, rt)
            rt = _widen_zero(expr.args[1], rt, lt)
            try:
                comparison_operands(lt, rt)
            except NumericDomainError as exc:
                raise TransitionLoweringError(f"{expr.function}(): {exc}") from exc
            if lt == rt:
                return lt
            return "Quantity" if "Quantity" in {lt, rt} else lt
        if expr.function == "distinct":
            if len(expr.args) < 2:
                raise TransitionLoweringError("distinct() requires at least 2 arguments")
            arg_types = [
                _resolve_base_type(
                    _expression_type(
                        a, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
                    ),
                    refinements,
                )
                for a in expr.args
            ]
            for i in range(len(arg_types)):
                for j in range(i + 1, len(arg_types)):
                    lt = _widen_zero(expr.args[i], arg_types[i], arg_types[j])
                    rt = _widen_zero(expr.args[j], arg_types[j], arg_types[i])
                    if {lt, rt} <= NUMERIC_TYPES:
                        try:
                            comparison_operands(lt, rt)
                        except NumericDomainError as exc:
                            raise TransitionLoweringError(
                                f"distinct(): {exc}"
                            ) from exc
                    elif (
                        (_unwrap_ref(lt) is not None and rt == "UUID")
                        or (_unwrap_ref(rt) is not None and lt == "UUID")
                        or (_unwrap_ref(lt) is not None and _unwrap_ref(rt) is not None and lt == rt)
                        or (_unwrap_optional(lt) is not None and _unwrap_optional(rt) is not None and (lt == rt or "Optional<None>" in {lt, rt}))
                    ):
                        pass
                    elif lt != rt:
                        raise TransitionLoweringError(
                            f"distinct(): cannot compare {lt} and {rt}"
                        )
            return "Bool"
        if adts:
            for adt in adts.values():
                for v in adt.variants:
                    if v.name == expr.function:
                        return adt.name
        if expr.function in {"contains", "starts_with"} and len(expr.args) == 2:
            a_t = _expression_type(
                expr.args[0], params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
            )
            b_t = _expression_type(
                expr.args[1], params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
            )
            if a_t not in {"String", "Text"} or b_t not in {"String", "Text"}:
                raise TransitionLoweringError(
                    f"{expr.function}() requires String/Text arguments, got ({a_t}, {b_t})"
                )
            return "Bool"
        if expr.function == "in_list" and len(expr.args) == 2:
            list_t = _expression_type(
                expr.args[1], params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
            )
            if _unwrap_list(list_t) is None:
                raise TransitionLoweringError(
                    f"in_list() second argument must be List<T, N>, got {list_t}"
                )
            return "Bool"
        if expr.function == "some" and len(expr.args) == 1:
            inner_t = _expression_type(
                expr.args[0], params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
            )
            if _unwrap_optional(inner_t) is not None or _unwrap_list(inner_t) is not None or inner_t == "Enum":
                raise TransitionLoweringError(
                    f"some() requires a scalar value, got {inner_t}"
                )
            return f"Optional<{inner_t}>"
        if expr.function == "unwrapOr" and len(expr.args) == 2:
            opt_t = _expression_type(
                expr.args[0], params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
            )
            fallback_t = _expression_type(
                expr.args[1], params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
            )
            inner_t = _unwrap_optional(opt_t)
            if inner_t is None or inner_t == "None":
                raise TransitionLoweringError(
                    f"unwrapOr() expects Optional<T> as first argument, got {opt_t}"
                )
            fallback_w = _widen_zero(expr.args[1], fallback_t, inner_t)
            if not _compatible(inner_t, fallback_w, expr.args[1]):
                raise TransitionLoweringError(
                    f"unwrapOr() default type {fallback_t} does not match {inner_t}"
                )
            return inner_t
        if forge_sigs and expr.function in forge_sigs:
            sig = forge_sigs[expr.function]
            if len(expr.args) != len(sig.params):
                raise TransitionLoweringError(
                    f"forge call {expr.function} expects {len(sig.params)} args, got {len(expr.args)}"
                )
            for arg, param in zip(expr.args, sig.params):
                arg_t = _expression_type(
                    arg, params, bindings, entities, enum_values, records, forge_sigs, principals, allow_old=allow_old
                )
                arg_w = _widen_zero(arg, arg_t, param.type_name)
                if not _compatible(param.type_name, arg_w, arg):
                    raise TransitionLoweringError(
                        f"forge call {expr.function} param {param.name}: expected {param.type_name}, got {arg_t}"
                    )
            return sig.return_type
        hint = ""
        if expr.function.endswith((".is_none", ".is_some", ".unwrap", ".unwrap_or", ".len", ".length")):
            hint = "; hint: use Loom property access (.isNone, .isSome, .unwrap, .length), unwrapOr(opt, default), or str.len(s)"
        raise TransitionLoweringError(f"unsupported expression call {expr.function}{hint}")
    if isinstance(expr, ArrayAccess):
        arr_t = _expression_type(
            expr.array, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
        )
        list_info = _unwrap_list(arr_t)
        if list_info is None:
            raise TransitionLoweringError(f"cannot index non-List type {arr_t}")
        idx_t = _resolve_base_type(
            _expression_type(
                expr.index, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
            ),
            refinements,
        )
        if idx_t not in {"Int", "Quantity"}:
            raise TransitionLoweringError(f"list index must be Int or Quantity, got {idx_t}")
        return list_info[0]
    if isinstance(expr, QuantifierExpr):
        coll_t = _expression_type(
            expr.collection, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
        )
        list_info = _unwrap_list(coll_t)
        if list_info is None:
            raise TransitionLoweringError(f"{expr.kind}() requires a bounded List<T, N>, got {coll_t}")
        elem_t = list_info[0]
        sub_params = {**params, expr.var_name: elem_t}
        sub_bindings = {**bindings, expr.var_name: elem_t} if elem_t in entities else dict(bindings)
        body_t = _resolve_base_type(
            _expression_type(
                expr.body, sub_params, sub_bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
            ),
            refinements,
        )
        if expr.kind in {"forall", "exists"}:
            if body_t != "Bool":
                raise TransitionLoweringError(f"{expr.kind}() body must be Bool, got {body_t}")
            return "Bool"
        if expr.kind == "count":
            if body_t != "Bool":
                raise TransitionLoweringError(f"count() body must be Bool, got {body_t}")
            return "Int"
        if expr.kind == "sum":
            if body_t not in {"Int", "Quantity", "Currency"}:
                raise TransitionLoweringError(f"sum() body must be numeric, got {body_t}")
            return body_t
        raise TransitionLoweringError(f"unsupported quantifier {expr.kind!r}")
    if isinstance(expr, IfExpr):
        cond_t = _expression_type(
            expr.condition, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
        )
        if cond_t != "Bool":
            raise TransitionLoweringError(f"if-expression condition must be Bool, got {cond_t}")
        then_t = _expression_type(
            expr.then_expr, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
        )
        else_t = _expression_type(
            expr.else_expr, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
        )
        then_w = _widen_zero(expr.then_expr, _resolve_base_type(then_t, refinements), _resolve_base_type(else_t, refinements))
        else_w = _widen_zero(expr.else_expr, _resolve_base_type(else_t, refinements), _resolve_base_type(then_t, refinements))
        if then_w == "Optional<None>" and _unwrap_optional(else_w) is not None:
            return else_w
        if else_w == "Optional<None>" and _unwrap_optional(then_w) is not None:
            return then_w
        if {then_w, else_w} <= {"Int", "Quantity"}:
            return "Quantity" if "Quantity" in {then_w, else_w} else "Int"
        if then_w != else_w:
            raise TransitionLoweringError(
                f"if-expression branches have incompatible types: {then_t} vs {else_t}"
            )
        return then_w
    if isinstance(expr, MatchExpr):
        if not expr.arms:
            raise TransitionLoweringError("empty match expression")
        subj_t = _expression_type(
            expr.expr, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
        )
        adt = adts.get(subj_t) if adts else None
        from skylang.loom.ast.nodes import ConstructorPattern, VarPattern

        arm_types: list[str] = []
        for arm in expr.arms:
            arm_scope = dict(params)
            if isinstance(arm.pattern, ConstructorPattern) and adt is not None:
                vdef = next((v for v in adt.variants if v.name == arm.pattern.name), None)
                if vdef is not None:
                    for p_arg, fld in zip(arm.pattern.args, vdef.fields):
                        if isinstance(p_arg, VarPattern):
                            arm_scope[p_arg.name] = fld.type_name
            arm_types.append(
                _expression_type(
                    arm.body, arm_scope, bindings, entities, enum_values, records, forge_sigs, principals, refinements, adts, allow_old=allow_old
                )
            )
        return arm_types[0]
    if isinstance(expr, BinaryExpr):
        left = _expression_type(
            expr.left, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, allow_old=allow_old
        )
        right = _expression_type(
            expr.right, params, bindings, entities, enum_values, records, forge_sigs, principals, refinements, allow_old=allow_old
        )
        if expr.op in {"&&", "||", "==>"}:
            if left != "Bool" or right != "Bool":
                raise TransitionLoweringError(
                    f"operator {expr.op!r} requires Bool operands, got {left} and {right}"
                )
            return "Bool"
        left = _resolve_base_type(left, refinements)
        right = _resolve_base_type(right, refinements)
        left = _widen_zero(expr.left, left, right)
        right = _widen_zero(expr.right, right, left)
        try:
            if expr.op in {">=", "<=", ">", "<"}:
                if left == "Timestamp" and right == "Timestamp":
                    return "Bool"
                comparison_operands(left, right)
                return "Bool"
            if expr.op in {"==", "!="}:
                if {left, right} <= NUMERIC_TYPES:
                    comparison_operands(left, right)
                elif _unwrap_optional(left) is not None or _unwrap_optional(right) is not None:
                    if left != right and "Optional<None>" not in {left, right}:
                        raise TransitionLoweringError(
                            f"cannot compare {left} and {right}"
                        )
                elif (
                    (_unwrap_ref(left) is not None and right == "UUID")
                    or (_unwrap_ref(right) is not None and left == "UUID")
                    or (_unwrap_ref(left) is not None and _unwrap_ref(right) is not None and left == right)
                ):
                    pass
                elif left != right:
                    raise TransitionLoweringError(
                        f"cannot compare {left} and {right}"
                    )
                return "Bool"
            if expr.op in {"+", "-", "*", "/", "%"}:
                return arithmetic_result(expr.op, left, right)
        except NumericDomainError as exc:
            raise TransitionLoweringError(
                f"{expression_to_source(expr)}: {exc}"
            ) from exc
        raise TransitionLoweringError(f"unsupported expression operator {expr.op}")
    raise TransitionLoweringError(f"opaque expression node {type(expr).__name__}")


def _resolve_base_type(type_name: str, refinements: Dict[str, Any] | None = None) -> str:
    if not refinements:
        return type_name
    if type_name in refinements:
        return refinements[type_name].base_type
    opt_inner = _unwrap_optional(type_name)
    if opt_inner is not None and opt_inner in refinements:
        return f"Optional<{refinements[opt_inner].base_type}>"
    list_info = _unwrap_list(type_name)
    if list_info is not None and list_info[0] in refinements:
        return f"List<{refinements[list_info[0]].base_type}, {list_info[1]}>"
    return type_name


def _compatible(
    expected: str,
    actual: str,
    value: Expression | None = None,
    refinements: Dict[str, Any] | None = None,
) -> bool:
    """Whether a value of type ``actual`` may stand where ``expected`` is declared.

    Currency no longer silently absorbs Int: under a scaled representation an
    integer would land in minor units, so ``price = 5`` would mean five cents.
    Only literal zero is scale-neutral enough to cross the boundary.
    """
    expected = _resolve_base_type(expected, refinements)
    actual = _resolve_base_type(actual, refinements)
    if expected == actual:
        return True
    if (_unwrap_ref(expected) is not None and actual == "UUID") or (
        expected == "UUID" and _unwrap_ref(actual) is not None
    ):
        return True
    # Int values always fit in the Quantity domain (safe-integer ⊇ int4).
    if expected == "Quantity" and actual == "Int":
        return True
    if expected == "Currency" and actual == "Int":
        return value is not None and _is_scale_neutral_zero(value)
    exp_inner = _unwrap_optional(expected)
    if exp_inner is not None:
        if actual == "Optional<None>":
            return True
        act_inner = _unwrap_optional(actual)
        if act_inner is not None:
            inner_val = (
                value.args[0]
                if isinstance(value, CallExpr)
                and value.function == "some"
                and len(value.args) == 1
                else None
            )
            return _compatible(exp_inner, act_inner, inner_val)
    return False


def collect_system_enum_values(system: System) -> set[str]:
    """Collect Enum variant names declared anywhere in a system."""
    out: set[str] = set()

    def _add(item: Any) -> None:
        t = _unwrap_optional(item.type_name) or item.type_name
        if t == "Enum":
            out.update(item.type_args)

    for entity in system.entities:
        for declared in entity.fields:
            _add(declared)
    for p in getattr(system, "principals", []):
        for declared in p.fields:
            _add(declared)
    for rec in getattr(system, "records", []):
        for declared in rec.fields:
            _add(declared)
    for adt in getattr(system, "adts", []):
        for variant in adt.variants:
            for declared in variant.fields:
                _add(declared)
    for contract in system.contracts:
        for param in contract.params:
            _add(param)
    for abs_c in getattr(system, "abstract_contracts", []):
        for param in abs_c.params:
            _add(param)
    for query in getattr(system, "queries", []):
        for param in query.params:
            _add(param)
    return out


def expression_type_resolver(
    transition: "Transition",
    system: System,
    binding: str | None = None,
    *,
    extra_scope: Dict[str, str] | None = None,
    allow_old: bool = False,
):
    """Expose the lowering type rules so the proof model can size overflow bounds.

    An overflow obligation needs the declared result type of every arithmetic
    node, and lowering is the single place those rules live. Passing ``binding``
    brings that entity's fields into scope as bare names, matching how invariant
    expressions are encoded.
    """
    entities = {entity.name: entity for entity in system.entities}
    records = {record.name: record for record in getattr(system, "records", [])}
    principals = {p.name: p for p in getattr(system, "principals", [])}
    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    adts = {a.name: a for a in getattr(system, "adts", [])}
    forge_sigs = {
        f"{joint.name}.{fn.name}": fn
        for joint in getattr(system, "forge_joints", [])
        for fn in joint.functions
    }
    for fd in getattr(system, "fabric_decls", []):
        for fn in fd.functions:
            forge_sigs.setdefault(f"{fd.name}.{fn.name}", fn)
    enum_values = collect_system_enum_values(system)
    scope = dict(transition.params)
    scope.update(transition.local_types)
    eff_bindings = dict(transition.bindings)
    if extra_scope:
        scope.update(extra_scope)
        for k in extra_scope:
            eff_bindings.pop(k, None)
    if binding is not None:
        entity_name = transition.bindings.get(binding)
        if entity_name is not None:
            scope["row"] = entity_name
            eff_bindings.pop("row", None)
            for declared in entities[entity_name].fields:
                scope[declared.name] = declared.type_name

    def resolve(expr: Expression) -> str:
        return _expression_type(
            expr,
            scope,
            eff_bindings,
            entities,
            enum_values,
            records,
            forge_sigs,
            principals,
            refinements,
            adts,
            allow_old=allow_old,
        )

    return resolve


def _collect_expr_names(expr: Expression) -> set[str]:
    if isinstance(expr, NameExpr):
        return {expr.name}
    if isinstance(expr, UnaryExpr):
        return _collect_expr_names(expr.operand)
    if isinstance(expr, FieldExpr):
        return _collect_expr_names(expr.target)
    if isinstance(expr, BinaryExpr):
        return _collect_expr_names(expr.left) | _collect_expr_names(expr.right)
    if isinstance(expr, ArrayAccess):
        return _collect_expr_names(expr.array) | _collect_expr_names(expr.index)
    if isinstance(expr, QuantifierExpr):
        return _collect_expr_names(expr.collection) | (_collect_expr_names(expr.body) - {expr.var_name})
    if isinstance(expr, IfExpr):
        return (
            _collect_expr_names(expr.condition)
            | _collect_expr_names(expr.then_expr)
            | _collect_expr_names(expr.else_expr)
        )
    if isinstance(expr, CallExpr):
        out: set[str] = set()
        for a in expr.args:
            out |= _collect_expr_names(a)
        return out
    return set()


def _check_order_by(operation: WhereStatement, entity: Entity, refinements: dict, *, paged: bool) -> None:
    fields = {declared.name: declared for declared in entity.fields}
    indexes = [idx.fields for idx in entity.indexes]
    indexes.extend(uq.fields for uq in entity.uniques if uq.where is None)
    indexed = {name for index in indexes for name in index} | {"id"}
    for name, _ in operation.order_by:
        if name not in fields:
            raise TransitionLoweringError(
                f"order_by field {entity.name}.{name} is unknown; "
                f"hint: use a declared indexed field on {entity.name} in order_by"
            )
        if name not in indexed:
            raise TransitionLoweringError(
                f"order_by field {entity.name}.{name} is not indexed; "
                f"hint: declare index({name}) on {entity.name} or order by an indexed field"
            )
        if paged:
            declared = fields[name].type_name
            base = _resolve_base_type(_unwrap_optional(declared) or declared, refinements)
            if base not in {"Int", "Quantity", "Currency", "Bool", "Timestamp", "UUID", "String", "Text", "Email", "Enum"} and not _unwrap_ref(base):
                raise TransitionLoweringError(
                    f"order_by field {entity.name}.{name} cannot be encoded as a cursor key; "
                    "hint: use an indexed scalar field"
                )
    last = operation.order_by[-1][0]
    if last != "id" and (
        _unwrap_optional(fields[last].type_name) is not None
        or not any(uq.fields == [last] and uq.where is None for uq in entity.uniques)
    ):
        raise TransitionLoweringError(
            f"last order_by field {entity.name}.{last} must be unique and non-null; "
            "hint: append the primary key (id asc) or use a non-optional field with an unconditional single-field unique constraint"
        )


def _return_values(ops: List[Statement]):
    for op in ops:
        if isinstance(op, ReturnStatement):
            yield op.value
        elif isinstance(op, IfStatement):
            yield from _return_values(op.then_body)
            yield from _return_values(op.else_body)
        elif isinstance(op, (ForStatement, WhileStatement)):
            yield from _return_values(op.body)


def _aggregate_type(operation: AggregateStatement, entity: Entity, return_type: str, records: dict, refinements: dict) -> str:
    fields = {declared.name: declared for declared in entity.fields}
    for field_name in (operation.field, operation.group_by):
        if field_name is not None and field_name not in fields:
            raise TransitionLoweringError(f"unknown field {entity.name}.{field_name} in Db.{operation.method}")
    number_type = "Int"
    if operation.field is not None:
        field_type = fields[operation.field].type_name
        number_type = _resolve_base_type(_unwrap_optional(field_type) or field_type, refinements)
        if number_type not in NUMERIC_TYPES:
            raise TransitionLoweringError(f"Db.{operation.method} requires a numeric field, got {entity.name}.{operation.field}: {field_type}")
    if operation.method in {"min", "max"}:
        return f"Optional<{number_type}>"
    if operation.group_by is None:
        return "Quantity" if number_type == "Int" and return_type == "Quantity" else number_type

    key = fields[operation.group_by]
    key_type = _resolve_base_type(_unwrap_optional(key.type_name) or key.type_name, refinements)
    if key_type not in NUMERIC_TYPES | {"String", "Text", "Bool", "Enum", "Email", "UUID", "Timestamp"} and not _unwrap_ref(key_type):
        raise TransitionLoweringError(f"Db.group requires a scalar key, got {entity.name}.{key.name}: {key.type_name}")
    list_type = _unwrap_list(return_type)
    if not list_type or list_type[0] not in records or list_type[1] != operation.limit:
        raise TransitionLoweringError("Db.group requires a List<Record, N> query return type with N equal to its limit")
    group_fields = {declared.name: declared for declared in records[list_type[0]].fields}
    key_wire_type = (
        "UUID" if _unwrap_ref(key.type_name)
        else "Optional<UUID>" if (inner := _unwrap_optional(key.type_name)) and _unwrap_ref(inner)
        else key.type_name
    )
    key_matches = (
        (group_fields.get("key") is not None and group_fields["key"].type_name == key.type_name and group_fields["key"].type_args == key.type_args)
        or (group_fields.get("key") is not None and key_wire_type != key.type_name and group_fields["key"].type_name == key_wire_type)
    )
    if (
        group_fields.keys() != {"key", "count", "sum"}
        or not key_matches
        or group_fields["count"].type_name not in {"Int", "Quantity"}
        or not _compatible(group_fields["sum"].type_name, number_type)
    ):
        expected_key = f"{key_wire_type} (or {key.type_name})" if key_wire_type != key.type_name else key.type_name
        raise TransitionLoweringError(
            f"Db.group record {list_type[0]} requires key: {expected_key}, count: Int or Quantity, and sum: {number_type}"
        )
    return return_type


def _lower_system_execs(system: System, *, is_query: bool) -> List[Transition]:
    entities = {entity.name: entity for entity in system.entities}
    records = {record.name: record for record in getattr(system, "records", [])}
    principals = {p.name: p for p in getattr(system, "principals", [])}
    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    adts = {a.name: a for a in getattr(system, "adts", [])}
    forge_sigs = {
        f"{joint.name}.{fn.name}": fn
        for joint in getattr(system, "forge_joints", [])
        for fn in joint.functions
    }
    for fd in getattr(system, "fabric_decls", []):
        for fn in fd.functions:
            forge_sigs.setdefault(f"{fd.name}.{fn.name}", fn)
    stores = {store.name: store for store in system.stores}
    streams = {stream.name: stream for stream in system.streams}
    enum_values = collect_system_enum_values(system)
    lowered: List[Transition] = []

    decls = getattr(system, "queries", []) if is_query else system.contracts
    for contract in decls:
        principal_hits = [
            (param.name, param.type_name)
            for param in contract.params
            if param.type_name in principals
        ]
        transition = Transition(
            system=system.name,
            contract=contract.name,
            params={param.name: param.type_name for param in contract.params},
            operations=list(contract.body),
            guarantees=(["ReadOnly"] if is_query else list(contract.guarantees)),
            idempotency_param=(None if is_query else contract.idempotency),
            modifiers=([] if is_query else list(contract.modifiers)),
            principal_param=(principal_hits[0] if principal_hits else None),
            is_query=is_query,
            return_type=(getattr(contract, "return_type", "") if is_query else ""),
            ensures_exprs=list(getattr(contract, "ensures", [])),
            param_type_args={param.name: list(param.type_args) for param in contract.params if param.type_args},
        )
        page = _unwrap_page(transition.return_type)
        if page:
            returned = {value.name if isinstance(value, NameExpr) else None for value in _return_values(contract.body)}
            page_read = next((
                op for op in contract.body
                if isinstance(op, WhereStatement) and op.entity == page[0] and returned == {op.binding}
            ), None)
            if not page_read or not page_read.order_by:
                raise TransitionLoweringError(
                    f"{contract.name}: {transition.return_type} must return one ordered Db.where binding; "
                    f"hint: read {page[0]} with order_by: [id asc] and return that binding on every path"
                )
            transition.query_page_binding = page_read.binding
        dirty: set[str] = set()
        saved: set[str] = set()
        emitted_effects: set[str] = set()
        top_scope = dict(transition.params)
        top_locals: set[str] = set()

        def lower_block(
            ops: List[Statement],
            scope: Dict[str, str],
            locals_set: set[str],
            *,
            in_branch: bool,
            in_loop: bool,
        ) -> None:
            for operation in ops:
                if isinstance(operation, LookupStatement):
                    if in_branch or in_loop:
                        raise TransitionLoweringError(
                            f"{contract.name}: store lookup is not allowed inside control flow blocks"
                        )
                    store = stores.get(operation.store)
                    entity = entities.get(operation.entity)
                    if store is None or entity is None or operation.entity not in store.entities:
                        raise TransitionLoweringError(
                            f"{contract.name}: invalid lookup {operation.store}.{operation.entity}"
                        )
                    if operation.binding in transition.bindings or operation.binding in scope:
                        raise TransitionLoweringError(
                            f"{contract.name}: duplicate binding {operation.binding}"
                        )
                    transition.bindings[operation.binding] = operation.entity
                    key_field = next(
                        (declared for declared in entity.fields if declared.name == "id"),
                        None,
                    )
                    key_type = _expression_type(
                        operation.key,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                    )
                    if key_field is None or not _compatible(
                        key_field.type_name, key_type, operation.key
                    ):
                        raise TransitionLoweringError(
                            f"{contract.name}: lookup key type {key_type} does not match "
                            f"{operation.entity}.id"
                        )
                    transition.reads.append(
                        ResourceAccess(operation.store, operation.entity, operation.binding)
                    )
                    transition.preconditions.extend(
                        f"{operation.binding}: {expression_to_source(inv.expression)}"
                        for inv in entity.invariants
                    )
                elif isinstance(operation, AggregateStatement):
                    store = stores.get(operation.store)
                    entity = entities.get(operation.entity)
                    method = f"{operation.store}.{operation.method}"
                    if store is None or entity is None or operation.entity not in store.entities:
                        raise TransitionLoweringError(f"{contract.name}: invalid aggregate {method}({operation.entity})")
                    if operation.binding in scope or operation.binding in transition.bindings:
                        raise TransitionLoweringError(f"{contract.name}: duplicate binding {operation.binding}")
                    if transition.principal_param is None:
                        raise TransitionLoweringError(f"{contract.name}: {method}({entity.name}) requires a principal parameter")
                    if not any(
                        pol.entity == entity.name and pol.field_name is None and pol.action in (None, "read")
                        for pol in system.policies
                    ):
                        raise TransitionLoweringError(f"{contract.name}: {method}({entity.name}) requires a read policy")
                    pred_type = _expression_type(
                        operation.predicate, {**scope, operation.row_var: entity.name},
                        {k: v for k, v in transition.bindings.items() if k != operation.row_var},
                        entities, enum_values, records, forge_sigs, principals, refinements, adts,
                    )
                    if pred_type != "Bool":
                        raise TransitionLoweringError(f"{contract.name}: aggregate predicate must be Bool, got {pred_type}")
                    result_type = _aggregate_type(operation, entity, transition.return_type, records, refinements)
                    scope[operation.binding] = result_type
                    locals_set.add(operation.binding)
                    transition.local_types[operation.binding] = result_type
                    transition.reads.append(ResourceAccess(operation.store, entity.name, operation.binding, "__aggregate__"))
                elif isinstance(operation, WhereStatement):
                    if in_branch or in_loop:
                        raise TransitionLoweringError(
                            f"{contract.name}: store where query is not allowed inside control flow blocks; "
                            "hint: move Db.where(...) to the top level of the contract or query body"
                        )
                    store = stores.get(operation.store)
                    entity = entities.get(operation.entity)
                    if store is None or entity is None or operation.entity not in store.entities:
                        raise TransitionLoweringError(
                            f"{contract.name}: invalid where query {operation.store}.{operation.entity}"
                        )
                    if operation.binding in scope or operation.binding in transition.bindings:
                        raise TransitionLoweringError(
                            f"{contract.name}: duplicate binding {operation.binding}"
                        )
                    paged = operation.binding == transition.query_page_binding
                    if operation.limit is None and not paged:
                        raise TransitionLoweringError(
                            f"{contract.name}: Db.where requires a limit; hint: add limit: N in 1..32"
                        )
                    max_limit = page[1] if paged and page else 32
                    if operation.limit is not None and not 1 <= operation.limit <= max_limit:
                        raise TransitionLoweringError(
                            f"{contract.name}: where limit {operation.limit} must be in 1..{max_limit}"
                        )
                    if operation.order_by:
                        if not is_query:
                            raise TransitionLoweringError(
                                f"{contract.name}: Db.where order_by requires a query; "
                                "hint: move the ordered read into a query declaration"
                            )
                        _check_order_by(operation, entity, refinements, paged=paged)
                    if operation.includes:
                        if not is_query:
                            raise TransitionLoweringError(
                                f"{contract.name}: Db.where include requires a query; "
                                "hint: move the joined read into a query declaration"
                            )
                        fields = {declared.name: declared.type_name for declared in entity.fields}
                        if {"included", "Included"} & fields.keys():
                            raise TransitionLoweringError(
                                f"{contract.name}: {entity.name} has a field that conflicts with the included response property; "
                                "hint: rename the included field on the entity"
                            )
                        joins = []
                        for name in dict.fromkeys(operation.includes):
                            declared_type = fields.get(name, "")
                            target = _unwrap_ref(_unwrap_optional(declared_type) or declared_type)
                            if target is None or target not in entities:
                                reason = "is unknown" if name not in fields else "is not an FK"
                                raise TransitionLoweringError(
                                    f"{contract.name}: include field {entity.name}.{name} {reason}; "
                                    f"hint: use a declared ref<Target> field on {entity.name} in include: [field]"
                                )
                            policies = tuple(
                                pol for pol in system.policies
                                if pol.entity == target and pol.field_name is None and pol.action in (None, "read")
                            )
                            if policies and transition.principal_param is None:
                                raise TransitionLoweringError(
                                    f"{contract.name}: including {target} requires a principal parameter; "
                                    f"hint: add a principal parameter to {contract.name} to evaluate {target} read policies"
                                )
                            if policies:
                                _, principal_type = transition.principal_param
                                for pol in policies:
                                    policy_type = _expression_type(
                                        pol.expression, {"actor": principal_type, "row": target}, {},
                                        entities, enum_values, records, forge_sigs, principals, refinements, adts,
                                    )
                                    if policy_type != "Bool":
                                        raise TransitionLoweringError(
                                            f"{contract.name}: read policy {pol.name} must be Bool, got {policy_type}"
                                        )
                            joins.append(QueryInclude(name, target, policies))
                        transition.query_includes[operation.binding] = joins
                    pred_scope = dict(scope)
                    pred_scope[operation.row_var] = operation.entity
                    pred_type = _expression_type(
                        operation.predicate,
                        pred_scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                    )
                    if pred_type != "Bool":
                        raise TransitionLoweringError(
                            f"{contract.name}: where predicate must be Bool, got {pred_type}"
                        )
                    bound = page[1] if paged else operation.limit
                    list_type = f"List<{operation.entity},{bound}>"
                    scope[operation.binding] = list_type
                    locals_set.add(operation.binding)
                    transition.local_types[operation.binding] = list_type
                    transition.reads.append(
                        ResourceAccess(operation.store, operation.entity, operation.binding, "__where__")
                    )
                elif isinstance(operation, ReturnStatement):
                    if not is_query:
                        raise TransitionLoweringError(
                            f"{contract.name}: return statement is only allowed in query declarations"
                        )
                    ret_val_t = _expression_type(
                        operation.value,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                    )
                    if page:
                        continue  # The returned read binding was checked above.
                    ret_w = _widen_zero(operation.value, ret_val_t, transition.return_type)
                    if not _compatible(transition.return_type, ret_w, operation.value):
                        raise TransitionLoweringError(
                            f"{contract.name}: return type {ret_val_t} does not match declared {transition.return_type}"
                        )
                elif isinstance(operation, OutcomeStatement):
                    continue
                elif isinstance(operation, EnsureStatement):
                    condition_type = _expression_type(
                        operation.condition,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                        refinements,
                    )
                    if condition_type != "Bool":
                        raise TransitionLoweringError(
                            f"{contract.name}: ensure condition must be Bool"
                        )
                    if not in_branch and not in_loop:
                        transition.guards.append(operation.condition)
                elif isinstance(operation, LetStatement):
                    if operation.binding in scope or operation.binding in transition.bindings:
                        raise TransitionLoweringError(
                            f"{contract.name}: duplicate binding {operation.binding}"
                        )
                    val_type = _expression_type(
                        operation.value,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                        refinements,
                        adts,
                    )
                    if operation.type_ref is not None:
                        if not _compatible(operation.type_ref, val_type, operation.value, refinements):
                            raise TransitionLoweringError(
                                f"{contract.name}: let {operation.binding}:{operation.type_ref} "
                                f"cannot be initialized from {val_type}"
                            )
                        bound_type = operation.type_ref
                    else:
                        if val_type == "Optional<None>":
                            raise TransitionLoweringError(
                                f"{contract.name}: let {operation.binding} = none requires an explicit type annotation"
                            )
                        bound_type = val_type
                    scope[operation.binding] = bound_type
                    locals_set.add(operation.binding)
                    transition.local_types[operation.binding] = bound_type
                elif isinstance(operation, SetStatement):
                    if operation.target not in locals_set:
                        raise TransitionLoweringError(
                            f"{contract.name}: set requires a declared local binding, got {operation.target!r}; "
                            "hint: declare locals with 'let x = ...' before 'set x = ...', "
                            "or mutate entity fields directly as 'row.field = ...'"
                        )
                    target_type = scope[operation.target]
                    value_type = _expression_type(
                        operation.value,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                        refinements,
                    )
                    if operation.op == "=":
                        if not _compatible(target_type, value_type, operation.value, refinements):
                            raise TransitionLoweringError(
                                f"{contract.name}: cannot set {operation.target}:{target_type} to {value_type}"
                            )
                    elif operation.op in {"+=", "-="}:
                        try:
                            target_base = _resolve_base_type(target_type, refinements)
                            val_base = _resolve_base_type(value_type, refinements)
                            rhs = _widen_zero(operation.value, val_base, target_base)
                            res_type = arithmetic_result(operation.op[0], target_base, rhs)
                        except NumericDomainError as exc:
                            raise TransitionLoweringError(
                                f"{contract.name}: invalid set {operation.target} {operation.op}: {exc}"
                            ) from exc
                        if not _compatible(target_type, res_type, refinements=refinements):
                            raise TransitionLoweringError(
                                f"{contract.name}: cannot apply {operation.op} of {value_type} to {operation.target}:{target_type}"
                            )
                    else:
                        raise TransitionLoweringError(
                            f"{contract.name}: unsupported set operator {operation.op!r}"
                        )
                elif isinstance(operation, AssignmentStatement):
                    binding = _name(operation.target.target, "assignment")
                    if binding in saved:
                        raise TransitionLoweringError(
                            f"{contract.name}: cannot mutate binding {binding} after save"
                        )
                    entity_name = transition.bindings.get(binding)
                    entity = entities.get(entity_name or "")
                    if entity is None or not any(
                        declared.name == operation.target.field for declared in entity.fields
                    ):
                        raise TransitionLoweringError(
                            f"{contract.name}: assignment to unknown field "
                            f"{binding}.{operation.target.field}"
                        )
                    target_type = next(
                        declared.type_name
                        for declared in entity.fields
                        if declared.name == operation.target.field
                    )
                    value_type = _expression_type(
                        operation.value,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                        refinements,
                    )
                    if operation.op == "=":
                        if not _compatible(target_type, value_type, operation.value, refinements):
                            raise TransitionLoweringError(
                                f"{contract.name}: cannot assign {value_type} to "
                                f"{binding}.{operation.target.field}:{target_type}"
                            )
                    elif operation.op in {"+=", "-="}:
                        try:
                            target_base = _resolve_base_type(target_type, refinements)
                            val_base = _resolve_base_type(value_type, refinements)
                            rhs = _widen_zero(operation.value, val_base, target_base)
                            res_type = arithmetic_result(operation.op[0], target_base, rhs)
                        except NumericDomainError as exc:
                            raise TransitionLoweringError(
                                f"{contract.name}: invalid assignment {binding}.{operation.target.field} {operation.op}: {exc}"
                            ) from exc
                        if not _compatible(target_type, res_type, refinements=refinements):
                            raise TransitionLoweringError(
                                f"{contract.name}: cannot apply {operation.op} of {value_type} to "
                                f"{binding}.{operation.target.field}:{target_type}"
                            )
                    transition.writes.append(
                        ResourceAccess("", entity.name, binding, operation.target.field)
                    )
                    dirty.add(binding)
                elif isinstance(operation, IfStatement):
                    cond_type = _expression_type(
                        operation.condition,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                    )
                    if cond_type != "Bool":
                        raise TransitionLoweringError(
                            f"{contract.name}: if condition must be Bool, got {cond_type}"
                        )
                    lower_block(
                        operation.then_body,
                        dict(scope),
                        set(locals_set),
                        in_branch=True,
                        in_loop=in_loop,
                    )
                    lower_block(
                        operation.else_body,
                        dict(scope),
                        set(locals_set),
                        in_branch=True,
                        in_loop=in_loop,
                    )
                elif isinstance(operation, ForStatement):
                    iter_type = _expression_type(
                        operation.iterable,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                    )
                    unwrapped = _unwrap_list(iter_type)
                    if unwrapped is None:
                        raise TransitionLoweringError(
                            f"{contract.name}: for loop requires List<T, N>, got {iter_type}"
                        )
                    if operation.binding in scope or operation.binding in transition.bindings:
                        raise TransitionLoweringError(
                            f"{contract.name}: duplicate loop binding {operation.binding}"
                        )
                    elem_type, _bound = unwrapped
                    loop_scope = dict(scope)
                    loop_scope[operation.binding] = elem_type
                    lower_block(
                        operation.body,
                        loop_scope,
                        set(locals_set),
                        in_branch=in_branch,
                        in_loop=True,
                    )
                elif isinstance(operation, WhileStatement):
                    cond_t = _expression_type(
                        operation.condition,
                        scope,
                        transition.bindings,
                        entities,
                        enum_values,
                        records,
                        forge_sigs,
                        principals,
                        refinements,
                    )
                    if cond_t != "Bool":
                        raise TransitionLoweringError(
                            f"{contract.name}: while condition must be Bool, got {cond_t}"
                        )
                    for iv in operation.invariants:
                        iv_t = _expression_type(
                            iv,
                            scope,
                            transition.bindings,
                            entities,
                            enum_values,
                            records,
                            forge_sigs,
                            principals,
                            refinements,
                        )
                        if iv_t != "Bool":
                            raise TransitionLoweringError(
                                f"{contract.name}: while invariant must be Bool, got {iv_t}"
                            )
                    if operation.decreases is not None:
                        dec_t = _expression_type(
                            operation.decreases,
                            scope,
                            transition.bindings,
                            entities,
                            enum_values,
                            records,
                            forge_sigs,
                            principals,
                            refinements,
                        )
                        if dec_t not in {"Int", "Quantity", "Currency"}:
                            raise TransitionLoweringError(
                                f"{contract.name}: while decreases must be integer, got {dec_t}"
                            )
                    lower_block(
                        operation.body,
                        dict(scope),
                        set(locals_set),
                        in_branch=in_branch,
                        in_loop=True,
                    )
                elif isinstance(operation, ConstructStatement):
                    if in_branch or in_loop:
                        raise TransitionLoweringError(
                            f"{contract.name}: entity construction is not allowed inside control flow blocks; "
                            "hint: construct entities at the top level of the contract body"
                        )
                    entity = entities.get(operation.entity)
                    if entity is None:
                        raise TransitionLoweringError(
                            f"{contract.name}: constructs unknown entity {operation.entity}"
                        )
                    expected = {declared.name for declared in entity.fields}
                    if set(operation.fields) != expected:
                        missing = sorted(expected - set(operation.fields))
                        extra = sorted(set(operation.fields) - expected)
                        raise TransitionLoweringError(
                            f"{contract.name}: {operation.entity} constructor fields "
                            f"missing={missing} extra={extra}"
                        )
                    for declared in entity.fields:
                        actual = _expression_type(
                            operation.fields[declared.name],
                            scope,
                            transition.bindings,
                            entities,
                            enum_values,
                            records,
                            forge_sigs,
                            principals,
                            refinements,
                        )
                        if not _compatible(
                            declared.type_name, actual, operation.fields[declared.name], refinements
                        ):
                            raise TransitionLoweringError(
                                f"{contract.name}: constructor field "
                                f"{operation.entity}.{declared.name} expects "
                                f"{declared.type_name}, got {actual}"
                            )
                    if operation.binding in transition.bindings or operation.binding in scope:
                        raise TransitionLoweringError(
                            f"{contract.name}: duplicate binding {operation.binding}"
                        )
                    transition.bindings[operation.binding] = operation.entity
                    transition.creates.append(
                        ResourceAccess("", operation.entity, operation.binding)
                    )
                    dirty.add(operation.binding)
                    transition.postconditions.extend(
                        f"{operation.binding}: {expression_to_source(inv.expression)}"
                        for inv in entity.invariants
                    )
                elif isinstance(operation, SaveStatement):
                    if in_branch or in_loop:
                        raise TransitionLoweringError(
                            f"{contract.name}: store save is not allowed inside control flow blocks; "
                            "hint: move Db.save(...) to the top level of the contract body after the if/else or loop"
                        )
                    store = stores.get(operation.store)
                    if store is None:
                        raise TransitionLoweringError(
                            f"{contract.name}: save to unknown store {operation.store}"
                        )
                    for value in operation.values:
                        binding = _name(value, "save")
                        if binding in saved:
                            raise TransitionLoweringError(
                                f"{contract.name}: duplicate save of binding {binding}"
                            )
                        entity_name = transition.bindings.get(binding)
                        if entity_name is None or entity_name not in store.entities:
                            raise TransitionLoweringError(
                                f"{contract.name}: cannot save {binding} to {operation.store}"
                            )
                        if binding not in dirty:
                            raise TransitionLoweringError(
                                f"{contract.name}: save of unmodified binding {binding}"
                            )
                        saved.add(binding)
                elif isinstance(operation, DeleteStatement):
                    if in_branch or in_loop:
                        raise TransitionLoweringError(
                            f"{contract.name}: store delete is not allowed inside control flow blocks; "
                            "hint: move Db.delete(...) to the top level of the contract body"
                        )
                    store = stores.get(operation.store)
                    if store is None:
                        raise TransitionLoweringError(
                            f"{contract.name}: delete from unknown store {operation.store}"
                        )
                    for value in operation.values:
                        binding = _name(value, "delete")
                        entity_name = transition.bindings.get(binding)
                        if entity_name is None or entity_name not in store.entities:
                            raise TransitionLoweringError(
                                f"{contract.name}: cannot delete {binding} from {operation.store}"
                            )
                        transition.writes.append(
                            ResourceAccess(operation.store, entity_name, binding)
                        )
                elif isinstance(operation, EmitStatement):
                    if in_branch or in_loop:
                        raise TransitionLoweringError(
                            f"{contract.name}: stream emit is not allowed inside control flow blocks; "
                            "hint: move stream emit to the top level of the contract body"
                        )
                    stream = streams.get(operation.stream)
                    binding = _name(operation.value, "emit")
                    entity_name = transition.bindings.get(binding)
                    if stream is None or entity_name != stream.payload:
                        raise TransitionLoweringError(
                            f"{contract.name}: invalid emit {operation.stream}({binding})"
                        )
                    if binding in dirty and binding not in saved:
                        raise TransitionLoweringError(
                            f"{contract.name}: emit of unsaved binding {binding}"
                        )
                    if operation.stream in emitted_effects:
                        raise TransitionLoweringError(
                            f"{contract.name}: duplicate emit to {operation.stream}"
                        )
                    emitted_effects.add(operation.stream)
                    transition.emits.append(
                        ResourceAccess(operation.stream, entity_name, binding)
                    )
                else:
                    raise TransitionLoweringError(
                        f"{contract.name}: opaque operation {type(operation).__name__}"
                    )

        def _definitely_returns(ops: List[Statement]) -> bool:
            for op in ops:
                if isinstance(op, ReturnStatement):
                    return True
                if isinstance(op, IfStatement) and op.else_body:
                    if _definitely_returns(op.then_body) and _definitely_returns(op.else_body):
                        return True
            return False

        lower_block(contract.body, top_scope, top_locals, in_branch=False, in_loop=False)
        if is_query and not _definitely_returns(contract.body):
            raise TransitionLoweringError(
                f"{contract.name}: query must return a value on all execution paths"
            )
        ens_scope = dict(top_scope)
        if is_query:
            ens_scope["result"] = transition.return_type
        for ens in getattr(contract, "ensures", []):
            ens_t = _expression_type(
                ens,
                ens_scope,
                transition.bindings,
                entities,
                enum_values,
                records,
                forge_sigs,
                principals,
                refinements,
                adts,
                allow_old=(not is_query),
            )
            if ens_t != "Bool":
                raise TransitionLoweringError(
                    f"{contract.name}: ensures clause must be Bool, got {ens_t}"
                )
        unsaved = sorted(dirty - saved)
        if unsaved:
            raise TransitionLoweringError(
                f"{contract.name}: dirty bindings never saved: {', '.join(unsaved)}"
            )
        # Canonical deadlock-free lock ordering over independent top-level lookups
        if not is_query:
            indep_lookups: List[Tuple[str, str, str]] = []
            seen_non_param_bindings: set[str] = set()
            for op in contract.body:
                if isinstance(op, LookupStatement):
                    key_names = _collect_expr_names(op.key)
                    if not (key_names & seen_non_param_bindings):
                        indep_lookups.append(
                            (op.entity.lower() + "s", op.binding, expression_to_source(op.key))
                        )
                    seen_non_param_bindings.add(op.binding)
                elif isinstance(op, (WhereStatement, ConstructStatement, LetStatement)):
                    seen_non_param_bindings.add(op.binding)
            indep_lookups.sort(key=lambda item: (item[0], item[2], item[1]))
            transition.lock_order = indep_lookups
        lowered.append(transition)
    return lowered


def lower_system(system: System) -> List[Transition]:
    return _lower_system_execs(system, is_query=False)


def lower_queries(system: System) -> List[Transition]:
    return _lower_system_execs(system, is_query=True)


def lower_program(program: Program) -> TransitionProgram:
    result = TransitionProgram()
    for system in program.systems:
        result.transitions.extend(lower_system(system))
        result.queries.extend(lower_queries(system))
    return result
