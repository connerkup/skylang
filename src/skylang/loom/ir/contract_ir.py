"""Canonical contract IR (`skylang.contract_ir.v1.1`): the source binding for E3 v2 certificates.

The E3 v2 checker derives every obligation from this IR instead of trusting the prover's list
(docs/MOUTH_E_Z3_TCB.md, v2 charter; format: docs/E3_CONTRACT_IR_V1.md). The parser and this
emitter are *not* trusted: the Rust front end (`skylang-core/src/contract_ir.rs`) emits the same
IR independently, and `tests/test_e3_contract_ir_parity.py` requires byte-identical digests.

Only what obligations depend on is kept. Anything outside the modelled fragment is recorded as
`["other"]`, which the checker must treat as unprovable (fail closed).
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional

from skylang.loom.ast import nodes as ast

SCHEMA = "skylang.contract_ir.v1.5"

_OPS = {"and": "&&", "or": "||", "not": "!"}


def _ty(name: str, args: Optional[List[str]] = None) -> str:
    text = f"{name}({','.join(args)})" if args and "<" not in name else name
    return "".join(text.split())


def expr_ir(e: Any) -> List[Any]:
    if isinstance(e, ast.LiteralExpr):
        v = e.value
        if v is None:
            return ["none"]
        if isinstance(v, bool):
            return ["bool", v]
        if isinstance(v, int):
            return ["int", v]
        if isinstance(v, Decimal):
            return ["dec", str(v)]
        return ["str", str(v)]
    if isinstance(e, ast.NameExpr):
        return ["name", e.name]
    if isinstance(e, ast.FieldExpr):
        return ["field", expr_ir(e.target), e.field]
    if isinstance(e, ast.UnaryExpr):
        return ["un", _OPS.get(e.op, e.op), expr_ir(e.operand)]
    if isinstance(e, ast.BinaryExpr):
        return ["bin", _OPS.get(e.op, e.op), expr_ir(e.left), expr_ir(e.right)]
    if isinstance(e, ast.CallExpr):
        return ["call", e.function, [expr_ir(a) for a in e.args]]
    return ["other"]


def _path(e: Any) -> Optional[str]:
    if isinstance(e, ast.NameExpr):
        return e.name
    if isinstance(e, ast.FieldExpr) and (base := _path(e.target)) is not None:
        return f"{base}.{e.field}"
    return None


def stmt_ir(s: Any) -> List[Any]:
    if isinstance(s, ast.LookupStatement):
        return ["lookup", s.binding, s.entity, expr_ir(s.key)]
    if isinstance(s, ast.EnsureStatement):
        return ["ensure", expr_ir(s.condition)]
    if isinstance(s, ast.LetStatement):
        return ["let", s.binding, _ty(s.type_ref) if s.type_ref else None, expr_ir(s.value)]
    if isinstance(s, ast.AssignmentStatement):
        target = _path(s.target)
        return ["assign", target, s.op, expr_ir(s.value)] if target else ["other"]
    if isinstance(s, ast.SetStatement):
        return ["assign", s.target, s.op, expr_ir(s.value)]
    if isinstance(s, ast.ConstructStatement):
        return ["construct", s.binding, s.entity, [[k, expr_ir(v)] for k, v in s.fields.items()]]
    if isinstance(s, ast.IfStatement):
        return ["if", expr_ir(s.condition), _body(s.then_body), _body(s.else_body)]
    if isinstance(s, ast.ReturnStatement):
        return ["return", expr_ir(s.value)]
    if isinstance(s, ast.OutcomeStatement):
        return ["outcome"]
    return ["other"]


def _body(stmts: List[Any]) -> List[Any]:
    # Saves are omitted: no obligation depends on them, and the indented syntax inserts
    # implicit saves that the Rust front end does not model.
    return [stmt_ir(x) for x in stmts if not isinstance(x, ast.SaveStatement)]


def contract_ir(program: ast.Program) -> Optional[Dict[str, Any]]:
    """IR of the first system (the one both E3 provers analyse), or None without a system."""
    sys0 = program.first_system() if program.systems else None
    if sys0 is None:
        return None
    entities = []
    for ent in sys0.entities:
        entities.append(
            {
                "name": ent.name,
                "fields": [[f.name, _ty(f.type_name, f.type_args)] for f in ent.fields],
                "invariants": [
                    [inv.name, expr_ir(inv.expression), inv.scope]
                    if getattr(inv, "scope", None)
                    else [inv.name, expr_ir(inv.expression)]
                    for inv in ent.invariants
                ],
                "transitions": [
                    [t.field_name, sorted([r.from_state, to] for r in t.rules for to in r.to_states)]
                    for t in getattr(ent, "transitions", [])
                ],
            }
        )
    functions = [
        [f"{decl.name}.{fn.name}", [[p.name, _ty(p.type_name, p.type_args)] for p in fn.params], _ty(fn.return_type),
         [expr_ir(x) for x in fn.requires], [expr_ir(x) for x in fn.ensures]]
        for decl in [*getattr(sys0, "forge_joints", []), *getattr(sys0, "fabric_decls", [])]
        for fn in decl.functions
    ]
    return {
        "schema": SCHEMA,
        "system": sys0.name,
        "principals": [
            [p.name, [[f.name, _ty(f.type_name, f.type_args)] for f in p.fields]]
            for p in getattr(sys0, "principals", [])
        ],
        "refinements": [
            [r.name, _ty(r.base_type, r.base_args), expr_ir(r.predicate) if r.predicate is not None else ["bool", True]]
            for r in getattr(sys0, "refinements", [])
        ],
        "entities": entities,
        "functions": sorted(functions, key=lambda f: f[0]),
        "policies": [
            [p.name, p.entity, p.field_name, expr_ir(p.expression), p.action]
            if getattr(p, "action", None)
            else [p.name, p.entity, p.field_name, expr_ir(p.expression)]
            for p in getattr(sys0, "policies", [])
        ],
        "relations": [
            [r.name, r.entity, [[b.fk_field, b.target_entity] for b in r.bindings], expr_ir(r.expression), r.scope]
            if getattr(r, "scope", None)
            else [r.name, r.entity, [[b.fk_field, b.target_entity] for b in r.bindings], expr_ir(r.expression)]
            for r in getattr(sys0, "relations", [])
        ],
        "contracts": [
            {
                "name": c.name,
                "params": [[p.name, _ty(p.type_name, p.type_args)] for p in c.params],
                "body": _body(c.body),
                **({"ensures": [expr_ir(e) for e in c.ensures]} if getattr(c, "ensures", []) else {}),
            }
            for c in sys0.contracts
        ],
    }


def canonical_json(ir: Dict[str, Any]) -> str:
    return json.dumps(ir, sort_keys=True, separators=(",", ":"))  # ensure_ascii=True, like skylang-e3 json.rs


def ir_digest(ir: Dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(ir).encode("utf-8")).hexdigest()
