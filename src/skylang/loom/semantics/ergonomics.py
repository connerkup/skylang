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
    DeleteStatement,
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
    Param,
    PatchExpr,
    PatchStatement,
    Program,
    QuantifierExpr,
    RetryPolicyDecl,
    ReturnStatement,
    SaveStatement,
    ScreenDecl,
    ScreenHandler,
    ScreenIf,
    ScreenRejectCase,
    ScreenSend,
    ScreenWhenBlock,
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
    WorkflowCallStep,
    WorkflowDecl,
    WorkflowIfStep,
    WorkflowStep,
)
from skylang.loom.semantics.resolution import ResolutionError

_FORBIDDEN_GUARD_STMTS = (
    SaveStatement,
    DeleteStatement,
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
        for case in getattr(screen, "reject_cases", []):
            case.body = _resolve_errors_in_stmts(case.body, errors)
        for block in getattr(screen, "when_blocks", []):
            _resolve_errors_in_when(block, errors)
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


def _resolve_errors_in_when(block: ScreenWhenBlock, errors: Dict[str, ErrorDecl]) -> None:
    for item in block.items:
        if isinstance(item, ScreenWhenBlock):
            _resolve_errors_in_when(item, errors)
        else:
            item.body = _resolve_errors_in_stmts(item.body, errors)


def _rename_screen_stmts(stmts: Sequence, mapping: Dict[str, Expression]) -> List:
    out: List = []
    for stmt in stmts:
        if isinstance(stmt, SeamAssignStatement):
            out.append(replace(stmt, value=_subst_expr(stmt.value, mapping)))
        elif isinstance(stmt, SeamEnsureStatement):
            out.append(replace(stmt, condition=_subst_expr(stmt.condition, mapping)))
        elif isinstance(stmt, ScreenIf):
            out.append(
                replace(
                    stmt,
                    condition=_subst_expr(stmt.condition, mapping),
                    then_body=_rename_screen_stmts(stmt.then_body, mapping),
                    else_body=_rename_screen_stmts(stmt.else_body, mapping),
                )
            )
        elif isinstance(stmt, ScreenSend):
            out.append(
                replace(
                    stmt,
                    args=[(name, _subst_expr(expr, mapping)) for name, expr in stmt.args],
                )
            )
        else:
            out.append(stmt)
    return out


def _collect_target_reject_codes(system: System) -> Dict[str, Set[str]]:
    def walk(stmts: Sequence, acc: Set[str]) -> None:
        for stmt in stmts:
            if isinstance(stmt, (LookupStatement, EnsureStatement)) and stmt.reject_code:
                acc.add(stmt.reject_code)
            elif isinstance(stmt, IfStatement):
                walk(stmt.then_body, acc)
                walk(stmt.else_body, acc)
            elif isinstance(stmt, (ForStatement, WhileStatement)):
                walk(stmt.body, acc)

    targets: Dict[str, Set[str]] = {}
    for contract in system.contracts:
        codes: Set[str] = set()
        walk(contract.body, codes)
        targets[contract.name] = codes
    for query in system.queries:
        codes = set()
        walk(query.body, codes)
        targets[query.name] = codes
    def walk_wf(steps: Sequence, acc: Set[str]) -> None:
        for st in steps:
            if isinstance(st, WorkflowIfStep):
                walk_wf(st.then_steps, acc)
                walk_wf(st.else_steps, acc)
            elif isinstance(st, WorkflowStep):
                acc.update(targets.get(st.contract, set()))
                for route in st.outcome_routes:
                    acc.update(targets.get(route.contract, set()))
            elif isinstance(st, WorkflowCallStep) and st.compensate_contract:
                acc.update(targets.get(st.compensate_contract, set()))

    for wf in getattr(system, "workflows", []):
        codes = {"WORKFLOW_FAILED"}
        walk_wf(wf.steps, codes)
        targets[wf.name] = codes
    return targets


def _desugar_screen_when_and_reject_cases(
    screen: ScreenDecl,
    errors: Dict[str, ErrorDecl],
    target_codes: Dict[str, Set[str]],
) -> None:
    when_blocks = getattr(screen, "when_blocks", None) or []
    reject_cases = list(getattr(screen, "reject_cases", None) or [])
    if not when_blocks and not reject_cases:
        return

    guarded_handlers: Dict[Tuple[str, str], List[Tuple[Expression, ScreenHandler]]] = {}
    all_reject_cases: List[Tuple[Optional[Expression], ScreenRejectCase]] = [
        (None, case) for case in reject_cases
    ]

    def flatten(block: ScreenWhenBlock, outer: Optional[Expression]) -> None:
        cond = (
            block.condition
            if outer is None
            else BinaryExpr(outer, "&&", block.condition, span=block.span)
        )
        for item in block.items:
            if isinstance(item, ScreenWhenBlock):
                flatten(item, cond)
            elif isinstance(item, ScreenRejectCase):
                all_reject_cases.append((cond, item))
            elif isinstance(item, ScreenHandler):
                guarded_handlers.setdefault((item.kind, item.name), []).append((cond, item))

    for block in when_blocks:
        flatten(block, None)

    # Group unguarded handlers by (kind, name) preserving declaration order.
    unguarded_by_key: Dict[Tuple[str, str], List[ScreenHandler]] = {}
    order: List[Tuple[str, str]] = []
    for handler in screen.handlers:
        key = (handler.kind, handler.name)
        if key not in unguarded_by_key:
            order.append(key)
        unguarded_by_key.setdefault(key, []).append(handler)
    for key in guarded_handlers:
        if key not in unguarded_by_key:
            order.append(key)

    merged_handlers: List[ScreenHandler] = []
    for key in order:
        unguarded = unguarded_by_key.get(key, [])
        guarded = guarded_handlers.get(key, [])
        if not guarded:
            merged_handlers.extend(unguarded)
            continue
        # Leave duplicate unguarded handlers alone so resolve_screens emits LXU101/LXU103.
        if len(unguarded) > 1:
            merged_handlers.extend(unguarded)
            continue

        fallback = unguarded[0] if unguarded else None
        canonical = fallback if fallback is not None else guarded[0][1]
        canon_params = list(canonical.params)
        for _cond, arm in guarded:
            if len(arm.params) != len(canon_params):
                raise ResolutionError(
                    f"handler for {arm.name!r} has mismatched parameter counts across when blocks",
                    code="LXU101",
                    span=arm.span,
                )

        def align(arm: ScreenHandler) -> List:
            if arm.params == canon_params:
                return list(arm.body)
            mapping = {
                old: NameExpr(new, span=arm.span)
                for old, new in zip(arm.params, canon_params)
            }
            return _rename_screen_stmts(arm.body, mapping)

        if len(guarded) == 1 and fallback is None:
            cond, arm = guarded[0]
            body = [
                SeamEnsureStatement(cond, "INVALID_STATE", span=arm.span),
                *align(arm),
            ]
        else:
            else_branch: List = (
                list(fallback.body)
                if fallback is not None
                else [SeamEnsureStatement(LiteralExpr(False), "INVALID_STATE", span=canonical.span)]
            )
            for cond, arm in reversed(guarded):
                else_branch = [
                    ScreenIf(
                        condition=cond,
                        then_body=align(arm),
                        else_body=else_branch,
                        span=arm.span,
                    )
                ]
            body = else_branch

        merged_handlers.append(
            ScreenHandler(
                kind=canonical.kind,
                name=canonical.name,
                params=canon_params,
                body=body,
                span=canonical.span,
            )
        )

    screen.handlers = merged_handlers
    screen.when_blocks = []

    if not all_reject_cases:
        screen.reject_cases = []
        return

    cases_by_target: Dict[str, List[Tuple[str, List, Optional[object]]]] = {}
    seen_target_codes: Set[Tuple[str, str]] = set()
    for guard_cond, case in all_reject_cases:
        if case.target not in target_codes:
            raise ResolutionError(
                f"unknown reject target {case.target!r}",
                code="LXU103",
                span=case.span,
            )
        known = target_codes[case.target]
        if case.code_is_ident:
            if case.code in errors:
                resolved_code = errors[case.code].code
            elif case.code in known:
                resolved_code = case.code
            else:
                hint = f" (known codes: {', '.join(sorted(known))})" if known else ""
                raise ResolutionError(
                    f"unknown reject code {case.code!r} for {case.target}{hint}",
                    code="LXU109",
                    span=case.span,
                )
        else:
            if known and case.code not in known:
                raise ResolutionError(
                    f"unknown reject code {case.code!r} for {case.target} (known codes: {', '.join(sorted(known))})",
                    code="LXU109",
                    span=case.span,
                )
            resolved_code = case.code

        dup_key = (case.target, resolved_code)
        if dup_key in seen_target_codes:
            raise ResolutionError(
                f"duplicate reject case {resolved_code!r} for {case.target}",
                code="LXU103",
                span=case.span,
            )
        seen_target_codes.add(dup_key)

        body = list(case.body)
        if guard_cond is not None:
            body = [SeamEnsureStatement(guard_cond, "INVALID_STATE", span=case.span), *body]
        cases_by_target.setdefault(case.target, []).append((resolved_code, body, case.span))

    # Index existing catch-all reject handlers by target.
    catch_alls: Dict[str, ScreenHandler] = {}
    remaining: List[ScreenHandler] = []
    for handler in screen.handlers:
        if handler.kind == "reject" and handler.name in cases_by_target:
            catch_alls[handler.name] = handler
        else:
            remaining.append(handler)

    for target, arms in cases_by_target.items():
        known = target_codes[target]
        handled = {code for code, _body, _span in arms}
        catch_all = catch_alls.get(target)
        if catch_all is None:
            missing = sorted(known - handled)
            if missing:
                raise ResolutionError(
                    f"non-exhaustive reject handlers for {target}: missing {', '.join(missing)}",
                    code="LXU110",
                    span=arms[0][2],
                )
            if screen.scopes:
                raise ResolutionError(
                    f"non-exhaustive reject handlers for {target}: missing catch-all for scoped transport errors",
                    code="LXU110",
                    span=arms[0][2],
                )

        param_name = catch_all.params[0] if catch_all is not None else "__reject_code"
        else_branch: List = list(catch_all.body) if catch_all is not None else []
        for code, arm_body, arm_span in reversed(arms):
            else_branch = [
                ScreenIf(
                    condition=BinaryExpr(
                        NameExpr(param_name, span=arm_span),
                        "==",
                        LiteralExpr(code, span=arm_span),
                        span=arm_span,
                    ),
                    then_body=arm_body,
                    else_body=else_branch,
                    span=arm_span,
                )
            ]
        remaining.append(
            ScreenHandler(
                kind="reject",
                name=target,
                params=[param_name],
                body=else_branch,
                span=catch_all.span if catch_all is not None else arms[0][2],
            )
        )

    screen.handlers = remaining
    screen.reject_cases = []


def _expand_retry_policies(system: System) -> None:
    policies: Dict[str, RetryPolicyDecl] = {}
    for rp in getattr(system, "retry_policies", []):
        if rp.name in policies:
            raise ResolutionError(
                f"duplicate retry_policy {rp.name!r}",
                code="LXR001",
                span=rp.span,
            )
        policies[rp.name] = rp
    def _walk_wf_steps(steps: Sequence):
        for st in steps:
            if isinstance(st, WorkflowIfStep):
                yield from _walk_wf_steps(st.then_steps)
                yield from _walk_wf_steps(st.else_steps)
            else:
                yield st

    for wf in system.workflows:
        for step in _walk_wf_steps(wf.steps):
            if not isinstance(step, WorkflowCallStep) or not step.policy:
                continue
            rp = policies.get(step.policy)
            if rp is None:
                raise ResolutionError(
                    f"undeclared retry_policy {step.policy!r}",
                    code="LXR002",
                    span=step.span,
                )
            if not step.retries_explicit and rp.retries is not None:
                step.retries = rp.retries
            if step.timeout_ms is None and rp.timeout_ms is not None:
                step.timeout_ms = rp.timeout_ms
            step.policy = None


def _expr_references_name(expr: Optional[Expression], target: str) -> bool:
    if expr is None:
        return False
    if isinstance(expr, NameExpr):
        return expr.name == target
    if isinstance(expr, FieldExpr):
        return _expr_references_name(expr.target, target)
    if isinstance(expr, UnaryExpr):
        return _expr_references_name(expr.operand, target)
    if isinstance(expr, BinaryExpr):
        return _expr_references_name(expr.left, target) or _expr_references_name(expr.right, target)
    if isinstance(expr, IfExpr):
        return (
            _expr_references_name(expr.condition, target)
            or _expr_references_name(expr.then_expr, target)
            or _expr_references_name(expr.else_expr, target)
        )
    if isinstance(expr, ArrayAccess):
        return _expr_references_name(expr.array, target) or _expr_references_name(expr.index, target)
    if isinstance(expr, CallExpr):
        return any(_expr_references_name(a, target) for a in expr.args)
    if isinstance(expr, QuantifierExpr):
        if expr.var == target:
            return _expr_references_name(expr.collection, target)
        return (
            _expr_references_name(expr.collection, target)
            or _expr_references_name(expr.body, target)
        )
    if isinstance(expr, MatchExpr):
        if _expr_references_name(expr.expr, target):
            return True
        return any(
            _expr_references_name(arm.guard, target) or _expr_references_name(arm.body, target)
            for arm in expr.arms
        )
    return False


def _stmts_reference_name(stmts: Sequence, target: str) -> bool:
    for stmt in stmts:
        if isinstance(stmt, LookupStatement):
            if _expr_references_name(stmt.key, target):
                return True
        elif isinstance(stmt, EnsureStatement):
            if _expr_references_name(stmt.condition, target):
                return True
        elif isinstance(stmt, WhereStatement):
            if stmt.row_var != target and _expr_references_name(stmt.predicate, target):
                return True
        elif isinstance(stmt, AggregateStatement):
            if stmt.row_var != target and _expr_references_name(stmt.predicate, target):
                return True
        elif isinstance(stmt, AssignmentStatement):
            if _expr_references_name(stmt.target, target) or _expr_references_name(stmt.value, target):
                return True
        elif isinstance(stmt, ConstructStatement):
            if any(_expr_references_name(v, target) for v in stmt.fields.values()):
                return True
        elif isinstance(stmt, (SaveStatement, DeleteStatement)):
            if any(_expr_references_name(v, target) for v in stmt.values):
                return True
        elif isinstance(stmt, EmitStatement):
            if _expr_references_name(stmt.value, target):
                return True
        elif isinstance(stmt, LetStatement):
            if _expr_references_name(stmt.value, target):
                return True
        elif isinstance(stmt, SetStatement):
            if _expr_references_name(stmt.value, target):
                return True
        elif isinstance(stmt, ReturnStatement):
            if _expr_references_name(stmt.value, target):
                return True
        elif isinstance(stmt, IfStatement):
            if (
                _expr_references_name(stmt.condition, target)
                or _stmts_reference_name(stmt.then_body, target)
                or _stmts_reference_name(stmt.else_body, target)
            ):
                return True
        elif isinstance(stmt, ForStatement):
            if _expr_references_name(stmt.iterable, target) or (
                stmt.binding != target and _stmts_reference_name(stmt.body, target)
            ):
                return True
        elif isinstance(stmt, WhileStatement):
            if (
                _expr_references_name(stmt.condition, target)
                or any(_expr_references_name(i, target) for i in stmt.invariants)
                or _expr_references_name(stmt.decreases, target)
                or _stmts_reference_name(stmt.body, target)
            ):
                return True
    return False


def _inject_caller_param(name: str, params: List[Param], principal_type: str, principal_names: Set[str], span) -> None:
    if any(p.name == "caller" for p in params):
        return
    explicit = [p for p in params if p.type_name in principal_names]
    if explicit:
        raise ResolutionError(
            f"{name!r} cannot mix implicit caller with explicit principal parameter {explicit[0].name!r}: {explicit[0].type_name}",
            code="LXR007",
            span=span,
        )
    params.append(Param(name="caller", type_name=principal_type, type_args=[], span=span))


def _expand_default_caller(system: System) -> None:
    principal_type = getattr(system, "caller_principal", None)
    if not principal_type:
        return
    principal_names = {p.name for p in system.principals}
    if principal_type not in principal_names:
        raise ResolutionError(
            f"default principal {principal_type!r} does not name a declared principal",
            code="LXR002",
            span=system.span,
        )

    caller_contracts: Set[str] = set()
    for contract in system.contracts:
        uses_caller = _stmts_reference_name(contract.body, "caller") or any(
            _expr_references_name(e, "caller") for e in contract.ensures
        )
        if uses_caller:
            _inject_caller_param(contract.name, contract.params, principal_type, principal_names, contract.span)
        if any(p.name == "caller" and p.type_name == principal_type for p in contract.params):
            caller_contracts.add(contract.name)

    for query in system.queries:
        uses_caller = _stmts_reference_name(query.body, "caller") or any(
            _expr_references_name(e, "caller") for e in query.ensures
        )
        if uses_caller:
            _inject_caller_param(query.name, query.params, principal_type, principal_names, query.span)

    def _walk_caller_steps(steps: Sequence) -> bool:
        used = False
        for step in steps:
            if isinstance(step, WorkflowIfStep):
                if _expr_references_name(step.condition, "caller"):
                    used = True
                if _walk_caller_steps(step.then_steps):
                    used = True
                if _walk_caller_steps(step.else_steps):
                    used = True
            elif isinstance(step, WorkflowStep):
                if step.contract in caller_contracts and "caller" not in step.args:
                    step.args["caller"] = NameExpr("caller", span=step.span)
                if step.compensate_contract in caller_contracts and "caller" not in step.compensate_args:
                    step.compensate_args["caller"] = NameExpr("caller", span=step.span)
                for route in step.outcome_routes:
                    if route.contract in caller_contracts and "caller" not in route.args:
                        route.args["caller"] = NameExpr("caller", span=route.span)
                    if any(_expr_references_name(v, "caller") for v in route.args.values()):
                        used = True
                if any(_expr_references_name(v, "caller") for v in step.args.values()):
                    used = True
                if any(_expr_references_name(v, "caller") for v in step.compensate_args.values()):
                    used = True
            elif isinstance(step, WorkflowCallStep):
                if step.compensate_contract in caller_contracts and "caller" not in step.compensate_args:
                    step.compensate_args["caller"] = NameExpr("caller", span=step.span)
                if any(_expr_references_name(v, "caller") for _k, v in step.args):
                    used = True
                if any(_expr_references_name(v, "caller") for v in step.compensate_args.values()):
                    used = True
        return used

    for wf in system.workflows:
        if _walk_caller_steps(wf.steps):
            _inject_caller_param(wf.name, wf.params, principal_type, principal_names, wf.span)


def desugar_ergonomics(program: Program) -> None:
    """Apply all Loom ergonomics desugaring passes in place (idempotent)."""
    if getattr(program, "_ergonomics_desugared", False):
        return
    for system in program.systems:
        errors = _error_map(system)
        _resolve_system_errors(system, errors)
        _expand_system_guards(system)
        _expand_retry_policies(system)
        _expand_default_caller(system)
        target_codes = _collect_target_reject_codes(system)
        for screen in system.screens:
            _desugar_screen_when_and_reject_cases(screen, errors, target_codes)
    setattr(program, "_ergonomics_desugared", True)
