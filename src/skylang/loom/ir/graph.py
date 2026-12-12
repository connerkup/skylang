from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, get_args

from skylang.loom.ast.nodes import EmitStatement, Expression, Program, SaveStatement, Statement, System
from skylang.loom.ir.transition import (
    Transition,
    TransitionProgram,
    expression_to_source,
    lower_program,
)


@dataclass
class GraphNode:
    id: str
    kind: str
    attrs: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GraphEdge:
    source: str
    target: str
    kind: str
    attrs: Dict[str, Any] = field(default_factory=dict)


@dataclass
class GraphIR:
    nodes: List[GraphNode] = field(default_factory=list)
    edges: List[GraphEdge] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "nodes": [
                {"id": n.id, "kind": n.kind, "attrs": n.attrs} for n in self.nodes
            ],
            "edges": [
                {
                    "source": e.source,
                    "target": e.target,
                    "kind": e.kind,
                    "attrs": e.attrs,
                }
                for e in self.edges
            ],
        }


_EXPR_TYPES = get_args(Expression)
_STMT_TYPES = get_args(Statement)


def _operation_dict(operation) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"kind": type(operation).__name__}
    for key, value in vars(operation).items():
        if key == "span":
            continue
        if isinstance(value, list):
            items: List[Any] = []
            for item in value:
                if isinstance(item, _STMT_TYPES):
                    items.append(_operation_dict(item))
                elif isinstance(item, _EXPR_TYPES):
                    items.append(expression_to_source(item))
                else:
                    items.append(item)
            payload[key] = items
        elif isinstance(value, dict):
            payload[key] = {
                name: expression_to_source(expr) if isinstance(expr, _EXPR_TYPES) else expr
                for name, expr in value.items()
            }
        elif isinstance(value, _EXPR_TYPES):
            payload[key] = expression_to_source(value)
        else:
            payload[key] = value
    return payload


def _nid(system: str, kind: str, name: str) -> str:
    return f"{system}/{kind}:{name}"


