"""Emit TypeScript screen stores and their browser and React adapters."""

from dataclasses import replace
import json
import re
from string import Template

from skylang.loom.ast import nodes as ast
from skylang.loom.emitters.sql import _col
from skylang.loom.emitters.typescript import _ts_expr, _ts_type
from skylang.loom.ir.transition import TransitionProgram, _unwrap_optional
from skylang.loom.semantics.resolution import ResolvedSystem
from skylang.loom.semantics.screens import STRING, _accept_type, _expr_type, _nodes, _type


def _quote(value: str) -> str:
    return json.dumps(value)


def _screen_type(declaration, resolved: ResolvedSystem) -> str:
    name, args = declaration
    inner = _unwrap_optional(name)
    if inner:
        return "null" if inner == "None" else f"{_screen_type((inner, args), resolved)} | null"
    if name == "Enum" and args:
        return " | ".join(map(_quote, args))
    types = {*resolved.records, *resolved.entities, *resolved.principals, *resolved.adts}
    rendered = _ts_type(name, resolved.refinements)
    return re.sub(r"\b\w+\b", lambda m: f"SDK.{m[0]}" if m[0] in types else m[0], rendered)


def _expression(expr, names, scope, resolved, uuid="(yield)"):
    def child(node):
        return ast.NameExpr(_expression(node, names, scope, resolved, uuid))

    if isinstance(expr, ast.NameExpr):
        return names.get(expr.name, _quote(expr.name))
    if isinstance(expr, ast.LiteralExpr) and isinstance(expr.value, str):
        return _quote(expr.value)
    if isinstance(expr, ast.FieldExpr):
        target = child(expr.target)
        ty = _expr_type(expr.target, scope, resolved)
        if ty and not _unwrap_optional(ty[0]):
            field = _col(expr.field) if ty[0] in resolved.entities else expr.field
            return f"({target.name})[{_quote(field)}]"
        if expr.field in {"isSome", "isNone"}:
            op = "!=" if expr.field == "isSome" else "=="
            return f"({target.name} {op} null)"
        return _ts_expr(replace(expr, target=target))
    if isinstance(expr, ast.CallExpr):
        if expr.function == "UUID.generate":
            return uuid
        if expr.function == "unwrapOr":
            return f"unwrapOr({', '.join(child(arg).name for arg in expr.args)})"
        return _ts_expr(replace(expr, args=[child(arg) for arg in expr.args]))
    if isinstance(expr, ast.UnaryExpr):
        return _ts_expr(replace(expr, operand=child(expr.operand)))
    if isinstance(expr, ast.BinaryExpr):
        left, right = child(expr.left), child(expr.right)
        if expr.op in {"==", "!="}:
            negate = "!" if expr.op == "!=" else ""
            return f"{negate}equal({left.name}, {right.name})"
        return _ts_expr(replace(expr, left=left, right=right))
    if isinstance(expr, ast.IfExpr):
        return _ts_expr(replace(expr, condition=child(expr.condition),
                                then_expr=child(expr.then_expr), else_expr=child(expr.else_expr)))
    return _ts_expr(expr)


def _statements(body, names, scope, resolved, principal_params, indent):
    def expr(node):
        return _expression(node, names, scope, resolved)

    lines = []
    for stmt in body:
        if isinstance(stmt, ast.SeamAssignStatement):
            lines.append(f"{indent}draft[{_quote(stmt.target)}] = {expr(stmt.value)};")
        elif isinstance(stmt, ast.SeamEnsureStatement):
            lines.append(f"{indent}if (!({expr(stmt.condition)})) return {{ refusal: {_quote(stmt.reject_code)} }};")
        elif isinstance(stmt, ast.ScreenIf):
            lines.append(f"{indent}if ({expr(stmt.condition)}) {{")
            lines.extend(_statements(stmt.then_body, names, scope, resolved, principal_params, indent + "  "))
            if stmt.else_body:
                lines.append(f"{indent}}} else {{")
                lines.extend(_statements(stmt.else_body, names, scope, resolved, principal_params, indent + "  "))
            lines.append(f"{indent}}}")
        elif isinstance(stmt, ast.ScreenSend):
            args = ", ".join(f"[{_quote(name)}]: {expr(value)}" for name, value in stmt.args)
            # The SDK obtains the principal from authentication.
            principal = principal_params.get(stmt.target)
            if principal:
                lines.extend([
                    f"{indent}{{",
                    f"{indent}  const {{ [{_quote(principal)}]: _principal, ...input }} = {{ {args} }};",
                    f"{indent}  effects.push({{ target: {_quote(stmt.target)}, input }});",
                    f"{indent}}}",
                ])
            else:
                lines.append(f"{indent}effects.push({{ target: {_quote(stmt.target)}, input: {{ {args} }} }});")
    return lines


