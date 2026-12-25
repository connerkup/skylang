"""Shared Z3 encoding for proofs and logical-world analysis."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import z3

from skylang.loom.ast.nodes import (
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ConstructorPattern,
    ConstructStatement,
    EmitStatement,
    EnsureStatement,
    Expression,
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
    Program,
    QuantifierExpr,
    WhileStatement,
    RecordDecl,
    ReturnStatement,
    SetStatement,
    SourceSpan,
    Statement,
    System,
    UnaryExpr,
    VarPattern,
    WhereStatement,
    WildcardPattern,
)
from skylang.loom.ir.transition import (
    Transition,
    _unwrap_list,
    _unwrap_map,
    _unwrap_optional,
    expression_to_source,
)
from skylang.loom.semantics.numeric import (
    NumericDomainError,
    bounds,
    to_minor_units,
)


class SymbolicUnsupported(ValueError):
    """Construct has no executable symbolic semantics yet."""


@dataclass
class SideCondition:
    """A safety obligation raised by an expression rather than an invariant.

    Overflow and division side conditions are what make a discharged proof
    transfer to the emission targets, so they are collected during encoding and
    discharged against the premises available at that point in the contract.
    """

    kind: str
    formula: z3.BoolRef
    detail: str
    entity: str = "arithmetic"


@dataclass(frozen=True)
class Z3Optional:
    """Pair of Z3 boolean presence flag and typed payload expression."""

    is_some: z3.BoolRef
    value: z3.ExprRef
    inner_type: str


@dataclass(frozen=True)
class Z3List:
    """Statically bounded array encoded as symbolic length + element slots."""

    elem_type: str
    bound: int
    length: z3.ArithRef
    elements: List[Any]


@dataclass(frozen=True)
class Z3Map:
    """Statically bounded associative map encoded as symbolic size."""

    key_type: str
    val_type: str
    bound: int
    size: z3.ArithRef


@dataclass(frozen=True)
class Z3ADT:
    """Tagged algebraic data type encoded as string tag + per-variant payload maps."""

    adt_name: str
    tag: z3.SeqRef
    variants: Dict[str, Dict[str, Any]]


def symbol_for(name: str, type_name: str, refinements: Optional[Dict[str, Any]] = None):
    if refinements and type_name in refinements:
        type_name = refinements[type_name].base_type
    if type_name == "Int":
        return z3.Int(name)
    if type_name == "Quantity":
        # Exact dimensionless count (safe-integer domain), never a float.
        return z3.Int(name)
    if type_name == "Currency":
        # Money is an exact count of minor units, never a rational or a float.
        return z3.Int(name)
    if type_name == "Timestamp":
        return z3.Int(name)
    if type_name == "Bool":
        return z3.Bool(name)
    if type_name in {"UUID", "String", "Text", "Email", "Enum"} or (
        type_name.startswith("Ref<") and type_name.endswith(">")
    ):
        return z3.String(name)
    raise SymbolicUnsupported(f"unsupported symbolic type {type_name!r}")


def canonical_default(type_name: str) -> z3.ExprRef:
    if type_name == "Bool":
        return z3.BoolVal(False)
    if type_name in {"Int", "Quantity", "Currency", "Timestamp"}:
        return z3.IntVal(0)
    return z3.StringVal("")


def range_premises(symbol: Any, type_name: str, refinements: Optional[Dict[str, Any]] = None) -> List[z3.BoolRef]:
    """Constrain a free numeric variable to what its column can actually hold.

    These are premises rather than obligations: a value already resident in the
    store is bounded by the column type, and the emitted DDL enforces it.
    """
    if isinstance(symbol, Z3Optional):
        if symbol.inner_type == "None":
            return []
        inner = range_premises(symbol.value, symbol.inner_type, refinements=refinements)
        return [z3.Implies(symbol.is_some, z3.And(*inner))] if inner else []
    if isinstance(symbol, (Z3List, Z3Map, Z3ADT)):
        return []
    if refinements and type_name in refinements:
        ref = refinements[type_name]
        base_prems = range_premises(symbol, ref.base_type)
        if ref.predicate is not None:
            pred_z3 = z3_expr(ref.predicate, {"self": symbol}, {}, set(), {})
            base_prems.append(pred_z3)
        return base_prems
    bound = bounds(type_name)
    if bound is None:
        return []
    low, high = bound
    return [symbol >= low, symbol <= high]


def symbolic_alloc(
    name: str,
    type_name: str,
    records: Optional[Dict[str, RecordDecl]] = None,
    principals: Optional[Dict[str, Any]] = None,
    entities: Optional[Dict[str, Any]] = None,
    refinements: Optional[Dict[str, Any]] = None,
    adts: Optional[Dict[str, Any]] = None,
    type_args: Optional[Sequence[str]] = None,
) -> Tuple[Any, List[z3.ExprRef], List[z3.BoolRef]]:
    """Allocate Z3 variable(s), free-variable list, and range premises for a type."""
    map_info = _unwrap_map(type_name)
    if map_info is not None:
        kt, vt, bound = map_info
        sz = z3.Int(f"{name}$size")
        return Z3Map(key_type=kt, val_type=vt, bound=bound, size=sz), [sz], [sz >= 0, sz <= bound]
    if adts and type_name in adts:
        adt = adts[type_name]
        tag_sym = z3.String(f"{name}$tag")
        free_a: List[z3.ExprRef] = [tag_sym]
        prems_a: List[z3.BoolRef] = [z3.Or([tag_sym == z3.StringVal(v.name) for v in adt.variants])]
        vmap: Dict[str, Dict[str, Any]] = {}
        for v in adt.variants:
            fmap: Dict[str, Any] = {}
            for fld in v.fields:
                fsym, ffree, fprems = symbolic_alloc(
                    f"{name}_{v.name}${fld.name}", fld.type_name, records, principals, entities, refinements, adts, type_args=fld.type_args
                )
                fmap[fld.name] = fsym
                free_a.extend(ffree)
                prems_a.extend([z3.Implies(tag_sym == z3.StringVal(v.name), p) for p in fprems])
            vmap[v.name] = fmap
        return Z3ADT(adt_name=adt.name, tag=tag_sym, variants=vmap), free_a, prems_a
    opt_inner = _unwrap_optional(type_name)
    if opt_inner is not None:
        is_some = z3.Bool(f"{name}$is_some")
        val = symbol_for(f"{name}$val", opt_inner, refinements=refinements)
        opt = Z3Optional(is_some=is_some, value=val, inner_type=opt_inner)
        prems = range_premises(opt, type_name, refinements=refinements)
        if opt_inner == "Enum" and type_args:
            prems.append(z3.Implies(is_some, z3.Or([val == z3.StringVal(v) for v in type_args])))
        return opt, [is_some, val], prems
    list_info = _unwrap_list(type_name)
    if list_info is not None:
        elem_type, bound = list_info
        len_sym = z3.Int(f"{name}$len")
        free: List[z3.ExprRef] = [len_sym]
        prems: List[z3.BoolRef] = [len_sym >= 0, len_sym <= bound]
        elems: List[Any] = []
        for idx in range(bound):
            if records and elem_type in records:
                rec_map: Dict[str, Any] = {}
                for fld in records[elem_type].fields:
                    f_sym, f_free, f_prems = symbolic_alloc(
                        f"{name}_{idx}${fld.name}", fld.type_name, records, principals, entities, refinements, adts, type_args=fld.type_args
                    )
                    rec_map[fld.name] = f_sym
                    free.extend(f_free)
                    prems.extend(f_prems)
                elems.append(rec_map)
            elif entities and elem_type in entities:
                ent_map: Dict[str, Any] = {}
                for fld in entities[elem_type].fields:
                    f_sym, f_free, f_prems = symbolic_alloc(
                        f"{name}_{idx}${fld.name}", fld.type_name, records, principals, entities, refinements, adts, type_args=fld.type_args
                    )
                    ent_map[fld.name] = f_sym
                    free.extend(f_free)
                    prems.extend(f_prems)
                elems.append(ent_map)
            else:
                e_sym, e_free, e_prems = symbolic_alloc(
                    f"{name}_{idx}", elem_type, records, principals, entities, refinements
                )
                elems.append(e_sym)
                free.extend(e_free)
                prems.extend(e_prems)
        return (
            Z3List(elem_type=elem_type, bound=bound, length=len_sym, elements=elems),
            free,
            prems,
        )
    if principals and type_name in principals:
        p_map: Dict[str, Any] = {}
        free = []
        prems = []
        for fld in principals[type_name].fields:
            f_sym, f_free, f_prems = symbolic_alloc(
                f"{name}${fld.name}", fld.type_name, records, principals, entities, refinements, adts, type_args=fld.type_args
            )
            p_map[fld.name] = f_sym
            free.extend(f_free)
            prems.extend(f_prems)
        return p_map, free, prems
    if records and type_name in records:
        rec_map = {}
        free = []
        prems = []
        for fld in records[type_name].fields:
            f_sym, f_free, f_prems = symbolic_alloc(
                f"{name}${fld.name}", fld.type_name, records, principals, entities, refinements, adts, type_args=fld.type_args
            )
            rec_map[fld.name] = f_sym
            free.extend(f_free)
            prems.extend(f_prems)
        return rec_map, free, prems
    sym = symbol_for(name, type_name, refinements=refinements)
    prems = range_premises(sym, type_name, refinements=refinements)
    if type_name == "Enum" and type_args:
        prems.append(z3.Or([sym == z3.StringVal(v) for v in type_args]))
    return sym, [sym], prems


def coerce_optional(value: Any, inner_type: str) -> Z3Optional:
    if isinstance(value, Z3Optional):
        if value.inner_type == inner_type:
            return value
        if value.inner_type == "None":
            return Z3Optional(
                is_some=z3.BoolVal(False),
                value=canonical_default(inner_type),
                inner_type=inner_type,
            )
        if {value.inner_type, inner_type} <= {"Int", "Quantity", "Timestamp"}:
            return Z3Optional(
                is_some=value.is_some, value=value.value, inner_type=inner_type
            )
    raise SymbolicUnsupported(f"expected Optional<{inner_type}>, got {type(value).__name__}")


def _sym_equal(a: Any, b: Any) -> z3.BoolRef:
    """Structural Z3 equality across scalars, Optional, List, ADT, and record/entity dicts."""
    if isinstance(a, Z3Optional) and isinstance(b, Z3Optional):
        if a.inner_type == "None" and b.inner_type == "None":
            return z3.BoolVal(True)
        if a.inner_type == "None":
            return z3.Not(b.is_some)
        if b.inner_type == "None":
            return z3.Not(a.is_some)
        return z3.And(
            a.is_some == b.is_some,
            z3.Implies(a.is_some, _sym_equal(a.value, b.value)),
        )
    if isinstance(a, Z3List) and isinstance(b, Z3List):
        n = min(len(a.elements), len(b.elements))
        clauses: List[z3.BoolRef] = [a.length == b.length]
        for idx in range(n):
            clauses.append(z3.Implies(idx < a.length, _sym_equal(a.elements[idx], b.elements[idx])))
        return z3.And(*clauses)
    if isinstance(a, Z3ADT) and isinstance(b, Z3ADT):
        clauses = [a.tag == b.tag]
        for vn in a.variants:
            if vn in b.variants:
                v_eqs = [_sym_equal(a.variants[vn][fn], b.variants[vn][fn]) for fn in a.variants[vn] if fn in b.variants[vn]]
                if v_eqs:
                    clauses.append(z3.Implies(a.tag == z3.StringVal(vn), z3.And(*v_eqs)))
        return z3.And(*clauses)
    if isinstance(a, dict) and isinstance(b, dict):
        keys = [k for k in a if k in b]
        return z3.And(*[_sym_equal(a[k], b[k]) for k in keys]) if keys else z3.BoolVal(True)
    return a == b


def ite_sym(cond: z3.BoolRef, a: Any, b: Any) -> Any:
    if isinstance(a, Z3ADT) and isinstance(b, Z3ADT):
        return Z3ADT(
            adt_name=a.adt_name,
            tag=z3.If(cond, a.tag, b.tag),
            variants={
                vn: {
                    fn: ite_sym(cond, a.variants[vn][fn], b.variants[vn][fn])
                    for fn in a.variants[vn]
                }
                for vn in a.variants
            },
        )
    if isinstance(a, Z3Optional) and isinstance(b, Z3Optional):
        inner = a.inner_type if a.inner_type != "None" else b.inner_type
        if inner == "None":
            return a
        a_c = coerce_optional(a, inner)
        b_c = coerce_optional(b, inner)
        return Z3Optional(
            is_some=z3.If(cond, a_c.is_some, b_c.is_some),
            value=z3.If(cond, a_c.value, b_c.value),
            inner_type=inner,
        )
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: ite_sym(cond, a[k], b[k]) for k in a if k in b}
    return z3.If(cond, a, b)


def z3_expr(
    expr: Expression,
    names: Dict[str, Any],
    fields: Dict[str, Dict[str, Any]],
    enum_values: set[str],
    fresh: Dict[str, z3.ExprRef],
    type_of: Optional[Callable[[Expression], str]] = None,
    side: Optional[List[SideCondition]] = None,
    forge_sigs: Optional[Dict[str, Any]] = None,
    assumptions: Optional[List[z3.BoolRef]] = None,
    deterministic_forge: bool = False,
    records: Optional[Dict[str, RecordDecl]] = None,
    adts: Optional[Dict[str, Any]] = None,
    pre_names: Optional[Dict[str, Any]] = None,
    pre_fields: Optional[Dict[str, Dict[str, Any]]] = None,
):
    if isinstance(expr, NameExpr):
        if expr.name in names:
            return names[expr.name]
        if expr.name in fields:
            return fields[expr.name]
        if expr.name in enum_values:
            return z3.StringVal(expr.name)
        raise SymbolicUnsupported(f"unknown symbolic name {expr.name!r}")
    if isinstance(expr, LiteralExpr):
        # bool is a subclass of int in Python — check bool and None before int.
        if isinstance(expr.value, bool):
            return z3.BoolVal(expr.value)
        if expr.value is None:
            return Z3Optional(
                is_some=z3.BoolVal(False),
                value=z3.IntVal(0),
                inner_type="None",
            )
        if isinstance(expr.value, str):
            return z3.StringVal(expr.value)
        if isinstance(expr.value, Decimal):
            try:
                return z3.IntVal(to_minor_units(expr.value))
            except NumericDomainError as exc:
                raise SymbolicUnsupported(str(exc)) from exc
        return z3.IntVal(expr.value)
    if isinstance(expr, UnaryExpr):
        operand = z3_expr(
            expr.operand, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        if expr.op == "!":
            return z3.Not(operand)
        if expr.op == "-":
            value = -operand
            if side is not None and type_of is not None:
                try:
                    result_type = type_of(expr)
                except Exception as exc:  # noqa: BLE001
                    raise SymbolicUnsupported(
                        f"cannot type {expression_to_source(expr)} for its overflow obligation: {exc}"
                    ) from exc
                bound = bounds(result_type)
                if bound is not None:
                    low, high = bound
                    side.append(
                        SideCondition(
                            kind="overflow",
                            formula=z3.And(value >= low, value <= high),
                            detail=f"{expression_to_source(expr)} stays inside {result_type}",
                        )
                    )
            return value
        raise SymbolicUnsupported(f"unsupported proof unary operator {expr.op!r}")
    if isinstance(expr, FieldExpr):
        if isinstance(expr.target, NameExpr) and expr.target.name in fields:
            try:
                return fields[expr.target.name][expr.field]
            except KeyError as exc:
                raise SymbolicUnsupported(
                    f"unknown symbolic field {expr.target.name}.{expr.field}"
                ) from exc
        target_val = z3_expr(
            expr.target, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        if isinstance(target_val, Z3Optional):
            if expr.field == "isSome":
                return target_val.is_some
            if expr.field == "isNone":
                return z3.Not(target_val.is_some)
            if expr.field == "unwrap":
                if side is not None:
                    side.append(
                        SideCondition(
                            kind="optional_unwrap",
                            formula=target_val.is_some,
                            detail=(
                                f"{expression_to_source(expr.target)} is present "
                                "before .unwrap"
                            ),
                        )
                    )
                return target_val.value
            raise SymbolicUnsupported(f"unknown Optional field {expr.field!r}")
        if isinstance(target_val, Z3List):
            if expr.field == "length":
                return target_val.length
            raise SymbolicUnsupported(f"unknown List field {expr.field!r}")
        if isinstance(target_val, dict):
            try:
                return target_val[expr.field]
            except KeyError as exc:
                raise SymbolicUnsupported(
                    f"unknown record field {expr.field!r}"
                ) from exc
        raise SymbolicUnsupported(f"unsupported field access .{expr.field}")
    if isinstance(expr, CallExpr):
        if expr.function == "old" and len(expr.args) == 1:
            if pre_names is None and pre_fields is None:
                raise SymbolicUnsupported("old(...) requires a two-state verification context")
            return z3_expr(
                expr.args[0],
                pre_names if pre_names is not None else names,
                pre_fields if pre_fields is not None else fields,
                enum_values,
                fresh,
                type_of,
                side,
                forge_sigs,
                assumptions,
                deterministic_forge,
                records,
                adts,
                pre_names=None,
                pre_fields=None,
            )
        if expr.function == "UUID.generate" and not expr.args:
            idx = int(fresh.get("_uuid_gen_count", 0))  # type: ignore[arg-type]
            fresh["_uuid_gen_count"] = idx + 1  # type: ignore[assignment]
            key = "UUID.generate" if idx == 0 else f"UUID.generate#{idx}"
            name = "generated_uuid" if idx == 0 else f"generated_uuid_{idx}"
            return fresh.setdefault(key, z3.String(name))
        if expr.function == "Clock.now" and not expr.args:
            return fresh.setdefault("Clock.now", z3.Int("tx_now"))
        if expr.function == "str.len" and len(expr.args) == 1:
            s_val = z3_expr(expr.args[0], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
            return z3.Length(s_val)
        if expr.function == "str.contains" and len(expr.args) == 2:
            s_val = z3_expr(expr.args[0], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
            sub_val = z3_expr(expr.args[1], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
            return z3.Contains(s_val, sub_val)
        if expr.function == "contains" and len(expr.args) == 2:
            idx = int(fresh.get("_pred_count", 0))  # type: ignore[arg-type]
            fresh["_pred_count"] = idx + 1  # type: ignore[assignment]
            return z3.Bool(f"__contains_{idx}")
        if expr.function == "starts_with" and len(expr.args) == 2:
            idx = int(fresh.get("_pred_count", 0))  # type: ignore[arg-type]
            fresh["_pred_count"] = idx + 1  # type: ignore[assignment]
            return z3.Bool(f"__starts_with_{idx}")
        if expr.function == "in_list" and len(expr.args) == 2:
            idx = int(fresh.get("_pred_count", 0))  # type: ignore[arg-type]
            fresh["_pred_count"] = idx + 1  # type: ignore[assignment]
            return z3.Bool(f"__in_list_{idx}")
        if expr.function in {"Duration.seconds", "Duration.minutes", "Duration.hours", "Duration.days"} and len(expr.args) == 1:
            n_val = z3_expr(expr.args[0], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
            mult = {"Duration.seconds": 1000, "Duration.minutes": 60000, "Duration.hours": 3600000, "Duration.days": 86400000}[expr.function]
            return n_val * mult
        if expr.function == "abs" and len(expr.args) == 1:
            v = z3_expr(expr.args[0], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
            res_abs = z3.If(v >= 0, v, -v)
            if side is not None and type_of is not None:
                try:
                    result_type = type_of(expr)
                except Exception as exc:  # noqa: BLE001
                    raise SymbolicUnsupported(
                        f"cannot type {expression_to_source(expr)} for its overflow obligation: {exc}"
                    ) from exc
                bound = bounds(result_type)
                if bound is not None:
                    low, high = bound
                    side.append(
                        SideCondition(
                            kind="overflow",
                            formula=z3.And(res_abs >= low, res_abs <= high),
                            detail=f"{expression_to_source(expr)} stays inside {result_type}",
                        )
                    )
            return res_abs
        if expr.function in {"min", "max"} and len(expr.args) == 2:
            a = z3_expr(expr.args[0], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
            b = z3_expr(expr.args[1], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
            return z3.If(a <= b, a, b) if expr.function == "min" else z3.If(a >= b, a, b)
        if expr.function == "distinct":
            if len(expr.args) < 2:
                raise SymbolicUnsupported("distinct() requires at least 2 arguments")
            arg_vals = [
                z3_expr(a, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
                for a in expr.args
            ]
            neqs = [
                z3.Not(_sym_equal(arg_vals[i], arg_vals[j]))
                for i in range(len(arg_vals))
                for j in range(i + 1, len(arg_vals))
            ]
            return neqs[0] if len(neqs) == 1 else z3.And(*neqs)
        if adts:
            for adt in adts.values():
                for v in adt.variants:
                    if v.name == expr.function and len(expr.args) == len(v.fields):
                        arg_vals = [
                            z3_expr(a, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
                            for a in expr.args
                        ]
                        vmap = {
                            ov.name: (
                                {fld.name: val for fld, val in zip(v.fields, arg_vals)}
                                if ov.name == v.name
                                else {fld.name: canonical_default(fld.type_name) for fld in ov.fields}
                            )
                            for ov in adt.variants
                        }
                        return Z3ADT(adt_name=adt.name, tag=z3.StringVal(v.name), variants=vmap)
        if expr.function == "some" and len(expr.args) == 1:
            inner_val = z3_expr(
                expr.args[0], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
            )
            if type_of is not None:
                inner_t = type_of(expr.args[0])
            elif isinstance(expr.args[0], CallExpr) and expr.args[0].function == "Clock.now":
                inner_t = "Timestamp"
            else:
                inner_t = "Int"
            return Z3Optional(
                is_some=z3.BoolVal(True), value=inner_val, inner_type=inner_t
            )
        if expr.function == "unwrapOr" and len(expr.args) == 2:
            opt = z3_expr(
                expr.args[0], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
            )
            fallback = z3_expr(
                expr.args[1], names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
            )
            if not isinstance(opt, Z3Optional):
                raise SymbolicUnsupported("unwrapOr() requires an Optional first argument")
            if opt.inner_type == "None":
                return fallback
            return z3.If(opt.is_some, opt.value, fallback)
        if forge_sigs and expr.function in forge_sigs:
            sig = forge_sigs[expr.function]
            arg_vals = [
                z3_expr(a, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
                for a in expr.args
            ]
            sub_names = {p.name: v for p, v in zip(sig.params, arg_vals)}
            if side is not None:
                for req in sig.requires:
                    req_z3 = z3_expr(req, sub_names, {}, enum_values, fresh, None, None)
                    side.append(
                        SideCondition(
                            kind="forge_requires",
                            formula=req_z3,
                            detail=f"{expr.function}: {expression_to_source(req)}",
                        )
                    )
            is_record_ret = records is not None and sig.return_type in records
            if is_record_ret:
                rec_decl = records[sig.return_type]
                key = f"forge_ret_{expr.function.replace('.', '_')}_{len(fresh)}"
                ret_sym: Any = {}
                for fld in rec_decl.fields:
                    if deterministic_forge:
                        scalar_args = [
                            v.length if isinstance(v, Z3List) else z3.IntVal(0) if isinstance(v, dict) else v
                            for v in arg_vals
                        ]
                        sorts = [
                            z3.BoolSort() if z3.is_bool(sv) else z3.StringSort() if z3.is_string(sv) else z3.IntSort()
                            for sv in scalar_args
                        ]
                        rsort = z3.BoolSort() if fld.type_name == "Bool" else z3.IntSort()
                        uf = z3.Function(f"forge_{expr.function.replace('.', '_')}_{fld.name}", *sorts, rsort)
                        fsym = uf(*scalar_args)
                    else:
                        fsym = (
                            z3.Bool(f"{key}${fld.name}")
                            if fld.type_name == "Bool"
                            else z3.Int(f"{key}${fld.name}")
                        )
                        fresh[f"{key}${fld.name}"] = fsym
                    ret_sym[fld.name] = fsym
                    if assumptions is not None:
                        assumptions.extend(range_premises(fsym, fld.type_name))
            elif deterministic_forge:
                scalar_args = [
                    v.length if isinstance(v, Z3List) else z3.IntVal(0) if isinstance(v, dict) else v
                    for v in arg_vals
                ]
                sorts = [
                    z3.BoolSort()
                    if z3.is_bool(v)
                    else z3.StringSort()
                    if z3.is_string(v)
                    else z3.IntSort()
                    for v in scalar_args
                ]
                ret_sort = z3.BoolSort() if sig.return_type == "Bool" else z3.IntSort()
                uf = z3.Function(f"forge_{expr.function.replace('.', '_')}", *sorts, ret_sort)
                ret_sym = uf(*scalar_args)
            else:
                key = f"forge_ret_{expr.function.replace('.', '_')}_{len(fresh)}"
                ret_sym = z3.Bool(key) if sig.return_type == "Bool" else z3.Int(key)
                fresh[key] = ret_sym
            if assumptions is not None:
                if not is_record_ret:
                    assumptions.extend(range_premises(ret_sym, sig.return_type))
                ens_names = {**sub_names, "result": ret_sym}
                for ens in sig.ensures:
                    ens_z3 = z3_expr(ens, ens_names, {}, enum_values, fresh, None, None)
                    assumptions.append(ens_z3)
            return ret_sym
        raise SymbolicUnsupported(f"unsupported proof call {expr.function}")
    if isinstance(expr, ArrayAccess):
        arr = z3_expr(
            expr.array, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        if not isinstance(arr, Z3List):
            raise SymbolicUnsupported("indexing requires a bounded Z3List")
        idx_val = z3_expr(
            expr.index, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        if side is not None:
            side.append(
                SideCondition(
                    kind="array_bounds",
                    formula=z3.And(idx_val >= 0, idx_val < arr.length),
                    detail=(
                        f"index {expression_to_source(expr.index)} within "
                        f"0..<{expression_to_source(expr.array)}.length"
                    ),
                )
            )
        if not arr.elements:
            return canonical_default(arr.elem_type)
        acc = arr.elements[-1]
        for k in range(len(arr.elements) - 2, -1, -1):
            acc = ite_sym(idx_val == k, arr.elements[k], acc)
        return acc
    if isinstance(expr, QuantifierExpr):
        arr = z3_expr(
            expr.collection, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        if not isinstance(arr, Z3List):
            raise SymbolicUnsupported(f"{expr.kind}() requires a bounded Z3List")
        elem_vals: List[Any] = []
        for k in range(arr.bound):
            in_range = k < arr.length
            elem = arr.elements[k]
            sub_names = dict(names)
            sub_names[expr.var_name] = elem
            sub_fields = dict(fields)
            if isinstance(elem, dict):
                sub_fields[expr.var_name] = elem
            body_side: Optional[List[SideCondition]] = [] if side is not None else None
            val_k = z3_expr(
                expr.body,
                sub_names,
                sub_fields,
                enum_values,
                fresh,
                None,
                body_side,
                forge_sigs,
                assumptions,
                deterministic_forge,
                records,
                adts,
                pre_names=pre_names,
                pre_fields=pre_fields,
            )
            if side is not None:
                for sc in body_side or []:
                    side.append(SideCondition(sc.kind, z3.Implies(in_range, sc.formula), sc.detail, sc.entity))
            elem_vals.append((in_range, val_k))
        if expr.kind == "forall":
            return z3.And(*[z3.Implies(ir, vk) for ir, vk in elem_vals]) if elem_vals else z3.BoolVal(True)
        if expr.kind == "exists":
            return z3.Or(*[z3.And(ir, vk) for ir, vk in elem_vals]) if elem_vals else z3.BoolVal(False)
        if expr.kind == "count":
            return z3.Sum([z3.If(z3.And(ir, vk), z3.IntVal(1), z3.IntVal(0)) for ir, vk in elem_vals]) if elem_vals else z3.IntVal(0)
        if expr.kind == "sum":
            total = z3.Sum([z3.If(ir, vk, z3.IntVal(0)) for ir, vk in elem_vals]) if elem_vals else z3.IntVal(0)
            if side is not None and type_of is not None:
                try:
                    result_type = type_of(expr)
                except Exception as exc:  # noqa: BLE001
                    raise SymbolicUnsupported(
                        f"cannot type {expression_to_source(expr)} for its overflow obligation: {exc}"
                    ) from exc
                bound = bounds(result_type)
                if bound is not None:
                    low, high = bound
                    side.append(
                        SideCondition(
                            kind="overflow",
                            formula=z3.And(total >= low, total <= high),
                            detail=f"{expression_to_source(expr)} stays inside {result_type}",
                        )
                    )
            return total
        raise SymbolicUnsupported(f"unsupported quantifier {expr.kind!r}")
    if isinstance(expr, IfExpr):
        cond_val = z3_expr(
            expr.condition, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        then_side: Optional[List[SideCondition]] = [] if side is not None else None
        else_side: Optional[List[SideCondition]] = [] if side is not None else None
        then_val = z3_expr(
            expr.then_expr, names, fields, enum_values, fresh, type_of, then_side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        else_val = z3_expr(
            expr.else_expr, names, fields, enum_values, fresh, type_of, else_side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        if side is not None:
            for sc in then_side or []:
                side.append(SideCondition(sc.kind, z3.Implies(cond_val, sc.formula), sc.detail, sc.entity))
            for sc in else_side or []:
                side.append(SideCondition(sc.kind, z3.Implies(z3.Not(cond_val), sc.formula), sc.detail, sc.entity))
        return ite_sym(cond_val, then_val, else_val)
    if isinstance(expr, MatchExpr):
        subj = z3_expr(expr.expr, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
        if not isinstance(subj, Z3ADT):
            raise SymbolicUnsupported("match expression requires a Z3ADT subject")
        adt = adts[subj.adt_name] if adts and subj.adt_name in adts else None
        acc: Any = None
        for arm in reversed(expr.arms):
            arm_names = dict(names)
            cond_arm: z3.BoolRef = z3.BoolVal(True)
            if isinstance(arm.pattern, ConstructorPattern) and adt is not None:
                vdef = next((v for v in adt.variants if v.name == arm.pattern.name), None)
                if vdef is None:
                    raise SymbolicUnsupported(f"unknown ADT variant {arm.pattern.name}")
                cond_arm = subj.tag == z3.StringVal(vdef.name)
                for pat_arg, fld in zip(arm.pattern.args, vdef.fields):
                    if isinstance(pat_arg, VarPattern):
                        arm_names[pat_arg.name] = subj.variants[vdef.name][fld.name]
            elif isinstance(arm.pattern, WildcardPattern):
                cond_arm = z3.BoolVal(True)
            if arm.guard is not None:
                g_z3 = z3_expr(arm.guard, arm_names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
                cond_arm = z3.And(cond_arm, g_z3)
            body_val = z3_expr(arm.body, arm_names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields)
            if acc is None:
                acc = body_val
            else:
                acc = ite_sym(cond_arm, body_val, acc)
        if acc is None:
            raise SymbolicUnsupported("empty match expression")
        return acc
    if isinstance(expr, BinaryExpr):
        if expr.op in {"&&", "||", "==>"}:
            left = z3_expr(
                expr.left, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
            )
            rhs_side: Optional[List[SideCondition]] = [] if side is not None else None
            right = z3_expr(
                expr.right, names, fields, enum_values, fresh, type_of, rhs_side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
            )
            if side is not None:
                rhs_guard = z3.Not(left) if expr.op == "||" else left
                for sc in rhs_side or []:
                    side.append(SideCondition(sc.kind, z3.Implies(rhs_guard, sc.formula), sc.detail, sc.entity))
            if expr.op == "&&":
                return z3.And(left, right)
            if expr.op == "||":
                return z3.Or(left, right)
            return z3.Implies(left, right)
        left = z3_expr(
            expr.left, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        right = z3_expr(
            expr.right, names, fields, enum_values, fresh, type_of, side, forge_sigs, assumptions, deterministic_forge, records, adts, pre_names=pre_names, pre_fields=pre_fields
        )
        if expr.op in {"==", "!="} and (
            isinstance(left, Z3Optional) or isinstance(right, Z3Optional)
        ):
            if not (isinstance(left, Z3Optional) and isinstance(right, Z3Optional)):
                raise SymbolicUnsupported("cannot compare Optional with non-Optional")
            if left.inner_type == "None" and right.inner_type == "None":
                eq = z3.BoolVal(True)
            elif left.inner_type == "None":
                eq = z3.Not(right.is_some)
            elif right.inner_type == "None":
                eq = z3.Not(left.is_some)
            else:
                eq = z3.And(
                    left.is_some == right.is_some,
                    z3.Implies(left.is_some, left.value == right.value),
                )
            return eq if expr.op == "==" else z3.Not(eq)
        operations = {
            "+": lambda: left + right,
            "-": lambda: left - right,
            "*": lambda: left * right,
            "/": lambda: left / right,
            "%": lambda: left % right,
            ">=": lambda: left >= right,
            "<=": lambda: left <= right,
            ">": lambda: left > right,
            "<": lambda: left < right,
            "==": lambda: left == right,
            "!=": lambda: left != right,
            "&&": lambda: z3.And(left, right),
            "||": lambda: z3.Or(left, right),
            "==>": lambda: z3.Implies(left, right),
        }
        if expr.op not in operations:
            raise SymbolicUnsupported(f"unsupported proof operator {expr.op!r}")
        value = operations[expr.op]()
        if expr.op in {"+", "-", "*", "/", "%"} and side is not None:
            _arithmetic_side_conditions(expr, left, right, value, type_of, side)
        return value
    raise SymbolicUnsupported(f"unsupported proof expression {type(expr).__name__}")


def _arithmetic_side_conditions(
    expr: BinaryExpr,
    left: z3.ExprRef,
    right: z3.ExprRef,
    value: z3.ExprRef,
    type_of: Optional[Callable[[Expression], str]],
    side: List[SideCondition],
) -> None:
    source = expression_to_source(expr)
    if expr.op in {"/", "%"}:
        # Z3 floors integer division/modulo while Postgres and JS truncate
        # toward zero. Restricting both operands to the non-negative quadrant is
        # the region where all three agree, so anything else fails closed.
        side.append(
            SideCondition(
                kind="division_by_zero",
                formula=right > 0,
                detail=f"divisor of {source} is strictly positive",
            )
        )
        side.append(
            SideCondition(
                kind="division_sign",
                formula=left >= 0,
                detail=(
                    f"dividend of {source} is non-negative, so truncating and "
                    "flooring division/modulo agree"
                ),
            )
        )
    if type_of is None:
        return
    try:
        result_type = type_of(expr)
    except Exception as exc:  # noqa: BLE001 - lowering errors surface as unsupported
        raise SymbolicUnsupported(
            f"cannot type {source} for its overflow obligation: {exc}"
        ) from exc
    bound = bounds(result_type)
    if bound is None:
        return
    low, high = bound
    side.append(
        SideCondition(
            kind="overflow",
            formula=z3.And(value >= low, value <= high),
            detail=f"{source} stays inside {result_type}",
        )
    )


def invariant_expr(
    expression: Expression,
    binding: str,
    names: Dict[str, z3.ExprRef],
    fields: Dict[str, Dict[str, z3.ExprRef]],
    enum_values: set[str],
    fresh: Dict[str, z3.ExprRef],
    type_of: Optional[Callable[[Expression], str]] = None,
    side: Optional[List[SideCondition]] = None,
    pre_fields: Optional[Dict[str, Dict[str, Any]]] = None,
):
    local_names = dict(names)
    local_names.update(fields[binding])
    local_names["row"] = fields[binding]
    local_pre_names: Optional[Dict[str, Any]] = None
    if pre_fields is not None and binding in pre_fields:
        local_pre_names = {**names, **pre_fields[binding], "row": pre_fields[binding]}
    return z3_expr(
        expression,
        local_names,
        fields,
        enum_values,
        fresh,
        type_of,
        side,
        pre_names=local_pre_names,
        pre_fields=pre_fields,
    )


@dataclass
class ContractWorldEncoding:
    """Accept-path observational constraints for one contract transition."""

    system: str
    contract: str
    premises: List[z3.BoolRef] = field(default_factory=list)
    observations: Dict[str, z3.ExprRef] = field(default_factory=dict)
    free_vars: List[z3.ExprRef] = field(default_factory=list)
    reject_codes: List[str] = field(default_factory=list)
    dimensions: List[str] = field(default_factory=list)
    # Canonical binding token ("Entity#index") → source binding name, so
    # witnesses can be reported in source vocabulary.
    binding_sources: Dict[str, str] = field(default_factory=dict)
    # Request-surface vocabulary (param name → declared type). Free variables
    # cannot be aligned across revisions when this differs.
    inputs: Dict[str, str] = field(default_factory=dict)
    fields: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    param_symbols: Dict[str, Any] = field(default_factory=dict)
    pre_entity_fields: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    post_entity_fields: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    span: Optional[SourceSpan] = None


def _enum_values(system: System) -> set[str]:
    vals = {
        value
        for entity in system.entities
        for declared in entity.fields
        if declared.type_name == "Enum"
        for value in declared.type_args
    }
    for principal in getattr(system, "principals", []):
        for declared in principal.fields:
            if declared.type_name == "Enum":
                vals.update(declared.type_args)
    return vals


def _canonical_binding_tokens(transition: Transition) -> Dict[str, str]:
    """Map source binding names to canonical ``Entity#index`` tokens.

    Local binding names are mechanistic; durable state is observed per entity
    and introduction order, so renaming a binding must not change the
    observation signature.
    """
    tokens: Dict[str, str] = {}
    index = 0
    for operation in transition.operations:
        if isinstance(operation, LookupStatement):
            binding, entity = operation.binding, operation.entity
        elif isinstance(operation, ConstructStatement):
            binding, entity = operation.binding, operation.entity
        else:
            continue
        if binding not in tokens:
            tokens[binding] = f"{entity}#{index}"
            index += 1
    return tokens


def _contract_span(program: Program, transition: Transition) -> Optional[SourceSpan]:
    for system in program.systems:
        if system.name != transition.system:
            continue
        for contract in system.contracts:
            if contract.name == transition.contract:
                return contract.span
    return None


def _record_world_observation(
    encoding: ContractWorldEncoding, key: str, val: Any, type_name: str
) -> None:
    if isinstance(val, Z3Optional):
        inner = val.inner_type
        if inner == "None":
            opt_t = _unwrap_optional(type_name)
            inner = opt_t or "Int"
            val = coerce_optional(val, inner)
        k_some = f"{key}$is_some"
        k_val = f"{key}$val"
        encoding.observations[k_some] = val.is_some
        encoding.observations[k_val] = z3.If(
            val.is_some, val.value, canonical_default(inner)
        )
        encoding.dimensions.extend([k_some, k_val])
    elif isinstance(val, Z3List):
        k_len = f"{key}$len"
        encoding.observations[k_len] = val.length
        encoding.dimensions.append(k_len)
        for idx, item in enumerate(val.elements):
            if isinstance(item, dict):
                for fld_name, fld_val in item.items():
                    if isinstance(fld_val, Z3Optional):
                        inner = fld_val.inner_type
                        default_e = canonical_default(inner)
                        encoding.observations[f"{key}[{idx}].{fld_name}$is_some"] = z3.And(
                            idx < val.length, fld_val.is_some
                        )
                        encoding.observations[f"{key}[{idx}].{fld_name}$val"] = z3.If(
                            z3.And(idx < val.length, fld_val.is_some),
                            fld_val.value,
                            default_e,
                        )
                    else:
                        # Infer scalar sort fallback cleanly via Z3 sort
                        default_e = (
                            z3.BoolVal(False)
                            if z3.is_bool(fld_val)
                            else z3.StringVal("")
                            if z3.is_string(fld_val)
                            else z3.IntVal(0)
                        )
                        k_item = f"{key}[{idx}].{fld_name}"
                        encoding.observations[k_item] = z3.If(
                            idx < val.length, fld_val, default_e
                        )
                        encoding.dimensions.append(k_item)
            else:
                default_e = canonical_default(val.elem_type)
                k_item = f"{key}[{idx}]"
                encoding.observations[k_item] = z3.If(
                    idx < val.length, item, default_e
                )
                encoding.dimensions.append(k_item)
    else:
        encoding.observations[key] = val
        encoding.dimensions.append(key)


def encode_contract_world(
    program: Program, transition: Transition
) -> ContractWorldEncoding:
    """Encode accept-path observations under baseline safety.

    Free variables are inputs and pre-state fields. Observations are post-state
    fields of mutated/created bindings and durable emit payloads. Guards become
    premises for the accept path; reject codes are recorded as discrete labels.
    Binding names are canonicalised so local renames stay unobservable.
    """
    systems = {system.name: system for system in program.systems}
    system = systems[transition.system]
    entities = {entity.name: entity for entity in system.entities}
    records = {record.name: record for record in getattr(system, "records", [])}
    principals = {p.name: p for p in getattr(system, "principals", [])}
    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    forge_sigs = {
        f"{fj.name}.{fn.name}": fn
        for fj in getattr(system, "forge_joints", [])
        for fn in fj.functions
    }
    for fd in getattr(system, "fabric_decls", []):
        for fn in fd.functions:
            forge_sigs.setdefault(f"{fd.name}.{fn.name}", fn)
    enum_values = _enum_values(system)
    tokens = _canonical_binding_tokens(transition)
    encoding = ContractWorldEncoding(
        system=transition.system,
        contract=transition.contract,
        binding_sources={token: source for source, token in tokens.items()},
        inputs=dict(transition.params),
        span=_contract_span(program, transition),
    )

    def sym_prefix(binding: str) -> str:
        return tokens[binding].replace("#", "_")

    names: Dict[str, Any] = {}
    for param, type_name in transition.params.items():
        symbol, free_syms, prems = symbolic_alloc(
            f"param_{param}",
            type_name,
            records=records,
            principals=principals,
            entities=entities,
            refinements=refinements,
            type_args=getattr(transition, "param_type_args", {}).get(param),
        )
        names[param] = symbol
        encoding.free_vars.extend(free_syms)
        encoding.premises.extend(prems)
    fields: Dict[str, Dict[str, Any]] = {}
    world_pre_fields: Dict[str, Dict[str, Any]] = {}
    fresh: Dict[str, z3.ExprRef] = {}
    changed: Set[str] = set()
    constructed: Set[str] = set()
    world_write_guards: Dict[str, List[z3.BoolRef]] = {}
    world_read_lookups: List[Tuple[str, str]] = []

    encoding.param_symbols = dict(names)
    for access in transition.reads:
        if access.field == "__where__":
            continue
        world_read_lookups.append((access.binding, access.entity))
        entity = entities[access.entity]
        fields[access.binding] = {}
        for declared in entity.fields:
            sym, free_syms, prems = symbolic_alloc(
                f"{sym_prefix(access.binding)}_{declared.name}_pre",
                declared.type_name,
                records=records,
                principals=principals,
                entities=entities,
                refinements=refinements,
                type_args=declared.type_args,
            )
            fields[access.binding][declared.name] = sym
            encoding.free_vars.extend(free_syms)
            encoding.premises.extend(prems)
        world_pre_fields[access.binding] = dict(fields[access.binding])
        encoding.pre_entity_fields.setdefault(access.entity, []).append(dict(fields[access.binding]))
        for invariant in entity.invariants:
            if getattr(invariant, "scope", None) is not None:
                continue
            encoding.premises.append(
                invariant_expr(
                    invariant.expression,
                    access.binding,
                    names,
                    fields,
                    enum_values,
                    fresh,
                )
            )

    # PK -> Row functional congruence across pre-state lookups of the same entity.
    for i in range(len(world_read_lookups)):
        b1, e1 = world_read_lookups[i]
        if "id" not in world_pre_fields.get(b1, {}):
            continue
        for j in range(i + 1, len(world_read_lookups)):
            b2, e2 = world_read_lookups[j]
            if e1 != e2 or "id" not in world_pre_fields.get(b2, {}):
                continue
            eq_fields = [
                _sym_equal(world_pre_fields[b1][fname], world_pre_fields[b2][fname])
                for fname in world_pre_fields[b1]
                if fname != "id" and fname in world_pre_fields[b2]
            ]
            if eq_fields:
                encoding.premises.append(
                    z3.Implies(
                        world_pre_fields[b1]["id"] == world_pre_fields[b2]["id"],
                        z3.And(*eq_fields),
                    )
                )

    def exec_world_block(
        ops: List[Statement],
        cur_names: Dict[str, Any],
        cur_fields: Dict[str, Dict[str, Any]],
        guard: Optional[z3.BoolRef],
    ) -> None:
        def guard_f(cond_f: z3.BoolRef) -> z3.BoolRef:
            return z3.Implies(guard, cond_f) if guard is not None else cond_f

        for operation in ops:
            if isinstance(operation, LookupStatement):
                continue
            if isinstance(operation, WhereStatement):
                list_sym, free_syms, prems = symbolic_alloc(
                    f"{operation.binding}_where",
                    f"List<{operation.entity}, {operation.limit}>",
                    records=records,
                    principals=principals,
                    entities=entities,
                    refinements=refinements,
                )
                encoding.free_vars.extend(free_syms)
                encoding.premises.extend(prems)
                cur_names[operation.binding] = list_sym
                ent = entities[operation.entity]
                for idx in range(list_sym.bound):
                    elem = list_sym.elements[idx]
                    slot_cond = idx < list_sym.length
                    elem_map = elem if isinstance(elem, dict) else {}
                    inv_names = {**cur_names, **elem_map}
                    for inv in ent.invariants:
                        if getattr(inv, "scope", None) is not None:
                            continue
                        encoding.premises.append(
                            guard_f(
                                z3.Implies(
                                    slot_cond,
                                    z3_expr(
                                        inv.expression,
                                        inv_names,
                                        cur_fields,
                                        enum_values,
                                        fresh,
                                        forge_sigs=forge_sigs,
                                        assumptions=encoding.premises,
                                        deterministic_forge=True,
                                        records=records,
                                    ),
                                )
                            )
                        )
                    pred_names = {**cur_names, **elem_map, operation.row_var: elem}
                    encoding.premises.append(
                        guard_f(
                            z3.Implies(
                                slot_cond,
                                z3_expr(
                                    operation.predicate,
                                    pred_names,
                                    cur_fields,
                                    enum_values,
                                    fresh,
                                    forge_sigs=forge_sigs,
                                    assumptions=encoding.premises,
                                    deterministic_forge=True,
                                    records=records,
                                ),
                            )
                        )
                    )
                continue
            if isinstance(operation, (ReturnStatement, OutcomeStatement)):
                continue
            if isinstance(operation, EnsureStatement):
                encoding.premises.append(
                    guard_f(
                        z3_expr(
                            operation.condition,
                            cur_names,
                            cur_fields,
                            enum_values,
                            fresh,
                            forge_sigs=forge_sigs,
                            assumptions=encoding.premises,
                            deterministic_forge=True,
                            records=records,
                        )
                    )
                )
                encoding.reject_codes.append(operation.reject_code)
            elif isinstance(operation, LetStatement):
                val = z3_expr(
                    operation.value,
                    cur_names,
                    cur_fields,
                    enum_values,
                    fresh,
                    forge_sigs=forge_sigs,
                    assumptions=encoding.premises,
                    deterministic_forge=True,
                    records=records,
                )
                if operation.type_ref:
                    opt_inner = _unwrap_optional(operation.type_ref)
                    if opt_inner is not None:
                        val = coerce_optional(val, opt_inner)
                cur_names[operation.binding] = val
            elif isinstance(operation, SetStatement):
                old = cur_names[operation.target]
                val = z3_expr(
                    operation.value,
                    cur_names,
                    cur_fields,
                    enum_values,
                    fresh,
                    forge_sigs=forge_sigs,
                    assumptions=encoding.premises,
                    deterministic_forge=True,
                    records=records,
                )
                if operation.op == "=":
                    if isinstance(old, Z3Optional):
                        updated = coerce_optional(val, old.inner_type)
                    else:
                        updated = val
                elif operation.op == "+=":
                    updated = old + val
                elif operation.op == "-=":
                    updated = old - val
                else:
                    raise SymbolicUnsupported(f"unsupported set {operation.op}")
                cur_names[operation.target] = updated
            elif isinstance(operation, AssignmentStatement):
                if not isinstance(operation.target.target, NameExpr):
                    raise SymbolicUnsupported("assignment target must be a named binding")
                binding = operation.target.target.name
                old = cur_fields[binding][operation.target.field]
                value = z3_expr(
                    operation.value,
                    cur_names,
                    cur_fields,
                    enum_values,
                    fresh,
                    forge_sigs=forge_sigs,
                    assumptions=encoding.premises,
                    deterministic_forge=True,
                    records=records,
                )
                if operation.op == "-=":
                    updated = old - value
                elif operation.op == "+=":
                    updated = old + value
                elif operation.op == "=":
                    if isinstance(old, Z3Optional):
                        updated = coerce_optional(value, old.inner_type)
                    else:
                        updated = value
                else:
                    raise SymbolicUnsupported(f"unsupported assignment {operation.op}")
                cur_fields[binding] = dict(cur_fields[binding])
                cur_fields[binding][operation.target.field] = updated
                changed.add(binding)
                world_write_guards.setdefault(binding, []).append(
                    guard if guard is not None else z3.BoolVal(True)
                )
            elif isinstance(operation, IfStatement):
                cond_z3 = z3_expr(
                    operation.condition,
                    cur_names,
                    cur_fields,
                    enum_values,
                    fresh,
                    forge_sigs=forge_sigs,
                    assumptions=encoding.premises,
                    deterministic_forge=True,
                    records=records,
                )
                pre_name_keys = list(cur_names.keys())
                pre_field_keys = {b: list(fmap.keys()) for b, fmap in cur_fields.items()}
                then_names = dict(cur_names)
                then_fields = {b: dict(fmap) for b, fmap in cur_fields.items()}
                else_names = dict(cur_names)
                else_fields = {b: dict(fmap) for b, fmap in cur_fields.items()}
                then_guard = cond_z3 if guard is None else z3.And(guard, cond_z3)
                else_guard = (
                    z3.Not(cond_z3)
                    if guard is None
                    else z3.And(guard, z3.Not(cond_z3))
                )
                exec_world_block(operation.then_body, then_names, then_fields, then_guard)
                exec_world_block(operation.else_body, else_names, else_fields, else_guard)
                for k in pre_name_keys:
                    if then_names[k] is not cur_names[k] or else_names[k] is not cur_names[k]:
                        cur_names[k] = ite_sym(cond_z3, then_names[k], else_names[k])
                for b, fkeys in pre_field_keys.items():
                    new_map = dict(cur_fields[b])
                    mutated = False
                    for fk in fkeys:
                        if (
                            then_fields[b][fk] is not cur_fields[b][fk]
                            or else_fields[b][fk] is not cur_fields[b][fk]
                        ):
                            new_map[fk] = ite_sym(
                                cond_z3, then_fields[b][fk], else_fields[b][fk]
                            )
                            mutated = True
                    if mutated:
                        cur_fields[b] = new_map
            elif isinstance(operation, ForStatement):
                iter_val = z3_expr(
                    operation.iterable,
                    cur_names,
                    cur_fields,
                    enum_values,
                    fresh,
                    forge_sigs=forge_sigs,
                    assumptions=encoding.premises,
                    deterministic_forge=True,
                    records=records,
                )
                if not isinstance(iter_val, Z3List):
                    raise SymbolicUnsupported("for loop requires a bounded Z3List")
                pre_name_keys = list(cur_names.keys())
                pre_field_keys = {b: list(fmap.keys()) for b, fmap in cur_fields.items()}
                for idx in range(iter_val.bound):
                    step_cond = idx < iter_val.length
                    step_guard = (
                        step_cond if guard is None else z3.And(guard, step_cond)
                    )
                    loop_names = dict(cur_names)
                    loop_names[operation.binding] = iter_val.elements[idx]
                    loop_fields = {b: dict(fmap) for b, fmap in cur_fields.items()}
                    exec_world_block(
                        operation.body, loop_names, loop_fields, step_guard
                    )
                    for k in pre_name_keys:
                        if loop_names[k] is not cur_names[k]:
                            cur_names[k] = ite_sym(step_cond, loop_names[k], cur_names[k])
                    for b, fkeys in pre_field_keys.items():
                        new_map = dict(cur_fields[b])
                        mutated = False
                        for fk in fkeys:
                            if loop_fields[b][fk] is not cur_fields[b][fk]:
                                new_map[fk] = ite_sym(
                                    step_cond, loop_fields[b][fk], cur_fields[b][fk]
                                )
                                mutated = True
                        if mutated:
                            cur_fields[b] = new_map
            elif isinstance(operation, WhileStatement):
                def _collect_set_tgts(stmts):
                    tgts: list[str] = []
                    for st in stmts:
                        if isinstance(st, SetStatement) and st.target not in tgts:
                            tgts.append(st.target)
                        elif isinstance(st, IfStatement):
                            for t in _collect_set_tgts(st.then_body) + _collect_set_tgts(st.else_body):
                                if t not in tgts:
                                    tgts.append(t)
                    return tgts

                for mv in _collect_set_tgts(operation.body):
                    fid = fresh.get("w_world", 0) + 1
                    fresh["w_world"] = fid
                    exit_sym, _fr, exit_prems = symbolic_alloc(
                        f"_ww_{mv}_{fid}",
                        "Int",
                        records=records,
                        principals=principals,
                        entities=entities,
                        refinements=refinements,
                    )
                    cur_names[mv] = exit_sym
                    encoding.premises.extend(guard_f(ep) for ep in exit_prems)
                for iv in operation.invariants:
                    encoding.premises.append(
                        guard_f(
                            z3_expr(
                                iv,
                                cur_names,
                                cur_fields,
                                enum_values,
                                fresh,
                                forge_sigs=forge_sigs,
                                assumptions=encoding.premises,
                                deterministic_forge=True,
                                records=records,
                            )
                        )
                    )
                encoding.premises.append(
                    guard_f(
                        z3.Not(
                            z3_expr(
                                operation.condition,
                                cur_names,
                                cur_fields,
                                enum_values,
                                fresh,
                                forge_sigs=forge_sigs,
                                assumptions=encoding.premises,
                                deterministic_forge=True,
                                records=records,
                            )
                        )
                    )
                )
            elif isinstance(operation, ConstructStatement):
                entity = entities[operation.entity]
                field_types = {f.name: f.type_name for f in entity.fields}
                constructed_map: Dict[str, Any] = {}
                for fname, value in operation.fields.items():
                    encoded = z3_expr(
                        value,
                        cur_names,
                        cur_fields,
                        enum_values,
                        fresh,
                        forge_sigs=forge_sigs,
                        assumptions=encoding.premises,
                        deterministic_forge=True,
                        records=records,
                    )
                    opt_inner = _unwrap_optional(field_types[fname])
                    if opt_inner is not None:
                        encoded = coerce_optional(encoded, opt_inner)
                    constructed_map[fname] = encoded
                cur_fields[operation.binding] = constructed_map
                constructed.add(operation.binding)
            elif isinstance(operation, EmitStatement):
                if not isinstance(operation.value, NameExpr):
                    raise SymbolicUnsupported("emit payload must be a named binding")
                binding = operation.value.name
                entity = entities[transition.bindings[binding]]
                field_types = {f.name: f.type_name for f in entity.fields}
                for field_name, expr in cur_fields[binding].items():
                    key = f"emit:{operation.stream}.{tokens[binding]}.{field_name}"
                    _record_world_observation(
                        encoding, key, expr, field_types.get(field_name, "")
                    )
            elif operation.__class__.__name__ in {"SaveStatement", "DeleteStatement"}:
                continue
            else:
                raise SymbolicUnsupported(
                    f"unsupported world operation {type(operation).__name__}"
                )

    exec_world_block(transition.operations, names, fields, None)

    for i in range(len(world_read_lookups)):
        b1, e1 = world_read_lookups[i]
        if b1 not in changed or "id" not in world_pre_fields.get(b1, {}):
            continue
        for j in range(i + 1, len(world_read_lookups)):
            b2, e2 = world_read_lookups[j]
            if e1 != e2 or b2 not in changed or "id" not in world_pre_fields.get(b2, {}):
                continue
            w1 = z3.Or(*world_write_guards.get(b1, [z3.BoolVal(True)]))
            w2 = z3.Or(*world_write_guards.get(b2, [z3.BoolVal(True)]))
            encoding.premises.append(
                z3.Implies(
                    z3.And(w1, w2),
                    world_pre_fields[b1]["id"] != world_pre_fields[b2]["id"],
                )
            )

    for binding, fmap in fields.items():
        ent_name = transition.bindings.get(binding)
        if ent_name:
            encoding.post_entity_fields.setdefault(ent_name, []).append(dict(fmap))

    if "Clock.now" in fresh:
        encoding.premises.extend(range_premises(fresh["Clock.now"], "Timestamp"))

    for binding in sorted(changed | constructed, key=lambda b: tokens[b]):
        entity = entities[transition.bindings[binding]]
        for declared in entity.fields:
            key = f"post:{tokens[binding]}.{declared.name}"
            _record_world_observation(
                encoding, key, fields[binding][declared.name], declared.type_name
            )
        for invariant in entity.invariants:
            sc = getattr(invariant, "scope", None)
            if sc == "pairwise":
                continue
            if sc == "create" and binding not in constructed:
                continue
            if sc == "update" and (binding not in changed or binding not in world_pre_fields):
                continue
            encoding.premises.append(
                invariant_expr(
                    invariant.expression,
                    binding,
                    names,
                    fields,
                    enum_values,
                    fresh,
                    pre_fields=world_pre_fields if sc == "update" else None,
                )
            )

    # Discrete reject-code vocabulary is part of the observation signature.
    encoding.dimensions.append("reject_codes:" + ",".join(sorted(set(encoding.reject_codes))))
    return encoding


def model_assignment(model: z3.ModelRef) -> Dict[str, str]:
    return {
        declaration.name(): str(model[declaration])
        for declaration in model.decls()
    }


def translate_assignment(
    assignment: Dict[str, str], encoding: ContractWorldEncoding
) -> Dict[str, str]:
    """Rewrite canonical solver names back into source binding vocabulary."""
    prefixes = {
        token.replace("#", "_") + "_": source + "_"
        for token, source in encoding.binding_sources.items()
    }
    translated: Dict[str, str] = {}
    for name, value in assignment.items():
        for canonical, source in prefixes.items():
            if name.startswith(canonical):
                name = source + name[len(canonical):]
                break
        translated[name] = value
    return translated
