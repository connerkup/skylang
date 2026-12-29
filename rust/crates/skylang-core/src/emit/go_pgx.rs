//! Zero-dependency, Wasm-safe Go (stdlib `net/http` + `pgx/v5` + PostgreSQL 16) emitter (`--target go`).
//!
//! Pure string generation with zero filesystem or process dependencies.
//! Emits a self-contained Go 1.22+ module preserving SkyLang's PostgreSQL 16
//! row locking, deadlock-free ordering, idempotency, atomic outbox emits,
//! runtime policy and state-transition enforcement, parameterized queries with
//! cursor pagination, aggregates, and policy-checked FK joins, `for`/`while`
//! loops with iteration bounds, SSE seams, polyglot fabric dispatch, durable
//! workflows with retries and reverse compensation, cron triggers, observability
//! (`/livez`, `/readyz`, `/metrics`, `traceparent`), fixed-point currency
//! arithmetic, and pure-stdlib HS256 JWT verification.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{
    Contract, Entity, Expr, FabricDecl, Field, Pattern, Policy, Principal, QueryDecl, Refinement,
    Seam, SeamStmt, Stmt, System, WorkflowDecl, WorkflowStep,
};

use super::{
    snake_col, split_type_head_and_args, table_name, unwrap_list, unwrap_map, unwrap_optional,
    unwrap_page, unwrap_ref,
};

fn go_quote(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '"' => out.push_str("\\\""),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\x{:02x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn go_export_name(name: &str) -> String {
    let mut out = String::new();
    for tok in name.split(|c: char| !c.is_ascii_alphanumeric()) {
        if tok.is_empty() {
            continue;
        }
        let mut chars = tok.chars();
        if let Some(first) = chars.next() {
            out.push(first.to_ascii_uppercase());
            out.extend(chars);
        }
    }
    if out.is_empty() {
        "Item".to_string()
    } else if out.chars().next().is_some_and(|c| c.is_ascii_digit()) {
        format!("V{out}")
    } else {
        out
    }
}

fn camel_slug(name: &str) -> String {
    let mut chars = name.chars();
    match chars.next() {
        Some(c) => {
            let mut out = String::new();
            for lc in c.to_lowercase() {
                out.push(lc);
            }
            out.push_str(chars.as_str());
            out
        }
        None => String::new(),
    }
}

fn go_local_ident(name: &str) -> String {
    let s = snake_col(name);
    let cleaned: String = s
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '_')
        .collect();
    if cleaned.is_empty() {
        return "vVal".to_string();
    }
    let candidate = match cleaned.as_str() {
        "break" | "case" | "chan" | "const" | "continue" | "default" | "defer" | "else"
        | "fallthrough" | "for" | "func" | "go" | "goto" | "if" | "import" | "interface"
        | "map" | "package" | "range" | "return" | "select" | "struct" | "switch" | "type"
        | "var" | "ctx" | "tx" | "err" | "row" | "rows" | "req" | "res" | "pool" | "r" | "w"
        | "s" | "out" | "input" | "next" => format!("v_{cleaned}"),
        _ => cleaned,
    };
    if candidate.chars().next().is_some_and(|c| c.is_ascii_digit()) {
        format!("v_{candidate}")
    } else {
        candidate
    }
}

fn resolve_base<'a>(t: &'a str, refinements: &'a BTreeMap<String, Refinement>) -> &'a str {
    let (head, _) = split_type_head_and_args(t);
    let mut cur = head;
    let mut seen = BTreeSet::new();
    while let Some(rf) = refinements.get(cur) {
        if !seen.insert(cur) {
            break;
        }
        let (next_h, _) = split_type_head_and_args(&rf.base_type);
        cur = next_h;
    }
    cur
}

fn go_internal_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> String {
    if let Some(opt_inner) = unwrap_optional(type_name) {
        return format!("*{}", go_internal_type(opt_inner, refinements));
    }
    if unwrap_ref(type_name).is_some() {
        return "string".to_string();
    }
    if let Some((elem, _)) = unwrap_list(type_name) {
        return format!("[]{}", go_internal_type(elem, refinements));
    }
    if unwrap_map(type_name).is_some() {
        return "any".to_string();
    }
    let head = resolve_base(type_name, refinements);
    match head {
        "Int" => "int32".to_string(),
        "Quantity" | "Currency" | "Timestamp" => "int64".to_string(),
        "Bool" => "bool".to_string(),
        "UUID" | "String" | "Text" | "Email" | "Enum" => "string".to_string(),
        _ => "any".to_string(),
    }
}

fn go_json_input_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> String {
    let head = resolve_base(unwrap_optional(type_name).unwrap_or(type_name), refinements);
    if head == "Currency" {
        return "any".to_string();
    }
    go_internal_type(type_name, refinements)
}

fn is_currency_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> bool {
    let t = unwrap_optional(type_name).unwrap_or(type_name);
    resolve_base(t, refinements) == "Currency"
}

fn sql_select_expr(f: &Field, refinements: &BTreeMap<String, Refinement>) -> String {
    let col = snake_col(&f.name);
    let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
    if unwrap_ref(inner).is_some() || resolve_base(inner, refinements) == "UUID" {
        return format!("{col}::TEXT AS {col}");
    }
    match resolve_base(inner, refinements) {
        "Quantity" => format!("{col}::BIGINT AS {col}"),
        "Currency" => format!("ROUND({col} * 100)::BIGINT AS {col}"),
        "Timestamp" => format!("(EXTRACT(EPOCH FROM {col}) * 1000)::BIGINT AS {col}"),
        "Int" => format!("{col}::INT4 AS {col}"),
        _ => col,
    }
}

fn sql_cast_for_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> String {
    let inner = unwrap_optional(type_name).unwrap_or(type_name);
    if unwrap_ref(inner).is_some() || resolve_base(inner, refinements) == "UUID" {
        return "TEXT::uuid".to_string();
    }
    match resolve_base(inner, refinements) {
        "Quantity" | "Currency" | "Timestamp" => "BIGINT".to_string(),
        "Int" => "INT4".to_string(),
        "Bool" => "BOOL".to_string(),
        "String" | "Text" | "Email" | "Enum" => "TEXT".to_string(),
        _ => "JSONB".to_string(),
    }
}

fn sql_compare_col(f: &Field, refinements: &BTreeMap<String, Refinement>) -> String {
    let col = snake_col(&f.name);
    let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
    if unwrap_ref(inner).is_some() || resolve_base(inner, refinements) == "UUID" {
        return col;
    }
    match resolve_base(inner, refinements) {
        "Quantity" => format!("{col}::BIGINT"),
        "Currency" => format!("ROUND({col} * 100)::BIGINT"),
        "Timestamp" => format!("(EXTRACT(EPOCH FROM {col}) * 1000)::BIGINT"),
        "Int" => format!("{col}::INT4"),
        _ => col,
    }
}

fn sql_write_placeholder(idx: usize, f: &Field, refinements: &BTreeMap<String, Refinement>) -> String {
    let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
    if unwrap_ref(inner).is_some() || resolve_base(inner, refinements) == "UUID" {
        return format!("${idx}::TEXT::uuid");
    }
    match resolve_base(inner, refinements) {
        "Quantity" => format!("(${idx}::BIGINT)::NUMERIC(16,0)"),
        "Currency" => format!("((${idx}::BIGINT)::NUMERIC / 100)::NUMERIC(12,2)"),
        "Timestamp" => format!("to_timestamp(${idx}::DOUBLE PRECISION / 1000.0)"),
        "Int" => format!("${idx}::INT4"),
        "Bool" => format!("${idx}::BOOL"),
        "String" | "Text" | "Email" | "Enum" => format!("${idx}::TEXT"),
        _ => format!("${idx}::JSONB"),
    }
}

fn decimal_to_cents(raw: &str) -> i64 {
    let trimmed = raw.trim();
    let (neg, unsigned) = if let Some(r) = trimmed.strip_prefix('-') {
        (true, r)
    } else if let Some(r) = trimmed.strip_prefix('+') {
        (false, r)
    } else {
        (false, trimmed)
    };
    let (w, f) = unsigned.split_once('.').unwrap_or((unsigned, ""));
    let wn: i64 = w.parse().unwrap_or(0);
    let mut fs = f.to_string();
    while fs.len() < 2 {
        fs.push('0');
    }
    let fn_: i64 = fs[..2].parse().unwrap_or(0);
    let mag = wn.saturating_mul(100).saturating_add(fn_);
    if neg { -mag } else { mag }
}

fn stmts_contain_emit(stmts: &[Stmt]) -> bool {
    for st in stmts {
        match st {
            Stmt::Emit { .. } => return true,
            Stmt::If {
                then_body,
                else_body,
                ..
            } => {
                if stmts_contain_emit(then_body) || stmts_contain_emit(else_body) {
                    return true;
                }
            }
            Stmt::For { body, .. } | Stmt::While { body, .. } => {
                if stmts_contain_emit(body) {
                    return true;
                }
            }
            _ => {}
        }
    }
    false
}

fn collect_enum_values(system: &System) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    for e in &system.entities {
        for f in &e.fields {
            let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
            let (head, args) = split_type_head_and_args(inner);
            if head == "Enum" {
                for a in args {
                    out.insert(a.to_string());
                }
                for a in &f.type_args {
                    out.insert(a.clone());
                }
            }
        }
    }
    for p in &system.principals {
        for f in &p.fields {
            let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
            let (head, args) = split_type_head_and_args(inner);
            if head == "Enum" {
                for a in args {
                    out.insert(a.to_string());
                }
                for a in &f.type_args {
                    out.insert(a.clone());
                }
            }
        }
    }
    out
}

fn emit_expr(
    expr: &Expr,
    bindings: &BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    alias_map: &BTreeMap<String, String>,
) -> String {
    let empty_fabs = BTreeSet::new();
    emit_expr_with_fabrics(expr, bindings, enum_values, alias_map, &empty_fabs)
}

fn emit_bool_expr(
    expr: &Expr,
    bindings: &BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    alias_map: &BTreeMap<String, String>,
) -> String {
    let s = emit_expr(expr, bindings, enum_values, alias_map);
    if matches!(expr, Expr::IfExpr { .. } | Expr::Match { .. }) {
        format!("asBool({s})")
    } else {
        s
    }
}

fn emit_expr_with_fabrics(
    expr: &Expr,
    bindings: &BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    alias_map: &BTreeMap<String, String>,
    fabric_names: &BTreeSet<String>,
) -> String {
    match expr {
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::IntLit(i) => i.to_string(),
        Expr::DecimalLit(d) => decimal_to_cents(d).to_string(),
        Expr::StrLit(s) => go_quote(s),
        Expr::NullLit => "nil".to_string(),
        Expr::Name(n) => {
            if n == "null" {
                "nil".to_string()
            } else if let Some(mapped) = alias_map.get(n) {
                mapped.clone()
            } else if enum_values.contains(n) {
                go_quote(n)
            } else {
                go_local_ident(n)
            }
        }
        Expr::Index(arr, idx) => {
            let a = emit_expr_with_fabrics(arr, bindings, enum_values, alias_map, fabric_names);
            let i = emit_expr_with_fabrics(idx, bindings, enum_values, alias_map, fabric_names);
            format!("(({a})[{i}])")
        }
        Expr::Field(obj, field) => {
            if field == "length" {
                let inner = emit_expr_with_fabrics(obj, bindings, enum_values, alias_map, fabric_names);
                return format!("int64(len({inner}))");
            }
            if let Expr::Name(on) = obj.as_ref() {
                if let Some(mapped) = alias_map.get(on) {
                    return format!("{mapped}.{}", go_export_name(field));
                }
                if bindings.contains_key(on) {
                    return format!("{}.{}", go_local_ident(on), go_export_name(field));
                }
            }
            if field == "isNone" {
                return format!("({} == nil)", emit_expr_with_fabrics(obj, bindings, enum_values, alias_map, fabric_names));
            }
            if field == "isSome" {
                return format!("({} != nil)", emit_expr_with_fabrics(obj, bindings, enum_values, alias_map, fabric_names));
            }
            format!(
                "{}.{}",
                emit_expr_with_fabrics(obj, bindings, enum_values, alias_map, fabric_names),
                go_export_name(field)
            )
        }
        Expr::Unary(op, inner) => {
            let s = emit_expr_with_fabrics(inner, bindings, enum_values, alias_map, fabric_names);
            match op.as_str() {
                "!" | "not" => format!("(!({s}))"),
                "-" => format!("(-({s}))"),
                _ => s,
            }
        }
        Expr::Binary(l, op, r) => {
            let ls = emit_expr_with_fabrics(l, bindings, enum_values, alias_map, fabric_names);
            let rs = emit_expr_with_fabrics(r, bindings, enum_values, alias_map, fabric_names);
            let go_op = match op.as_str() {
                "and" | "&&" => "&&",
                "or" | "||" => "||",
                "==" | "!=" | "+" | "-" | "*" | "/" | "%" | "<" | "<=" | ">" | ">=" => op.as_str(),
                _ => "==",
            };
            format!("(({ls}) {go_op} ({rs}))")
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            let c = emit_expr_with_fabrics(condition, bindings, enum_values, alias_map, fabric_names);
            let t = emit_expr_with_fabrics(then_expr, bindings, enum_values, alias_map, fabric_names);
            let e = emit_expr_with_fabrics(else_expr, bindings, enum_values, alias_map, fabric_names);
            format!("(func() any {{ if {c} {{ return {t} }}; return {e} }}())")
        }
        Expr::Match { expr: subj, arms } => {
            let s = emit_expr_with_fabrics(subj, bindings, enum_values, alias_map, fabric_names);
            let mut body_lines = vec![format!("_mv := {s}")];
            for arm in arms {
                let b = emit_expr_with_fabrics(&arm.body, bindings, enum_values, alias_map, fabric_names);
                let mut conds = Vec::new();
                match &arm.pattern {
                    Pattern::Wildcard => {}
                    Pattern::Var(v) => {
                        if enum_values.contains(v) {
                            conds.push(format!("(_mv == {})", go_quote(v)));
                        }
                    }
                    Pattern::IntLit(i) => conds.push(format!("(_mv == {i})")),
                    Pattern::DecimalLit(d) => conds.push(format!("(_mv == {})", decimal_to_cents(d))),
                    Pattern::StrLit(st) => conds.push(format!("(_mv == {})", go_quote(st))),
                    Pattern::Constructor { name, .. } => conds.push(format!("(_mv == {})", go_quote(name))),
                }
                if let Some(ref g) = arm.guard {
                    conds.push(emit_expr_with_fabrics(g, bindings, enum_values, alias_map, fabric_names));
                }
                if conds.is_empty() {
                    body_lines.push(format!("return {b}"));
                } else {
                    body_lines.push(format!("if {} {{ return {b} }}", conds.join(" && ")));
                }
            }
            body_lines.push("return nil".to_string());
            format!("(func() any {{ {} }}())", body_lines.join("; "))
        }
        Expr::Call(func, args) => {
            if let Some((fab, fn_short)) = func.split_once('.') {
                if fabric_names.contains(fab) {
                    let arg_vals: Vec<String> = args
                        .iter()
                        .map(|a| emit_expr_with_fabrics(a, bindings, enum_values, alias_map, fabric_names))
                        .collect();
                    let helper = format!("fabric{}_{}", go_export_name(fab), go_export_name(fn_short));
                    return format!(
                        "(func() any {{ _fv, _fe := s.{helper}(ctx, []any{{{}}}, \"\"); if _fe != nil {{ panic(_fe) }}; return _fv }}())",
                        arg_vals.join(", ")
                    );
                }
            }
            match (func.as_str(), args.as_slice()) {
                ("UUID.generate", []) => "newUUIDv4()".to_string(),
                ("Timestamp.now", []) => "nowEpochMs()".to_string(),
                ("abs", [a]) => format!("absInt64({})", emit_expr_with_fabrics(a, bindings, enum_values, alias_map, fabric_names)),
                ("min", [a, b]) => format!(
                    "min({}, {})",
                    emit_expr_with_fabrics(a, bindings, enum_values, alias_map, fabric_names),
                    emit_expr_with_fabrics(b, bindings, enum_values, alias_map, fabric_names)
                ),
                ("max", [a, b]) => format!(
                    "max({}, {})",
                    emit_expr_with_fabrics(a, bindings, enum_values, alias_map, fabric_names),
                    emit_expr_with_fabrics(b, bindings, enum_values, alias_map, fabric_names)
                ),
                _ => "nil".to_string(),
            }
        }
        other => format!("/* unsupported: {} */ nil", other.to_source()),
    }
}

fn emit_go_mod(pkg_name: &str) -> String {
    format!(
        "module skylang/{pkg_name}\n\
\n\
go 1.22\n\
\n\
require github.com/jackc/pgx/v5 v5.7.2\n"
    )
}

fn emit_entity_struct(ent: &Entity, refinements: &BTreeMap<String, Refinement>) -> String {
    let sname = go_export_name(&ent.name);
    let mut lines = vec![format!("type {sname} struct {{")];
    for f in &ent.fields {
        let gname = go_export_name(&f.name);
        let gty = go_internal_type(&f.type_name, refinements);
        let col = snake_col(&f.name);
        lines.push(format!("\t{gname} {gty} `json:\"{col}\"`"));
    }
    lines.push("}".to_string());
    lines.join("\n")
}

fn emit_principal_struct(p: &Principal, refinements: &BTreeMap<String, Refinement>) -> String {
    let sname = go_export_name(&p.name);
    let mut lines = vec![format!("type {sname} struct {{")];
    for f in &p.fields {
        let gname = go_export_name(&f.name);
        let gty = go_internal_type(&f.type_name, refinements);
        lines.push(format!("\t{gname} {gty} `json:\"{}\"`", f.name));
    }
    lines.push("}".to_string());
    lines.join("\n")
}