def _union(name: str, arms: list[str], export: bool = False) -> str:
    members = "\n  | " + "\n  | ".join(arms) if arms else " never"
    return f"{'export ' if export else ''}type {name} ={members};"


def _emit_core(screen: ast.ScreenDecl, resolved: ResolvedSystem, transitions: TransitionProgram) -> str:
    system = resolved.system
    stitch = resolved.stitches[screen.stitch].stitch
    items = {item.name: item for item in stitch.items}
    route = screen.routes[0] if screen.routes else None
    scope_field = _quote(screen.scopes[0].field) if screen.scopes else None
    scope_type = f"State[{scope_field}]" if scope_field else "undefined"
    state = {value.name: _type(value) for value in screen.state}
    scope = {**state, **{value.name: _type(value) for value in screen.derives}}
    targets = {target.name: target for target in [*system.contracts, *system.queries, *getattr(system, "workflows", [])]}
    methods = {
        name: (f"run{name}" if isinstance(target, ast.WorkflowDecl) else name[:1].lower() + name[1:])
        for name, target in targets.items()
    }
    sends = sorted({stmt.target for stmt in _nodes(screen.handlers) if isinstance(stmt, ast.ScreenSend)})
    principal_params = {
        tr.contract: tr.principal_param[0]
        for tr in [*transitions.transitions, *transitions.queries]
        if tr.system == system.name and tr.principal_param
    }

    def fields(values):
        return "\n".join(f"  {_quote(value.name)}: {_screen_type(_type(value), resolved)};" for value in values)

    def event(name, params=()):
        return f'{{ type: {_quote(name)};' + "".join(
            f" {_quote(key)}: {_screen_type(ty, resolved)};" for key, ty in params
        ) + " }"

    events = [event(item.name, [(p.name, _type(p)) for p in item.params]) for item in stitch.items]
    public_event = "StitchEvent"
    if route:
        public_event += " | NavigateEvent"
    completions, effects, perform = [], [], []
    for name in sends:
        target, method = targets[name], methods[name]
        result = "result"
        result_type = f'Awaited<ReturnType<ScreenClient["{method}"]>>'
        if getattr(target, "outcomes", []):
            result = "result.result"
            result_type += '["result"]'
        completions.extend([f'{{ type: "accept {name}"; value: {result_type} }}',
                            event(f"reject {name}", [("code", STRING)])])
        effects.append(f'{{ target: {_quote(name)}; input: Parameters<ScreenClient["{method}"]>[0] }}')
        is_wf = isinstance(target, ast.WorkflowDecl)
        call_expr = (
            f"client.{method}({{ ...effect.input, runId: crypto.randomUUID() }})"
            if is_wf
            else f"client.{method}(effect.input, {{ idempotencyKey: crypto.randomUUID() }})"
        )
        perform.extend([
            f'      case {_quote(name)}:',
            '        event = await Promise.resolve()',
            f'          .then(() => {call_expr})',
            '          .then(',
            f'            (result) => ({{ type: "accept {name}", value: {result} }}),',
            f'            (error: unknown) => ({{ type: "reject {name}", code: rejectCode(error) }}),',
            '          );',
            '        break;',
        ])
    method_keys = " | ".join(_quote(methods[name]) for name in sends) or "never"
    state_fields = [fields(screen.state), *(
        f"  readonly {_quote(item.name)}: readonly SDK.{item.item_type}[];" for item in screen.collections
    )]
    types = [
        "export interface State {\n" + "\n".join(state_fields) + "\n}",
        f"export interface Derived {{\n{fields(screen.derives)}\n}}",
        f"export type ScreenClient = Pick<ReturnType<typeof SDK.createClient>, {method_keys}>;",
        _union("StitchEvent", events, export=True),
    ]
    if route:
        types.append(f'export type NavigateEvent = {event("navigate", [("target", state[route.field])])};')
    types.extend([f"export type ScreenEvent = {public_event};",
                  _union("Completion", completions), _union("Effect", effects)])

    init = []
    initial_names, initial_scope = {}, {}
    state_names = {name: f"draft[{_quote(name)}]" for name in state}
    for value in screen.state:
        rendered = _expression(value.expression, initial_names, initial_scope, resolved, "crypto.randomUUID()")
        init.append(f"  {state_names[value.name]} = {rendered};")
        initial_names[value.name] = state_names[value.name]
        initial_scope[value.name] = state[value.name]
    empty_collections = "".join(f", [{_quote(item.name)}]: Object.freeze([])" for item in screen.collections)

    derive_names = {value.name: f"derive{index}" for index, value in enumerate(screen.derives)}
    derive_calls = {name: f"{function}(draft)" for name, function in derive_names.items()}
    names = {**state_names, **derive_calls}
    derives = []
    for value in screen.derives:
        rendered = _expression(value.expression, names, scope, resolved)
        derives.append(
            f"function {derive_names[value.name]}(draft: State): Derived[{_quote(value.name)}] {{\n"
            f"  return {rendered};\n}}"
        )
    derived_fields = ", ".join(f"[{_quote(name)}]: {value}" for name, value in derive_calls.items())
    monitor = ""
    if screen.invariants:
        checks = []
        for invariant in screen.invariants:
            condition = _expression(invariant.expression, names, scope, resolved)
            message = _quote(f"Screen {screen.name} invariant {invariant.name} violated. Event trace: ")
            checks.append(f"  if (!({condition})) throw new Error({message} + \"[\" + trace.join(\",\") + \"]\");")
        monitor = "\n".join(["function assertInvariants(draft: State, trace: string[]) {", *checks, "}"])

    cases = []
    for handler in screen.handlers:
        kind, name = handler.kind, handler.name
        if kind == "stitch":
            tag = name
            params = [(param.name, _type(param)) for param in items[name].params]
        elif kind == "navigate":
            tag, params = "navigate", [("target", state[route.field])]
        elif name in sends:
            tag = f"{kind} {name}"
            params = [("code", STRING)] if kind == "reject" else [("value", _accept_type(targets[name]))]
        else:
            continue
        aliases = dict(zip(handler.params, params))
        local_names = {**names, **{alias: f"event[{_quote(key)}]" for alias, (key, _) in aliases.items()}}
        local_scope = {**scope, **{alias: ty for alias, (_, ty) in aliases.items()}}
        cases.append(f"    case {_quote(tag)}: {{")
        cases.extend(_statements(handler.body, local_names, local_scope, resolved, principal_params, "      "))
        cases.extend(["      break;", "    }"])

    switch = "\n".join(["  switch (event.type) {", *cases, "  }"]) if cases else ""
    route_table = ""
    history_selector = (
        f"entryKey: (state: Readonly<State>) => {scope_type} | string = (s) => s[{scope_field}]"
        if scope_field else "entryKey?: (state: Readonly<State>) => string"
    )
    no_route_selector = f", _{history_selector}" if scope_field else ""
    history = f"""export function bindHistory(_screen: Screen, _window: Window{no_route_selector}): () => void {{
  return () => {{}};
}}
"""
    route_read = "null"
    if route:
        arms = ", ".join(f"[{_quote(name)}]: {_quote(hash_)}" for name, hash_ in route.arms)
        route_table = f"const routes = {{ {arms} }} as const;"
        route_read = f"routes[state[{_quote(route.field)}]]"
        order = ", ".join(_quote(name) for name, _ in route.arms)
        history = _HISTORY.substitute(
            order=f"[{order}]",
            selector=history_selector,
            scope_setup=(
                f"  const scopeKey = {_quote(f'__skylangScope:{system.name}.{screen.name}')};\n"
                if scope_field else ""
            ),
            pushed_state="{ [scopeKey]: key }" if scope_field else "null",
            check_scope=_CHECK_HISTORY_SCOPE if scope_field else "",
            replace_if="!hasScope || entry[scopeKey] !== key || " if scope_field else "",
            replaced_state="{ ...entry, [scopeKey]: key }" if scope_field else "window.history.state",
        )

    effect_runner = ""
    if sends:
        effect_runner = """
  async function perform(effect: Effect): Promise<void> {
    let event: Completion;
    switch (effect.target) {
PERFORM
    }
    pending.set(effect.target, (pending.get(effect.target) ?? 1) - 1);
    apply(event);
  }
""".replace("PERFORM", "\n".join(perform))

    public_tags = [*items, "navigate"] if route else list(items)
    set_collection = ""
    collection_method = ""
    if screen.collections:
        collection_names = [_quote(item.name) for item in screen.collections]
        scope_value = f"state[{scope_field}]" if scope_field else "undefined"
        set_collection = _SET_COLLECTION.substitute(
            collection_names=", ".join(collection_names), collection_keys=" | ".join(collection_names),
            scope_type=scope_type, scope_value=scope_value,
        )
        collection_method = "    setCollection,\n"
    scoped_fields = [_quote(item.name) for item in screen.state if item.scoped]
    reset_collections = ""
    if scope_field and scoped_fields:
        scoped_resets = "".join(f", [{field}]: reset[{field}]" for field in scoped_fields)
        reset_collections = (
            f'    if (!("refusal" in result) && result.draft[{scope_field}] !== state[{scope_field}]) {{\n'
            "      const reset = initialState();\n"
            f"      result.draft = {{ ...result.draft{scoped_resets}{empty_collections} }};\n"
            "    }\n"
        )
    elif scope_field and screen.collections:
        reset_collections = (
            f'    if (!("refusal" in result) && result.draft[{scope_field}] !== state[{scope_field}]) {{\n'
            f"      result.draft = {{ ...result.draft{empty_collections} }};\n"
            "    }\n"
        )
    store = _STORE.substitute(
        route_read=route_read,
        effect_runner=effect_runner,
        trace_setup=("  const trace = opts.monitor ? [] as string[] : null;\n"
                     "  if (trace) assertInvariants(state, trace);" if monitor else ""),
        monitor_step=("    if (trace) {\n"
                      "      trace.push(JSON.stringify(event));\n"
                      '      assertInvariants("refusal" in result ? state : result.draft, trace);\n'
                      "    }" if monitor else ""),
        pending_state="  const pending = new Map<string, number>();" if sends else "",
        pending=_PENDING.strip("\n") if sends else "",
        notify=_NOTIFY_WITH_EFFECTS.strip("\n") if sends else "    if (notifyCommit) notify();",
        public_events=json.dumps(public_tags),
        pending_preview=" || [...pending.values()].some(count => count > 0)" if sends else "",
        set_collection=set_collection,
        collection_method=collection_method,
        reset_collections=reset_collections,
    )
    return "\n\n".join([
        'import type * as SDK from "../client";',
        "\n\n".join(types),
        _EXPRESSION_HELPERS.strip(),
        "\n".join(["function initialState(): State {", "  const draft: State = Object.create(null);",
                   *init, f"  return {{ ...draft{empty_collections} }};", "}"]),
        *derives,
        f"function calculate(draft: State): Readonly<Derived> {{\n  return {{ {derived_fields} }};\n}}",
        monitor,
        '\n'.join([
            "type Reduction = { refusal: string } | { draft: State; effects: Effect[] };",
            "",
            "function* reduce(state: State, event: ScreenEvent | Completion): Generator<void, Reduction, string> {",
            "  const draft = { ...state };", "  const effects: Effect[] = [];", switch,
            "  return { draft, effects };", "}",
        ]),
        route_table,
        store.strip(),
        history,
    ])


