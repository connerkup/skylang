from __future__ import annotations

from decimal import Decimal

from skylang.loom.ast.nodes import (
    BinaryExpr,
    CallExpr,
    Entity,
    FieldExpr,
    IfExpr,
    LiteralExpr,
    MigrateAssign,
    MigrateForEach,
    NameExpr,
    Program,
    System,
    UnaryExpr,
)
from skylang.loom.ir.transition import (
    TransitionProgram,
    _unwrap_list,
    _unwrap_map,
    _unwrap_optional,
    lower_system,
)


def _sql_type(
    type_name: str,
    args,
    record_names: set[str] | None = None,
    refinements: dict | None = None,
    adt_names: set[str] | None = None,
) -> str:
    if refinements and type_name in refinements:
        return _sql_type(refinements[type_name].base_type, args, record_names, refinements, adt_names)
    opt_inner = _unwrap_optional(type_name)
    if opt_inner is not None:
        return _sql_type(opt_inner, args, record_names, refinements, adt_names)
    if type_name.startswith("Ref<") and type_name.endswith(">"):
        return "UUID"
    if _unwrap_list(type_name) is not None or _unwrap_map(type_name) is not None:
        return "JSONB"
    if adt_names and type_name in adt_names:
        return "JSONB"
    if record_names and type_name in record_names:
        return "JSONB"
    if type_name == "UUID":
        return "UUID"
    if type_name == "String":
        return "VARCHAR(255)"
    if type_name == "Text":
        return "TEXT"
    if type_name == "Email":
        return "VARCHAR(255)"
    if type_name == "Int":
        return "INT"
    if type_name == "Quantity":
        # Exact count; string boundary in TS (see readQuantity). Domain is
        # Number.MAX_SAFE_INTEGER — NUMERIC(16,0) covers it with headroom.
        return "NUMERIC(16,0)"
    if type_name == "Currency":
        return "NUMERIC(12,2)"
    if type_name == "Bool":
        return "BOOLEAN"
    if type_name == "Timestamp":
        return "TIMESTAMPTZ"
    if type_name == "Enum":
        return "VARCHAR(50)"
    return "TEXT"


def _subst_self_expr(expr, replacement: str):
    if isinstance(expr, NameExpr) and expr.name == "self":
        return NameExpr(replacement)
    if isinstance(expr, UnaryExpr):
        return UnaryExpr(op=expr.op, operand=_subst_self_expr(expr.operand, replacement))
    if isinstance(expr, BinaryExpr):
        return BinaryExpr(
            left=_subst_self_expr(expr.left, replacement),
            op=expr.op,
            right=_subst_self_expr(expr.right, replacement),
        )
    if isinstance(expr, FieldExpr):
        return FieldExpr(target=_subst_self_expr(expr.target, replacement), field=expr.field)
    if isinstance(expr, IfExpr):
        return IfExpr(
            condition=_subst_self_expr(expr.condition, replacement),
            then_expr=_subst_self_expr(expr.then_expr, replacement),
            else_expr=_subst_self_expr(expr.else_expr, replacement),
        )
    if isinstance(expr, CallExpr):
        return CallExpr(
            function=expr.function,
            args=[_subst_self_expr(a, replacement) for a in expr.args],
        )
    return expr