fn emit_row_scanner(ent: &Entity) -> String {
    let sname = go_export_name(&ent.name);
    let fn_name = format!("scan{sname}");
    let mut lines = vec![
        format!("func {fn_name}(row pgx.Row) ({sname}, error) {{"),
        format!("\tvar item {sname}"),
    ];
    let refs: Vec<String> = ent
        .fields
        .iter()
        .map(|f| format!("&item.{}", go_export_name(&f.name)))
        .collect();
    lines.push(format!("\terr := row.Scan({})", refs.join(", ")));
    lines.push("\treturn item, err".to_string());
    lines.push("}".to_string());
    lines.join("\n")
}

fn emit_save_sql(ent: &Entity, refinements: &BTreeMap<String, Refinement>) -> (String, Vec<String>) {
    let tbl = table_name(&ent.name);
    let cols: Vec<String> = ent.fields.iter().map(|f| snake_col(&f.name)).collect();
    let placeholders: Vec<String> = ent
        .fields
        .iter()
        .enumerate()
        .map(|(i, f)| sql_write_placeholder(i + 1, f, refinements))
        .collect();
    let updates: Vec<String> = ent
        .fields
        .iter()
        .filter(|f| f.name != "id")
        .map(|f| {
            let c = snake_col(&f.name);
            format!("{c} = EXCLUDED.{c}")
        })
        .collect();
    let sql = if updates.is_empty() {
        format!(
            "INSERT INTO {tbl} ({}) VALUES ({}) ON CONFLICT (id) DO NOTHING",
            cols.join(", "),
            placeholders.join(", ")
        )
    } else {
        format!(
            "INSERT INTO {tbl} ({}) VALUES ({}) ON CONFLICT (id) DO UPDATE SET {}",
            cols.join(", "),
            placeholders.join(", "),
            updates.join(", ")
        )
    };
    let field_names: Vec<String> = ent.fields.iter().map(|f| go_export_name(&f.name)).collect();
    (sql, field_names)
}

fn contract_principal_param<'a>(
    con: &'a Contract,
    principals: &'a [Principal],
) -> Option<(&'a str, &'a Principal)> {
    for p in &con.params {
        if let Some(pd) = principals.iter().find(|pr| pr.name == p.type_name) {
            return Some((p.name.as_str(), pd));
        }
    }
    None
}

