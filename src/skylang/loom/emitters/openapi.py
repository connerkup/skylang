"""OpenAPI 3 boundary emit from Loom contracts (proof-potent emit V2).

Derives HTTP paths and request schemas from contracts so the API boundary
stays aligned with TypeScript router emission. Structural only — not a proved
UI path; not sealed-mvp TCB.
"""

from __future__ import annotations

from collections.abc import Iterator
import json
from typing import Any

from skylang.loom.ast.nodes import (
    AggregateStatement,
    EnsureStatement,
    ForStatement,
    IfStatement,
    LookupStatement,
    NameExpr,
    Statement,
    System,
    WhereStatement,
    WhileStatement,
)
from skylang.loom.emitters.sql import _col
from skylang.loom.ir.transition import (
    Transition,
    TransitionProgram,
    _return_values,
    _unwrap_list,
    _unwrap_map,
    _unwrap_optional,
    _unwrap_page,
    lower_queries,
    lower_system,
)


def _openapi_type(
    type_name: str,
    record_names: set[str] | None = None,
    refinements: dict[str, Any] | None = None,
    adt_names: set[str] | None = None,
) -> dict[str, Any]:
    if refinements and type_name in refinements:
        return {**_openapi_type(refinements[type_name].base_type, record_names, refinements, adt_names), "x-refinement": type_name}
    opt_inner = _unwrap_optional(type_name)
    if opt_inner is not None:
        return {**_openapi_type(opt_inner, record_names, refinements, adt_names), "nullable": True}
    list_info = _unwrap_list(type_name)
    if list_info is not None:
        elem_t, bound = list_info
        return {
            "type": "array",
            "maxItems": bound,
            "items": _openapi_type(elem_t, record_names, refinements, adt_names),
        }
    map_info = _unwrap_map(type_name)
    if map_info is not None:
        _kt, vt, bound = map_info
        return {
            "type": "object",
            "maxProperties": bound,
            "additionalProperties": _openapi_type(vt, record_names, refinements, adt_names),
        }
    if adt_names and type_name in adt_names:
        return {"type": "object", "x-adt": type_name}
    if record_names and type_name in record_names:
        return {"$ref": f"#/components/schemas/{type_name}"}
    if type_name.startswith("Ref<") and type_name.endswith(">"):
        return {"type": "string", "format": "uuid", "x-ref": type_name[4:-1]}
    if type_name == "Int":
        return {"type": "integer"}
    if type_name in {"Quantity", "Timestamp"}:
        return {"type": "integer", "format": "int64"}
    if type_name == "Bool":
        return {"type": "boolean"}
    if type_name == "Currency":
        return {"type": "number"}
    if type_name == "UUID":
        return {"type": "string", "format": "uuid"}
    if type_name == "Email":
        return {"type": "string", "format": "email"}
    return {"type": "string"}


def _walk_operations(operations: list[Statement]) -> Iterator[Statement]:
    for op in operations:
        yield op
        if isinstance(op, IfStatement):
            yield from _walk_operations(op.then_body)
            yield from _walk_operations(op.else_body)
        elif isinstance(op, (ForStatement, WhileStatement)):
            yield from _walk_operations(op.body)


def _reject_codes(system: System, contract_name: str, transitions: TransitionProgram | None) -> list[str]:
    selected = (
        transitions.for_contract(contract_name, system=system.name)
        if transitions is not None
        else next(item for item in lower_system(system) if item.contract == contract_name)
    )
    return list(dict.fromkeys(
        op.reject_code
        for op in _walk_operations(selected.operations)
        if isinstance(op, (LookupStatement, EnsureStatement)) and op.reject_code
    ))


def _path_for_contract(contract_name: str) -> str:
    return f"/{contract_name.lower()}"


def _query_included_fields(query: Transition) -> dict[str, dict[str, str]]:
    if not query.query_includes:
        return {}
    reads = {op.binding: op.entity for op in query.operations if isinstance(op, WhereStatement)}
    if query.query_page_binding:
        returned_reads = {query.query_page_binding}
    else:
        returned = {
            value.name if isinstance(value, NameExpr) else None
            for value in _return_values(query.operations)
        }
        # A return expression may still carry rows from a joined read.
        returned_reads = returned if returned.issubset(reads) else reads.keys()
    fields: dict[str, dict[str, str]] = {}
    for binding, joins in query.query_includes.items():
        if binding in returned_reads:
            fields.setdefault(reads[binding], {}).update((join.field, join.target) for join in joins)
    return fields