_EXPRESSION_HELPERS = """
function unwrapOptional<T>(value: T | null | undefined): T {
  if (value == null) throw new Error("OPTIONAL_UNWRAP");
  return value;
}

function unwrapOr<T>(value: T | null, fallback: T): T {
  return value ?? fallback;
}

function equal(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (left === null || right === null || typeof left !== "object" || typeof right !== "object") return false;
  if (Array.isArray(left) && Array.isArray(right) && left.length !== right.length) return false;
  const other = right as Record<string, unknown>;
  return Object.entries(left).every(([key, value]) => !Object.hasOwn(other, key) || equal(value, other[key]));
}

function rejectCode(error: unknown): string {
  return error !== null && typeof error === "object" && "code" in error && typeof error.code === "string"
    ? error.code : "REQUEST_FAILED";
}
void [unwrapOptional, unwrapOr, equal, rejectCode];
"""


_STORE = Template("""
export interface ScreenOptions {
  /** Check single-flight at runtime. Enabled by default. */
  dev?: boolean;
  /** Check screen invariants and retain the event trace for failures. */
  monitor?: boolean;
}

export function createScreen(client: ScreenClient, opts: ScreenOptions = {}) {
  void client;
  void opts;
  let state = Object.freeze(initialState());
$trace_setup
  let lastRefusal: string | null = null;
  const listeners = new Set<() => void>();
$pending_state
  const publicEvents = new Set<string>($public_events);

  function isPublicEvent(event: { type: string }): boolean {
    return publicEvents.has(event.type);
  }

  function notify() {
    for (const listener of [...listeners]) listener();
  }

  function evaluate(event: ScreenEvent | Completion, freshUuid: () => string): Reduction {
    // The reducer yields only when a Loom expression needs a fresh UUID.
    const reducer = reduce(state, event);
    let step = reducer.next();
    while (!step.done) step = reducer.next(freshUuid());
    return step.value;
  }

  function canDispatch(event: ScreenEvent): boolean {
    if (!isPublicEvent(event)$pending_preview) return false;
    // Loom UUIDs can only be compared for equality. A unique token models a fresh UUID.
    return !("refusal" in evaluate(event, () => Symbol() as unknown as string));
  }

  function apply(event: ScreenEvent | Completion) {
    const result = evaluate(event, () => crypto.randomUUID());
$reset_collections$monitor_step
    if ("refusal" in result) {
      if (lastRefusal !== result.refusal) {
        lastRefusal = result.refusal;
        notify();
      }
      return;
    }

$pending
    const changed = (Object.keys(result.draft) as (keyof State)[]).some(
      (key) => !Object.is(state[key], result.draft[key]),
    );
    const notifyCommit = changed || lastRefusal !== null;
    lastRefusal = null;
    if (changed) state = Object.freeze(result.draft);
$notify
  }
$effect_runner$set_collection
  return {
    getState: () => state,
    derived: () => calculate(state),
    dispatch: (event: ScreenEvent) => { if (isPublicEvent(event)) apply(event); },
    canDispatch,
$collection_method    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    route: () => $route_read,
    get lastRefusal() { return lastRefusal; },
  };
}

export type Screen = ReturnType<typeof createScreen>;
""")