def _system_graph(system: System, transitions: List[Transition]) -> GraphIR:
    g = GraphIR()
    g.nodes.append(GraphNode(system.name, "system", {"name": system.name}))
    for record in getattr(system, "records", []):
        rid = _nid(system.name, "record", record.name)
        g.nodes.append(
            GraphNode(
                rid,
                "record",
                {
                    "fields": [
                        {"name": f.name, "type": f.type_name, "args": f.type_args}
                        for f in record.fields
                    ]
                },
            )
        )
        g.edges.append(GraphEdge(system.name, rid, "declares"))
    for entity in system.entities:
        eid = _nid(system.name, "entity", entity.name)
        g.nodes.append(
            GraphNode(
                eid,
                "entity",
                {
                    "fields": [
                        {"name": f.name, "type": f.type_name, "args": f.type_args}
                        for f in entity.fields
                    ],
                    "invariants": [
                        {
                            "name": i.name,
                            "expression": expression_to_source(i.expression),
                        }
                        for i in entity.invariants
                    ],
                    "uniques": [u.fields for u in getattr(entity, "uniques", [])],
                    "foreign_keys": [
                        {"field": f.name, "target": f.type_name[4:-1]}
                        for f in entity.fields
                        if f.type_name.startswith("Ref<") and f.type_name.endswith(">")
                    ],
                },
            )
        )
        g.edges.append(GraphEdge(system.name, eid, "declares"))
    for p in getattr(system, "principals", []):
        pid = _nid(system.name, "principal", p.name)
        g.nodes.append(
            GraphNode(
                pid,
                "principal",
                {
                    "fields": [
                        {"name": f.name, "type": f.type_name, "args": f.type_args}
                        for f in p.fields
                    ]
                },
            )
        )
        g.edges.append(GraphEdge(system.name, pid, "declares"))
    for pol in getattr(system, "policies", []):
        pol_id = _nid(system.name, "policy", pol.name)
        g.nodes.append(
            GraphNode(
                pol_id,
                "policy",
                {
                    "entity": pol.entity,
                    "field": pol.field_name,
                    "expression": expression_to_source(pol.expression),
                },
            )
        )
        g.edges.append(GraphEdge(system.name, pol_id, "declares"))
    for store in system.stores:
        sid = _nid(system.name, "store", store.name)
        g.nodes.append(
            GraphNode(sid, "store", {"kind": store.kind, "entities": store.entities})
        )
        g.edges.append(GraphEdge(system.name, sid, "declares"))
        for ent in store.entities:
            g.edges.append(
                GraphEdge(sid, _nid(system.name, "entity", ent), "stores")
            )
    for stream in system.streams:
        qid = _nid(system.name, "stream", stream.name)
        g.nodes.append(
            GraphNode(qid, "stream", {"kind": stream.kind, "payload": stream.payload})
        )
        g.edges.append(GraphEdge(system.name, qid, "declares"))
        if stream.payload:
            g.edges.append(
                GraphEdge(
                    qid, _nid(system.name, "entity", stream.payload), "carries"
                )
            )
    for contract in system.contracts:
        transition = next(
            item
            for item in transitions
            if item.contract == contract.name and item.system == system.name
        )
        cid = _nid(system.name, "contract", contract.name)
        g.nodes.append(
            GraphNode(
                cid,
                "contract",
                {
                    "params": [
                        {"name": p.name, "type": p.type_name} for p in contract.params
                    ],
                    "guarantees": contract.guarantees,
                    "operations": [
                        _operation_dict(operation)
                        for operation in transition.operations
                    ],
                    "idempotency": transition.idempotency_param,
                    "guarantee_scope": transition.guarantee_scope,
                    "modifiers": contract.modifiers,
                    "lock_order": [
                        {"table": t, "binding": b, "key": k}
                        for t, b, k in transition.lock_order
                    ],
                },
            )
        )
        g.edges.append(GraphEdge(system.name, cid, "declares"))
        for access in transition.reads:
            g.edges.append(
                GraphEdge(
                    cid, _nid(system.name, "store", access.resource), "reads"
                )
            )
        for operation in transition.operations:
            if isinstance(operation, SaveStatement):
                g.edges.append(
                    GraphEdge(
                        cid, _nid(system.name, "store", operation.store), "writes"
                    )
                )
            elif isinstance(operation, EmitStatement):
                g.edges.append(
                    GraphEdge(
                        cid,
                        _nid(system.name, "stream", operation.stream),
                        "durable_intent",
                    )
                )
    for view in system.views:
        vid = _nid(system.name, "view", view.name)
        g.nodes.append(
            GraphNode(
                vid,
                "view",
                {
                    "binds": view.binds,
                    "layout": view.layout,
                    "style": view.style,
                    "inputs": [i.name for i in view.inputs],
                    "actions": [a.name for a in view.actions],
                },
            )
        )
        g.edges.append(GraphEdge(system.name, vid, "declares"))
        g.edges.append(
            GraphEdge(vid, _nid(system.name, "contract", view.binds), "binds")
        )
        if view.style:
            surface_name = view.style.split(".", 1)[0]
            g.edges.append(
                GraphEdge(
                    vid, _nid(system.name, "surface", surface_name), "styles_from"
                )
            )
    for surface in system.surfaces:
        sid = _nid(system.name, "surface", surface.name)
        g.nodes.append(
            GraphNode(
                sid,
                "surface",
                {
                    "media": surface.media,
                    "path": surface.path,
                    "mode": surface.mode,
                    "authority": surface.authority,
                },
            )
        )
        g.edges.append(GraphEdge(system.name, sid, "declares"))
    return g


def build_graph_ir(
    program: Program, transitions: TransitionProgram | None = None
) -> GraphIR:
    transitions = transitions or lower_program(program)
    merged = GraphIR()
    for system in program.systems:
        part = _system_graph(
            system,
            [item for item in transitions.transitions if item.system == system.name],
        )
        merged.nodes.extend(part.nodes)
        merged.edges.extend(part.edges)
    return merged
