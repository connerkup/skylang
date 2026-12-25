"""Z3 verification of screen events and contract sends."""

from dataclasses import dataclass, field, replace
import z3
from z3.z3util import get_vars

from skylang.loom.ast import nodes as ast
from skylang.loom.emitters.openapi import _query_reject_codes, _walk_operations
from skylang.loom.ir.transition import TransitionLoweringError, _expression_type, _unwrap_optional, expression_to_source
from skylang.loom.semantics.screens import _accept_type, _expr_type, _nodes, _type
from skylang.loom.verify.symbolic import (
    SymbolicUnsupported,
    Z3ADT,
    Z3List,
    Z3Map,
    Z3Optional,
    _enum_values,
    _sym_equal,
    coerce_optional,
    symbolic_alloc,
    z3_expr,
)


_TIMEOUT_MS = 5000
_TRACE_LIMIT = 8


def _solver():
    solver = z3.Solver()
    solver.set(timeout=_TIMEOUT_MS)
    return solver


def _status(formula):
    if z3.is_false(formula) or z3.is_true(formula):
        return z3.unsat if z3.is_false(formula) else z3.sat
    solver = _solver()
    solver.add(formula)
    return solver.check()


def _expr(expr, names, enums, *, type_of=None, side=None):
    # Each evaluation of UUID.generate() gets its own unconstrained UUID.
    count = sum(isinstance(node, ast.CallExpr) and node.function == "UUID.generate" for node in _nodes(expr))
    fresh = {
        ("UUID.generate" if i == 0 else f"UUID.generate#{i}"): z3.FreshConst(z3.StringSort(), "uuid")
        for i in range(count)
    }
    return z3_expr(expr, names, {}, enums, fresh, type_of=type_of, side=side)


def _coerce(value, type_name):
    inner = _unwrap_optional(type_name)
    return coerce_optional(value, inner) if inner else value


def _value(model, term):
    if isinstance(term, Z3Optional):
        return _value(model, term.value) if z3.is_true(model.eval(term.is_some, model_completion=True)) else None
    if isinstance(term, dict):
        return {name: _value(model, value) for name, value in term.items()}
    if isinstance(term, Z3List):
        return [_value(model, item) for item in term.elements[:_value(model, term.length)]]
    if isinstance(term, Z3ADT):
        variant = _value(model, term.tag)
        return {"variant": variant, "fields": _value(model, term.variants[variant])}
    if isinstance(term, Z3Map):
        return {"size": _value(model, term.size)}
    if not isinstance(term, z3.ExprRef):
        return str(term)
    result = model.eval(term, model_completion=True)
    if z3.is_bool(result):
        return z3.is_true(result)
    if z3.is_int_value(result):
        return result.as_long()
    if z3.is_string_value(result):
        return result.as_string()
    return str(result)


@dataclass
class _Path:
    state: dict
    pending: dict
    condition: z3.BoolRef = field(default_factory=lambda: z3.BoolVal(True))

    def when(self, condition):
        return replace(self, condition=z3.And(self.condition, condition))


@dataclass
class _Check:
    code: str
    message: str
    span: ast.SourceSpan | None
    event: int | None
    violation: z3.BoolRef
    reject_code: str | None = None


@dataclass
class _Event:
    name: str
    kind: str
    inputs: dict
    paths: list[_Path] = field(default_factory=list)
    certain: bool = True


@dataclass
class _ContractPath:
    names: dict
    condition: z3.BoolRef
    client_condition: z3.BoolRef


@dataclass
class _Contract:
    params: dict
    preconditions: list = field(default_factory=list)
    server_checked: list = field(default_factory=list)
    mirrors: list = field(default_factory=list)
    rejects: dict[str, bool] = field(default_factory=dict)
    undecided: bool = False