def _checks(entity: Entity, refinements: dict | None = None, adt_names: set[str] | None = None) -> list[str]:
    checks = []
    entity_enums = {v for f in entity.fields if f.type_name == "Enum" for v in f.type_args}
    for inv in entity.invariants:
        if getattr(inv, "scope", None) is not None:
            continue
        rendered = _sql_expr(inv.expression, entity_enums)
        if rendered.startswith("(") and rendered.endswith(")"):
            rendered = rendered[1:-1]
        checks.append(f"CONSTRAINT {_col(inv.name)} CHECK ({rendered})")
    for field in entity.fields:
        if field.type_name == "Enum" and field.type_args:
            vals = ", ".join(f"'{v}'" for v in field.type_args)
            checks.append(f"CHECK ({_col(field.name)} IN ({vals}))")
        opt_inner = _unwrap_optional(field.type_name)
        ref_key = opt_inner if (opt_inner and refinements and opt_inner in refinements) else (
            field.type_name if (refinements and field.type_name in refinements) else None
        )
        if ref_key and refinements:
            ref = refinements[ref_key]
            if ref.predicate is not None:
                pred_sql = _sql_expr(_subst_self_expr(ref.predicate, field.name), entity_enums)
                if pred_sql.startswith("(") and pred_sql.endswith(")"):
                    pred_sql = pred_sql[1:-1]
                col = _col(field.name)
                if opt_inner is not None:
                    pred_sql = f"({col} IS NULL OR ({pred_sql}))"
                checks.append(f"CONSTRAINT {col}_{_col(ref.name)} CHECK ({pred_sql})")
        list_info = _unwrap_list(field.type_name)
        if list_info is not None:
            _elem, bound = list_info
            col = _col(field.name)
            checks.append(
                f"CHECK (jsonb_typeof({col}) = 'array' AND jsonb_array_length({col}) <= {bound})"
            )
        if _unwrap_map(field.type_name) is not None:
            col = _col(field.name)
            checks.append(f"CHECK (jsonb_typeof({col}) = 'object')")
        if adt_names and field.type_name in adt_names:
            col = _col(field.name)
            checks.append(f"CHECK (jsonb_typeof({col}) = 'object' AND {col} ? 'tag')")
    for uq in getattr(entity, "uniques", []):
        if getattr(uq, "where", None) is not None:
            continue
        uq_cols = ", ".join(_col(f) for f in uq.fields)
        checks.append(f"UNIQUE ({uq_cols})")
    return checks


def _col(name: str) -> str:
    # camelCase → snake_case
    out = []
    for i, ch in enumerate(name):
        if ch.isupper() and i:
            out.append("_")
            out.append(ch.lower())
        else:
            out.append(ch.lower())
    return "".join(out)


def _table_name(entity: Entity) -> str:
    return f"{entity.name.lower()}s"


