//! Zero-dependency PostgreSQL 16 DDL and transition migration emitter.
//!
//! Port of `src/skylang/loom/emitters/sql.py`, targeting byte-for-byte parity
//! on all valid Loom schemas, constraints, partial unique indexes, system tables,
//! and transactional `transition` migrations.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{Entity, Expr, Invariant, MigrateStmt, Program, Refinement, Stmt, System};

use super::{
    inline_defs_in_system, snake_col, split_type_head_and_args, table_name, unwrap_list,
    unwrap_map, unwrap_optional, unwrap_ref,
};

pub(crate) fn strip_outer_parens(s: &str) -> &str {
    if let Some(inner) = s.strip_prefix('(').and_then(|x| x.strip_suffix(')')) {
        inner
    } else {
        s
    }
}

pub(crate) fn sql_type<'a>(
    type_name: &'a str,
    record_names: &BTreeSet<String>,
    refinements: &'a BTreeMap<String, Refinement>,
    adt_names: &BTreeSet<String>,
) -> &'static str {
    let (head, _) = split_type_head_and_args(type_name);
    if let Some(rf) = refinements.get(head) {
        return sql_type(&rf.base_type, record_names, refinements, adt_names);
    }
    if let Some(opt_inner) = unwrap_optional(type_name) {
        return sql_type(opt_inner, record_names, refinements, adt_names);
    }
    if unwrap_ref(type_name).is_some() {
        return "UUID";
    }
    if unwrap_list(type_name).is_some() || unwrap_map(type_name).is_some() {
        return "JSONB";
    }
    if adt_names.contains(head) || record_names.contains(head) {
        return "JSONB";
    }
    match head {
        "UUID" => "UUID",
        "String" | "Email" => "VARCHAR(255)",
        "Text" => "TEXT",
        "Int" => "INT",
        "Quantity" => "NUMERIC(16,0)",
        "Currency" => "NUMERIC(12,2)",
        "Bool" => "BOOLEAN",
        "Timestamp" => "TIMESTAMPTZ",
        "Enum" => "VARCHAR(50)",
        _ => "TEXT",
    }
}

fn subst_self_expr(expr: &Expr, replacement: &str) -> Expr {
    match expr {
        Expr::Name(n) if n == "self" => Expr::Name(replacement.to_string()),
        Expr::Unary(op, inner) => Expr::Unary(op.clone(), Box::new(subst_self_expr(inner, replacement))),
        Expr::Binary(l, op, r) => Expr::Binary(
            Box::new(subst_self_expr(l, replacement)),
            op.clone(),
            Box::new(subst_self_expr(r, replacement)),
        ),
        Expr::Field(target, f) => Expr::Field(Box::new(subst_self_expr(target, replacement)), f.clone()),
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => Expr::IfExpr {
            condition: Box::new(subst_self_expr(condition, replacement)),
            then_expr: Box::new(subst_self_expr(then_expr, replacement)),
            else_expr: Box::new(subst_self_expr(else_expr, replacement)),
        },
        Expr::Call(func, args) => Expr::Call(
            func.clone(),
            args.iter().map(|a| subst_self_expr(a, replacement)).collect(),
        ),
        other => other.clone(),
    }
}