class _Types:
    def __init__(self, resolved):
        self.resolved = resolved
        self.records = {name: item.record for name, item in resolved.records.items()}
        self.entities = {name: item.entity for name, item in resolved.entities.items()}
        self.principals = {name: item.principal for name, item in resolved.principals.items()}
        self.enums = _enum_values(resolved.system)

    def alloc(self, name, declaration):
        type_name, args = declaration
        if type_name == "Optional<None>":
            return _expr(ast.LiteralExpr(None), {}, set()), [], []
        return symbolic_alloc(
            name, type_name, records={**self.entities, **self.records}, principals=self.principals,
            refinements=self.resolved.refinements, adts=self.resolved.adts, type_args=args,
        )


def _contract_model(types, transition, mirrors):
    """Find feasible reject sites and project preconditions onto inputs and mirrored state."""
    def reject_sites(operations):
        return [
            stmt for stmt in _walk_operations(operations)
            if isinstance(stmt, (ast.EnsureStatement, ast.LookupStatement)) and stmt.reject_code
        ]

    operations = transition.operations
    while operations and not reject_sites(operations[-1:]):
        operations = operations[:-1]
    if not operations:
        return _Contract({})

    params, client_symbols, db_symbols, domains = {}, set(), set(), []
    for name, type_name in transition.params.items():
        value, free, premises = types.alloc(f"contract:{transition.contract}:{name}", (
            type_name, transition.param_type_args.get(name, ()),
        ))
        params[name] = value
        if type_name in types.principals:
            db_symbols.update(free)
        else:
            client_symbols.update(free)
        domains.extend(premises)
    model = _Contract(params)
    candidates = {}
    lookups = {}

    def type_of(expr):
        return _expression_type(
            expr, {**transition.params, **transition.local_types}, transition.bindings,
            types.entities, types.enums, types.records, principals=types.principals,
            refinements=types.resolved.refinements, adts=types.resolved.adts,
        )

    def evaluate(expr, path):
        return _expr(expr, path.names, types.enums, type_of=type_of)

    def client_only(value):
        return set(get_vars(value)) <= client_symbols

    def refine(path, condition):
        client = z3.And(path.client_condition, condition) if client_only(condition) else path.client_condition
        return replace(path, condition=z3.And(path.condition, condition), client_condition=client)

    def reject(code, condition):
        candidates.setdefault(code, []).append(condition)

    def walk(body, path):
        for index, stmt in enumerate(body):
            names = dict(path.names)
            if isinstance(stmt, ast.IfStatement):
                condition = evaluate(stmt.condition, path)
                for branch, arm in ((stmt.then_body, condition), (stmt.else_body, z3.Not(condition))):
                    for end in walk(branch, refine(path, arm)):
                        yield from walk(body[index + 1:], end)
                return
            if isinstance(stmt, ast.ReturnStatement):
                return
            if isinstance(stmt, ast.EnsureStatement):
                value = evaluate(stmt.condition, path)
                reject(stmt.reject_code, z3.And(path.condition, z3.Not(value)))
                if client_only(value):
                    model.preconditions.append((stmt, z3.Implies(path.client_condition, value)))
                elif set(get_vars(value)) & db_symbols:
                    model.server_checked.append((stmt, expression_to_source(stmt.condition)))
                else:
                    model.undecided = True
                path = refine(path, value)
            elif isinstance(stmt, ast.LookupStatement):
                key = evaluate(stmt.key, path)
                previous = lookups.setdefault(stmt.entity, [])
                exists = z3.FreshBool("row_exists")
                entity = types.entities[stmt.entity]
                row, free, premises = types.alloc(f"row:{exists}", (stmt.entity, ()))
                for field, state_names in mirrors.get(stmt.entity, {}).items():
                    value = row[field]
                    model.mirrors.append((value, state_names))
                    client_symbols.update((value.is_some, value.value) if isinstance(value, Z3Optional) else (value,))
                db_symbols.add(exists)
                db_symbols.update(set(free) - client_symbols)
                agree = [
                    z3.Implies(key == prior_key, z3.And(exists == prior_exists,
                        z3.Implies(exists, _sym_equal(row, prior_row))))
                    for prior_key, prior_exists, prior_row in previous
                ]
                previous.append((key, exists, row))
                prefix = z3.And(path.condition, *agree)
                reject(stmt.reject_code, z3.And(prefix, z3.Not(exists)))
                model.server_checked.append((stmt, f"{stmt.store}.get({stmt.entity}, {expression_to_source(stmt.key)})"))
                invariants = [
                    _expr(inv.expression, {**names, **row}, types.enums)
                    for inv in entity.invariants if inv.scope is None
                ]
                path = replace(path, condition=z3.And(prefix, exists, row["id"] == key, *premises, *invariants))
                names[stmt.binding] = row
            elif isinstance(stmt, ast.WhereStatement) and stmt.limit is not None:
                result, free, premises = types.alloc(
                    f"where:{z3.FreshInt('rows')}", (f"List<{stmt.entity}, {stmt.limit}>", ()),
                )
                db_symbols.update(free)
                names[stmt.binding] = result
                for index, row in enumerate(result.elements):
                    row_scope = {**path.names, **row, stmt.row_var: row}
                    entity = types.entities[stmt.entity]
                    constraints = [
                        _expr(inv.expression, {**row_scope, **row}, types.enums)
                        for inv in entity.invariants if inv.scope is None
                    ]
                    constraints.append(_expr(stmt.predicate, row_scope, types.enums))
                    premises.append(z3.Implies(index < result.length, z3.And(*constraints)))
                path = replace(path, condition=z3.And(path.condition, *premises))
            elif isinstance(stmt, ast.LetStatement):
                value = evaluate(stmt.value, path)
                names[stmt.binding] = _coerce(value, stmt.type_ref) if stmt.type_ref else value
            elif isinstance(stmt, ast.ConstructStatement):
                names[stmt.binding] = {key: evaluate(value, path) for key, value in stmt.fields.items()}
            elif isinstance(stmt, (ast.SetStatement, ast.AssignmentStatement)):
                target = stmt.target
                row = None
                if isinstance(stmt, ast.AssignmentStatement):
                    row = stmt.target.target.name
                    target = stmt.target.field
                scope = dict(names[row]) if row else names
                value = evaluate(stmt.value, path)
                if stmt.op == "+=":
                    value = scope[target] + value
                elif stmt.op == "-=":
                    value = scope[target] - value
                if isinstance(scope[target], Z3Optional):
                    value = coerce_optional(value, scope[target].inner_type)
                scope[target] = value
                if row:
                    names[row] = scope
            elif not isinstance(stmt, (ast.SaveStatement, ast.DeleteStatement, ast.EmitStatement, ast.OutcomeStatement)):
                raise SymbolicUnsupported(f"contract statement {type(stmt).__name__}")
            path = replace(path, names=names)
        yield path

    try:
        list(walk(operations, _ContractPath(params, z3.And(*domains), z3.BoolVal(True))))
    except (SymbolicUnsupported, TransitionLoweringError, z3.Z3Exception, KeyError, AttributeError, TypeError):
        model.undecided = True
        for stmt in reject_sites(operations):
            model.rejects[stmt.reject_code] = False
    for code, conditions in candidates.items():
        answer = _status(z3.Or(*conditions))
        if answer == z3.sat:
            model.rejects[code] = True
        elif answer == z3.unknown:
            model.rejects.setdefault(code, False)
            model.undecided = True
    return model


