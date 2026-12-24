"""Emit the canonical UI IR for resolved Loom screens."""

import json

from skylang.loom.ast import nodes as ast
from skylang.loom.ir.transition import expression_to_source

SCHEMA = "skylang.ui_ir.v0.1"


def _value(value: ast.ScreenValue, key: str) -> dict:
    name = value.type_name
    if name == "Enum" or name == "Optional<Enum>":
        enum = f"Enum({','.join(value.type_args)})"
        name = enum if name == "Enum" else f"Optional<{enum}>"
    entry = {"name": value.name, "type": name, key: expression_to_source(value.expression)}
    if value.scoped:
        entry["scoped"] = True
    if value.mirrors:
        entity, field = value.mirrors
        entry["mirrors"] = {"entity": entity, "field": field}
    return entry


def _body(statements: list[ast.ScreenStatement], sends: set[str]) -> list[dict]:
    body = []
    for stmt in statements:
        if isinstance(stmt, ast.SeamAssignStatement):
            body.append({"kind": "assign", "target": stmt.target, "value": expression_to_source(stmt.value)})
        elif isinstance(stmt, ast.ScreenIf):
            body.append({
                "kind": "if", "condition": expression_to_source(stmt.condition),
                "then": _body(stmt.then_body, sends), "else": _body(stmt.else_body, sends),
            })
        elif isinstance(stmt, ast.SeamEnsureStatement):
            body.append({"kind": "ensure", "condition": expression_to_source(stmt.condition), "reject": stmt.reject_code})
        elif isinstance(stmt, ast.ScreenSend):
            sends.add(stmt.target)
            body.append({
                "kind": "send", "target": stmt.target,
                "args": {name: expression_to_source(expr) for name, expr in stmt.args},
            })
    return body


def ui_ir(program: ast.Program) -> dict | None:
    screens = []
    for system in sorted(program.systems, key=lambda item: item.name):
        for screen in sorted(system.screens, key=lambda item: item.name):
            sends: set[str] = set()
            route = screen.routes[0] if screen.routes else None
            handlers = [
                {"kind": h.kind, "name": h.name, "params": h.params, "body": _body(h.body, sends)}
                for h in sorted(screen.handlers, key=lambda h: (h.kind, h.name))
            ]
            entry = {
                "system": system.name,
                "name": screen.name,
                "stitch": screen.stitch,
                "state": [_value(field, "init") for field in screen.state],
                "derives": [_value(value, "expression") for value in screen.derives],
                "invariants": [
                    {"name": item.name, "expression": expression_to_source(item.expression)}
                    for item in screen.invariants
                ],
                "route": {"field": route.field, "arms": dict(route.arms)} if route else None,
                "handlers": handlers,
                "sends": sorted(sends),
            }
            if screen.scopes:
                entry["scope"] = screen.scopes[0].field
            if screen.collections:
                entry["collections"] = [
                    {"name": item.name, "item_type": item.item_type} for item in screen.collections
                ]
            screens.append(entry)
    return {"schema": SCHEMA, "screens": screens} if screens else None


def ui_ir_json(ir: dict) -> str:
    return json.dumps(ir, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