pub fn sql_expr(
    expr: &Expr,
    enum_values: &BTreeSet<String>,
    allow_row_qualifier: bool,
) -> Result<String, String> {
    match expr {
        Expr::Name(n) => {
            if enum_values.contains(n) {
                Ok(format!("'{n}'"))
            } else {
                Ok(snake_col(n))
            }
        }
        Expr::BoolLit(b) => Ok(if *b { "TRUE" } else { "FALSE" }.to_string()),
        Expr::NullLit => Ok("NULL".to_string()),
        Expr::StrLit(s) => Ok(format!("'{}'", s.replace('\'', "''"))),
        Expr::DecimalLit(d) => Ok(d.clone()),
        Expr::IntLit(i) => Ok(i.to_string()),
        Expr::Unary(op, inner) => match op.as_str() {
            "!" | "not" => Ok(format!("(NOT {})", sql_expr(inner, enum_values, allow_row_qualifier)?)),
            "-" => Ok(format!("(-{})", sql_expr(inner, enum_values, allow_row_qualifier)?)),
            _ => Err(format!("unsupported SQL unary operator '{op}'")),
        },
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => Ok(format!(
            "(CASE WHEN {} THEN {} ELSE {} END)",
            sql_expr(condition, enum_values, allow_row_qualifier)?,
            sql_expr(then_expr, enum_values, allow_row_qualifier)?,
            sql_expr(else_expr, enum_values, allow_row_qualifier)?
        )),
        Expr::Field(target, f) => {
            if allow_row_qualifier && matches!(target.as_ref(), Expr::Name(n) if n == "row") {
                return Ok(snake_col(f));
            }
            if f == "isNone" || f == "isSome" {
                let null_sql = if f == "isNone" { "IS NULL" } else { "IS NOT NULL" };
                if let Expr::Name(n) = target.as_ref() {
                    return Ok(format!("({} {null_sql})", snake_col(n)));
                }
                if allow_row_qualifier {
                    if let Expr::Field(inner_target, inner_field) = target.as_ref() {
                        if matches!(inner_target.as_ref(), Expr::Name(n) if n == "row") {
                            return Ok(format!("({} {null_sql})", snake_col(inner_field)));
                        }
                    }
                }
            }
            Err("qualified fields are not valid in entity CHECK constraints".to_string())
        }
        Expr::Call(func, args) => {
            match (func.as_str(), args.as_slice()) {
                ("unwrapOr", [a, b]) => Ok(format!(
                    "COALESCE({}, {})",
                    sql_expr(a, enum_values, allow_row_qualifier)?,
                    sql_expr(b, enum_values, allow_row_qualifier)?
                )),
                ("str.len", [a]) => Ok(format!(
                    "char_length({})",
                    sql_expr(a, enum_values, allow_row_qualifier)?
                )),
                ("Duration.seconds", [a]) => Ok(format!(
                    "({} * 1000)",
                    sql_expr(a, enum_values, allow_row_qualifier)?
                )),
                ("Duration.minutes", [a]) => Ok(format!(
                    "({} * 60000)",
                    sql_expr(a, enum_values, allow_row_qualifier)?
                )),
                ("Duration.hours", [a]) => Ok(format!(
                    "({} * 3600000)",
                    sql_expr(a, enum_values, allow_row_qualifier)?
                )),
                ("Duration.days", [a]) => Ok(format!(
                    "({} * 86400000)",
                    sql_expr(a, enum_values, allow_row_qualifier)?
                )),
                ("abs", [a]) => Ok(format!(
                    "ABS({})",
                    sql_expr(a, enum_values, allow_row_qualifier)?
                )),
                ("min", [a, b]) => Ok(format!(
                    "LEAST({}, {})",
                    sql_expr(a, enum_values, allow_row_qualifier)?,
                    sql_expr(b, enum_values, allow_row_qualifier)?
                )),
                ("max", [a, b]) => Ok(format!(
                    "GREATEST({}, {})",
                    sql_expr(a, enum_values, allow_row_qualifier)?,
                    sql_expr(b, enum_values, allow_row_qualifier)?
                )),
                ("distinct", slice) if slice.len() >= 2 => {
                    let rendered: Vec<String> = slice
                        .iter()
                        .map(|a| sql_expr(a, enum_values, allow_row_qualifier))
                        .collect::<Result<_, _>>()?;
                    let mut pairs = Vec::new();
                    for i in 0..rendered.len() {
                        for j in (i + 1)..rendered.len() {
                            pairs.push(format!("({} <> {})", rendered[i], rendered[j]));
                        }
                    }
                    Ok(format!("({})", pairs.join(" AND ")))
                }
                _ => {
                    let hint = if func.ends_with(".is_none")
                        || func.ends_with(".is_some")
                        || func.ends_with(".unwrap")
                        || func.ends_with(".unwrap_or")
                        || func.ends_with(".len")
                        || func.ends_with(".length")
                    {
                        "; hint: use Loom property access (.isNone, .isSome, .unwrap, .length), unwrapOr(opt, default), or str.len(s)"
                    } else {
                        ""
                    };
                    Err(format!("unsupported SQL invariant call {func}{hint}"))
                }
            }
        }
        Expr::Binary(left, op, right) => {
            let sql_op = match op.as_str() {
                "==>" => {
                    let lhs = sql_expr(left, enum_values, allow_row_qualifier)?;
                    let rhs = sql_expr(right, enum_values, allow_row_qualifier)?;
                    return Ok(format!("((NOT ({lhs})) OR ({rhs}))"));
                }
                "%" => {
                    let lhs = sql_expr(left, enum_values, allow_row_qualifier)?;
                    let rhs = sql_expr(right, enum_values, allow_row_qualifier)?;
                    return Ok(format!("MOD({lhs}, {rhs})"));
                }
                "==" | "!=" => {
                    let left_none = matches!(left.as_ref(), Expr::NullLit);
                    let right_none = matches!(right.as_ref(), Expr::NullLit);
                    if left_none || right_none {
                        let other = if left_none { right } else { left };
                        let null_op = if op == "==" { "IS NULL" } else { "IS NOT NULL" };
                        return Ok(format!(
                            "({} {null_op})",
                            sql_expr(other, enum_values, allow_row_qualifier)?
                        ));
                    }
                    if op == "==" { "=" } else { "<>" }
                }
                "&&" | "and" => "AND",
                "||" | "or" => "OR",
                "+" | "-" | "*" | "/" | ">=" | "<=" | ">" | "<" => op.as_str(),
                other => return Err(format!("unsupported SQL binary operator '{other}'")),
            };
            Ok(format!(
                "({} {sql_op} {})",
                sql_expr(left, enum_values, allow_row_qualifier)?,
                sql_expr(right, enum_values, allow_row_qualifier)?
            ))
        }
        other => Err(format!("unsupported SQL invariant expression {other:?}")),
    }
}