def _sql_expr(expr, enum_values: set[str] | None = None, *, allow_row_qualifier: bool = False) -> str:
    if isinstance(expr, NameExpr):
        if enum_values and expr.name in enum_values:
            return f"'{expr.name}'"
        return _col(expr.name)
    if isinstance(expr, LiteralExpr):
        # bool is a subclass of int in Python — check bool and None before int.
        if isinstance(expr.value, bool):
            return "TRUE" if expr.value else "FALSE"
        if expr.value is None:
            return "NULL"
        if isinstance(expr.value, str):
            return "'" + expr.value.replace("'", "''") + "'"
        if isinstance(expr.value, Decimal):
            return format(expr.value, "f")
        return str(expr.value)
    if isinstance(expr, UnaryExpr):
        if expr.op == "!":
            return f"(NOT {_sql_expr(expr.operand, enum_values, allow_row_qualifier=allow_row_qualifier)})"
        if expr.op == "-":
            return f"(-{_sql_expr(expr.operand, enum_values, allow_row_qualifier=allow_row_qualifier)})"
        raise ValueError(f"unsupported SQL unary operator {expr.op!r}")
    if isinstance(expr, IfExpr):
        c_sql = _sql_expr(expr.condition, enum_values, allow_row_qualifier=allow_row_qualifier)
        t_sql = _sql_expr(expr.then_expr, enum_values, allow_row_qualifier=allow_row_qualifier)
        e_sql = _sql_expr(expr.else_expr, enum_values, allow_row_qualifier=allow_row_qualifier)
        return f"(CASE WHEN {c_sql} THEN {t_sql} ELSE {e_sql} END)"
    if isinstance(expr, FieldExpr):
        if allow_row_qualifier and isinstance(expr.target, NameExpr) and expr.target.name == "row":
            return _col(expr.field)
        if expr.field in {"isNone", "isSome"}:
            null_sql = "IS NULL" if expr.field == "isNone" else "IS NOT NULL"
            if isinstance(expr.target, NameExpr):
                return f"({_col(expr.target.name)} {null_sql})"
            if (
                allow_row_qualifier
                and isinstance(expr.target, FieldExpr)
                and isinstance(expr.target.target, NameExpr)
                and expr.target.target.name == "row"
            ):
                return f"({_col(expr.target.field)} {null_sql})"
        raise ValueError("qualified fields are not valid in entity CHECK constraints")
    if isinstance(expr, CallExpr):
        if expr.function == "unwrapOr" and len(expr.args) == 2:
            return (
                f"COALESCE({_sql_expr(expr.args[0], enum_values, allow_row_qualifier=allow_row_qualifier)}, "
                f"{_sql_expr(expr.args[1], enum_values, allow_row_qualifier=allow_row_qualifier)})"
            )
        if expr.function == "str.len" and len(expr.args) == 1:
            return f"char_length({_sql_expr(expr.args[0], enum_values, allow_row_qualifier=allow_row_qualifier)})"
        if expr.function in {"Duration.seconds", "Duration.minutes", "Duration.hours", "Duration.days"} and len(expr.args) == 1:
            mult = {"Duration.seconds": 1000, "Duration.minutes": 60000, "Duration.hours": 3600000, "Duration.days": 86400000}[expr.function]
            return f"({_sql_expr(expr.args[0], enum_values, allow_row_qualifier=allow_row_qualifier)} * {mult})"
        if expr.function == "abs" and len(expr.args) == 1:
            return f"ABS({_sql_expr(expr.args[0], enum_values, allow_row_qualifier=allow_row_qualifier)})"
        if expr.function == "min" and len(expr.args) == 2:
            return (
                f"LEAST({_sql_expr(expr.args[0], enum_values, allow_row_qualifier=allow_row_qualifier)}, "
                f"{_sql_expr(expr.args[1], enum_values, allow_row_qualifier=allow_row_qualifier)})"
            )
        if expr.function == "max" and len(expr.args) == 2:
            return (
                f"GREATEST({_sql_expr(expr.args[0], enum_values, allow_row_qualifier=allow_row_qualifier)}, "
                f"{_sql_expr(expr.args[1], enum_values, allow_row_qualifier=allow_row_qualifier)})"
            )
        if expr.function == "distinct" and len(expr.args) >= 2:
            rendered = [_sql_expr(a, enum_values, allow_row_qualifier=allow_row_qualifier) for a in expr.args]
            pairs = [
                f"({rendered[i]} <> {rendered[j]})"
                for i in range(len(rendered))
                for j in range(i + 1, len(rendered))
            ]
            return f"({' AND '.join(pairs)})"
        hint = ""
        if expr.function.endswith((".is_none", ".is_some", ".unwrap", ".unwrap_or", ".len", ".length")):
            hint = "; hint: use Loom property access (.isNone, .isSome, .unwrap, .length), unwrapOr(opt, default), or str.len(s)"
        raise ValueError(f"unsupported SQL invariant call {expr.function}{hint}")
    if isinstance(expr, BinaryExpr) and expr.op in {
        "+", "-", "*", "/", "%", ">=", "<=", ">", "<", "==", "!=", "&&", "||", "==>"
    }:
        if expr.op == "==>":
            lhs = _sql_expr(expr.left, enum_values, allow_row_qualifier=allow_row_qualifier)
            rhs = _sql_expr(expr.right, enum_values, allow_row_qualifier=allow_row_qualifier)
            return f"((NOT ({lhs})) OR ({rhs}))"
        if expr.op == "%":
            return (
                f"MOD({_sql_expr(expr.left, enum_values, allow_row_qualifier=allow_row_qualifier)}, "
                f"{_sql_expr(expr.right, enum_values, allow_row_qualifier=allow_row_qualifier)})"
            )
        if expr.op in {"==", "!="}:
            left_none = isinstance(expr.left, LiteralExpr) and expr.left.value is None
            right_none = isinstance(expr.right, LiteralExpr) and expr.right.value is None
            if left_none or right_none:
                other = expr.right if left_none else expr.left
                null_op = "IS NULL" if expr.op == "==" else "IS NOT NULL"
                return f"({_sql_expr(other, enum_values, allow_row_qualifier=allow_row_qualifier)} {null_op})"
        op = {"==": "=", "!=": "<>", "&&": "AND", "||": "OR"}.get(expr.op, expr.op)
        return (
            f"({_sql_expr(expr.left, enum_values, allow_row_qualifier=allow_row_qualifier)} {op} "
            f"{_sql_expr(expr.right, enum_values, allow_row_qualifier=allow_row_qualifier)})"
        )
    raise ValueError(f"unsupported SQL invariant expression {type(expr).__name__}")