_SET_COLLECTION = Template("""
  const collectionNames = new Set<string>([$collection_names]);

  function setCollection<Name extends $collection_keys>(
    name: Name, scopeValue: $scope_type, items: State[Name],
  ): void {
    if (scopeValue !== $scope_value || !collectionNames.has(name)) return;
    state = Object.freeze({ ...state, [name]: Object.freeze([...items]) });
    notify();
  }
""")


_PENDING = """
    const counts = new Map(pending);
    for (const effect of result.effects) {
      const count = counts.get(effect.target) ?? 0;
      if ((opts.dev ?? true) && count > 0) throw new Error(`send ${effect.target} while pending`);
      counts.set(effect.target, count + 1);
    }
    for (const [target, count] of counts) pending.set(target, count);
"""


_NOTIFY_WITH_EFFECTS = """
    try {
      if (notifyCommit) notify();
    } finally {
      for (const effect of result.effects) void perform(effect);
    }
"""


_CHECK_HISTORY_SCOPE = """    const entry = window.history.state;
    const hasScope = entry != null && Object.hasOwn(entry, scopeKey);
    if (hasScope && entry[scopeKey] !== key) {
      if (routeUrl(route).hash !== hash) window.history.replaceState(entry, "", routeUrl(route));
      return;
    }
"""