pub(crate) fn entity_enum_values(entity: &Entity) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    for f in &entity.fields {
        let (head, args) = split_type_head_and_args(&f.type_name);
        if head == "Enum" {
            for a in args {
                out.insert(a.to_string());
            }
        }
    }
    out
}

fn checks(
    entity: &Entity,
    refinements: &BTreeMap<String, Refinement>,
    adt_names: &BTreeSet<String>,
) -> Result<Vec<String>, String> {
    let mut out = Vec::new();
    let entity_enums = entity_enum_values(entity);
    for inv in &entity.invariants {
        if inv.scope.is_some() {
            continue;
        }
        let rendered = sql_expr(&inv.expr, &entity_enums, false)?;
        out.push(format!(
            "CONSTRAINT {} CHECK ({})",
            snake_col(&inv.name),
            strip_outer_parens(&rendered)
        ));
    }
    for field in &entity.fields {
        let (head, args) = split_type_head_and_args(&field.type_name);
        if head == "Enum" && !args.is_empty() {
            let vals: Vec<String> = args.iter().map(|v| format!("'{v}'")).collect();
            out.push(format!("CHECK ({} IN ({}))", snake_col(&field.name), vals.join(", ")));
        }
        let opt_inner = unwrap_optional(&field.type_name);
        let ref_key = if let Some(inner) = opt_inner {
            if refinements.contains_key(inner) {
                Some(inner)
            } else {
                None
            }
        } else if refinements.contains_key(head) {
            Some(head)
        } else {
            None
        };
        if let Some(rk) = ref_key {
            let rf = &refinements[rk];
            let subst = subst_self_expr(&rf.predicate, &field.name);
            let mut pred_sql = sql_expr(&subst, &entity_enums, false)?;
            let stripped = strip_outer_parens(&pred_sql).to_string();
            let col = snake_col(&field.name);
            pred_sql = if opt_inner.is_some() {
                format!("({col} IS NULL OR ({stripped}))")
            } else {
                stripped
            };
            out.push(format!(
                "CONSTRAINT {col}_{} CHECK ({pred_sql})",
                snake_col(&rf.name)
            ));
        }
        if let Some((_, bound)) = unwrap_list(&field.type_name) {
            let col = snake_col(&field.name);
            out.push(format!(
                "CHECK (jsonb_typeof({col}) = 'array' AND jsonb_array_length({col}) <= {bound})"
            ));
        }
        if unwrap_map(&field.type_name).is_some() {
            let col = snake_col(&field.name);
            out.push(format!("CHECK (jsonb_typeof({col}) = 'object')"));
        }
        if adt_names.contains(head) {
            let col = snake_col(&field.name);
            out.push(format!("CHECK (jsonb_typeof({col}) = 'object' AND {col} ? 'tag')"));
        }
    }
    for uq in &entity.uniques {
        if uq.where_expr.is_some() {
            continue;
        }
        let cols: Vec<String> = uq.fields.iter().map(|f| snake_col(f)).collect();
        out.push(format!("UNIQUE ({})", cols.join(", ")));
    }
    Ok(out)
}