def _topo_sort_entities(entities: list[Entity]) -> list[Entity]:
    by_name = {e.name: e for e in entities}
    deps: dict[str, list[str]] = {}
    for e in entities:
        d: list[str] = []
        for fld in e.fields:
            t = _unwrap_optional(fld.type_name) or fld.type_name
            if t.startswith("Ref<") and t.endswith(">"):
                target = t[4:-1]
                if target in by_name and target != e.name and target not in d:
                    d.append(target)
        deps[e.name] = d
    ordered: list[Entity] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited or name in visiting:
            return
        visiting.add(name)
        for dep in deps.get(name, []):
            visit(dep)
        visiting.remove(name)
        visited.add(name)
        ordered.append(by_name[name])

    for e in entities:
        visit(e.name)
    return ordered


def _fk_clause(field) -> str:
    t = _unwrap_optional(field.type_name) or field.type_name
    if t.startswith("Ref<") and t.endswith(">"):
        target = t[4:-1]
        return f" REFERENCES {target.lower()}s(id)"
    return ""


def emit_sql(
    system: System, transitions: TransitionProgram | None = None
) -> str:
    if getattr(system, "defs", []):
        import copy
        from skylang.loom.ast.nodes import Program as _Program
        from skylang.loom.ir.transition import inline_defs_in_program

        system = copy.deepcopy(system)
        inline_defs_in_program(_Program(systems=[system]))
    selected = (
        [item for item in transitions.transitions if item.system == system.name]
        if transitions is not None
        else lower_system(system)
    )
    record_names = {r.name for r in getattr(system, "records", [])}
    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    adt_names = {a.name for a in getattr(system, "adts", [])}
    chunks = []
    for entity in _topo_sort_entities(system.entities):
        cols = []
        for field in entity.fields:
            col = _col(field.name)
            sql_t = _sql_type(field.type_name, field.type_args, record_names, refinements, adt_names)
            is_opt = _unwrap_optional(field.type_name) is not None
            suffix = " PRIMARY KEY" if field.name == "id" else ("" if is_opt else " NOT NULL")
            fk = _fk_clause(field)
            cols.append(f"    {col} {sql_t}{suffix}{fk}")
        for check in _checks(entity, refinements, adt_names):
            cols.append(f"    {check}")
        chunks.append(
            "CREATE TABLE {table} (\n{body}\n);".format(
                table=_table_name(entity),
                body=",\n".join(cols),
            )
        )
        table = _table_name(entity)
        for idx_c in getattr(entity, "indexes", []):
            idx_cols = ", ".join(_col(f) for f in idx_c.fields)
            idx_suffix = "_".join(_col(f) for f in idx_c.fields)
            chunks.append(f"CREATE INDEX idx_{table}_{idx_suffix} ON {table} ({idx_cols});")
        entity_enums = {v for f in entity.fields if f.type_name == "Enum" for v in f.type_args}
        for uq in getattr(entity, "uniques", []):
            uq_where = getattr(uq, "where", None)
            if uq_where is None:
                continue
            uq_cols = ", ".join(_col(f) for f in uq.fields)
            uq_suffix = "_".join(_col(f) for f in uq.fields)
            where_sql = _sql_expr(uq_where, entity_enums, allow_row_qualifier=True)
            if where_sql.startswith("(") and where_sql.endswith(")"):
                where_sql = where_sql[1:-1]
            chunks.append(
                f"CREATE UNIQUE INDEX IF NOT EXISTS uq_{table}_{uq_suffix}_partial ON {table} ({uq_cols}) WHERE ({where_sql});"
            )
    if any("ExactlyOnce" in transition.guarantees for transition in selected):
        chunks.append(
            """CREATE TABLE lx_contract_executions (
    contract_name TEXT NOT NULL,
    idempotency_key UUID NOT NULL,
    request_hash CHAR(64) NOT NULL,
    response JSONB,
    http_status INT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (contract_name, idempotency_key),
    CONSTRAINT lx_contract_execution_completed CHECK (
      (response IS NULL AND http_status IS NULL AND completed_at IS NULL)
      OR (response IS NOT NULL AND http_status IS NOT NULL AND completed_at IS NOT NULL)
    )
);"""
        )
    if any(transition.emits for transition in selected):
        chunks.append(
            """CREATE TABLE lx_outbox (
    event_id UUID PRIMARY KEY,
    contract_name TEXT NOT NULL,
    idempotency_key UUID NOT NULL,
    effect_name TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    dispatching_at TIMESTAMPTZ,
    dispatched_at TIMESTAMPTZ,
    locked_by TEXT,
    locked_until TIMESTAMPTZ,
    attempts INT NOT NULL DEFAULT 0,
    UNIQUE (contract_name, idempotency_key, effect_name),
    FOREIGN KEY (contract_name, idempotency_key)
      REFERENCES lx_contract_executions(contract_name, idempotency_key)
);"""
        )
        chunks.append(
            """CREATE TABLE lx_inbox (
    consumer_name TEXT NOT NULL,
    event_id UUID NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer_name, event_id)
);"""
        )
    if getattr(system, "workflows", []):
        chunks.append(
            """CREATE TABLE lx_workflow_runs (
    run_id UUID PRIMARY KEY,
    workflow_name TEXT NOT NULL,
    input_json JSONB NOT NULL,
    status TEXT NOT NULL,
    completed_steps JSONB NOT NULL DEFAULT '[]'::jsonb,
    outcomes JSONB NOT NULL DEFAULT '{}'::jsonb,
    step_results JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_code TEXT,
    locked_by TEXT,
    locked_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);"""
        )
        chunks.append(
            """CREATE TABLE lx_workflow_steps (
    run_id UUID NOT NULL REFERENCES lx_workflow_runs(run_id) ON DELETE CASCADE,
    step_index INT NOT NULL,
    step_name TEXT NOT NULL,
    status TEXT NOT NULL,
    outcome TEXT,
    error_code TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, step_index)
);"""
        )
    return "\n\n".join(chunks) + "\n"