_HISTORY = Template("""export function bindHistory(
  screen: Screen, window: Window, $selector,
): () => void {
  const order: NavigateEvent["target"][] = $order;
  const routeUrl = (hash: string) => {
    const url = new URL(window.location.href);
    url.hash = hash;
    return url;
  };
$scope_setup  let route = screen.route();
  let key = entryKey?.(screen.getState());
  let navigating = false;

  const unsubscribe = screen.subscribe(() => {
    const next = screen.route();
    const nextKey = entryKey?.(screen.getState());
    const keyChanged = nextKey !== key;
    key = nextKey;
    if (next === route && !keyChanged) return;
    route = next;
    if (!navigating && (keyChanged || routeUrl(route).hash !== window.location.hash)) {
      window.history.pushState($pushed_state, "", routeUrl(route));
    }
  });

  function readHash(initial = false) {
    const hash = window.location.hash;
$check_scope    const index = order.findIndex((target) => routeUrl(routes[target]).hash === hash);
    navigating = true;
    try {
      if (index >= 0 && (initial || routeUrl(screen.route()).hash !== hash)) {
        // Walk back through the declared routes until the screen permits entry.
        for (let position = index; position >= 0; position--) {
          screen.dispatch({ type: "navigate", target: order[position] });
          if (screen.lastRefusal === null) break;
        }
      }
      route = screen.route();
      if (${replace_if}routeUrl(route).hash !== hash) {
        window.history.replaceState($replaced_state, "", routeUrl(route));
      }
    } finally {
      navigating = false;
    }
  }

  const navigate = () => readHash();
  readHash(true);
  window.addEventListener("popstate", navigate);
  window.addEventListener("hashchange", navigate);
  return () => {
    unsubscribe();
    window.removeEventListener("popstate", navigate);
    window.removeEventListener("hashchange", navigate);
  };
}
""")


