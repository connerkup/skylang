from __future__ import annotations

import base64
from dataclasses import fields, is_dataclass
from decimal import Decimal
import hashlib
import json

from skylang.clay.backend.wasm_compiler import compile_forge_module

from skylang.loom.ast.nodes import (
    ADTDecl,
    AggregateStatement,
    WorkflowCallStep,
    WorkflowIfStep,
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ConstructorPattern,
    ConstructStatement,
    EmitStatement,
    EnsureStatement,
    FieldExpr,
    ForStatement,
    IfExpr,
    IfStatement,
    LetStatement,
    LiteralExpr,
    LookupStatement,
    MatchExpr,
    NameExpr,
    OutcomeStatement,
    PrincipalDecl,
    QuantifierExpr,
    QueryDecl,
    RecordDecl,
    ReturnStatement,
    SaveStatement,
    DeleteStatement,
    SetStatement,
    Statement,
    System,
    UnaryExpr,
    VarPattern,
    WhileStatement,
    WildcardPattern,
    StitchDecl,
    SeamDecl,
    InvokeStatement,
    SeamWhileStatement,
    SeamIfStatement,
    SeamMatchStatement,
    SeamAssignStatement,
    SeamEnsureStatement,
    Expression,
    WhereStatement,
)
from skylang.loom.ir.transition import (
    Transition,
    TransitionProgram,
    _resolve_base_type,
    _unwrap_list,
    _unwrap_map,
    _unwrap_optional,
    _unwrap_page,
    _unwrap_ref,
    expression_type_resolver,
    lower_system,
)
from skylang.loom.emitters.sql import _col
from skylang.loom.semantics.numeric import NUMERIC_TYPES, TIMESTAMP_MAX, bounds, to_minor_units


def _table(entity: str) -> str:
    return entity.lower() + "s"


def _router_name(contract_name: str) -> str:
    return contract_name[:1].lower() + contract_name[1:] + "Router"


def _has_fabric_call(expr, fabric_names: set[str] | None) -> bool:
    if not fabric_names:
        return False
    if isinstance(expr, CallExpr) and "." in expr.function and expr.function.split(".", 1)[0] in fabric_names:
        return True
    if isinstance(expr, (list, tuple)):
        return any(_has_fabric_call(item, fabric_names) for item in expr)
    if is_dataclass(expr):
        return any(_has_fabric_call(getattr(expr, field.name), fabric_names) for field in fields(expr))
    return False


def _ts_foreign_call(function: str, args: str, fabric_names: set[str] | None) -> str:
    name = function.replace(".", "_")
    if fabric_names and function.split(".", 1)[0] in fabric_names:
        return f"(await _fabric_{name}({args}))"
    return f"_forge_{name}({args})"


