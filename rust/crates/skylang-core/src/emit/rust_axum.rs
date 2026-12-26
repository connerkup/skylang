//! Zero-dependency, Wasm-safe Rust (Axum 0.7 + SQLx 0.8 + PostgreSQL 16) emitter (`--target rust`).
//!
//! Pure string generation with zero filesystem or process dependencies.
//! Emits a self-contained, zero-OpenSSL Axum crate preserving SkyLang's
//! PostgreSQL 16 row locking, deadlock-free ordering, idempotency, fixed-point
//! currency arithmetic, and HS256 JWT principal verification.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{Contract, Entity, Expr, Field, Principal, QueryDecl, Refinement, Stmt, System};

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
    if unwrap_list(type_name).is_some() || unwrap_map(type_name).is_some() {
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

fn is_uuid_type(type_name: &str, refinements: &BTreeMap<String, Refinement>) -> bool {
    let t = unwrap_optional(type_name).unwrap_or(type_name);
    unwrap_ref(t).is_some() || resolve_base(t, refinements) == "UUID"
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
        "Bool" => col,
        "String" | "Text" | "Email" | "Enum" => col,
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

fn emit_expr(
    expr: &Expr,
    bindings: &BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    match expr {
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::IntLit(i) => i.to_string(),
        Expr::DecimalLit(d) => decimal_to_cents(d).to_string(),
        Expr::StrLit(s) => format!("{:?}.to_string()", s),
        Expr::NullLit => "None".to_string(),
        Expr::Name(n) => {
            if enum_values.contains(n) {
                format!("{:?}.to_string()", n)
            } else {
                rs_ident(n)
            }
        }
        Expr::Field(obj, field) => {
            let f = rs_ident(field);
            if let Expr::Name(on) = obj.as_ref() {
                if bindings.contains_key(on) {
                    return format!("{}.{f}", rs_ident(on));
                }
            }
            if field == "isNone" {
                return format!("{}.is_none()", emit_expr(obj, bindings, enum_values, refinements));
            }
            if field == "isSome" {
                return format!("{}.is_some()", emit_expr(obj, bindings, enum_values, refinements));
            }
            format!("{}.{f}", emit_expr(obj, bindings, enum_values, refinements))
        }
        Expr::Unary(op, inner) => {
            let s = emit_expr(inner, bindings, enum_values, refinements);
            match op.as_str() {
                "!" | "not" => format!("(!({s}))"),
                "-" => format!("(-({s}))"),
                _ => s,
            }
        }
        Expr::Binary(l, op, r) => {
            let ls = emit_expr(l, bindings, enum_values, refinements);
            let rs = emit_expr(r, bindings, enum_values, refinements);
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
            let c = emit_expr(condition, bindings, enum_values, refinements);
            let t = emit_expr(then_expr, bindings, enum_values, refinements);
            let e = emit_expr(else_expr, bindings, enum_values, refinements);
            format!("(if {c} {{ {t} }} else {{ {e} }})")
        }
        Expr::Call(func, args) => match (func.as_str(), args.as_slice()) {
            ("UUID.generate", []) => "uuid::Uuid::new_v4().to_string()".to_string(),
            ("Timestamp.now", []) => "now_epoch_ms()".to_string(),
            ("some", [a]) => format!("Some({})", emit_expr(a, bindings, enum_values, refinements)),
            ("abs", [a]) => format!("({}).abs()", emit_expr(a, bindings, enum_values, refinements)),
            ("min", [a, b]) => format!(
                "std::cmp::min({}, {})",
                emit_expr(a, bindings, enum_values, refinements),
                emit_expr(b, bindings, enum_values, refinements)
            ),
            ("max", [a, b]) => format!(
                "std::cmp::max({}, {})",
                emit_expr(a, bindings, enum_values, refinements),
                emit_expr(b, bindings, enum_values, refinements)
            ),
            _ => {
                let _ = refinements;
                "serde_json::Value::Null".to_string()
            }
        },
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

fn emit_cargo_toml(pkg_name: &str, has_auth: bool) -> String {
    let mut deps = String::from(
        "axum = \"0.7\"\n\
tokio = { version = \"1\", features = [\"macros\", \"rt-multi-thread\", \"net\", \"signal\"] }\n\
sqlx = { version = \"0.8\", default-features = false, features = [\"runtime-tokio\", \"postgres\", \"json\"] }\n\
serde = { version = \"1\", features = [\"derive\"] }\n\
serde_json = \"1\"\n\
uuid = { version = \"1\", features = [\"v4\"] }\n",
    );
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
        lines.push(format!(
            "    pub {}: {},",
            rs_ident(&f.name),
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

fn emit_contract_stmts(
    stmts: &[Stmt],
    entities: &BTreeMap<&str, &Entity>,
    bindings: &mut BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    indent: &str,
    out: &mut Vec<String>,
) {
    // Detect two consecutive lookups of the same entity for deadlock-free lock ordering.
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
                        let k0_expr = emit_expr(k0, bindings, enum_values, refinements);
                        let k1_expr = emit_expr(k1, bindings, enum_values, refinements);
                        let rc0 = r0.as_deref().unwrap_or("NOT_FOUND");
                        let rc1 = r1.as_deref().unwrap_or("NOT_FOUND");
                        let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid FOR UPDATE");
                        out.push(format!("{indent}let _k0 = ({k0_expr}).clone();"));
                        out.push(format!("{indent}let _k1 = ({k1_expr}).clone();"));
                        out.push(format!(
                            "{indent}if _k0 == _k1 {{ return Err(ApiError::new(StatusCode::CONFLICT, \"ALIASED_ROW_MUTATION\")); }}"
                        ));
                        out.push(format!("{indent}let (mut {}, mut {}) = if _k0 <= _k1 {{", rs_ident(b0), rs_ident(b1)));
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
                    let k_expr = emit_expr(key, bindings, enum_values, refinements);
                    let rc = reject.as_deref().unwrap_or("NOT_FOUND");
                    let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid FOR UPDATE");
                    out.push(format!(
                        "{indent}let _row = sqlx::query({sql:?}).bind(&({k_expr})).fetch_optional(&mut *tx).await.map_err(db_err)?.ok_or_else(|| ApiError::new(StatusCode::NOT_FOUND, {rc:?}))?;"
                    ));
                    out.push(format!("{indent}let mut {} = {dec}(&_row)?;", rs_ident(binding)));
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
                            .map(|(_, e, _)| emit_expr(e, bindings, enum_values, refinements))
                            .unwrap_or_else(|| {
                                if f.name == "id" {
                                    "uuid::Uuid::new_v4().to_string()".to_string()
                                } else if unwrap_optional(&f.type_name).is_some() {
                                    "None".to_string()
                                } else {
                                    "Default::default()".to_string()
                                }
                            });
                        let val_final = if is_uuid_type(&f.type_name, refinements)
                            || resolve_base(&f.type_name, refinements) == "String"
                            || resolve_base(&f.type_name, refinements) == "Text"
                            || resolve_base(&f.type_name, refinements) == "Email"
                            || resolve_base(&f.type_name, refinements) == "Enum"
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
                }
            }
            Stmt::Ensure {
                condition, reject, ..
            } => {
                let cond = emit_expr(condition, bindings, enum_values, refinements);
                let rc = reject.as_deref().unwrap_or("PRECONDITION_FAILED");
                out.push(format!(
                    "{indent}if !({cond}) {{ return Err(ApiError::new(StatusCode::BAD_REQUEST, {rc:?})); }}"
                ));
            }
            Stmt::Let {
                binding, value, ..
            } => {
                let v = emit_expr(value, bindings, enum_values, refinements);
                out.push(format!("{indent}let {} = {v};", rs_ident(binding)));
            }
            Stmt::Assign {
                target, op, value, ..
            } => {
                let t = emit_expr(target, bindings, enum_values, refinements);
                let v = emit_expr(value, bindings, enum_values, refinements);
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
                let c = emit_expr(condition, bindings, enum_values, refinements);
                out.push(format!("{indent}if {c} {{"));
                let mut inner_b = bindings.clone();
                emit_contract_stmts(then_body, entities, &mut inner_b, enum_values, refinements, &format!("{indent}    "), out);
                if else_body.is_empty() {
                    out.push(format!("{indent}}}"));
                } else {
                    out.push(format!("{indent}}} else {{"));
                    let mut else_b = bindings.clone();
                    emit_contract_stmts(else_body, entities, &mut else_b, enum_values, refinements, &format!("{indent}    "), out);
                    out.push(format!("{indent}}}"));
                }
            }
            Stmt::Save {
                bindings: save_bs, ..
            } => {
                for b in save_bs {
                    if let Some(ename) = bindings.get(b) {
                        if let Some(ent) = entities.get(ename.as_str()) {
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
            Stmt::Outcome { name, .. } => {
                out.push(format!("{indent}_outcome = Some({name:?}.to_string());"));
            }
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

    let mut lines = Vec::new();
    lines.push("#[derive(Debug, Clone, serde::Deserialize)]".to_string());
    lines.push(format!("pub struct {input_struct} {{"));
    for p in &non_principal_params {
        let jty = rs_json_input_type(&p.type_name, refinements);
        lines.push(format!("    #[serde(rename = {:?})]", p.name));
        lines.push(format!("    pub {}: {jty},", rs_ident(&p.name)));
    }
    lines.push("}".to_string());
    lines.push(String::new());

    lines.push(format!("async fn {handler_fn}("));
    lines.push("    axum::extract::State(state): axum::extract::State<AppState>,".to_string());
    if principal_info.is_some() || is_idempotent {
        lines.push("    headers: axum::http::HeaderMap,".to_string());
    }
    lines.push(format!(
        "    axum::Json(input): axum::Json<{input_struct}>,"
    ));
    lines.push(") -> Result<axum::Json<serde_json::Value>, ApiError> {".to_string());

    if let Some((pname, pdecl)) = principal_info {
        let pstruct = rs_struct_name(&pdecl.name);
        lines.push(format!(
            "    let {}: {pstruct} = verify_jwt_principal(&headers, &state.jwt_secret)?;",
            rs_ident(pname)
        ));
    }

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

    if is_idempotent {
        let cname = &con.name;
        lines.push(
            "    let _idem_key: Option<String> = headers.get(\"idempotency-key\").and_then(|v| v.to_str().ok()).map(str::to_string);"
                .to_string(),
        );
        lines.push("    if let Some(ref _ik) = _idem_key {".to_string());
        lines.push(format!(
            "        if let Some(_prev) = sqlx::query(\"SELECT response FROM lx_contract_executions WHERE contract_name = $1 AND idempotency_key = $2::TEXT::uuid AND response IS NOT NULL\").bind({cname:?}).bind(_ik).fetch_optional(&mut *tx).await.map_err(db_err)? {{"
        ));
        lines.push(
            "            let _cached: serde_json::Value = _prev.try_get(\"response\").map_err(db_err)?;"
                .to_string(),
        );
        lines.push("            tx.commit().await.map_err(db_err)?;".to_string());
        lines.push("            return Ok(axum::Json(_cached));".to_string());
        lines.push("        }".to_string());
        lines.push("    }".to_string());
    }

    let mut bindings = BTreeMap::new();
    if let Some((pname, pdecl)) = principal_info {
        bindings.insert(pname.to_string(), pdecl.name.clone());
    }
    emit_contract_stmts(
        &con.body,
        entities,
        &mut bindings,
        enum_values,
        refinements,
        "    ",
        &mut lines,
    );

    let cname = &con.name;
    lines.push(format!(
        "    let _resp = serde_json::json!({{ \"ok\": true, \"contract\": {cname:?}, \"outcome\": _outcome }});"
    ));

    if is_idempotent {
        lines.push("    if let Some(ref _ik) = _idem_key {".to_string());
        lines.push(format!(
            "        let _hash = \"0\".repeat(64);\n        sqlx::query(\"INSERT INTO lx_contract_executions (contract_name, idempotency_key, request_hash, response, http_status, completed_at) VALUES ($1, $2::TEXT::uuid, $3, $4, 200, now()) ON CONFLICT (contract_name, idempotency_key) DO NOTHING\").bind({cname:?}).bind(_ik).bind(&_hash).bind(&_resp).execute(&mut *tx).await.map_err(db_err)?;"
        ));
        lines.push("    }".to_string());
    }

    lines.push("    tx.commit().await.map_err(db_err)?;".to_string());
    lines.push("    Ok(axum::Json(_resp))".to_string());
    lines.push("}".to_string());
    lines.join("\n")
}

fn emit_query_handler(
    q: &QueryDecl,
    entities: &BTreeMap<&str, &Entity>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    let handler_fn = format!("handle_query_{}", rs_ident(&q.name));
    let mut lines = vec![
        format!("async fn {handler_fn}("),
        "    axum::extract::State(state): axum::extract::State<AppState>,".to_string(),
        ") -> Result<axum::Json<serde_json::Value>, ApiError> {".to_string(),
    ];
    let target_ent = unwrap_page(&q.return_type)
        .map(|(e, _)| e)
        .or_else(|| {
            q.body.iter().find_map(|s| match s {
                Stmt::Where { entity, .. } => Some(entity.as_str()),
                _ => None,
            })
        });
    if let Some(ename) = target_ent {
        if let Some(ent) = entities.get(ename) {
            let tbl = table_name(ename);
            let sel_cols = ent
                .fields
                .iter()
                .map(|f| sql_select_expr(f, refinements))
                .collect::<Vec<_>>()
                .join(", ");
            let limit = unwrap_page(&q.return_type).map(|(_, n)| n).unwrap_or(100);
            let dec = format!("decode_{}_row", rs_ident(ename));
            let sql = format!("SELECT {sel_cols} FROM {tbl} LIMIT {limit}");
            lines.push(format!(
                "    let rows = sqlx::query({sql:?}).fetch_all(&state.pool).await.map_err(db_err)?;"
            ));
            lines.push("    let mut items = Vec::with_capacity(rows.len());".to_string());
            lines.push(format!("    for r in &rows {{ items.push({dec}(r)?); }}"));
            lines.push("    Ok(axum::Json(serde_json::json!({ \"ok\": true, \"items\": items })))".to_string());
            lines.push("}".to_string());
            return lines.join("\n");
        }
    }
    lines.push("    Ok(axum::Json(serde_json::json!({ \"ok\": true, \"items\": [] })))".to_string());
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
    let pkg_name = format!("{}-axum", snake_col(&system.name).replace('_', "-"));
    let crate_ident = pkg_name.replace('-', "_");

    let mut lib = Vec::new();
    lib.push("use axum::http::{HeaderMap, StatusCode};".to_string());
    lib.push("use axum::response::{IntoResponse, Response};".to_string());
    lib.push("use axum::routing::{get, post};".to_string());
    lib.push("use axum::{Json, Router};".to_string());
    lib.push("use sqlx::{PgPool, Row};".to_string());
    lib.push(String::new());
    lib.push(format!("pub const OPENAPI_JSON: &str = r#####\"{openapi_json}\"#####;"));
    lib.push(String::new());
    lib.push(
        "#[derive(Clone)]\n\
pub struct AppState {\n\
    pub pool: PgPool,\n\
    pub jwt_secret: String,\n\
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
    serde_json::from_slice::<T>(&payload_bytes)\n\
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
        lib.push(emit_query_handler(q, &entities, &refinements));
        lib.push(String::new());
    }

    let c_names: Vec<String> = system.contracts.iter().map(|c| format!("{:?}", c.name)).collect();
    let q_names: Vec<String> = system.queries.iter().map(|q| format!("{:?}", q.name)).collect();
    let sys_name = &system.name;
    lib.push(format!(
        "async fn handle_health() -> Json<serde_json::Value> {{\n\
    Json(serde_json::json!({{\n\
        \"ok\": true,\n\
        \"system\": {sys_name:?},\n\
        \"target\": \"rust-axum\",\n\
        \"contracts\": [{}],\n\
        \"queries\": [{}],\n\
        \"seams\": [],\n\
        \"workflows\": [],\n\
        \"wasmModules\": []\n\
    }}))\n\
}}\n\n\
async fn handle_openapi() -> Response {{\n\
    (StatusCode::OK, [(\"content-type\", \"application/json\")], OPENAPI_JSON).into_response()\n\
}}\n",
        c_names.join(", "),
        q_names.join(", ")
    ));

    lib.push("pub fn app_router(state: AppState) -> Router {".to_string());
    lib.push("    Router::new()".to_string());
    lib.push("        .route(\"/api/health\", get(handle_health))".to_string());
    lib.push("        .route(\"/api/openapi.json\", get(handle_openapi))".to_string());
    for con in &system.contracts {
        let route = format!("/api/{}", con.name.to_lowercase());
        let h = format!("handle_{}", rs_ident(&con.name));
        lib.push(format!("        .route({route:?}, post({h}))"));
    }
    for q in &system.queries {
        let route = format!("/api/{}", q.name.to_lowercase());
        let h = format!("handle_query_{}", rs_ident(&q.name));
        lib.push(format!("        .route({route:?}, post({h}))"));
    }
    lib.push("        .with_state(state)".to_string());
    lib.push("}".to_string());

    let main_rs = format!(
        "use {crate_ident}::{{app_router, AppState}};\n\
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
    let port: u16 = std::env::var(\"PORT\")\n\
        .ok()\n\
        .and_then(|s| s.parse().ok())\n\
        .unwrap_or(3000);\n\
    let pool = PgPoolOptions::new()\n\
        .max_connections(10)\n\
        .connect(&db_url)\n\
        .await\n\
        .expect(\"failed to connect to PostgreSQL\");\n\
    let app = app_router(AppState {{ pool, jwt_secret }});\n\
    let listener = tokio::net::TcpListener::bind((\"0.0.0.0\", port))\n\
        .await\n\
        .expect(\"failed to bind listener\");\n\
    axum::serve(listener, app).await.expect(\"server failed\");\n\
}}\n"
    );

    let dockerfile = format!(
        "FROM rust:1.85-slim AS builder\n\
WORKDIR /app\n\
COPY . .\n\
RUN cargo build --release\n\
FROM debian:bookworm-slim\n\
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
    files.insert("Cargo.toml".to_string(), emit_cargo_toml(&pkg_name, has_auth));
    files.insert("src/lib.rs".to_string(), lib.join("\n"));
    files.insert("src/main.rs".to_string(), main_rs);
    files.insert("Dockerfile".to_string(), dockerfile);
    files.insert("docker-compose.yml".to_string(), compose.to_string());
    Ok(files)
}