_REACT = """import { useSyncExternalStore } from "react";

export function useScreen<State, Derived, Event, Route>(screen: {
  subscribe: (listener: () => void) => () => void;
  getState: () => State;
  derived: () => Derived;
  dispatch: (event: Event) => void;
  canDispatch: (event: Event) => boolean;
  route: () => Route;
  readonly lastRefusal: string | null;
}) {
  const state = useSyncExternalStore(screen.subscribe, screen.getState, screen.getState);
  const getRefusal = () => screen.lastRefusal;
  const lastRefusal = useSyncExternalStore(screen.subscribe, getRefusal, getRefusal);
  return { state, derived: screen.derived(), dispatch: screen.dispatch, canDispatch: screen.canDispatch,
           route: screen.route(), lastRefusal };
}
"""


def emit_screen_files(resolved: ResolvedSystem, transitions: TransitionProgram) -> dict[str, str]:
    screens = resolved.system.screens
    if not screens:
        return {}
    files = {f"screens/{screen.name}.ts": _emit_core(screen, resolved, transitions) for screen in screens}
    for screen in screens:
        stitch = resolved.stitches[screen.stitch].stitch
        hooks = {
            "data-lx-state": [field.name for field in screen.state],
            "data-lx-derive": [value.name for value in screen.derives],
            "data-lx-action": {item.name: [param.name for param in item.params] for item in stitch.items},
        }
        files[f"screens/{screen.name}.hooks.json"] = json.dumps(hooks, indent=2) + "\n"
    files["screens/react.ts"] = _REACT
    files["screens/index.ts"] = "".join(f'export * as {screen.name} from "./{screen.name}";\n' for screen in screens)
    files["screens/index.ts"] += 'export { useScreen } from "./react";\n'
    return files