fn emit_policy_and_transition_checks(
    binding: &str,
    ent: &Entity,
    is_constructed: bool,
    principal_var: Option<&str>,
    policies: &[Policy],
    bindings: &BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    indent: &str,
    out: &mut Vec<String>,
) {
    let lb = go_local_ident(binding);
    if let Some(pv) = principal_var {
        for pol in policies {
            if pol.entity != ent.name {
                continue;
            }
            let action_ok = match pol.action.as_deref() {
                Some("create") => is_constructed,
                Some("update") => !is_constructed,
                Some("read") | Some("delete") => false,
                _ => true,
            };
            if !action_ok {
                continue;
            }
            let mut alias_map = BTreeMap::new();
            alias_map.insert("actor".to_string(), go_local_ident(pv));
            alias_map.insert("row".to_string(), lb.clone());
            let cond = emit_bool_expr(&pol.expr, bindings, enum_values, &alias_map);
            out.push(format!(
                "{indent}if !({cond}) {{ return nil, &apiError{{Status: http.StatusForbidden, Code: \"FORBIDDEN\"}} }}"
            ));
        }
    }
    if !is_constructed {
        for tr in &ent.transitions {
            let gfield = go_export_name(&tr.field);
            let orig_var = format!("_orig_{lb}_{gfield}");
            let mut allowed = vec![format!("({lb}.{gfield} == {orig_var})")];
            for (from_st, to_list) in &tr.rules {
                for to_st in to_list {
                    allowed.push(format!(
                        "(({orig_var} == {}) && ({lb}.{gfield} == {}))",
                        go_quote(from_st),
                        go_quote(to_st)
                    ));
                }
            }
            out.push(format!(
                "{indent}if !({}) {{ return nil, &apiError{{Status: http.StatusConflict, Code: \"INVALID_TRANSITION\"}} }}",
                allowed.join(" || ")
            ));
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn emit_contract_stmts(
    stmts: &[Stmt],
    contract_name: &str,
    entities: &BTreeMap<&str, &Entity>,
    policies: &[Policy],
    principal_var: Option<&str>,
    bindings: &mut BTreeMap<String, String>,
    constructed: &mut BTreeSet<String>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    fabric_names: &BTreeSet<String>,
    fabrics: &BTreeMap<String, &FabricDecl>,
    indent: &str,
    out: &mut Vec<String>,
) {
    let empty_alias = BTreeMap::new();
    let mut i = 0;
    while i < stmts.len() {
        if i + 1 < stmts.len() {
            if let (
                Stmt::Lookup {
                    binding: b0,
                    entity: e0,
                    key: k0,
                    reject: r0,
                    ..
                },
                Stmt::Lookup {
                    binding: b1,
                    entity: e1,
                    key: k1,
                    reject: r1,
                    ..
                },
            ) = (&stmts[i], &stmts[i + 1])
            {
                if e0 == e1 {
                    if let Some(ent) = entities.get(e0.as_str()) {
                        let tbl = table_name(e0);
                        let sel_cols = ent
                            .fields
                            .iter()
                            .map(|f| sql_select_expr(f, refinements))
                            .collect::<Vec<_>>()
                            .join(", ");
                        let sname = go_export_name(e0);
                        let scan_fn = format!("scan{sname}");
                        let k0_expr = emit_expr(k0, bindings, enum_values, &empty_alias);
                        let k1_expr = emit_expr(k1, bindings, enum_values, &empty_alias);
                        let rc0 = r0.as_deref().unwrap_or("NOT_FOUND");
                        let rc1 = r1.as_deref().unwrap_or("NOT_FOUND");
                        let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid FOR UPDATE");
                        let lb0 = go_local_ident(b0);
                        let lb1 = go_local_ident(b1);
                        out.push(format!("{indent}_k0 := {k0_expr}"));
                        out.push(format!("{indent}_k1 := {k1_expr}"));
                        out.push(format!("{indent}if _k0 == _k1 {{ return nil, &apiError{{Status: http.StatusConflict, Code: \"ALIASED_ROW_MUTATION\"}} }}"));
                        out.push(format!("{indent}var {lb0}, {lb1} {sname}"));
                        out.push(format!("{indent}if _k0 <= _k1 {{"));
                        out.push(format!("{indent}\tvar _err error"));
                        out.push(format!("{indent}\t{lb0}, _err = {scan_fn}(tx.QueryRow(ctx, {}, _k0))", go_quote(&sql)));
                        out.push(format!("{indent}\tif errors.Is(_err, pgx.ErrNoRows) {{ return nil, &apiError{{Status: http.StatusNotFound, Code: {}}} }}", go_quote(rc0)));
                        out.push(format!("{indent}\tif _err != nil {{ return nil, mapDBErr(_err) }}"));
                        out.push(format!("{indent}\t{lb1}, _err = {scan_fn}(tx.QueryRow(ctx, {}, _k1))", go_quote(&sql)));
                        out.push(format!("{indent}\tif errors.Is(_err, pgx.ErrNoRows) {{ return nil, &apiError{{Status: http.StatusNotFound, Code: {}}} }}", go_quote(rc1)));
                        out.push(format!("{indent}\tif _err != nil {{ return nil, mapDBErr(_err) }}"));
                        out.push(format!("{indent}}} else {{"));
                        out.push(format!("{indent}\tvar _err error"));
                        out.push(format!("{indent}\t{lb1}, _err = {scan_fn}(tx.QueryRow(ctx, {}, _k1))", go_quote(&sql)));
                        out.push(format!("{indent}\tif errors.Is(_err, pgx.ErrNoRows) {{ return nil, &apiError{{Status: http.StatusNotFound, Code: {}}} }}", go_quote(rc1)));
                        out.push(format!("{indent}\tif _err != nil {{ return nil, mapDBErr(_err) }}"));
                        out.push(format!("{indent}\t{lb0}, _err = {scan_fn}(tx.QueryRow(ctx, {}, _k0))", go_quote(&sql)));
                        out.push(format!("{indent}\tif errors.Is(_err, pgx.ErrNoRows) {{ return nil, &apiError{{Status: http.StatusNotFound, Code: {}}} }}", go_quote(rc0)));
                        out.push(format!("{indent}\tif _err != nil {{ return nil, mapDBErr(_err) }}"));
                        out.push(format!("{indent}}}"));
                        out.push(format!("{indent}_ = {lb0}"));
                        out.push(format!("{indent}_ = {lb1}"));
                        for tr in &ent.transitions {
                            let gf = go_export_name(&tr.field);
                            out.push(format!("{indent}_orig_{lb0}_{gf} := {lb0}.{gf}"));
                            out.push(format!("{indent}_orig_{lb1}_{gf} := {lb1}.{gf}"));
                            out.push(format!("{indent}_ = _orig_{lb0}_{gf}"));
                            out.push(format!("{indent}_ = _orig_{lb1}_{gf}"));
                        }
                        bindings.insert(b0.clone(), e0.clone());
                        bindings.insert(b1.clone(), e1.clone());
                        i += 2;
                        continue;
                    }
                }
            }
        }
        match &stmts[i] {
            Stmt::Lookup {
                binding,
                entity,
                key,
                reject,
                ..
            } => {
                if let Some(ent) = entities.get(entity.as_str()) {
                    let tbl = table_name(entity);
                    let sel_cols = ent
                        .fields
                        .iter()
                        .map(|f| sql_select_expr(f, refinements))
                        .collect::<Vec<_>>()
                        .join(", ");
                    let scan_fn = format!("scan{}", go_export_name(entity));
                    let k_expr = emit_expr(key, bindings, enum_values, &empty_alias);
                    let rc = reject.as_deref().unwrap_or("NOT_FOUND");
                    let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid FOR UPDATE");
                    let lb = go_local_ident(binding);
                    out.push(format!("{indent}{lb}, _err := {scan_fn}(tx.QueryRow(ctx, {}, {k_expr}))", go_quote(&sql)));
                    out.push(format!("{indent}if errors.Is(_err, pgx.ErrNoRows) {{ return nil, &apiError{{Status: http.StatusNotFound, Code: {}}} }}", go_quote(rc)));
                    out.push(format!("{indent}if _err != nil {{ return nil, mapDBErr(_err) }}"));
                    out.push(format!("{indent}_ = {lb}"));
                    for tr in &ent.transitions {
                        let gf = go_export_name(&tr.field);
                        out.push(format!("{indent}_orig_{lb}_{gf} := {lb}.{gf}"));
                        out.push(format!("{indent}_ = _orig_{lb}_{gf}"));
                    }
                    bindings.insert(binding.clone(), entity.clone());
                }
            }
            Stmt::Construct {
                binding,
                entity,
                fields,
                ..
            } => {
                if let Some(ent) = entities.get(entity.as_str()) {
                    let sname = go_export_name(entity);
                    let mut inits = Vec::new();
                    for f in &ent.fields {
                        let gname = go_export_name(&f.name);
                        let val_expr = fields
                            .iter()
                            .find(|(n, _, _)| n == &f.name)
                            .map(|(_, e, _)| emit_expr(e, bindings, enum_values, &empty_alias));
                        if let Some(v) = val_expr {
                            inits.push(format!("{gname}: {v}"));
                        } else if f.name == "id" {
                            inits.push(format!("{gname}: newUUIDv4()"));
                        }
                    }
                    let lb = go_local_ident(binding);
                    out.push(format!("{indent}{lb} := {sname}{{ {} }}", inits.join(", ")));
                    out.push(format!("{indent}_ = {lb}"));
                    bindings.insert(binding.clone(), entity.clone());
                    constructed.insert(binding.clone());
                }
            }
            Stmt::Ensure {
                condition, reject, ..
            } => {
                let cond = emit_expr(condition, bindings, enum_values, &empty_alias);
                let rc = reject.as_deref().unwrap_or("PRECONDITION_FAILED");
                let status_expr = match rc {
                    "FORBIDDEN" => "http.StatusForbidden",
                    "INVALID_TRANSITION" => "http.StatusConflict",
                    _ => "http.StatusBadRequest",
                };
                out.push(format!("{indent}if !({cond}) {{ return nil, &apiError{{Status: {status_expr}, Code: {}}} }}", go_quote(rc)));
            }
            Stmt::Let {
                binding, value, ..
            } => {
                let lb = go_local_ident(binding);
                if let Expr::Call(func, args) = value {
                    if let Some((fab, fn_short)) = func.split_once('.') {
                        if let Some(fdecl) = fabrics.get(fab) {
                            let arg_vals: Vec<String> = args
                                .iter()
                                .map(|a| emit_expr_with_fabrics(a, bindings, enum_values, &empty_alias, fabric_names))
                                .collect();
                            let helper = format!("fabric{}_{}", go_export_name(fab), go_export_name(fn_short));
                            let sig_ret = fdecl
                                .functions
                                .iter()
                                .find(|s| s.name.rsplit('.').next() == Some(fn_short))
                                .map(|s| s.return_type.as_str())
                                .unwrap_or("Quantity");
                            let base_ret = resolve_base(unwrap_optional(sig_ret).unwrap_or(sig_ret), refinements);
                            out.push(format!("{indent}_fr_{lb}, _fe_{lb} := s.{helper}(ctx, []any{{{}}}, \"\")", arg_vals.join(", ")));
                            out.push(format!("{indent}if _fe_{lb} != nil {{ return nil, _fe_{lb} }}"));
                            let conv = match base_ret {
                                "Int" => format!("asInt32(_fr_{lb})"),
                                "Quantity" | "Currency" | "Timestamp" => format!("asInt64(_fr_{lb})"),
                                "Bool" => format!("asBool(_fr_{lb})"),
                                "String" | "UUID" | "Email" | "Text" | "Enum" => format!("asString(_fr_{lb})"),
                                _ => format!("_fr_{lb}"),
                            };
                            out.push(format!("{indent}{lb} := {conv}"));
                            out.push(format!("{indent}_ = {lb}"));
                            i += 1;
                            continue;
                        }
                    }
                }
                let v = if let Expr::IntLit(n) = value {
                    format!("int64({n})")
                } else {
                    emit_expr_with_fabrics(value, bindings, enum_values, &empty_alias, fabric_names)
                };
                out.push(format!("{indent}{lb} := {v}"));
                out.push(format!("{indent}_ = {lb}"));
            }
            Stmt::Assign {
                target, op, value, ..
            } => {
                let t = emit_expr_with_fabrics(target, bindings, enum_values, &empty_alias, fabric_names);
                let v = emit_expr_with_fabrics(value, bindings, enum_values, &empty_alias, fabric_names);
                match op.as_str() {
                    "+=" => {
                        out.push(format!("{indent}{{"));
                        out.push(format!("{indent}\t_nv, _ok := checkedAdd64({t}, {v})"));
                        out.push(format!("{indent}\tif !_ok {{ return nil, &apiError{{Status: http.StatusBadRequest, Code: \"ARITHMETIC_OVERFLOW\"}} }}"));
                        out.push(format!("{indent}\t{t} = _nv"));
                        out.push(format!("{indent}}}"));
                    }
                    "-=" => {
                        out.push(format!("{indent}{{"));
                        out.push(format!("{indent}\t_nv, _ok := checkedSub64({t}, {v})"));
                        out.push(format!("{indent}\tif !_ok {{ return nil, &apiError{{Status: http.StatusBadRequest, Code: \"ARITHMETIC_OVERFLOW\"}} }}"));
                        out.push(format!("{indent}\t{t} = _nv"));
                        out.push(format!("{indent}}}"));
                    }
                    _ => out.push(format!("{indent}{t} = {v}")),
                }
            }
            Stmt::If {
                condition,
                then_body,
                else_body,
                ..
            } => {
                let c = emit_expr_with_fabrics(condition, bindings, enum_values, &empty_alias, fabric_names);
                out.push(format!("{indent}if {c} {{"));
                let mut inner_b = bindings.clone();
                let mut inner_c = constructed.clone();
                emit_contract_stmts(
                    then_body,
                    contract_name,
                    entities,
                    policies,
                    principal_var,
                    &mut inner_b,
                    &mut inner_c,
                    enum_values,
                    refinements,
                    fabric_names,
                    fabrics,
                    &format!("{indent}\t"),
                    out,
                );
                if else_body.is_empty() {
                    out.push(format!("{indent}}}"));
                } else {
                    out.push(format!("{indent}}} else {{"));
                    let mut else_b = bindings.clone();
                    let mut else_c = constructed.clone();
                    emit_contract_stmts(
                        else_body,
                        contract_name,
                        entities,
                        policies,
                        principal_var,
                        &mut else_b,
                        &mut else_c,
                        enum_values,
                        refinements,
                        fabric_names,
                        fabrics,
                        &format!("{indent}\t"),
                        out,
                    );
                    out.push(format!("{indent}}}"));
                }
            }
            Stmt::For {
                var,
                iterable,
                body,
                ..
            } => {
                let it = emit_expr_with_fabrics(iterable, bindings, enum_values, &empty_alias, fabric_names);
                let lv = go_local_ident(var);
                out.push(format!("{indent}_lxIterF := int64(0)"));
                out.push(format!("{indent}for _, {lv} := range {it} {{"));
                out.push(format!("{indent}\t_ = {lv}"));
                out.push(format!("{indent}\t_lxIterF++; if _lxIterF > 100000 {{ return nil, &apiError{{Status: http.StatusBadRequest, Code: \"LOOP_LIMIT_EXCEEDED\"}} }}"));
                let mut inner_b = bindings.clone();
                let mut inner_c = constructed.clone();
                emit_contract_stmts(
                    body,
                    contract_name,
                    entities,
                    policies,
                    principal_var,
                    &mut inner_b,
                    &mut inner_c,
                    enum_values,
                    refinements,
                    fabric_names,
                    fabrics,
                    &format!("{indent}\t"),
                    out,
                );
                out.push(format!("{indent}}}"));
            }
            Stmt::While {
                condition,
                body,
                ..
            } => {
                let c = emit_expr_with_fabrics(condition, bindings, enum_values, &empty_alias, fabric_names);
                out.push(format!("{indent}_lxIterW := int64(0)"));
                out.push(format!("{indent}for {c} {{"));
                out.push(format!("{indent}\t_lxIterW++; if _lxIterW > 100000 {{ return nil, &apiError{{Status: http.StatusBadRequest, Code: \"LOOP_LIMIT_EXCEEDED\"}} }}"));
                let mut inner_b = bindings.clone();
                let mut inner_c = constructed.clone();
                emit_contract_stmts(
                    body,
                    contract_name,
                    entities,
                    policies,
                    principal_var,
                    &mut inner_b,
                    &mut inner_c,
                    enum_values,
                    refinements,
                    fabric_names,
                    fabrics,
                    &format!("{indent}\t"),
                    out,
                );
                out.push(format!("{indent}}}"));
            }
            Stmt::Save {
                bindings: save_bs, ..
            } => {
                for b in save_bs {
                    if let Some(ename) = bindings.get(b) {
                        if let Some(ent) = entities.get(ename.as_str()) {
                            emit_policy_and_transition_checks(
                                b,
                                ent,
                                constructed.contains(b),
                                principal_var,
                                policies,
                                bindings,
                                enum_values,
                                indent,
                                out,
                            );
                            let (sql, fnames) = emit_save_sql(ent, refinements);
                            let lb = go_local_ident(b);
                            let args: Vec<String> = fnames.iter().map(|fn_| format!("{lb}.{fn_}")).collect();
                            out.push(format!(
                                "{indent}if _, _err := tx.Exec(ctx, {}, {}); _err != nil {{ return nil, mapDBErr(_err) }}",
                                go_quote(&sql),
                                args.join(", ")
                            ));
                        }
                    }
                }
            }
            Stmt::Delete { targets, .. } => {
                for t in targets {
                    if let Expr::Name(binding) = t {
                        if let Some(ename) = bindings.get(binding) {
                            let lb = go_local_ident(binding);
                            if let Some(pv) = principal_var {
                                if let Some(ent) = entities.get(ename.as_str()) {
                                    for pol in policies {
                                        if pol.entity != ent.name {
                                            continue;
                                        }
                                        if !matches!(pol.action.as_deref(), None | Some("delete") | Some("update")) {
                                            continue;
                                        }
                                        let mut alias_map = BTreeMap::new();
                                        alias_map.insert("actor".to_string(), go_local_ident(pv));
                                        alias_map.insert("row".to_string(), lb.clone());
                                        let cond = emit_bool_expr(&pol.expr, bindings, enum_values, &alias_map);
                                        out.push(format!(
                                            "{indent}if !({cond}) {{ return nil, &apiError{{Status: http.StatusForbidden, Code: \"FORBIDDEN\"}} }}"
                                        ));
                                    }
                                }
                            }
                            let tbl = table_name(ename);
                            let sql = format!("DELETE FROM {tbl} WHERE id = $1::TEXT::uuid");
                            out.push(format!(
                                "{indent}if _, _err := tx.Exec(ctx, {}, {lb}.Id); _err != nil {{ return nil, mapDBErr(_err) }}",
                                go_quote(&sql)
                            ));
                        }
                    }
                }
            }
            Stmt::Emit { stream, value, .. } => {
                let v = emit_expr(value, bindings, enum_values, &empty_alias);
                out.push(format!("{indent}{{"));
                out.push(format!("{indent}\t_evID := newUUIDv4()"));
                out.push(format!("{indent}\t_pl, _pErr := json.Marshal(map[string]any{{\"eventId\": _evID, \"data\": {v}}})"));
                out.push(format!("{indent}\tif _pErr != nil {{ return nil, &apiError{{Status: http.StatusInternalServerError, Code: \"SERIALIZE_ERROR\"}} }}"));
                out.push(format!(
                    "{indent}\tif _, _oErr := tx.Exec(ctx, \"INSERT INTO lx_outbox (event_id, contract_name, idempotency_key, effect_name, payload) VALUES ($1::TEXT::uuid, $2, $3::TEXT::uuid, $4, $5::jsonb) ON CONFLICT (contract_name, idempotency_key, effect_name) DO NOTHING\", _evID, {}, _execIdemKey, {}, string(_pl)); _oErr != nil {{ return nil, mapDBErr(_oErr) }}",
                    go_quote(contract_name),
                    go_quote(stream)
                ));
                out.push(format!("{indent}}}"));
            }
            Stmt::Outcome { name, .. } => {
                out.push(format!("{indent}_oc := {}", go_quote(name)));
                out.push(format!("{indent}_outcome = &_oc"));
            }
            Stmt::Patch { .. } => {}
            _ => {}
        }
        i += 1;
    }
}

fn emit_contract_handler(
    system: &System,
    con: &Contract,
    entities: &BTreeMap<&str, &Entity>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    let input_struct = format!("{}Input", go_export_name(&con.name));
    let exec_fn = format!("exec{}", go_export_name(&con.name));
    let handler_fn = format!("handle{}", go_export_name(&con.name));
    let principal_info = contract_principal_param(con, &system.principals);
    let non_principal_params: Vec<_> = con
        .params
        .iter()
        .filter(|p| !system.principals.iter().any(|pr| pr.name == p.type_name))
        .collect();
    let is_idempotent = con.idempotency.is_some()
        || con
            .guarantees
            .iter()
            .any(|g| matches!(g.as_str(), "Idempotent" | "ExactlyOnce"));
    let has_emit = stmts_contain_emit(&con.body);

    let mut lines = Vec::new();
    lines.push(format!("type {input_struct} struct {{"));
    for p in &non_principal_params {
        let gty = go_json_input_type(&p.type_name, refinements);
        lines.push(format!("\t{} {gty} `json:\"{}\"`", go_export_name(&p.name), p.name));
    }
    lines.push("}".to_string());
    lines.push(String::new());

    // Reusable executor called by HTTP handlers, workflows, and crons.
    lines.push(format!("func (s *server) {exec_fn}("));
    lines.push("\tctx context.Context,".to_string());
    if let Some((pname, pdecl)) = principal_info {
        lines.push(format!(
            "\t{} {},",
            go_local_ident(pname),
            go_export_name(&pdecl.name)
        ));
    }
    lines.push(format!("\tinput {input_struct},"));
    lines.push("\t_idemKey string,".to_string());
    lines.push(") ([]byte, *apiError) {".to_string());
    if let Some((pname, _)) = principal_info {
        lines.push(format!("\t_ = {}", go_local_ident(pname)));
    }
    lines.push("\t_ = _idemKey".to_string());
    for p in &non_principal_params {
        let ident = go_local_ident(&p.name);
        let gfield = go_export_name(&p.name);
        if is_currency_type(&p.type_name, refinements) {
            if unwrap_optional(&p.type_name).is_some() {
                lines.push(format!("\tvar {ident} *int64"));
                lines.push(format!("\tif input.{gfield} != nil {{"));
                lines.push(format!("\t\t_c, _ok := jsonToCents(input.{gfield})"));
                lines.push("\t\tif !_ok { return nil, &apiError{Status: http.StatusBadRequest, Code: \"INVALID_CURRENCY\"} }".to_string());
                lines.push(format!("\t\t{ident} = &_c"));
                lines.push("\t}".to_string());
            } else {
                lines.push(format!("\t{ident}, _ok := jsonToCents(input.{gfield})"));
                lines.push("\tif !_ok { return nil, &apiError{Status: http.StatusBadRequest, Code: \"INVALID_CURRENCY\"} }".to_string());
            }
        } else {
            lines.push(format!("\t{ident} := input.{gfield}"));
        }
        lines.push(format!("\t_ = {ident}"));
    }

    lines.push("\ttx, err := s.pool.Begin(ctx)".to_string());
    lines.push("\tif err != nil { return nil, mapDBErr(err) }".to_string());
    lines.push("\tdefer tx.Rollback(ctx)".to_string());
    lines.push("\tvar _outcome *string".to_string());

    let cname = &con.name;
    if is_idempotent {
        lines.push("\tif _idemKey != \"\" {".to_string());
        lines.push("\t\tvar _cached []byte".to_string());
        lines.push(format!(
            "\t\t_qErr := tx.QueryRow(ctx, \"SELECT response FROM lx_contract_executions WHERE contract_name = $1 AND idempotency_key = $2::TEXT::uuid AND response IS NOT NULL\", {}, _idemKey).Scan(&_cached)",
            go_quote(cname)
        ));
        lines.push("\t\tif _qErr == nil {".to_string());
        lines.push("\t\t\tif _cErr := tx.Commit(ctx); _cErr != nil { return nil, mapDBErr(_cErr) }".to_string());
        lines.push("\t\t\treturn _cached, nil".to_string());
        lines.push("\t\t}".to_string());
        lines.push("\t\tif !errors.Is(_qErr, pgx.ErrNoRows) { return nil, mapDBErr(_qErr) }".to_string());
        lines.push("\t}".to_string());
    }

    if has_emit {
        lines.push("\t_execIdemKey := _idemKey".to_string());
        lines.push("\tif _execIdemKey == \"\" { _execIdemKey = newUUIDv4() }".to_string());
        lines.push("\t_execHash := strings.Repeat(\"0\", 64)".to_string());
        lines.push(format!(
            "\tif _, _eErr := tx.Exec(ctx, \"INSERT INTO lx_contract_executions (contract_name, idempotency_key, request_hash) VALUES ($1, $2::TEXT::uuid, $3) ON CONFLICT (contract_name, idempotency_key) DO NOTHING\", {}, _execIdemKey, _execHash); _eErr != nil {{ return nil, mapDBErr(_eErr) }}",
            go_quote(cname)
        ));
    }

    let mut bindings = BTreeMap::new();
    let mut constructed = BTreeSet::new();
    if let Some((pname, pdecl)) = principal_info {
        bindings.insert(pname.to_string(), pdecl.name.clone());
    }
    let fabric_names: BTreeSet<String> = system
        .fabrics
        .iter()
        .filter(|f| f.lang != "forge")
        .map(|f| f.name.clone())
        .collect();
    let fabrics_map: BTreeMap<String, &FabricDecl> = system
        .fabrics
        .iter()
        .filter(|f| f.lang != "forge")
        .map(|f| (f.name.clone(), f))
        .collect();
    emit_contract_stmts(
        &con.body,
        cname,
        entities,
        &system.policies,
        principal_info.map(|(n, _)| n),
        &mut bindings,
        &mut constructed,
        enum_values,
        refinements,
        &fabric_names,
        &fabrics_map,
        "\t",
        &mut lines,
    );

    lines.push(format!(
        "\t_respObj := map[string]any{{\"ok\": true, \"contract\": {}, \"outcome\": _outcome}}",
        go_quote(cname)
    ));
    lines.push("\t_respBytes, _mErr := json.Marshal(_respObj)".to_string());
    lines.push("\tif _mErr != nil { return nil, &apiError{Status: http.StatusInternalServerError, Code: \"SERIALIZE_ERROR\"} }".to_string());

    if has_emit {
        lines.push(format!(
            "\tif _, _uErr := tx.Exec(ctx, \"UPDATE lx_contract_executions SET response = $3::jsonb, http_status = 200, completed_at = now() WHERE contract_name = $1 AND idempotency_key = $2::TEXT::uuid\", {}, _execIdemKey, string(_respBytes)); _uErr != nil {{ return nil, mapDBErr(_uErr) }}",
            go_quote(cname)
        ));
    } else if is_idempotent {
        lines.push("\tif _idemKey != \"\" {".to_string());
        lines.push(format!(
            "\t\t_hash := strings.Repeat(\"0\", 64)\n\t\tif _, _iErr := tx.Exec(ctx, \"INSERT INTO lx_contract_executions (contract_name, idempotency_key, request_hash, response, http_status, completed_at) VALUES ($1, $2::TEXT::uuid, $3, $4::jsonb, 200, now()) ON CONFLICT (contract_name, idempotency_key) DO NOTHING\", {}, _idemKey, _hash, string(_respBytes)); _iErr != nil {{ return nil, mapDBErr(_iErr) }}",
            go_quote(cname)
        ));
        lines.push("\t}".to_string());
    }

    lines.push("\tif err := tx.Commit(ctx); err != nil { return nil, mapDBErr(err) }".to_string());
    lines.push("\treturn _respBytes, nil".to_string());
    lines.push("}".to_string());
    lines.push(String::new());

    lines.push(format!("func (s *server) {handler_fn}(w http.ResponseWriter, r *http.Request) {{"));
    if let Some((_, pdecl)) = principal_info {
        let pstruct = go_export_name(&pdecl.name);
        lines.push(format!("\tvar _actor {pstruct}"));
        lines.push("\tif _ok, _errCode := verifyJWTPrincipal(r, s.jwtSecret, &_actor); !_ok {".to_string());
        lines.push("\t\twriteError(w, http.StatusUnauthorized, _errCode)".to_string());
        lines.push("\t\treturn".to_string());
        lines.push("\t}".to_string());
    }
    lines.push(format!("\tvar input {input_struct}"));
    lines.push("\tif err := json.NewDecoder(r.Body).Decode(&input); err != nil {".to_string());
    lines.push("\t\twriteError(w, http.StatusBadRequest, \"INVALID_JSON\")".to_string());
    lines.push("\t\treturn".to_string());
    lines.push("\t}".to_string());
    lines.push("\t_ik := r.Header.Get(\"Idempotency-Key\")".to_string());
    if principal_info.is_some() {
        lines.push(format!("\t_bytes, _apiErr := s.{exec_fn}(r.Context(), _actor, input, _ik)"));
    } else {
        lines.push(format!("\t_bytes, _apiErr := s.{exec_fn}(r.Context(), input, _ik)"));
    }
    lines.push("\tif _apiErr != nil { writeError(w, _apiErr.Status, _apiErr.Code); return }".to_string());
    lines.push("\tw.Header().Set(\"Content-Type\", \"application/json\")".to_string());
    lines.push("\tw.WriteHeader(http.StatusOK)".to_string());
    lines.push("\t_, _ = w.Write(_bytes)".to_string());
    lines.push("}".to_string());
    lines.join("\n")
}

fn sql_pred_from_expr(
    expr: &Expr,
    row_var: &str,
    ent: &Entity,
    param_types: &BTreeMap<String, String>,
    principal_info: Option<(&str, &Principal)>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    args: &mut Vec<String>,
) -> Option<String> {
    match expr {
        Expr::BoolLit(true) => Some("TRUE".to_string()),
        Expr::BoolLit(false) => Some("FALSE".to_string()),
        Expr::Binary(l, op, r) => {
            if matches!(op.as_str(), "&&" | "and") {
                let ls = sql_pred_from_expr(l, row_var, ent, param_types, principal_info, enum_values, refinements, args)?;
                let rs = sql_pred_from_expr(r, row_var, ent, param_types, principal_info, enum_values, refinements, args)?;
                return Some(format!("({ls} AND {rs})"));
            }
            if matches!(op.as_str(), "||" | "or") {
                let ls = sql_pred_from_expr(l, row_var, ent, param_types, principal_info, enum_values, refinements, args)?;
                let rs = sql_pred_from_expr(r, row_var, ent, param_types, principal_info, enum_values, refinements, args)?;
                return Some(format!("({ls} OR {rs})"));
            }
            let sql_op = match op.as_str() {
                "==" => "=",
                "!=" => "<>",
                "<" | "<=" | ">" | ">=" => op.as_str(),
                _ => return None,
            };
            if let Expr::Field(obj, fname) = l.as_ref() {
                if let Expr::Name(on) = obj.as_ref() {
                    if on == row_var {
                        let fld = ent.fields.iter().find(|f| f.name == *fname)?;
                        let col_sql = sql_compare_col(fld, refinements);
                        let cast = sql_cast_for_type(&fld.type_name, refinements);
                        match r.as_ref() {
                            Expr::Name(pn) if enum_values.contains(pn) => {
                                let idx = args.len() + 1;
                                args.push(go_quote(pn));
                                return Some(format!("({col_sql} {sql_op} ${idx}::TEXT)"));
                            }
                            Expr::Name(pn) => {
                                let pty = param_types.get(pn)?;
                                let is_opt = unwrap_optional(pty).is_some();
                                let ident = go_local_ident(pn);
                                let idx = args.len() + 1;
                                args.push(ident);
                                if is_opt {
                                    return Some(format!("(${idx}::{cast} IS NULL OR {col_sql} {sql_op} ${idx}::{cast})"));
                                }
                                return Some(format!("({col_sql} {sql_op} ${idx}::{cast})"));
                            }
                            Expr::Field(obj2, pf) => {
                                let Expr::Name(pn) = obj2.as_ref() else {
                                    return None;
                                };
                                let (pname, pdecl) = principal_info?;
                                if pn != pname {
                                    return None;
                                }
                                let pfld = pdecl.fields.iter().find(|f| f.name == *pf)?;
                                let is_opt = unwrap_optional(&pfld.type_name).is_some();
                                let idx = args.len() + 1;
                                args.push(format!("{}.{}", go_local_ident(pn), go_export_name(pf)));
                                if is_opt {
                                    return Some(format!("(${idx}::{cast} IS NULL OR {col_sql} {sql_op} ${idx}::{cast})"));
                                }
                                return Some(format!("({col_sql} {sql_op} ${idx}::{cast})"));
                            }
                            Expr::StrLit(s) => {
                                let idx = args.len() + 1;
                                args.push(go_quote(s));
                                return Some(format!("({col_sql} {sql_op} ${idx}::TEXT)"));
                            }
                            Expr::IntLit(i) => return Some(format!("({col_sql} {sql_op} {i})")),
                            Expr::DecimalLit(d) => return Some(format!("({col_sql} {sql_op} {})", decimal_to_cents(d))),
                            Expr::BoolLit(b) => return Some(format!("({col_sql} {sql_op} {})", if *b { "TRUE" } else { "FALSE" })),
                            Expr::NullLit => {
                                let null_op = if sql_op == "=" { "IS NULL" } else { "IS NOT NULL" };
                                return Some(format!("({col_sql} {null_op})"));
                            }
                            _ => return None,
                        }
                    }
                }
            }
            None
        }
        _ => None,
    }
}

fn emit_query_handler(
    system: &System,
    q: &QueryDecl,
    entities: &BTreeMap<&str, &Entity>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    let input_struct = format!("{}QueryInput", go_export_name(&q.name));
    let exec_fn = format!("execQuery{}", go_export_name(&q.name));
    let post_fn = format!("handleQueryPost{}", go_export_name(&q.name));
    let get_fn = format!("handleQueryGet{}", go_export_name(&q.name));
    let principal_info = q.params.iter().find_map(|p| {
        system
            .principals
            .iter()
            .find(|pr| pr.name == p.type_name)
            .map(|pr| (p.name.as_str(), pr))
    });
    let non_principal_params: Vec<_> = q
        .params
        .iter()
        .filter(|p| !system.principals.iter().any(|pr| pr.name == p.type_name))
        .collect();
    let is_page = unwrap_page(&q.return_type).is_some();

    let mut lines = Vec::new();
    lines.push(format!("type {input_struct} struct {{"));
    for p in &non_principal_params {
        let gty = go_json_input_type(&p.type_name, refinements);
        lines.push(format!("\t{} {gty} `json:\"{}\"`", go_export_name(&p.name), p.name));
    }
    if is_page {
        lines.push("\tCursor *string `json:\"cursor\"`".to_string());
        lines.push("\tLimit *int64 `json:\"limit\"`".to_string());
    }
    lines.push("}".to_string());
    lines.push(String::new());

    lines.push(format!("func (s *server) {exec_fn}("));
    lines.push("\tctx context.Context,".to_string());
    if let Some((pname, pdecl)) = principal_info {
        lines.push(format!(
            "\t{} {},",
            go_local_ident(pname),
            go_export_name(&pdecl.name)
        ));
    }
    lines.push(format!("\tinput {input_struct},"));
    lines.push(") (any, *apiError) {".to_string());
    if let Some((pname, _)) = principal_info {
        lines.push(format!("\t_ = {}", go_local_ident(pname)));
    }
    let mut param_types = BTreeMap::new();
    for p in &non_principal_params {
        let ident = go_local_ident(&p.name);
        let gfield = go_export_name(&p.name);
        param_types.insert(p.name.clone(), p.type_name.clone());
        if is_currency_type(&p.type_name, refinements) {
            if unwrap_optional(&p.type_name).is_some() {
                lines.push(format!("\tvar {ident} *int64"));
                lines.push(format!("\tif input.{gfield} != nil {{"));
                lines.push(format!("\t\t_c, _ok := jsonToCents(input.{gfield})"));
                lines.push("\t\tif !_ok { return nil, &apiError{Status: http.StatusBadRequest, Code: \"INVALID_CURRENCY\"} }".to_string());
                lines.push(format!("\t\t{ident} = &_c"));
                lines.push("\t}".to_string());
            } else {
                lines.push(format!("\t{ident}, _ok := jsonToCents(input.{gfield})"));
                lines.push("\tif !_ok { return nil, &apiError{Status: http.StatusBadRequest, Code: \"INVALID_CURRENCY\"} }".to_string());
            }
        } else {
            lines.push(format!("\t{ident} := input.{gfield}"));
        }
        lines.push(format!("\t_ = {ident}"));
    }

    if let Some(Stmt::Aggregate {
        method,
        entity,
        row_var,
        predicate,
        field,
        ..
    }) = q.body.iter().find(|s| matches!(s, Stmt::Aggregate { .. }))
    {
        if let Some(ent) = entities.get(entity.as_str()) {
            let tbl = table_name(entity);
            let agg_sql = match method.as_str() {
                "count" => "COUNT(*)::BIGINT".to_string(),
                "sum" => {
                    if let Some(fname) = field {
                        if let Some(fld) = ent.fields.iter().find(|f| f.name == *fname) {
                            let col = snake_col(fname);
                            if is_currency_type(&fld.type_name, refinements) {
                                format!("ROUND(COALESCE(SUM({col}), 0) * 100)::BIGINT")
                            } else {
                                format!("COALESCE(SUM({col}), 0)::BIGINT")
                            }
                        } else {
                            "0::BIGINT".to_string()
                        }
                    } else {
                        "COUNT(*)::BIGINT".to_string()
                    }
                }
                "min" => {
                    let col = field.as_deref().map(snake_col).unwrap_or_else(|| "id".to_string());
                    format!("COALESCE(MIN({col}), 0)::BIGINT")
                }
                "max" => {
                    let col = field.as_deref().map(snake_col).unwrap_or_else(|| "id".to_string());
                    format!("COALESCE(MAX({col}), 0)::BIGINT")
                }
                _ => "COUNT(*)::BIGINT".to_string(),
            };
            let mut qargs = Vec::new();
            let where_sql = sql_pred_from_expr(predicate, row_var, ent, &param_types, principal_info, enum_values, refinements, &mut qargs)
                .map(|w| if w == "TRUE" { String::new() } else { format!(" WHERE {w}") })
                .unwrap_or_default();
            let sql = format!("SELECT {agg_sql} AS agg_val FROM {tbl}{where_sql}");
            let call_args = if qargs.is_empty() {
                go_quote(&sql)
            } else {
                format!("{}, {}", go_quote(&sql), qargs.join(", "))
            };
            lines.push("\tvar _val int64".to_string());
            lines.push(format!("\tif _err := s.pool.QueryRow(ctx, {call_args}).Scan(&_val); _err != nil {{ return nil, mapDBErr(_err) }}"));
            lines.push("\treturn map[string]any{\"ok\": true, \"value\": _val}, nil".to_string());
            lines.push("}".to_string());
        }
    } else if let Some(Stmt::Where {
        entity,
        row_var,
        predicate,
        limit: where_limit,
        includes,
        order_by,
        ..
    }) = q.body.iter().find(|s| matches!(s, Stmt::Where { .. }))
    {
        if let Some(ent) = entities.get(entity.as_str()) {
            let tbl = table_name(entity);
            let sel_cols = ent
                .fields
                .iter()
                .map(|f| sql_select_expr(f, refinements))
                .collect::<Vec<_>>()
                .join(", ");
            let sname = go_export_name(entity);
            let scan_fn = format!("scan{sname}");
            let mut qargs = Vec::new();
            let mut clauses = Vec::new();
            if let Some(w) = sql_pred_from_expr(predicate, row_var, ent, &param_types, principal_info, enum_values, refinements, &mut qargs) {
                if w != "TRUE" {
                    clauses.push(w);
                }
            }
            let read_policies = |ent_name: &str| -> Vec<&Policy> {
                system
                    .policies
                    .iter()
                    .filter(|pol| {
                        pol.entity == ent_name
                            && matches!(pol.action.as_deref(), None | Some("read"))
                    })
                    .collect()
            };
            let base_pols = read_policies(entity);
            let emit_go_include_map = |lines: &mut Vec<String>| {
                lines.push("\t\t_rawB, _mErr := json.Marshal(_it)".to_string());
                lines.push("\t\tif _mErr != nil { return nil, &apiError{Status: http.StatusInternalServerError, Code: \"SERIALIZE_ERROR\"} }".to_string());
                lines.push("\t\tvar _obj map[string]any; _ = json.Unmarshal(_rawB, &_obj)".to_string());
                lines.push("\t\t_inc := make(map[string]any)".to_string());
                for fk in includes {
                    let Some(fk_field) = ent.fields.iter().find(|f| f.name == *fk) else {
                        lines.push(format!("\t\t_inc[{}] = nil", go_quote(fk)));
                        continue;
                    };
                    let inner_ty = unwrap_optional(&fk_field.type_name).unwrap_or(&fk_field.type_name);
                    let Some(tgt_name) = unwrap_ref(inner_ty) else {
                        lines.push(format!("\t\t_inc[{}] = nil", go_quote(fk)));
                        continue;
                    };
                    let Some(tgt_ent) = entities.get(tgt_name) else {
                        lines.push(format!("\t\t_inc[{}] = nil", go_quote(fk)));
                        continue;
                    };
                    let tgt_tbl = table_name(tgt_name);
                    let tgt_cols = tgt_ent
                        .fields
                        .iter()
                        .map(|f| sql_select_expr(f, refinements))
                        .collect::<Vec<_>>()
                        .join(", ");
                    let tgt_scan = format!("scan{}", go_export_name(tgt_name));
                    let tgt_sql = format!("SELECT {tgt_cols} FROM {tgt_tbl} WHERE id = $1::TEXT::uuid");
                    let gfk = go_export_name(fk);
                    let is_opt = unwrap_optional(&fk_field.type_name).is_some();
                    lines.push(format!("\t\t_inc[{}] = nil", go_quote(fk)));
                    if is_opt {
                        lines.push(format!("\t\tif _it.{gfk} != nil && *_it.{gfk} != \"\" {{"));
                        lines.push(format!("\t\t\t_trow, _tErr := {tgt_scan}(s.pool.QueryRow(ctx, {}, *_it.{gfk}))", go_quote(&tgt_sql)));
                    } else {
                        lines.push(format!("\t\tif _it.{gfk} != \"\" {{"));
                        lines.push(format!("\t\t\t_trow, _tErr := {tgt_scan}(s.pool.QueryRow(ctx, {}, _it.{gfk}))", go_quote(&tgt_sql)));
                    }
                    lines.push("\t\t\tif _tErr == nil {".to_string());
                    let tpols = read_policies(tgt_name);
                    if !tpols.is_empty() && principal_info.is_some() {
                        let pv = principal_info.unwrap().0;
                        let empty_b = BTreeMap::new();
                        let conds: Vec<String> = tpols
                            .iter()
                            .map(|pol| {
                                let mut am = BTreeMap::new();
                                am.insert("actor".to_string(), go_local_ident(pv));
                                am.insert("row".to_string(), "_trow".to_string());
                                format!("({})", emit_bool_expr(&pol.expr, &empty_b, enum_values, &am))
                            })
                            .collect();
                        lines.push(format!("\t\t\t\tif {} {{ _inc[{}] = _trow }}", conds.join(" && "), go_quote(fk)));
                    } else {
                        lines.push(format!("\t\t\t\t_inc[{}] = _trow", go_quote(fk)));
                    }
                    lines.push("\t\t\t}".to_string());
                    lines.push("\t\t}".to_string());
                }
                lines.push("\t\t_obj[\"included\"] = _inc".to_string());
                lines.push("\t\t_outItems = append(_outItems, _obj)".to_string());
            };
            if is_page {
                let page_max = unwrap_page(&q.return_type).map(|(_, n)| n).unwrap_or(50);
                let cursor_idx = qargs.len() + 1;
                lines.push(format!("\t_limit := int64({page_max})"));
                lines.push(format!("\tif input.Limit != nil {{ _limit = *input.Limit; if _limit < 1 {{ _limit = 1 }}; if _limit > {page_max} {{ _limit = {page_max} }} }}"));
                lines.push("\t_fetchLimit := _limit + 1".to_string());
                lines.push("\tvar _cursor *string".to_string());
                lines.push("\tif input.Cursor != nil && *input.Cursor != \"\" { _cursor = input.Cursor }".to_string());
                clauses.push(format!("(${cursor_idx}::TEXT IS NULL OR id::TEXT > ${cursor_idx}::TEXT)"));
                qargs.push("_cursor".to_string());
                let limit_idx = qargs.len() + 1;
                qargs.push("_fetchLimit".to_string());
                let where_sql = if clauses.is_empty() {
                    String::new()
                } else {
                    format!(" WHERE {}", clauses.join(" AND "))
                };
                let order_sql = if order_by.is_empty() {
                    "ORDER BY id ASC".to_string()
                } else {
                    let mut parts: Vec<String> = order_by
                        .iter()
                        .map(|(col, dir)| format!("{} {}", snake_col(col), if dir.eq_ignore_ascii_case("desc") { "DESC" } else { "ASC" }))
                        .collect();
                    parts.push("id ASC".to_string());
                    format!("ORDER BY {}", parts.join(", "))
                };
                let sql = format!("SELECT {sel_cols} FROM {tbl}{where_sql} {order_sql} LIMIT ${limit_idx}::BIGINT");
                lines.push(format!("\trows, err := s.pool.Query(ctx, {}, {})", go_quote(&sql), qargs.join(", ")));
                lines.push("\tif err != nil { return nil, mapDBErr(err) }".to_string());
                lines.push("\tdefer rows.Close()".to_string());
                lines.push(format!("\t_items := make([]{sname}, 0)"));
                lines.push("\tfor rows.Next() {".to_string());
                lines.push(format!("\t\titem, err := {scan_fn}(rows)"));
                lines.push("\t\tif err != nil { return nil, mapDBErr(err) }".to_string());
                if !base_pols.is_empty() && principal_info.is_some() {
                    let pv = principal_info.unwrap().0;
                    let empty_b = BTreeMap::new();
                    let conds: Vec<String> = base_pols
                        .iter()
                        .map(|pol| {
                            let mut am = BTreeMap::new();
                            am.insert("actor".to_string(), go_local_ident(pv));
                            am.insert("row".to_string(), "item".to_string());
                            format!("({})", emit_bool_expr(&pol.expr, &empty_b, enum_values, &am))
                        })
                        .collect();
                    lines.push(format!("\t\tif !({}) {{ continue }}", conds.join(" && ")));
                }
                lines.push("\t\t_items = append(_items, item)".to_string());
                lines.push("\t}".to_string());
                lines.push("\tif err := rows.Err(); err != nil { return nil, mapDBErr(err) }".to_string());
                lines.push("\tvar _nextCursor *string".to_string());
                lines.push("\tif int64(len(_items)) > _limit {".to_string());
                lines.push("\t\t_items = _items[:_limit]".to_string());
                lines.push("\t\t_last := _items[len(_items)-1].Id".to_string());
                lines.push("\t\t_nextCursor = &_last".to_string());
                lines.push("\t}".to_string());
                if includes.is_empty() {
                    lines.push("\treturn map[string]any{\"ok\": true, \"items\": _items, \"next_cursor\": _nextCursor}, nil".to_string());
                } else {
                    lines.push("\t_outItems := make([]map[string]any, 0, len(_items))".to_string());
                    lines.push("\tfor _, _it := range _items {".to_string());
                    emit_go_include_map(&mut lines);
                    lines.push("\t}".to_string());
                    lines.push("\treturn map[string]any{\"ok\": true, \"items\": _outItems, \"next_cursor\": _nextCursor}, nil".to_string());
                }
            } else {
                let lim = where_limit.unwrap_or(100);
                let where_sql = if clauses.is_empty() {
                    String::new()
                } else {
                    format!(" WHERE {}", clauses.join(" AND "))
                };
                let order_sql = if order_by.is_empty() {
                    "ORDER BY id ASC".to_string()
                } else {
                    let parts: Vec<String> = order_by
                        .iter()
                        .map(|(col, dir)| format!("{} {}", snake_col(col), if dir.eq_ignore_ascii_case("desc") { "DESC" } else { "ASC" }))
                        .collect();
                    format!("ORDER BY {}", parts.join(", "))
                };
                let sql = format!("SELECT {sel_cols} FROM {tbl}{where_sql} {order_sql} LIMIT {lim}");
                let call_args = if qargs.is_empty() {
                    go_quote(&sql)
                } else {
                    format!("{}, {}", go_quote(&sql), qargs.join(", "))
                };
                lines.push(format!("\trows, err := s.pool.Query(ctx, {call_args})"));
                lines.push("\tif err != nil { return nil, mapDBErr(err) }".to_string());
                lines.push("\tdefer rows.Close()".to_string());
                lines.push(format!("\t_items := make([]{sname}, 0)"));
                lines.push("\tfor rows.Next() {".to_string());
                lines.push(format!("\t\titem, err := {scan_fn}(rows)"));
                lines.push("\t\tif err != nil { return nil, mapDBErr(err) }".to_string());
                if !base_pols.is_empty() && principal_info.is_some() {
                    let pv = principal_info.unwrap().0;
                    let empty_b = BTreeMap::new();
                    let conds: Vec<String> = base_pols
                        .iter()
                        .map(|pol| {
                            let mut am = BTreeMap::new();
                            am.insert("actor".to_string(), go_local_ident(pv));
                            am.insert("row".to_string(), "item".to_string());
                            format!("({})", emit_bool_expr(&pol.expr, &empty_b, enum_values, &am))
                        })
                        .collect();
                    lines.push(format!("\t\tif !({}) {{ continue }}", conds.join(" && ")));
                }
                lines.push("\t\t_items = append(_items, item)".to_string());
                lines.push("\t}".to_string());
                lines.push("\tif err := rows.Err(); err != nil { return nil, mapDBErr(err) }".to_string());
                if includes.is_empty() {
                    lines.push("\treturn map[string]any{\"ok\": true, \"items\": _items}, nil".to_string());
                } else {
                    lines.push("\t_outItems := make([]map[string]any, 0, len(_items))".to_string());
                    lines.push("\tfor _, _it := range _items {".to_string());
                    emit_go_include_map(&mut lines);
                    lines.push("\t}".to_string());
                    lines.push("\treturn map[string]any{\"ok\": true, \"items\": _outItems}, nil".to_string());
                }
            }
            lines.push("}".to_string());
        }
    } else if let Some(Stmt::Lookup {
        entity,
        key,
        reject,
        ..
    }) = q.body.iter().find(|s| matches!(s, Stmt::Lookup { .. }))
    {
        if let Some(ent) = entities.get(entity.as_str()) {
            let tbl = table_name(entity);
            let sel_cols = ent
                .fields
                .iter()
                .map(|f| sql_select_expr(f, refinements))
                .collect::<Vec<_>>()
                .join(", ");
            let scan_fn = format!("scan{}", go_export_name(entity));
            let empty_b = BTreeMap::new();
            let empty_a = BTreeMap::new();
            let k_expr = emit_expr(key, &empty_b, enum_values, &empty_a);
            let rc = reject.as_deref().unwrap_or("NOT_FOUND");
            let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid");
            lines.push(format!("\t_item, _err := {scan_fn}(s.pool.QueryRow(ctx, {}, {k_expr}))", go_quote(&sql)));
            lines.push(format!("\tif errors.Is(_err, pgx.ErrNoRows) {{ return nil, &apiError{{Status: http.StatusNotFound, Code: {}}} }}", go_quote(rc)));
            lines.push("\tif _err != nil { return nil, mapDBErr(_err) }".to_string());
            lines.push("\treturn _item, nil".to_string());
            lines.push("}".to_string());
        }
    } else {
        lines.push("\treturn map[string]any{\"ok\": true, \"items\": []any{}}, nil".to_string());
        lines.push("}".to_string());
    }

    lines.push(String::new());
    lines.push(format!("func (s *server) {post_fn}(w http.ResponseWriter, r *http.Request) {{"));
    if let Some((_, pdecl)) = principal_info {
        let pstruct = go_export_name(&pdecl.name);
        lines.push(format!("\tvar _actor {pstruct}"));
        lines.push("\tif _ok, _errCode := verifyJWTPrincipal(r, s.jwtSecret, &_actor); !_ok { writeError(w, http.StatusUnauthorized, _errCode); return }".to_string());
    }
    lines.push(format!("\tvar input {input_struct}"));
    lines.push("\tif err := json.NewDecoder(r.Body).Decode(&input); err != nil { writeError(w, http.StatusBadRequest, \"INVALID_JSON\"); return }".to_string());
    if principal_info.is_some() {
        lines.push(format!("\t_res, _apiErr := s.{exec_fn}(r.Context(), _actor, input)"));
    } else {
        lines.push(format!("\t_res, _apiErr := s.{exec_fn}(r.Context(), input)"));
    }
    lines.push("\tif _apiErr != nil { writeError(w, _apiErr.Status, _apiErr.Code); return }".to_string());
    lines.push("\twriteJSON(w, http.StatusOK, _res)".to_string());
    lines.push("}".to_string());
    lines.push(String::new());

    lines.push(format!("func (s *server) {get_fn}(w http.ResponseWriter, r *http.Request) {{"));
    if let Some((_, pdecl)) = principal_info {
        let pstruct = go_export_name(&pdecl.name);
        lines.push(format!("\tvar _actor {pstruct}"));
        lines.push("\tif _ok, _errCode := verifyJWTPrincipal(r, s.jwtSecret, &_actor); !_ok { writeError(w, http.StatusUnauthorized, _errCode); return }".to_string());
    }
    lines.push("\t_qs := r.URL.Query()".to_string());
    lines.push("\t_ = _qs".to_string());
    lines.push(format!("\tvar input {input_struct}"));
    for p in &non_principal_params {
        let gfield = go_export_name(&p.name);
        let pname = &p.name;
        let is_opt = unwrap_optional(&p.type_name).is_some();
        let base = resolve_base(unwrap_optional(&p.type_name).unwrap_or(&p.type_name), refinements);
        lines.push(format!("\tif _v := _qs.Get({}); _v != \"\" {{", go_quote(pname)));
        match base {
            "Int" => {
                lines.push("\t\tif _n, _e := strconv.ParseInt(_v, 10, 32); _e == nil {".to_string());
                if is_opt {
                    lines.push(format!("\t\t\t_n32 := int32(_n); input.{gfield} = &_n32"));
                } else {
                    lines.push(format!("\t\t\tinput.{gfield} = int32(_n)"));
                }
                lines.push("\t\t}".to_string());
            }
            "Quantity" | "Timestamp" => {
                lines.push("\t\tif _n, _e := strconv.ParseInt(_v, 10, 64); _e == nil {".to_string());
                if is_opt {
                    lines.push(format!("\t\t\tinput.{gfield} = &_n"));
                } else {
                    lines.push(format!("\t\t\tinput.{gfield} = _n"));
                }
                lines.push("\t\t}".to_string());
            }
            "Currency" => {
                lines.push("\t\tif _f, _e := strconv.ParseFloat(_v, 64); _e == nil {".to_string());
                lines.push(format!("\t\t\tinput.{gfield} = _f"));
                lines.push("\t\t}".to_string());
            }
            "Bool" => {
                lines.push("\t\tif _b, _e := strconv.ParseBool(_v); _e == nil {".to_string());
                if is_opt {
                    lines.push(format!("\t\t\tinput.{gfield} = &_b"));
                } else {
                    lines.push(format!("\t\t\tinput.{gfield} = _b"));
                }
                lines.push("\t\t}".to_string());
            }
            _ => {
                if is_opt {
                    lines.push(format!("\t\t_sv := _v; input.{gfield} = &_sv"));
                } else {
                    lines.push(format!("\t\tinput.{gfield} = _v"));
                }
            }
        }
        lines.push("\t}".to_string());
    }
    if is_page {
        lines.push("\tif _v := _qs.Get(\"cursor\"); _v != \"\" { _cv := _v; input.Cursor = &_cv }".to_string());
        lines.push("\tif _v := _qs.Get(\"limit\"); _v != \"\" { if _n, _e := strconv.ParseInt(_v, 10, 64); _e == nil { input.Limit = &_n } }".to_string());
    }
    if principal_info.is_some() {
        lines.push(format!("\t_res, _apiErr := s.{exec_fn}(r.Context(), _actor, input)"));
    } else {
        lines.push(format!("\t_res, _apiErr := s.{exec_fn}(r.Context(), input)"));
    }
    lines.push("\tif _apiErr != nil { writeError(w, _apiErr.Status, _apiErr.Code); return }".to_string());
    lines.push("\twriteJSON(w, http.StatusOK, _res)".to_string());
    lines.push("}".to_string());
    lines.join("\n")
}

fn emit_step_input_builder(
    target_con: &Contract,
    args: &[(String, Expr)],
    system: &System,
    refinements: &BTreeMap<String, Refinement>,
    enum_values: &BTreeSet<String>,
) -> String {
    let empty_sr = BTreeMap::new();
    emit_step_input_builder_with_results(target_con, args, system, refinements, enum_values, &empty_sr)
}

fn emit_step_input_builder_with_results(
    target_con: &Contract,
    args: &[(String, Expr)],
    system: &System,
    refinements: &BTreeMap<String, Refinement>,
    enum_values: &BTreeSet<String>,
    result_to_step: &BTreeMap<String, String>,
) -> String {
    let input_struct = format!("{}Input", go_export_name(&target_con.name));
    let mut fields = Vec::new();
    for p in &target_con.params {
        if system.principals.iter().any(|pr| pr.name == p.type_name) {
            continue;
        }
        let gf = go_export_name(&p.name);
        let is_opt = unwrap_optional(&p.type_name).is_some();
        if is_opt {
            continue;
        }
        let base = resolve_base(&p.type_name, refinements);
        let val_code = if let Some((_, expr)) = args.iter().find(|(k, _)| k == &p.name) {
            match expr {
                Expr::Name(n) => {
                    if enum_values.contains(n) {
                        go_quote(n)
                    } else if let Some(step_nm) = result_to_step.get(n) {
                        if is_currency_type(&p.type_name, refinements) {
                            format!("_stepResults[{}]", go_quote(step_nm))
                        } else {
                            match base {
                                "Int" => format!("asInt32(_stepResults[{}])", go_quote(step_nm)),
                                "Quantity" | "Timestamp" => format!("asInt64(_stepResults[{}])", go_quote(step_nm)),
                                "Bool" => format!("asBool(_stepResults[{}])", go_quote(step_nm)),
                                _ => format!("asString(_stepResults[{}])", go_quote(step_nm)),
                            }
                        }
                    } else if is_currency_type(&p.type_name, refinements) {
                        format!("_wfInput[{}]", go_quote(n))
                    } else {
                        match base {
                            "Int" => format!("asInt32(_wfInput[{}])", go_quote(n)),
                            "Quantity" | "Timestamp" => format!("asInt64(_wfInput[{}])", go_quote(n)),
                            "Bool" => format!("asBool(_wfInput[{}])", go_quote(n)),
                            _ => format!("asString(_wfInput[{}])", go_quote(n)),
                        }
                    }
                }
                Expr::Field(obj, fld) => {
                    if let Expr::Name(n) = obj.as_ref() {
                        if let Some(step_nm) = result_to_step.get(n) {
                            let lookup = format!("func() any {{ if _m, _ok := _stepResults[{}].(map[string]any); _ok {{ return _m[{}] }}; return nil }}()", go_quote(step_nm), go_quote(fld));
                            match base {
                                "Int" => format!("asInt32({lookup})"),
                                "Quantity" | "Timestamp" => format!("asInt64({lookup})"),
                                "Bool" => format!("asBool({lookup})"),
                                _ => format!("asString({lookup})"),
                            }
                        } else {
                            continue;
                        }
                    } else {
                        continue;
                    }
                }
                Expr::IntLit(i) => i.to_string(),
                Expr::StrLit(s) => go_quote(s),
                Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
                _ => continue,
            }
        } else {
            continue;
        };
        fields.push(format!("{gf}: {val_code}"));
    }
    format!("{input_struct}{{ {} }}", fields.join(", "))
}

fn emit_fabric_helpers(system: &System) -> String {
    let non_forge: Vec<&FabricDecl> = system.fabrics.iter().filter(|f| f.lang != "forge").collect();
    if non_forge.is_empty() {
        return String::new();
    }
    let mut out = String::from(
        "func invokeFabric(ctx context.Context, fabricName, lang, relSource, fnName string, args []any, timeoutMs int64, idempotencyKey string) (any, *apiError) {\n\
\tif timeoutMs < 100 { timeoutMs = 100 }\n\
\tbinName := \"fabric\"\n\
\tif runtime.GOOS == \"windows\" { binName = \"fabric.exe\" }\n\
\tvar candidates []string\n\
\tif v := os.Getenv(\"SKYLANG_FABRIC_\" + strings.ToUpper(fabricName) + \"_BIN\"); v != \"\" { candidates = append(candidates, v) }\n\
\tif d := os.Getenv(\"SKYLANG_FABRICS_DIR\"); d != \"\" { candidates = append(candidates, filepath.Join(d, fabricName, binName)) }\n\
\tif exe, err := os.Executable(); err == nil { candidates = append(candidates, filepath.Join(filepath.Dir(exe), \"fabrics\", fabricName, binName)) }\n\
\tcandidates = append(candidates, filepath.Join(\"fabrics\", fabricName, binName))\n\
\tvar chosen string\n\
\tfor _, c := range candidates {\n\
\t\tif fi, err := os.Stat(c); err == nil && !fi.IsDir() { chosen = c; break }\n\
\t}\n\
\tfctx, cancel := context.WithTimeout(ctx, time.Duration(timeoutMs)*time.Millisecond)\n\
\tdefer cancel()\n\
\tvar cmd *exec.Cmd\n\
\tif chosen != \"\" {\n\
\t\tcmd = exec.CommandContext(fctx, chosen, fnName)\n\
\t} else {\n\
\t\tsrc := filepath.Join(\"fabrics\", fabricName, filepath.Base(relSource))\n\
\t\tswitch lang {\n\
\t\tcase \"python\":\n\
\t\t\tpy := \"python3\"; if runtime.GOOS == \"windows\" { py = \"python\" }\n\
\t\t\tcmd = exec.CommandContext(fctx, py, src, fnName)\n\
\t\tcase \"typescript\", \"js\":\n\
\t\t\tcmd = exec.CommandContext(fctx, \"node\", src, fnName)\n\
\t\tcase \"go\":\n\
\t\t\tcmd = exec.CommandContext(fctx, \"go\", \"run\", src, fnName)\n\
\t\tcase \"rust\":\n\
\t\t\tmp := filepath.Join(\"fabrics\", fabricName, \"Cargo.toml\")\n\
\t\t\tcmd = exec.CommandContext(fctx, \"cargo\", \"run\", \"--quiet\", \"--manifest-path\", mp, \"--\", fnName)\n\
\t\tdefault:\n\
\t\t\treturn nil, &apiError{Status: http.StatusBadGateway, Code: \"FABRIC_BINARY_MISSING\"}\n\
\t\t}\n\
\t}\n\
\tif idempotencyKey != \"\" {\n\
\t\tcmd.Env = append(os.Environ(), \"SKYLANG_IDEMPOTENCY_KEY=\"+idempotencyKey)\n\
\t}\n\
\tpayload, _ := json.Marshal(map[string]any{\"idempotency_key\": idempotencyKey, \"fn\": fnName, \"args\": args})\n\
\tcmd.Stdin = bytes.NewReader(payload)\n\
\tvar stdout, stderr bytes.Buffer\n\
\tcmd.Stdout = &stdout\n\
\tcmd.Stderr = &stderr\n\
\trunErr := cmd.Run()\n\
\tif errors.Is(fctx.Err(), context.DeadlineExceeded) {\n\
\t\treturn nil, &apiError{Status: http.StatusGatewayTimeout, Code: \"FABRIC_TIMEOUT\"}\n\
\t}\n\
\tif runErr != nil {\n\
\t\treturn nil, &apiError{Status: http.StatusBadGateway, Code: \"FABRIC_RUNTIME_ERROR\"}\n\
\t}\n\
\tvar parsed map[string]any\n\
\tif err := json.Unmarshal(stdout.Bytes(), &parsed); err != nil {\n\
\t\treturn nil, &apiError{Status: http.StatusBadGateway, Code: \"FABRIC_RUNTIME_ERROR\"}\n\
\t}\n\
\tok, _ := parsed[\"ok\"].(bool)\n\
\tif !ok {\n\
\t\tcode := asString(parsed[\"error\"])\n\
\t\tif code == \"\" { code = \"FABRIC_RUNTIME_ERROR\" }\n\
\t\treturn nil, &apiError{Status: http.StatusBadGateway, Code: code}\n\
\t}\n\
\treturn parsed[\"value\"], nil\n\
}\n\n",
    );
    for fab in non_forge {
        let timeout = fab.timeout_ms.unwrap_or(5000).max(100);
        for sig in &fab.functions {
            let short_fn = sig.name.rsplit('.').next().unwrap_or(&sig.name);
            let helper = format!("fabric{}_{}", go_export_name(&fab.name), go_export_name(short_fn));
            out.push_str(&format!(
                "func (s *server) {helper}(ctx context.Context, args []any, idemKey string) (any, *apiError) {{\n\treturn invokeFabric(ctx, {}, {}, {}, {}, args, {timeout}, idemKey)\n}}\n\n",
                go_quote(&fab.name),
                go_quote(&fab.lang),
                go_quote(&fab.path),
                go_quote(short_fn),
            ));
        }
    }
    out
}

fn emit_seam_expr_go(expr: &Expr, ev_var: &str, params: &BTreeSet<String>, locals: &BTreeSet<String>) -> String {
    match expr {
        Expr::IntLit(i) => i.to_string(),
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::StrLit(s) => go_quote(s),
        Expr::NullLit => "nil".to_string(),
        Expr::Name(n) => {
            if n == ev_var {
                "_event".to_string()
            } else if locals.contains(n) {
                go_local_ident(n)
            } else if params.contains(n) {
                format!("_params[{}]", go_quote(n))
            } else {
                go_quote(n)
            }
        }
        Expr::Field(obj, fld) => {
            let o = emit_seam_expr_go(obj, ev_var, params, locals);
            format!(
                "func() any {{ if _m, _ok := ({o}).(map[string]any); _ok {{ return _m[{}] }}; return nil }}()",
                go_quote(fld)
            )
        }
        Expr::Binary(l, op, r) => {
            let ls = emit_seam_expr_go(l, ev_var, params, locals);
            let rs = emit_seam_expr_go(r, ev_var, params, locals);
            match op.as_str() {
                "!=" => format!("({ls} != {rs})"),
                "&&" | "and" => format!("(asBool({ls}) && asBool({rs}))"),
                "||" | "or" => format!("(asBool({ls}) || asBool({rs}))"),
                _ => format!("({ls} == {rs})"),
            }
        }
        _ => "nil".to_string(),
    }
}

fn emit_seam_stmt_go(
    stmt: &SeamStmt,
    system: &System,
    ev_var: &str,
    params: &BTreeSet<String>,
    locals: &mut BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    enum_values: &BTreeSet<String>,
    indent: &str,
    out: &mut Vec<String>,
) {
    match stmt {
        SeamStmt::Match { arms, .. } => {
            out.push(format!("{indent}switch _evType {{"));
            for arm in arms {
                let mut inner_l = locals.clone();
                if arm.pattern_kind == "wildcard" {
                    out.push(format!("{indent}default:"));
                } else {
                    let aname = arm.name.as_deref().unwrap_or("");
                    out.push(format!("{indent}case {}:", go_quote(aname)));
                    for b in &arm.bindings {
                        inner_l.insert(b.clone());
                        let lb = go_local_ident(b);
                        out.push(format!("{indent}\t{lb} := _event[{}]; _ = {lb}", go_quote(b)));
                    }
                }
                for st in &arm.body {
                    emit_seam_stmt_go(st, system, ev_var, params, &mut inner_l, refinements, enum_values, &format!("{indent}\t"), out);
                }
            }
            out.push(format!("{indent}}}"));
        }
        SeamStmt::Invoke { contract, args, .. } => {
            if let Some(target_con) = system.contracts.iter().find(|c| c.name == *contract) {
                if contract_principal_param(target_con, &system.principals).is_some() {
                    return;
                }
                let input_struct = format!("{}Input", go_export_name(&target_con.name));
                let mut fields = Vec::new();
                for p in &target_con.params {
                    if system.principals.iter().any(|pr| pr.name == p.type_name) {
                        continue;
                    }
                    if unwrap_optional(&p.type_name).is_some() {
                        continue;
                    }
                    let gf = go_export_name(&p.name);
                    let base = resolve_base(&p.type_name, refinements);
                    let code = if let Some((_, expr)) = args.iter().find(|(k, _)| k == &p.name) {
                        match expr {
                            Expr::Name(n) if enum_values.contains(n) => go_quote(n),
                            Expr::IntLit(i) => i.to_string(),
                            Expr::StrLit(s) => go_quote(s),
                            Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
                            other => {
                                let av = emit_seam_expr_go(other, ev_var, params, locals);
                                if is_currency_type(&p.type_name, refinements) {
                                    av
                                } else {
                                    match base {
                                        "Int" => format!("asInt32({av})"),
                                        "Quantity" | "Timestamp" => format!("asInt64({av})"),
                                        "Bool" => format!("asBool({av})"),
                                        _ => format!("asString({av})"),
                                    }
                                }
                            }
                        }
                    } else {
                        continue;
                    };
                    fields.push(format!("{gf}: {code}"));
                }
                let exec_fn = format!("exec{}", go_export_name(contract));
                out.push(format!(
                    "{indent}if _, _se := s.{exec_fn}(r.Context(), {input_struct}{{ {} }}, newUUIDv4()); _se != nil {{ writeError(w, _se.Status, _se.Code); return }}",
                    fields.join(", ")
                ));
            }
        }
        SeamStmt::Ensure { condition, reject, .. } => {
            let c = emit_seam_expr_go(condition, ev_var, params, locals);
            out.push(format!("{indent}if !asBool({c}) {{ writeError(w, http.StatusBadRequest, {}); return }}", go_quote(reject)));
        }
        SeamStmt::Let { binding, value, .. } => {
            let v = emit_seam_expr_go(value, ev_var, params, locals);
            locals.insert(binding.clone());
            let lb = go_local_ident(binding);
            out.push(format!("{indent}{lb} := {v}; _ = {lb}"));
        }
        SeamStmt::If { condition, then_body, else_body, .. } => {
            let c = emit_seam_expr_go(condition, ev_var, params, locals);
            out.push(format!("{indent}if asBool({c}) {{"));
            let mut tl = locals.clone();
            for st in then_body {
                emit_seam_stmt_go(st, system, ev_var, params, &mut tl, refinements, enum_values, &format!("{indent}\t"), out);
            }
            if !else_body.is_empty() {
                out.push(format!("{indent}}} else {{"));
                let mut el = locals.clone();
                for st in else_body {
                    emit_seam_stmt_go(st, system, ev_var, params, &mut el, refinements, enum_values, &format!("{indent}\t"), out);
                }
            }
            out.push(format!("{indent}}}"));
        }
        _ => {}
    }
}

fn emit_seam_handlers_go(
    system: &System,
    seam: &Seam,
    refinements: &BTreeMap<String, Refinement>,
    enum_values: &BTreeSet<String>,
) -> String {
    let sname = &seam.name;
    let gn = go_export_name(sname);
    let ev_var = seam.stitch_param.as_deref().unwrap_or("event");
    let params: BTreeSet<String> = seam.params.iter().map(|p| p.name.clone()).collect();
    let mut locals = BTreeSet::new();
    let mut body_lines = Vec::new();
    for st in &seam.on_stitch_body {
        emit_seam_stmt_go(st, system, ev_var, &params, &mut locals, refinements, enum_values, "\t", &mut body_lines);
    }
    format!(
        "func (s *server) handleSeamEvents{gn}(w http.ResponseWriter, r *http.Request) {{\n\
\tfl, ok := w.(http.Flusher)\n\
\tif !ok {{ writeError(w, http.StatusInternalServerError, \"STREAMING_UNSUPPORTED\"); return }}\n\
\tw.Header().Set(\"Content-Type\", \"text/event-stream\")\n\
\tw.Header().Set(\"Cache-Control\", \"no-cache\")\n\
\tw.Header().Set(\"Connection\", \"keep-alive\")\n\
\tch := s.sse.subscribe({})\n\
\tdefer s.sse.unsubscribe({}, ch)\n\
\t_, _ = w.Write([]byte(\": connected\\n\\n\"))\n\
\tfl.Flush()\n\
\tfor {{\n\
\t\tselect {{\n\
\t\tcase msg := <-ch:\n\
\t\t\t_, _ = fmt.Fprintf(w, \"event: stitch\\ndata: %s\\n\\n\", msg)\n\
\t\t\tfl.Flush()\n\
\t\tcase <-r.Context().Done():\n\
\t\t\treturn\n\
\t\t}}\n\
\t}}\n\
}}\n\n\
func (s *server) handleSeamPost{gn}(w http.ResponseWriter, r *http.Request) {{\n\
\tvar _body map[string]any\n\
\tif err := json.NewDecoder(r.Body).Decode(&_body); err != nil {{ writeError(w, http.StatusBadRequest, \"INVALID_JSON\"); return }}\n\
\t_event, _ok := _body[\"event\"].(map[string]any)\n\
\tif !_ok || _event == nil {{ _event = _body }}\n\
\t_params, _ := _body[\"params\"].(map[string]any)\n\
\tif _params == nil {{ _params = map[string]any{{}} }}\n\
\t_evType := asString(_event[\"type\"])\n\
\tif _evType == \"\" {{ writeError(w, http.StatusBadRequest, \"INVALID_STITCH_EVENT\"); return }}\n\
\t_ = _params\n\
{}\n\
\t_frame, _ := json.Marshal(map[string]any{{\"seam\": {}, \"event\": _event, \"ok\": true}})\n\
\ts.sse.broadcast({}, string(_frame))\n\
\twriteJSON(w, http.StatusOK, map[string]any{{\"ok\": true, \"seam\": {}, \"eventType\": _evType}})\n\
}}\n",
        go_quote(sname),
        go_quote(sname),
        body_lines.join("\n"),
        go_quote(sname),
        go_quote(sname),
        go_quote(sname),
    )
}

fn emit_workflow_handler(
    system: &System,
    wf: &WorkflowDecl,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    let h_name = format!("handleWorkflow{}", go_export_name(&wf.name));
    let wf_name = &wf.name;
    let principal_info = wf.params.iter().find_map(|p| {
        system
            .principals
            .iter()
            .find(|pr| pr.name == p.type_name)
            .map(|pr| (p.name.as_str(), pr))
    });

    let mut lines = vec![format!("func (s *server) {h_name}(w http.ResponseWriter, r *http.Request) {{")];
    if let Some((_, pdecl)) = principal_info {
        let pstruct = go_export_name(&pdecl.name);
        lines.push(format!("\tvar _actor {pstruct}"));
        lines.push("\tif _ok, _errCode := verifyJWTPrincipal(r, s.jwtSecret, &_actor); !_ok { writeError(w, http.StatusUnauthorized, _errCode); return }".to_string());
    }
    lines.push("\tvar _wfInput map[string]any".to_string());
    lines.push("\tif err := json.NewDecoder(r.Body).Decode(&_wfInput); err != nil { writeError(w, http.StatusBadRequest, \"INVALID_JSON\"); return }".to_string());
    lines.push("\t_runID := asString(_wfInput[\"runId\"])".to_string());
    lines.push("\tif _runID == \"\" { _runID = newUUIDv4() }".to_string());
    lines.push("\t_wfJSON, _ := json.Marshal(_wfInput)".to_string());
    lines.push("\tctx := r.Context()".to_string());
    lines.push(format!(
        "\tif _, _err := s.pool.Exec(ctx, \"INSERT INTO lx_workflow_runs (run_id, workflow_name, input_json, status, completed_steps, outcomes, step_results) VALUES ($1::TEXT::uuid, $2, $3::jsonb, 'running', '[]'::jsonb, '{{}}'::jsonb, '{{}}'::jsonb) ON CONFLICT (run_id) DO UPDATE SET status = 'running', error_code = NULL, updated_at = now()\", _runID, {}, string(_wfJSON)); _err != nil {{ writeDBErr(w, _err); return }}",
        go_quote(wf_name)
    ));
    lines.push("\t_completed := make([]string, 0)".to_string());
    lines.push("\t_outcomes := make(map[string]any)".to_string());
    lines.push("\t_stepResults := make(map[string]any)".to_string());
    lines.push("\t_ = _stepResults".to_string());
    lines.push("\t_compStack := make([]int32, 0)".to_string());
    lines.push("\t_failedErr := \"\"".to_string());

    let mut result_to_step: BTreeMap<String, String> = BTreeMap::new();
    let mut step_idx: i32 = 0;
    let mut comp_arms = Vec::new();
    for step in &wf.steps {
        match step {
            WorkflowStep::Invoke {
                name,
                contract,
                args,
                compensate_contract,
                compensate_args,
                ..
            } => {
                if let Some(target_con) = system.contracts.iter().find(|c| c.name == *contract) {
                    let input_expr = emit_step_input_builder_with_results(target_con, args, system, refinements, enum_values, &result_to_step);
                    let exec_fn = format!("exec{}", go_export_name(contract));
                    let call_expr = if contract_principal_param(target_con, &system.principals).is_some() {
                        format!("s.{exec_fn}(ctx, _actor, {input_expr}, newUUIDv4())")
                    } else {
                        format!("s.{exec_fn}(ctx, {input_expr}, newUUIDv4())")
                    };
                    lines.push("\tif _failedErr == \"\" {".to_string());
                    lines.push(format!("\t\t_resBytes, _apiErr := {call_expr}"));
                    lines.push("\t\tif _apiErr == nil {".to_string());
                    lines.push("\t\t\tvar _resObj map[string]any; _ = json.Unmarshal(_resBytes, &_resObj)".to_string());
                    lines.push("\t\t\tvar _outPtr *string".to_string());
                    lines.push(format!(
                        "\t\t\tif _ov, _ok := _resObj[\"outcome\"].(string); _ok && _ov != \"\" {{ _oc := _ov; _outPtr = &_oc; _outcomes[{}] = _ov }}",
                        go_quote(name)
                    ));
                    lines.push(format!(
                        "\t\t\tif _, _sErr := s.pool.Exec(ctx, \"INSERT INTO lx_workflow_steps (run_id, step_index, step_name, status, outcome) VALUES ($1::TEXT::uuid, $2, $3, 'completed', $4) ON CONFLICT (run_id, step_index) DO UPDATE SET status = 'completed', outcome = EXCLUDED.outcome, error_code = NULL, updated_at = now()\", _runID, int32({step_idx}), {}, _outPtr); _sErr != nil {{ writeDBErr(w, _sErr); return }}",
                        go_quote(name)
                    ));
                    lines.push(format!("\t\t\t_completed = append(_completed, {})", go_quote(name)));
                    lines.push("\t\t\t_cb, _ := json.Marshal(_completed); _ob, _ := json.Marshal(_outcomes)".to_string());
                    lines.push("\t\t\tif _, _uErr := s.pool.Exec(ctx, \"UPDATE lx_workflow_runs SET completed_steps = $2::jsonb, outcomes = $3::jsonb, updated_at = now() WHERE run_id = $1::TEXT::uuid\", _runID, string(_cb), string(_ob)); _uErr != nil { writeDBErr(w, _uErr); return }".to_string());
                    if let Some(ref comp_name) = compensate_contract {
                        lines.push(format!("\t\t\t_compStack = append(_compStack, int32({step_idx}))"));
                        if let Some(comp_con) = system.contracts.iter().find(|c| c.name == *comp_name) {
                            let comp_input = emit_step_input_builder_with_results(comp_con, compensate_args, system, refinements, enum_values, &result_to_step);
                            let comp_fn = format!("exec{}", go_export_name(comp_name));
                            let comp_call = if contract_principal_param(comp_con, &system.principals).is_some() {
                                format!("s.{comp_fn}(ctx, _actor, {comp_input}, newUUIDv4())")
                            } else {
                                format!("s.{comp_fn}(ctx, {comp_input}, newUUIDv4())")
                            };
                            comp_arms.push((step_idx, comp_call));
                        }
                    }
                    lines.push("\t\t} else {".to_string());
                    lines.push(format!(
                        "\t\t\tif _, _sErr := s.pool.Exec(ctx, \"INSERT INTO lx_workflow_steps (run_id, step_index, step_name, status, error_code) VALUES ($1::TEXT::uuid, $2, $3, 'failed', $4) ON CONFLICT (run_id, step_index) DO UPDATE SET status = 'failed', error_code = EXCLUDED.error_code, updated_at = now()\", _runID, int32({step_idx}), {}, _apiErr.Code); _sErr != nil {{ writeDBErr(w, _sErr); return }}",
                        go_quote(name)
                    ));
                    lines.push("\t\t\t_failedErr = _apiErr.Code".to_string());
                    lines.push("\t\t}".to_string());
                    lines.push("\t}".to_string());
                    step_idx += 1;
                }
            }
            WorkflowStep::Call {
                name,
                function,
                args,
                result,
                retries,
                timeout_ms,
                ..
            } => {
                if let Some((fab_name, fn_short)) = function.split_once('.') {
                    if let Some(fab) = system.fabrics.iter().find(|f| f.name == fab_name && f.lang != "forge") {
                        let sig_opt = fab.functions.iter().find(|s| s.name.rsplit('.').next() == Some(fn_short));
                        let ordered_params: Vec<&str> = sig_opt
                            .map(|s| s.params.iter().map(|p| p.name.as_str()).collect())
                            .unwrap_or_else(|| args.iter().map(|(k, _)| k.as_str()).collect());
                        let mut arg_exprs = Vec::new();
                        for pname in ordered_params {
                            if let Some((_, aexpr)) = args.iter().find(|(k, _)| k == pname) {
                                let code = match aexpr {
                                    Expr::Name(n) => {
                                        if let Some(sn) = result_to_step.get(n) {
                                            format!("_stepResults[{}]", go_quote(sn))
                                        } else {
                                            format!("_wfInput[{}]", go_quote(n))
                                        }
                                    }
                                    Expr::IntLit(i) => i.to_string(),
                                    Expr::StrLit(s) => go_quote(s),
                                    Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
                                    _ => "nil".to_string(),
                                };
                                arg_exprs.push(code);
                            } else {
                                arg_exprs.push("nil".to_string());
                            }
                        }
                        let tout = timeout_ms.unwrap_or_else(|| fab.timeout_ms.unwrap_or(5000)).max(100);
                        let max_tries = (*retries).max(0);
                        lines.push("\tif _failedErr == \"\" {".to_string());
                        lines.push(format!("\t\t_fargs := []any{{{}}}", arg_exprs.join(", ")));
                        lines.push(format!("\t\t_fik := _runID + \":{name}\""));
                        lines.push("\t\tvar _callVal any; var _callErr *apiError".to_string());
                        lines.push(format!("\t\tfor _att := int64(0); _att <= {max_tries}; _att++ {{"));
                        lines.push(format!(
                            "\t\t\t_callVal, _callErr = invokeFabric(ctx, {}, {}, {}, {}, _fargs, {tout}, _fik)",
                            go_quote(&fab.name), go_quote(&fab.lang), go_quote(&fab.path), go_quote(fn_short)
                        ));
                        lines.push("\t\t\tif _callErr == nil { break }".to_string());
                        lines.push("\t\t}".to_string());
                        lines.push("\t\tif _callErr == nil {".to_string());
                        lines.push(format!("\t\t\t_stepResults[{}] = _callVal", go_quote(name)));
                        lines.push(format!("\t\t\t_completed = append(_completed, {})", go_quote(name)));
                        lines.push(format!(
                            "\t\t\tif _, _sErr := s.pool.Exec(ctx, \"INSERT INTO lx_workflow_steps (run_id, step_index, step_name, status) VALUES ($1::TEXT::uuid, $2, $3, 'completed') ON CONFLICT (run_id, step_index) DO UPDATE SET status = 'completed', error_code = NULL, updated_at = now()\", _runID, int32({step_idx}), {}); _sErr != nil {{ writeDBErr(w, _sErr); return }}",
                            go_quote(name)
                        ));
                        lines.push("\t\t\t_cb, _ := json.Marshal(_completed); _srb, _ := json.Marshal(_stepResults)".to_string());
                        lines.push("\t\t\tif _, _uErr := s.pool.Exec(ctx, \"UPDATE lx_workflow_runs SET completed_steps = $2::jsonb, step_results = $3::jsonb, updated_at = now() WHERE run_id = $1::TEXT::uuid\", _runID, string(_cb), string(_srb)); _uErr != nil { writeDBErr(w, _uErr); return }".to_string());
                        lines.push("\t\t} else {".to_string());
                        lines.push(format!(
                            "\t\t\tif _, _sErr := s.pool.Exec(ctx, \"INSERT INTO lx_workflow_steps (run_id, step_index, step_name, status, error_code) VALUES ($1::TEXT::uuid, $2, $3, 'failed', $4) ON CONFLICT (run_id, step_index) DO UPDATE SET status = 'failed', error_code = EXCLUDED.error_code, updated_at = now()\", _runID, int32({step_idx}), {}, _callErr.Code); _sErr != nil {{ writeDBErr(w, _sErr); return }}",
                            go_quote(name)
                        ));
                        lines.push("\t\t\t_failedErr = _callErr.Code".to_string());
                        lines.push("\t\t}".to_string());
                        lines.push("\t}".to_string());
                        if let Some(rn) = result {
                            result_to_step.insert(rn.clone(), name.clone());
                        }
                        step_idx += 1;
                    }
                }
            }
            _ => {}
        }
    }

    lines.push("\tif _failedErr != \"\" {".to_string());
    lines.push("\t\t_hasComp := len(_compStack) > 0".to_string());
    lines.push("\t\tif _hasComp {".to_string());
    lines.push("\t\t\tif _, _e := s.pool.Exec(ctx, \"UPDATE lx_workflow_runs SET status = 'compensating', error_code = $2, updated_at = now() WHERE run_id = $1::TEXT::uuid\", _runID, _failedErr); _e != nil { writeDBErr(w, _e); return }".to_string());
    lines.push("\t\t\tfor _ci := len(_compStack) - 1; _ci >= 0; _ci-- {".to_string());
    lines.push("\t\t\t\t_cidx := _compStack[_ci]".to_string());
    for (cidx, ccall) in &comp_arms {
        lines.push(format!("\t\t\t\tif _cidx == int32({cidx}) {{ _, _ = {ccall} }}"));
    }
    lines.push("\t\t\t\tif _, _e := s.pool.Exec(ctx, \"UPDATE lx_workflow_steps SET status = 'compensated', updated_at = now() WHERE run_id = $1::TEXT::uuid AND step_index = $2\", _runID, _cidx); _e != nil { writeDBErr(w, _e); return }".to_string());
    lines.push("\t\t\t}".to_string());
    lines.push("\t\t}".to_string());
    lines.push("\t\t_finalStatus := \"failed\"; if _hasComp { _finalStatus = \"compensated\" }".to_string());
    lines.push("\t\tif _, _e := s.pool.Exec(ctx, \"UPDATE lx_workflow_runs SET status = $2, error_code = $3, updated_at = now() WHERE run_id = $1::TEXT::uuid\", _runID, _finalStatus, _failedErr); _e != nil { writeDBErr(w, _e); return }".to_string());
    lines.push("\t\twriteJSON(w, http.StatusOK, map[string]any{\"ok\": false, \"runId\": _runID, \"status\": _finalStatus, \"error\": _failedErr, \"completedSteps\": _completed})".to_string());
    lines.push("\t\treturn".to_string());
    lines.push("\t}".to_string());
    lines.push("\t_cb, _ := json.Marshal(_completed); _ob, _ := json.Marshal(_outcomes)".to_string());
    lines.push("\tif _, _e := s.pool.Exec(ctx, \"UPDATE lx_workflow_runs SET status = 'completed', completed_steps = $2::jsonb, outcomes = $3::jsonb, updated_at = now() WHERE run_id = $1::TEXT::uuid\", _runID, string(_cb), string(_ob)); _e != nil { writeDBErr(w, _e); return }".to_string());
    lines.push("\twriteJSON(w, http.StatusOK, map[string]any{\"ok\": true, \"runId\": _runID, \"status\": \"completed\", \"completedSteps\": _completed, \"outcomes\": _outcomes})".to_string());
    lines.push("}".to_string());
    lines.join("\n")
}

/// Emit a complete standalone Go 1.22+ (`net/http` + `pgx/v5` + PostgreSQL 16) module for `system`.
pub fn emit_go_pgx_files(
    system: &System,
    openapi_json: &str,
) -> Result<BTreeMap<String, String>, String> {
    let refinements: BTreeMap<String, Refinement> = system
        .refinements
        .iter()
        .map(|r| (r.name.clone(), r.clone()))
        .collect();
    let entities: BTreeMap<&str, &Entity> = system
        .entities
        .iter()
        .map(|e| (e.name.as_str(), e))
        .collect();
    let enum_values = collect_enum_values(system);
    let bound_seams: Vec<&Seam> = system.seams.iter().filter(|s| s.binds.is_some()).collect();
    let has_seams = !bound_seams.is_empty();
    let pkg_name = format!("{}-go", snake_col(&system.name).replace('_', "-"));

    let mut body = Vec::new();
    body.push(format!("const openapiJSON = {}", go_quote(openapi_json)));
    body.push(String::new());
    if has_seams {
        body.push(
            "type sseHub struct {\n\
\tmu   sync.Mutex\n\
\tsubs map[string]map[chan string]struct{}\n\
}\n\n\
func newSSEHub() *sseHub {\n\
\treturn &sseHub{subs: make(map[string]map[chan string]struct{})}\n\
}\n\n\
func (h *sseHub) subscribe(name string) chan string {\n\
\th.mu.Lock(); defer h.mu.Unlock()\n\
\tif h.subs[name] == nil { h.subs[name] = make(map[chan string]struct{}) }\n\
\tch := make(chan string, 32)\n\
\th.subs[name][ch] = struct{}{}\n\
\treturn ch\n\
}\n\n\
func (h *sseHub) unsubscribe(name string, ch chan string) {\n\
\th.mu.Lock(); defer h.mu.Unlock()\n\
\tif m := h.subs[name]; m != nil { delete(m, ch) }\n\
}\n\n\
func (h *sseHub) broadcast(name, msg string) {\n\
\th.mu.Lock(); defer h.mu.Unlock()\n\
\tfor ch := range h.subs[name] {\n\
\t\tselect { case ch <- msg: default: }\n\
\t}\n\
}\n\n"
                .to_string(),
        );
    }
    let sse_field = if has_seams { "\tsse              *sseHub\n" } else { "" };
    body.push(format!(
        "type server struct {{\n\
\tpool             *pgxpool.Pool\n\
\tjwtSecret        string\n\
\tcorsOrigins      []string\n\
{sse_field}\
\thttpRequests     atomic.Uint64\n\
\tinvariantRejects atomic.Uint64\n\
\tworkflowRuns     atomic.Uint64\n\
}}\n\n"
    ));
    body.push(
        "type apiError struct {\n\
\tStatus int\n\
\tCode   string\n\
}\n\n\
type statusRecorder struct {\n\
\thttp.ResponseWriter\n\
\tstatus int\n\
}\n\n\
func (sr *statusRecorder) WriteHeader(code int) {\n\
\tsr.status = code\n\
\tsr.ResponseWriter.WriteHeader(code)\n\
}\n\n\
func (sr *statusRecorder) Flush() {\n\
\tif fl, ok := sr.ResponseWriter.(http.Flusher); ok {\n\
\t\tfl.Flush()\n\
\t}\n\
}\n\n\
func (sr *statusRecorder) Unwrap() http.ResponseWriter {\n\
\treturn sr.ResponseWriter\n\
}\n\n\
func writeJSON(w http.ResponseWriter, status int, v any) {\n\
\tw.Header().Set(\"Content-Type\", \"application/json\")\n\
\tw.WriteHeader(status)\n\
\t_ = json.NewEncoder(w).Encode(v)\n\
}\n\n\
func writeError(w http.ResponseWriter, status int, code string) {\n\
\twriteJSON(w, status, map[string]any{\"error\": code})\n\
}\n\n\
func mapDBErr(err error) *apiError {\n\
\tvar pgErr *pgconn.PgError\n\
\tif errors.As(err, &pgErr) && pgErr.Code == \"23505\" {\n\
\t\treturn &apiError{Status: http.StatusConflict, Code: \"DUPLICATE_RESOURCE\"}\n\
\t}\n\
\treturn &apiError{Status: http.StatusInternalServerError, Code: \"TRANSACTION_FAILURE\"}\n\
}\n\n\
func writeDBErr(w http.ResponseWriter, err error) {\n\
\tae := mapDBErr(err)\n\
\twriteError(w, ae.Status, ae.Code)\n\
}\n\n\
func newUUIDv4() string {\n\
\tvar b [16]byte\n\
\t_, _ = rand.Read(b[:])\n\
\tb[6] = (b[6] & 0x0f) | 0x40\n\
\tb[8] = (b[8] & 0x3f) | 0x80\n\
\treturn fmt.Sprintf(\"%08x-%04x-%04x-%04x-%012x\", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])\n\
}\n\n\
func (s *server) corsOriginFor(origin string) string {\n\
\tif origin == \"\" || len(s.corsOrigins) == 0 { return \"\" }\n\
\tfor _, entry := range s.corsOrigins {\n\
\t\tif entry == \"*\" { return \"*\" }\n\
\t\tif entry == origin { return origin }\n\
\t}\n\
\treturn \"\"\n\
}\n\n\
func (s *server) withTrace(next http.Handler) http.Handler {\n\
\treturn http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {\n\
\t\torigin := strings.TrimSpace(r.Header.Get(\"Origin\"))\n\
\t\tif allowed := s.corsOriginFor(origin); allowed != \"\" {\n\
\t\t\tw.Header().Set(\"Access-Control-Allow-Origin\", allowed)\n\
\t\t\tw.Header().Set(\"Access-Control-Allow-Methods\", \"GET, POST, OPTIONS\")\n\
\t\t\tw.Header().Set(\"Access-Control-Allow-Headers\", \"authorization, content-type, idempotency-key, traceparent\")\n\
\t\t\tw.Header().Set(\"Vary\", \"Origin\")\n\
\t\t}\n\
\t\tif r.Method == http.MethodOptions {\n\
\t\t\tw.WriteHeader(http.StatusNoContent)\n\
\t\t\treturn\n\
\t\t}\n\
\t\ttp := strings.TrimSpace(r.Header.Get(\"traceparent\"))\n\
\t\tif tp == \"\" {\n\
\t\t\tvar tb [16]byte; var sb [8]byte\n\
\t\t\t_, _ = rand.Read(tb[:]); _, _ = rand.Read(sb[:])\n\
\t\t\ttp = fmt.Sprintf(\"00-%x-%x-01\", tb, sb)\n\
\t\t}\n\
\t\tw.Header().Set(\"traceparent\", tp)\n\
\t\tisWF := r.Method == http.MethodPost && strings.HasPrefix(r.URL.Path, \"/api/workflows/\")\n\
\t\tsr := &statusRecorder{ResponseWriter: w, status: http.StatusOK}\n\
\t\tnext.ServeHTTP(sr, r)\n\
\t\ts.httpRequests.Add(1)\n\
\t\tif sr.status >= 400 && sr.status < 500 { s.invariantRejects.Add(1) }\n\
\t\tif isWF { s.workflowRuns.Add(1) }\n\
\t})\n\
}\n"
            .to_string(),
    );

    let mut decls = Vec::new();
    for p in &system.principals {
        decls.push(emit_principal_struct(p, &refinements));
        decls.push(String::new());
    }
    for ent in &system.entities {
        decls.push(emit_entity_struct(ent, &refinements));
        decls.push(String::new());
        decls.push(emit_row_scanner(ent));
        decls.push(String::new());
    }
    let fabric_code = emit_fabric_helpers(system);
    if !fabric_code.is_empty() {
        decls.push(fabric_code);
    }
    for con in &system.contracts {
        decls.push(emit_contract_handler(
            system,
            con,
            &entities,
            &enum_values,
            &refinements,
        ));
        decls.push(String::new());
    }
    for q in &system.queries {
        decls.push(emit_query_handler(
            system,
            q,
            &entities,
            &enum_values,
            &refinements,
        ));
        decls.push(String::new());
    }
    for sm in &bound_seams {
        decls.push(emit_seam_handlers_go(system, sm, &refinements, &enum_values));
        decls.push(String::new());
    }
    for wf in &system.workflows {
        decls.push(emit_workflow_handler(system, wf, &enum_values, &refinements));
        decls.push(String::new());
    }

    if !system.workflows.is_empty() {
        decls.push(
            "func (s *server) handleGetWorkflowRun(w http.ResponseWriter, r *http.Request) {\n\
\trunID := r.PathValue(\"runId\")\n\
\tvar rID, wfName, status string\n\
\tvar completedRaw, outcomesRaw, stepResultsRaw []byte\n\
\tvar errCode *string\n\
\terr := s.pool.QueryRow(r.Context(), \"SELECT run_id::TEXT, workflow_name, status, completed_steps, outcomes, step_results, error_code FROM lx_workflow_runs WHERE run_id = $1::TEXT::uuid\", runID).Scan(&rID, &wfName, &status, &completedRaw, &outcomesRaw, &stepResultsRaw, &errCode)\n\
\tif errors.Is(err, pgx.ErrNoRows) { writeError(w, http.StatusNotFound, \"WORKFLOW_NOT_FOUND\"); return }\n\
\tif err != nil { writeDBErr(w, err); return }\n\
\trows, err := s.pool.Query(r.Context(), \"SELECT step_index, step_name, status, outcome, error_code FROM lx_workflow_steps WHERE run_id = $1::TEXT::uuid ORDER BY step_index ASC\", runID)\n\
\tif err != nil { writeDBErr(w, err); return }\n\
\tdefer rows.Close()\n\
\tsteps := make([]map[string]any, 0)\n\
\tfor rows.Next() {\n\
\t\tvar idx int32; var sn, st string; var oc, ec *string\n\
\t\tif err := rows.Scan(&idx, &sn, &st, &oc, &ec); err != nil { writeDBErr(w, err); return }\n\
\t\tsteps = append(steps, map[string]any{\"step_index\": idx, \"step_name\": sn, \"status\": st, \"outcome\": oc, \"error_code\": ec})\n\
\t}\n\
\tif err := rows.Err(); err != nil { writeDBErr(w, err); return }\n\
\twriteJSON(w, http.StatusOK, map[string]any{\"ok\": true, \"run\": map[string]any{\"run_id\": rID, \"workflow_name\": wfName, \"status\": status, \"completed_steps\": json.RawMessage(completedRaw), \"outcomes\": json.RawMessage(outcomesRaw), \"step_results\": json.RawMessage(stepResultsRaw), \"error_code\": errCode}, \"steps\": steps})\n\
}\n\n\
func (s *server) handleResumeWorkflows(w http.ResponseWriter, r *http.Request) {\n\
\tvar cnt int64\n\
\tif err := s.pool.QueryRow(r.Context(), \"SELECT COUNT(*)::BIGINT FROM lx_workflow_runs WHERE status = 'running'\").Scan(&cnt); err != nil { writeDBErr(w, err); return }\n\
\twriteJSON(w, http.StatusOK, map[string]any{\"ok\": true, \"resumed\": cnt})\n\
}\n"
                .to_string(),
        );
    }

    if !system.crons.is_empty() {
        let mut cases = Vec::new();
        for cr in &system.crons {
            if cr.action_kind == "invoke" {
                if let Some(target_con) = system.contracts.iter().find(|c| c.name == cr.target) {
                    if contract_principal_param(target_con, &system.principals).is_none() {
                        let input_expr = emit_step_input_builder(
                            target_con,
                            &cr.args,
                            system,
                            &refinements,
                            &enum_values,
                        );
                        let exec_fn = format!("exec{}", go_export_name(&cr.target));
                        cases.push(format!(
                            "\tcase {}:\n\t\t_wfInput := map[string]any{{}}; _ = _wfInput\n\t\t_b, _e := s.{exec_fn}(r.Context(), {input_expr}, newUUIDv4())\n\t\tif _e != nil {{ writeError(w, _e.Status, _e.Code); return }}\n\t\tw.Header().Set(\"Content-Type\", \"application/json\"); w.WriteHeader(http.StatusOK); _, _ = w.Write(_b)",
                            go_quote(&cr.name)
                        ));
                    }
                }
            } else {
                cases.push(format!(
                    "\tcase {}:\n\t\twriteJSON(w, http.StatusOK, map[string]any{{\"ok\": true, \"cron\": {}, \"target\": {}}})",
                    go_quote(&cr.name),
                    go_quote(&cr.name),
                    go_quote(&cr.target)
                ));
            }
        }
        decls.push(format!(
            "func (s *server) handleCron(w http.ResponseWriter, r *http.Request) {{\n\
\tswitch r.PathValue(\"name\") {{\n\
{}\n\
\tdefault:\n\
\t\twriteError(w, http.StatusNotFound, \"CRON_NOT_FOUND\")\n\
\t}}\n\
}}\n",
            cases.join("\n")
        ));
    }

    let decls_str = decls.join("\n");

    if decls_str.contains("verifyJWTPrincipal(") {
        body.push(
            "func verifyJWTPrincipal(r *http.Request, secret string, dst any) (bool, string) {\n\
\tauth := r.Header.Get(\"Authorization\")\n\
\ttoken, ok := strings.CutPrefix(auth, \"Bearer \")\n\
\tif !ok { return false, \"UNAUTHORIZED\" }\n\
\tparts := strings.Split(token, \".\")\n\
\tif len(parts) != 3 { return false, \"UNAUTHORIZED\" }\n\
\tsigBytes, err := base64.RawURLEncoding.DecodeString(parts[2])\n\
\tif err != nil { return false, \"UNAUTHORIZED\" }\n\
\tmac := hmac.New(sha256.New, []byte(secret))\n\
\tmac.Write([]byte(parts[0] + \".\" + parts[1]))\n\
\tif !hmac.Equal(mac.Sum(nil), sigBytes) { return false, \"UNAUTHORIZED\" }\n\
\tpayloadBytes, err := base64.RawURLEncoding.DecodeString(parts[1])\n\
\tif err != nil { return false, \"UNAUTHORIZED\" }\n\
\tvar claims struct { Exp *float64 `json:\"exp\"` }\n\
\tif json.Unmarshal(payloadBytes, &claims) == nil && claims.Exp != nil && int64(*claims.Exp) <= time.Now().Unix() {\n\
\t\treturn false, \"TOKEN_EXPIRED\"\n\
\t}\n\
\tif json.Unmarshal(payloadBytes, dst) != nil { return false, \"UNAUTHORIZED\" }\n\
\treturn true, \"\"\n\
}\n"
                .to_string(),
        );
    }
    if decls_str.contains("jsonToCents(") {
        body.push(
            "func jsonToCents(v any) (int64, bool) {\n\
\tswitch x := v.(type) {\n\
\tcase float64:\n\
\t\tif math.IsNaN(x) || math.IsInf(x, 0) { return 0, false }\n\
\t\treturn int64(math.Round(x * 100.0)), true\n\
\tcase json.Number:\n\
\t\tf, err := x.Float64()\n\
\t\tif err != nil || math.IsNaN(f) || math.IsInf(f, 0) { return 0, false }\n\
\t\treturn int64(math.Round(f * 100.0)), true\n\
\tdefault:\n\
\t\treturn 0, false\n\
\t}\n\
}\n"
                .to_string(),
        );
    }
    if decls_str.contains("checkedAdd64(") {
        body.push(
            "func checkedAdd64(a, b int64) (int64, bool) {\n\
\tif (b > 0 && a > math.MaxInt64-b) || (b < 0 && a < math.MinInt64-b) { return 0, false }\n\
\treturn a + b, true\n\
}\n"
                .to_string(),
        );
    }
    if decls_str.contains("checkedSub64(") {
        body.push(
            "func checkedSub64(a, b int64) (int64, bool) {\n\
\tif (b < 0 && a > math.MaxInt64+b) || (b > 0 && a < math.MinInt64+b) { return 0, false }\n\
\treturn a - b, true\n\
}\n"
                .to_string(),
        );
    }
    if decls_str.contains("asString(") {
        body.push("func asString(v any) string { if s, ok := v.(string); ok { return s }; return \"\" }\n".to_string());
    }
    if decls_str.contains("asInt64(") {
        body.push("func asInt64(v any) int64 { switch x := v.(type) { case float64: return int64(x); case int64: return x; default: return 0 } }\n".to_string());
    }
    if decls_str.contains("asInt32(") {
        body.push("func asInt32(v any) int32 { switch x := v.(type) { case float64: return int32(x); case int32: return x; default: return 0 } }\n".to_string());
    }
    if decls_str.contains("asBool(") {
        body.push("func asBool(v any) bool { if b, ok := v.(bool); ok { return b }; return false }\n".to_string());
    }
    if decls_str.contains("nowEpochMs(") {
        body.push("func nowEpochMs() int64 { return time.Now().UnixMilli() }\n".to_string());
    }
    if decls_str.contains("absInt64(") {
        body.push("func absInt64(x int64) int64 { if x < 0 { return -x }; return x }\n".to_string());
    }

    body.push(decls_str);

    let c_names: Vec<String> = system.contracts.iter().map(|c| go_quote(&c.name)).collect();
    let q_names: Vec<String> = system.queries.iter().map(|q| go_quote(&q.name)).collect();
    let s_names: Vec<String> = bound_seams.iter().map(|s| go_quote(&s.name)).collect();
    let wf_names: Vec<String> = system.workflows.iter().map(|w| go_quote(&w.name)).collect();
    let sys_name = &system.name;
    body.push(format!(
        "func (s *server) handleLivez(w http.ResponseWriter, r *http.Request) {{\n\
\twriteJSON(w, http.StatusOK, map[string]any{{\"ok\": true, \"live\": true, \"system\": {}}})\n\
}}\n\n\
func (s *server) handleReadyz(w http.ResponseWriter, r *http.Request) {{\n\
\tif _, err := s.pool.Exec(r.Context(), \"SELECT 1\"); err != nil {{\n\
\t\twriteJSON(w, http.StatusServiceUnavailable, map[string]any{{\"ok\": false, \"ready\": false, \"error\": \"DB_UNAVAILABLE\"}})\n\
\t\treturn\n\
\t}}\n\
\twriteJSON(w, http.StatusOK, map[string]any{{\"ok\": true, \"ready\": true, \"system\": {}}})\n\
}}\n\n\
func (s *server) handleMetrics(w http.ResponseWriter, r *http.Request) {{\n\
\tw.Header().Set(\"Content-Type\", \"text/plain; version=0.0.4; charset=utf-8\")\n\
\tw.WriteHeader(http.StatusOK)\n\
\t_, _ = fmt.Fprintf(w, \"# TYPE skylang_http_requests_total counter\\nskylang_http_requests_total %d\\n# TYPE skylang_invariant_rejects_total counter\\nskylang_invariant_rejects_total %d\\n# TYPE skylang_workflow_runs_total counter\\nskylang_workflow_runs_total %d\\n\", s.httpRequests.Load(), s.invariantRejects.Load(), s.workflowRuns.Load())\n\
}}\n\n\
func (s *server) handleHealth(w http.ResponseWriter, r *http.Request) {{\n\
\twriteJSON(w, http.StatusOK, map[string]any{{\n\
\t\t\"ok\":          true,\n\
\t\t\"system\":      {},\n\
\t\t\"target\":      \"go-pgx\",\n\
\t\t\"contracts\":   []string{{{}}},\n\
\t\t\"queries\":     []string{{{}}},\n\
\t\t\"seams\":       []string{{{}}},\n\
\t\t\"workflows\":   []string{{{}}},\n\
\t\t\"wasmModules\": []string{{}},\n\
\t}})\n\
}}\n\n\
func (s *server) handleOpenAPI(w http.ResponseWriter, r *http.Request) {{\n\
\tw.Header().Set(\"Content-Type\", \"application/json\")\n\
\tw.WriteHeader(http.StatusOK)\n\
\t_, _ = w.Write([]byte(openapiJSON))\n\
}}\n",
        go_quote(sys_name),
        go_quote(sys_name),
        go_quote(sys_name),
        c_names.join(", "),
        q_names.join(", "),
        s_names.join(", "),
        wf_names.join(", ")
    ));

    body.push("func newHandler(pool *pgxpool.Pool, jwtSecret string) http.Handler {".to_string());
    body.push("\tvar corsOrigins []string".to_string());
    body.push("\tfor _, raw := range strings.Split(os.Getenv(\"CORS_ALLOW_ORIGINS\"), \",\") {".to_string());
    body.push("\t\tif o := strings.TrimSpace(raw); o != \"\" { corsOrigins = append(corsOrigins, o) }".to_string());
    body.push("\t}".to_string());
    if has_seams {
        body.push("\ts := &server{pool: pool, jwtSecret: jwtSecret, corsOrigins: corsOrigins, sse: newSSEHub()}".to_string());
    } else {
        body.push("\ts := &server{pool: pool, jwtSecret: jwtSecret, corsOrigins: corsOrigins}".to_string());
    }
    body.push("\tmux := http.NewServeMux()".to_string());
    body.push("\tmux.HandleFunc(\"GET /livez\", s.handleLivez)".to_string());
    body.push("\tmux.HandleFunc(\"GET /readyz\", s.handleReadyz)".to_string());
    body.push("\tmux.HandleFunc(\"GET /metrics\", s.handleMetrics)".to_string());
    body.push("\tmux.HandleFunc(\"GET /api/health\", s.handleHealth)".to_string());
    body.push("\tmux.HandleFunc(\"GET /api/openapi.json\", s.handleOpenAPI)".to_string());
    for con in &system.contracts {
        let route = format!("POST /api/{}", con.name.to_lowercase());
        let h = format!("s.handle{}", go_export_name(&con.name));
        body.push(format!("\tmux.HandleFunc({}, {h})", go_quote(&route)));
    }
    for q in &system.queries {
        let gr = format!("GET /api/{}", q.name.to_lowercase());
        let pr = format!("POST /api/{}", q.name.to_lowercase());
        let gh = format!("s.handleQueryGet{}", go_export_name(&q.name));
        let ph = format!("s.handleQueryPost{}", go_export_name(&q.name));
        body.push(format!("\tmux.HandleFunc({}, {gh})", go_quote(&gr)));
        body.push(format!("\tmux.HandleFunc({}, {ph})", go_quote(&pr)));
    }
    for wf in &system.workflows {
        let route = format!("POST /api/workflows/{}", camel_slug(&wf.name));
        let h = format!("s.handleWorkflow{}", go_export_name(&wf.name));
        body.push(format!("\tmux.HandleFunc({}, {h})", go_quote(&route)));
    }
    for sm in &bound_seams {
        let slug = camel_slug(&sm.name);
        let gn = go_export_name(&sm.name);
        body.push(format!("\tmux.HandleFunc({}, s.handleSeamEvents{gn})", go_quote(&format!("GET /api/seams/{slug}/events"))));
        body.push(format!("\tmux.HandleFunc({}, s.handleSeamPost{gn})", go_quote(&format!("POST /api/seams/{slug}"))));
    }
    if !system.workflows.is_empty() {
        body.push("\tmux.HandleFunc(\"POST /api/workflows/resume\", s.handleResumeWorkflows)".to_string());
        body.push("\tmux.HandleFunc(\"GET /api/workflows/{runId}\", s.handleGetWorkflowRun)".to_string());
    }
    if !system.crons.is_empty() {
        body.push("\tmux.HandleFunc(\"POST /api/cron/{name}\", s.handleCron)".to_string());
    }
    body.push("\treturn s.withTrace(mux)".to_string());
    body.push("}".to_string());
    body.push(String::new());
    body.push(
        "func envOr(k1, k2, fallback string) string {\n\
\tif v := os.Getenv(k1); v != \"\" { return v }\n\
\tif k2 != \"\" { if v := os.Getenv(k2); v != \"\" { return v } }\n\
\treturn fallback\n\
}\n\n\
func main() {\n\
\tdbURL := envOr(\"DATABASE_URL\", \"LX_DATABASE_URL\", \"\")\n\
\tif dbURL == \"\" { panic(\"DATABASE_URL or LX_DATABASE_URL must be set\") }\n\
\tjwtSecret := envOr(\"JWT_SECRET\", \"SKYLANG_JWT_SECRET\", \"dev-secret\")\n\
\tport := envOr(\"PORT\", \"\", \"3000\")\n\
\tctx := context.Background()\n\
\tpool, err := pgxpool.New(ctx, dbURL)\n\
\tif err != nil { panic(err) }\n\
\tdefer pool.Close()\n\
\tif err := http.ListenAndServe(\":\"+port, newHandler(pool, jwtSecret)); err != nil { panic(err) }\n\
}\n"
            .to_string(),
    );

    let full_body = body.join("\n");
    let mut std_imports = vec![
        "context",
        "crypto/rand",
        "encoding/json",
        "errors",
        "fmt",
        "net/http",
        "os",
        "strings",
        "sync/atomic",
    ];
    if full_body.contains("hmac.") {
        std_imports.push("crypto/hmac");
    }
    if full_body.contains("sha256.") {
        std_imports.push("crypto/sha256");
    }
    if full_body.contains("base64.") {
        std_imports.push("encoding/base64");
    }
    if full_body.contains("math.") {
        std_imports.push("math");
    }
    if full_body.contains("strconv.") {
        std_imports.push("strconv");
    }
    if full_body.contains("time.") {
        std_imports.push("time");
    }
    if full_body.contains("bytes.") {
        std_imports.push("bytes");
    }
    if full_body.contains("exec.") {
        std_imports.push("os/exec");
    }
    if full_body.contains("filepath.") {
        std_imports.push("path/filepath");
    }
    if full_body.contains("runtime.") {
        std_imports.push("runtime");
    }
    if full_body.contains("sync.Mutex") {
        std_imports.push("sync");
    }
    std_imports.sort_unstable();

    let mut ext_imports = vec!["github.com/jackc/pgx/v5/pgconn", "github.com/jackc/pgx/v5/pgxpool"];
    if full_body.contains("pgx.Row") || full_body.contains("pgx.ErrNoRows") {
        ext_imports.push("github.com/jackc/pgx/v5");
    }
    ext_imports.sort_unstable();

    let mut header = String::from("package main\n\nimport (\n");
    for imp in std_imports {
        header.push_str(&format!("\t\"{imp}\"\n"));
    }
    header.push('\n');
    for imp in ext_imports {
        header.push_str(&format!("\t\"{imp}\"\n"));
    }
    header.push_str(")\n\n");

    let main_go = format!("{header}{full_body}");

    let dockerfile = "FROM golang:1.23-alpine AS builder\n\
WORKDIR /app\n\
COPY . .\n\
RUN go mod tidy && go build -o /app/server .\n\
FROM alpine:3.20\n\
COPY --from=builder /app/server /usr/local/bin/app\n\
EXPOSE 3000\n\
CMD [\"app\"]\n";

    let compose = "services:\n\
  db:\n\
    image: postgres:16-alpine\n\
    environment:\n\
      POSTGRES_USER: lx\n\
      POSTGRES_PASSWORD: lx\n\
      POSTGRES_DB: lx\n\
    ports:\n\
      - \"5432:5432\"\n\
  app:\n\
    build: .\n\
    environment:\n\
      DATABASE_URL: postgresql://lx:lx@db:5432/lx\n\
      PORT: \"3000\"\n\
    ports:\n\
      - \"3000:3000\"\n\
    depends_on:\n\
      - db\n";

    let mut files = BTreeMap::new();
    files.insert("go.mod".to_string(), emit_go_mod(&pkg_name));
    files.insert("main.go".to_string(), main_go);
    files.insert("Dockerfile".to_string(), dockerfile.to_string());
    files.insert("docker-compose.yml".to_string(), compose.to_string());
    Ok(files)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parser::parse_source;

    #[test]
    fn status_recorder_forwards_flusher_and_unwrap() {
        let src = r#"
system MiniGo {
  entity Item {
    id: UUID
    qty: Quantity
  }
  store Db: Relational<Item>
}
"#;
        let prog = parse_source(src).expect("parse");
        let files = emit_go_pgx_files(&prog.systems[0], "{}").expect("emit_go_pgx_files");
        let main_go = files.get("main.go").expect("main.go");
        assert!(main_go.contains("func (sr *statusRecorder) Flush()"));
        assert!(main_go.contains("func (sr *statusRecorder) Unwrap() http.ResponseWriter"));
    }

    #[test]
    fn go_pgx_emits_cors_jwt_exp_ensure_statuses_and_delete_policy() {
        let src = r#"
system DeletePolGoTest {
  principal User {
    sub: UUID
  }
  entity Doc {
    id: UUID
    ownerId: UUID
  }
  store Docs: Relational<Doc>
  policy doc_owner on update Doc: actor.sub == row.ownerId
  contract RemoveDoc(actor: User, id: UUID) {
    guarantee: Atomic
    onExecute {
      d = Docs.get(Doc, id) else reject("NOT_FOUND")
      ensure d.ownerId == actor.sub else reject("FORBIDDEN")
      ensure d.id != id else reject("INVALID_TRANSITION")
      Docs.delete(d)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse should succeed");
        let files = emit_go_pgx_files(&prog.systems[0], "{}").expect("emit should succeed");
        let main_go = files.get("main.go").expect("main.go");
        assert!(main_go.contains("CORS_ALLOW_ORIGINS"));
        assert!(main_go.contains("http.MethodOptions"));
        assert!(main_go.contains("Access-Control-Allow-Origin"));
        assert!(main_go.contains("TOKEN_EXPIRED"));
        assert!(main_go.contains("time.Now().Unix()"));
        assert!(main_go.contains("\"time\""));
        assert!(main_go.contains("Status: http.StatusForbidden, Code: \"FORBIDDEN\""));
        assert!(main_go.contains("Status: http.StatusConflict, Code: \"INVALID_TRANSITION\""));
        let del_pos = main_go
            .find("DELETE FROM docs WHERE id = $1::TEXT::uuid")
            .expect("DELETE sql");
        let pre_del = &main_go[..del_pos];
        assert!(
            pre_del.contains("if !(((actor.Sub) == (d.OwnerId))) { return nil, &apiError{Status: http.StatusForbidden, Code: \"FORBIDDEN\"} }"),
            "expected delete policy check before DELETE:\n{pre_del}"
        );
    }

    #[test]
    fn go_pgx_runs_on_delete_policy_only_on_delete() {
        let src = r#"
system OnDeleteGo {
  principal User {
    sub: UUID
  }
  entity Doc {
    id: UUID
    ownerId: UUID
  }
  store Docs: Relational<Doc>
  policy doc_del on delete Doc: actor.sub == row.ownerId

  contract CreateDoc(actor: User, id: UUID) {
    guarantee: Atomic
    onExecute {
      d = Doc(id: id, ownerId: actor.sub)
      Docs.save(d)
    }
  }
  contract DeleteDoc(actor: User, id: UUID) {
    guarantee: Atomic
    onExecute {
      d = Docs.get(Doc, id) else reject("NOT_FOUND")
      Docs.delete(d)
    }
  }
}
"#;
        let prog = parse_source(src).expect("parse should succeed");
        let files = emit_go_pgx_files(&prog.systems[0], "{}").expect("emit should succeed");
        let main_go = files.get("main.go").expect("main.go");
        let create_start = main_go.find("func (s *server) execCreateDoc(").expect("execCreateDoc");
        let del_start = main_go.find("func (s *server) execDeleteDoc(").expect("execDeleteDoc");
        let create_body = &main_go[create_start..del_start];
        let del_body = &main_go[del_start..];
        assert!(
            !create_body.contains("StatusForbidden"),
            "on delete policy must not run on create/save:\n{create_body}"
        );
        assert!(
            del_body.contains("if !(((actor.Sub) == (d.OwnerId))) { return nil, &apiError{Status: http.StatusForbidden, Code: \"FORBIDDEN\"} }"),
            "on delete policy must run before DELETE:\n{del_body}"
        );
    }
}
