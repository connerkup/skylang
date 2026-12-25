"""Resolve the state, expressions, and event bindings of Loom screens."""

from dataclasses import fields, is_dataclass
from decimal import Decimal
from graphlib import CycleError, TopologicalSorter

from skylang.loom.ast import nodes as ast
from skylang.loom.emitters.typescript import _contract_result_construct
from skylang.loom.ir.transition import _compatible, _unwrap_optional
from skylang.loom.semantics.numeric import NUMERIC_TYPES, NumericDomainError, arithmetic_result, comparison_operands
from skylang.loom.semantics.resolution import ResolutionError, ResolvedSystem

ScreenType = tuple[str, tuple[str, ...]]
BOOL: ScreenType = ("Bool", ())
INT: ScreenType = ("Int", ())
STRING: ScreenType = ("String", ())
UUID: ScreenType = ("UUID", ())
NONE: ScreenType = ("Optional<None>", ())
_LITERALS = {bool: BOOL, int: INT, str: STRING, Decimal: ("Currency", ()), type(None): NONE}


def _type(declaration) -> ScreenType:
    return declaration.type_name, tuple(declaration.type_args)


def _error(screen, node, message, hint=None, code="LXU105"):
    raise ResolutionError(
        f"screen {screen.name}: {message}" + (f"; hint: {hint}" if hint else ""),
        code=code,
        span=node.span or screen.span,
    )


def _nodes(node):
    if isinstance(node, (list, tuple)):
        for child in node:
            yield from _nodes(child)
    elif is_dataclass(node):
        yield node
        for member in fields(node):
            if member.compare:
                yield from _nodes(getattr(node, member.name))


def _matches(expected, actual, expr, resolved):
    if actual is None:
        return False
    if expected[0] == actual[0]:
        return expected[1] == actual[1]
    return _compatible(expected[0], actual[0], expr, resolved.refinements)


def _expr_type(expr, scope, resolved, expected=None):
    if isinstance(expr, ast.NameExpr):
        if expr.name in scope:
            return scope[expr.name]
        if expected and expected[0] == "Enum" and expr.name in expected[1]:
            return expected
        candidates = {t for t in scope.values() if t[0] == "Enum" and expr.name in t[1]}
        return next(iter(candidates)) if len(candidates) == 1 else None
    if isinstance(expr, ast.LiteralExpr):
        if expected and isinstance(expr.value, Decimal) and expected[0] == "Currency":
            return expected
        if expected and isinstance(expr.value, str) and (
            expected[0] == "Text" or _unwrap_optional(expected[0]) == "Text"
        ):
            return ("Text", ())
        return _LITERALS.get(type(expr.value))
    if isinstance(expr, ast.UnaryExpr):
        operand = _expr_type(expr.operand, scope, resolved, expected)
        if expr.op == "!" and operand == BOOL:
            return BOOL
        if expr.op == "-" and operand and operand[0] in NUMERIC_TYPES:
            return operand
    if isinstance(expr, ast.BinaryExpr):
        left = _expr_type(expr.left, scope, resolved)
        right = _expr_type(expr.right, scope, resolved, left)
        if left is None and right is not None:
            left = _expr_type(expr.left, scope, resolved, right)
        if expr.op in {"==", "!="} and (
            left and _matches(left, right, expr.right, resolved)
            or right and _matches(right, left, expr.left, resolved)
        ):
            return BOOL
        if left == right == BOOL and expr.op in {"&&", "||", "==>"}:
            return BOOL
        if left and right and {left[0], right[0]} <= NUMERIC_TYPES:
            try:
                if expr.op in {"<", "<=", ">", ">="}:
                    comparison_operands(left[0], right[0])
                    return BOOL
                if expr.op in {"+", "-", "*", "/", "%"}:
                    result = arithmetic_result(expr.op, left[0], right[0])
                    return left if result == left[0] else right
            except NumericDomainError:
                return None
    if isinstance(expr, ast.IfExpr) and _expr_type(expr.condition, scope, resolved) == BOOL:
        left = _expr_type(expr.then_expr, scope, resolved, expected)
        right = _expr_type(expr.else_expr, scope, resolved, expected or left)
        if expected and _matches(expected, left, expr.then_expr, resolved) and _matches(
            expected, right, expr.else_expr, resolved
        ):
            return expected
        if left == right:
            return left
    if isinstance(expr, ast.FieldExpr):
        target = _expr_type(expr.target, scope, resolved)
        if target:
            name, args = target
            inner = _unwrap_optional(name)
            if inner and inner != "None":
                return {"isSome": BOOL, "isNone": BOOL, "unwrap": (inner, args)}.get(expr.field)
            row = resolved.records.get(name) or resolved.entities.get(name)
            if row:
                declaration = row.record if name in resolved.records else row.entity
                return next((_type(f) for f in declaration.fields if f.name == expr.field), None)
    if isinstance(expr, ast.CallExpr):
        if expr.function == "UUID.generate" and not expr.args:
            return UUID
        if expr.function == "some" and len(expr.args) == 1:
            inner_name = _unwrap_optional(expected[0]) if expected else None
            inner = (inner_name, expected[1]) if inner_name else None
            value = _expr_type(expr.args[0], scope, resolved, inner)
            if inner and _matches(inner, value, expr.args[0], resolved):
                return f"Optional<{inner[0]}>", inner[1]
            if value and not _unwrap_optional(value[0]):
                return f"Optional<{value[0]}>", value[1]
        if expr.function == "unwrapOr" and len(expr.args) == 2:
            optional = _expr_type(expr.args[0], scope, resolved)
            inner_name = _unwrap_optional(optional[0]) if optional else None
            if inner_name and inner_name != "None":
                inner = inner_name, optional[1]
                fallback = _expr_type(expr.args[1], scope, resolved, inner)
                if _matches(inner, fallback, expr.args[1], resolved):
                    return inner
        if expr.function == "abs" and len(expr.args) == 1:
            operand = _expr_type(expr.args[0], scope, resolved, expected)
            if operand and operand[0] in NUMERIC_TYPES:
                return operand
    return None