pub(crate) fn fk_clause(field_type: &str) -> String {
    let inner = unwrap_optional(field_type).unwrap_or(field_type);
    if let Some(target) = unwrap_ref(inner) {
        format!(" REFERENCES {}(id)", table_name(target))
    } else {
        String::new()
    }
}

fn topo_sort_entities(entities: &[Entity]) -> Vec<&Entity> {
    let by_name: BTreeMap<&str, &Entity> = entities.iter().map(|e| (e.name.as_str(), e)).collect();
    let mut deps: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    for e in entities {
        let mut d: Vec<&str> = Vec::new();
        for fld in &e.fields {
            let t = unwrap_optional(&fld.type_name).unwrap_or(&fld.type_name);
            if let Some(target) = unwrap_ref(t) {
                if by_name.contains_key(target) && target != e.name && !d.contains(&target) {
                    d.push(target);
                }
            }
        }
        deps.insert(e.name.as_str(), d);
    }
    let mut ordered: Vec<&Entity> = Vec::with_capacity(entities.len());
    let mut visiting: BTreeSet<&str> = BTreeSet::new();
    let mut visited: BTreeSet<&str> = BTreeSet::new();

    fn visit<'a>(
        name: &'a str,
        by_name: &BTreeMap<&'a str, &'a Entity>,
        deps: &BTreeMap<&'a str, Vec<&'a str>>,
        visiting: &mut BTreeSet<&'a str>,
        visited: &mut BTreeSet<&'a str>,
        ordered: &mut Vec<&'a Entity>,
    ) {
        if visited.contains(name) || visiting.contains(name) {
            return;
        }
        visiting.insert(name);
        if let Some(ds) = deps.get(name) {
            for dep in ds {
                visit(dep, by_name, deps, visiting, visited, ordered);
            }
        }
        visiting.remove(name);
        visited.insert(name);
        if let Some(ent) = by_name.get(name) {
            ordered.push(*ent);
        }
    }

    for e in entities {
        visit(e.name.as_str(), &by_name, &deps, &mut visiting, &mut visited, &mut ordered);
    }
    ordered
}

fn stmts_contain_emit(stmts: &[Stmt]) -> bool {
    stmts.iter().any(|st| match st {
        Stmt::Emit { .. } => true,
        Stmt::If {
            then_body,
            else_body,
            ..
        } => stmts_contain_emit(then_body) || stmts_contain_emit(else_body),
        Stmt::For { body, .. } | Stmt::While { body, .. } => stmts_contain_emit(body),
        _ => false,
    })
}