class _Screen:
    def __init__(self, types, screen, transitions):
        self.types = types
        self.screen = screen
        self.events = []
        self.checks = []
        self.diagnostics = []
        self.server_checked = []
        self.state_types = {item.name: _type(item) for item in screen.state}
        self.scoped = [item.name for item in screen.state if item.scoped]
        mirrors = {}
        for item in screen.state:
            if item.mirrors:
                entity, field = item.mirrors
                mirrors.setdefault(entity, {}).setdefault(field, []).append(item.name)
        self.derives = {item.name: item for item in screen.derives}
        self.enums = {value for name, values in [*self.state_types.values(), *map(_type, screen.derives)]
                      if name in {"Enum", "Optional<Enum>"} for value in values}
        self.state, self.state_domains = self.allocate(self.state_types, "state")
        sends = {stmt.target: stmt for stmt in _nodes(screen.handlers) if isinstance(stmt, ast.ScreenSend)}
        self.pending = {name: z3.Int(f"pending:{name}") for name in sends}
        self.domains = z3.And(*self.state_domains, *(p >= 0 for p in self.pending.values()))
        self.targets = {
            item.name: item
            for item in [
                *types.resolved.system.contracts,
                *types.resolved.system.queries,
                *getattr(types.resolved.system, "workflows", []),
            ]
        }
        self.contracts = {}
        for name, send in sends.items():
            target = self.targets[name]
            if isinstance(target, ast.QueryDecl):
                self.contracts[name] = _Contract({}, rejects={code: True for code in _query_reject_codes(transitions[name])})
                continue
            if isinstance(target, ast.WorkflowDecl):
                self.contracts[name] = _Contract({}, rejects={"WORKFLOW_FAILED": True})
                continue
            try:
                contract = _contract_model(types, transitions[name], mirrors)
            except (SymbolicUnsupported, z3.Z3Exception) as exc:
                self.report("LXU202", f"cannot verify send {name} ({exc})", send.span)
                continue
            self.contracts[name] = contract
            if contract.undecided:
                self.report("LXU202", f"contract paths for {name} could not all be decided", target.span)
            seen = set()
            for stmt, expression in contract.server_checked:
                if (stmt.span, expression) in seen:
                    continue
                seen.add((stmt.span, expression))
                diagnostic = self.report("LXU204", f"{name} checks {expression} on the server", stmt.span)
                self.server_checked.append({**diagnostic, "contract": name, "expression": expression,
                                            "reject_code": stmt.reject_code})

    def allocate(self, declarations, prefix):
        values, domains = {}, []
        for name, declaration in declarations.items():
            value, _, premises = self.types.alloc(f"{prefix}:{name}", declaration)
            values[name] = value
            domains.extend(premises)
        return values, domains

    def evaluate(self, expr, state, inputs=None, input_types=None, expected=None, side=None):
        names = dict(state)
        scope = {**{name: self.state_types[name] for name in state},
                 **{name: _type(decl) for name, decl in self.derives.items()}}

        for node in _nodes(expr):
            if isinstance(node, ast.NameExpr) and node.name in self.derives and node.name not in names:
                if not input_types or node.name not in input_types:
                    decl = self.derives[node.name]
                    names[node.name] = self.evaluate(decl.expression, state, expected=_type(decl), side=side)
        scope.update(input_types or {})

        def type_of(node):
            inferred = _expr_type(node, scope, self.types.resolved, expected)
            inner = _unwrap_optional(expected[0]) if expected else None
            if inferred is None and inner:
                inferred = _expr_type(node, scope, self.types.resolved, (inner, expected[1]))
            if inferred is None:
                raise SymbolicUnsupported(f"cannot type {expression_to_source(node)}")
            return inferred[0]

        enums = self.enums | {
            value for type_name, values in (input_types or {}).values()
            if type_name in {"Enum", "Optional<Enum>"} for value in values
        }
        return _expr(expr, {**names, **(inputs or {})}, enums, type_of=type_of, side=side)

    def invariants(self, state, path, event):
        for inv in self.screen.invariants:
            side = []
            formula = self.evaluate(inv.expression, state, side=side)
            defined = self.check_defined(side, inv.span, event, path)
            yield inv, defined, formula

    def check_defined(self, side, span, event, path):
        for condition in side:
            self.check("LXU202", f"could not establish that {condition.detail}", span, event,
                       z3.And(path, z3.Not(condition.formula)))
        return z3.And(*(condition.formula for condition in side))

    def report(self, code, message, span, *, trace=None, reject_code=None, counterexample=None):
        diagnostic = {
            "stage": "screen_verify", "code": code,
            "severity": "warning" if code in {"LXU202", "LXU204"} else "error",
            "system": self.types.resolved.name, "screen": self.screen.name,
            "message": f"screen {self.screen.name}: {message}",
        }
        if span:
            diagnostic["span"] = span.as_dict()
        if trace is not None:
            diagnostic["trace"] = trace
        if reject_code is not None:
            diagnostic["reject_code"] = reject_code
        if counterexample is not None:
            diagnostic["counterexample"] = counterexample
        self.diagnostics.append(diagnostic)
        return diagnostic

    def check(self, code, message, span, event, violation, reject_code=None):
        self.checks.append(_Check(code, message, span, event, z3.simplify(violation), reject_code))

    def run_handler(self, handler, event, inputs, input_types, start, reject_code):
        # A failed ensure rolls back the entire event. Stuttering steps can be
        # omitted without affecting induction or the shortest counterexample.
        def walk(body, path):
            for index, stmt in enumerate(body):
                def evaluate(expr, expected=None):
                    nonlocal path
                    side = []
                    value = self.evaluate(expr, path.state, inputs, input_types, expected, side)
                    path = path.when(self.check_defined(side, stmt.span, event, path.condition))
                    return value

                if isinstance(stmt, ast.ScreenIf):
                    condition = evaluate(stmt.condition)
                    for branch, arm in ((stmt.then_body, condition), (stmt.else_body, z3.Not(condition))):
                        for end in walk(branch, path.when(arm)):
                            yield from walk(body[index + 1:], end)
                    return
                if isinstance(stmt, ast.SeamEnsureStatement):
                    condition = evaluate(stmt.condition)
                    if reject_code is not None:
                        self.check("LXU205", f"{handler.name} reject code {reject_code!r} can be left unhandled",
                                   stmt.span, event, z3.And(path.condition, z3.Not(condition)), reject_code)
                    path = path.when(condition)
                elif isinstance(stmt, ast.SeamAssignStatement):
                    declaration = self.state_types[stmt.target]
                    value = _coerce(evaluate(stmt.value, declaration), declaration[0])
                    path = replace(path, state={**path.state, stmt.target: value})
                elif isinstance(stmt, ast.ScreenSend):
                    declarations = {param.name: _type(param) for param in self.targets[stmt.target].params}
                    arguments = {
                        name: _coerce(evaluate(arg, declarations[name]), declarations[name][0])
                        for name, arg in stmt.args
                    }
                    pending = path.pending[stmt.target]
                    self.check("LXU206", f"send {stmt.target} can run with a request already pending",
                               stmt.span, event, z3.And(path.condition, pending > 0))
                    contract = self.contracts.get(stmt.target)
                    if contract and contract.preconditions:
                        bindings = [
                            _sym_equal(contract.params[name], arg) for name, arg in arguments.items()
                        ]
                        # Bind lookup fields to their mirrors in the draft at the send site.
                        bindings.extend(
                            z3.Or(*(_sym_equal(value, path.state[name]) for name in state_names))
                            for value, state_names in contract.mirrors
                        )
                        for pre, condition in contract.preconditions:
                            self.check("LXU203", f"send {stmt.target} does not establish {expression_to_source(pre.condition)}",
                                       stmt.span, event, z3.And(path.condition, *bindings, z3.Not(condition)))
                    path = replace(path, pending={**path.pending, stmt.target: pending + 1})
            yield path

        return list(walk(handler.body, start))

    def build(self):
        self.initial = {}
        self.initial_defined = z3.BoolVal(True)
        for value in self.screen.state:
            side = []
            result = self.evaluate(value.expression, self.initial, expected=_type(value), side=side)
            self.initial[value.name] = _coerce(result, value.type_name)
            defined = self.check_defined(side, value.span, None, self.initial_defined)
            self.initial_defined = z3.And(self.initial_defined, defined)
        stitch = self.types.resolved.stitches[self.screen.stitch].stitch
        items = {item.name: item for item in stitch.items}
        for handler in self.screen.handlers:
            if handler.kind == "stitch":
                declarations = [_type(param) for param in items[handler.name].params]
            elif handler.kind == "navigate":
                declarations = [self.state_types[self.screen.routes[0].field]]
            else:
                if handler.name not in self.pending:
                    continue
                declarations = [("String", ())] if handler.kind == "reject" else [_accept_type(self.targets[handler.name])]
            input_types = dict(zip(handler.params, declarations))
            if handler.kind == "reject":
                contract = self.contracts.get(handler.name)
                cases = list(contract.rejects.items()) if contract else []
                if self.scoped:
                    # The transport can reject with codes outside the contract.
                    cases.append((None, True))
            else:
                cases = [(None, True)]
            for code, certain in cases:
                index = len(self.events)
                inputs, domains = self.allocate(input_types, f"event:{index}")
                pending = dict(self.pending)
                condition = z3.And(*domains)
                if handler.kind in {"accept", "reject"}:
                    condition = z3.And(condition, pending[handler.name] > 0)
                    pending[handler.name] -= 1
                if code is not None:
                    condition = z3.And(condition, inputs[handler.params[0]] == code)
                elif handler.kind == "reject" and contract:
                    condition = z3.And(condition, *(inputs[handler.params[0]] != known for known in contract.rejects))
                name = handler.name if handler.kind == "stitch" else (
                    "navigate" if handler.kind == "navigate" else f"{handler.kind} {handler.name}"
                )
                event = _Event(name, handler.kind, inputs, certain=certain)
                event.paths = self.run_handler(handler, index, inputs, input_types,
                                               _Path(self.state, pending, condition), code)
                self.events.append(event)
                for path in event.paths:
                    if self.scoped:
                        scope = self.screen.scopes[0].field
                        changed = z3.Not(_sym_equal(path.state[scope], self.state[scope]))
                        for field in self.scoped:
                            reset = _sym_equal(path.state[field], self.initial[field])
                            self.check("LXU207", f"{name} can change scope {scope!r} without resetting {field!r}",
                                       handler.span, index, z3.And(path.condition, changed, z3.Not(reset)), code)
                    for inv, defined, formula in self.invariants(path.state, path.condition, index):
                        diagnostic = "LXU205" if code is not None else "LXU201"
                        self.check(diagnostic, f"{name} can violate invariant {inv.name}", handler.span,
                                   index, z3.And(path.condition, defined, z3.Not(formula)), code)
        for inv, defined, formula in self.invariants(self.initial, self.initial_defined, None):
            self.check("LXU201", f"initial state can violate invariant {inv.name}", inv.span, None,
                       z3.And(self.initial_defined, defined, z3.Not(formula)))

    def facts(self):
        """Infer inductive bounds and relationships between pending counts and UI flags."""
        predicates = []
        for name, (type_name, args) in self.state_types.items():
            if type_name == "Bool":
                predicates.extend([(name, None, True), (name, None, False)])
            elif type_name == "Enum":
                predicates.extend((name, variant, True) for variant in args)
        candidates = [(target, None, bound, True) for target in self.pending for bound in (0, 1)]
        candidates.extend((target, *predicate) for target in self.pending for predicate in predicates)

        def formula(fact, state, pending):
            target, name, variant, polarity = fact
            if name is None:
                return pending[target] <= variant
            value = state[name] if variant is None else state[name] == variant
            return z3.Implies(pending[target] > 0, value if polarity else z3.Not(value))

        paths = [path for event in self.events for path in event.paths]
        while candidates:
            before = [formula(fact, self.state, self.pending) for fact in candidates]
            premise = z3.And(self.domains, *before)
            preserved = [
                fact for fact in candidates
                if _status(z3.And(premise, z3.Or(*(
                    z3.And(path.condition, z3.Not(formula(fact, path.state, path.pending))) for path in paths
                )))) == z3.unsat
            ]
            if len(preserved) == len(candidates):
                return before
            candidates = preserved
        return []

    def scope_premise(self, facts, invariants):
        premise = z3.And(self.domains, *facts, self.initial_defined)
        with_invariants = z3.And(premise, *invariants)
        invariant_spans = {inv.span for inv in self.screen.invariants}
        # Use invariants only when they are defined and preserved on all commits.
        if all(
            _status(check.violation if check.event is None else z3.And(with_invariants, check.violation)) == z3.unsat
            for check in self.checks
            if check.code in {"LXU201", "LXU205"} or (check.code == "LXU202" and check.span in invariant_spans)
        ):
            premise = with_invariants

        # Infer which fields stay at their startup values, including fields that
        # handlers assign back to that same value.
        candidates = {name: _sym_equal(value, self.initial[name]) for name, value in self.state.items()}
        paths = [path for event in self.events for path in event.paths]
        while candidates:
            before = z3.And(premise, *candidates.values())
            preserved = {
                name: equality for name, equality in candidates.items()
                if _status(z3.And(before, z3.Or(*(
                    z3.And(path.condition, z3.Not(_sym_equal(path.state[name], self.initial[name])))
                    for path in paths
                )))) == z3.unsat
            }
            if len(preserved) == len(candidates):
                return before
            candidates = preserved
        return premise

    def bounded_trace(self, check):
        if check.event is None:
            answer = _status(check.violation)
            return answer, [] if answer == z3.sat else None
        if not self.events[check.event].certain:
            return z3.unknown, None

        following, _ = self.allocate(self.state_types, "following")
        pending_after = {name: z3.Int(f"following_pending:{name}") for name in self.pending}
        choice = z3.Int("event_choice")

        def eq(left, right):
            return z3.And(*(_sym_equal(left[name], right[name]) for name in left))

        transitions = z3.Or(*(
            z3.And(choice == index, path.condition, eq(following, path.state), eq(pending_after, path.pending))
            for index, event in enumerate(self.events) if event.certain for path in event.paths
        ))
        solver = _solver()
        initial = eq(self.state, self.initial)
        solver.add(self.initial_defined, initial,
                   *(count == 0 for count in self.pending.values()))

        def components(term):
            return [term.is_some, term.value] if isinstance(term, Z3Optional) else [term]

        snapshots = {}
        for state, after in ((self.state, following), (self.pending, pending_after)):
            for name, term in state.items():
                snapshots.update(zip(components(term), components(after[name])))
        all_vars = set(get_vars(z3.And(transitions, check.violation, choice == 0)))
        # Startup values such as generated UUIDs are shared by every frame.
        all_vars.difference_update(get_vars(z3.And(initial, self.initial_defined)))
        all_vars.update(snapshots)
        all_vars.update(snapshots.values())
        before = {var: var for var in snapshots}
        frames = []
        undecided = False
        for _ in range(_TRACE_LIMIT):
            frame = {var: z3.FreshConst(var.sort()) for var in all_vars}
            frame.update(before)
            frames.append(frame)
            substitutions = list(frame.items())
            solver.add(z3.substitute(self.domains, *substitutions))
            solver.push()
            solver.add(frame[choice] == check.event, z3.substitute(check.violation, *substitutions))
            answer = solver.check()
            if answer == z3.sat:
                model = solver.model()
                trace = []
                for step in frames:
                    index = model.eval(step[choice]).as_long()
                    event = self.events[index]
                    inputs = {
                        name: _value(model, _substitute(value, list(step.items())))
                        for name, value in event.inputs.items()
                    }
                    trace.append({"event": event.name, "kind": event.kind, "args": inputs})
                return answer, trace
            undecided |= answer == z3.unknown
            solver.pop()
            solver.add(z3.substitute(transitions, *substitutions))
            before = {var: frame[after] for var, after in snapshots.items()}
        return (z3.unknown if undecided else z3.unsat), None

    def verify(self):
        self.build()
        facts = self.facts()
        invariants = []
        for inv in self.screen.invariants:
            side = []
            formula = self.evaluate(inv.expression, self.state, side=side)
            invariants.append(z3.And(formula, *(condition.formula for condition in side)))
        premise = z3.And(self.domains, *invariants, *facts)
        scope_premise = self.scope_premise(facts, invariants) if self.scoped else None
        grouped = {}
        for check in self.checks:
            key = check.code, check.message, check.span, check.event, check.reject_code
            if key in grouped:
                check = replace(check, violation=z3.Or(grouped[key].violation, check.violation))
            grouped[key] = check
        for check in grouped.values():
            if z3.is_false(check.violation):
                continue
            if check.code == "LXU207":
                condition = z3.And(scope_premise, check.violation)
            else:
                condition = check.violation if check.event is None else z3.And(premise, check.violation)
            answer = _status(condition)
            if answer == z3.unsat:
                continue
            if check.code == "LXU202":
                self.report(check.code, check.message, check.span)
                continue
            _, trace = self.bounded_trace(check)
            if trace is not None:
                self.report(check.code, check.message, check.span, trace=trace, reject_code=check.reject_code)
            elif check.code == "LXU207":
                self.report(check.code, f"scoped state reset could not be proved ({check.message})",
                            check.span, reject_code=check.reject_code)
            elif answer == z3.sat and check.code == "LXU203":
                solver = _solver()
                solver.add(condition)
                counterexample = None
                if solver.check() == z3.sat:
                    model = solver.model()
                    counterexample = {
                        "state": _value(model, self.state),
                        "event": self.events[check.event].name,
                        "args": _value(model, self.events[check.event].inputs),
                    }
                self.report(check.code, check.message, check.span, counterexample=counterexample)
            else:
                self.report("LXU202", f"{check.message}; verification undecided within {_TRACE_LIMIT} events",
                            check.span, reject_code=check.reject_code)