def _check_expr(screen, expr, scope, expected, resolved, context, *, pure=False):
    for node in _nodes(expr):
        if isinstance(node, ast.PatchExpr) or (
            isinstance(node, ast.CallExpr)
            and node.function.partition(".")[0] in {"Db", *resolved.fabrics, *resolved.forge_joints}
        ):
            _error(screen, node, "database and fabric calls are forbidden in screen expressions",
                   "Use state and handler inputs, or send a declared contract or query.", "LXU104")
        if pure and isinstance(node, ast.CallExpr) and node.function == "UUID.generate":
            _error(screen, node, f"{context} must be pure", "Generate UUIDs in state initializers or handlers.")
    actual = _expr_type(expr, scope, resolved, expected)
    if not _matches(expected, actual, expr, resolved):
        _error(screen, expr, f"{context} expects {expected[0]}, got {actual[0] if actual else 'an ill-typed expression'}",
               "Check the expression names, enum values, and operand types.")


def _value_scope(screen, resolved):
    scope: dict[str, ScreenType] = {}
    for value in [*screen.state, *screen.derives]:
        name, args = _type(value)
        base = _unwrap_optional(name) or name
        if value.name in scope:
            _error(screen, value, f"duplicate value {value.name!r}", "Give each state field and derive a unique name.")
        if base == "Enum" and (not args or len(set(args)) != len(args)):
            _error(screen, value, f"invalid Enum type for {value.name!r}", "Declare distinct enum values.")
        scope[value.name] = name, args

    state: dict[str, ScreenType] = {}
    for value in screen.state:
        name, args = scope[value.name]
        if value.mirrors:
            entity, field = value.mirrors
            resolved_entity = resolved.entities.get(entity)
            if resolved_entity is None:
                _error(screen, value, f"unknown mirrored entity {entity!r}", code="LXU106")
            declared = next((item for item in resolved_entity.entity.fields if item.name == field), None)
            if declared is None:
                _error(screen, value, f"unknown mirrored field {entity}.{field}", code="LXU106")
            if _type(declared) != (name, args):
                _error(screen, value, f"state {value.name!r} must match the type of {entity}.{field}", code="LXU106")
        base = _unwrap_optional(name) or name
        allowed = (
            {"Bool", "Int", "Quantity", "Currency", "Enum", "UUID", "String", "Text"}
        )
        if base not in allowed:
            _error(screen, value, f"unsupported type for {value.name!r}: {name}",
                   "Use Bool, Int, Quantity, Currency, Enum, UUID, String, Text, or Optional<...>.")
        _check_expr(screen, value.expression, state, (name, args), resolved, f"initializer for {value.name}")
        state[value.name] = name, args

    dependencies = {}
    derive_names = {item.name for item in screen.derives}
    for value in screen.derives:
        _check_expr(screen, value.expression, scope, scope[value.name], resolved, f"derive {value.name}", pure=True)
        dependencies[value.name] = {
            node.name for node in _nodes(value.expression) if isinstance(node, ast.NameExpr) and node.name in derive_names
        }
    try:
        TopologicalSorter(dependencies).prepare()
    except CycleError as exc:
        _error(screen, screen, f"derive cycle: {' -> '.join(exc.args[1])}", "Remove the circular reference between derives.")

    seen = set()
    for invariant in screen.invariants:
        if invariant.name in seen:
            _error(screen, invariant, f"duplicate invariant {invariant.name!r}", "Give each invariant a unique name.")
        seen.add(invariant.name)
        _check_expr(screen, invariant.expression, scope, BOOL, resolved, f"invariant {invariant.name}", pure=True)
    return state, scope


