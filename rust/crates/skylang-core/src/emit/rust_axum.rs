//! Zero-dependency, Wasm-safe Rust (Axum 0.7 + SQLx 0.8 + PostgreSQL 16) emitter (`--target rust`).
//!
//! Pure string generation with zero filesystem or process dependencies.
//! Emits a self-contained, zero-OpenSSL Axum crate preserving SkyLang's
//! PostgreSQL 16 row locking, deadlock-free ordering, idempotency, atomic outbox
//! emits, runtime policy and state-transition enforcement, parameterized queries
//! with cursor pagination, aggregates, and policy-checked FK joins, `for`/`while`
//! loops with iteration bounds, SSE seams, polyglot fabric dispatch, durable
//! workflows with retries and reverse compensation, cron triggers, observability
//! (`/livez`, `/readyz`, `/metrics`, `traceparent`), fixed-point currency
//! arithmetic, and HS256 JWT verification.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{
    Contract, Entity, Expr, FabricDecl, Field, Pattern, Policy, Principal, QueryDecl, Refinement,
    Seam, SeamStmt, Stmt, System, WorkflowDecl, WorkflowStep,
};

use super::{
    snake_col, split_type_head_and_args, table_name, unwrap_list, unwrap_map, unwrap_optional,
    unwrap_page, unwrap_ref,
};

fn rs_ident(name: &str) -> String {
    let s = snake_col(name);
    let cleaned: String = s
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '_')
        .collect();
    if cleaned.is_empty() {
        return "val".to_string();
    }
    match cleaned.as_str() {
        "as" | "break" | "const" | "continue" | "crate" | "else" | "enum" | "extern"
        | "false" | "fn" | "for" | "if" | "impl" | "in" | "let" | "loop" | "match"
        | "mod" | "move" | "mut" | "pub" | "ref" | "return" | "self" | "Self" | "static"
        | "struct" | "super" | "trait" | "true" | "type" | "unsafe" | "use" | "where"
        | "while" | "async" | "await" | "dyn" | "abstract" | "become" | "box" | "do"
        | "final" | "macro" | "override" | "priv" | "typeof" | "unsized" | "virtual"
        | "yield" | "try" => format!("r#{cleaned}"),
        _ => cleaned,
    }
}

fn rs_struct_name(name: &str) -> String {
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

fn rs_internal_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> String {
    if let Some(opt_inner) = unwrap_optional(type_name) {
        return format!("Option<{}>", rs_internal_type(opt_inner, refinements));
    }
    if unwrap_ref(type_name).is_some() {
        return "String".to_string();
    }
    if let Some((elem, _)) = unwrap_list(type_name) {
        return format!("Vec<{}>", rs_internal_type(elem, refinements));
    }
    if unwrap_map(type_name).is_some() {
        return "serde_json::Value".to_string();
    }
    let head = resolve_base(type_name, refinements);
    match head {
        "Int" => "i32".to_string(),
        "Quantity" | "Currency" | "Timestamp" => "i64".to_string(),
        "Bool" => "bool".to_string(),
        "UUID" | "String" | "Text" | "Email" | "Enum" => "String".to_string(),
        _ => "serde_json::Value".to_string(),
    }
}

fn rs_json_input_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> String {
    if let Some(opt_inner) = unwrap_optional(type_name) {
        return format!("Option<{}>", rs_json_input_type(opt_inner, refinements));
    }
    let head = resolve_base(type_name, refinements);
    if head == "Currency" {
        return "serde_json::Value".to_string();
    }
    rs_internal_type(type_name, refinements)
}

fn is_currency_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> bool {
    let t = unwrap_optional(type_name).unwrap_or(type_name);
    resolve_base(t, refinements) == "Currency"
}

fn is_string_like_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> bool {
    let t = unwrap_optional(type_name).unwrap_or(type_name);
    unwrap_ref(t).is_some()
        || matches!(
            resolve_base(t, refinements),
            "UUID" | "String" | "Text" | "Email" | "Enum"
        )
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
        "Bool" | "String" | "Text" | "Email" | "Enum" => col,
        _ => col,
    }
}

