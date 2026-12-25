"""Centralized, idempotent desugaring for Loom ergonomics features.

Runs before ``contract_ir(program)`` and ``resolve_program(program)`` so every
downstream phase (Contract IR, lowering, Z3 verification, emitters, E3) sees
only canonical Loom AST nodes with zero TCB or IR schema changes.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Dict, List, Optional, Sequence, Set, Tuple

from skylang.loom.ast.nodes import (
    AggregateStatement,
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ConstructStatement,
    EmitStatement,
    EnsureStatement,
    ErrorDecl,
    Expression,
    FieldExpr,
    ForStatement,
    GuardCall,
    GuardDecl,
    IfExpr,
    IfStatement,
    LetStatement,
    LiteralExpr,
    LookupStatement,
    MatchArm,
    MatchExpr,
    NameExpr,
    OutcomeStatement,
    PatchExpr,
    PatchStatement,
    Program,
    QuantifierExpr,
    ReturnStatement,
    SaveStatement,
    ScreenIf,
    SeamAssignStatement,
    SeamEnsureStatement,
    SeamIfStatement,
    SeamMatchArm,
    SeamMatchStatement,
    SeamWhileStatement,
    SetStatement,
    System,
    UnaryExpr,
    WhereStatement,
    WhileStatement,
)
from skylang.loom.semantics.resolution import ResolutionError

_FORBIDDEN_GUARD_STMTS = (
    SaveStatement,
    EmitStatement,
    AssignmentStatement,
    OutcomeStatement,
    ReturnStatement,
    PatchStatement,
)


def _error_map(system: System) -> Dict[str, ErrorDecl]:
    errors: Dict[str, ErrorDecl] = {}
    for err in getattr(system, "errors", []):
        if err.name in errors:
            raise ResolutionError(
                f"duplicate error declaration {err.name!r}",
                code="LXR001",
                span=err.span,
            )
        errors[err.name] = err
    return errors


def _resolve_reject_code(code: str, is_ident: bool, errors: Dict[str, ErrorDecl], span) -> str:
    if not is_ident:
        return code
    err = errors.get(code)
    if err is None:
        raise ResolutionError(
            f"undeclared error {code!r}",
            code="LXR002",
            span=span,
        )
    return err.code


def _resolve_errors_in_stmts(stmts: List, errors: Dict[str, ErrorDecl]) -> List:
    out: List = []
    for stmt in stmts:
        if isinstance(stmt, LookupStatement):
            if stmt.reject_is_ident:
                code = _resolve_reject_code(stmt.reject_code, True, errors, stmt.span)
                stmt = replace(stmt, reject_code=code, reject_is_ident=False)
        elif isinstance(stmt, EnsureStatement):
            if stmt.reject_is_ident:
                code = _resolve_reject_code(stmt.reject_code, True, errors, stmt.span)
                stmt = replace(stmt, reject_code=code, reject_is_ident=False)
        elif isinstance(stmt, SeamEnsureStatement):
            if stmt.reject_is_ident:
                code = _resolve_reject_code(stmt.reject_code, True, errors, stmt.span)
                stmt = replace(stmt, reject_code=code, reject_is_ident=False)
        elif isinstance(stmt, IfStatement):
            stmt = replace(
                stmt,
                then_body=_resolve_errors_in_stmts(stmt.then_body, errors),
                else_body=_resolve_errors_in_stmts(stmt.else_body, errors),
            )
        elif isinstance(stmt, ForStatement):
            stmt = replace(stmt, body=_resolve_errors_in_stmts(stmt.body, errors))
        elif isinstance(stmt, WhileStatement):
            stmt = replace(stmt, body=_resolve_errors_in_stmts(stmt.body, errors))
        elif isinstance(stmt, ScreenIf):
            stmt = replace(
                stmt,
                then_body=_resolve_errors_in_stmts(stmt.then_body, errors),
                else_body=_resolve_errors_in_stmts(stmt.else_body, errors),
            )
        elif isinstance(stmt, SeamIfStatement):
            stmt = replace(
                stmt,
                then_body=_resolve_errors_in_stmts(stmt.then_body, errors),
                else_body=_resolve_errors_in_stmts(stmt.else_body, errors),
            )
        elif isinstance(stmt, SeamWhileStatement):
            stmt = replace(stmt, body=_resolve_errors_in_stmts(stmt.body, errors))
        elif isinstance(stmt, SeamMatchStatement):
            new_arms = [
                SeamMatchArm(
                    pattern_kind=arm.pattern_kind,
                    name=arm.name,
                    bindings=arm.bindings,
                    body=_resolve_errors_in_stmts(arm.body, errors),
                    span=arm.span,
                )
                for arm in stmt.arms
            ]
            stmt = replace(stmt, arms=new_arms)
        out.append(stmt)
    return out


def _resolve_system_errors(system: System, errors: Dict[str, ErrorDecl]) -> None:
    for gd in getattr(system, "guards", []):
        gd.body = _resolve_errors_in_stmts(gd.body, errors)
    for contract in system.contracts:
        contract.body = _resolve_errors_in_stmts(contract.body, errors)
    for query in system.queries:
        query.body = _resolve_errors_in_stmts(query.body, errors)
    for screen in system.screens:
        for handler in screen.handlers:
            handler.body = _resolve_errors_in_stmts(handler.body, errors)
    for seam in system.seams:
        if seam.body:
            seam.body = _resolve_errors_in_stmts(seam.body, errors)
        if seam.on_stitch_body:
            seam.on_stitch_body = _resolve_errors_in_stmts(seam.on_stitch_body, errors)


def _subst_expr(expr: Expression, mapping: Dict[str, Expression]) -> Expression:
    if isinstance(expr, NameExpr):
        return mapping.get(expr.name, expr)
    if isinstance(expr, LiteralExpr):
        return expr
    if isinstance(expr, FieldExpr):
        return FieldExpr(_subst_expr(expr.target, mapping), expr.field, span=expr.span)
    if isinstance(expr, UnaryExpr):
        return UnaryExpr(expr.op, _subst_expr(expr.operand, mapping), span=expr.span)
    if isinstance(expr, BinaryExpr):
        return BinaryExpr(
            _subst_expr(expr.left, mapping),
            expr.op,
            _subst_expr(expr.right, mapping),
            span=expr.span,
        )
    if isinstance(expr, IfExpr):
        return IfExpr(
            _subst_expr(expr.condition, mapping),
            _subst_expr(expr.then_expr, mapping),
            _subst_expr(expr.else_expr, mapping),
            span=expr.span,
        )
    if isinstance(expr, ArrayAccess):
        return ArrayAccess(
            _subst_expr(expr.array, mapping),
            _subst_expr(expr.index, mapping),
            span=expr.span,
        )
    if isinstance(expr, CallExpr):
        return CallExpr(
            expr.function,
            [_subst_expr(a, mapping) for a in expr.args],
            span=expr.span,
        )
    if isinstance(expr, QuantifierExpr):
        inner = {k: v for k, v in mapping.items() if k != expr.var}
        return QuantifierExpr(
            kind=expr.kind,
            var=expr.var,
            collection=_subst_expr(expr.collection, mapping),
            body=_subst_expr(expr.body, inner),
            span=expr.span,
        )
    if isinstance(expr, MatchExpr):
        arms = []
        for arm in expr.arms:
            # Guard/body substitution keeps literal bindings intact when not shadowed.
            new_guard = _subst_expr(arm.guard, mapping) if arm.guard is not None else None
            new_body = _subst_expr(arm.body, mapping)
            arms.append(MatchArm(pattern=arm.pattern, guard=new_guard, body=new_body, span=arm.span))
        return MatchExpr(_subst_expr(expr.expr, mapping), arms, span=expr.span)
    if isinstance(expr, PatchExpr):
        return expr
    return expr


def _fresh_name(prefix: str, counter: List[int], base: str) -> str:
    counter[0] += 1
    return f"{prefix}_{counter[0]}_{base}"


def _rename_guard_stmts(
    stmts: Sequence,
    mapping: Dict[str, Expression],
    counter: List[int],
    guard_name: str,
) -> List:
    out: List = []
    local_map = dict(mapping)
    for stmt in stmts:
        if isinstance(stmt, LookupStatement):
            new_key = _subst_expr(stmt.key, local_map)
            fresh = _fresh_name("__guard", counter, stmt.binding)
            out.append(replace(stmt, binding=fresh, key=new_key))
            local_map[stmt.binding] = NameExpr(fresh, span=stmt.span)
        elif isinstance(stmt, WhereStatement):
            fresh_row = _fresh_name("__guard_row", counter, stmt.row_var)
            row_map = dict(local_map)
            row_map[stmt.row_var] = NameExpr(fresh_row, span=stmt.span)
            new_pred = _subst_expr(stmt.predicate, row_map)
            fresh = _fresh_name("__guard", counter, stmt.binding)
            out.append(replace(stmt, binding=fresh, row_var=fresh_row, predicate=new_pred))
            local_map[stmt.binding] = NameExpr(fresh, span=stmt.span)
        elif isinstance(stmt, AggregateStatement):
            fresh_row = _fresh_name("__guard_row", counter, stmt.row_var)
            row_map = dict(local_map)
            row_map[stmt.row_var] = NameExpr(fresh_row, span=stmt.span)
            new_pred = _subst_expr(stmt.predicate, row_map)
            fresh = _fresh_name("__guard", counter, stmt.binding)
            out.append(replace(stmt, binding=fresh, row_var=fresh_row, predicate=new_pred))
            local_map[stmt.binding] = NameExpr(fresh, span=stmt.span)
        elif isinstance(stmt, LetStatement):
            new_val = _subst_expr(stmt.value, local_map)
            fresh = _fresh_name("__guard", counter, stmt.binding)
            out.append(replace(stmt, binding=fresh, value=new_val))
            local_map[stmt.binding] = NameExpr(fresh, span=stmt.span)
        elif isinstance(stmt, ConstructStatement):
            new_fields = {k: _subst_expr(v, local_map) for k, v in stmt.fields.items()}
            fresh = _fresh_name("__guard", counter, stmt.binding)
            out.append(replace(stmt, binding=fresh, fields=new_fields))
            local_map[stmt.binding] = NameExpr(fresh, span=stmt.span)
        elif isinstance(stmt, EnsureStatement):
            out.append(replace(stmt, condition=_subst_expr(stmt.condition, local_map)))
        elif isinstance(stmt, SetStatement):
            new_val = _subst_expr(stmt.value, local_map)
            target_expr = local_map.get(stmt.target)
            target_name = target_expr.name if isinstance(target_expr, NameExpr) else stmt.target
            out.append(replace(stmt, target=target_name, value=new_val))
        elif isinstance(stmt, IfStatement):
            out.append(
                replace(
                    stmt,
                    condition=_subst_expr(stmt.condition, local_map),
                    then_body=_rename_guard_stmts(stmt.then_body, local_map, counter, guard_name),
                    else_body=_rename_guard_stmts(stmt.else_body, local_map, counter, guard_name),
                )
            )
        elif isinstance(stmt, ForStatement):
            new_iter = _subst_expr(stmt.iterable, local_map)
            fresh = _fresh_name("__guard", counter, stmt.binding)
            inner_map = dict(local_map)
            inner_map[stmt.binding] = NameExpr(fresh, span=stmt.span)
            out.append(
                replace(
                    stmt,
                    binding=fresh,
                    iterable=new_iter,
                    body=_rename_guard_stmts(stmt.body, inner_map, counter, guard_name),
                )
            )
        elif isinstance(stmt, WhileStatement):
            out.append(
                replace(
                    stmt,
                    condition=_subst_expr(stmt.condition, local_map),
                    invariants=[_subst_expr(inv, local_map) for inv in stmt.invariants],
                    decreases=_subst_expr(stmt.decreases, local_map) if stmt.decreases is not None else None,
                    body=_rename_guard_stmts(stmt.body, local_map, counter, guard_name),
                )
            )
        else:
            raise ResolutionError(
                f"statement {type(stmt).__name__} is not allowed in guard {guard_name!r}",
                code="LXR006",
                span=getattr(stmt, "span", None),
            )
    return out


def _validate_guard_body(stmts: Sequence, guard_name: str) -> None:
    for stmt in stmts:
        if isinstance(stmt, _FORBIDDEN_GUARD_STMTS):
            raise ResolutionError(
                f"guard {guard_name!r} cannot contain mutating or returning statement {type(stmt).__name__}",
                code="LXR006",
                span=getattr(stmt, "span", None),
            )
        if isinstance(stmt, IfStatement):
            _validate_guard_body(stmt.then_body, guard_name)
            _validate_guard_body(stmt.else_body, guard_name)
        elif isinstance(stmt, (ForStatement, WhileStatement)):
            _validate_guard_body(stmt.body, guard_name)


def _bind_guard_args(call: GuardCall, guard: GuardDecl) -> Dict[str, Expression]:
    param_names = [p.name for p in guard.params]
    bound: Dict[str, Expression] = {}
    if len(call.positional_args) > len(param_names):
        raise ResolutionError(
            f"guard {guard.name!r} expects {len(param_names)} argument(s), got {len(call.positional_args)}",
            code="LXR005",
            span=call.span,
        )
    for name, expr in zip(param_names, call.positional_args):
        bound[name] = expr
    for name, expr in call.named_args:
        if name not in param_names:
            raise ResolutionError(
                f"unknown argument {name!r} for guard {guard.name!r}",
                code="LXR005",
                span=call.span,
            )
        if name in bound:
            raise ResolutionError(
                f"duplicate argument {name!r} for guard {guard.name!r}",
                code="LXR005",
                span=call.span,
            )
        bound[name] = expr
    missing = [p for p in param_names if p not in bound]
    if missing:
        raise ResolutionError(
            f"missing argument(s) {', '.join(missing)} for guard {guard.name!r}",
            code="LXR005",
            span=call.span,
        )
    return bound


def _expand_guard_call(
    call: GuardCall,
    guards: Dict[str, GuardDecl],
    counter: List[int],
    stack: List[str],
    outer_mapping: Optional[Dict[str, Expression]] = None,
) -> List:
    guard = guards.get(call.name)
    if guard is None:
        raise ResolutionError(
            f"undeclared guard {call.name!r}",
            code="LXR002",
            span=call.span,
        )
    if call.name in stack:
        cycle = " -> ".join([*stack[stack.index(call.name):], call.name])
        raise ResolutionError(
            f"cyclic guard dependency: {cycle}",
            code="LXR005",
            span=call.span,
        )
    subst_call = call
    if outer_mapping:
        subst_call = GuardCall(
            name=call.name,
            positional_args=[_subst_expr(a, outer_mapping) for a in call.positional_args],
            named_args=[(k, _subst_expr(v, outer_mapping)) for k, v in call.named_args],
            span=call.span,
        )
    arg_map = _bind_guard_args(subst_call, guard)
    expanded: List = []
    next_stack = [*stack, call.name]
    for nested in guard.guards:
        expanded.extend(_expand_guard_call(nested, guards, counter, next_stack, outer_mapping=arg_map))
    expanded.extend(_rename_guard_stmts(guard.body, arg_map, counter, guard.name))
    return expanded


def _check_guard_cycles(guards: Dict[str, GuardDecl]) -> None:
    visiting: Set[str] = set()
    visited: Set[str] = set()

    def dfs(name: str, trail: List[str]) -> None:
        if name in visiting:
            cycle = " -> ".join([*trail[trail.index(name):], name])
            raise ResolutionError(
                f"cyclic guard dependency: {cycle}",
                code="LXR005",
                span=guards[name].span,
            )
        if name in visited:
            return
        visiting.add(name)
        gd = guards[name]
        for call in gd.guards:
            if call.name not in guards:
                raise ResolutionError(
                    f"undeclared guard {call.name!r}",
                    code="LXR002",
                    span=call.span,
                )
            dfs(call.name, [*trail, call.name])
        visiting.remove(name)
        visited.add(name)

    for name in guards:
        dfs(name, [name])


def _expand_system_guards(system: System) -> None:
    guards: Dict[str, GuardDecl] = {}
    for gd in getattr(system, "guards", []):
        if gd.name in guards:
            raise ResolutionError(
                f"duplicate guard declaration {gd.name!r}",
                code="LXR001",
                span=gd.span,
            )
        _validate_guard_body(gd.body, gd.name)
        guards[gd.name] = gd
    if guards:
        _check_guard_cycles(guards)
    counter = [0]
    for contract in system.contracts:
        uses = getattr(contract, "guards", None)
        if not uses:
            continue
        prefix: List = []
        for call in uses:
            prefix.extend(_expand_guard_call(call, guards, counter, []))
        contract.body = [*prefix, *contract.body]
        contract.guards = []
    for query in system.queries:
        uses = getattr(query, "guards", None)
        if not uses:
            continue
        prefix = []
        for call in uses:
            prefix.extend(_expand_guard_call(call, guards, counter, []))
        query.body = [*prefix, *query.body]
        query.guards = []


def desugar_ergonomics(program: Program) -> None:
    """Apply all Loom ergonomics desugaring passes in place (idempotent)."""
    if getattr(program, "_ergonomics_desugared", False):
        return
    for system in program.systems:
        errors = _error_map(system)
        _resolve_system_errors(system, errors)
        _expand_system_guards(system)
    setattr(program, "_ergonomics_desugared", True)