def _substitute(value, substitutions):
    if isinstance(value, Z3Optional):
        return replace(value, is_some=z3.substitute(value.is_some, *substitutions),
                       value=z3.substitute(value.value, *substitutions))
    if isinstance(value, dict):
        return {key: _substitute(term, substitutions) for key, term in value.items()}
    if isinstance(value, z3.ExprRef):
        return z3.substitute(value, *substitutions)
    return value


def verify_screens(resolved, transitions):
    screens, diagnostics, server_checked = [], [], []
    for system in resolved.systems.values():
        if not system.system.screens:
            continue
        types = _Types(system)
        targets = {item.contract: item for item in [*transitions.transitions, *transitions.queries]
                   if item.system == system.name}
        for declaration in system.system.screens:
            try:
                screen = _Screen(types, declaration, targets)
                screen.verify()
                findings = screen.diagnostics
                server_checked.extend(screen.server_checked)
            except (SymbolicUnsupported, z3.Z3Exception) as exc:
                scoped = [item.name for item in declaration.state if item.scoped]
                code, severity = ("LXU207", "error") if scoped else ("LXU202", "warning")
                reason = f"cannot prove resets for {', '.join(scoped)}" if scoped else "verification undecided"
                findings = [{
                    "stage": "screen_verify", "code": code, "severity": severity,
                    "system": system.name, "screen": declaration.name,
                    "message": f"screen {declaration.name}: {reason} ({exc})",
                    "span": declaration.span.as_dict() if declaration.span else None,
                }]
            status = screen_status(findings)
            screens.append({"system": system.name, "screen": declaration.name, "status": status})
            diagnostics.extend(findings)
    return {"status": screen_status(diagnostics), "screens": screens,
            "diagnostics": diagnostics, "server_checked": server_checked}


def screen_status(diagnostics):
    if any(item["severity"] == "error" for item in diagnostics):
        return "failed"
    if any(item["code"] == "LXU202" for item in diagnostics):
        return "undecided"
    return "passed"