def _sql_migrate_expr(expr, binding: str, enum_values: set[str] | None = None) -> str:
    if isinstance(expr, NameExpr):
        if enum_values and expr.name in enum_values:
            return f"'{expr.name}'"
        return _col(expr.name)
    if isinstance(expr, LiteralExpr):
        if isinstance(expr.value, bool):
            return "TRUE" if expr.value else "FALSE"
        if expr.value is None:
            return "NULL"
        if isinstance(expr.value, str):
            return "'" + expr.value.replace("'", "''") + "'"
        if isinstance(expr.value, Decimal):
            return format(expr.value, "f")
        return str(expr.value)
    if isinstance(expr, UnaryExpr):
        if expr.op == "!":
            return f"(NOT {_sql_migrate_expr(expr.operand, binding, enum_values)})"
        raise ValueError(f"unsupported SQL migration unary operator {expr.op!r}")
    if isinstance(expr, FieldExpr):
        if isinstance(expr.target, NameExpr) and expr.target.name == binding:
            if expr.field in {"isNone", "isSome"}:
                # Note: loop binding itself is a row, not an optional field.
                pass
            return _col(expr.field)
        if expr.field == "isNone":
            return f"({_sql_migrate_expr(expr.target, binding, enum_values)} IS NULL)"
        if expr.field == "isSome":
            return f"({_sql_migrate_expr(expr.target, binding, enum_values)} IS NOT NULL)"
        raise ValueError("unsupported field access in SQL migration expression")
    if isinstance(expr, CallExpr):
        if expr.function == "Clock.now" and not expr.args:
            return "now()"
        if expr.function == "unwrapOr" and len(expr.args) == 2:
            return (
                f"COALESCE({_sql_migrate_expr(expr.args[0], binding, enum_values)}, "
                f"{_sql_migrate_expr(expr.args[1], binding, enum_values)})"
            )
        if expr.function == "some" and len(expr.args) == 1:
            return _sql_migrate_expr(expr.args[0], binding, enum_values)
        raise ValueError(f"unsupported SQL migration call {expr.function}")
    if isinstance(expr, BinaryExpr) and expr.op in {
        "+", "-", "*", "/", "%", ">=", "<=", ">", "<", "==", "!=", "&&", "||", "==>"
    }:
        if expr.op == "==>":
            lhs = _sql_migrate_expr(expr.left, binding, enum_values)
            rhs = _sql_migrate_expr(expr.right, binding, enum_values)
            return f"((NOT ({lhs})) OR ({rhs}))"
        if expr.op == "%":
            return f"MOD({_sql_migrate_expr(expr.left, binding, enum_values)}, {_sql_migrate_expr(expr.right, binding, enum_values)})"
        if expr.op in {"==", "!="}:
            left_none = isinstance(expr.left, LiteralExpr) and expr.left.value is None
            right_none = isinstance(expr.right, LiteralExpr) and expr.right.value is None
            if left_none or right_none:
                other = expr.right if left_none else expr.left
                null_op = "IS NULL" if expr.op == "==" else "IS NOT NULL"
                return f"({_sql_migrate_expr(other, binding, enum_values)} {null_op})"
        op = {"==": "=", "!=": "<>", "&&": "AND", "||": "OR"}.get(expr.op, expr.op)
        return (
            f"({_sql_migrate_expr(expr.left, binding, enum_values)} {op} "
            f"{_sql_migrate_expr(expr.right, binding, enum_values)})"
        )
    raise ValueError(f"unsupported SQL migration expression {type(expr).__name__}")