def _route_type(screen, state):
    if not screen.routes:
        return None
    if len(screen.routes) > 1:
        _error(screen, screen.routes[1], "more than one route", "Declare a single route for the screen.")
    route = screen.routes[0]
    enum = state.get(route.field)
    if not enum or enum[0] != "Enum":
        _error(screen, route, f"route field {route.field!r} is not Enum state", "Use the name of an Enum state field.")
    arms = [name for name, _ in route.arms]
    if len(arms) != len(enum[1]) or set(arms) != set(enum[1]):
        _error(screen, route, f"route for {route.field!r} must cover {', '.join(enum[1])} exactly once",
               "Add missing enum values and remove extra or duplicate arms.")
    return enum


def _check_block(screen, body, scope, state, collections, targets, resolved, sends):
    for stmt in body:
        if isinstance(stmt, ast.SeamAssignStatement):
            if stmt.target in collections:
                _error(screen, stmt, f"cannot assign to collection {stmt.target!r}", code="LXU108")
            if stmt.target not in state:
                _error(screen, stmt, f"cannot assign to {stmt.target!r}", "Assign to a declared state field.")
            _check_expr(screen, stmt.value, scope, state[stmt.target], resolved, f"assignment to {stmt.target}")
        elif isinstance(stmt, (ast.ScreenIf, ast.SeamEnsureStatement)):
            _check_expr(screen, stmt.condition, scope, BOOL, resolved, "handler condition")
            if isinstance(stmt, ast.ScreenIf):
                for branch in (stmt.then_body, stmt.else_body):
                    _check_block(screen, branch, scope, state, collections, targets, resolved, sends)
        elif isinstance(stmt, ast.ScreenSend):
            target = targets.get(stmt.target)
            if target is None:
                _error(screen, stmt, f"unknown send target {stmt.target!r}", "Name a declared contract or query.")
            client_params = [p for p in target.params if p.type_name not in resolved.principals]
            args = dict(stmt.args)
            if len(args) != len(stmt.args) or set(args) != {p.name for p in client_params}:
                _error(screen, stmt, f"send {stmt.target} expects arguments {[p.name for p in client_params]}",
                       "Pass each declared parameter exactly once as name: value.")
            for param in client_params:
                _check_expr(screen, args[param.name], scope, _type(param), resolved, f"send {stmt.target} argument {param.name}")
            sends.setdefault(stmt.target, stmt)


def _accept_type(target):
    if isinstance(target, ast.QueryDecl):
        return target.return_type, ()
    if isinstance(target, ast.WorkflowDecl):
        return NONE
    construct = _contract_result_construct(target.body)
    return (construct.entity, ()) if construct else NONE