/// Emit PostgreSQL 16 DDL for one system (matches `src/skylang/loom/emitters/sql.py::emit_sql`).
pub fn emit_sql(system: &System) -> Result<String, String> {
    let owned;
    let sys = if !system.defs.is_empty() {
        let mut cloned = system.clone();
        inline_defs_in_system(&mut cloned);
        owned = cloned;
        &owned
    } else {
        system
    };
    let record_names: BTreeSet<String> = sys.records.iter().map(|r| r.name.clone()).collect();
    let refinements: BTreeMap<String, Refinement> = sys
        .refinements
        .iter()
        .map(|r| (r.name.clone(), r.clone()))
        .collect();
    let adt_names: BTreeSet<String> = sys.adts.iter().map(|a| a.name.clone()).collect();

    let mut chunks: Vec<String> = Vec::new();
    for entity in topo_sort_entities(&sys.entities) {
        let mut cols: Vec<String> = Vec::new();
        for field in &entity.fields {
            let col = snake_col(&field.name);
            let sql_t = sql_type(&field.type_name, &record_names, &refinements, &adt_names);
            let is_opt = unwrap_optional(&field.type_name).is_some();
            let suffix = if field.name == "id" {
                " PRIMARY KEY"
            } else if is_opt {
                ""
            } else {
                " NOT NULL"
            };
            let fk = fk_clause(&field.type_name);
            cols.push(format!("    {col} {sql_t}{suffix}{fk}"));
        }
        for chk in checks(entity, &refinements, &adt_names)? {
            cols.push(format!("    {chk}"));
        }
        let table = table_name(&entity.name);
        chunks.push(format!("CREATE TABLE {table} (\n{}\n);", cols.join(",\n")));

        for idx_c in &entity.indexes {
            let idx_cols: Vec<String> = idx_c.iter().map(|f| snake_col(f)).collect();
            let idx_suffix = idx_cols.join("_");
            chunks.push(format!(
                "CREATE INDEX idx_{table}_{idx_suffix} ON {table} ({});",
                idx_cols.join(", ")
            ));
        }
        let entity_enums = entity_enum_values(entity);
        for uq in &entity.uniques {
            let Some(ref uq_where) = uq.where_expr else {
                continue;
            };
            let uq_cols: Vec<String> = uq.fields.iter().map(|f| snake_col(f)).collect();
            let uq_suffix = uq_cols.join("_");
            let where_sql = sql_expr(uq_where, &entity_enums, true)?;
            chunks.push(format!(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_{table}_{uq_suffix}_partial ON {table} ({}) WHERE ({});",
                uq_cols.join(", "),
                strip_outer_parens(&where_sql)
            ));
        }
    }

    let has_emit = sys.contracts.iter().any(|c| stmts_contain_emit(&c.body));
    let has_contract_executions = has_emit
        || sys.contracts.iter().any(|c| {
            c.idempotency.is_some()
                || c.guarantees
                    .iter()
                    .any(|g| matches!(g.as_str(), "ExactlyOnce" | "Idempotent"))
        });
    if has_contract_executions {
        chunks.push(
            "CREATE TABLE lx_contract_executions (\n    contract_name TEXT NOT NULL,\n    idempotency_key UUID NOT NULL,\n    request_hash CHAR(64) NOT NULL,\n    response JSONB,\n    http_status INT,\n    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n    completed_at TIMESTAMPTZ,\n    PRIMARY KEY (contract_name, idempotency_key),\n    CONSTRAINT lx_contract_execution_completed CHECK (\n      (response IS NULL AND http_status IS NULL AND completed_at IS NULL)\n      OR (response IS NOT NULL AND http_status IS NOT NULL AND completed_at IS NOT NULL)\n    )\n);".to_string(),
        );
    }
    if has_emit {
        chunks.push(
            "CREATE TABLE lx_outbox (\n    event_id UUID PRIMARY KEY,\n    contract_name TEXT NOT NULL,\n    idempotency_key UUID NOT NULL,\n    effect_name TEXT NOT NULL,\n    payload JSONB NOT NULL,\n    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n    dispatching_at TIMESTAMPTZ,\n    dispatched_at TIMESTAMPTZ,\n    locked_by TEXT,\n    locked_until TIMESTAMPTZ,\n    attempts INT NOT NULL DEFAULT 0,\n    UNIQUE (contract_name, idempotency_key, effect_name),\n    FOREIGN KEY (contract_name, idempotency_key)\n      REFERENCES lx_contract_executions(contract_name, idempotency_key)\n);".to_string(),
        );
        chunks.push(
            "CREATE TABLE lx_inbox (\n    consumer_name TEXT NOT NULL,\n    event_id UUID NOT NULL,\n    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n    PRIMARY KEY (consumer_name, event_id)\n);".to_string(),
        );
    }
    if !sys.workflows.is_empty() {
        chunks.push(
            "CREATE TABLE lx_workflow_runs (\n    run_id UUID PRIMARY KEY,\n    workflow_name TEXT NOT NULL,\n    input_json JSONB NOT NULL,\n    status TEXT NOT NULL,\n    completed_steps JSONB NOT NULL DEFAULT '[]'::jsonb,\n    outcomes JSONB NOT NULL DEFAULT '{}'::jsonb,\n    step_results JSONB NOT NULL DEFAULT '{}'::jsonb,\n    error_code TEXT,\n    locked_by TEXT,\n    locked_until TIMESTAMPTZ,\n    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()\n);".to_string(),
        );
        chunks.push(
            "CREATE TABLE lx_workflow_steps (\n    run_id UUID NOT NULL REFERENCES lx_workflow_runs(run_id) ON DELETE CASCADE,\n    step_index INT NOT NULL,\n    step_name TEXT NOT NULL,\n    status TEXT NOT NULL,\n    outcome TEXT,\n    error_code TEXT,\n    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n    PRIMARY KEY (run_id, step_index)\n);".to_string(),
        );
    }

    Ok(format!("{}\n", chunks.join("\n\n")))
}