def _rendered_invariant(inv, enum_values: set[str] | None = None) -> str:
    rendered = _sql_expr(inv.expression, enum_values)
    if rendered.startswith("(") and rendered.endswith(")"):
        rendered = rendered[1:-1]
    return rendered


def emit_transition_sql(program: Program) -> dict[str, str]:
    """Emit transactional PostgreSQL migration DDL for each verified transition."""
    systems = {s.name: s for s in program.systems}
    out: dict[str, str] = {}
    for transition in program.transitions:
        from_sys = systems.get(transition.from_system)
        to_sys = systems.get(transition.to_system)
        if from_sys is None or to_sys is None:
            continue
        entities_from = {e.name: e for e in from_sys.entities}
        entities_to = {e.name: e for e in to_sys.entities}
        records_to = {r.name for r in getattr(to_sys, "records", [])}

        mig_loops: dict[str, list[MigrateForEach]] = {}
        for stmt in transition.body:
            if isinstance(stmt, MigrateForEach):
                mig_loops.setdefault(stmt.entity, []).append(stmt)

        stmts: list[str] = ["BEGIN;"]

        # Create newly introduced tables in target schema.
        for ent_to in to_sys.entities:
            if ent_to.name in entities_from:
                continue
            cols = []
            for field in ent_to.fields:
                col = _col(field.name)
                sql_t = _sql_type(field.type_name, field.type_args, records_to)
                is_opt = _unwrap_optional(field.type_name) is not None
                suffix = " PRIMARY KEY" if field.name == "id" else ("" if is_opt else " NOT NULL")
                cols.append(f"    {col} {sql_t}{suffix}")
            for check in _checks(ent_to):
                cols.append(f"    {check}")
            stmts.append(
                "CREATE TABLE IF NOT EXISTS {table} (\n{body}\n);".format(
                    table=_table_name(ent_to),
                    body=",\n".join(cols),
                )
            )

        # Diff surviving entities, apply backfills, harden constraints.
        for ent_to in to_sys.entities:
            ent_from = entities_from.get(ent_to.name)
            if ent_from is None:
                continue
            tbl = _table_name(ent_to)
            ent_enums = {v for f in list(ent_from.fields) + list(ent_to.fields) if f.type_name == "Enum" for v in f.type_args}
            from_invs = {inv.name: _rendered_invariant(inv, ent_enums) for inv in ent_from.invariants if getattr(inv, "scope", None) is None}
            to_invs = {inv.name: _rendered_invariant(inv, ent_enums) for inv in ent_to.invariants if getattr(inv, "scope", None) is None}
            from_fields = {f.name for f in ent_from.fields}

            for inv_name, expr_sql in from_invs.items():
                if inv_name not in to_invs or to_invs[inv_name] != expr_sql:
                    stmts.append(
                        f"ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {_col(inv_name)};"
                    )

            added_not_null: list[str] = []
            added_checks: list[str] = []
            for field in ent_to.fields:
                if field.name not in from_fields:
                    col = _col(field.name)
                    sql_t = _sql_type(field.type_name, field.type_args, records_to)
                    fk = _fk_clause(field)
                    stmts.append(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {col} {sql_t}{fk};")
                    if _unwrap_optional(field.type_name) is None and field.name != "id":
                        added_not_null.append(col)
                    if field.type_name == "Enum" and field.type_args:
                        vals = ", ".join(f"'{v}'" for v in field.type_args)
                        added_checks.append(f"CHECK ({col} IN ({vals}))")
                    list_info = _unwrap_list(field.type_name)
                    if list_info is not None:
                        _elem, bound = list_info
                        added_checks.append(
                            f"CHECK (jsonb_typeof({col}) = 'array' AND jsonb_array_length({col}) <= {bound})"
                        )

            for loop in mig_loops.get(ent_to.name, []):
                sets: list[str] = []
                for body_stmt in loop.body:
                    if isinstance(body_stmt, MigrateAssign):
                        col = _col(body_stmt.field)
                        rhs = _sql_migrate_expr(body_stmt.value, loop.binding, ent_enums)
                        if body_stmt.op == "=":
                            sets.append(f"{col} = {rhs}")
                        elif body_stmt.op == "+=":
                            sets.append(f"{col} = {col} + {rhs}")
                        elif body_stmt.op == "-=":
                            sets.append(f"{col} = {col} - {rhs}")
                if sets:
                    stmts.append(f"UPDATE {tbl} SET {', '.join(sets)};")

            for col in added_not_null:
                stmts.append(f"ALTER TABLE {tbl} ALTER COLUMN {col} SET NOT NULL;")

            for chk in added_checks:
                stmts.append(f"ALTER TABLE {tbl} ADD {chk};")

            for inv_name, expr_sql in to_invs.items():
                if inv_name not in from_invs or from_invs[inv_name] != expr_sql:
                    stmts.append(
                        f"ALTER TABLE {tbl} ADD CONSTRAINT {_col(inv_name)} CHECK ({expr_sql});"
                    )

        stmts.append("COMMIT;")
        out[transition.name] = "\n".join(stmts) + "\n"
    return out