def _query_reject_codes(query: Transition) -> list[str]:
    codes: list[str] = []
    if query.query_page_binding:
        codes.append("INVALID_CURSOR")
    if any(isinstance(op, AggregateStatement) for op in _walk_operations(query.operations)):
        codes.append("AGGREGATE_OVERFLOW")
    return codes


def _nullable_schema(schema: dict[str, Any]) -> dict[str, Any]:
    if "type" in schema:
        return {**schema, "nullable": True}
    # OpenAPI 3.0 ignores siblings of a reference and requires a type for nullable.
    return {"anyOf": [schema, {"type": "object", "nullable": True, "enum": [None]}]}


def emit_openapi_system(
    system: System,
    transitions: TransitionProgram | None = None,
) -> dict[str, Any]:
    """Build an OpenAPI 3.0 document for one system's contracts and queries."""
    records = getattr(system, "records", [])
    principals = getattr(system, "principals", [])
    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    adt_names = {a.name for a in getattr(system, "adts", [])}
    record_names = {r.name for r in records} | {p.name for p in principals}
    paths: dict[str, Any] = {}
    for contract in system.contracts:
        path = _path_for_contract(contract.name)
        props = {
            param.name: _openapi_type(param.type_name, record_names, refinements, adt_names)
            for param in contract.params
        }
        required = [param.name for param in contract.params]
        reject_codes = _reject_codes(system, contract.name, transitions)
        error_enum = reject_codes + [
            "IDEMPOTENCY_KEY_REUSED",
            "IDEMPOTENCY_CLAIM_LOST",
            "TRANSACTION_FAILURE",
        ]
        error_schema: dict[str, Any] = {
            "type": "object",
            "required": ["error"],
            "properties": {
                "error": {"type": "string", "enum": error_enum},
            },
        }

        responses: dict[str, Any] = {
            "200": {
                "description": f"{contract.name} succeeded",
                "content": {
                    "application/json": {
                        "schema": {"description": "Contract result body"},
                    }
                },
            },
            "400": {
                "description": "Guard / validation rejection",
                "content": {"application/json": {"schema": error_schema}},
            },
            "404": {
                "description": "Lookup miss",
                "content": {"application/json": {"schema": error_schema}},
            },
            "409": {
                "description": "Idempotency conflict (ExactlyOnce)",
                "content": {"application/json": {"schema": error_schema}},
            },
            "500": {
                "description": "Transaction failure",
                "content": {"application/json": {"schema": error_schema}},
            },
        }
        guarantees = list(contract.guarantees)
        description_parts = [f"Loom contract `{system.name}.{contract.name}`."]
        if guarantees:
            description_parts.append(
                "Execution capabilities: " + ", ".join(guarantees) + "."
            )
        if contract.idempotency:
            description_parts.append(
                f"Idempotency key parameter: `{contract.idempotency}`."
            )
        description_parts.append(
            "Honesty: execution capabilities are not Z3 serializability theorems."
        )

        paths[path] = {
            "post": {
                "operationId": contract.name,
                "summary": contract.name,
                "description": " ".join(description_parts),
                "tags": [system.name],
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": required,
                                "properties": props,
                            }
                        }
                    },
                },
                "responses": responses,
                "x-lx-system": system.name,
                "x-lx-contract": contract.name,
                "x-lx-guarantees": guarantees,
                "x-lx-idempotency": contract.idempotency,
            }
        }

    schemas = {
        item.name: {
            "type": "object",
            "required": [f.name for f in item.fields],
            "properties": {
                f.name: _openapi_type(f.type_name, record_names, refinements, adt_names)
                for f in item.fields
            },
        }
        for item in [*records, *principals]
    }
    entities = {entity.name: entity for entity in system.entities}
    lowered_queries = lower_queries(system) if transitions is None else transitions.queries
    query_transitions = {item.contract: item for item in lowered_queries if item.system == system.name}

    def entity_schema(name: str) -> dict[str, Any]:
        if name not in schemas:
            properties = {
                _col(f.name): _openapi_type(f.type_name, record_names, refinements, adt_names)
                for f in entities[name].fields
            }
            schemas[name] = {"type": "object", "required": list(properties), "properties": properties}
        return {"$ref": f"#/components/schemas/{name}"}

    def response_schema(type_name: str, includes: dict[str, dict[str, str]]) -> dict[str, Any]:
        if page := _unwrap_page(type_name):
            entity, bound = page
            return {
                "type": "object",
                "required": ["items", "next_cursor"],
                "properties": {
                    "items": {"type": "array", "maxItems": bound, "items": response_schema(entity, includes)},
                    "next_cursor": {"type": "string", "nullable": True},
                },
            }
        if inner := _unwrap_optional(type_name):
            return _nullable_schema(response_schema(inner, includes))
        if list_info := _unwrap_list(type_name):
            elem, bound = list_info
            return {"type": "array", "maxItems": bound, "items": response_schema(elem, includes)}
        if type_name in entities:
            row = entity_schema(type_name)
            if fields := includes.get(type_name):
                included = {
                    "type": "object",
                    "properties": {name: _nullable_schema(entity_schema(target)) for name, target in fields.items()},
                    "additionalProperties": False,
                }
                return {"allOf": [row, {"type": "object", "properties": {"included": included}}]}
            return row
        return _openapi_type(type_name, record_names, refinements, adt_names)

    for query in getattr(system, "queries", []):
        selected = query_transitions[query.name]
        path = _path_for_contract(query.name)
        props = {
            param.name: _openapi_type(param.type_name, record_names, refinements, adt_names)
            for param in query.params
        }
        principal = selected.principal_param[0] if selected.principal_param else None
        parameters = [
            {
                "name": param.name,
                "in": "query",
                "required": _unwrap_optional(param.type_name) is None,
                "schema": props[param.name],
            }
            for param in query.params
            if param.name != principal
        ]
        if page := _unwrap_page(query.return_type):
            parameters.extend([
                {"name": "cursor", "in": "query", "required": False, "schema": {"type": "string"}},
                {"name": "limit", "in": "query", "required": False, "schema": {"type": "integer"},
                 "description": f"Requested page size, clamped to 1 through {page[1]}"},
            ])
        schema_name = f"{query.name}.Response"
        schemas[schema_name] = response_schema(query.return_type, _query_included_fields(selected))
        reject: dict[str, Any] = {"description": "Validation or authorization error"}
        if codes := _query_reject_codes(selected):
            reject["content"] = {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["error"],
                        "properties": {"error": {"type": "string"}},
                    },
                    "examples": {code: {"value": {"error": code}} for code in codes},
                },
            }
        paths[path] = {
            "get": {
                "operationId": query.name,
                "summary": query.name,
                "tags": [system.name],
                "x-lx-system": system.name,
                "x-lx-query": query.name,
                "x-lx-params": props,
                "parameters": parameters,
                "responses": {
                    "200": {
                        "description": "ReadOnly query response",
                        "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{schema_name}"}}},
                    },
                    "400": reject,
                },
            }
        }

    doc: dict[str, Any] = {
        "openapi": "3.0.3",
        "info": {
            "title": f"{system.name} API",
            "version": "0.1.0",
            "description": (
                "Generated from Language X contracts (proof-potent emit V2). "
                "Paths align with TypeScript Express routers. "
                "Not a proved UI surface; not sealed-mvp TCB."
            ),
        },
        "paths": paths,
    }
    if schemas:
        doc["components"] = {"schemas": schemas}
    return doc


def emit_openapi_program(
    systems: list[System],
    transitions: TransitionProgram | None = None,
) -> str:
    """Merge systems into one OpenAPI document (JSON text)."""
    if not systems:
        return ""
    if len(systems) == 1:
        doc = emit_openapi_system(systems[0], transitions)
        return json.dumps(doc, indent=2) + "\n"

    merged = emit_openapi_system(systems[0], transitions)
    for system in systems[1:]:
        part = emit_openapi_system(system, transitions)
        for path, methods in part["paths"].items():
            if path in merged["paths"]:
                raise ValueError(f"duplicate OpenAPI path {path}")
            merged["paths"][path] = methods
        if "components" in part and "schemas" in part["components"]:
            merged_schemas = merged.setdefault("components", {}).setdefault("schemas", {})
            merged_schemas.update(part["components"]["schemas"])
    titles = ", ".join(s.name for s in systems)
    merged["info"]["title"] = f"Language X API ({titles})"
    return json.dumps(merged, indent=2) + "\n"