fn sql_migrate_expr(
    expr: &Expr,
    binding: &str,
    enum_values: &BTreeSet<String>,
) -> Result<String, String> {
    match expr {
        Expr::Name(n) => {
            if enum_values.contains(n) {
                Ok(format!("'{n}'"))
            } else {
                Ok(snake_col(n))
            }
        }
        Expr::BoolLit(b) => Ok(if *b { "TRUE" } else { "FALSE" }.to_string()),
        Expr::NullLit => Ok("NULL".to_string()),
        Expr::StrLit(s) => Ok(format!("'{}'", s.replace('\'', "''"))),
        Expr::DecimalLit(d) => Ok(d.clone()),
        Expr::IntLit(i) => Ok(i.to_string()),
        Expr::Unary(op, inner) => {
            if op == "!" || op == "not" {
                Ok(format!("(NOT {})", sql_migrate_expr(inner, binding, enum_values)?))
            } else {
                Err(format!("unsupported SQL migration unary operator '{op}'"))
            }
        }
        Expr::Field(target, f) => {
            if matches!(target.as_ref(), Expr::Name(n) if n == binding) {
                return Ok(snake_col(f));
            }
            if f == "isNone" {
                return Ok(format!("({} IS NULL)", sql_migrate_expr(target, binding, enum_values)?));
            }
            if f == "isSome" {
                return Ok(format!(
                    "({} IS NOT NULL)",
                    sql_migrate_expr(target, binding, enum_values)?
                ));
            }
            Err("unsupported field access in SQL migration expression".to_string())
        }
        Expr::Call(func, args) => match (func.as_str(), args.as_slice()) {
            ("Clock.now", []) => Ok("now()".to_string()),
            ("unwrapOr", [a, b]) => Ok(format!(
                "COALESCE({}, {})",
                sql_migrate_expr(a, binding, enum_values)?,
                sql_migrate_expr(b, binding, enum_values)?
            )),
            ("some", [a]) => sql_migrate_expr(a, binding, enum_values),
            _ => Err(format!("unsupported SQL migration call {func}")),
        },
        Expr::Binary(left, op, right) => {
            let sql_op = match op.as_str() {
                "==>" => {
                    let lhs = sql_migrate_expr(left, binding, enum_values)?;
                    let rhs = sql_migrate_expr(right, binding, enum_values)?;
                    return Ok(format!("((NOT ({lhs})) OR ({rhs}))"));
                }
                "%" => {
                    let lhs = sql_migrate_expr(left, binding, enum_values)?;
                    let rhs = sql_migrate_expr(right, binding, enum_values)?;
                    return Ok(format!("MOD({lhs}, {rhs})"));
                }
                "==" | "!=" => {
                    let left_none = matches!(left.as_ref(), Expr::NullLit);
                    let right_none = matches!(right.as_ref(), Expr::NullLit);
                    if left_none || right_none {
                        let other = if left_none { right } else { left };
                        let null_op = if op == "==" { "IS NULL" } else { "IS NOT NULL" };
                        return Ok(format!(
                            "({} {null_op})",
                            sql_migrate_expr(other, binding, enum_values)?
                        ));
                    }
                    if op == "==" { "=" } else { "<>" }
                }
                "&&" | "and" => "AND",
                "||" | "or" => "OR",
                "+" | "-" | "*" | "/" | ">=" | "<=" | ">" | "<" => op.as_str(),
                other => return Err(format!("unsupported SQL migration binary operator '{other}'")),
            };
            Ok(format!(
                "({} {sql_op} {})",
                sql_migrate_expr(left, binding, enum_values)?,
                sql_migrate_expr(right, binding, enum_values)?
            ))
        }
        other => Err(format!("unsupported SQL migration expression {other:?}")),
    }
}