def _ts_expr(
    expr,
    entity_bindings: set[str] | None = None,
    enum_names: set[str] | None = None,
    name_map: dict[str, str] | None = None,
    fabric_names: set[str] | None = None,
    adts: dict[str, ADTDecl] | None = None,
    entity_list_vars: set[str] | None = None,
) -> str:
    bindings = entity_bindings or set()
    enums = enum_names or set()
    if isinstance(expr, NameExpr):
        if name_map and expr.name in name_map:
            return name_map[expr.name]
        if expr.name in enums and expr.name not in bindings:
            return repr(expr.name)
        return expr.name
    if isinstance(expr, LiteralExpr):
        # bool is a subclass of int in Python — check bool and None before int.
        if isinstance(expr.value, bool):
            return "true" if expr.value else "false"
        if expr.value is None:
            return "null"
        if isinstance(expr.value, str):
            return repr(expr.value)
        if isinstance(expr.value, Decimal):
            # Money lives in minor units in memory, so the literal must too.
            return str(to_minor_units(expr.value))
        return str(expr.value)
    if isinstance(expr, UnaryExpr):
        if expr.op == "-":
            return f"(-{_ts_expr(expr.operand, bindings, enums, name_map, fabric_names, adts, entity_list_vars)})"
        return f"(!{_ts_expr(expr.operand, bindings, enums, name_map, fabric_names, adts, entity_list_vars)})"
    if isinstance(expr, FieldExpr):
        if name_map and isinstance(expr.target, NameExpr):
            field_value = name_map.get(f"{expr.target.name}.{expr.field}")
            if field_value is not None:
                return field_value
        if expr.field == "isSome":
            inner = _ts_expr(expr.target, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            return f"({inner} !== null && {inner} !== undefined)"
        if expr.field == "isNone":
            inner = _ts_expr(expr.target, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            return f"({inner} === null || {inner} === undefined)"
        if expr.field == "unwrap":
            return f"unwrapOptional({_ts_expr(expr.target, bindings, enums, name_map, fabric_names, adts, entity_list_vars)})"
        if isinstance(expr.target, NameExpr) and expr.target.name in bindings:
            return f"{expr.target.name}.{_col(expr.field)}"
        if (
            entity_list_vars
            and isinstance(expr.target, ArrayAccess)
            and isinstance(expr.target.array, NameExpr)
            and expr.target.array.name in entity_list_vars
        ):
            return f"{_ts_expr(expr.target, bindings, enums, name_map, fabric_names, adts, entity_list_vars)}.{_col(expr.field)}"
        return f"{_ts_expr(expr.target, bindings, enums, name_map, fabric_names, adts, entity_list_vars)}.{expr.field}"
    if isinstance(expr, BinaryExpr):
        if expr.op == "==>":
            lhs = _ts_expr(expr.left, bindings, enums, name_map, fabric_names, adts)
            rhs = _ts_expr(expr.right, bindings, enums, name_map, fabric_names, adts)
            return f"((!({lhs})) || ({rhs}))"
        if expr.op in {"==", "!="} and name_map and "$readPolicy" in name_map:
            lhs = _ts_expr(expr.left, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            rhs = _ts_expr(expr.right, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            negate = "!" if expr.op == "!=" else ""
            return f"{negate}$policyEqual({lhs}, {rhs})"
        op = {"==": "===", "!=": "!=="}.get(expr.op, expr.op)
        rendered = (
            f"({_ts_expr(expr.left, bindings, enums, name_map, fabric_names, adts, entity_list_vars)} {op} "
            f"{_ts_expr(expr.right, bindings, enums, name_map, fabric_names, adts, entity_list_vars)})"
        )
        if expr.op == "/":
            # Postgres integer division truncates toward zero; bare JS division
            # yields a float. The proof requires non-negative operands, where
            # truncation and flooring agree.
            return f"Math.trunc{rendered}"
        return rendered
    if isinstance(expr, IfExpr):
        c_js = _ts_expr(expr.condition, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
        t_js = _ts_expr(expr.then_expr, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
        e_js = _ts_expr(expr.else_expr, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
        return f"(({c_js}) ? ({t_js}) : ({e_js}))"
    if isinstance(expr, ArrayAccess):
        arr_js = _ts_expr(expr.array, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
        idx_js = _ts_expr(expr.index, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
        return f"({arr_js}[{idx_js}])"
    if isinstance(expr, QuantifierExpr):
        arr_js = _ts_expr(expr.collection, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
        inner_bindings = set(bindings)
        if entity_list_vars and isinstance(expr.collection, NameExpr) and expr.collection.name in entity_list_vars:
            inner_bindings.add(expr.var_name)
        v = expr.var_name
        inner_names = {
            name: value for name, value in (name_map or {}).items()
            if name != v and not name.startswith(f"{v}.")
        }
        body_js = _ts_expr(expr.body, inner_bindings, enums, inner_names, fabric_names, adts, entity_list_vars)
        if _has_fabric_call(expr.body, fabric_names):
            if expr.kind == "forall":
                update, result = f"if (!({body_js})) return false;", "true"
            elif expr.kind == "exists":
                update, result = f"if ({body_js}) return true;", "false"
            else:
                term = f"(({body_js}) ? 1 : 0)" if expr.kind == "count" else f"({body_js})"
                update, result = f"$total += {term};", "$total"
            init = "let $total = 0; " if result == "$total" else ""
            return (
                f"(await (async ($items) => {{ {init}for (const {v} of $items) "
                f"{{ {update} }} return {result}; }})({arr_js}))"
            )
        if expr.kind == "forall":
            return f"({arr_js}.every(({v}: any) => ({body_js})))"
        if expr.kind == "exists":
            return f"({arr_js}.some(({v}: any) => ({body_js})))"
        if expr.kind == "count":
            return f"({arr_js}.reduce((_acc: number, {v}: any) => _acc + (({body_js}) ? 1 : 0), 0))"
        if expr.kind == "sum":
            return f"({arr_js}.reduce((_acc: number, {v}: any) => _acc + ({body_js}), 0))"
    if isinstance(expr, MatchExpr):
        subj_js = _ts_expr(expr.expr, bindings, enums, name_map, fabric_names, adts, entity_list_vars)
        policy_match = bool(name_map and "$readPolicy" in name_map)
        cases: list[str] = []
        for arm in expr.arms:
            arm_map = dict(name_map or {})
            if isinstance(arm.pattern, WildcardPattern):
                case = "default"
                applies = "true"
            elif isinstance(arm.pattern, ConstructorPattern):
                vname = arm.pattern.name
                case = f'case "{vname}"'
                applies = f'_m.tag === "{vname}"'
                if adts:
                    for adt in adts.values():
                        vdef = next((v for v in adt.variants if v.name == vname), None)
                        if vdef is not None:
                            for p_arg, fld in zip(arm.pattern.args, vdef.fields):
                                if isinstance(p_arg, VarPattern):
                                    if policy_match:
                                        arm_map = {
                                            name: value for name, value in arm_map.items()
                                            if not name.startswith(f"{p_arg.name}.")
                                        }
                                    arm_map[p_arg.name] = f"_m.{fld.name}"
                            break
            else:
                continue
            body_js = _ts_expr(arm.body, bindings, enums, arm_map, fabric_names, adts, entity_list_vars)
            if policy_match:
                if arm.guard is not None:
                    guard_js = _ts_expr(arm.guard, bindings, enums, arm_map, fabric_names, adts, entity_list_vars)
                    applies = f"({applies}) && ({guard_js})"
                cases.append(f"if ({applies}) return {body_js};")
            else:
                cases.append(f"{case}: return {body_js};")
        if policy_match:
            switch = f'(_m: any) => {{ {" ".join(cases)} throw new HttpError(500, "INVALID_POLICY_MATCH"); }}'
        else:
            switch = f'(_m: any) => {{ switch (_m.tag) {{ {" ".join(cases)} }} }}'
        if any(_has_fabric_call(arm.body, fabric_names) or (policy_match and _has_fabric_call(arm.guard, fabric_names)) for arm in expr.arms):
            return f"(await (async {switch})({subj_js}))"
        return f"({switch})({subj_js})"
    if isinstance(expr, CallExpr):
        if expr.function == "UUID.generate":
            return "randomUUID()"
        if expr.function == "Clock.now":
            return (name_map or {}).get("Clock.now", "txNow")
        if expr.function == "str.len" and len(expr.args) == 1:
            text = _ts_expr(expr.args[0], bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            if name_map and "$readPolicy" in name_map:
                return f"Array.from({text}).length"
            return f"({text}).length"
        if expr.function == "str.contains" and len(expr.args) == 2:
            return (
                f"({_ts_expr(expr.args[0], bindings, enums, name_map, fabric_names, adts, entity_list_vars)})"
                f".includes({_ts_expr(expr.args[1], bindings, enums, name_map, fabric_names, adts, entity_list_vars)})"
            )
        if expr.function in {"Duration.seconds", "Duration.minutes", "Duration.hours", "Duration.days"} and len(expr.args) == 1:
            mult = {"Duration.seconds": 1000, "Duration.minutes": 60000, "Duration.hours": 3600000, "Duration.days": 86400000}[expr.function]
            return f"(({_ts_expr(expr.args[0], bindings, enums, name_map, fabric_names, adts, entity_list_vars)}) * {mult})"
        if expr.function == "abs" and len(expr.args) == 1:
            return f"Math.abs({_ts_expr(expr.args[0], bindings, enums, name_map, fabric_names, adts, entity_list_vars)})"
        if expr.function == "min" and len(expr.args) == 2:
            a_js = _ts_expr(expr.args[0], bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            b_js = _ts_expr(expr.args[1], bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            return f"Math.min({a_js}, {b_js})"
        if expr.function == "max" and len(expr.args) == 2:
            a_js = _ts_expr(expr.args[0], bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            b_js = _ts_expr(expr.args[1], bindings, enums, name_map, fabric_names, adts, entity_list_vars)
            return f"Math.max({a_js}, {b_js})"
        if expr.function == "distinct" and len(expr.args) >= 2:
            rendered = [_ts_expr(a, bindings, enums, name_map, fabric_names, adts, entity_list_vars) for a in expr.args]
            policy_compare = bool(name_map and "$readPolicy" in name_map)
            if len(rendered) == 2:
                if policy_compare:
                    return f"(!$policyEqual({rendered[0]}, {rendered[1]}))"
                return f"({rendered[0]} !== {rendered[1]})"
            params_d = ", ".join(f"_d{i}: any" for i in range(len(rendered)))
            checks_d = " && ".join(
                (f"!$policyEqual(_d{i}, _d{j})" if policy_compare else f"(_d{i} !== _d{j})")
                for i in range(len(rendered))
                for j in range(i + 1, len(rendered))
            )
            return f"(({params_d}) => ({checks_d}))({', '.join(rendered)})"
        if expr.function == "some" and len(expr.args) == 1:
            return _ts_expr(expr.args[0], bindings, enums, name_map, fabric_names, adts, entity_list_vars)
        if expr.function == "unwrapOr" and len(expr.args) == 2:
            return (
                f"({_ts_expr(expr.args[0], bindings, enums, name_map, fabric_names, adts, entity_list_vars)} ?? "
                f"{_ts_expr(expr.args[1], bindings, enums, name_map, fabric_names, adts, entity_list_vars)})"
            )
        if adts:
            for adt in adts.values():
                vdef = next((v for v in adt.variants if v.name == expr.function), None)
                if vdef is not None:
                    f_parts = [f'tag: "{vdef.name}"'] + [
                        f"{fld.name}: {_ts_expr(arg, bindings, enums, name_map, fabric_names, adts, entity_list_vars)}"
                        for fld, arg in zip(vdef.fields, expr.args)
                    ]
                    return f"({{ {', '.join(f_parts)} }})"
        if "." in expr.function:
            rendered_args = ", ".join(
                _ts_expr(a, bindings, enums, name_map, fabric_names, adts, entity_list_vars) for a in expr.args
            )
            return _ts_foreign_call(expr.function, rendered_args, fabric_names)
    raise ValueError(f"unsupported TypeScript expression {type(expr).__name__}")


def _constructor_value(
    expr,
    lookups: dict[str, LookupStatement],
    value_names: set[str],
    entity_bindings: set[str] | None = None,
    fabric_names: set[str] | None = None,
    adts: dict[str, ADTDecl] | None = None,
) -> str:
    # Use in-memory values from forUpdate() rows; do not invent SQL subqueries.
    del lookups  # retained for call-site compatibility
    if isinstance(expr, NameExpr) and expr.name not in value_names:
        return repr(expr.name)
    return _ts_expr(expr, entity_bindings, fabric_names=fabric_names, adts=adts)


def _emit_save(
    operation: SaveStatement,
    selected: Transition,
    lookups: dict[str, LookupStatement],
    constructs: dict[str, ConstructStatement],
    pending_mutations: dict[str, list[AssignmentStatement]],
    money_columns: dict[str, list[str]],
    quantity_columns: dict[str, list[str]] | None = None,
    timestamp_columns: dict[str, list[str]] | None = None,
    json_columns: dict[str, list[str]] | None = None,
    *,
    fabric_lock_keys: dict[str, str],
) -> list[str]:
    quantity_columns = quantity_columns or {}
    timestamp_columns = timestamp_columns or {}
    json_columns = json_columns or {}
    entity_bindings = set(selected.bindings)
    lines: list[str] = []
    for value in operation.values:
        if not isinstance(value, NameExpr):
            raise ValueError("save requires named bindings")
        binding = value.name
        entity = selected.bindings[binding]
        money = money_columns.get(entity, [])
        quantity = quantity_columns.get(entity, [])
        timestamps = timestamp_columns.get(entity, [])
        jsons = json_columns.get(entity, [])
        if binding in constructs:
            payload = binding
            restore = ""
            if money:
                payload = f"writeMoney({payload}, {_ts_columns(money)})"
                restore += f"\n    readMoney({binding}, {_ts_columns(money)});"
            if quantity:
                payload = f"writeQuantity({payload}, {_ts_columns(quantity)})"
                restore += f"\n    readQuantity({binding}, {_ts_columns(quantity)});"
            if timestamps:
                payload = f"writeTimestamp({payload}, {_ts_columns(timestamps)})"
                restore += f"\n    readTimestamp({binding}, {_ts_columns(timestamps)});"
            if jsons:
                payload = f"writeJson({payload}, {_ts_columns(jsons)})"
                restore += f"\n    readJson({binding}, {_ts_columns(jsons)});"
            lines.append(
                f'    const [{binding}Row] = await trx("{_table(entity)}")'
                f'.insert({payload}).returning("*");\n'
                f"    Object.assign({binding}, {binding}Row);{restore}"
            )
        elif binding in lookups:
            lookup = lookups[binding]
            mutations = pending_mutations.get(binding, [])
            if not mutations:
                continue
            columns = []
            seen: list[str] = []
            for mutation in mutations:
                column = _col(mutation.target.field)
                if column in seen:
                    continue
                seen.append(column)
                columns.append(f"{column}: {binding}.{column}")
            changes = "{ " + ", ".join(columns) + " }"
            updated_money = [column for column in seen if column in money]
            if updated_money:
                changes = f"writeMoney({changes}, {_ts_columns(updated_money)})"
            updated_qty = [column for column in seen if column in quantity]
            if updated_qty:
                changes = f"writeQuantity({changes}, {_ts_columns(updated_qty)})"
            updated_ts = [column for column in seen if column in timestamps]
            if updated_ts:
                changes = f"writeTimestamp({changes}, {_ts_columns(updated_ts)})"
            updated_json = [column for column in seen if column in jsons]
            if updated_json:
                changes = f"writeJson({changes}, {_ts_columns(updated_json)})"
            key = fabric_lock_keys.get(binding)
            if key is None:
                key = _ts_expr(lookup.key, entity_bindings)
            lines.append(
                f'    await trx("{_table(entity)}").where({{ id: {key} }})'
                f".update({changes});"
            )
            pending_mutations[binding] = []
        else:
            raise ValueError(f"cannot save unknown binding {binding}")
    return lines


TS_MODULE_PREAMBLE = '''import { createHash, randomUUID } from "node:crypto";
import { Router } from "express";
import { db } from "./infrastructure";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const EMAIL_RE = /^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$/;

export class HttpError extends Error {
  constructor(public status: number, public code: string) { super(code); }
}

function unwrapOptional<T>(value: T | null | undefined): T {
  if (value === null || value === undefined) throw new HttpError(500, "OPTIONAL_UNWRAP");
  return value;
}

function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    const object = value as Record<string, unknown>;
    return `{${Object.keys(object).sort().map(k => `${JSON.stringify(k)}:${canonical(object[k])}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

function stableEventId(key: string, effect: string): string {
  const hex = createHash("sha256").update(`language-x:${key}:${effect}`).digest("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-5${hex.slice(13, 16)}-a${hex.slice(17, 20)}-${hex.slice(20, 32)}`;
}

// Money is carried in memory as an exact integer count of minor units, matching
// the proof model. Postgres NUMERIC arrives as a decimal string; routing it
// through float64 would break the exactness the proofs were discharged under,
// so every conversion below is integer arithmetic and a non-string reading
// fails closed rather than silently rounding.
const MINOR_UNITS_PER_UNIT = 100;

function toMinorUnits(value: unknown): number {
  if (typeof value !== "string") throw new HttpError(500, "MONEY_REPRESENTATION");
  const text = value.trim();
  const negative = text.startsWith("-");
  const [whole, fraction = ""] = (negative ? text.slice(1) : text).split(".");
  const minor = Number(whole) * MINOR_UNITS_PER_UNIT + Number((fraction + "00").slice(0, 2));
  if (!Number.isSafeInteger(minor)) throw new HttpError(500, "MONEY_REPRESENTATION");
  return negative ? -minor : minor;
}

function fromMinorUnits(minor: number): string {
  const absolute = Math.abs(minor);
  const whole = Math.floor(absolute / MINOR_UNITS_PER_UNIT);
  const fraction = String(absolute % MINOR_UNITS_PER_UNIT).padStart(2, "0");
  return `${minor < 0 ? "-" : ""}${whole}.${fraction}`;
}

function readMoney<T>(row: T, columns: readonly string[]): void {
  const record = row as unknown as Record<string, unknown>;
  for (const column of columns) {
    if (record[column] !== null && record[column] !== undefined) {
      record[column] = toMinorUnits(record[column]);
    }
  }
}

function writeMoney<T>(row: T, columns: readonly string[]): Record<string, unknown> {
  const copy: Record<string, unknown> = { ...(row as unknown as Record<string, unknown>) };
  for (const column of columns) {
    if (typeof copy[column] === "number") copy[column] = fromMinorUnits(copy[column] as number);
  }
  return copy;
}

// Quantity is an exact dimensionless count (Number.MAX_SAFE_INTEGER domain).
// Postgres NUMERIC arrives as a decimal string; same fail-closed string path
// as money, without a fractional scale.
function toQuantity(value: unknown): number {
  if (typeof value !== "string") throw new HttpError(500, "QUANTITY_REPRESENTATION");
  const text = value.trim();
  if (!/^-?\\d+$/.test(text)) throw new HttpError(500, "QUANTITY_REPRESENTATION");
  const n = Number(text);
  if (!Number.isSafeInteger(n)) throw new HttpError(500, "QUANTITY_REPRESENTATION");
  return n;
}

function readQuantity<T>(row: T, columns: readonly string[]): void {
  const record = row as unknown as Record<string, unknown>;
  for (const column of columns) {
    if (record[column] !== null && record[column] !== undefined) {
      record[column] = toQuantity(record[column]);
    }
  }
}

function writeQuantity<T>(row: T, columns: readonly string[]): Record<string, unknown> {
  const copy: Record<string, unknown> = { ...(row as unknown as Record<string, unknown>) };
  for (const column of columns) {
    if (typeof copy[column] === "number") {
      if (!Number.isSafeInteger(copy[column] as number)) {
        throw new HttpError(500, "QUANTITY_REPRESENTATION");
      }
      copy[column] = String(copy[column] as number);
    }
  }
  return copy;
}

function toTimestamp(value: unknown): number {
  if (value instanceof Date) {
    const ms = value.getTime();
    if (!Number.isSafeInteger(ms) || ms < 0) throw new HttpError(500, "TIMESTAMP_REPRESENTATION");
    return ms;
  }
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value) || value < 0) throw new HttpError(500, "TIMESTAMP_REPRESENTATION");
    return value;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    const ms = /^-?\\d+$/.test(trimmed) ? Number(trimmed) : Date.parse(trimmed);
    if (!Number.isSafeInteger(ms) || ms < 0) throw new HttpError(500, "TIMESTAMP_REPRESENTATION");
    return ms;
  }
  throw new HttpError(500, "TIMESTAMP_REPRESENTATION");
}

function readTimestamp<T>(row: T, columns: readonly string[]): void {
  const record = row as unknown as Record<string, unknown>;
  for (const column of columns) {
    if (record[column] !== null && record[column] !== undefined) {
      record[column] = toTimestamp(record[column]);
    }
  }
}

function writeTimestamp<T>(row: T, columns: readonly string[]): Record<string, unknown> {
  const copy: Record<string, unknown> = { ...(row as unknown as Record<string, unknown>) };
  for (const column of columns) {
    if (typeof copy[column] === "number") {
      copy[column] = new Date(copy[column] as number).toISOString();
    }
  }
  return copy;
}

function readJson<T>(row: T, columns: readonly string[]): void {
  const record = row as unknown as Record<string, unknown>;
  for (const column of columns) {
    if (typeof record[column] === "string") {
      record[column] = JSON.parse(record[column] as string);
    }
  }
}

function writeJson<T>(row: T, columns: readonly string[]): Record<string, unknown> {
  const copy: Record<string, unknown> = { ...(row as unknown as Record<string, unknown>) };
  for (const column of columns) {
    if (copy[column] !== null && copy[column] !== undefined && typeof copy[column] !== "string") {
      copy[column] = JSON.stringify(copy[column]);
    }
  }
  return copy;
}
'''


def _ts_columns(columns: list[str]) -> str:
    return "[" + ", ".join(f'"{column}"' for column in columns) + "]"


def _uses_clock_now(ops: list[Statement]) -> bool:
    def check_expr(e) -> bool:
        if isinstance(e, CallExpr) and e.function == "Clock.now":
            return True
        if isinstance(e, (list, tuple)):
            return any(check_expr(item) for item in e)
        if is_dataclass(e):
            return any(check_expr(getattr(e, fld.name)) for fld in fields(e) if fld.name != "span")
        return False

    for op in ops:
        for attr in ("key", "condition", "value", "iterable"):
            v = getattr(op, attr, None)
            if v is not None and not isinstance(v, str) and check_expr(v):
                return True
        if isinstance(op, ConstructStatement):
            if any(check_expr(v) for v in op.fields.values()):
                return True
        if isinstance(op, IfStatement):
            if _uses_clock_now(op.then_body) or _uses_clock_now(op.else_body):
                return True
        if isinstance(op, (ForStatement, WhileStatement)):
            if _uses_clock_now(op.body):
                return True
    return False


def _scalar_validation(
    expr_js: str,
    type_name: str,
    reject_code: str,
    refinements: dict | None = None,
    *,
    exact_numeric: bool = False,
) -> list[str]:
    if refinements and type_name in refinements:
        ref = refinements[type_name]
        checks = _scalar_validation(expr_js, ref.base_type, reject_code, refinements, exact_numeric=exact_numeric)
        if ref.predicate is not None:
            cond_js = _ts_expr(ref.predicate, set(), set(), name_map={"self": expr_js})
            checks.append(
                f'  if (!({cond_js})) throw new HttpError(400, "{reject_code}");'
            )
        return checks
    if exact_numeric:
        if inner := _unwrap_optional(type_name):
            checks = _scalar_validation(expr_js, inner, reject_code, refinements, exact_numeric=True)
            return [f"  if ({expr_js} != null) {{\n  {line}\n  }}" for line in checks]
        if type_name in NUMERIC_TYPES:
            low, high = bounds(type_name)
            return [
                f'  if (typeof {expr_js} !== "number" || !Number.isSafeInteger({expr_js}) '
                f'|| {expr_js} < {low} || {expr_js} > {high}) throw new HttpError(400, "{reject_code}");'
            ]
    if type_name == "UUID" or (type_name.startswith("Ref<") and type_name.endswith(">")):
        return [f'  if (typeof {expr_js} !== "string" || !UUID_RE.test({expr_js})) throw new HttpError(400, "{reject_code}");']
    if type_name == "Email":
        return [f'  if (typeof {expr_js} !== "string" || !EMAIL_RE.test({expr_js})) throw new HttpError(400, "{reject_code}");']
    if type_name in {"String", "Text"}:
        return [f'  if (typeof {expr_js} !== "string") throw new HttpError(400, "{reject_code}");']
    if type_name == "Bool":
        return [f'  if (typeof {expr_js} !== "boolean") throw new HttpError(400, "{reject_code}");']
    if type_name == "Int":
        return [f'  if (typeof {expr_js} !== "number" || !Number.isInteger({expr_js})) throw new HttpError(400, "{reject_code}");']
    if type_name in {"Quantity", "Currency"}:
        return [f'  if (typeof {expr_js} !== "number" || !Number.isSafeInteger({expr_js})) throw new HttpError(400, "{reject_code}");']
    if type_name == "Timestamp":
        return [f'  if (typeof {expr_js} !== "number" || !Number.isSafeInteger({expr_js}) || {expr_js} < 0 || {expr_js} > {TIMESTAMP_MAX}) throw new HttpError(400, "{reject_code}");']
    map_info = _unwrap_map(type_name)
    if map_info is not None:
        _kt, _vt, bound = map_info
        return [
            f'  if (!{expr_js} || typeof {expr_js} !== "object" || Array.isArray({expr_js}) || Object.keys({expr_js}).length > {bound}) throw new HttpError(400, "{reject_code}");'
        ]
    return []


def _emit_record_decl(record: RecordDecl, refinements: dict | None = None) -> str:
    props = "; ".join(f"{fld.name}: {_ts_type(fld.type_name, refinements)}" for fld in record.fields)
    return f"export interface {record.name} {{ {props}; }}\n"


def _emit_principal_decl(principal: PrincipalDecl, refinements: dict | None = None) -> str:
    props = "; ".join(f"{fld.name}: {_ts_type(fld.type_name, refinements)}" for fld in principal.fields)
    return f"export interface {principal.name} {{ {props}; }}\n"


def _emit_where_filters(
    pred: Expression,
    row_var: str,
    entity_bindings: set[str],
    value_names: set[str],
    fabric_names: set[str] | None = None,
    *,
    table_alias: str = "",
) -> list[str]:
    clauses: list[Expression] = []

    def flatten_and(e: Expression) -> None:
        if isinstance(e, BinaryExpr) and e.op == "&&":
            flatten_and(e.left)
            flatten_and(e.right)
        else:
            clauses.append(e)

    flatten_and(pred)
    def _is_row_field(expr: Expression) -> bool:
        return (
            isinstance(expr, FieldExpr)
            and isinstance(expr.target, NameExpr)
            and expr.target.name == row_var
        )

    def _emit_clause(clause: Expression, *, target: str = "", or_mode: bool = False) -> str:
        w = "orWhere" if or_mode else "where"
        w_null = "orWhereNull" if or_mode else "whereNull"
        w_not_null = "orWhereNotNull" if or_mode else "whereNotNull"
        w_raw = "orWhereRaw" if or_mode else "whereRaw"
        w_not = "orWhereNot" if or_mode else "whereNot"

        if isinstance(clause, LiteralExpr) and isinstance(clause.value, bool):
            if clause.value:
                return f'{target}.{w_raw}("TRUE")' if target or or_mode else ""
            return f'{target}.{w_raw}("FALSE")'
        if isinstance(clause, FieldExpr) and isinstance(clause.target, FieldExpr):
            if _is_row_field(clause.target):
                col = table_alias + _col(clause.target.field)
                if clause.field == "isNone":
                    return f'{target}.{w_null}("{col}")'
                if clause.field == "isSome":
                    return f'{target}.{w_not_null}("{col}")'
        if _is_row_field(clause):
            col = table_alias + _col(clause.field)
            return f'{target}.{w}("{col}", "=", true)'
        if isinstance(clause, UnaryExpr) and clause.op == "!":
            inner = clause.operand
            if _is_row_field(inner):
                col = table_alias + _col(inner.field)
                return f'{target}.{w}("{col}", "=", false)'
            if isinstance(inner, FieldExpr) and isinstance(inner.target, FieldExpr) and _is_row_field(inner.target):
                col = table_alias + _col(inner.target.field)
                if inner.field == "isNone":
                    return f'{target}.{w_not_null}("{col}")'
                if inner.field == "isSome":
                    return f'{target}.{w_null}("{col}")'
            inner_sql = _emit_clause(inner, target="this", or_mode=False)
            return f"{target}.{w_not}(function (this: any) {{ {inner_sql}; }})"
        if isinstance(clause, BinaryExpr) and clause.op == "||":
            arms: list[Expression] = []

            def flatten_or(e: Expression) -> None:
                if isinstance(e, BinaryExpr) and e.op == "||":
                    flatten_or(e.left)
                    flatten_or(e.right)
                else:
                    arms.append(e)

            flatten_or(clause)
            rendered = [
                _emit_clause(arm, target=("this" if idx == 0 else ""), or_mode=(idx > 0))
                for idx, arm in enumerate(arms)
            ]
            return f"{target}.{w}(function (this: any) {{ {''.join(rendered)}; }})"
        if isinstance(clause, BinaryExpr) and clause.op == "&&":
            sub: list[Expression] = []

            def flatten_sub_and(e: Expression) -> None:
                if isinstance(e, BinaryExpr) and e.op == "&&":
                    flatten_sub_and(e.left)
                    flatten_sub_and(e.right)
                else:
                    sub.append(e)

            flatten_sub_and(clause)
            rendered = [
                _emit_clause(item, target=("this" if idx == 0 else ""), or_mode=False)
                for idx, item in enumerate(sub)
            ]
            return f"{target}.{w}(function (this: any) {{ {''.join(rendered)}; }})"
        if isinstance(clause, CallExpr) and clause.function in {"contains", "starts_with"} and len(clause.args) == 2:
            if _is_row_field(clause.args[0]):
                col = table_alias + _col(clause.args[0].field)
                arg_js = _constructor_value(clause.args[1], {}, value_names, entity_bindings, fabric_names)
                escaped = f'String({arg_js}).replace(/[\\\\%_]/g, "\\\\$&")'
                pattern = f"`%${{{escaped}}}%`" if clause.function == "contains" else f"`${{{escaped}}}%`"
                return f'{target}.{w_raw}("{col} ILIKE ? ESCAPE \'\\\\\'", [{pattern}])'
        if isinstance(clause, CallExpr) and clause.function == "in_list" and len(clause.args) == 2:
            if _is_row_field(clause.args[0]):
                col = table_alias + _col(clause.args[0].field)
                list_js = _constructor_value(clause.args[1], {}, value_names, entity_bindings, fabric_names)
                w_in = "orWhereIn" if or_mode else "whereIn"
                return f'{target}.{w_in}("{col}", {list_js})'
        if isinstance(clause, BinaryExpr) and clause.op in {"==", "!=", "<", "<=", ">", ">="}:
            left_is_row = _is_row_field(clause.left)
            right_is_row = _is_row_field(clause.right)
            if left_is_row and right_is_row:
                col_l = table_alias + _col(clause.left.field)
                col_r = table_alias + _col(clause.right.field)
                sql_op = {"==": "IS NOT DISTINCT FROM", "!=": "IS DISTINCT FROM"}.get(clause.op, clause.op)
                return (
                    f'{target}.{w_raw}({json.dumps(f"?? {sql_op} ??")}, '
                    f'[{json.dumps(col_l)}, {json.dumps(col_r)}])'
                )
            if left_is_row and not right_is_row:
                col = table_alias + _col(clause.left.field)
                rhs_js = _constructor_value(clause.right, {}, value_names, entity_bindings, fabric_names)
                if clause.op == "==" and rhs_js == "null":
                    return f'{target}.{w_null}("{col}")'
                if clause.op == "!=" and rhs_js == "null":
                    return f'{target}.{w_not_null}("{col}")'
                sql_op = {"==": "=", "!=": "<>"}.get(clause.op, clause.op)
                return f'{target}.{w}("{col}", "{sql_op}", {rhs_js})'
            if right_is_row and not left_is_row:
                col = table_alias + _col(clause.right.field)
                lhs_js = _constructor_value(clause.left, {}, value_names, entity_bindings, fabric_names)
                if clause.op == "==" and lhs_js == "null":
                    return f'{target}.{w_null}("{col}")'
                if clause.op == "!=" and lhs_js == "null":
                    return f'{target}.{w_not_null}("{col}")'
                sql_op = {"==": "=", "!=": "<>", "<": ">", "<=": ">=", ">": "<", ">=": "<="}[clause.op]
                return f'{target}.{w}("{col}", "{sql_op}", {lhs_js})'
        raise ValueError(f"unsupported Db.where predicate clause {type(clause).__name__}")

    lines: list[str] = []
    for clause in clauses:
        part = _emit_clause(clause)
        if part:
            lines.append(part)
    return lines


def _aggregate_predicate_sql(
    expr: Expression, row: str, type_of, refinements: dict, entity_bindings: set[str], enum_names: set[str],
) -> tuple[str, list[str]]:
    if isinstance(expr, BinaryExpr):
        op = {
            "&&": "AND", "||": "OR", "==": "IS NOT DISTINCT FROM", "!=": "IS DISTINCT FROM",
            "<": "<", "<=": "<=", ">": ">", ">=": ">=",
        }.get(expr.op)
        if op:
            left, left_args = _aggregate_predicate_sql(expr.left, row, type_of, refinements, entity_bindings, enum_names)
            right, right_args = _aggregate_predicate_sql(expr.right, row, type_of, refinements, entity_bindings, enum_names)
            return f"({left} {op} {right})", left_args + right_args
    if isinstance(expr, UnaryExpr) and expr.op in {"!", "-"}:
        operand, args = _aggregate_predicate_sql(expr.operand, row, type_of, refinements, entity_bindings, enum_names)
        return f"({'NOT ' if expr.op == '!' else '-'}{operand})", args
    if isinstance(expr, FieldExpr) and expr.field in {"isSome", "isNone"} and _unwrap_optional(type_of(expr.target)):
        operand, args = _aggregate_predicate_sql(expr.target, row, type_of, refinements, entity_bindings, enum_names)
        return f"({operand} IS {'NOT ' if expr.field == 'isSome' else ''}NULL)", args
    if isinstance(expr, LiteralExpr) and expr.value is None:
        return "NULL", []
    if isinstance(expr, (NameExpr, LiteralExpr)) or (isinstance(expr, FieldExpr) and isinstance(expr.target, NameExpr)):
        declared = type_of(expr)
        kind = _resolve_base_type(_unwrap_optional(declared) or declared, refinements)
        is_row_field = isinstance(expr, FieldExpr) and expr.target.name == row
        placeholder = "??" if is_row_field else "?"
        if kind == "Bool":
            sql = f"{placeholder}::boolean"
        elif kind in NUMERIC_TYPES or kind == "Timestamp":
            sql = f"{placeholder}::numeric"
            if is_row_field and kind == "Currency":
                sql = "(?? * 100)"
            elif is_row_field and kind == "Timestamp":
                sql = "floor(extract(epoch FROM ??) * 1000)"
        elif kind in {"String", "Text", "Email", "Enum", "UUID"} or _unwrap_ref(kind):
            sql = f'{placeholder}::text COLLATE "C"'
        else:
            raise ValueError(f"unsupported aggregate predicate value of type {declared}")
        if is_row_field:
            arg = json.dumps(_col(expr.field))
        elif isinstance(expr, LiteralExpr) and kind in NUMERIC_TYPES:
            arg = json.dumps(_ts_expr(expr))
        else:
            arg = _ts_expr(expr, entity_bindings, enum_names)
        if not is_row_field and _unwrap_optional(declared):
            arg = f"({arg} ?? null)"
        return sql, [arg]
    raise ValueError(f"unsupported aggregate predicate {type(expr).__name__}")


def _aggregate_number(value: str, type_name: str) -> str:
    low, high = bounds(type_name)
    return f"$aggregateNumber({value}, {low}, {high})"


def _emit_aggregate(operation: AggregateStatement, selected: Transition, system: System, enum_names: set[str], pad: str) -> list[str]:
    entity = next(entity for entity in system.entities if entity.name == operation.entity)
    declared = {field.name: field.type_name for field in entity.fields}
    refinements = {r.name: r for r in system.refinements}
    type_of = expression_type_resolver(selected, system, extra_scope={operation.row_var: entity.name})
    sql, args = _aggregate_predicate_sql(
        operation.predicate, operation.row_var, type_of, refinements,
        set(selected.bindings), enum_names - selected.params.keys() - selected.local_types.keys(),
    )
    source = f'trx("{_table(entity.name)}").whereRaw({json.dumps(sql)}, [{", ".join(args)}])'
    result_type = selected.local_types[operation.binding]
    raw = f"$aggregate_{operation.binding}"

    def numeric_sql(method: str) -> str:
        if method == "count":
            return '.select(trx.raw("count(*)::text as count"))'
        field_type = declared[operation.field]
        kind = _resolve_base_type(_unwrap_optional(field_type) or field_type, refinements)
        value = "(?? * 100)::bigint" if kind == "Currency" else "??::bigint"
        expression = f"{method}({value})"
        if method == "sum":
            expression = f"coalesce({expression}, 0)"
        return f'.select(trx.raw("{expression}::text as {method}", [{json.dumps(_col(operation.field))}]))'

    if operation.group_by is None:
        method = operation.method
        value = f"{raw}.{method}"
        converted = _aggregate_number(value, _unwrap_optional(result_type) or result_type)
        if method in {"min", "max"}:
            converted = f"{value} === null ? null : {converted}"
        return [
            f"{pad}const {raw} = await {source}{numeric_sql(method)}.first();",
            f"{pad}const {operation.binding} = {converted};",
        ]

    record_name, _ = _unwrap_list(result_type)
    record = next(record for record in system.records if record.name == record_name)
    result_fields = {field.name: field.type_name for field in record.fields}
    key_col = json.dumps(f"{_table(entity.name)}.{_col(operation.group_by)}")
    key_type = result_fields["key"]
    key_kind = _resolve_base_type(_unwrap_optional(key_type) or key_type, refinements)
    key_sql = {"Currency": "(?? * 100)::text", "Timestamp": "floor(extract(epoch FROM ??) * 1000)::text"}.get(
        key_kind, "??::text" if key_kind in NUMERIC_TYPES else "??",
    )
    key = "$row.key"
    if bounds(key_kind):
        key = _aggregate_number(key, key_kind)
        if _unwrap_optional(key_type):
            key = f"$row.key === null ? null : {key}"
    count = _aggregate_number("$row.count", result_fields["count"])
    total = _aggregate_number("$row.sum", result_fields["sum"])
    return [
        f'{pad}const {raw} = await {source}.select(trx.raw("{key_sql} as key", [{key_col}]))'
        f'{numeric_sql("count")}{numeric_sql("sum")}.groupBy({key_col}).orderBy({key_col}).limit({operation.limit});',
        f"{pad}const {operation.binding} = {raw}.map(($row: any) => ({{ key: {key}, count: {count}, sum: {total} }}));",
    ]


_PAGE_HELPERS = r'''
type PageOrderKey = {
  column: string;
  direction: "asc" | "desc";
  nullable: boolean;
  kind: string;
  variants?: readonly string[];
};

function $validPageKey(value: unknown, key: PageOrderKey): boolean {
  if (value === null) return key.nullable;
  if (key.kind === "Bool") return typeof value === "boolean";
  if (key.kind === "Int") {
    return typeof value === "number" && Number.isInteger(value) && value >= -2147483648 && value <= 2147483647;
  }
  if (typeof value !== "string") return false;
  if (key.kind === "String" || key.kind === "Text" || key.kind === "Email") {
    return !value.includes("\0") && Array.from(value).length <= 255 && Buffer.from(value).toString("utf8") === value;
  }
  if (value !== value.trim()) return false;
  if (key.kind === "Enum") return key.variants?.includes(value) === true;
  if (key.kind === "UUID") {
    return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
  }
  if (key.kind === "Quantity") return /^-?\d{1,16}$/.test(value) && Number.isSafeInteger(Number(value));
  if (key.kind === "Currency") return /^-?\d{1,10}\.\d{2}$/.test(value);
  if (key.kind === "Timestamp") {
    if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$/.test(value)) return false;
    const millis = value.slice(0, -4) + "Z";
    const date = new Date(millis);
    return date.getTime() >= 0 && date.toISOString() === millis;
  }
  return false;
}

function $decodePageCursor(input: unknown, order: readonly PageOrderKey[]): unknown[] | null {
  if (input === undefined || input === null) return null;
  if (typeof input === "string" && /^[A-Za-z0-9_-]+$/.test(input)) {
    const bytes = Buffer.from(input, "base64url");
    try {
      const text = bytes.toString("utf8");
      const keys: unknown = JSON.parse(text);
      if (bytes.toString("base64url") === input && bytes.equals(Buffer.from(text, "utf8"))
          && Array.isArray(keys) && keys.length === order.length
          && order.every((key, index) => $validPageKey(keys[index], key))) {
        return keys;
      }
    } catch {
      // Invalid JSON is handled by the same error as every other invalid cursor.
    }
  }
  throw new HttpError(400, "INVALID_CURSOR");
}

function $pageLimit(input: unknown, fallback: number, max: number): number {
  const value = typeof input === "number" || (typeof input === "string" && input.trim() !== "")
    ? Number(input) : fallback;
  return Math.max(1, Math.min(max, Number.isNaN(value) ? fallback : Math.trunc(value)));
}

function $afterPageCursor(query: any, order: readonly PageOrderKey[], cursor: unknown[]): void {
  query.andWhere((after: any) => {
    // At each position, keep the preceding keys equal and advance this key.
    for (const [index, key] of order.entries()) {
      const value = cursor[index];
      const ascending = key.direction === "asc";
      // PostgreSQL sorts nulls last for ASC and first for DESC.
      if (value === null && ascending) continue;
      after.orWhere((term: any) => {
        for (let prior = 0; prior < index; prior++) {
          const column = order[prior].column;
          if (cursor[prior] === null) term.whereNull(column);
          else term.where(column, "=", cursor[prior]);
        }
        if (value === null) term.whereNotNull(key.column);
        else if (ascending && key.nullable) {
          term.andWhere((advance: any) => advance.where(key.column, ">", value).orWhereNull(key.column));
        } else {
          term.where(key.column, ascending ? ">" : "<", value);
        }
      });
    }
  });
}
'''


def _contract_result_construct(operations: list[Statement]) -> ConstructStatement | None:
    return next((op for op in operations if isinstance(op, ConstructStatement)), None)


def _join_policy_sql(
    expr: Expression,
    row_fields: dict[str, str],
    actor_fields: dict[str, str],
    alias: str,
    actor: str,
    enums: set[str],
) -> tuple[str, list[str]] | None:
    """Push scalar policies into ON, leaving other Loom expressions to projection."""
    if isinstance(expr, LiteralExpr):
        if expr.value is None:
            return "NULL", []
        if isinstance(expr.value, bool):
            return ("TRUE" if expr.value else "FALSE"), []
        if isinstance(expr.value, str):
            return '?::text COLLATE "C"', [json.dumps(expr.value)]
        if isinstance(expr.value, int) and -(2**31) <= expr.value < 2**31:
            return "?::integer", [str(expr.value)]
    if isinstance(expr, NameExpr) and expr.name in enums and expr.name not in {"actor", "row"}:
        return '?::text COLLATE "C"', [json.dumps(expr.name)]
    if isinstance(expr, FieldExpr) and isinstance(expr.target, NameExpr):
        owner = expr.target.name
        declared = (row_fields if owner == "row" else actor_fields if owner == "actor" else {}).get(expr.field, "")
        type_name = _unwrap_optional(declared) or declared
        if type_name.startswith("Ref<"):
            type_name = "UUID"
        pg_type = {
            "String": "text", "Text": "text", "Email": "text", "Enum": "text", "UUID": "text",
            "Bool": "boolean", "Int": "integer",
        }.get(type_name)
        if pg_type:
            cast = '::text COLLATE "C"' if pg_type == "text" else f"::{pg_type}"
            if owner == "row":
                return f"??{cast}", [json.dumps(f"{alias}.{_col(expr.field)}")]
            return f"?{cast}", [f"({actor}.{expr.field} ?? null)"]
    if isinstance(expr, BinaryExpr):
        sql_op = {
            "&&": "AND", "||": "OR", "==": "IS NOT DISTINCT FROM", "!=": "IS DISTINCT FROM",
            ">": ">", "<": "<", ">=": ">=", "<=": "<=",
        }.get(expr.op)
        if sql_op:
            left = _join_policy_sql(expr.left, row_fields, actor_fields, alias, actor, enums)
            right = _join_policy_sql(expr.right, row_fields, actor_fields, alias, actor, enums)
            if left is not None and right is not None:
                return f"({left[0]} {sql_op} {right[0]})", [*left[1], *right[1]]
    if isinstance(expr, UnaryExpr) and expr.op == "!":
        operand = _join_policy_sql(expr.operand, row_fields, actor_fields, alias, actor, enums)
        if operand is not None:
            return f"(NOT {operand[0]})", operand[1]
    return None


def _emit_router_body(
    system: System,
    contract_name: str = "Checkout",
    transitions: TransitionProgram | None = None,
    *,
    is_query: bool = False,
) -> str:
    if is_query:
        contract = next((q for q in getattr(system, "queries", []) if q.name == contract_name), None)
        if contract is None:
            raise ValueError(f"query {contract_name} not found")
        selected = (
            next(
                (q for q in getattr(transitions, "queries", []) if q.contract == contract_name and q.system == system.name),
                None,
            )
            if transitions is not None
            else None
        )
        if selected is None:
            from skylang.loom.ir.transition import lower_queries
            selected = next(q for q in lower_queries(system) if q.contract == contract_name)
    else:
        contract = next((c for c in system.contracts if c.name == contract_name), None)
        if contract is None:
            raise ValueError(f"contract {contract_name} not found")
        selected = (
            transitions.for_contract(contract_name, system=system.name)
            if transitions is not None
            else next(item for item in lower_system(system) if item.contract == contract_name)
        )
    records = {record.name: record for record in getattr(system, "records", [])}
    principals = {p.name: p for p in getattr(system, "principals", [])}
    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    entities_map = {e.name: e for e in system.entities}
    record_names = set(records)
    adts = {a.name: a for a in getattr(system, "adts", [])}
    adt_names = set(adts)
    fabric_names = {fd.name for fd in getattr(system, "fabric_decls", []) if fd.lang != "forge"}
    entity_bindings = set(selected.bindings)
    enum_names: set[str] = {
        v
        for e in system.entities
        for f in e.fields
        if f.type_name == "Enum"
        for v in f.type_args
    } | {
        v
        for p in getattr(system, "principals", [])
        for f in p.fields
        if f.type_name == "Enum"
        for v in f.type_args
    }
    lookups = {
        op.binding: op
        for op in selected.operations
        if isinstance(op, LookupStatement)
    }
    constructs = {
        op.binding: op
        for op in selected.operations
        if isinstance(op, ConstructStatement)
    }
    idempotency = selected.idempotency_param
    exactly_once = (not is_query) and ("ExactlyOnce" in selected.guarantees)
    if exactly_once and not idempotency:
        raise ValueError("TypeScript ExactlyOnce emission requires idempotency key")

    router = _router_name(contract.name)
    execute_fn = f"{router}Execute"
    input_iface = f"{contract.name}Input"

    iface_fields = []
    extract_lines = []
    validations = []
    has_aggregates = any(isinstance(op, AggregateStatement) for op in selected.operations)

    def validate_input(expr: str, type_name: str, reject: str) -> list[str]:
        return _scalar_validation(expr, type_name, reject, refinements, exact_numeric=has_aggregates)

    for param in contract.params:
        reject = f"INVALID_{param.name.upper()}"
        opt_inner = _unwrap_optional(param.type_name)
        list_info = _unwrap_list(param.type_name)
        if opt_inner is not None:
            is_uuid_opt = opt_inner == "UUID" or (opt_inner.startswith("Ref<") and opt_inner.endswith(">"))
            iface_fields.append(f"  {param.name}?: {_ts_type(opt_inner, refinements)} | null;")
            if is_uuid_opt:
                extract_lines.append(
                    f'  const {param.name} = typeof input.{param.name} === "string" ? input.{param.name}.toLowerCase() : (input.{param.name} ?? null);'
                )
            else:
                extract_lines.append(f"  const {param.name} = input.{param.name} ?? null;")
            for check_line in validate_input(param.name, opt_inner, reject):
                validations.append(f"  if ({param.name} !== null) {{\n  {check_line}\n  }}")
        elif list_info is not None:
            elem_t, bound = list_info
            iface_fields.append(f"  {param.name}: {_ts_type(param.type_name, refinements)};")
            extract_lines.append(f"  const {param.name} = input.{param.name};")
            validations.append(
                f'  if (!Array.isArray({param.name}) || {param.name}.length > {bound}) '
                f'throw new HttpError(400, "{reject}");'
            )
            if elem_t in records:
                rec = records[elem_t]
                validations.append(f"  for (const _item of {param.name}) {{")
                validations.append(f'    if (!_item || typeof _item !== "object") throw new HttpError(400, "{reject}");')
                for fld in rec.fields:
                    for check_line in validate_input(f"_item.{fld.name}", fld.type_name, reject):
                        validations.append("  " + check_line)
                validations.append("  }")
            else:
                validations.append(f"  for (const _item of {param.name}) {{")
                for check_line in validate_input("_item", elem_t, reject):
                    validations.append("  " + check_line)
                validations.append("  }")
        elif param.type_name in principals:
            pr = principals[param.type_name]
            iface_fields.append(f"  {param.name}: {param.type_name};")
            extract_lines.append(
                f'  const {param.name} = input.{param.name} && typeof input.{param.name} === "object" '
                f"? {{ ...input.{param.name} }} : input.{param.name};"
            )
            validations.append(
                f'  if (!{param.name} || typeof {param.name} !== "object") throw new HttpError(400, "{reject}");'
            )
            for fld in pr.fields:
                validations.extend(
                    validate_input(f"{param.name}.{fld.name}", fld.type_name, reject)
                )
                if fld.type_name == "UUID" or (fld.type_name.startswith("Ref<") and fld.type_name.endswith(">")):
                    validations.append(
                        f"  {param.name}.{fld.name} = {param.name}.{fld.name}.toLowerCase();"
                    )
                if fld.type_name == "Enum" and fld.type_args:
                    allowed = ", ".join(repr(v) for v in fld.type_args)
                    validations.append(
                        f'  if (![{allowed}].includes({param.name}.{fld.name})) throw new HttpError(400, "{reject}");'
                    )
        else:
            is_uuid_param = param.type_name == "UUID" or (param.type_name.startswith("Ref<") and param.type_name.endswith(">"))
            iface_fields.append(f"  {param.name}: {_ts_type(param.type_name, refinements)};")
            if is_uuid_param:
                extract_lines.append(
                    f'  const {param.name} = typeof input.{param.name} === "string" ? input.{param.name}.toLowerCase() : input.{param.name};'
                )
            else:
                extract_lines.append(f"  const {param.name} = input.{param.name};")
            validations.extend(validate_input(param.name, param.type_name, reject))

    page = _unwrap_page(selected.return_type)
    if page:
        iface_fields.extend(["  cursor?: string | null;", "  limit?: number;"])
    params = ", ".join(param.name for param in contract.params)

    def _columns_of(kind_set: set[str], include_list: bool = False, include_rec: bool = False) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for entity in system.entities:
            cols: list[str] = []
            for declared in entity.fields:
                t = _unwrap_optional(declared.type_name) or declared.type_name
                if t in kind_set:
                    cols.append(_col(declared.name))
                elif include_list and _unwrap_list(declared.type_name) is not None:
                    cols.append(_col(declared.name))
                elif include_rec and (declared.type_name in record_names or declared.type_name in adt_names or _unwrap_map(declared.type_name) is not None):
                    cols.append(_col(declared.name))
            out[entity.name] = cols
        return out

    money_columns = _columns_of({"Currency"})
    quantity_columns = _columns_of({"Quantity"})
    timestamp_columns = _columns_of({"Timestamp"})
    json_columns = _columns_of(set(), include_list=True, include_rec=True)

    pending_mutations: dict[str, list[AssignmentStatement]] = {}
    operation_lines: list[str] = []
    include_policies = [
        policy for joins in selected.query_includes.values() for join in joins for policy in join.policies
    ]
    if _uses_clock_now([*selected.operations, *(ReturnStatement(p.expression) for p in include_policies)]):
        operation_lines.append("    const txNow = Date.now();")
    if selected.query_includes:
        operation_lines.extend([
            "    const $includes = new WeakMap<object, Record<string, unknown>>();",
            "    const $projectRow = (row: any) => {",
            "      const included = $includes.get(row);",
            "      return included === undefined ? row : { ...row, included };",
            "    };",
            "    const $project = (value: any) => Array.isArray(value) ? value.map($projectRow) : $projectRow(value);",
        ])
    result_construct = _contract_result_construct(selected.operations)
    result_binding = result_construct.binding if result_construct is not None else None
    def _render(e) -> str:
        return _ts_expr(e, entity_bindings, enum_names)
    value_names = set(selected.params) | set(selected.bindings)
    entity_list_types: dict[str, str] = {}

    # Build independent top-level lookup locking lines in canonical deadlock-free order.
    # For same-table lookups, acquire locks in deduplicated sorted runtime key order using
    # type-aware key comparison (never lowercasing case-sensitive String primary keys), and
    # fail closed with 409 ALIASED_ROW_MUTATION if two mutated bindings resolve to one row.
    # Emit the block at the first early lookup site so preceding `ensure`/`let` run first.
    mutated_bindings = {w.binding for w in selected.writes}
    emitted_early_lookups: set[str] = set()
    fabric_lock_keys: dict[str, str] = {}
    early_lock_lines: list[str] = []
    # Track mutated lookup bindings per table across ALL lookups (early + dependent) so
    # dependent lookups like `b = Db.get(Account, a.peerId)` also fail closed with
    # HTTP 409 ALIASED_ROW_MUTATION when both bindings resolve to the same primary key.
    all_mutated_by_table: dict[str, list[str]] = {}
    if not is_query:
        for r_acc in selected.reads:
            if r_acc.field == "__where__" or r_acc.binding not in mutated_bindings:
                continue
            t_name = _table(r_acc.entity)
            if r_acc.binding not in all_mutated_by_table.setdefault(t_name, []):
                all_mutated_by_table[t_name].append(r_acc.binding)
    early_checked_tables: set[str] = set()
    if not is_query and len(selected.lock_order) > 1:
        lock_summary = ", ".join(f"{t}({b})" for t, b, _k in selected.lock_order)
        early_lock_lines.append(f"    // Canonical lock order: [{lock_summary}]")
        top_lookup_by_binding = {
            op.binding: op
            for op in selected.operations
            if isinstance(op, LookupStatement)
        }
        grouped_lookups: list[tuple[str, list[LookupStatement]]] = []
        group_index: dict[str, int] = {}
        for _tbl, bname, _ksrc in selected.lock_order:
            op = top_lookup_by_binding.get(bname)
            if op is None:
                continue
            tbl_name = _table(op.entity)
            if tbl_name not in group_index:
                group_index[tbl_name] = len(grouped_lookups)
                grouped_lookups.append((tbl_name, []))
            grouped_lookups[group_index[tbl_name]][1].append(op)

        for tbl_name, ops_group in grouped_lookups:
            ent_obj = entities_map.get(ops_group[0].entity)
            id_field = next((f for f in ent_obj.fields if f.name == "id"), None) if ent_obj else None
            id_type = id_field.type_name if id_field else "String"
            is_uuid_pk = id_type == "UUID" or (id_type.startswith("Ref<") and id_type.endswith(">"))
            is_num_pk = id_type in {"Int", "Quantity", "Currency", "Timestamp"}

            def _norm_key(js_expr: str) -> str:
                if is_uuid_pk:
                    return f"String({js_expr}).toLowerCase()"
                if is_num_pk:
                    return f"Number({js_expr})"
                return f"String({js_expr})"

            sort_call = ".sort((a, b) => a - b)" if is_num_pk else ".sort()"
            group_mutated = [op.binding for op in ops_group if op.binding in mutated_bindings]

            if len(ops_group) == 1:
                op = ops_group[0]
                emitted_early_lookups.add(op.binding)
                early_lock_lines.extend(
                    [
                        f'    const {op.binding} = await trx("{tbl_name}").where({{ id: {_ts_expr(op.key, entity_bindings, enum_names, fabric_names=fabric_names)} }}).forUpdate().first();',
                        f'    if (!{op.binding}) throw new HttpError(404, "{op.reject_code}");',
                    ]
                )
            elif len(ops_group) == 2:
                op0, op1 = ops_group
                emitted_early_lookups.add(op0.binding)
                emitted_early_lookups.add(op1.binding)
                keys = []
                for op in (op0, op1):
                    key = _ts_expr(op.key, entity_bindings, enum_names, fabric_names=fabric_names)
                    if _has_fabric_call(op.key, fabric_names):
                        kvar = f"_lkKey_{op.binding}"
                        fabric_lock_keys[op.binding] = kvar
                        early_lock_lines.append(f"    const {kvar} = {key};")
                        key = kvar
                    keys.append(key)
                k0, k1 = keys
                nk0 = _norm_key(k0)
                nk1 = _norm_key(k1)
                if len(group_mutated) >= 2:
                    early_lock_lines.append(
                        f'    if ({nk0} === {nk1}) throw new HttpError(409, "ALIASED_ROW_MUTATION");'
                    )
                    if len(all_mutated_by_table.get(tbl_name, [])) == len(group_mutated):
                        early_checked_tables.add(tbl_name)
                early_lock_lines.extend(
                    [
                        f"    let {op0.binding}: any;",
                        f"    let {op1.binding}: any;",
                        f"    if ({nk0} <= {nk1}) {{",
                        f'      {op0.binding} = await trx("{tbl_name}").where({{ id: {k0} }}).forUpdate().first();',
                        f"      {op1.binding} = {nk1} === {nk0}",
                        f"        ? ({op0.binding} ? structuredClone({op0.binding}) : {op0.binding})",
                        f'        : await trx("{tbl_name}").where({{ id: {k1} }}).forUpdate().first();',
                        "    } else {",
                        f'      {op1.binding} = await trx("{tbl_name}").where({{ id: {k1} }}).forUpdate().first();',
                        f'      {op0.binding} = await trx("{tbl_name}").where({{ id: {k0} }}).forUpdate().first();',
                        "    }",
                        f'    if (!{op0.binding}) throw new HttpError(404, "{op0.reject_code}");',
                        f'    if (!{op1.binding}) throw new HttpError(404, "{op1.reject_code}");',
                    ]
                )
            else:
                key_vars: list[str] = []
                mut_norm_vars: list[str] = []
                for op in ops_group:
                    emitted_early_lookups.add(op.binding)
                    kvar = f"_lkKey_{op.binding}"
                    key_vars.append(kvar)
                    early_lock_lines.append(
                        f"    const {kvar} = {_ts_expr(op.key, entity_bindings, enum_names, fabric_names=fabric_names)};"
                    )
                    if op.binding in mutated_bindings:
                        mut_norm_vars.append(_norm_key(kvar))
                if len(mut_norm_vars) >= 2:
                    seen_var = f"_seenMut_{tbl_name}"
                    early_lock_lines.extend(
                        [
                            f"    const {seen_var} = new Set<any>();",
                            f"    for (const _mk of [{', '.join(mut_norm_vars)}]) {{",
                            f'      if ({seen_var}.has(_mk)) throw new HttpError(409, "ALIASED_ROW_MUTATION");',
                            f"      {seen_var}.add(_mk);",
                            "    }",
                        ]
                    )
                    if len(all_mutated_by_table.get(tbl_name, [])) == len(mut_norm_vars):
                        early_checked_tables.add(tbl_name)
                orig_var = f"_origKeys_{tbl_name}"
                map_var = f"_lockedRows_{tbl_name}"
                early_lock_lines.append(f"    const {orig_var} = new Map<any, any>();")
                for kvar in key_vars:
                    nk = _norm_key(kvar)
                    early_lock_lines.append(f"    if (!{orig_var}.has({nk})) {orig_var}.set({nk}, {kvar});")
                early_lock_lines.extend(
                    [
                        f"    const {map_var} = new Map<any, any>();",
                        f"    for (const _nk of [...{orig_var}.keys()]{sort_call}) {{",
                        f'      const _row = await trx("{tbl_name}").where({{ id: {orig_var}.get(_nk) }}).forUpdate().first();',
                        f"      if (_row) {map_var}.set({_norm_key('_row.id')}, _row);",
                        "    }",
                    ]
                )
                for op, kvar in zip(ops_group, key_vars):
                    raw_var = f"_raw_{op.binding}"
                    early_lock_lines.extend(
                        [
                            f"    const {raw_var} = {map_var}.get({_norm_key(kvar)});",
                            f'    if (!{raw_var}) throw new HttpError(404, "{op.reject_code}");',
                            f"    const {op.binding} = structuredClone({raw_var});",
                        ]
                    )
            for op in ops_group:
                for fn_name, cmap in (
                    ("readMoney", money_columns),
                    ("readQuantity", quantity_columns),
                    ("readTimestamp", timestamp_columns),
                    ("readJson", json_columns),
                ):
                    cols = cmap.get(op.entity, [])
                    if cols:
                        early_lock_lines.append(
                            f"    {fn_name}({op.binding}, {_ts_columns(cols)});"
                        )

    universal_alias_tables: set[str] = {
        tbl
        for tbl, bnames in all_mutated_by_table.items()
        if len(bnames) >= 2 and tbl not in early_checked_tables
    }
    def _pk_norm_for_entity(entity_name: str, id_js: str) -> str:
        ent_obj = entities_map.get(entity_name)
        id_field = next((f for f in ent_obj.fields if f.name == "id"), None) if ent_obj else None
        id_type = id_field.type_name if id_field else "String"
        if id_type == "UUID" or (id_type.startswith("Ref<") and id_type.endswith(">")):
            return f"String({id_js}).toLowerCase()"
        if id_type in {"Int", "Quantity", "Currency", "Timestamp"}:
            return f"Number({id_js})"
        return f"String({id_js})"

    for _utbl in sorted(universal_alias_tables):
        operation_lines.append(f"    const _seenMutPk_{_utbl} = new Set<any>();")

    early_locks_flushed = False

    def emit_ops(ops: list[Statement], indent: int = 4) -> None:
        nonlocal result_binding, early_locks_flushed
        pad = " " * indent
        for operation in ops:
            if isinstance(operation, LookupStatement):
                if operation.binding in emitted_early_lookups:
                    if not early_locks_flushed:
                        operation_lines.extend(early_lock_lines)
                        for _eb in sorted(emitted_early_lookups):
                            if _eb in mutated_bindings:
                                _e_ent = selected.bindings.get(_eb, "")
                                _e_tbl = _table(_e_ent)
                                if _e_tbl in universal_alias_tables:
                                    _epk = _pk_norm_for_entity(_e_ent, f"{_eb}.id")
                                    operation_lines.append(
                                        f'    if (_seenMutPk_{_e_tbl}.has({_epk})) throw new HttpError(409, "ALIASED_ROW_MUTATION");'
                                    )
                                    operation_lines.append(f"    _seenMutPk_{_e_tbl}.add({_epk});")
                        early_locks_flushed = True
                    continue
                lock_suffix = "" if is_query else ".forUpdate()"
                operation_lines.extend(
                    [
                        f'{pad}const {operation.binding} = await trx("{_table(operation.entity)}").where({{ id: {_ts_expr(operation.key, entity_bindings, enum_names, fabric_names=fabric_names)} }}){lock_suffix}.first();',
                        f'{pad}if (!{operation.binding}) throw new HttpError(404, "{operation.reject_code}");',
                    ]
                )
                for fn_name, cmap in (
                    ("readMoney", money_columns),
                    ("readQuantity", quantity_columns),
                    ("readTimestamp", timestamp_columns),
                    ("readJson", json_columns),
                ):
                    cols = cmap.get(operation.entity, [])
                    if cols:
                        operation_lines.append(
                            f"{pad}{fn_name}({operation.binding}, {_ts_columns(cols)});"
                        )
                _ltbl = _table(operation.entity)
                if not is_query and operation.binding in mutated_bindings and _ltbl in universal_alias_tables:
                    _lpk = _pk_norm_for_entity(operation.entity, f"{operation.binding}.id")
                    operation_lines.append(
                        f'{pad}if (_seenMutPk_{_ltbl}.has({_lpk})) throw new HttpError(409, "ALIASED_ROW_MUTATION");'
                    )
                    operation_lines.append(f"{pad}_seenMutPk_{_ltbl}.add({_lpk});")
            elif isinstance(operation, AggregateStatement):
                operation_lines.extend(_emit_aggregate(operation, selected, system, enum_names, pad))
                value_names.add(operation.binding)
            elif isinstance(operation, WhereStatement):
                joins = selected.query_includes.get(operation.binding, [])
                table = _table(operation.entity)
                base_prefix = "$base." if joins else ""
                filters = "".join(
                    _emit_where_filters(
                        operation.predicate,
                        operation.row_var,
                        entity_bindings,
                        value_names,
                        fabric_names,
                        table_alias=base_prefix,
                    )
                )
                source = f'trx("{table}")'
                join_projections = []
                if joins:
                    source = f'trx({{ $base: "{table}" }}).select("$base.*")'
                    for index, join in enumerate(joins):
                        table_alias = f"$join{index}"
                        target = next(entity for entity in system.entities if entity.name == join.target)
                        on = []
                        projection_policies = []
                        field_values: dict[str, str] = {}
                        actor_value = ""
                        if join.policies:
                            assert selected.principal_param is not None
                            actor_name, principal_type = selected.principal_param
                            actor_fields = {fld.name: fld.type_name for fld in principals[principal_type].fields}
                            row_fields = {fld.name: fld.type_name for fld in target.fields}
                            field_values = {
                                **{f"actor.{name}": f"actor.{name}" for name in actor_fields},
                                **{f"row.{name}": f"row.{_col(name)}" for name in row_fields},
                                "actor": "actor",
                                "$readPolicy": "",
                            }
                            for pol in join.policies:
                                sql = _join_policy_sql(pol.expression, row_fields, actor_fields, table_alias, actor_name, enum_names)
                                if sql is None:
                                    projection_policies.append(pol)
                                else:
                                    on.append(f".andOn(trx.raw({json.dumps(sql[0])}, [{', '.join(sql[1])}]))")
                            if projection_policies:
                                props = []
                                for name, type_name in actor_fields.items():
                                    value = f"{actor_name}.{name}"
                                    if _unwrap_optional(type_name) is not None:
                                        value += " ?? null"
                                    props.append(f'["{name}"]: {value}')
                                actor_value = "{ " + ", ".join(props) + " }"
                        fk = f'"$base.{_col(join.field)}", "{table_alias}.id"'
                        join_table = f'{{ {table_alias}: "{_table(join.target)}" }}'
                        if on:
                            source += f".leftJoin({join_table}, function (this: any) {{ this.on({fk}){''.join(on)}; }})"
                        else:
                            source += f".leftJoin({join_table}, {fk})"
                        cols = [(_col(fld.name), f"$joined{index}_{pos}") for pos, fld in enumerate(target.fields)]
                        join_projections.append((cols, projection_policies, field_values, actor_value))
                        aliases = ", ".join(f'{alias}: "{table_alias}.{col}"' for col, alias in cols)
                        source += f".select({{ {aliases} }})"
                columns = [(base_prefix + _col(name), direction) for name, direction in operation.order_by]
                ordering = "".join(f'.orderBy("{column}", "{direction}")' for column, direction in columns)
                if operation.binding == selected.query_page_binding:
                    assert page
                    fields = {fld.name: fld for fld in entities_map[operation.entity].fields}
                    order_keys = []
                    cursor_cols = []
                    timestamp_aliases = []
                    for index, ((name, _), (column, direction)) in enumerate(zip(operation.order_by, columns)):
                        fld = fields[name]
                        inner = _unwrap_optional(fld.type_name)
                        base = _resolve_base_type(inner or fld.type_name, refinements)
                        key = dict(column=column, direction=direction, nullable=inner is not None and name != "id",
                                   kind="UUID" if _unwrap_ref(base) else base)
                        if base == "Enum":
                            refinement = refinements.get(inner or fld.type_name)
                            key["variants"] = refinement.base_args if refinement else fld.type_args
                        order_keys.append(key)
                        if base == "Timestamp":
                            # pg's Date parser truncates to milliseconds. Keep the exact sort value.
                            alias = f"$cursor{index}"
                            fmt = """to_char(?? AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') as ??"""
                            if not joins and not timestamp_aliases:
                                source += '.select("*")'
                            source += f".select(trx.raw({json.dumps(fmt)}, {json.dumps([column, alias])}))"
                            cursor_cols.append(f"$lastRow.{alias}")
                            timestamp_aliases.append(alias)
                        else:
                            cursor_cols.append(f"$lastRow.{_col(name)}")
                    validations.extend([
                        f"  const $pageOrder = {json.dumps(order_keys)} as const;",
                        "  const $pageCursor = $decodePageCursor(input.cursor, $pageOrder);",
                        f"  const $limit = $pageLimit(input.limit, {operation.limit or page[1]}, {page[1]});",
                    ])
                    operation_lines.extend([
                        f"{pad}const $pageQuery = {source}{filters}{ordering};",
                        f"{pad}if ($pageCursor) $afterPageCursor($pageQuery, $pageOrder, $pageCursor);",
                        f"{pad}const {operation.binding} = await $pageQuery.limit($limit + 1);",
                        f"{pad}let $nextCursor: string | null = null;",
                        f"{pad}if ({operation.binding}.length > $limit) {{",
                        f"{pad}  {operation.binding}.pop();",
                        f"{pad}  const $lastRow = {operation.binding}[$limit - 1];",
                        f'{pad}  $nextCursor = Buffer.from(JSON.stringify([{", ".join(cursor_cols)}])).toString("base64url");',
                        f"{pad}}}",
                    ])
                    if timestamp_aliases:
                        deletes = " ".join(f"delete $row.{alias};" for alias in timestamp_aliases)
                        operation_lines.append(f"{pad}for (const $row of {operation.binding}) {{ {deletes} }}")
                else:
                    operation_lines.append(
                        f"{pad}const {operation.binding} = await {source}{filters}{ordering}.limit({operation.limit});"
                    )
                if joins:
                    operation_lines.append(f"{pad}for (const $row of {operation.binding}) {{")
                    operation_lines.append(f"{pad}  const $joined: Record<string, unknown> = Object.create(null);")
                    for index, (join, projection) in enumerate(zip(joins, join_projections)):
                        cols, projection_policies, field_values, actor_value = projection
                        target_var = f"$target{index}"
                        mapped = ", ".join(f'["{col}"]: $row.{alias}' for col, alias in cols)
                        operation_lines.append(f"{pad}  const {target_var} = {{ {mapped} }};")
                        for _, alias in cols:
                            operation_lines.append(f"{pad}  delete $row.{alias};")
                        prop = f'$joined["{join.field}"]'
                        operation_lines.append(f"{pad}  {prop} = null;")
                        operation_lines.append(f"{pad}  if ({target_var}.id != null) {{")
                        for fn_name, cmap in (
                            ("readMoney", money_columns),
                            ("readQuantity", quantity_columns),
                            ("readTimestamp", timestamp_columns),
                            ("readJson", json_columns),
                        ):
                            if cols_to_read := cmap.get(join.target):
                                operation_lines.append(
                                    f"{pad}    {fn_name}({target_var}, {_ts_columns(cols_to_read)});"
                                )
                        if projection_policies:
                            conditions = " && ".join(
                                f"({_ts_expr(pol.expression, {'row'}, enum_names, field_values, fabric_names, adts)} === true)"
                                for pol in projection_policies
                            )
                            operation_lines.append(
                                f"{pad}    if (await (async (row: any, actor: any) => {conditions})"
                                f"({target_var}, {actor_value})) {prop} = {target_var};"
                            )
                        else:
                            operation_lines.append(f"{pad}    {prop} = {target_var};")
                        operation_lines.append(f"{pad}  }}")
                    operation_lines.append(f"{pad}  $includes.set($row, $joined);")
                    operation_lines.append(f"{pad}}}")
                ent_cols_ops: list[str] = []
                for fn_name, cmap in (
                    ("readMoney", money_columns),
                    ("readQuantity", quantity_columns),
                    ("readTimestamp", timestamp_columns),
                    ("readJson", json_columns),
                ):
                    cols = cmap.get(operation.entity, [])
                    if cols:
                        ent_cols_ops.append(f"{fn_name}(_row, {_ts_columns(cols)});")
                if ent_cols_ops:
                    operation_lines.append(f"{pad}for (const _row of {operation.binding}) {{")
                    for line in ent_cols_ops:
                        operation_lines.append(f"{pad}  {line}")
                    operation_lines.append(f"{pad}}}")
                value_names.add(operation.binding)
                entity_list_types[operation.binding] = operation.entity
            elif isinstance(operation, ReturnStatement):
                if is_query:
                    body = _ts_expr(operation.value, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))
                    if selected.query_includes:
                        body = f"$project({body})"
                    if page:
                        body = f"{{ items: {body}, next_cursor: $nextCursor }}"
                    operation_lines.append(
                        f"{pad}return {{ status: 200, body: {body} }};"
                    )
                else:
                    result_binding = f"_ret_{contract.name}"
                    operation_lines.append(
                        f"{pad}const {result_binding} = {_ts_expr(operation.value, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))};"
                    )
            elif isinstance(operation, EnsureStatement):
                operation_lines.append(
                    f'{pad}if (!({_ts_expr(operation.condition, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))})) throw new HttpError(400, "{operation.reject_code}");'
                )
            elif isinstance(operation, LetStatement):
                type_ann = (
                    f": {_ts_type(operation.type_ref)}"
                    if operation.type_ref is not None
                    else ""
                )
                operation_lines.append(
                    f"{pad}let {operation.binding}{type_ann} = {_ts_expr(operation.value, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))};"
                )
                value_names.add(operation.binding)
            elif isinstance(operation, SetStatement):
                operation_lines.append(
                    f"{pad}{operation.target} {operation.op} {_ts_expr(operation.value, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))};"
                )
            elif isinstance(operation, AssignmentStatement):
                binding = operation.target.target
                if not isinstance(binding, NameExpr):
                    raise ValueError("non-name mutation target")
                if binding.name in lookups:
                    pending_mutations.setdefault(binding.name, []).append(operation)
                elif binding.name not in constructs:
                    raise ValueError(
                        f"mutation target {binding.name} has no preceding lookup or construction"
                    )
                if operation.op == "-=":
                    operation_lines.append(
                        f"{pad}{binding.name}.{_col(operation.target.field)} -= {_ts_expr(operation.value, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))};"
                    )
                elif operation.op == "+=":
                    operation_lines.append(
                        f"{pad}{binding.name}.{_col(operation.target.field)} += {_ts_expr(operation.value, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))};"
                    )
                else:
                    operation_lines.append(
                        f"{pad}{binding.name}.{_col(operation.target.field)} = {_ts_expr(operation.value, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))};"
                    )
            elif isinstance(operation, IfStatement):
                operation_lines.append(
                    f"{pad}if ({_ts_expr(operation.condition, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))}) {{"
                )
                emit_ops(operation.then_body, indent + 2)
                if operation.else_body:
                    operation_lines.append(f"{pad}}} else {{")
                    emit_ops(operation.else_body, indent + 2)
                operation_lines.append(f"{pad}}}")
            elif isinstance(operation, ForStatement):
                value_names.add(operation.binding)
                added_entity_binding = False
                if (
                    isinstance(operation.iterable, NameExpr)
                    and operation.iterable.name in entity_list_types
                    and operation.binding not in entity_bindings
                ):
                    entity_bindings.add(operation.binding)
                    added_entity_binding = True
                operation_lines.append(
                    f"{pad}for (const {operation.binding} of {_ts_expr(operation.iterable, entity_bindings, enum_names, fabric_names=fabric_names, adts=adts, entity_list_vars=set(entity_list_types))}) {{"
                )
                emit_ops(operation.body, indent + 2)
                operation_lines.append(f"{pad}}}")
                if added_entity_binding:
                    entity_bindings.discard(operation.binding)
            elif isinstance(operation, WhileStatement):
                cond_ts = _ts_expr(
                    operation.condition,
                    entity_bindings,
                    enum_names,
                    fabric_names=fabric_names,
                    adts=adts,
                    entity_list_vars=set(entity_list_types),
                )
                operation_lines.append(f"{pad}while ({cond_ts}) {{")
                emit_ops(operation.body, indent + 2)
                operation_lines.append(f"{pad}}}")
            elif isinstance(operation, ConstructStatement):
                values = ",\n".join(
                    f"{pad}  {_col(name)}: {_constructor_value(value, lookups, value_names, entity_bindings, fabric_names, adts)}"
                    for name, value in operation.fields.items()
                )
                operation_lines.append(
                    f"{pad}const {operation.binding} = {{\n{values}\n{pad}}};"
                )
            elif isinstance(operation, DeleteStatement):
                for val in operation.values:
                    binding = val.name if isinstance(val, NameExpr) else str(val)
                    ent_name = selected.bindings.get(binding)
                    if ent_name is None:
                        raise ValueError(f"cannot delete unknown binding {binding!r}")
                    tbl = f"{ent_name.lower()}s"
                    operation_lines.append(
                        f'{pad}await trx("{tbl}").where({{ id: {binding}.id }}).delete();'
                    )
            elif isinstance(operation, SaveStatement):
                operation_lines.extend(
                    _emit_save(
                        operation,
                        selected,
                        lookups,
                        constructs,
                        pending_mutations,
                        money_columns,
                        quantity_columns,
                        timestamp_columns,
                        json_columns,
                        fabric_lock_keys=fabric_lock_keys,
                    )
                )
            elif isinstance(operation, OutcomeStatement):
                operation_lines.append(f'{pad}_lxOutcome = {json.dumps(operation.name)};')
            elif isinstance(operation, EmitStatement):
                if not exactly_once or not idempotency:
                    raise ValueError(
                        "durable emit requires ExactlyOnce with an explicit idempotency key"
                    )
                effect = operation.stream
                operation_lines.append(
                    f'''{pad}await trx("lx_outbox").insert({{
{pad}  event_id: stableEventId({idempotency}, "{effect}"),
{pad}  contract_name: "{contract.name}",
{pad}  idempotency_key: {idempotency},
{pad}  effect_name: "{effect}",
{pad}  payload: JSON.stringify({{ eventId: stableEventId({idempotency}, "{effect}"), data: {_ts_expr(operation.value, entity_bindings, enum_names, fabric_names=fabric_names)} }})
{pad}}});'''
                )

    emit_ops(selected.operations)

    leftover = [name for name, ops in pending_mutations.items() if ops]
    if leftover:
        raise ValueError(
            f"unsaved mutations for bindings: {', '.join(sorted(leftover))}"
        )

    declared_outcomes = list(getattr(contract, "outcomes", []))
    if declared_outcomes:
        operation_lines.insert(0, f"    let _lxOutcome: string = {json.dumps(declared_outcomes[0])};")
        body_expr = f"{{ ok: true, outcome: _lxOutcome, result: {result_binding if result_binding is not None else 'null'} }}"
    else:
        body_expr = result_binding if result_binding is not None else "null"
    if exactly_once:
        operation_lines.append(
            f'''    const result = {{ status: 200, body: {body_expr} }};
    await trx("lx_contract_executions")
      .where({{ contract_name: "{contract.name}", idempotency_key: {idempotency} }})
      .update({{ response: JSON.stringify(result.body), http_status: result.status, completed_at: trx.fn.now() }});
    return result;'''
        )
        claim_block = f'''      const [claim] = await trx("lx_contract_executions").insert({{
        contract_name: "{contract.name}",
        idempotency_key: {idempotency},
        request_hash: requestHash
      }}).onConflict(["contract_name", "idempotency_key"]).ignore().returning("*");
      if (!claim) {{
        const prior = await trx("lx_contract_executions")
          .where({{ contract_name: "{contract.name}", idempotency_key: {idempotency} }})
          .forUpdate().first();
        if (!prior) throw new HttpError(409, "IDEMPOTENCY_CLAIM_LOST");
        if (prior.request_hash !== requestHash) throw new HttpError(409, "IDEMPOTENCY_KEY_REUSED");
        // A committed claim with no completion means the earlier attempt died
        // before commit, so its effects rolled back and re-execution is safe.
        if (prior.completed_at !== null) return {{ status: prior.http_status, body: prior.response }};
      }}
'''
        hash_line = f'  const requestHash = createHash("sha256").update(canonical({{ {params} }})).digest("hex");\n'
    else:
        def _ts_def_returns(ops) -> bool:
            for op in ops:
                if isinstance(op, ReturnStatement):
                    return True
                if isinstance(op, IfStatement) and op.else_body:
                    if _ts_def_returns(op.then_body) and _ts_def_returns(op.else_body):
                        return True
            return False

        if not (is_query and _ts_def_returns(selected.operations)):
            operation_lines.append(
                f"    return {{ status: 200, body: {body_expr} }};"
            )
        claim_block = ""
        hash_line = ""

    operations = "\n".join(operation_lines)
    extracts = "\n".join(extract_lines)
    checks = "\n".join(validations)
    iface_body = "\n".join(iface_fields)
    route_method = "get" if is_query else "post"
    p_param = selected.principal_param[0] if selected.principal_param else None
    catch_block = '''  } catch (err) {
    if (err instanceof HttpError) return res.status(err.status).json({ error: err.code });
    const pgCode = (err as { code?: unknown } | null)?.code;
    if (pgCode === "23505") return res.status(409).json({ error: "DUPLICATE_RESOURCE" });
    return res.status(500).json({ error: "TRANSACTION_FAILURE" });
  }'''
    if params or page:
        if p_param is not None:
            non_p_params = ", ".join(param.name for param in contract.params if param.name != p_param)
            if is_query:
                extract_stmt = ""
                input_src = f"{{ ...((req.query ?? {{}}) as Record<string, unknown>), {p_param}: _principal }}"
            else:
                extract_stmt = f"\n  const {{ {non_p_params} }} = (req.body ?? {{}}) as Record<string, unknown>;" if non_p_params else ""
                input_src = f"{{ {non_p_params}, {p_param}: _principal }}" if non_p_params else f"{{ {p_param}: _principal }}"
            principal_guard = "\n  const _principal = (res.locals as Record<string, unknown>).__skylangPrincipal;\n  if (!_principal) return res.status(401).json({ error: \"UNAUTHORIZED\" });"
        else:
            principal_guard = ""
            extract_stmt = "" if is_query else f"\n  const {{ {params} }} = req.body ?? {{}};"
            input_src = "((req.query ?? {}) as Record<string, unknown>)" if is_query else f"{{ {params} }}"
        route_handler = f'''export const {router} = Router();

{router}.{route_method}("/{contract.name.lower()}", async (req, res) => {{{principal_guard}{extract_stmt}
  try {{
    const result = await {execute_fn}({input_src} as {input_iface});
    return res.status(result.status).json(result.body);
{catch_block}
}});
'''
    else:
        route_handler = f'''export const {router} = Router();

{router}.{route_method}("/{contract.name.lower()}", async (req, res) => {{
  try {{
    const result = await {execute_fn}((req.body ?? {{}}) as {input_iface});
    return res.status(result.status).json(result.body);
{catch_block}
}});
'''

    advisory_lock_lines = ""
    if not is_query:
        entities_by_name = {ent.name: ent for ent in system.entities}
        touched_ent_names = sorted(
            {
                selected.bindings[b]
                for b in (
                    {w.binding for w in selected.writes}
                    | {c.binding for c in selected.creates}
                )
                if b in selected.bindings
            }
        )
        lock_stmts = []
        for ent_name in touched_ent_names:
            ent_obj = entities_by_name.get(ent_name)
            if ent_obj is None:
                continue
            needs_lock = any(
                getattr(inv, "scope", None) == "pairwise" for inv in ent_obj.invariants
            ) or any(
                getattr(uq, "where", None) is not None for uq in getattr(ent_obj, "uniques", [])
            )
            if needs_lock:
                lock_key = _advisory_lock_key(system.name, ent_name)
                lock_stmts.append(
                    f'    if (typeof (trx as any).raw === "function") await (trx as any).raw("SELECT pg_advisory_xact_lock(?)", [{lock_key}]);\n'
                )
        advisory_lock_lines = "".join(lock_stmts)

    return f'''export interface {input_iface} {{
{iface_body}
}}

export async function {execute_fn}(input: {input_iface}): Promise<{{ status: number; body: any }}> {{
{extracts}
{checks}
{hash_line}  return await db.transaction(async (trx: any) => {{
{advisory_lock_lines}{claim_block}{operations}
  }});
}}

{route_handler}'''


def _advisory_lock_key(system_name: str, entity_name: str) -> int:
    digest = hashlib.sha256(f"{system_name}.{entity_name}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], byteorder="big", signed=True)


def _ts_type(type_name: str, refinements: dict | None = None) -> str:
    if refinements and type_name in refinements:
        return _ts_type(refinements[type_name].base_type, refinements)
    opt_inner = _unwrap_optional(type_name)
    if opt_inner is not None:
        return f"{_ts_type(opt_inner, refinements)} | null"
    list_info = _unwrap_list(type_name)
    if list_info is not None:
        elem_t, _bound = list_info
        return f"Array<{_ts_type(elem_t, refinements)}>"
    map_info = _unwrap_map(type_name)
    if map_info is not None:
        _kt, vt, _bound = map_info
        return f"Record<string, {_ts_type(vt, refinements)}>"
    if type_name.startswith("Ref<") and type_name.endswith(">"):
        return "string"
    if type_name in {"Int", "Quantity", "Currency", "Timestamp"}:
        return "number"
    if type_name == "Bool":
        return "boolean"
    if type_name in {"UUID", "String", "Text", "Email", "Enum"}:
        return "string"
    return type_name


def _emit_stitch_decl(stitch: StitchDecl, refinements: dict | None = None) -> str:
    if not stitch.items:
        return f"export type {stitch.name} = never;"
    lines = []
    lines.append(f"export type {stitch.name} =")
    for item in stitch.items:
        props = []
        for param in item.params:
            props.append(f"{param.name}: {_ts_type(param.type_name, refinements)}")
        props_str = "; ".join(props)
        if props_str:
            lines.append(f'  | {{ type: "{item.name}"; {props_str} }}')
        else:
            lines.append(f'  | {{ type: "{item.name}" }}')
    lines.append(";")
    return "\n".join(lines)


def _ts_seam_expr(
    expr,
    member_vars: set[str],
    local_vars: set[str] | None = None,
    fabric_names: set[str] | None = None,
    adts: dict | None = None,
) -> str:
    locals_set = local_vars or set()
    if isinstance(expr, NameExpr):
        if expr.name in locals_set:
            return expr.name
        if expr.name in member_vars:
            return f"this.{expr.name}"
        return expr.name
    if isinstance(expr, LiteralExpr):
        if isinstance(expr.value, bool):
            return "true" if expr.value else "false"
        if expr.value is None:
            return "null"
        if isinstance(expr.value, str):
            return repr(expr.value)
        if isinstance(expr.value, Decimal):
            return str(to_minor_units(expr.value))
        return str(expr.value)
    if isinstance(expr, UnaryExpr):
        if expr.op == "-":
            return f"(-{_ts_seam_expr(expr.operand, member_vars, locals_set, fabric_names, adts)})"
        return f"(!{_ts_seam_expr(expr.operand, member_vars, locals_set, fabric_names, adts)})"
    if isinstance(expr, FieldExpr):
        if isinstance(expr.target, NameExpr) and expr.target.name in locals_set:
            return f"{expr.target.name}.{expr.field}"
        return f"{_ts_seam_expr(expr.target, member_vars, locals_set, fabric_names, adts)}.{_col(expr.field)}"
    if isinstance(expr, BinaryExpr):
        left_str = _ts_seam_expr(expr.left, member_vars, locals_set, fabric_names, adts)
        right_str = _ts_seam_expr(expr.right, member_vars, locals_set, fabric_names, adts)
        if expr.op == "==>":
            return f"((!({left_str})) || ({right_str}))"
        op = {"==": "===", "!=": "!=="}.get(expr.op, expr.op)
        rendered = f"({left_str} {op} {right_str})"
        if expr.op == "/":
            return f"Math.trunc{rendered}"
        return rendered
    if isinstance(expr, CallExpr):
        if expr.function == "UUID.generate":
            return "randomUUID()"
        if expr.function == "distinct" and len(expr.args) >= 2:
            rendered = [_ts_seam_expr(a, member_vars, locals_set, fabric_names, adts) for a in expr.args]
            if len(rendered) == 2:
                return f"({rendered[0]} !== {rendered[1]})"
            params_d = ", ".join(f"_d{i}: any" for i in range(len(rendered)))
            checks_d = " && ".join(
                f"(_d{i} !== _d{j})"
                for i in range(len(rendered))
                for j in range(i + 1, len(rendered))
            )
            return f"(({params_d}) => ({checks_d}))({', '.join(rendered)})"
        if adts:
            for adt in adts.values():
                vdef = next((v for v in adt.variants if v.name == expr.function), None)
                if vdef is not None:
                    f_parts = [f'tag: "{vdef.name}"'] + [
                        f"{fld.name}: {_ts_seam_expr(arg, member_vars, locals_set, fabric_names, adts)}"
                        for fld, arg in zip(vdef.fields, expr.args)
                    ]
                    return f"({{ {', '.join(f_parts)} }})"
        if "." in expr.function:
            args_str = ", ".join(
                _ts_seam_expr(a, member_vars, locals_set, fabric_names, adts) for a in expr.args
            )
            return _ts_foreign_call(expr.function, args_str, fabric_names)
    raise ValueError(f"unsupported seam expression {type(expr).__name__}")


def _ts_seam_stmt(
    stmt,
    member_vars: set[str],
    indent: int = 4,
    *,
    local_vars: set[str] | None = None,
    fabric_names: set[str] | None = None,
    bound_stitch: StitchDecl | None = None,
    adts: dict | None = None,
) -> str:
    spacing = " " * indent
    locals_set = set(local_vars or set())
    if isinstance(stmt, SeamEnsureStatement):
        cond_str = _ts_seam_expr(stmt.condition, member_vars, locals_set, fabric_names, adts)
        return f'{spacing}if (!({cond_str})) throw new HttpError(400, "{stmt.reject_code}");'
    if isinstance(stmt, LetStatement):
        val_str = _ts_seam_expr(stmt.value, member_vars, locals_set, fabric_names, adts)
        locals_set.add(stmt.binding)
        if local_vars is not None:
            local_vars.add(stmt.binding)
        return f"{spacing}let {stmt.binding} = {val_str};"
    if isinstance(stmt, SetStatement):
        val_str = _ts_seam_expr(stmt.value, member_vars, locals_set, fabric_names, adts)
        target_prefix = "this." if (stmt.target in member_vars and stmt.target not in locals_set) else ""
        return f"{spacing}{target_prefix}{stmt.target} {stmt.op} {val_str};"
    if isinstance(stmt, SeamWhileStatement):
        cond_str = _ts_seam_expr(stmt.condition, member_vars, locals_set, fabric_names, adts)
        body_lines = [
            _ts_seam_stmt(s, member_vars, indent + 4, local_vars=set(locals_set), fabric_names=fabric_names, bound_stitch=bound_stitch, adts=adts)
            for s in stmt.body
        ]
        body_str = "\n".join(body_lines)
        return f"{spacing}while ({cond_str}) {{\n{body_str}\n{spacing}}}"
    if isinstance(stmt, SeamIfStatement):
        cond_str = _ts_seam_expr(stmt.condition, member_vars, locals_set, fabric_names, adts)
        then_lines = [
            _ts_seam_stmt(s, member_vars, indent + 4, local_vars=set(locals_set), fabric_names=fabric_names, bound_stitch=bound_stitch, adts=adts)
            for s in stmt.then_body
        ]
        out = f"{spacing}if ({cond_str}) {{\n" + "\n".join(then_lines) + f"\n{spacing}}}"
        if stmt.else_body:
            else_lines = [
                _ts_seam_stmt(s, member_vars, indent + 4, local_vars=set(locals_set), fabric_names=fabric_names, bound_stitch=bound_stitch, adts=adts)
                for s in stmt.else_body
            ]
            out += " else {\n" + "\n".join(else_lines) + f"\n{spacing}}}"
        return out
    if isinstance(stmt, SeamMatchStatement):
        subj_str = _ts_seam_expr(stmt.subject, member_vars, locals_set, fabric_names, adts)
        stitch_items = {it.name: it for it in bound_stitch.items} if bound_stitch is not None else {}
        lines = [f"{spacing}switch ({subj_str}.type) {{"]
        has_wildcard = False
        for arm in stmt.arms:
            if arm.pattern_kind == "wildcard":
                has_wildcard = True
                arm_locals = set(locals_set)
                arm_body = "\n".join(
                    _ts_seam_stmt(s, member_vars, indent + 4, local_vars=arm_locals, fabric_names=fabric_names, bound_stitch=bound_stitch, adts=adts)
                    for s in arm.body
                )
                lines.append(f"{spacing}  default: {{\n{arm_body}\n{spacing}    break;\n{spacing}  }}")
            else:
                vname = arm.name or ""
                arm_locals = set(locals_set)
                bind_lines: list[str] = []
                item_def = stitch_items.get(vname)
                if item_def is not None:
                    for bname, pdef in zip(arm.bindings, item_def.params):
                        arm_locals.add(bname)
                        bind_lines.append(f"{spacing}    const {bname} = {subj_str}.{pdef.name};")
                arm_body_lines = bind_lines + [
                    _ts_seam_stmt(s, member_vars, indent + 4, local_vars=arm_locals, fabric_names=fabric_names, bound_stitch=bound_stitch, adts=adts)
                    for s in arm.body
                ]
                arm_body = "\n".join(arm_body_lines)
                lines.append(f'{spacing}  case "{vname}": {{\n{arm_body}\n{spacing}    break;\n{spacing}  }}')
        if not has_wildcard:
            # TypeScript only narrows the whole event to never for a union.
            exhaustiveness = (
                f"{spacing}    const _exhaustive: never = {subj_str};\n"
                if len(stitch_items) != 1
                else ""
            )
            lines.append(
                f'{spacing}  default: {{\n{exhaustiveness}'
                f'{spacing}    throw new HttpError(400, "UNKNOWN_STITCH_EVENT");\n{spacing}  }}'
            )
        lines.append(f"{spacing}}}")
        return "\n".join(lines)
    if isinstance(stmt, SeamAssignStatement):
        val_str = _ts_seam_expr(stmt.value, member_vars, locals_set, fabric_names, adts)
        target_prefix = "this." if (stmt.target in member_vars and stmt.target not in locals_set) else ""
        return f"{spacing}{target_prefix}{stmt.target} {stmt.op} {val_str};"
    if isinstance(stmt, InvokeStatement):
        args_list = []
        for name, value in stmt.args.items():
            args_list.append(f"{name}: {_ts_seam_expr(value, member_vars, locals_set, fabric_names, adts)}")
        args_str = ", ".join(args_list)
        return f"{spacing}await {_router_name(stmt.contract)}Execute({{ {args_str} }});"
    raise ValueError(f"unsupported seam statement {type(stmt).__name__}")


def _emit_seam_decl(
    seam: SeamDecl,
    *,
    stitches: dict[str, StitchDecl] | None = None,
    fabric_names: set[str] | None = None,
    adts: dict | None = None,
) -> str:
    member_vars = {param.name for param in seam.params}
    constructor_params = []
    for param in seam.params:
        constructor_params.append(f"public {param.name}: {_ts_type(param.type_name)}")
    constructor_str = ", ".join(constructor_params)

    bound_stitch = stitches.get(seam.binds) if (stitches and seam.binds) else None
    run_locals: set[str] = set()
    body_lines = [
        _ts_seam_stmt(stmt, member_vars, local_vars=run_locals, fabric_names=fabric_names, bound_stitch=bound_stitch, adts=adts)
        for stmt in seam.body
    ]
    body_str = "\n".join(body_lines)

    binds_str = f" // binds {seam.binds}" if seam.binds else ""
    extra_methods = ""
    runner_cls = ""

    if seam.binds:
        stitch_type = seam.binds
        stitch_param = getattr(seam, "stitch_param", None) or "event"
        stitch_body = getattr(seam, "on_stitch_body", []) or []
        dispatch_locals = {stitch_param}
        dispatch_lines = [
            _ts_seam_stmt(
                stmt,
                member_vars,
                local_vars=dispatch_locals,
                fabric_names=fabric_names,
                bound_stitch=bound_stitch,
                adts=adts,
            )
            for stmt in stitch_body
        ]
        dispatch_body = "\n".join(dispatch_lines) if dispatch_lines else "    await this.run();"
        extra_methods = f'''
  public async dispatch({stitch_param}: {stitch_type}): Promise<void> {{
{dispatch_body}
  }}'''
        runner_cls = f'''
export class {seam.name}Runner {{
  private listeners: Array<(event: {stitch_type}) => void> = [];
  public readonly seam: {seam.name};

  constructor({constructor_str}) {{
    this.seam = new {seam.name}({", ".join(p.name for p in seam.params)});
  }}

  public subscribe(listener: (event: {stitch_type}) => void): () => void {{
    this.listeners.push(listener);
    return () => {{
      this.listeners = this.listeners.filter((fn) => fn !== listener);
    }};
  }}

  public async send(event: {stitch_type}): Promise<void> {{
    await this.seam.dispatch(event);
    for (const listener of this.listeners) listener(event);
  }}
}}
'''

    return f'''export class {seam.name} {{{binds_str}
  constructor({constructor_str}) {{}}

  public async run(): Promise<void> {{
{body_str}
  }}{extra_methods}
}}
{runner_cls}'''


def _emit_forge_joints_for_system(system: System) -> list[str]:
    joints = getattr(system, "forge_joints", [])
    if not joints:
        return []
    records = {rec.name: rec for rec in getattr(system, "records", [])}
    out: list[str] = [
        """type _ForgeWasmModule = {
  exports: Record<string, (...args: bigint[]) => bigint>;
  memory: WebAssembly.Memory;
};
function _loadForgeWasm(b64: string): _ForgeWasmModule {
  const bytes = Buffer.from(b64, "base64");
  const mod = new WebAssembly.Module(bytes);
  const inst = new WebAssembly.Instance(mod);
  return {
    exports: inst.exports as unknown as Record<string, (...args: bigint[]) => bigint>,
    memory: inst.exports.memory as WebAssembly.Memory,
  };
}
function _forgeI64(v: number): bigint {
  return BigInt(Math.trunc(v));
}
function _forgeToI64(v: number | boolean): bigint {
  return typeof v === "boolean" ? (v ? 1n : 0n) : _forgeI64(v);
}
function _forgeBool(v: bigint): boolean {
  return v !== 0n;
}
function _forgeNum(v: bigint): number {
  const n = Number(v);
  if (!Number.isSafeInteger(n)) {
    throw new HttpError(400, "ARITHMETIC_OVERFLOW");
  }
  return n;
}"""
    ]
    for joint in joints:
        z_mod = getattr(joint, "resolved_z_module", None)
        if z_mod is None:
            continue
        wasm_bytes = compile_forge_module(z_mod)
        b64 = base64.b64encode(wasm_bytes).decode("ascii")
        mod_var = f"_forge_{joint.name}_mod"
        out.append(f'const {mod_var} = _loadForgeWasm("{b64}");')
        for sig in joint.functions:
            params_ts = ", ".join(f"{p.name}: {_ts_type(p.type_name)}" for p in sig.params)
            ret_ts = _ts_type(sig.return_type)
            fn_name = f"_forge_{joint.name}_{sig.name}"
            has_composite_arg = any(
                p.type_name in records or _unwrap_list(p.type_name) is not None
                for p in sig.params
            )
            marshal_lines: list[str] = []
            if has_composite_arg:
                marshal_lines.append(f"  {mod_var}.exports.reset_heap();")
            wasm_args: list[str] = []
            for p in sig.params:
                if p.type_name in records:
                    rec = records[p.type_name]
                    ptr_var = f"_ptr_{p.name}"
                    view_var = f"_view_{p.name}"
                    n_fields = len(rec.fields)
                    marshal_lines.append(
                        f"  const {ptr_var} = {mod_var}.exports.alloc(BigInt({n_fields * 8}));"
                    )
                    marshal_lines.append(
                        f"  const {view_var} = new BigInt64Array({mod_var}.memory.buffer);"
                    )
                    marshal_lines.append(
                        f"  const _base_{p.name} = Number({ptr_var} >> 3n);"
                    )
                    for idx, fld in enumerate(rec.fields):
                        marshal_lines.append(
                            f"  {view_var}[_base_{p.name} + {idx}] = _forgeToI64({p.name}.{fld.name});"
                        )
                    wasm_args.append(ptr_var)
                else:
                    list_info = _unwrap_list(p.type_name)
                    if list_info is not None:
                        elem_t, _bound = list_info
                        ptr_var = f"_ptr_{p.name}"
                        len_var = f"_len_{p.name}"
                        view_var = f"_view_{p.name}"
                        marshal_lines.append(
                            f"  const {len_var} = BigInt({p.name}.length);"
                        )
                        if elem_t in records:
                            rec = records[elem_t]
                            stride = len(rec.fields)
                            marshal_lines.append(
                                f"  const {ptr_var} = {p.name}.length > 0 ? {mod_var}.exports.alloc(BigInt({p.name}.length * {stride} * 8)) : 0n;"
                            )
                            marshal_lines.append(
                                f"  const {view_var} = new BigInt64Array({mod_var}.memory.buffer);"
                            )
                            marshal_lines.append(
                                f"  for (let _i = 0; _i < {p.name}.length; _i++) {{"
                            )
                            marshal_lines.append(
                                f"    const _base = Number({ptr_var} >> 3n) + _i * {stride};"
                            )
                            for idx, fld in enumerate(rec.fields):
                                marshal_lines.append(
                                    f"    {view_var}[_base + {idx}] = _forgeToI64({p.name}[_i].{fld.name});"
                                )
                            marshal_lines.append("  }")
                        else:
                            marshal_lines.append(
                                f"  const {ptr_var} = {p.name}.length > 0 ? {mod_var}.exports.alloc(BigInt({p.name}.length * 8)) : 0n;"
                            )
                            marshal_lines.append(
                                f"  const {view_var} = new BigInt64Array({mod_var}.memory.buffer);"
                            )
                            marshal_lines.append(
                                f"  for (let _i = 0; _i < {p.name}.length; _i++) {{"
                            )
                            marshal_lines.append(
                                f"    {view_var}[Number({ptr_var} >> 3n) + _i] = _forgeToI64({p.name}[_i]);"
                            )
                            marshal_lines.append("  }")
                        wasm_args.extend([ptr_var, len_var])
                    else:
                        wasm_args.append(f"_forgeToI64({p.name})")

            args_bi = ", ".join(wasm_args)
            unmarshal_lines: list[str] = []
            if sig.return_type in records:
                rec = records[sig.return_type]
                unmarshal_lines.append(
                    f"  const _retView = new BigInt64Array({mod_var}.memory.buffer);"
                )
                unmarshal_lines.append("  const _retBase = Number(raw >> 3n);")
                field_inits = []
                for idx, fld in enumerate(rec.fields):
                    conv = (
                        f"_forgeBool(_retView[_retBase + {idx}])"
                        if fld.type_name == "Bool"
                        else f"_forgeNum(_retView[_retBase + {idx}])"
                    )
                    field_inits.append(f"{fld.name}: {conv}")
                unmarshal_lines.append(
                    f"  const result: {ret_ts} = {{ {', '.join(field_inits)} }};"
                )
            elif sig.return_type == "Bool":
                unmarshal_lines.append("  const result = _forgeBool(raw);")
            else:
                unmarshal_lines.append("  const result = _forgeNum(raw);")

            marshal_body = "\n".join(marshal_lines)
            if marshal_body:
                marshal_body += "\n"
            unmarshal_body = "\n".join(unmarshal_lines)

            if getattr(sig, "is_unbounded", False):
                env_names = {p.name: p.name for p in sig.params}
                env_names["result"] = "result"
                post_checks = []
                for ens in sig.ensures:
                    cond_ts = _ts_expr(ens, env_names, set())
                    post_checks.append(
                        f'  if (!({cond_ts})) throw new HttpError(500, "FORGE_POSTCONDITION_FAILED");'
                    )
                post_body = "\n".join(post_checks)
                if post_body:
                    post_body = "\n" + post_body
                out.append(
                    f"function {fn_name}({params_ts}): {ret_ts} {{\n"
                    f"{marshal_body}"
                    f"  let raw: bigint;\n"
                    f"  try {{\n"
                    f"    raw = {mod_var}.exports.{sig.name}({args_bi});\n"
                    f"  }} catch {{\n"
                    f'    throw new HttpError(500, "FORGE_FUEL_EXHAUSTED");\n'
                    f"  }}\n"
                    f"{unmarshal_body}{post_body}\n"
                    f"  return result;\n"
                    f"}}"
                )
            else:
                out.append(
                    f"function {fn_name}({params_ts}): {ret_ts} {{\n"
                    f"{marshal_body}"
                    f"  const raw = {mod_var}.exports.{sig.name}({args_bi});\n"
                    f"{unmarshal_body}\n"
                    f"  return result;\n"
                    f"}}"
                )
    return out


def _emit_fabrics_for_system(
    system: System, emitted_helpers: set[str] | None = None
) -> list[str]:
    decls = [fd for fd in getattr(system, "fabric_decls", []) if fd.lang != "forge"]
    if not decls:
        return []
    from skylang.fabrics import (
        FABRIC_POOL_HELPER,
        NATIVE_BRIDGE_HELPER,
        PYTHON_BRIDGE_HELPER,
        TYPESCRIPT_BRIDGE_HELPER,
        get_adapter,
    )

    records = {rec.name: rec for rec in getattr(system, "records", [])}
    refinements = {rf.name: rf for rf in getattr(system, "refinements", [])}
    helpers = emitted_helpers if emitted_helpers is not None else set()
    out: list[str] = []
    if "pool" not in helpers:
        out.append(FABRIC_POOL_HELPER.strip())
        helpers.add("pool")
    for fd in decls:
        adapter = get_adapter(fd.lang)
        if fd.lang == "python" and "python" not in helpers:
            out.append(PYTHON_BRIDGE_HELPER.strip())
            helpers.add("python")
        elif fd.lang in {"native", "cpp", "rust", "go"} and "native" not in helpers:
            out.append(NATIVE_BRIDGE_HELPER.strip())
            helpers.add("native")
        elif adapter is not None and adapter.lang == "typescript" and "typescript" not in helpers:
            out.append(TYPESCRIPT_BRIDGE_HELPER.strip())
            helpers.add("typescript")
        meta = getattr(fd, "resolved_meta", None)
        if adapter is not None and meta is not None:
            bridge = adapter.emit_ts_bridge(fd, meta, records, refinements)
            if bridge:
                out.append(
                    f"const _fabricOptions_{fd.name}: _FabricOptions = {{ "
                    f"name: {json.dumps(fd.name)}, maxPayloadBytes: {fd.max_payload_kb * 1024}, "
                    f"breakerFailures: {fd.breaker_failures}, breakerCooldownMs: {fd.breaker_cooldown_ms} }};"
                )
                out.append(bridge)
    return out


def _emit_adt_decl(adt: ADTDecl, refinements: dict | None = None) -> str:
    lines = [f"export type {adt.name} ="]
    for v in adt.variants:
        if v.fields:
            fstr = "; ".join(f"{f.name}: {_ts_type(f.type_name, refinements)}" for f in v.fields)
            lines.append(f'  | {{ tag: "{v.name}"; {fstr} }}')
        else:
            lines.append(f'  | {{ tag: "{v.name}" }}')
    lines.append(";")
    return "\n".join(lines)


def _emit_records_for_system(system: System) -> list[str]:
    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    out = [_emit_record_decl(rec, refinements) for rec in getattr(system, "records", [])]
    out.extend(_emit_principal_decl(p, refinements) for p in getattr(system, "principals", []))
    out.extend(_emit_adt_decl(a, refinements) for a in getattr(system, "adts", []))
    return out


def emit_typescript_router(
    system: System,
    contract_name: str = "Checkout",
    transitions: TransitionProgram | None = None,
) -> str:
    """Emit a standalone router module for one contract."""
    parts = (
        _emit_records_for_system(system)
        + _emit_forge_joints_for_system(system)
        + _emit_fabrics_for_system(system)
        + [_emit_router_body(system, contract_name, transitions)]
    )
    return TS_MODULE_PREAMBLE + "\n" + "\n".join(parts)


def emit_typescript_system(
    system: System, transitions: TransitionProgram | None = None
) -> str:
    """Emit one module holding every contract router in a system."""
    if not (
        system.contracts
        or getattr(system, "queries", [])
        or getattr(system, "workflows", [])
        or system.stitches
        or system.seams
        or getattr(system, "fabric_decls", [])
        or getattr(system, "records", [])
        or getattr(system, "principals", [])
    ):
        return ""
    return emit_typescript_program([system], transitions)


_WORKFLOW_FABRIC_HELPER = """
async function _withWorkflowLease<T>(runId: string, claimedBy: string | undefined, run: () => Promise<T>): Promise<T> {
  if (db.client?.config?.client !== 'pg') return run();
  const owner = randomUUID();
  const lease = () => db.raw("now() + interval '30 seconds'");
  const claimed = await db('lx_workflow_runs').where({ run_id: runId })
    .whereRaw('(locked_until IS NULL OR locked_until < now() OR locked_by = ?)', [claimedBy ?? owner])
    .update({ locked_by: owner, locked_until: lease() });
  if (!claimed) throw new HttpError(409, 'WORKFLOW_ALREADY_RUNNING');
  const ownedRun = () => db('lx_workflow_runs').where({ run_id: runId, locked_by: owner });
  const heartbeat = setInterval(() => {
    ownedRun().update({ locked_until: lease() }).catch(() => {});
  }, 10000);
  try {
    return await run();
  } finally {
    clearInterval(heartbeat);
    await ownedRun().update({ locked_by: null, locked_until: null });
  }
}

function _workflowStepResults(run: any): Record<string, unknown> {
  return typeof run.step_results === 'string' ? JSON.parse(run.step_results) : (run.step_results ?? {});
}

async function _retryWorkflowFabric<T>(retries: number, call: () => Promise<T>): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await call();
    } catch (err) {
      if (attempt >= retries || !(err instanceof HttpError) ||
          (err.code !== 'FABRIC_RUNTIME_ERROR' && err.code !== 'FABRIC_TIMEOUT')) throw err;
      await new Promise((resolve) => setTimeout(resolve, Math.min(5000, 200 * 2 ** attempt)));
    }
  }
}

async function _checkpointWorkflowCall<T>(
  runId: string, stepIndex: number, stepName: string, value: T, completedSteps: string[], outcomes: Record<string, string>
): Promise<T> {
  return db.transaction(async (trx: any) => {
    const run = await trx('lx_workflow_runs').where({ run_id: runId }).forUpdate().first();
    const results = _workflowStepResults(run);
    if (Object.hasOwn(results, stepName)) return results[stepName] as T;
    await trx('lx_workflow_steps').insert({
      run_id: runId, step_index: stepIndex, step_name: stepName, status: 'completed',
    });
    await trx('lx_workflow_runs').where({ run_id: runId }).update({
      step_results: JSON.stringify({ ...results, [stepName]: value === undefined ? null : value }),
      completed_steps: JSON.stringify([...completedSteps, stepName]),
      outcomes: JSON.stringify(outcomes),
      updated_at: trx.fn.now(),
    });
    return value === undefined ? (null as T) : value;
  });
}
"""


def _wf_has_call_steps(steps: list[Any]) -> bool:
    for st in steps:
        if isinstance(st, WorkflowCallStep):
            return True
        if isinstance(st, WorkflowIfStep) and (_wf_has_call_steps(st.then_steps) or _wf_has_call_steps(st.else_steps)):
            return True
    return False


def _emit_workflow_decl(wf: Any, refinements: dict | None = None, adts: dict | None = None) -> str:
    fn_name = f"run{wf.name}Workflow"
    input_iface = f"{wf.name}WorkflowInput"
    fields_str = "; ".join(f"{p.name}: {_ts_type(p.type_name, refinements)}" for p in wf.params)
    has_calls = _wf_has_call_steps(wf.steps)
    name_map = {p.name: f"input.{p.name}" for p in wf.params} if has_calls else {}
    extract = "" if has_calls else "\n".join(f"  const {p.name} = input.{p.name};" for p in wf.params)
    step_lines = ["  const runId = opts?.runId || randomUUID();"]
    if has_calls:
        name_map["Clock.now"] = "Date.now()"
        step_lines.extend([
            "  await db('lx_workflow_runs').insert({",
            f"    run_id: runId, workflow_name: {json.dumps(wf.name)}, input_json: JSON.stringify(input), status: 'running',",
            "  }).onConflict('run_id').ignore();",
            "  return _withWorkflowLease(runId, opts?.claimedBy, async () => {",
        ])
    lease_body = len(step_lines)
    step_lines.append("  const existingRun = await db('lx_workflow_runs').where({ run_id: runId }).first();")
    if has_calls:
        step_lines.append(
            f"  if (existingRun.workflow_name !== {json.dumps(wf.name)}) throw new HttpError(409, 'WORKFLOW_RUN_MISMATCH');"
        )
    step_lines.extend([
        "  if (existingRun && existingRun.status === 'completed') {",
        "    const cSteps = typeof existingRun.completed_steps === 'string' ? JSON.parse(existingRun.completed_steps) : (existingRun.completed_steps || []);",
        "    const cOuts = typeof existingRun.outcomes === 'string' ? JSON.parse(existingRun.outcomes) : (existingRun.outcomes || {});",
        "    return { ok: true, runId, status: 'completed', completedSteps: cSteps, outcomes: cOuts };",
        "  }",
    ])
    if has_calls:
        step_lines.extend([
            "  if (existingRun.status === 'failed' || existingRun.status === 'compensated') {",
            "    throw new HttpError(409, existingRun.error_code || 'WORKFLOW_FAILED');",
            "  }",
            "  input = typeof existingRun.input_json === 'string' ? JSON.parse(existingRun.input_json) : existingRun.input_json;",
            "  const stepResults = _workflowStepResults(existingRun);",
        ])
    else:
        step_lines.extend([
            "  if (!existingRun) {",
            "    await db('lx_workflow_runs').insert({",
            "      run_id: runId,",
            f"      workflow_name: {json.dumps(wf.name)},",
            "      input_json: JSON.stringify(input),",
            "      status: 'running',",
            "      completed_steps: JSON.stringify([]),",
            "      outcomes: JSON.stringify({}),",
            "    });",
            "  } else {",
            "    await db('lx_workflow_runs').where({ run_id: runId }).update({ status: 'running', error_code: null, updated_at: db.fn.now() });",
            "  }",
        ])
    step_lines.extend([
        "  const compensations: Array<{ stepIndex: number; fn: () => Promise<void> }> = [];",
        "  const completedSteps: string[] = [];",
        "  const outcomes: Record<string, string> = {};",
        "  try {",
    ])

    def render(expr: Any) -> str:
        return _ts_expr(expr, set(), set(), name_map, None, adts)

    step_counter = [0]

    def _emit_wf_steps(steps: list[Any], pad: str = "    ") -> None:
        for st in steps:
            if isinstance(st, WorkflowIfStep):
                step_lines.append(f"{pad}if ({render(st.condition)}) {{")
                _emit_wf_steps(st.then_steps, pad + "  ")
                if st.else_steps:
                    step_lines.append(f"{pad}}} else {{")
                    _emit_wf_steps(st.else_steps, pad + "  ")
                step_lines.append(f"{pad}}}")
                continue
            idx = step_counter[0]
            step_counter[0] += 1
            res_var = f"_stepRes_{idx}"
            ex_var = f"_existingStep_{idx}"
            out_var = f"_stepOutcome_{idx}"
            if isinstance(st, WorkflowCallStep):
                step_name = json.dumps(st.name)
                by_name = dict(st.args)
                sig = st.resolved_sig
                assert sig is not None
                args_js = ", ".join(render(by_name[p.name]) for p in sig.params)
                options = f"idempotencyKey: existingRun.run_id + ':' + {step_name}"
                if st.timeout_ms is not None:
                    options += f", timeoutMs: {st.timeout_ms}"
                fabric_fn = st.function.replace(".", "_")
                step_lines.extend([
                    f"{pad}const {ex_var} = Object.hasOwn(stepResults, {step_name});",
                    f"{pad}let {res_var} = stepResults[{step_name}] as {_ts_type(sig.return_type, refinements)};",
                    f"{pad}if (!{ex_var}) {{",
                    f"{pad}  const _callArgs = [{args_js}] as const;",
                    f"{pad}  const result = await _retryWorkflowFabric({st.retries}, () => _fabric_{fabric_fn}(..._callArgs, {{ {options} }}));",
                    f"{pad}  {res_var} = await _checkpointWorkflowCall(runId, {idx}, {step_name}, result, completedSteps, outcomes);",
                    f"{pad}}}",
                    f"{pad}completedSteps.push({step_name});",
                ])
                if st.result is not None:
                    name_map[st.result] = res_var
            else:
                args_js = ", ".join(f"{k}: {render(v)}" for k, v in st.args.items())
                step_lines.extend(
                    [
                        f"{pad}const {ex_var} = await db('lx_workflow_steps').where({{ run_id: runId, step_index: {idx} }}).first();",
                        f"{pad}let {out_var}: string | null = null;",
                        f"{pad}if ({ex_var} && {ex_var}.status === 'completed') {{",
                        f"{pad}  {out_var} = {ex_var}.outcome ? String({ex_var}.outcome) : null;",
                        f"{pad}  completedSteps.push({repr(st.name)});",
                        f"{pad}  if ({out_var}) outcomes[{repr(st.name)}] = {out_var};",
                        f"{pad}}} else {{",
                        f"{pad}  const {res_var} = await {_router_name(st.contract)}Execute({{ {args_js} }});",
                        f"{pad}  {out_var} = {res_var}?.body?.outcome ? String({res_var}.body.outcome) : null;",
                        f"{pad}  if ({ex_var}) {{",
                        f"{pad}    await db('lx_workflow_steps').where({{ run_id: runId, step_index: {idx} }}).update({{ status: 'completed', outcome: {out_var}, error_code: null, updated_at: db.fn.now() }});",
                        f"{pad}  }} else {{",
                        f"{pad}    await db('lx_workflow_steps').insert({{ run_id: runId, step_index: {idx}, step_name: {repr(st.name)}, status: 'completed', outcome: {out_var} }});",
                        f"{pad}  }}",
                        f"{pad}  completedSteps.push({repr(st.name)});",
                        f"{pad}  if ({out_var}) outcomes[{repr(st.name)}] = {out_var};",
                        f"{pad}  await db('lx_workflow_runs').where({{ run_id: runId }}).update({{ completed_steps: JSON.stringify(completedSteps), outcomes: JSON.stringify(outcomes), updated_at: db.fn.now() }});",
                        f"{pad}}}",
                    ]
                )
            if st.compensate_contract is not None:
                comp_js = ", ".join(
                    f"{k}: {render(v)}"
                    for k, v in st.compensate_args.items()
                )
                step_lines.append(
                    f"{pad}compensations.push({{ stepIndex: {idx}, fn: async () => {{ await {_router_name(st.compensate_contract)}Execute({{ {comp_js} }}); }} }});"
                )
            step_lines.append(
                f"{pad}if (!{ex_var} && opts?.crashAfterStep === {json.dumps(st.name)}) throw new HttpError(503, 'WORKFLOW_CRASH_SIMULATED');"
            )
            routes = list(getattr(st, "outcome_routes", []))
            if routes:
                r_idx = 1000 + idx
                rex_var = f"_existingRoute_{idx}"
                step_lines.extend(
                    [
                        f"{pad}const {rex_var} = await db('lx_workflow_steps').where({{ run_id: runId, step_index: {r_idx} }}).first();",
                        f"{pad}if ({rex_var} && {rex_var}.status === 'completed') {{",
                        f"{pad}  if ({out_var}) completedSteps.push({repr(st.name)} + ':' + {out_var});",
                        f"{pad}}} else {{",
                        f"{pad}  switch ({out_var}) {{",
                    ]
                )
                for rt in routes:
                    r_args_js = ", ".join(
                        f"{k}: {render(v)}" for k, v in rt.args.items()
                    )
                    step_lines.extend(
                        [
                            f"{pad}    case {json.dumps(rt.outcome)}: {{",
                            f"{pad}      await {_router_name(rt.contract)}Execute({{ {r_args_js} }});",
                            f"{pad}      if ({rex_var}) {{",
                            f"{pad}        await db('lx_workflow_steps').where({{ run_id: runId, step_index: {r_idx} }}).update({{ status: 'completed', outcome: {out_var}, error_code: null, updated_at: db.fn.now() }});",
                            f"{pad}      }} else {{",
                            f"{pad}        await db('lx_workflow_steps').insert({{ run_id: runId, step_index: {r_idx}, step_name: {repr(st.name + ':route')}, status: 'completed', outcome: {out_var} }});",
                            f"{pad}      }}",
                            f"{pad}      completedSteps.push({repr(st.name + ':' + rt.outcome)});",
                            f"{pad}      await db('lx_workflow_runs').where({{ run_id: runId }}).update({{ completed_steps: JSON.stringify(completedSteps), outcomes: JSON.stringify(outcomes), updated_at: db.fn.now() }});",
                            f"{pad}      break;",
                            f"{pad}    }}",
                        ]
                    )
                step_lines.extend(
                    [
                        f'{pad}    default: throw new HttpError(500, "UNHANDLED_OUTCOME");',
                        f"{pad}  }}",
                        f"{pad}}}",
                    ]
                )

    _emit_wf_steps(wf.steps)
    failed_status = "failed" if has_calls else "compensated"
    step_lines.extend(
        [
            "    await db('lx_workflow_runs').where({ run_id: runId }).update({ status: 'completed', completed_steps: JSON.stringify(completedSteps), outcomes: JSON.stringify(outcomes), updated_at: db.fn.now() });",
            "    return { ok: true, runId, status: 'completed', completedSteps, outcomes };",
            "  } catch (err: any) {",
            "    if (err instanceof HttpError && err.code === 'WORKFLOW_CRASH_SIMULATED') {",
            "      throw err;",
            "    }",
            "    await db('lx_workflow_runs').where({ run_id: runId }).update({ status: 'compensating', updated_at: db.fn.now() });",
            "    for (let i = compensations.length - 1; i >= 0; i--) {",
            "      await compensations[i].fn();",
            "      await db('lx_workflow_steps').where({ run_id: runId, step_index: compensations[i].stepIndex }).update({ status: 'compensated', updated_at: db.fn.now() });",
            "    }",
            "    const errCode = String(err?.code || err?.message || 'WORKFLOW_FAILED');",
            f"    await db('lx_workflow_runs').where({{ run_id: runId }}).update({{ status: '{failed_status}', error_code: errCode, updated_at: db.fn.now() }});",
            "    throw err;",
            "  }",
        ]
    )
    if has_calls:
        step_lines[lease_body:] = ["  " + line for line in step_lines[lease_body:]]
        step_lines.append("  });")
    body = "\n".join(step_lines)
    claim_option = "; claimedBy?: string" if has_calls else ""
    return (
        f"export interface {input_iface} {{ {fields_str}; }}\n"
        f"export async function {fn_name}(input: {input_iface}, opts?: {{ runId?: string; crashAfterStep?: string{claim_option} }}): Promise<{{ ok: boolean; runId: string; status: string; completedSteps: string[]; outcomes: Record<string, string> }}> {{\n"
        f"{extract}\n{body}\n}}\n"
    )


def _emit_workflow_resume_helper(workflows: list[Any]) -> str:
    if not workflows:
        return ""
    cases = "\n".join(
        f"      case {json.dumps(wf.name)}: await run{wf.name}Workflow(parsedInput, {{ runId: row.run_id"
        + (", claimedBy: workerId" if _wf_has_call_steps(wf.steps) else "")
        + " }); completed++; break;"
        for wf in workflows
    )
    return f"""
export async function resumePendingWorkflows(
  limit = 50,
  opts: {{ workerId?: string; leaseMs?: number }} = {{}}
): Promise<{{ resumed: number; completed: number; compensated: number }}> {{
  const workerId = opts.workerId || process.env.WORKER_ID || `w-${{process.pid}}`;
  const leaseMs = Math.max(1000, Number(opts.leaseMs ?? 30000));
  let claimed: Array<Record<string, any>> = [];
  const isPg = Boolean((db as any)?.client?.config?.client) && typeof (db as any).raw === "function";
  if (isPg) {{
    claimed = await db.transaction(async (trx: any) => {{
      const sel = await trx.raw(
        `SELECT * FROM lx_workflow_runs
         WHERE status = 'running' AND (locked_until IS NULL OR locked_until < now())
         ORDER BY created_at ASC
         LIMIT ?
         FOR UPDATE SKIP LOCKED`,
        [limit]
      );
      const rows = sel?.rows ?? [];
      if (!rows.length) return [];
      const ids = rows.map((r: any) => r.run_id);
      await trx("lx_workflow_runs")
        .whereIn("run_id", ids)
        .update({{
          locked_by: workerId,
          locked_until: trx.raw("now() + (? * interval '1 millisecond')", [leaseMs]),
          updated_at: trx.fn.now(),
        }});
      return rows;
    }});
  }} else {{
    const nowMs = Date.now();
    const candidates = await db("lx_workflow_runs").where({{ status: "running" }}).orderBy("created_at", "asc").limit(limit);
    for (const row of candidates) {{
      if (row.locked_until && Number(row.locked_until) > nowMs) continue;
      await db("lx_workflow_runs").where({{ run_id: row.run_id }}).update({{ locked_by: workerId, locked_until: nowMs + leaseMs }});
      claimed.push(row);
    }}
  }}
  let resumed = 0;
  let completed = 0;
  let compensated = 0;
  for (const row of claimed) {{
    resumed++;
    const parsedInput = typeof row.input_json === "string" ? JSON.parse(row.input_json) : row.input_json;
    try {{
      switch (row.workflow_name) {{
{cases}
      }}
    }} catch (err) {{
      if (!(err instanceof HttpError && err.code === "WORKFLOW_ALREADY_RUNNING")) compensated++;
    }} finally {{
      try {{
        await db("lx_workflow_runs").where({{ run_id: row.run_id, locked_by: workerId }}).update({{ locked_by: null, locked_until: null }});
      }} catch {{}}
    }}
  }}
  return {{ resumed, completed, compensated }};
}}
"""


def emit_typescript_program(
    systems: list[System], transitions: TransitionProgram | None = None
) -> str:
    """Emit one module for many systems so shared helpers are declared once."""
    bodies = []
    if any(_wf_has_call_steps(wf.steps) for system in systems for wf in system.workflows):
        bodies.append(_WORKFLOW_FABRIC_HELPER)
    seen_routers: dict[str, str] = {}
    emitted_fabric_helpers: set[str] = set()
    for system in systems:
        bodies.extend(_emit_records_for_system(system))
        bodies.extend(_emit_forge_joints_for_system(system))
        bodies.extend(_emit_fabrics_for_system(system, emitted_fabric_helpers))
        stitch_map = {st.name: st for st in system.stitches}
        sys_fabric_names = {fd.name for fd in getattr(system, "fabric_decls", []) if fd.lang != "forge"}
        for stitch in system.stitches:
            bodies.append(_emit_stitch_decl(stitch))
        sys_adts = {a.name: a for a in getattr(system, "adts", [])}
        for seam in system.seams:
            bodies.append(_emit_seam_decl(seam, stitches=stitch_map, fabric_names=sys_fabric_names, adts=sys_adts))
        for contract in system.contracts:
            router = _router_name(contract.name)
            if router in seen_routers:
                raise ValueError(
                    f"contract {system.name}.{contract.name} collides with "
                    f"{seen_routers[router]} on router export {router}"
                )
            seen_routers[router] = f"{system.name}.{contract.name}"
            bodies.append(_emit_router_body(system, contract.name, transitions))
        for query in getattr(system, "queries", []):
            router = _router_name(query.name)
            if router in seen_routers:
                raise ValueError(
                    f"query {system.name}.{query.name} collides with "
                    f"{seen_routers[router]} on router export {router}"
                )
            seen_routers[router] = f"{system.name}.{query.name}"
            bodies.append(_emit_router_body(system, query.name, transitions, is_query=True))
        sys_refs = {r.name: r for r in getattr(system, "refinements", [])}
        sys_wfs = list(getattr(system, "workflows", []))
        for wf in sys_wfs:
            bodies.append(_emit_workflow_decl(wf, sys_refs, sys_adts))
        if sys_wfs:
            bodies.append(_emit_workflow_resume_helper(sys_wfs))
    if not bodies:
        return ""
    if any("$decodePageCursor(input.cursor" in body for body in bodies):
        bodies.insert(0, _PAGE_HELPERS)
    if any("$aggregateNumber(" in body for body in bodies):
        bodies.insert(0, '''
function $aggregateNumber(value: string | number, low: number, high: number): number {
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < low || number > high) {
    throw new HttpError(400, "AGGREGATE_OVERFLOW");
  }
  return number;
}
''')
    if any("$policyEqual(" in body for body in bodies):
        bodies.insert(0, '''import { isDeepStrictEqual } from "node:util";
const $policyEqual = (left: unknown, right: unknown): boolean => left === right || isDeepStrictEqual(left, right);
''')
    return TS_MODULE_PREAMBLE + "\n" + "\n".join(bodies)


def emit_outbox_dispatcher(system: System, transitions: TransitionProgram) -> str:
    streams = sorted(
        {
            access.resource
            for transition in transitions.transitions
            if transition.system == system.name
            for access in transition.emits
        }
    )
    if not streams:
        return ""
    return '''import { db, eventQueue } from "./infrastructure";

// Delivery is at-least-once: a crash after send and before mark can redeliver.
// Every consumer must persistently deduplicate by the stable message eventId.
export async function dispatchOutboxBatch(limit = 100): Promise<number> {
  const rows = await db.transaction(async (trx) => {
    const selected = await trx("lx_outbox")
      .whereNull("dispatched_at")
      .andWhere(builder => builder.whereNull("dispatching_at")
        .orWhere("dispatching_at", "<", trx.raw("now() - interval '5 minutes'")))
      .orderBy("created_at")
      .forUpdate()
      .skipLocked()
      .limit(limit);
    if (selected.length) {
      await trx("lx_outbox").whereIn("event_id", selected.map(row => row.event_id))
        .update({
          dispatching_at: trx.fn.now(),
          attempts: trx.raw("attempts + 1")
        });
    }
    return selected;
  });

  for (const row of rows) {
    await eventQueue.send({ ...row.payload, eventId: row.event_id });
    await db("lx_outbox").where({ event_id: row.event_id }).whereNull("dispatched_at")
      .update({ dispatched_at: db.fn.now(), dispatching_at: null });
  }
  return rows.length;
}
'''


def emit_terraform(system: System) -> str:
    lines = []
    for store in system.stores:
        lines.append(
            f'''resource "aws_db_instance" "{store.name.lower()}" {{
  allocated_storage    = 20
  engine               = "postgres"
  engine_version       = "15"
  instance_class       = "db.t4g.micro"
  db_name              = "{store.name}"
  skip_final_snapshot  = true
}}
'''
        )
    for stream in system.streams:
        lines.append(
            f'''resource "aws_sqs_queue" "{stream.name.lower()}" {{
  name                      = "{stream.name}"
  message_retention_seconds = 86400
}}
'''
        )
    return "\n".join(lines)