def _check_scope(screen):
    if len(screen.scopes) > 1:
        _error(screen, screen.scopes[1], "duplicate scope declaration", code="LXU107")
    if screen.scopes:
        scope = screen.scopes[0]
        if not any(value.name == scope.field and not value.scoped for value in screen.state):
            _error(screen, scope, f"scope {scope.field!r} must name a non-scoped state field", code="LXU107")
    else:
        for value in screen.state:
            if value.scoped:
                _error(screen, value, f"scoped state {value.name!r} requires a scope declaration", code="LXU107")


def _check_collections(screen, scope, resolved):
    item_types = {*resolved.records, *resolved.entities, *resolved.principals, *resolved.adts}
    collections = set()
    for collection in screen.collections:
        if collection.item_type not in item_types:
            _error(screen, collection, f"unknown collection item type {collection.item_type!r}", code="LXU108")
        if collection.name in scope or collection.name in collections:
            _error(screen, collection, f"duplicate value {collection.name!r}",
                   "Give each state field, derive, and collection a unique name.")
        collections.add(collection.name)
    return collections


def resolve_screens(resolved: ResolvedSystem) -> None:
    targets = {name: item.query for name, item in resolved.queries.items()}
    targets.update((name, item.contract) for name, item in resolved.contracts.items())
    targets.update((wf.name, wf) for wf in getattr(resolved.system, "workflows", []))
    names = set()
    for screen in resolved.system.screens:
        if screen.name in names:
            _error(screen, screen, f"duplicate screen {screen.name!r}", "Give each screen in the system a unique name.")
        names.add(screen.name)
        stitch = resolved.stitches.get(screen.stitch)
        if stitch is None:
            _error(screen, screen, f"unknown stitch {screen.stitch!r}", "Name a declared stitch after via.", "LXU101")
        items = {item.name: item for item in stitch.stitch.items}
        _check_scope(screen)
        state, scope = _value_scope(screen, resolved)
        collections = _check_collections(screen, scope, resolved)
        route_type = _route_type(screen, state)
        handlers = set()
        sends = {}
        for handler in screen.handlers:
            kind, name = handler.kind, handler.name
            if kind == "stitch" and name not in items:
                _error(screen, handler, f"unknown stitch item {name!r}", "Use an item declared by the bound stitch.", "LXU102")
            key = kind, name
            if key in handlers:
                code = {"stitch": "LXU101", "accept": "LXU103", "reject": "LXU103"}.get(kind, "LXU105")
                _error(screen, handler, f"duplicate {kind} handler for {name!r}", "Keep exactly one handler for this event.", code)
            handlers.add(key)
            if kind == "stitch":
                types = [_type(p) for p in items[name].params]
                if len(types) != len(handler.params):
                    _error(screen, handler, f"handler for {name!r} expects {len(types)} parameters",
                           "Match the bound stitch item's parameter count.", "LXU101")
            elif kind == "navigate":
                if route_type is None:
                    _error(screen, handler, "on navigate requires a route", "Declare an Enum route for this screen.")
                types = [route_type]
            else:
                if name not in targets:
                    _error(screen, handler, f"unknown {kind} target {name!r}", "Name a declared contract or query.")
                types = [STRING if kind == "reject" else _accept_type(targets[name])]
            if len(set(handler.params)) != len(handler.params):
                _error(screen, handler, "duplicate handler parameters", "Give each parameter a distinct name.")
            local = {**scope, **dict(zip(handler.params, types))}
            _check_block(screen, handler.body, local, state, collections, targets, resolved, sends)
        missing = sorted(name for name in items if ("stitch", name) not in handlers)
        if missing:
            _error(screen, screen, f"missing handlers for {', '.join(missing)}",
                   "Add one on Item(...) handler for each item of the bound stitch.", "LXU101")
        for name, stmt in sends.items():
            missing_kinds = [kind for kind in ("accept", "reject") if (kind, name) not in handlers]
            if missing_kinds:
                _error(screen, stmt, f"send {name} is missing {' and '.join(missing_kinds)} handlers",
                       f"Declare on accept {name}() and on reject {name}(code).", "LXU103")