pub(crate) fn rendered_invariant(inv: &Invariant, enum_values: &BTreeSet<String>) -> Result<String, String> {
    let rendered = sql_expr(&inv.expr, enum_values, false)?;
    Ok(strip_outer_parens(&rendered).to_string())
}

/// Emit transactional PostgreSQL migration DDL for each `transition` declaration.
pub fn emit_transition_sql(program: &Program) -> Result<BTreeMap<String, String>, String> {
    let owned_prog;
    let prog = if program.systems.iter().any(|s| !s.defs.is_empty()) {
        let mut cloned = program.clone();
        super::inline_defs_in_program(&mut cloned);
        owned_prog = cloned;
        &owned_prog
    } else {
        program
    };
    let systems: BTreeMap<&str, &System> = prog
        .systems
        .iter()
        .map(|s| (s.name.as_str(), s))
        .collect();
    let empty_refs: BTreeMap<String, Refinement> = BTreeMap::new();
    let empty_adts: BTreeSet<String> = BTreeSet::new();
    let mut out = BTreeMap::new();

    for transition in &prog.transitions {
        let (Some(from_sys), Some(to_sys)) = (
            systems.get(transition.from_system.as_str()),
            systems.get(transition.to_system.as_str()),
        ) else {
            continue;
        };
        let entities_from: BTreeMap<&str, &Entity> = from_sys
            .entities
            .iter()
            .map(|e| (e.name.as_str(), e))
            .collect();
        let records_to: BTreeSet<String> = to_sys.records.iter().map(|r| r.name.clone()).collect();

        let mut mig_loops: BTreeMap<&str, Vec<(&str, &[MigrateStmt])>> = BTreeMap::new();
        for stmt in &transition.body {
            if let MigrateStmt::ForEach {
                entity,
                binding,
                body,
                ..
            } = stmt
            {
                mig_loops
                    .entry(entity.as_str())
                    .or_default()
                    .push((binding.as_str(), body.as_slice()));
            }
        }

        let mut stmts: Vec<String> = vec!["BEGIN;".to_string()];

        for ent_to in &to_sys.entities {
            if entities_from.contains_key(ent_to.name.as_str()) {
                continue;
            }
            let mut cols: Vec<String> = Vec::new();
            for field in &ent_to.fields {
                let col = snake_col(&field.name);
                let sql_t = sql_type(&field.type_name, &records_to, &empty_refs, &empty_adts);
                let is_opt = unwrap_optional(&field.type_name).is_some();
                let suffix = if field.name == "id" {
                    " PRIMARY KEY"
                } else if is_opt {
                    ""
                } else {
                    " NOT NULL"
                };
                cols.push(format!("    {col} {sql_t}{suffix}"));
            }
            for chk in checks(ent_to, &empty_refs, &empty_adts)? {
                cols.push(format!("    {chk}"));
            }
            stmts.push(format!(
                "CREATE TABLE IF NOT EXISTS {} (\n{}\n);",
                table_name(&ent_to.name),
                cols.join(",\n")
            ));
        }

        for ent_to in &to_sys.entities {
            let Some(ent_from) = entities_from.get(ent_to.name.as_str()) else {
                continue;
            };
            let tbl = table_name(&ent_to.name);
            let mut ent_enums = entity_enum_values(ent_from);
            ent_enums.extend(entity_enum_values(ent_to));

            let mut from_invs: Vec<(&str, String)> = Vec::new();
            let mut from_inv_map: BTreeMap<&str, String> = BTreeMap::new();
            for inv in &ent_from.invariants {
                if inv.scope.is_none() {
                    let r = rendered_invariant(inv, &ent_enums)?;
                    from_inv_map.insert(inv.name.as_str(), r.clone());
                    from_invs.push((inv.name.as_str(), r));
                }
            }
            let mut to_invs: Vec<(&str, String)> = Vec::new();
            let mut to_inv_map: BTreeMap<&str, String> = BTreeMap::new();
            for inv in &ent_to.invariants {
                if inv.scope.is_none() {
                    let r = rendered_invariant(inv, &ent_enums)?;
                    to_inv_map.insert(inv.name.as_str(), r.clone());
                    to_invs.push((inv.name.as_str(), r));
                }
            }
            let from_fields: BTreeSet<&str> =
                ent_from.fields.iter().map(|f| f.name.as_str()).collect();

            for (inv_name, expr_sql) in &from_invs {
                if to_inv_map.get(inv_name) != Some(expr_sql) {
                    stmts.push(format!(
                        "ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {};",
                        snake_col(inv_name)
                    ));
                }
            }

            let mut added_not_null: Vec<String> = Vec::new();
            let mut added_checks: Vec<String> = Vec::new();
            for field in &ent_to.fields {
                if !from_fields.contains(field.name.as_str()) {
                    let col = snake_col(&field.name);
                    let sql_t = sql_type(&field.type_name, &records_to, &empty_refs, &empty_adts);
                    let fk = fk_clause(&field.type_name);
                    stmts.push(format!(
                        "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {col} {sql_t}{fk};"
                    ));
                    if unwrap_optional(&field.type_name).is_none() && field.name != "id" {
                        added_not_null.push(col.clone());
                    }
                    let (head, args) = split_type_head_and_args(&field.type_name);
                    if head == "Enum" && !args.is_empty() {
                        let vals: Vec<String> = args.iter().map(|v| format!("'{v}'")).collect();
                        added_checks.push(format!("CHECK ({col} IN ({}))", vals.join(", ")));
                    }
                    if let Some((_, bound)) = unwrap_list(&field.type_name) {
                        added_checks.push(format!(
                            "CHECK (jsonb_typeof({col}) = 'array' AND jsonb_array_length({col}) <= {bound})"
                        ));
                    }
                }
            }

            if let Some(loops) = mig_loops.get(ent_to.name.as_str()) {
                for (binding, body) in loops {
                    let mut sets: Vec<String> = Vec::new();
                    for body_stmt in *body {
                        if let MigrateStmt::Assign {
                            field, op, value, ..
                        } = body_stmt
                        {
                            let col = snake_col(field);
                            let rhs = sql_migrate_expr(value, binding, &ent_enums)?;
                            match op.as_str() {
                                "=" => sets.push(format!("{col} = {rhs}")),
                                "+=" => sets.push(format!("{col} = {col} + {rhs}")),
                                "-=" => sets.push(format!("{col} = {col} - {rhs}")),
                                _ => {}
                            }
                        }
                    }
                    if !sets.is_empty() {
                        stmts.push(format!("UPDATE {tbl} SET {};", sets.join(", ")));
                    }
                }
            }

            for col in added_not_null {
                stmts.push(format!("ALTER TABLE {tbl} ALTER COLUMN {col} SET NOT NULL;"));
            }
            for chk in added_checks {
                stmts.push(format!("ALTER TABLE {tbl} ADD {chk};"));
            }
            for (inv_name, expr_sql) in &to_invs {
                if from_inv_map.get(inv_name) != Some(expr_sql) {
                    stmts.push(format!(
                        "ALTER TABLE {tbl} ADD CONSTRAINT {} CHECK ({expr_sql});",
                        snake_col(inv_name)
                    ));
                }
            }
        }

        stmts.push("COMMIT;".to_string());
        out.insert(transition.name.clone(), format!("{}\n", stmts.join("\n")));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parser::parse_source;

    #[test]
    fn idempotent_contract_emits_lx_contract_executions_table() {
        let src = r#"
system IdemLedger {
  entity Account {
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Account>
  contract Transfer(fromId: UUID, toId: UUID, amount: Quantity) {
    guarantee: Atomic, Idempotent
    onExecute {
      src = Db.get(Account, fromId) else reject("NO_SRC")
      dst = Db.get(Account, toId) else reject("NO_DST")
      ensure src.balance >= amount else reject("INSUFFICIENT_FUNDS")
      src.balance = src.balance - amount
      dst.balance = dst.balance + amount
      Db.save(src)
      Db.save(dst)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse");
        let sql = emit_sql(&prog.systems[0]).expect("emit_sql");
        assert!(
            sql.contains("CREATE TABLE lx_contract_executions ("),
            "{sql}"
        );
    }
}