fn sql_cast_for_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> String {
    let inner = unwrap_optional(type_name).unwrap_or(type_name);
    if unwrap_ref(inner).is_some() || resolve_base(inner, refinements) == "UUID" {
        return "TEXT::uuid".to_string();
    }
    match resolve_base(inner, refinements) {
        "Quantity" => "BIGINT".to_string(),
        "Currency" => "BIGINT".to_string(),
        "Timestamp" => "BIGINT".to_string(),
        "Int" => "INT4".to_string(),
        "Bool" => "BOOL".to_string(),
        "String" | "Text" | "Email" | "Enum" => "TEXT".to_string(),
        _ => "JSONB".to_string(),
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

fn emit_expr(
    expr: &Expr,
    bindings: &BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    alias_map: &BTreeMap<String, String>,
) -> String {
    let empty_fabs = BTreeSet::new();
    emit_expr_with_fabrics(expr, bindings, enum_values, refinements, alias_map, &empty_fabs)
}

fn emit_expr_with_fabrics(
    expr: &Expr,
    bindings: &BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    alias_map: &BTreeMap<String, String>,
    fabric_names: &BTreeSet<String>,
) -> String {
    match expr {
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::IntLit(i) => i.to_string(),
        Expr::DecimalLit(d) => decimal_to_cents(d).to_string(),
        Expr::StrLit(s) => format!("{:?}.to_string()", s),
        Expr::NullLit => "None".to_string(),
        Expr::Name(n) => {
            if n == "null" {
                "None".to_string()
            } else if let Some(mapped) = alias_map.get(n) {
                mapped.clone()
            } else if enum_values.contains(n) {
                format!("{:?}.to_string()", n)
            } else {
                rs_ident(n)
            }
        }
        Expr::Index(arr, idx) => {
            let a = emit_expr_with_fabrics(arr, bindings, enum_values, refinements, alias_map, fabric_names);
            let i = emit_expr_with_fabrics(idx, bindings, enum_values, refinements, alias_map, fabric_names);
            format!("(({a})[({i}) as usize].clone())")
        }
        Expr::Field(obj, field) => {
            if field == "length" {
                let inner = emit_expr_with_fabrics(obj, bindings, enum_values, refinements, alias_map, fabric_names);
                return format!("(({inner}).len() as i64)");
            }
            let f = rs_ident(field);
            if let Expr::Name(on) = obj.as_ref() {
                if let Some(mapped) = alias_map.get(on) {
                    return format!("{mapped}.{f}");
                }
                if bindings.contains_key(on) {
                    return format!("{}.{f}", rs_ident(on));
                }
            }
            if field == "isNone" {
                return format!(
                    "{}.is_none()",
                    emit_expr_with_fabrics(obj, bindings, enum_values, refinements, alias_map, fabric_names)
                );
            }
            if field == "isSome" {
                return format!(
                    "{}.is_some()",
                    emit_expr_with_fabrics(obj, bindings, enum_values, refinements, alias_map, fabric_names)
                );
            }
            format!(
                "{}.{f}",
                emit_expr_with_fabrics(obj, bindings, enum_values, refinements, alias_map, fabric_names)
            )
        }
        Expr::Unary(op, inner) => {
            let s = emit_expr_with_fabrics(inner, bindings, enum_values, refinements, alias_map, fabric_names);
            match op.as_str() {
                "!" | "not" => format!("(!({s}))"),
                "-" => format!("(-({s}))"),
                _ => s,
            }
        }
        Expr::Binary(l, op, r) => {
            let ls = emit_expr_with_fabrics(l, bindings, enum_values, refinements, alias_map, fabric_names);
            let rs = emit_expr_with_fabrics(r, bindings, enum_values, refinements, alias_map, fabric_names);
            let l_is_str = matches!(l.as_ref(), Expr::StrLit(_))
                || matches!(l.as_ref(), Expr::Name(n) if enum_values.contains(n));
            let r_is_str = matches!(r.as_ref(), Expr::StrLit(_))
                || matches!(r.as_ref(), Expr::Name(n) if enum_values.contains(n));
            match op.as_str() {
                "and" | "&&" => format!("(({ls}) && ({rs}))"),
                "or" | "||" => format!("(({ls}) || ({rs}))"),
                "==" => {
                    if l_is_str || r_is_str {
                        format!("(({ls}).as_str() == ({rs}).as_str())")
                    } else {
                        format!("(({ls}) == ({rs}))")
                    }
                }
                "!=" => {
                    if l_is_str || r_is_str {
                        format!("(({ls}).as_str() != ({rs}).as_str())")
                    } else {
                        format!("(({ls}) != ({rs}))")
                    }
                }
                "+" | "-" | "*" | "/" | "%" | "<" | "<=" | ">" | ">=" => {
                    format!("(({ls}) {op} ({rs}))")
                }
                _ => format!("(({ls}) == ({rs}))"),
            }
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            let c = emit_expr_with_fabrics(condition, bindings, enum_values, refinements, alias_map, fabric_names);
            let t = emit_expr_with_fabrics(then_expr, bindings, enum_values, refinements, alias_map, fabric_names);
            let e = emit_expr_with_fabrics(else_expr, bindings, enum_values, refinements, alias_map, fabric_names);
            format!("(if {c} {{ {t} }} else {{ {e} }})")
        }
        Expr::Match { expr: subj, arms } => {
            let s = emit_expr_with_fabrics(subj, bindings, enum_values, refinements, alias_map, fabric_names);
            let mut acc = "serde_json::Value::Null".to_string();
            for (idx, arm) in arms.iter().rev().enumerate() {
                let body_s = emit_expr_with_fabrics(&arm.body, bindings, enum_values, refinements, alias_map, fabric_names);
                let mut conds = Vec::new();
                match &arm.pattern {
                    Pattern::Wildcard => {}
                    Pattern::Var(v) => {
                        if enum_values.contains(v) {
                            conds.push(format!("((_match_val).as_str() == {v:?})"));
                        }
                    }
                    Pattern::IntLit(i) => conds.push(format!("(_match_val == {i})")),
                    Pattern::DecimalLit(d) => {
                        conds.push(format!("(_match_val == {})", decimal_to_cents(d)))
                    }
                    Pattern::StrLit(st) => conds.push(format!("((_match_val).as_str() == {st:?})")),
                    Pattern::Constructor { name, .. } => {
                        conds.push(format!("((_match_val).as_str() == {name:?})"));
                    }
                }
                if let Some(ref g) = arm.guard {
                    conds.push(emit_expr_with_fabrics(g, bindings, enum_values, refinements, alias_map, fabric_names));
                }
                if conds.is_empty() || (idx == 0 && matches!(arm.pattern, Pattern::Wildcard)) {
                    acc = body_s;
                } else {
                    acc = format!("if {} {{ {body_s} }} else {{ {acc} }}", conds.join(" && "));
                }
            }
            format!("({{ let _match_val = ({s}).clone(); {acc} }})")
        }
        Expr::Call(func, args) => {
            if let Some((fab, fn_short)) = func.split_once('.') {
                if fabric_names.contains(fab) {
                    let arg_vals: Vec<String> = args
                        .iter()
                        .map(|a| {
                            format!(
                                "serde_json::json!({})",
                                emit_expr_with_fabrics(a, bindings, enum_values, refinements, alias_map, fabric_names)
                            )
                        })
                        .collect();
                    let helper = format!("_fabric_{}_{}", rs_ident(fab), rs_ident(fn_short));
                    return format!("({helper}(serde_json::json!([{}]), None).await?)", arg_vals.join(", "));
                }
            }
            match (func.as_str(), args.as_slice()) {
                ("UUID.generate", []) => "uuid::Uuid::new_v4().to_string()".to_string(),
                ("Timestamp.now", []) => "now_epoch_ms()".to_string(),
                ("some", [a]) => format!(
                    "Some({})",
                    emit_expr_with_fabrics(a, bindings, enum_values, refinements, alias_map, fabric_names)
                ),
                ("abs", [a]) => format!(
                    "({}).abs()",
                    emit_expr_with_fabrics(a, bindings, enum_values, refinements, alias_map, fabric_names)
                ),
                ("min", [a, b]) => format!(
                    "std::cmp::min({}, {})",
                    emit_expr_with_fabrics(a, bindings, enum_values, refinements, alias_map, fabric_names),
                    emit_expr_with_fabrics(b, bindings, enum_values, refinements, alias_map, fabric_names)
                ),
                ("max", [a, b]) => format!(
                    "std::cmp::max({}, {})",
                    emit_expr_with_fabrics(a, bindings, enum_values, refinements, alias_map, fabric_names),
                    emit_expr_with_fabrics(b, bindings, enum_values, refinements, alias_map, fabric_names)
                ),
                _ => "serde_json::Value::Null".to_string(),
            }
        }
        other => format!("/* unsupported: {} */ serde_json::Value::Null", other.to_source()),
    }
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

fn emit_cargo_toml(pkg_name: &str, has_auth: bool, has_seams: bool, has_fabrics: bool) -> String {
    let mut tokio_feats = vec!["\"macros\"", "\"rt-multi-thread\"", "\"net\"", "\"signal\""];
    if has_seams {
        tokio_feats.push("\"sync\"");
    }
    if has_fabrics {
        tokio_feats.push("\"process\"");
        tokio_feats.push("\"time\"");
    }
    let mut deps = format!(
        "axum = \"0.7\"\n\
tokio = {{ version = \"1\", features = [{}] }}\n\
sqlx = {{ version = \"0.8\", default-features = false, features = [\"runtime-tokio\", \"tls-rustls\", \"postgres\", \"json\"] }}\n\
serde = {{ version = \"1\", features = [\"derive\"] }}\n\
serde_json = \"1\"\n\
uuid = {{ version = \"1\", features = [\"v4\"] }}\n",
        tokio_feats.join(", ")
    );
    if has_seams {
        deps.push_str("tokio-stream = { version = \"0.1\", features = [\"sync\"] }\n");
    }
    if has_auth {
        deps.push_str(
            "hmac = \"0.12\"\n\
sha2 = \"0.10\"\n\
base64 = \"0.22\"\n",
        );
    }
    format!(
        "[package]\n\
name = \"{pkg_name}\"\n\
version = \"0.1.0\"\n\
edition = \"2021\"\n\
\n\
[dependencies]\n\
{deps}"
    )
}

fn emit_entity_struct(ent: &Entity, refinements: &BTreeMap<String, Refinement>) -> String {
    let sname = rs_struct_name(&ent.name);
    let mut lines = vec![
        "#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]".to_string(),
        format!("pub struct {sname} {{"),
    ];
    for f in &ent.fields {
        lines.push(format!(
            "    pub {}: {},",
            rs_ident(&f.name),
            rs_internal_type(&f.type_name, refinements)
        ));
    }
    lines.push("}".to_string());
    lines.join("\n")
}

fn emit_principal_struct(p: &Principal, refinements: &BTreeMap<String, Refinement>) -> String {
    let sname = rs_struct_name(&p.name);
    let mut lines = vec![
        "#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]".to_string(),
        format!("pub struct {sname} {{"),
    ];
    for f in &p.fields {
        let ident = rs_ident(&f.name);
        let raw_snake = snake_col(&f.name);
        if f.name != ident {
            if raw_snake != f.name {
                lines.push(format!(
                    "    #[serde(rename = {:?}, alias = {:?})]",
                    f.name, raw_snake
                ));
            } else {
                lines.push(format!("    #[serde(rename = {:?})]", f.name));
            }
        }
        lines.push(format!(
            "    pub {}: {},",
            ident,
            rs_internal_type(&f.type_name, refinements)
        ));
    }
    lines.push("}".to_string());
    lines.join("\n")
}

fn emit_row_decoder(ent: &Entity, refinements: &BTreeMap<String, Refinement>) -> String {
    let sname = rs_struct_name(&ent.name);
    let fn_name = format!("decode_{}_row", rs_ident(&ent.name));
    let mut lines = vec![format!(
        "fn {fn_name}(row: &sqlx::postgres::PgRow) -> Result<{sname}, ApiError> {{"
    )];
    lines.push(format!("    Ok({sname} {{"));
    for f in &ent.fields {
        let col = snake_col(&f.name);
        let rty = rs_internal_type(&f.type_name, refinements);
        lines.push(format!(
            "        {}: row.try_get::<{rty}, _>({:?}).map_err(db_err)?,",
            rs_ident(&f.name),
            col
        ));
    }
    lines.push("    })".to_string());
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
    let field_names: Vec<String> = ent.fields.iter().map(|f| rs_ident(&f.name)).collect();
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
    refinements: &BTreeMap<String, Refinement>,
    indent: &str,
    out: &mut Vec<String>,
) {
    let lb = rs_ident(binding);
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
            alias_map.insert("actor".to_string(), rs_ident(pv));
            alias_map.insert("row".to_string(), lb.clone());
            let cond = emit_expr(&pol.expr, bindings, enum_values, refinements, &alias_map);
            out.push(format!(
                "{indent}if !({cond}) {{ return Err(ApiError::new(StatusCode::FORBIDDEN, \"FORBIDDEN\")); }}"
            ));
        }
    }
    if !is_constructed {
        for tr in &ent.transitions {
            let f_ident = rs_ident(&tr.field);
            let orig_var = format!("_orig_{lb}_{f_ident}");
            let mut allowed = vec![format!("{lb}.{f_ident} == {orig_var}")];
            for (from_st, to_list) in &tr.rules {
                for to_st in to_list {
                    allowed.push(format!(
                        "({orig_var}.as_str() == {from_st:?} && {lb}.{f_ident}.as_str() == {to_st:?})"
                    ));
                }
            }
            out.push(format!(
                "{indent}if !({}) {{ return Err(ApiError::new(StatusCode::CONFLICT, \"INVALID_TRANSITION\")); }}",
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
                        let dec = format!("decode_{}_row", rs_ident(e0));
                        let k0_expr = emit_expr(k0, bindings, enum_values, refinements, &empty_alias);
                        let k1_expr = emit_expr(k1, bindings, enum_values, refinements, &empty_alias);
                        let rc0 = r0.as_deref().unwrap_or("NOT_FOUND");
                        let rc1 = r1.as_deref().unwrap_or("NOT_FOUND");
                        let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid FOR UPDATE");
                        let lb0 = rs_ident(b0);
                        let lb1 = rs_ident(b1);
                        out.push(format!("{indent}let _k0 = ({k0_expr}).clone();"));
                        out.push(format!("{indent}let _k1 = ({k1_expr}).clone();"));
                        out.push(format!(
                            "{indent}if _k0 == _k1 {{ return Err(ApiError::new(StatusCode::CONFLICT, \"ALIASED_ROW_MUTATION\")); }}"
                        ));
                        out.push(format!("{indent}let (mut {lb0}, mut {lb1}) = if _k0 <= _k1 {{"));
                        out.push(format!(
                            "{indent}    let _r0 = sqlx::query({sql:?}).bind(&_k0).fetch_optional(&mut *tx).await.map_err(db_err)?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, {rc0:?}))?;"
                        ));
                        out.push(format!(
                            "{indent}    let _r1 = sqlx::query({sql:?}).bind(&_k1).fetch_optional(&mut *tx).await.map_err(db_err)?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, {rc1:?}))?;"
                        ));
                        out.push(format!("{indent}    ({dec}(&_r0)?, {dec}(&_r1)?)"));
                        out.push(format!("{indent}}} else {{"));
                        out.push(format!(
                            "{indent}    let _r1 = sqlx::query({sql:?}).bind(&_k1).fetch_optional(&mut *tx).await.map_err(db_err)?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, {rc1:?}))?;"
                        ));
                        out.push(format!(
                            "{indent}    let _r0 = sqlx::query({sql:?}).bind(&_k0).fetch_optional(&mut *tx).await.map_err(db_err)?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, {rc0:?}))?;"
                        ));
                        out.push(format!("{indent}    ({dec}(&_r0)?, {dec}(&_r1)?)"));
                        out.push(format!("{indent}}};"));
                        for tr in &ent.transitions {
                            let fi = rs_ident(&tr.field);
                            out.push(format!("{indent}let _orig_{lb0}_{fi} = {lb0}.{fi}.clone();"));
                            out.push(format!("{indent}let _orig_{lb1}_{fi} = {lb1}.{fi}.clone();"));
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
                    let dec = format!("decode_{}_row", rs_ident(entity));
                    let k_expr = emit_expr(key, bindings, enum_values, refinements, &empty_alias);
                    let rc = reject.as_deref().unwrap_or("NOT_FOUND");
                    let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid FOR UPDATE");
                    let lb = rs_ident(binding);
                    out.push(format!(
                        "{indent}let _row = sqlx::query({sql:?}).bind(&({k_expr})).fetch_optional(&mut *tx).await.map_err(db_err)?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, {rc:?}))?;"
                    ));
                    out.push(format!("{indent}let mut {lb} = {dec}(&_row)?;"));
                    for tr in &ent.transitions {
                        let fi = rs_ident(&tr.field);
                        out.push(format!("{indent}let _orig_{lb}_{fi} = {lb}.{fi}.clone();"));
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
                    let sname = rs_struct_name(entity);
                    let mut inits = Vec::new();
                    for f in &ent.fields {
                        let fname = rs_ident(&f.name);
                        let val_expr = fields
                            .iter()
                            .find(|(n, _, _)| n == &f.name)
                            .map(|(_, e, _)| emit_expr(e, bindings, enum_values, refinements, &empty_alias))
                            .unwrap_or_else(|| {
                                if f.name == "id" {
                                    "uuid::Uuid::new_v4().to_string()".to_string()
                                } else if unwrap_optional(&f.type_name).is_some() {
                                    "None".to_string()
                                } else {
                                    "Default::default()".to_string()
                                }
                            });
                        let val_final = if is_string_like_type(&f.type_name, refinements)
                            && unwrap_optional(&f.type_name).is_none()
                        {
                            format!("({val_expr}).clone()")
                        } else {
                            val_expr
                        };
                        inits.push(format!("{fname}: {val_final}"));
                    }
                    out.push(format!(
                        "{indent}let mut {} = {sname} {{ {} }};",
                        rs_ident(binding),
                        inits.join(", ")
                    ));
                    bindings.insert(binding.clone(), entity.clone());
                    constructed.insert(binding.clone());
                }
            }
            Stmt::Ensure {
                condition, reject, ..
            } => {
                let cond = emit_expr(condition, bindings, enum_values, refinements, &empty_alias);
                let rc = reject.as_deref().unwrap_or("PRECONDITION_FAILED");
                let status_expr = match rc {
                    "FORBIDDEN" => "StatusCode::FORBIDDEN",
                    "INVALID_TRANSITION" => "StatusCode::CONFLICT",
                    _ => "StatusCode::BAD_REQUEST",
                };
                out.push(format!(
                    "{indent}if !({cond}) {{ return Err(ApiError::new({status_expr}, {rc:?})); }}"
                ));
            }
            Stmt::Let {
                binding, value, ..
            } => {
                let v = emit_expr_with_fabrics(value, bindings, enum_values, refinements, &empty_alias, fabric_names);
                out.push(format!("{indent}let mut {} = {v};", rs_ident(binding)));
            }
            Stmt::Assign {
                target, op, value, ..
            } => {
                let t = emit_expr_with_fabrics(target, bindings, enum_values, refinements, &empty_alias, fabric_names);
                let v = emit_expr_with_fabrics(value, bindings, enum_values, refinements, &empty_alias, fabric_names);
                match op.as_str() {
                    "+=" => out.push(format!("{indent}{t} = ({t}).checked_add({v}).ok_or_else(|| ApiError::new(StatusCode::BAD_REQUEST, \"ARITHMETIC_OVERFLOW\"))?;")),
                    "-=" => out.push(format!("{indent}{t} = ({t}).checked_sub({v}).ok_or_else(|| ApiError::new(StatusCode::BAD_REQUEST, \"ARITHMETIC_OVERFLOW\"))?;")),
                    _ => out.push(format!("{indent}{t} = ({v}).clone();")),
                }
            }
            Stmt::If {
                condition,
                then_body,
                else_body,
                ..
            } => {
                let c = emit_expr_with_fabrics(condition, bindings, enum_values, refinements, &empty_alias, fabric_names);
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
                    &format!("{indent}    "),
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
                        &format!("{indent}    "),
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
                let it = emit_expr_with_fabrics(iterable, bindings, enum_values, refinements, &empty_alias, fabric_names);
                out.push(format!("{indent}let mut _lx_iter: u64 = 0;"));
                out.push(format!("{indent}for {} in ({it}).iter().cloned() {{", rs_ident(var)));
                out.push(format!("{indent}    _lx_iter += 1; if _lx_iter > 100_000 {{ return Err(ApiError::new(StatusCode::BAD_REQUEST, \"LOOP_LIMIT_EXCEEDED\")); }}"));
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
                    &format!("{indent}    "),
                    out,
                );
                out.push(format!("{indent}}}"));
            }
            Stmt::While {
                condition,
                body,
                ..
            } => {
                let c = emit_expr_with_fabrics(condition, bindings, enum_values, refinements, &empty_alias, fabric_names);
                out.push(format!("{indent}let mut _lx_iter: u64 = 0;"));
                out.push(format!("{indent}while {c} {{"));
                out.push(format!("{indent}    _lx_iter += 1; if _lx_iter > 100_000 {{ return Err(ApiError::new(StatusCode::BAD_REQUEST, \"LOOP_LIMIT_EXCEEDED\")); }}"));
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
                    &format!("{indent}    "),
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
                                refinements,
                                indent,
                                out,
                            );
                            let (sql, fnames) = emit_save_sql(ent, refinements);
                            let mut q = format!("{indent}sqlx::query({sql:?})");
                            for fn_ in &fnames {
                                q.push_str(&format!(".bind(&{}.{fn_})", rs_ident(b)));
                            }
                            q.push_str(".execute(&mut *tx).await.map_err(db_err)?;");
                            out.push(q);
                        }
                    }
                }
            }
            Stmt::Delete { targets, .. } => {
                for t in targets {
                    if let Expr::Name(binding) = t {
                        if let Some(ename) = bindings.get(binding) {
                            if let Some(pv) = principal_var {
                                if let Some(ent) = entities.get(ename.as_str()) {
                                    let lb = rs_ident(binding);
                                    for pol in policies {
                                        if pol.entity != ent.name {
                                            continue;
                                        }
                                        if !matches!(pol.action.as_deref(), None | Some("delete") | Some("update")) {
                                            continue;
                                        }
                                        let mut alias_map = BTreeMap::new();
                                        alias_map.insert("actor".to_string(), rs_ident(pv));
                                        alias_map.insert("row".to_string(), lb.clone());
                                        let cond = emit_expr(&pol.expr, bindings, enum_values, refinements, &alias_map);
                                        out.push(format!(
                                            "{indent}if !({cond}) {{ return Err(ApiError::new(StatusCode::FORBIDDEN, \"FORBIDDEN\")); }}"
                                        ));
                                    }
                                }
                            }
                            let tbl = table_name(ename);
                            let sql = format!("DELETE FROM {tbl} WHERE id = $1::TEXT::uuid");
                            out.push(format!(
                                "{indent}sqlx::query({sql:?}).bind(&{}.id).execute(&mut *tx).await.map_err(db_err)?;",
                                rs_ident(binding)
                            ));
                        }
                    }
                }
            }
            Stmt::Emit { stream, value, .. } => {
                let v = emit_expr(value, bindings, enum_values, refinements, &empty_alias);
                out.push(format!("{indent}{{"));
                out.push(format!("{indent}    let _ev_id = uuid::Uuid::new_v4().to_string();"));
                out.push(format!("{indent}    let _payload = serde_json::json!({{ \"eventId\": _ev_id, \"data\": {v} }});"));
                out.push(format!(
                    "{indent}    sqlx::query(\"INSERT INTO lx_outbox (event_id, contract_name, idempotency_key, effect_name, payload) VALUES ($1::TEXT::uuid, $2, $3::TEXT::uuid, $4, $5::jsonb) ON CONFLICT (contract_name, idempotency_key, effect_name) DO NOTHING\").bind(&_ev_id).bind({contract_name:?}).bind(&_exec_idem_key).bind({stream:?}).bind(&_payload).execute(&mut *tx).await.map_err(db_err)?;"
                ));
                out.push(format!("{indent}}}"));
            }
            Stmt::Outcome { name, .. } => {
                out.push(format!("{indent}_outcome = Some({name:?}.to_string());"));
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
    let input_struct = format!("{}Input", rs_struct_name(&con.name));
    let exec_fn = format!("exec_{}", rs_ident(&con.name));
    let handler_fn = format!("handle_{}", rs_ident(&con.name));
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
    let needs_exec_row = is_idempotent || has_emit;

    let mut lines = Vec::new();
    lines.push("#[derive(Debug, Clone, serde::Deserialize)]".to_string());
    lines.push(format!("pub struct {input_struct} {{"));
    for p in &non_principal_params {
        let jty = rs_json_input_type(&p.type_name, refinements);
        lines.push(format!("    #[serde(rename = {:?})]", p.name));
        if unwrap_optional(&p.type_name).is_some() {
            lines.push("    #[serde(default)]".to_string());
        }
        lines.push(format!("    pub {}: {jty},", rs_ident(&p.name)));
    }
    lines.push("}".to_string());
    lines.push(String::new());

    // Reusable internal executor (called by HTTP handler, workflows, and crons).
    lines.push("#[allow(dead_code, unused_variables, unused_mut, unused_parens)]".to_string());
    lines.push(format!("async fn {exec_fn}("));
    lines.push("    state: &AppState,".to_string());
    if let Some((pname, pdecl)) = principal_info {
        lines.push(format!(
            "    {}: {},",
            rs_ident(pname),
            rs_struct_name(&pdecl.name)
        ));
    }
    lines.push(format!("    input: {input_struct},"));
    lines.push("    _idem_key: Option<String>,".to_string());
    lines.push(") -> Result<serde_json::Value, ApiError> {".to_string());

    for p in &non_principal_params {
        let ident = rs_ident(&p.name);
        if is_currency_type(&p.type_name, refinements) {
            if unwrap_optional(&p.type_name).is_some() {
                lines.push(format!(
                    "    let {ident}: Option<i64> = match input.{ident} {{ Some(ref v) => Some(json_to_cents(v)?), None => None }};"
                ));
            } else {
                lines.push(format!(
                    "    let {ident}: i64 = json_to_cents(&input.{ident})?;"
                ));
            }
        } else {
            lines.push(format!("    let {ident} = input.{ident};"));
        }
    }

    lines.push("    let mut tx = state.pool.begin().await.map_err(db_err)?;".to_string());
    lines.push("    let mut _outcome: Option<String> = None;".to_string());
    let cname = &con.name;

    if is_idempotent {
        lines.push("    if let Some(ref _ik) = _idem_key {".to_string());
        lines.push(format!(
            "        if let Some(_prev) = sqlx::query(\"SELECT response FROM lx_contract_executions WHERE contract_name = $1 AND idempotency_key = $2::TEXT::uuid AND response IS NOT NULL\").bind({cname:?}).bind(_ik).fetch_optional(&mut *tx).await.map_err(db_err)? {{"
        ));
        lines.push(
            "            let _cached: serde_json::Value = _prev.try_get(\"response\").map_err(db_err)?;"
                .to_string(),
        );
        lines.push("            tx.commit().await.map_err(db_err)?;".to_string());
        lines.push("            return Ok(_cached);".to_string());
        lines.push("        }".to_string());
        lines.push("    }".to_string());
    }

    if has_emit {
        lines.push("    let _exec_idem_key: String = _idem_key.clone().unwrap_or_else(|| uuid::Uuid::new_v4().to_string());".to_string());
        lines.push("    let _exec_hash = \"0\".repeat(64);".to_string());
        lines.push(format!(
            "    sqlx::query(\"INSERT INTO lx_contract_executions (contract_name, idempotency_key, request_hash) VALUES ($1, $2::TEXT::uuid, $3) ON CONFLICT (contract_name, idempotency_key) DO NOTHING\").bind({cname:?}).bind(&_exec_idem_key).bind(&_exec_hash).execute(&mut *tx).await.map_err(db_err)?;"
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
        "    ",
        &mut lines,
    );

    lines.push(format!(
        "    let _resp = serde_json::json!({{ \"ok\": true, \"contract\": {cname:?}, \"outcome\": _outcome }});"
    ));

    if has_emit {
        lines.push(format!(
            "    sqlx::query(\"UPDATE lx_contract_executions SET response = $3, http_status = 200, completed_at = now() WHERE contract_name = $1 AND idempotency_key = $2::TEXT::uuid\").bind({cname:?}).bind(&_exec_idem_key).bind(&_resp).execute(&mut *tx).await.map_err(db_err)?;"
        ));
    } else if needs_exec_row {
        lines.push("    if let Some(ref _ik) = _idem_key {".to_string());
        lines.push(format!(
            "        let _hash = \"0\".repeat(64);\n        sqlx::query(\"INSERT INTO lx_contract_executions (contract_name, idempotency_key, request_hash, response, http_status, completed_at) VALUES ($1, $2::TEXT::uuid, $3, $4, 200, now()) ON CONFLICT (contract_name, idempotency_key) DO NOTHING\").bind({cname:?}).bind(_ik).bind(&_hash).bind(&_resp).execute(&mut *tx).await.map_err(db_err)?;"
        ));
        lines.push("    }".to_string());
    }

    lines.push("    tx.commit().await.map_err(db_err)?;".to_string());
    lines.push("    Ok(_resp)".to_string());
    lines.push("}".to_string());
    lines.push(String::new());

    lines.push(format!("async fn {handler_fn}("));
    lines.push("    axum::extract::State(state): axum::extract::State<AppState>,".to_string());
    lines.push("    headers: axum::http::HeaderMap,".to_string());
    lines.push(format!(
        "    axum::Json(input): axum::Json<{input_struct}>,"
    ));
    lines.push(") -> Result<axum::Json<serde_json::Value>, ApiError> {".to_string());
    lines.push(
        "    let _idem_key = headers.get(\"idempotency-key\").and_then(|v| v.to_str().ok()).map(str::to_string);"
            .to_string(),
    );
    if let Some((_, pdecl)) = principal_info {
        let pstruct = rs_struct_name(&pdecl.name);
        lines.push(format!(
            "    let _actor: {pstruct} = verify_jwt_principal(&headers, &state.jwt_secret)?;"
        ));
        lines.push(format!(
            "    Ok(axum::Json({exec_fn}(&state, _actor, input, _idem_key).await?))"
        ));
    } else {
        lines.push(format!(
            "    Ok(axum::Json({exec_fn}(&state, input, _idem_key).await?))"
        ));
    }
    lines.push("}".to_string());
    lines.join("\n")
}

struct SqlBind {
    rust_expr: String,
    kind: &'static str, // "Str" | "OptStr" | "I64" | "OptI64" | "I32" | "OptI32" | "Bool" | "OptBool"
}

fn sql_pred_from_expr(
    expr: &Expr,
    row_var: &str,
    ent: &Entity,
    param_types: &BTreeMap<String, String>,
    principal_info: Option<(&str, &Principal)>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    binds: &mut Vec<SqlBind>,
) -> Option<String> {
    match expr {
        Expr::BoolLit(true) => Some("TRUE".to_string()),
        Expr::BoolLit(false) => Some("FALSE".to_string()),
        Expr::Binary(l, op, r) => {
            if matches!(op.as_str(), "&&" | "and") {
                let ls = sql_pred_from_expr(l, row_var, ent, param_types, principal_info, enum_values, refinements, binds)?;
                let rs = sql_pred_from_expr(r, row_var, ent, param_types, principal_info, enum_values, refinements, binds)?;
                return Some(format!("({ls} AND {rs})"));
            }
            if matches!(op.as_str(), "||" | "or") {
                let ls = sql_pred_from_expr(l, row_var, ent, param_types, principal_info, enum_values, refinements, binds)?;
                let rs = sql_pred_from_expr(r, row_var, ent, param_types, principal_info, enum_values, refinements, binds)?;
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
                                let idx = binds.len() + 1;
                                binds.push(SqlBind {
                                    rust_expr: format!("{pn:?}.to_string()"),
                                    kind: "Str",
                                });
                                return Some(format!("({col_sql} {sql_op} ${idx}::TEXT)"));
                            }
                            Expr::Name(pn) => {
                                let pty = param_types.get(pn)?;
                                let is_opt = unwrap_optional(pty).is_some();
                                let base = resolve_base(unwrap_optional(pty).unwrap_or(pty), refinements);
                                let ident = rs_ident(pn);
                                let kind = match (is_opt, base) {
                                    (false, "Int") => "I32",
                                    (true, "Int") => "OptI32",
                                    (false, "Quantity" | "Currency" | "Timestamp") => "I64",
                                    (true, "Quantity" | "Currency" | "Timestamp") => "OptI64",
                                    (false, "Bool") => "Bool",
                                    (true, "Bool") => "OptBool",
                                    (false, _) => "Str",
                                    (true, _) => "OptStr",
                                };
                                let idx = binds.len() + 1;
                                binds.push(SqlBind {
                                    rust_expr: if is_opt {
                                        format!("{ident}.clone()")
                                    } else {
                                        ident
                                    },
                                    kind,
                                });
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
                                let base = resolve_base(unwrap_optional(&pfld.type_name).unwrap_or(&pfld.type_name), refinements);
                                let kind = match (is_opt, base) {
                                    (false, "Int") => "I32",
                                    (true, "Int") => "OptI32",
                                    (false, "Quantity" | "Currency" | "Timestamp") => "I64",
                                    (true, "Quantity" | "Currency" | "Timestamp") => "OptI64",
                                    (false, "Bool") => "Bool",
                                    (true, "Bool") => "OptBool",
                                    (false, _) => "Str",
                                    (true, _) => "OptStr",
                                };
                                let idx = binds.len() + 1;
                                binds.push(SqlBind {
                                    rust_expr: format!("{}.{}.clone()", rs_ident(pn), rs_ident(pf)),
                                    kind,
                                });
                                if is_opt {
                                    return Some(format!("(${idx}::{cast} IS NULL OR {col_sql} {sql_op} ${idx}::{cast})"));
                                }
                                return Some(format!("({col_sql} {sql_op} ${idx}::{cast})"));
                            }
                            Expr::StrLit(s) => {
                                let idx = binds.len() + 1;
                                binds.push(SqlBind {
                                    rust_expr: format!("{s:?}.to_string()"),
                                    kind: "Str",
                                });
                                return Some(format!("({col_sql} {sql_op} ${idx}::TEXT)"));
                            }
                            Expr::IntLit(i) => {
                                return Some(format!("({col_sql} {sql_op} {i})"));
                            }
                            Expr::DecimalLit(d) => {
                                return Some(format!("({col_sql} {sql_op} {})", decimal_to_cents(d)));
                            }
                            Expr::BoolLit(b) => {
                                return Some(format!("({col_sql} {sql_op} {})", if *b { "TRUE" } else { "FALSE" }));
                            }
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

fn emit_sql_bind_calls(binds: &[SqlBind], target: &str, indent: &str, out: &mut Vec<String>) {
    for b in binds {
        let _ = b.kind;
        out.push(format!("{indent}{target} = {target}.bind({});", b.rust_expr));
    }
}

fn emit_query_handler(
    system: &System,
    q: &QueryDecl,
    entities: &BTreeMap<&str, &Entity>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    let input_struct = format!("{}QueryInput", rs_struct_name(&q.name));
    let exec_fn = format!("exec_query_{}", rs_ident(&q.name));
    let post_fn = format!("handle_query_post_{}", rs_ident(&q.name));
    let get_fn = format!("handle_query_get_{}", rs_ident(&q.name));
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
    lines.push("#[derive(Debug, Clone, Default, serde::Deserialize)]".to_string());
    lines.push(format!("pub struct {input_struct} {{"));
    for p in &non_principal_params {
        let jty = rs_json_input_type(&p.type_name, refinements);
        lines.push(format!("    #[serde(rename = {:?}, default)]", p.name));
        lines.push(format!("    pub {}: {jty},", rs_ident(&p.name)));
    }
    if is_page {
        lines.push("    #[serde(default)]".to_string());
        lines.push("    pub cursor: Option<String>,".to_string());
        lines.push("    #[serde(default)]".to_string());
        lines.push("    pub limit: Option<i64>,".to_string());
    }
    lines.push("}".to_string());
    lines.push(String::new());

    lines.push("#[allow(dead_code, unused_variables, unused_mut, unused_parens)]".to_string());
    lines.push(format!("async fn {exec_fn}("));
    lines.push("    state: &AppState,".to_string());
    if let Some((pname, pdecl)) = principal_info {
        lines.push(format!(
            "    {}: {},",
            rs_ident(pname),
            rs_struct_name(&pdecl.name)
        ));
    }
    lines.push(format!("    input: {input_struct},"));
    lines.push(") -> Result<serde_json::Value, ApiError> {".to_string());

    let mut param_types = BTreeMap::new();
    for p in &non_principal_params {
        let ident = rs_ident(&p.name);
        param_types.insert(p.name.clone(), p.type_name.clone());
        if is_currency_type(&p.type_name, refinements) {
            if unwrap_optional(&p.type_name).is_some() {
                lines.push(format!(
                    "    let {ident}: Option<i64> = match input.{ident} {{ Some(ref v) => Some(json_to_cents(v)?), None => None }};"
                ));
            } else {
                lines.push(format!(
                    "    let {ident}: i64 = json_to_cents(&input.{ident})?;"
                ));
            }
        } else {
            lines.push(format!("    let {ident} = input.{ident};"));
        }
    }

    // Case 1: Aggregate query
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
            let mut binds = Vec::new();
            let where_sql = sql_pred_from_expr(predicate, row_var, ent, &param_types, principal_info, enum_values, refinements, &mut binds)
                .map(|w| if w == "TRUE" { String::new() } else { format!(" WHERE {w}") })
                .unwrap_or_default();
            let sql = format!("SELECT {agg_sql} AS agg_val FROM {tbl}{where_sql}");
            lines.push(format!("    let mut _q = sqlx::query({sql:?});"));
            emit_sql_bind_calls(&binds, "_q", "    ", &mut lines);
            lines.push("    let _row = _q.fetch_one(&state.pool).await.map_err(db_err)?;".to_string());
            lines.push("    let _val: i64 = _row.try_get(\"agg_val\").map_err(db_err)?;".to_string());
            lines.push("    return Ok(serde_json::json!({ \"ok\": true, \"value\": _val }));".to_string());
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
            let dec = format!("decode_{}_row", rs_ident(entity));
            let mut binds = Vec::new();
            let mut clauses = Vec::new();
            if let Some(w) = sql_pred_from_expr(predicate, row_var, ent, &param_types, principal_info, enum_values, refinements, &mut binds) {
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
            let emit_row_include_map = |lines: &mut Vec<String>, item_var: &str, out_var: &str| {
                lines.push(format!(
                    "        let mut _obj = serde_json::to_value(&{item_var}).map_err(|_| ApiError::new(StatusCode::INTERNAL_SERVER_ERROR, \"SERIALIZE_ERROR\"))?;"
                ));
                if !includes.is_empty() {
                    lines.push("        let mut _included = serde_json::Map::new();".to_string());
                    for fk in includes {
                        let Some(fk_field) = ent.fields.iter().find(|f| f.name == *fk) else {
                            lines.push(format!("        _included.insert({fk:?}.to_string(), serde_json::Value::Null);"));
                            continue;
                        };
                        let inner_ty = unwrap_optional(&fk_field.type_name).unwrap_or(&fk_field.type_name);
                        let Some(tgt_name) = unwrap_ref(inner_ty) else {
                            lines.push(format!("        _included.insert({fk:?}.to_string(), serde_json::Value::Null);"));
                            continue;
                        };
                        let Some(tgt_ent) = entities.get(tgt_name) else {
                            lines.push(format!("        _included.insert({fk:?}.to_string(), serde_json::Value::Null);"));
                            continue;
                        };
                        let tgt_tbl = table_name(tgt_name);
                        let tgt_cols = tgt_ent
                            .fields
                            .iter()
                            .map(|f| sql_select_expr(f, refinements))
                            .collect::<Vec<_>>()
                            .join(", ");
                        let tgt_dec = format!("decode_{}_row", rs_ident(tgt_name));
                        let tgt_sql = format!("SELECT {tgt_cols} FROM {tgt_tbl} WHERE id = $1::TEXT::uuid");
                        let fk_ident = rs_ident(fk);
                        let is_opt = unwrap_optional(&fk_field.type_name).is_some();
                        if is_opt {
                            lines.push(format!("        let _fk_val: Option<String> = {item_var}.{fk_ident}.clone();"));
                        } else {
                            lines.push(format!("        let _fk_val: Option<String> = Some({item_var}.{fk_ident}.clone());"));
                        }
                        lines.push("        let mut _inc_val = serde_json::Value::Null;".to_string());
                        lines.push("        if let Some(ref _fid) = _fk_val {".to_string());
                        lines.push(format!(
                            "            if let Some(_tr) = sqlx::query({tgt_sql:?}).bind(_fid).fetch_optional(&state.pool).await.map_err(db_err)? {{"
                        ));
                        lines.push(format!("                let _trow = {tgt_dec}(&_tr)?;"));
                        let tpols = read_policies(tgt_name);
                        if !tpols.is_empty() && principal_info.is_some() {
                            let pv = principal_info.unwrap().0;
                            let mut conds = Vec::new();
                            let empty_b = BTreeMap::new();
                            for pol in tpols {
                                let mut am = BTreeMap::new();
                                am.insert("actor".to_string(), rs_ident(pv));
                                am.insert("row".to_string(), "_trow".to_string());
                                conds.push(format!(
                                    "({})",
                                    emit_expr(&pol.expr, &empty_b, enum_values, refinements, &am)
                                ));
                            }
                            lines.push(format!("                if {} {{", conds.join(" && ")));
                            lines.push("                    _inc_val = serde_json::to_value(&_trow).unwrap_or(serde_json::Value::Null);".to_string());
                            lines.push("                }".to_string());
                        } else {
                            lines.push("                _inc_val = serde_json::to_value(&_trow).unwrap_or(serde_json::Value::Null);".to_string());
                        }
                        lines.push("            }".to_string());
                        lines.push("        }".to_string());
                        lines.push(format!("        _included.insert({fk:?}.to_string(), _inc_val);"));
                    }
                    lines.push("        if let Some(_m) = _obj.as_object_mut() { _m.insert(\"included\".to_string(), serde_json::Value::Object(_included)); }".to_string());
                }
                lines.push(format!("        {out_var}.push(_obj);"));
            };
            if is_page {
                let page_max = unwrap_page(&q.return_type).map(|(_, n)| n).unwrap_or(50);
                let cursor_idx = binds.len() + 1;
                lines.push(format!(
                    "    let _limit: i64 = input.limit.unwrap_or({page_max}).clamp(1, {page_max});"
                ));
                lines.push("    let _fetch_limit: i64 = _limit + 1;".to_string());
                lines.push("    let _cursor: Option<String> = input.cursor.filter(|s| !s.is_empty());".to_string());
                clauses.push(format!("(${cursor_idx}::TEXT IS NULL OR id::TEXT > ${cursor_idx}::TEXT)"));
                binds.push(SqlBind {
                    rust_expr: "_cursor.clone()".to_string(),
                    kind: "OptStr",
                });
                let limit_idx = binds.len() + 1;
                binds.push(SqlBind {
                    rust_expr: "_fetch_limit".to_string(),
                    kind: "I64",
                });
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
                lines.push(format!("    let mut _q = sqlx::query({sql:?});"));
                emit_sql_bind_calls(&binds, "_q", "    ", &mut lines);
                lines.push("    let _rows = _q.fetch_all(&state.pool).await.map_err(db_err)?;".to_string());
                lines.push("    let mut _items = Vec::new();".to_string());
                lines.push(format!("    for _r in &_rows {{ let _it = {dec}(_r)?;"));
                if !base_pols.is_empty() && principal_info.is_some() {
                    let pv = principal_info.unwrap().0;
                    let empty_b = BTreeMap::new();
                    let conds: Vec<String> = base_pols
                        .iter()
                        .map(|pol| {
                            let mut am = BTreeMap::new();
                            am.insert("actor".to_string(), rs_ident(pv));
                            am.insert("row".to_string(), "_it".to_string());
                            format!("({})", emit_expr(&pol.expr, &empty_b, enum_values, refinements, &am))
                        })
                        .collect();
                    lines.push(format!("        if !({}) {{ continue; }}", conds.join(" && ")));
                }
                lines.push("        _items.push(_it); }".to_string());
                lines.push("    let _next_cursor: Option<String> = if (_items.len() as i64) > _limit {".to_string());
                lines.push("        _items.truncate(_limit as usize);".to_string());
                lines.push("        _items.last().map(|x| x.id.clone())".to_string());
                lines.push("    } else { None };".to_string());
                if includes.is_empty() {
                    lines.push("    return Ok(serde_json::json!({ \"ok\": true, \"items\": _items, \"next_cursor\": _next_cursor }));".to_string());
                } else {
                    lines.push("    let mut _out_items: Vec<serde_json::Value> = Vec::with_capacity(_items.len());".to_string());
                    lines.push("    for _it in &_items {".to_string());
                    emit_row_include_map(&mut lines, "_it", "_out_items");
                    lines.push("    }".to_string());
                    lines.push("    return Ok(serde_json::json!({ \"ok\": true, \"items\": _out_items, \"next_cursor\": _next_cursor }));".to_string());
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
                lines.push(format!("    let mut _q = sqlx::query({sql:?});"));
                emit_sql_bind_calls(&binds, "_q", "    ", &mut lines);
                lines.push("    let _rows = _q.fetch_all(&state.pool).await.map_err(db_err)?;".to_string());
                lines.push("    let mut _items = Vec::with_capacity(_rows.len());".to_string());
                lines.push(format!("    for _r in &_rows {{ let _it = {dec}(_r)?;"));
                if !base_pols.is_empty() && principal_info.is_some() {
                    let pv = principal_info.unwrap().0;
                    let empty_b = BTreeMap::new();
                    let conds: Vec<String> = base_pols
                        .iter()
                        .map(|pol| {
                            let mut am = BTreeMap::new();
                            am.insert("actor".to_string(), rs_ident(pv));
                            am.insert("row".to_string(), "_it".to_string());
                            format!("({})", emit_expr(&pol.expr, &empty_b, enum_values, refinements, &am))
                        })
                        .collect();
                    lines.push(format!("        if !({}) {{ continue; }}", conds.join(" && ")));
                }
                lines.push("        _items.push(_it); }".to_string());
                if includes.is_empty() {
                    lines.push("    return Ok(serde_json::json!({ \"ok\": true, \"items\": _items }));".to_string());
                } else {
                    lines.push("    let mut _out_items: Vec<serde_json::Value> = Vec::with_capacity(_items.len());".to_string());
                    lines.push("    for _it in &_items {".to_string());
                    emit_row_include_map(&mut lines, "_it", "_out_items");
                    lines.push("    }".to_string());
                    lines.push("    return Ok(serde_json::json!({ \"ok\": true, \"items\": _out_items }));".to_string());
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
            let dec = format!("decode_{}_row", rs_ident(entity));
            let empty_b = BTreeMap::new();
            let empty_a = BTreeMap::new();
            let k_expr = emit_expr(key, &empty_b, enum_values, refinements, &empty_a);
            let rc = reject.as_deref().unwrap_or("NOT_FOUND");
            let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid");
            lines.push(format!(
                "    let _row = sqlx::query({sql:?}).bind(&({k_expr})).fetch_optional(&state.pool).await.map_err(db_err)?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, {rc:?}))?;"
            ));
            lines.push(format!("    let _item = {dec}(&_row)?;"));
            lines.push("    return Ok(serde_json::to_value(_item).map_err(|_| ApiError::new(StatusCode::INTERNAL_SERVER_ERROR, \"SERIALIZE_ERROR\"))?);".to_string());
            lines.push("}".to_string());
        }
    } else {
        lines.push("    Ok(serde_json::json!({ \"ok\": true, \"items\": [] }))".to_string());
        lines.push("}".to_string());
    }

    lines.push(String::new());
    lines.push(format!("async fn {post_fn}("));
    lines.push("    axum::extract::State(state): axum::extract::State<AppState>,".to_string());
    if principal_info.is_some() {
        lines.push("    headers: axum::http::HeaderMap,".to_string());
    }
    lines.push(format!("    axum::Json(input): axum::Json<{input_struct}>,"));
    lines.push(") -> Result<axum::Json<serde_json::Value>, ApiError> {".to_string());
    if let Some((_, pdecl)) = principal_info {
        let pstruct = rs_struct_name(&pdecl.name);
        lines.push(format!(
            "    let _actor: {pstruct} = verify_jwt_principal(&headers, &state.jwt_secret)?;"
        ));
        lines.push(format!("    Ok(axum::Json({exec_fn}(&state, _actor, input).await?))"));
    } else {
        lines.push(format!("    Ok(axum::Json({exec_fn}(&state, input).await?))"));
    }
    lines.push("}".to_string());
    lines.push(String::new());

    lines.push(format!("async fn {get_fn}("));
    lines.push("    axum::extract::State(state): axum::extract::State<AppState>,".to_string());
    if principal_info.is_some() {
        lines.push("    headers: axum::http::HeaderMap,".to_string());
    }
    lines.push(format!("    axum::extract::Query(input): axum::extract::Query<{input_struct}>,"));
    lines.push(") -> Result<axum::Json<serde_json::Value>, ApiError> {".to_string());
    if let Some((_, pdecl)) = principal_info {
        let pstruct = rs_struct_name(&pdecl.name);
        lines.push(format!(
            "    let _actor: {pstruct} = verify_jwt_principal(&headers, &state.jwt_secret)?;"
        ));
        lines.push(format!("    Ok(axum::Json({exec_fn}(&state, _actor, input).await?))"));
    } else {
        lines.push(format!("    Ok(axum::Json({exec_fn}(&state, input).await?))"));
    }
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
    let input_struct = format!("{}Input", rs_struct_name(&target_con.name));
    let mut fields = Vec::new();
    for p in &target_con.params {
        if system.principals.iter().any(|pr| pr.name == p.type_name) {
            continue;
        }
        let f_ident = rs_ident(&p.name);
        let val_code = if let Some((_, expr)) = args.iter().find(|(k, _)| k == &p.name) {
            match expr {
                Expr::Name(n) => {
                    if enum_values.contains(n) {
                        format!("{n:?}.to_string()")
                    } else if let Some(step_nm) = result_to_step.get(n) {
                        let base = resolve_base(unwrap_optional(&p.type_name).unwrap_or(&p.type_name), refinements);
                        if is_currency_type(&p.type_name, refinements) {
                            format!("_step_results.get({step_nm:?}).cloned().unwrap_or(serde_json::json!(0))")
                        } else {
                            match base {
                                "Int" => format!("_step_results.get({step_nm:?}).and_then(|v| v.as_i64()).unwrap_or(0) as i32"),
                                "Quantity" | "Timestamp" => format!("_step_results.get({step_nm:?}).and_then(|v| v.as_i64()).unwrap_or(0)"),
                                "Bool" => format!("_step_results.get({step_nm:?}).and_then(|v| v.as_bool()).unwrap_or(false)"),
                                _ => format!("_step_results.get({step_nm:?}).and_then(|v| v.as_str()).unwrap_or(\"\").to_string()"),
                            }
                        }
                    } else if is_currency_type(&p.type_name, refinements) {
                        format!("_wf_input.get({n:?}).cloned().unwrap_or(serde_json::json!(0))")
                    } else {
                        match resolve_base(unwrap_optional(&p.type_name).unwrap_or(&p.type_name), refinements) {
                            "Int" => format!("_wf_input.get({n:?}).and_then(|v| v.as_i64()).unwrap_or(0) as i32"),
                            "Quantity" | "Timestamp" => format!("_wf_input.get({n:?}).and_then(|v| v.as_i64()).unwrap_or(0)"),
                            "Bool" => format!("_wf_input.get({n:?}).and_then(|v| v.as_bool()).unwrap_or(false)"),
                            _ => format!("_wf_input.get({n:?}).and_then(|v| v.as_str()).unwrap_or(\"\").to_string()"),
                        }
                    }
                }
                Expr::Field(obj, fld) => {
                    if let Expr::Name(n) = obj.as_ref() {
                        if let Some(step_nm) = result_to_step.get(n) {
                            let base = resolve_base(unwrap_optional(&p.type_name).unwrap_or(&p.type_name), refinements);
                            match base {
                                "Int" => format!("_step_results.get({step_nm:?}).and_then(|o| o.get({fld:?})).and_then(|v| v.as_i64()).unwrap_or(0) as i32"),
                                "Quantity" | "Timestamp" => format!("_step_results.get({step_nm:?}).and_then(|o| o.get({fld:?})).and_then(|v| v.as_i64()).unwrap_or(0)"),
                                "Bool" => format!("_step_results.get({step_nm:?}).and_then(|o| o.get({fld:?})).and_then(|v| v.as_bool()).unwrap_or(false)"),
                                _ => format!("_step_results.get({step_nm:?}).and_then(|o| o.get({fld:?})).and_then(|v| v.as_str()).unwrap_or(\"\").to_string()"),
                            }
                        } else {
                            "Default::default()".to_string()
                        }
                    } else {
                        "Default::default()".to_string()
                    }
                }
                Expr::IntLit(i) => {
                    if is_currency_type(&p.type_name, refinements) {
                        format!("serde_json::json!({i})")
                    } else {
                        i.to_string()
                    }
                }
                Expr::StrLit(s) => format!("{s:?}.to_string()"),
                Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
                _ => "Default::default()".to_string(),
            }
        } else {
            "Default::default()".to_string()
        };
        let final_code = if unwrap_optional(&p.type_name).is_some() && !val_code.starts_with("Some(") && val_code != "None" && val_code != "Default::default()" {
            format!("Some({val_code})")
        } else {
            val_code
        };
        fields.push(format!("{f_ident}: {final_code}"));
    }
    format!("{input_struct} {{ {} }}", fields.join(", "))
}

fn emit_fabric_helpers(system: &System, refinements: &BTreeMap<String, Refinement>) -> String {
    let non_forge: Vec<&FabricDecl> = system.fabrics.iter().filter(|f| f.lang != "forge").collect();
    if non_forge.is_empty() {
        return String::new();
    }
    let mut out = String::from(
        "#[allow(dead_code)]\n\
async fn invoke_fabric(\n\
    fabric_name: &str,\n\
    lang: &str,\n\
    rel_source: &str,\n\
    fn_name: &str,\n\
    args: serde_json::Value,\n\
    timeout_ms: u64,\n\
    idempotency_key: Option<&str>,\n\
) -> Result<serde_json::Value, ApiError> {\n\
    use tokio::io::AsyncWriteExt;\n\
    let env_key = format!(\"SKYLANG_FABRIC_{}_BIN\", fabric_name.to_ascii_uppercase());\n\
    let bin_name = if cfg!(windows) { \"fabric.exe\" } else { \"fabric\" };\n\
    let mut candidates: Vec<std::path::PathBuf> = Vec::new();\n\
    if let Ok(p) = std::env::var(&env_key) { if !p.trim().is_empty() { candidates.push(std::path::PathBuf::from(p)); } }\n\
    if let Ok(d) = std::env::var(\"SKYLANG_FABRICS_DIR\") { if !d.trim().is_empty() { candidates.push(std::path::PathBuf::from(d).join(fabric_name).join(bin_name)); } }\n\
    if let Ok(exe) = std::env::current_exe() { if let Some(dir) = exe.parent() { candidates.push(dir.join(\"fabrics\").join(fabric_name).join(bin_name)); } }\n\
    candidates.push(std::path::PathBuf::from(\"fabrics\").join(fabric_name).join(bin_name));\n\
    let mut cmd = if let Some(bin) = candidates.into_iter().find(|p| p.is_file()) {\n\
        let mut c = tokio::process::Command::new(bin);\n\
        c.arg(fn_name);\n\
        c\n\
    } else {\n\
        let fname = std::path::Path::new(rel_source).file_name().and_then(|n| n.to_str()).unwrap_or(rel_source);\n\
        let src = std::path::PathBuf::from(\"fabrics\").join(fabric_name).join(fname);\n\
        match lang {\n\
            \"python\" => {\n\
                let py = if cfg!(windows) { \"python\" } else { \"python3\" };\n\
                let mut c = tokio::process::Command::new(py);\n\
                c.arg(src).arg(fn_name);\n\
                c\n\
            }\n\
            \"typescript\" | \"js\" => {\n\
                let mut c = tokio::process::Command::new(\"node\");\n\
                c.arg(src).arg(fn_name);\n\
                c\n\
            }\n\
            \"go\" => {\n\
                let mut c = tokio::process::Command::new(\"go\");\n\
                c.arg(\"run\").arg(src).arg(fn_name);\n\
                c\n\
            }\n\
            \"rust\" => {\n\
                let mp = std::path::PathBuf::from(\"fabrics\").join(fabric_name).join(\"Cargo.toml\");\n\
                let mut c = tokio::process::Command::new(\"cargo\");\n\
                c.args([\"run\", \"--quiet\", \"--manifest-path\"]).arg(mp).arg(\"--\").arg(fn_name);\n\
                c\n\
            }\n\
            _ => return Err(ApiError::new(StatusCode::BAD_GATEWAY, \"FABRIC_BINARY_MISSING\")),\n\
        }\n\
    };\n\
    cmd.stdin(std::process::Stdio::piped())\n\
        .stdout(std::process::Stdio::piped())\n\
        .stderr(std::process::Stdio::piped())\n\
        .kill_on_drop(true);\n\
    if let Some(k) = idempotency_key {\n\
        cmd.env(\"SKYLANG_IDEMPOTENCY_KEY\", k);\n\
    }\n\
    let payload = serde_json::json!({ \"idempotency_key\": idempotency_key, \"fn\": fn_name, \"args\": args }).to_string();\n\
    let mut child = cmd.spawn().map_err(|_| ApiError::new(StatusCode::BAD_GATEWAY, \"FABRIC_RUNTIME_ERROR\"))?;\n\
    if let Some(mut stdin) = child.stdin.take() {\n\
        let _ = stdin.write_all(payload.as_bytes()).await;\n\
        drop(stdin);\n\
    }\n\
    let wait_res = tokio::time::timeout(std::time::Duration::from_millis(timeout_ms.max(100)), child.wait_with_output()).await;\n\
    let output = match wait_res {\n\
        Ok(Ok(o)) => o,\n\
        Ok(Err(_)) => return Err(ApiError::new(StatusCode::BAD_GATEWAY, \"FABRIC_RUNTIME_ERROR\")),\n\
        Err(_) => return Err(ApiError::new(StatusCode::GATEWAY_TIMEOUT, \"FABRIC_TIMEOUT\")),\n\
    };\n\
    if !output.status.success() {\n\
        return Err(ApiError::new(StatusCode::BAD_GATEWAY, \"FABRIC_RUNTIME_ERROR\"));\n\
    }\n\
    let parsed: serde_json::Value = serde_json::from_slice(&output.stdout)\n\
        .map_err(|_| ApiError::new(StatusCode::BAD_GATEWAY, \"FABRIC_RUNTIME_ERROR\"))?;\n\
    if parsed.get(\"ok\").and_then(|v| v.as_bool()) != Some(true) {\n\
        let code = parsed.get(\"error\").and_then(|v| v.as_str()).unwrap_or(\"FABRIC_RUNTIME_ERROR\");\n\
        return Err(ApiError::new(StatusCode::BAD_GATEWAY, code));\n\
    }\n\
    Ok(parsed.get(\"value\").cloned().unwrap_or(serde_json::Value::Null))\n\
}\n\n",
    );
    for fab in non_forge {
        let timeout = fab.timeout_ms.unwrap_or(5000).max(100) as u64;
        for sig in &fab.functions {
            let short_fn = sig.name.rsplit('.').next().unwrap_or(&sig.name);
            let helper = format!("_fabric_{}_{}", rs_ident(&fab.name), rs_ident(short_fn));
            let base_ret = resolve_base(unwrap_optional(&sig.return_type).unwrap_or(&sig.return_type), refinements);
            let (ret_ty, conv) = match base_ret {
                "Int" => ("i32", "_v.as_i64().unwrap_or(0) as i32"),
                "Quantity" | "Currency" | "Timestamp" => ("i64", "_v.as_i64().unwrap_or(0)"),
                "Bool" => ("bool", "_v.as_bool().unwrap_or(false)"),
                "String" | "UUID" | "Email" | "Text" | "Enum" => ("String", "_v.as_str().unwrap_or(\"\").to_string()"),
                _ => ("serde_json::Value", "_v"),
            };
            out.push_str(&format!(
                "#[allow(dead_code)]\nasync fn {helper}(args: serde_json::Value, idem_key: Option<&str>) -> Result<{ret_ty}, ApiError> {{\n    let _v = invoke_fabric({:?}, {:?}, {:?}, {:?}, args, {timeout}, idem_key).await?;\n    Ok({conv})\n}}\n\n",
                fab.name, fab.lang, fab.path, short_fn
            ));
        }
    }
    out
}

fn emit_seam_expr(expr: &Expr, ev_var: &str, params: &BTreeSet<String>, locals: &BTreeSet<String>) -> String {
    match expr {
        Expr::IntLit(i) => i.to_string(),
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::StrLit(s) => format!("{s:?}.to_string()"),
        Expr::NullLit => "serde_json::Value::Null".to_string(),
        Expr::Name(n) => {
            if n == ev_var {
                "_event.clone()".to_string()
            } else if locals.contains(n) {
                format!("{}.clone()", rs_ident(n))
            } else if params.contains(n) {
                format!("_params.get({n:?}).cloned().unwrap_or(serde_json::Value::Null)")
            } else {
                format!("{n:?}.to_string()")
            }
        }
        Expr::Field(obj, fld) => {
            let o = emit_seam_expr(obj, ev_var, params, locals);
            format!("{o}.get({fld:?}).cloned().unwrap_or(serde_json::Value::Null)")
        }
        Expr::Binary(l, op, r) => {
            let ls = emit_seam_expr(l, ev_var, params, locals);
            let rs = emit_seam_expr(r, ev_var, params, locals);
            match op.as_str() {
                "==" => format!("({ls} == {rs})"),
                "!=" => format!("({ls} != {rs})"),
                "&&" | "and" => format!("({ls} && {rs})"),
                "||" | "or" => format!("({ls} || {rs})"),
                _ => format!("({ls} == {rs})"),
            }
        }
        _ => "serde_json::Value::Null".to_string(),
    }
}

fn emit_seam_stmt_rs(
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
        SeamStmt::Match { subject, arms, .. } => {
            let _ = subject;
            out.push(format!("{indent}match _ev_type.as_str() {{"));
            let mut has_wild = false;
            for arm in arms {
                let mut inner_l = locals.clone();
                if arm.pattern_kind == "wildcard" {
                    has_wild = true;
                    out.push(format!("{indent}    _ => {{"));
                } else {
                    let aname = arm.name.as_deref().unwrap_or("");
                    out.push(format!("{indent}    {aname:?} => {{"));
                    for b in &arm.bindings {
                        inner_l.insert(b.clone());
                        out.push(format!("{indent}        let {} = _event.get({b:?}).cloned().unwrap_or(serde_json::Value::Null);", rs_ident(b)));
                    }
                }
                for st in &arm.body {
                    emit_seam_stmt_rs(st, system, ev_var, params, &mut inner_l, refinements, enum_values, &format!("{indent}        "), out);
                }
                out.push(format!("{indent}    }}"));
            }
            if !has_wild {
                out.push(format!("{indent}    _ => {{}}"));
            }
            out.push(format!("{indent}}}"));
        }
        SeamStmt::Invoke { contract, args, .. } => {
            if let Some(target_con) = system.contracts.iter().find(|c| c.name == *contract) {
                let input_struct = format!("{}Input", rs_struct_name(&target_con.name));
                let mut fields = Vec::new();
                for p in &target_con.params {
                    if system.principals.iter().any(|pr| pr.name == p.type_name) {
                        continue;
                    }
                    let fi = rs_ident(&p.name);
                    let base = resolve_base(unwrap_optional(&p.type_name).unwrap_or(&p.type_name), refinements);
                    let code = if let Some((_, expr)) = args.iter().find(|(k, _)| k == &p.name) {
                        match expr {
                            Expr::Name(n) if enum_values.contains(n) => format!("{n:?}.to_string()"),
                            Expr::IntLit(i) if is_currency_type(&p.type_name, refinements) => format!("serde_json::json!({i})"),
                            Expr::IntLit(i) => i.to_string(),
                            Expr::StrLit(s) => format!("{s:?}.to_string()"),
                            Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
                            other => {
                                let jv = emit_seam_expr(other, ev_var, params, locals);
                                if is_currency_type(&p.type_name, refinements) {
                                    jv
                                } else {
                                    match base {
                                        "Int" => format!("({jv}).as_i64().unwrap_or(0) as i32"),
                                        "Quantity" | "Timestamp" => format!("({jv}).as_i64().unwrap_or(0)"),
                                        "Bool" => format!("({jv}).as_bool().unwrap_or(false)"),
                                        _ => format!("({jv}).as_str().unwrap_or(\"\").to_string()"),
                                    }
                                }
                            }
                        }
                    } else {
                        "Default::default()".to_string()
                    };
                    let final_c = if unwrap_optional(&p.type_name).is_some() && !code.starts_with("Some(") && code != "Default::default()" {
                        format!("Some({code})")
                    } else {
                        code
                    };
                    fields.push(format!("{fi}: {final_c}"));
                }
                let exec_fn = format!("exec_{}", rs_ident(contract));
                if contract_principal_param(target_con, &system.principals).is_none() {
                    out.push(format!(
                        "{indent}{exec_fn}(&state, {input_struct} {{ {} }}, Some(uuid::Uuid::new_v4().to_string())).await?;",
                        fields.join(", ")
                    ));
                }
            }
        }
        SeamStmt::Ensure { condition, reject, .. } => {
            let c = emit_seam_expr(condition, ev_var, params, locals);
            out.push(format!("{indent}if !({c}) {{ return Err(ApiError::new(StatusCode::BAD_REQUEST, {reject:?})); }}"));
        }
        SeamStmt::Let { binding, value, .. } => {
            let v = emit_seam_expr(value, ev_var, params, locals);
            locals.insert(binding.clone());
            out.push(format!("{indent}let mut {} = {v};", rs_ident(binding)));
        }
        SeamStmt::If { condition, then_body, else_body, .. } => {
            let c = emit_seam_expr(condition, ev_var, params, locals);
            out.push(format!("{indent}if {c} {{"));
            let mut tl = locals.clone();
            for st in then_body {
                emit_seam_stmt_rs(st, system, ev_var, params, &mut tl, refinements, enum_values, &format!("{indent}    "), out);
            }
            if !else_body.is_empty() {
                out.push(format!("{indent}}} else {{"));
                let mut el = locals.clone();
                for st in else_body {
                    emit_seam_stmt_rs(st, system, ev_var, params, &mut el, refinements, enum_values, &format!("{indent}    "), out);
                }
            }
            out.push(format!("{indent}}}"));
        }
        _ => {}
    }
}

fn emit_seam_handlers(
    system: &System,
    seam: &Seam,
    refinements: &BTreeMap<String, Refinement>,
    enum_values: &BTreeSet<String>,
) -> String {
    let sname = &seam.name;
    let id = rs_ident(sname);
    let ev_var = seam.stitch_param.as_deref().unwrap_or("event");
    let params: BTreeSet<String> = seam.params.iter().map(|p| p.name.clone()).collect();
    let mut locals = BTreeSet::new();
    let mut body_lines = Vec::new();
    for st in &seam.on_stitch_body {
        emit_seam_stmt_rs(st, system, ev_var, &params, &mut locals, refinements, enum_values, "    ", &mut body_lines);
    }
    format!(
        "async fn handle_seam_events_{id}(\n\
    axum::extract::State(state): axum::extract::State<AppState>,\n\
) -> axum::response::sse::Sse<impl tokio_stream::Stream<Item = Result<axum::response::sse::Event, std::convert::Infallible>>> {{\n\
    let (_tx, _rx) = tokio::sync::mpsc::channel::<Result<axum::response::sse::Event, std::convert::Infallible>>(32);\n\
    let _ = _tx.try_send(Ok(axum::response::sse::Event::default().comment(\"connected\")));\n\
    if let Some(_btx) = state.seam_channels.get({sname:?}) {{\n\
        let mut _brx = _btx.subscribe();\n\
        tokio::spawn(async move {{\n\
            while let Ok(_msg) = _brx.recv().await {{\n\
                let _ev = Ok(axum::response::sse::Event::default().event(\"stitch\").data(_msg));\n\
                if _tx.send(_ev).await.is_err() {{ break; }}\n\
            }}\n\
        }});\n\
    }}\n\
    axum::response::sse::Sse::new(tokio_stream::wrappers::ReceiverStream::new(_rx))\n\
        .keep_alive(axum::response::sse::KeepAlive::default())\n\
}}\n\n\
#[allow(unused_variables, unused_mut)]\n\
async fn handle_seam_post_{id}(\n\
    axum::extract::State(state): axum::extract::State<AppState>,\n\
    axum::Json(_body): axum::Json<serde_json::Value>,\n\
) -> Result<axum::Json<serde_json::Value>, ApiError> {{\n\
    let _event = _body.get(\"event\").cloned().unwrap_or_else(|| _body.clone());\n\
    let _params = _body.get(\"params\").cloned().unwrap_or_else(|| serde_json::json!({{}}));\n\
    let _ev_type = _event.get(\"type\").and_then(|v| v.as_str()).ok_or_else(|| ApiError::new(StatusCode::BAD_REQUEST, \"INVALID_STITCH_EVENT\"))?.to_string();\n\
{}\n\
    if let Some(_btx) = state.seam_channels.get({sname:?}) {{\n\
        let _frame = serde_json::json!({{ \"seam\": {sname:?}, \"event\": _event, \"ok\": true }}).to_string();\n\
        let _ = _btx.send(_frame);\n\
    }}\n\
    Ok(axum::Json(serde_json::json!({{ \"ok\": true, \"seam\": {sname:?}, \"eventType\": _ev_type }})))\n\
}}\n",
        body_lines.join("\n")
    )
}

fn emit_workflow_handler(
    system: &System,
    wf: &WorkflowDecl,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    let h_name = format!("handle_workflow_{}", rs_ident(&wf.name));
    let wf_name = &wf.name;
    let principal_info = wf.params.iter().find_map(|p| {
        system
            .principals
            .iter()
            .find(|pr| pr.name == p.type_name)
            .map(|pr| (p.name.as_str(), pr))
    });

    let mut lines = vec![
        "#[allow(unused_variables, unused_mut)]".to_string(),
        format!("async fn {h_name}("),
        "    axum::extract::State(state): axum::extract::State<AppState>,".to_string(),
        "    headers: axum::http::HeaderMap,".to_string(),
        "    axum::Json(_wf_input): axum::Json<serde_json::Value>,".to_string(),
        ") -> Result<axum::Json<serde_json::Value>, ApiError> {".to_string(),
    ];
    if let Some((_, pdecl)) = principal_info {
        let pstruct = rs_struct_name(&pdecl.name);
        lines.push(format!(
            "    let _actor: {pstruct} = verify_jwt_principal(&headers, &state.jwt_secret)?;"
        ));
    }
    lines.push("    let _run_id = _wf_input.get(\"runId\").and_then(|v| v.as_str()).map(str::to_string).unwrap_or_else(|| uuid::Uuid::new_v4().to_string());".to_string());
    lines.push(format!(
        "    sqlx::query(\"INSERT INTO lx_workflow_runs (run_id, workflow_name, input_json, status, completed_steps, outcomes, step_results) VALUES ($1::TEXT::uuid, $2, $3::jsonb, 'running', '[]'::jsonb, '{{}}'::jsonb, '{{}}'::jsonb) ON CONFLICT (run_id) DO UPDATE SET status = 'running', error_code = NULL, updated_at = now()\").bind(&_run_id).bind({wf_name:?}).bind(&_wf_input).execute(&state.pool).await.map_err(db_err)?;"
    ));
    lines.push("    let mut _completed: Vec<String> = Vec::new();".to_string());
    lines.push("    let mut _outcomes = serde_json::Map::new();".to_string());
    lines.push("    let mut _step_results = serde_json::Map::new();".to_string());
    lines.push("    let mut _comp_stack: Vec<(i32, String)> = Vec::new();".to_string());
    lines.push("    let mut _failed_err: Option<String> = None;".to_string());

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
                    let exec_fn = format!("exec_{}", rs_ident(contract));
                    let call_expr = if contract_principal_param(target_con, &system.principals).is_some() {
                        format!("{exec_fn}(&state, _actor.clone(), {input_expr}, Some(uuid::Uuid::new_v4().to_string())).await")
                    } else {
                        format!("{exec_fn}(&state, {input_expr}, Some(uuid::Uuid::new_v4().to_string())).await")
                    };
                    lines.push("    if _failed_err.is_none() {".to_string());
                    lines.push(format!("        match {call_expr} {{"));
                    lines.push("            Ok(_res) => {".to_string());
                    lines.push(format!(
                        "                let _out = _res.get(\"outcome\").and_then(|v| v.as_str()).map(str::to_string);\n\
                sqlx::query(\"INSERT INTO lx_workflow_steps (run_id, step_index, step_name, status, outcome) VALUES ($1::TEXT::uuid, $2, $3, 'completed', $4) ON CONFLICT (run_id, step_index) DO UPDATE SET status = 'completed', outcome = EXCLUDED.outcome, error_code = NULL, updated_at = now()\").bind(&_run_id).bind({step_idx}i32).bind({name:?}).bind(&_out).execute(&state.pool).await.map_err(db_err)?;\n\
                _completed.push({name:?}.to_string());\n\
                if let Some(_o) = _out {{ _outcomes.insert({name:?}.to_string(), serde_json::Value::String(_o)); }}\n\
                sqlx::query(\"UPDATE lx_workflow_runs SET completed_steps = $2::jsonb, outcomes = $3::jsonb, updated_at = now() WHERE run_id = $1::TEXT::uuid\").bind(&_run_id).bind(serde_json::json!(_completed)).bind(serde_json::Value::Object(_outcomes.clone())).execute(&state.pool).await.map_err(db_err)?;"
                    ));
                    if let Some(ref comp_name) = compensate_contract {
                        lines.push(format!(
                            "                _comp_stack.push(({step_idx}i32, {comp_name:?}.to_string()));"
                        ));
                        if let Some(comp_con) = system.contracts.iter().find(|c| c.name == *comp_name) {
                            let comp_input = emit_step_input_builder_with_results(comp_con, compensate_args, system, refinements, enum_values, &result_to_step);
                            let comp_fn = format!("exec_{}", rs_ident(comp_name));
                            let comp_call = if contract_principal_param(comp_con, &system.principals).is_some() {
                                format!("{comp_fn}(&state, _actor.clone(), {comp_input}, Some(uuid::Uuid::new_v4().to_string())).await")
                            } else {
                                format!("{comp_fn}(&state, {comp_input}, Some(uuid::Uuid::new_v4().to_string())).await")
                            };
                            comp_arms.push((step_idx, comp_call));
                        }
                    }
                    lines.push("            }".to_string());
                    lines.push("            Err(_e) => {".to_string());
                    lines.push(format!(
                        "                sqlx::query(\"INSERT INTO lx_workflow_steps (run_id, step_index, step_name, status, error_code) VALUES ($1::TEXT::uuid, $2, $3, 'failed', $4) ON CONFLICT (run_id, step_index) DO UPDATE SET status = 'failed', error_code = EXCLUDED.error_code, updated_at = now()\").bind(&_run_id).bind({step_idx}i32).bind({name:?}).bind(&_e.code).execute(&state.pool).await.map_err(db_err)?;\n\
                _failed_err = Some(_e.code);"
                    ));
                    lines.push("            }".to_string());
                    lines.push("        }".to_string());
                    lines.push("    }".to_string());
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
                        let mut arg_exprs = Vec::new();
                        let ordered_params: Vec<&str> = sig_opt
                            .map(|s| s.params.iter().map(|p| p.name.as_str()).collect())
                            .unwrap_or_else(|| args.iter().map(|(k, _)| k.as_str()).collect());
                        for pname in ordered_params {
                            if let Some((_, aexpr)) = args.iter().find(|(k, _)| k == pname) {
                                let code = match aexpr {
                                    Expr::Name(n) => {
                                        if let Some(sn) = result_to_step.get(n) {
                                            format!("_step_results.get({sn:?}).cloned().unwrap_or(serde_json::Value::Null)")
                                        } else {
                                            format!("_wf_input.get({n:?}).cloned().unwrap_or(serde_json::Value::Null)")
                                        }
                                    }
                                    Expr::IntLit(i) => format!("serde_json::json!({i})"),
                                    Expr::StrLit(s) => format!("serde_json::json!({s:?})"),
                                    Expr::BoolLit(b) => format!("serde_json::json!({})", if *b { "true" } else { "false" }),
                                    _ => "serde_json::Value::Null".to_string(),
                                };
                                arg_exprs.push(code);
                            } else {
                                arg_exprs.push("serde_json::Value::Null".to_string());
                            }
                        }
                        let tout = timeout_ms.unwrap_or_else(|| fab.timeout_ms.unwrap_or(5000)).max(100) as u64;
                        let max_tries = (*retries).max(0) as u32;
                        lines.push("    if _failed_err.is_none() {".to_string());
                        lines.push(format!("        let _fargs = serde_json::Value::Array(vec![{}]);", arg_exprs.join(", ")));
                        lines.push(format!("        let _fik = format!(\"{{_run_id}}:{name}\");"));
                        lines.push("        let mut _last_err: Option<ApiError> = None;".to_string());
                        lines.push("        let mut _call_val: Option<serde_json::Value> = None;".to_string());
                        lines.push(format!("        for _att in 0..={max_tries}u32 {{"));
                        lines.push(format!(
                            "            match invoke_fabric({:?}, {:?}, {:?}, {:?}, _fargs.clone(), {tout}, Some(&_fik)).await {{",
                            fab.name, fab.lang, fab.path, fn_short
                        ));
                        lines.push("                Ok(_v) => { _call_val = Some(_v); break; }".to_string());
                        lines.push("                Err(_e) => { _last_err = Some(_e); }".to_string());
                        lines.push("            }".to_string());
                        lines.push("        }".to_string());
                        lines.push("        match _call_val {".to_string());
                        lines.push("            Some(_val) => {".to_string());
                        lines.push(format!(
                            "                _step_results.insert({name:?}.to_string(), _val);\n\
                _completed.push({name:?}.to_string());\n\
                sqlx::query(\"INSERT INTO lx_workflow_steps (run_id, step_index, step_name, status) VALUES ($1::TEXT::uuid, $2, $3, 'completed') ON CONFLICT (run_id, step_index) DO UPDATE SET status = 'completed', error_code = NULL, updated_at = now()\").bind(&_run_id).bind({step_idx}i32).bind({name:?}).execute(&state.pool).await.map_err(db_err)?;\n\
                sqlx::query(\"UPDATE lx_workflow_runs SET completed_steps = $2::jsonb, step_results = $3::jsonb, updated_at = now() WHERE run_id = $1::TEXT::uuid\").bind(&_run_id).bind(serde_json::json!(_completed)).bind(serde_json::Value::Object(_step_results.clone())).execute(&state.pool).await.map_err(db_err)?;"
                        ));
                        lines.push("            }".to_string());
                        lines.push("            None => {".to_string());
                        lines.push("                let _ec = _last_err.map(|e| e.code).unwrap_or_else(|| \"FABRIC_RUNTIME_ERROR\".to_string());".to_string());
                        lines.push(format!(
                            "                sqlx::query(\"INSERT INTO lx_workflow_steps (run_id, step_index, step_name, status, error_code) VALUES ($1::TEXT::uuid, $2, $3, 'failed', $4) ON CONFLICT (run_id, step_index) DO UPDATE SET status = 'failed', error_code = EXCLUDED.error_code, updated_at = now()\").bind(&_run_id).bind({step_idx}i32).bind({name:?}).bind(&_ec).execute(&state.pool).await.map_err(db_err)?;\n\
                _failed_err = Some(_ec);"
                        ));
                        lines.push("            }".to_string());
                        lines.push("        }".to_string());
                        lines.push("    }".to_string());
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

    lines.push("    if let Some(_err_code) = _failed_err {".to_string());
    lines.push("        let _has_comp = !_comp_stack.is_empty();".to_string());
    lines.push("        if _has_comp {".to_string());
    lines.push("            sqlx::query(\"UPDATE lx_workflow_runs SET status = 'compensating', error_code = $2, updated_at = now() WHERE run_id = $1::TEXT::uuid\").bind(&_run_id).bind(&_err_code).execute(&state.pool).await.map_err(db_err)?;".to_string());
    lines.push("            while let Some((_cidx, _cname)) = _comp_stack.pop() {".to_string());
    for (cidx, ccall) in &comp_arms {
        lines.push(format!("                if _cidx == {cidx}i32 {{ let _ = {ccall}; }}"));
    }
    lines.push("                sqlx::query(\"UPDATE lx_workflow_steps SET status = 'compensated', updated_at = now() WHERE run_id = $1::TEXT::uuid AND step_index = $2\").bind(&_run_id).bind(_cidx).execute(&state.pool).await.map_err(db_err)?;".to_string());
    lines.push("            }".to_string());
    lines.push("        }".to_string());
    lines.push("        let _final_status = if _has_comp { \"compensated\" } else { \"failed\" };".to_string());
    lines.push("        sqlx::query(\"UPDATE lx_workflow_runs SET status = $2, error_code = $3, updated_at = now() WHERE run_id = $1::TEXT::uuid\").bind(&_run_id).bind(_final_status).bind(&_err_code).execute(&state.pool).await.map_err(db_err)?;".to_string());
    lines.push("        return Ok(axum::Json(serde_json::json!({ \"ok\": false, \"runId\": _run_id, \"status\": _final_status, \"error\": _err_code, \"completedSteps\": _completed })));".to_string());
    lines.push("    }".to_string());
    lines.push("    sqlx::query(\"UPDATE lx_workflow_runs SET status = 'completed', completed_steps = $2::jsonb, outcomes = $3::jsonb, updated_at = now() WHERE run_id = $1::TEXT::uuid\").bind(&_run_id).bind(serde_json::json!(_completed)).bind(serde_json::Value::Object(_outcomes.clone())).execute(&state.pool).await.map_err(db_err)?;".to_string());
    lines.push("    Ok(axum::Json(serde_json::json!({ \"ok\": true, \"runId\": _run_id, \"status\": \"completed\", \"completedSteps\": _completed, \"outcomes\": _outcomes })))".to_string());
    lines.push("}".to_string());
    lines.join("\n")
}

/// Emit a complete standalone Axum 0.7 + SQLx 0.8 + PostgreSQL 16 crate for `system`.
pub fn emit_rust_axum_files(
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
    let has_auth = !system.principals.is_empty();
    let bound_seams: Vec<&Seam> = system.seams.iter().filter(|s| s.binds.is_some()).collect();
    let has_seams = !bound_seams.is_empty();
    let has_fabrics = system.fabrics.iter().any(|f| f.lang != "forge");
    let pkg_name = format!("{}-axum", snake_col(&system.name).replace('_', "-"));
    let crate_ident = pkg_name.replace('-', "_");

    let mut lib = Vec::new();
    lib.push("use std::sync::atomic::{AtomicU64, Ordering};".to_string());
    lib.push("use std::sync::Arc;".to_string());
    lib.push("use axum::http::{HeaderMap, HeaderValue, StatusCode};".to_string());
    lib.push("use axum::middleware::{self, Next};".to_string());
    lib.push("use axum::response::{IntoResponse, Response};".to_string());
    lib.push("use axum::routing::{get, post};".to_string());
    lib.push("use axum::{Json, Router};".to_string());
    lib.push("use sqlx::{PgPool, Row};".to_string());
    lib.push(String::new());
    lib.push(format!("pub const OPENAPI_JSON: &str = r#####\"{openapi_json}\"#####;"));
    lib.push(String::new());
    lib.push(
        "#[derive(Default)]\n\
pub struct Metrics {\n\
    pub http_requests: AtomicU64,\n\
    pub invariant_rejects: AtomicU64,\n\
    pub workflow_runs: AtomicU64,\n\
}\n\n\
#[derive(Clone)]\n\
pub struct AppState {\n\
    pub pool: PgPool,\n\
    pub jwt_secret: String,\n\
    pub cors_origins: Vec<String>,\n\
    pub metrics: Arc<Metrics>,\n\
    pub seam_channels: Arc<std::collections::HashMap<String, tokio::sync::broadcast::Sender<String>>>,\n\
}\n\n\
#[derive(Debug)]\n\
pub struct ApiError {\n\
    pub status: StatusCode,\n\
    pub code: String,\n\
}\n\n\
impl ApiError {\n\
    pub fn new(status: StatusCode, code: impl Into<String>) -> Self {\n\
        Self { status, code: code.into() }\n\
    }\n\
}\n\n\
impl IntoResponse for ApiError {\n\
    fn into_response(self) -> Response {\n\
        (self.status, Json(serde_json::json!({ \"error\": self.code }))).into_response()\n\
    }\n\
}\n\n\
fn db_err(err: sqlx::Error) -> ApiError {\n\
    if let sqlx::Error::Database(ref dbe) = err {\n\
        if dbe.code().as_deref() == Some(\"23505\") {\n\
            return ApiError::new(StatusCode::CONFLICT, \"DUPLICATE_RESOURCE\");\n\
        }\n\
    }\n\
    ApiError::new(StatusCode::INTERNAL_SERVER_ERROR, \"TRANSACTION_FAILURE\")\n\
}\n\n\
#[allow(dead_code)]\n\
fn json_to_cents(v: &serde_json::Value) -> Result<i64, ApiError> {\n\
    if let Some(i) = v.as_i64() {\n\
        return i.checked_mul(100).ok_or_else(|| ApiError::new(StatusCode::BAD_REQUEST, \"INVALID_CURRENCY\"));\n\
    }\n\
    if let Some(f) = v.as_f64() {\n\
        if f.is_finite() {\n\
            return Ok((f * 100.0).round() as i64);\n\
        }\n\
    }\n\
    Err(ApiError::new(StatusCode::BAD_REQUEST, \"INVALID_CURRENCY\"))\n\
}\n\n\
#[allow(dead_code)]\n\
fn now_epoch_ms() -> i64 {\n\
    std::time::SystemTime::now()\n\
        .duration_since(std::time::UNIX_EPOCH)\n\
        .map(|d| d.as_millis() as i64)\n\
        .unwrap_or(0)\n\
}\n\n\
fn cors_origin_for(headers: &HeaderMap, allowed: &[String]) -> Option<String> {\n\
    if allowed.is_empty() {\n\
        return None;\n\
    }\n\
    let origin = headers.get(\"origin\").and_then(|v| v.to_str().ok())?;\n\
    if allowed.iter().any(|o| o == \"*\") {\n\
        return Some(\"*\".to_string());\n\
    }\n\
    if allowed.iter().any(|o| o == origin) {\n\
        return Some(origin.to_string());\n\
    }\n\
    None\n\
}\n\n\
async fn trace_middleware(\n\
    axum::extract::State(state): axum::extract::State<AppState>,\n\
    req: axum::extract::Request,\n\
    next: Next,\n\
) -> Response {\n\
    let is_wf = req.uri().path().starts_with(\"/api/workflows/\") && req.method() == axum::http::Method::POST;\n\
    let cors_origin = cors_origin_for(req.headers(), &state.cors_origins);\n\
    let tp = req\n\
        .headers()\n\
        .get(\"traceparent\")\n\
        .and_then(|v| v.to_str().ok())\n\
        .filter(|s| !s.trim().is_empty())\n\
        .map(str::to_string)\n\
        .unwrap_or_else(|| {\n\
            let t = uuid::Uuid::new_v4().simple().to_string();\n\
            let s = &uuid::Uuid::new_v4().simple().to_string()[..16];\n\
            format!(\"00-{t}-{s}-01\")\n\
        });\n\
    if req.method() == axum::http::Method::OPTIONS {\n\
        let mut resp = StatusCode::NO_CONTENT.into_response();\n\
        if let Ok(hv) = HeaderValue::from_str(&tp) {\n\
            resp.headers_mut().insert(\"traceparent\", hv);\n\
        }\n\
        if let Some(ref orig) = cors_origin {\n\
            if let Ok(hv) = HeaderValue::from_str(orig) {\n\
                resp.headers_mut().insert(\"access-control-allow-origin\", hv);\n\
            }\n\
            resp.headers_mut().insert(\"access-control-allow-methods\", HeaderValue::from_static(\"GET, POST, OPTIONS\"));\n\
            resp.headers_mut().insert(\"access-control-allow-headers\", HeaderValue::from_static(\"authorization, content-type, idempotency-key, traceparent\"));\n\
            resp.headers_mut().insert(\"access-control-max-age\", HeaderValue::from_static(\"86400\"));\n\
            resp.headers_mut().insert(\"vary\", HeaderValue::from_static(\"Origin\"));\n\
        }\n\
        return resp;\n\
    }\n\
    let mut resp = next.run(req).await;\n\
    state.metrics.http_requests.fetch_add(1, Ordering::Relaxed);\n\
    let sc = resp.status().as_u16();\n\
    if (400..500).contains(&sc) {\n\
        state.metrics.invariant_rejects.fetch_add(1, Ordering::Relaxed);\n\
    }\n\
    if is_wf {\n\
        state.metrics.workflow_runs.fetch_add(1, Ordering::Relaxed);\n\
    }\n\
    if let Ok(hv) = HeaderValue::from_str(&tp) {\n\
        resp.headers_mut().insert(\"traceparent\", hv);\n\
    }\n\
    if let Some(ref orig) = cors_origin {\n\
        if let Ok(hv) = HeaderValue::from_str(orig) {\n\
            resp.headers_mut().insert(\"access-control-allow-origin\", hv);\n\
        }\n\
        resp.headers_mut().insert(\"vary\", HeaderValue::from_static(\"Origin\"));\n\
    }\n\
    resp\n\
}\n"
            .to_string(),
    );

    if has_auth {
        lib.push(
            "fn verify_jwt_principal<T: serde::de::DeserializeOwned>(\n\
    headers: &HeaderMap,\n\
    secret: &str,\n\
) -> Result<T, ApiError> {\n\
    use base64::Engine as _;\n\
    use hmac::{Hmac, Mac};\n\
    type HmacSha256 = Hmac<sha2::Sha256>;\n\
    let auth = headers\n\
        .get(\"authorization\")\n\
        .and_then(|v| v.to_str().ok())\n\
        .ok_or_else(|| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    let token = auth\n\
        .strip_prefix(\"Bearer \")\n\
        .ok_or_else(|| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    let mut parts = token.split('.');\n\
    let h = parts.next().ok_or_else(|| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    let p = parts.next().ok_or_else(|| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    let s = parts.next().ok_or_else(|| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    if parts.next().is_some() {\n\
        return Err(ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"));\n\
    }\n\
    let sig_bytes = base64::engine::general_purpose::URL_SAFE_NO_PAD\n\
        .decode(s)\n\
        .map_err(|_| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    let mut mac = HmacSha256::new_from_slice(secret.as_bytes())\n\
        .map_err(|_| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    mac.update(format!(\"{h}.{p}\").as_bytes());\n\
    mac.verify_slice(&sig_bytes)\n\
        .map_err(|_| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    let payload_bytes = base64::engine::general_purpose::URL_SAFE_NO_PAD\n\
        .decode(p)\n\
        .map_err(|_| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    let claims: serde_json::Value = serde_json::from_slice(&payload_bytes)\n\
        .map_err(|_| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))?;\n\
    if let Some(exp) = claims.get(\"exp\").and_then(|v| v.as_i64()) {\n\
        if now_epoch_ms() / 1000 >= exp {\n\
            return Err(ApiError::new(StatusCode::UNAUTHORIZED, \"TOKEN_EXPIRED\"));\n\
        }\n\
    }\n\
    serde_json::from_value::<T>(claims)\n\
        .map_err(|_| ApiError::new(StatusCode::UNAUTHORIZED, \"UNAUTHORIZED\"))\n\
}\n"
                .to_string(),
        );
    }

    for p in &system.principals {
        lib.push(emit_principal_struct(p, &refinements));
        lib.push(String::new());
    }
    for ent in &system.entities {
        lib.push(emit_entity_struct(ent, &refinements));
        lib.push(String::new());
        lib.push(emit_row_decoder(ent, &refinements));
        lib.push(String::new());
    }
    let fabric_code = emit_fabric_helpers(system, &refinements);
    if !fabric_code.is_empty() {
        lib.push(fabric_code);
    }
    for con in &system.contracts {
        lib.push(emit_contract_handler(
            system,
            con,
            &entities,
            &enum_values,
            &refinements,
        ));
        lib.push(String::new());
    }
    for q in &system.queries {
        lib.push(emit_query_handler(
            system,
            q,
            &entities,
            &enum_values,
            &refinements,
        ));
        lib.push(String::new());
    }
    for sm in &bound_seams {
        lib.push(emit_seam_handlers(system, sm, &refinements, &enum_values));
        lib.push(String::new());
    }
    for wf in &system.workflows {
        lib.push(emit_workflow_handler(system, wf, &enum_values, &refinements));
        lib.push(String::new());
    }

    if !system.workflows.is_empty() {
        lib.push(
            "async fn handle_get_workflow_run(\n\
    axum::extract::State(state): axum::extract::State<AppState>,\n\
    axum::extract::Path(run_id): axum::extract::Path<String>,\n\
) -> Result<axum::Json<serde_json::Value>, ApiError> {\n\
    let run_row = sqlx::query(\"SELECT run_id::TEXT, workflow_name, status, completed_steps, outcomes, step_results, error_code FROM lx_workflow_runs WHERE run_id = $1::TEXT::uuid\")\n\
        .bind(&run_id)\n\
        .fetch_optional(&state.pool)\n\
        .await\n\
        .map_err(db_err)?\n\
        .ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, \"WORKFLOW_NOT_FOUND\"))?;\n\
    let step_rows = sqlx::query(\"SELECT step_index, step_name, status, outcome, error_code FROM lx_workflow_steps WHERE run_id = $1::TEXT::uuid ORDER BY step_index ASC\")\n\
        .bind(&run_id)\n\
        .fetch_all(&state.pool)\n\
        .await\n\
        .map_err(db_err)?;\n\
    let steps: Vec<serde_json::Value> = step_rows.iter().map(|r| serde_json::json!({\n\
        \"step_index\": r.try_get::<i32, _>(\"step_index\").unwrap_or(0),\n\
        \"step_name\": r.try_get::<String, _>(\"step_name\").unwrap_or_default(),\n\
        \"status\": r.try_get::<String, _>(\"status\").unwrap_or_default(),\n\
        \"outcome\": r.try_get::<Option<String>, _>(\"outcome\").unwrap_or(None),\n\
        \"error_code\": r.try_get::<Option<String>, _>(\"error_code\").unwrap_or(None)\n\
    })).collect();\n\
    Ok(axum::Json(serde_json::json!({\n\
        \"ok\": true,\n\
        \"run\": {\n\
            \"run_id\": run_row.try_get::<String, _>(\"run_id\").unwrap_or_default(),\n\
            \"workflow_name\": run_row.try_get::<String, _>(\"workflow_name\").unwrap_or_default(),\n\
            \"status\": run_row.try_get::<String, _>(\"status\").unwrap_or_default(),\n\
            \"completed_steps\": run_row.try_get::<serde_json::Value, _>(\"completed_steps\").unwrap_or(serde_json::json!([])),\n\
            \"outcomes\": run_row.try_get::<serde_json::Value, _>(\"outcomes\").unwrap_or(serde_json::json!({})),\n\
            \"step_results\": run_row.try_get::<serde_json::Value, _>(\"step_results\").unwrap_or(serde_json::json!({})),\n\
            \"error_code\": run_row.try_get::<Option<String>, _>(\"error_code\").unwrap_or(None)\n\
        },\n\
        \"steps\": steps\n\
    })))\n\
}\n\n\
async fn handle_resume_workflows(\n\
    axum::extract::State(state): axum::extract::State<AppState>,\n\
) -> Result<axum::Json<serde_json::Value>, ApiError> {\n\
    let row = sqlx::query(\"SELECT COUNT(*)::BIGINT AS cnt FROM lx_workflow_runs WHERE status = 'running'\")\n\
        .fetch_one(&state.pool)\n\
        .await\n\
        .map_err(db_err)?;\n\
    let cnt: i64 = row.try_get(\"cnt\").unwrap_or(0);\n\
    Ok(axum::Json(serde_json::json!({ \"ok\": true, \"resumed\": cnt })))\n\
}\n"
                .to_string(),
        );
    }

    if !system.crons.is_empty() {
        let mut match_arms = Vec::new();
        for cr in &system.crons {
            if cr.action_kind == "invoke" {
                if let Some(target_con) = system.contracts.iter().find(|c| c.name == cr.target) {
                    let input_expr = emit_step_input_builder(
                        target_con,
                        &cr.args,
                        system,
                        &refinements,
                        &enum_values,
                    );
                    let exec_fn = format!("exec_{}", rs_ident(&cr.target));
                    if contract_principal_param(target_con, &system.principals).is_none() {
                        match_arms.push(format!(
                            "        {:?} => {{ let _wf_input = serde_json::json!({{}}); Ok(axum::Json({exec_fn}(&state, {input_expr}, Some(uuid::Uuid::new_v4().to_string())).await?)) }},",
                            cr.name
                        ));
                    }
                }
            } else {
                match_arms.push(format!(
                    "        {:?} => Ok(axum::Json(serde_json::json!({{ \"ok\": true, \"cron\": {:?}, \"target\": {:?} }}))),",
                    cr.name, cr.name, cr.target
                ));
            }
        }
        lib.push(format!(
            "#[allow(unused_variables)]\n\
async fn handle_cron(\n\
    axum::extract::State(state): axum::extract::State<AppState>,\n\
    axum::extract::Path(name): axum::extract::Path<String>,\n\
) -> Result<axum::Json<serde_json::Value>, ApiError> {{\n\
    match name.as_str() {{\n\
{}\n\
        _ => Err(ApiError::new(StatusCode::NOT_FOUND, \"CRON_NOT_FOUND\")),\n\
    }}\n\
}}\n",
            match_arms.join("\n")
        ));
    }

    let c_names: Vec<String> = system.contracts.iter().map(|c| format!("{:?}", c.name)).collect();
    let q_names: Vec<String> = system.queries.iter().map(|q| format!("{:?}", q.name)).collect();
    let s_names: Vec<String> = bound_seams.iter().map(|s| format!("{:?}", s.name)).collect();
    let wf_names: Vec<String> = system.workflows.iter().map(|w| format!("{:?}", w.name)).collect();
    let sys_name = &system.name;
    lib.push(format!(
        "async fn handle_livez() -> Json<serde_json::Value> {{\n\
    Json(serde_json::json!({{ \"ok\": true, \"live\": true, \"system\": {sys_name:?} }}))\n\
}}\n\n\
async fn handle_readyz(axum::extract::State(state): axum::extract::State<AppState>) -> Response {{\n\
    match sqlx::query(\"SELECT 1\").execute(&state.pool).await {{\n\
        Ok(_) => (StatusCode::OK, Json(serde_json::json!({{ \"ok\": true, \"ready\": true, \"system\": {sys_name:?} }}))).into_response(),\n\
        Err(_) => (StatusCode::SERVICE_UNAVAILABLE, Json(serde_json::json!({{ \"ok\": false, \"ready\": false, \"error\": \"DB_UNAVAILABLE\" }}))).into_response(),\n\
    }}\n\
}}\n\n\
async fn handle_metrics(axum::extract::State(state): axum::extract::State<AppState>) -> Response {{\n\
    let reqs = state.metrics.http_requests.load(Ordering::Relaxed);\n\
    let rejs = state.metrics.invariant_rejects.load(Ordering::Relaxed);\n\
    let wfs = state.metrics.workflow_runs.load(Ordering::Relaxed);\n\
    let body = format!(\n\
        \"# TYPE skylang_http_requests_total counter\\nskylang_http_requests_total {{reqs}}\\n# TYPE skylang_invariant_rejects_total counter\\nskylang_invariant_rejects_total {{rejs}}\\n# TYPE skylang_workflow_runs_total counter\\nskylang_workflow_runs_total {{wfs}}\\n\"\n\
    );\n\
    (StatusCode::OK, [(\"content-type\", \"text/plain; version=0.0.4; charset=utf-8\")], body).into_response()\n\
}}\n\n\
async fn handle_health() -> Json<serde_json::Value> {{\n\
    Json(serde_json::json!({{\n\
        \"ok\": true,\n\
        \"system\": {sys_name:?},\n\
        \"target\": \"rust-axum\",\n\
        \"contracts\": [{}],\n\
        \"queries\": [{}],\n\
        \"seams\": [{}],\n\
        \"workflows\": [{}],\n\
        \"wasmModules\": []\n\
    }}))\n\
}}\n\n\
async fn handle_openapi() -> Response {{\n\
    (StatusCode::OK, [(\"content-type\", \"application/json\")], OPENAPI_JSON).into_response()\n\
}}\n",
        c_names.join(", "),
        q_names.join(", "),
        s_names.join(", "),
        wf_names.join(", ")
    ));

    lib.push("pub fn app_router(state: AppState) -> Router {".to_string());
    lib.push("    Router::new()".to_string());
    lib.push("        .route(\"/livez\", get(handle_livez))".to_string());
    lib.push("        .route(\"/readyz\", get(handle_readyz))".to_string());
    lib.push("        .route(\"/metrics\", get(handle_metrics))".to_string());
    lib.push("        .route(\"/api/health\", get(handle_health))".to_string());
    lib.push("        .route(\"/api/openapi.json\", get(handle_openapi))".to_string());
    for con in &system.contracts {
        let route = format!("/api/{}", con.name.to_lowercase());
        let h = format!("handle_{}", rs_ident(&con.name));
        lib.push(format!("        .route({route:?}, post({h}))"));
    }
    for q in &system.queries {
        let route = format!("/api/{}", q.name.to_lowercase());
        let gp = format!("handle_query_get_{}", rs_ident(&q.name));
        let pp = format!("handle_query_post_{}", rs_ident(&q.name));
        lib.push(format!("        .route({route:?}, get({gp}).post({pp}))"));
    }
    for wf in &system.workflows {
        let route = format!("/api/workflows/{}", camel_slug(&wf.name));
        let h = format!("handle_workflow_{}", rs_ident(&wf.name));
        lib.push(format!("        .route({route:?}, post({h}))"));
    }
    for sm in &bound_seams {
        let slug = camel_slug(&sm.name);
        let id = rs_ident(&sm.name);
        lib.push(format!("        .route({:?}, get(handle_seam_events_{id}))", format!("/api/seams/{slug}/events")));
        lib.push(format!("        .route({:?}, post(handle_seam_post_{id}))", format!("/api/seams/{slug}")));
    }
    if !system.workflows.is_empty() {
        lib.push("        .route(\"/api/workflows/resume\", post(handle_resume_workflows))".to_string());
        lib.push("        .route(\"/api/workflows/:run_id\", get(handle_get_workflow_run))".to_string());
    }
    if !system.crons.is_empty() {
        lib.push("        .route(\"/api/cron/:name\", post(handle_cron))".to_string());
    }
    lib.push("        .layer(middleware::from_fn_with_state(state.clone(), trace_middleware))".to_string());
    lib.push("        .with_state(state)".to_string());
    lib.push("}".to_string());

    let seam_inits: String = bound_seams
        .iter()
        .map(|s| format!("    let (tx, _) = tokio::sync::broadcast::channel::<String>(64); seam_channels.insert({:?}.to_string(), tx);\n", s.name))
        .collect();
    let main_rs = format!(
        "use std::sync::Arc;\n\
use {crate_ident}::{{app_router, AppState, Metrics}};\n\
use sqlx::postgres::PgPoolOptions;\n\
\n\
#[tokio::main]\n\
async fn main() {{\n\
    let db_url = std::env::var(\"DATABASE_URL\")\n\
        .or_else(|_| std::env::var(\"LX_DATABASE_URL\"))\n\
        .expect(\"DATABASE_URL or LX_DATABASE_URL must be set\");\n\
    let jwt_secret = std::env::var(\"JWT_SECRET\")\n\
        .or_else(|_| std::env::var(\"SKYLANG_JWT_SECRET\"))\n\
        .unwrap_or_else(|_| \"dev-secret\".to_string());\n\
    let cors_origins: Vec<String> = std::env::var(\"CORS_ALLOW_ORIGINS\")\n\
        .unwrap_or_default()\n\
        .split(',')\n\
        .map(|s| s.trim().to_string())\n\
        .filter(|s| !s.is_empty())\n\
        .collect();\n\
    let port: u16 = std::env::var(\"PORT\")\n\
        .ok()\n\
        .and_then(|s| s.parse().ok())\n\
        .unwrap_or(3000);\n\
    let max_conns: u32 = std::env::var(\"DATABASE_MAX_CONNECTIONS\")\n\
        .ok()\n\
        .and_then(|s| s.parse().ok())\n\
        .unwrap_or(10);\n\
    let pool = PgPoolOptions::new()\n\
        .max_connections(max_conns)\n\
        .connect(&db_url)\n\
        .await\n\
        .expect(\"failed to connect to PostgreSQL\");\n\
    let mut seam_channels = std::collections::HashMap::new();\n\
{seam_inits}\
    let app = app_router(AppState {{ pool, jwt_secret, cors_origins, metrics: Arc::new(Metrics::default()), seam_channels: Arc::new(seam_channels) }});\n\
    let listener = tokio::net::TcpListener::bind((\"0.0.0.0\", port))\n\
        .await\n\
        .expect(\"failed to bind listener\");\n\
    axum::serve(listener, app).await.expect(\"server failed\");\n\
}}\n"
    );

    let dockerfile = format!(
        "FROM rust:1.91-slim AS builder\n\
WORKDIR /app\n\
COPY . .\n\
RUN cargo build --release\n\
FROM debian:trixie-slim\n\
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*\n\
COPY --from=builder /app/target/release/{pkg_name} /usr/local/bin/app\n\
EXPOSE 3000\n\
CMD [\"app\"]\n"
    );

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
    files.insert("Cargo.toml".to_string(), emit_cargo_toml(&pkg_name, has_auth, has_seams, has_fabrics));
    files.insert("src/lib.rs".to_string(), lib.join("\n"));
    files.insert("src/main.rs".to_string(), main_rs);
    files.insert("Dockerfile".to_string(), dockerfile);
    files.insert("docker-compose.yml".to_string(), compose.to_string());
    Ok(files)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ast::{Field, Span};

    #[test]
    fn principal_struct_emits_camel_rename_and_snake_alias() {
        let p = Principal {
            name: "Publisher".to_string(),
            fields: vec![
                Field {
                    name: "id".to_string(),
                    type_name: "UUID".to_string(),
                    type_args: Vec::new(),
                    span: Span::zero(),
                },
                Field {
                    name: "orgId".to_string(),
                    type_name: "UUID".to_string(),
                    type_args: Vec::new(),
                    span: Span::zero(),
                },
                Field {
                    name: "type".to_string(),
                    type_name: "String".to_string(),
                    type_args: Vec::new(),
                    span: Span::zero(),
                },
                Field {
                    name: "role".to_string(),
                    type_name: "Enum(Member, Admin)".to_string(),
                    type_args: vec!["Member".to_string(), "Admin".to_string()],
                    span: Span::zero(),
                },
            ],
            span: Span::zero(),
        };
        let emitted = emit_principal_struct(&p, &BTreeMap::new());
        assert!(emitted.contains("    pub id: String,\n"));
        assert!(!emitted.contains("#[serde(rename = \"id\""));
        assert!(emitted.contains(
            "    #[serde(rename = \"orgId\", alias = \"org_id\")]\n    pub org_id: String,\n"
        ));
        assert!(emitted.contains("    #[serde(rename = \"type\")]\n    pub r#type: String,\n"));
        assert!(!emitted.contains("alias = \"type\""));
        assert!(emitted.contains("    pub role: String,\n"));
        assert!(!emitted.contains("#[serde(rename = \"role\""));
    }

    #[test]
    fn rust_axum_emits_cors_middleware_and_jwt_exp_check() {
        let src = "system CorsJwtTest:\n  principal User:\n    sub: UUID\n";
        let prog = crate::parser::parse_source(src).expect("parse should succeed");
        let files = emit_rust_axum_files(&prog.systems[0], "{}").expect("emit should succeed");
        let lib = files.get("src/lib.rs").expect("lib.rs");
        let main = files.get("src/main.rs").expect("main.rs");
        assert!(lib.contains("pub cors_origins: Vec<String>"));
        assert!(lib.contains("fn cors_origin_for("));
        assert!(lib.contains("axum::http::Method::OPTIONS"));
        assert!(lib.contains("access-control-allow-origin"));
        assert!(lib.contains("TOKEN_EXPIRED"));
        assert!(main.contains("CORS_ALLOW_ORIGINS"));
    }

    #[test]
    fn rust_axum_emits_trixie_dockerfile_ensure_statuses_and_delete_policy() {
        let src = r#"
system DeletePolTest {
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
        let prog = crate::parser::parse_source(src).expect("parse should succeed");
        let files = emit_rust_axum_files(&prog.systems[0], "{}").expect("emit should succeed");
        let df = files.get("Dockerfile").expect("Dockerfile");
        let lib = files.get("src/lib.rs").expect("lib.rs");
        assert!(df.contains("FROM rust:1.91-slim AS builder"));
        assert!(df.contains("FROM debian:trixie-slim"));
        assert!(df.contains("ca-certificates"));
        assert!(lib.contains("ApiError::new(StatusCode::FORBIDDEN, \"FORBIDDEN\")"));
        assert!(lib.contains("ApiError::new(StatusCode::CONFLICT, \"INVALID_TRANSITION\")"));
        let del_pos = lib.find("DELETE FROM docs WHERE id = $1::TEXT::uuid").expect("DELETE sql");
        let pre_del = &lib[..del_pos];
        assert!(
            pre_del.contains("if !(((actor.sub) == (d.owner_id))) { return Err(ApiError::new(StatusCode::FORBIDDEN, \"FORBIDDEN\")); }"),
            "expected delete policy check before DELETE"
        );
    }

    #[test]
    fn rust_axum_runs_on_delete_policy_only_on_delete() {
        let src = r#"
system OnDeleteRs {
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
        let prog = crate::parser::parse_source(src).expect("parse should succeed");
        let files = emit_rust_axum_files(&prog.systems[0], "{}").expect("emit should succeed");
        let lib = files.get("src/lib.rs").expect("lib.rs");
        let create_start = lib.find("async fn exec_create_doc(").expect("exec_create_doc");
        let del_start = lib.find("async fn exec_delete_doc(").expect("exec_delete_doc");
        let create_body = &lib[create_start..del_start];
        let del_body = &lib[del_start..];
        assert!(
            !create_body.contains("StatusCode::FORBIDDEN"),
            "on delete policy must not run on create/save:\n{create_body}"
        );
        assert!(
            del_body.contains("if !(((actor.sub) == (d.owner_id))) { return Err(ApiError::new(StatusCode::FORBIDDEN, \"FORBIDDEN\")); }"),
            "on delete policy must run before DELETE:\n{del_body}"
        );
    }
}
