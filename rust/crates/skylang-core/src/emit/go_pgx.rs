//! Zero-dependency, Wasm-safe Go (stdlib `net/http` + `pgx/v5` + PostgreSQL 16) emitter (`--target go`).
//!
//! Pure string generation with zero filesystem or process dependencies.
//! Emits a self-contained Go 1.22+ module preserving SkyLang's PostgreSQL 16
//! row locking, deadlock-free ordering, idempotency, fixed-point currency
//! arithmetic, and pure-stdlib HS256 JWT principal verification.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{Contract, Entity, Expr, Field, Principal, QueryDecl, Refinement, Stmt, System};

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
        | "s" | "out" => format!("v_{cleaned}"),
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
    if unwrap_list(type_name).is_some() || unwrap_map(type_name).is_some() {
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
) -> String {
    match expr {
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::IntLit(i) => i.to_string(),
        Expr::DecimalLit(d) => decimal_to_cents(d).to_string(),
        Expr::StrLit(s) => go_quote(s),
        Expr::NullLit => "nil".to_string(),
        Expr::Name(n) => {
            if enum_values.contains(n) {
                go_quote(n)
            } else {
                go_local_ident(n)
            }
        }
        Expr::Field(obj, field) => {
            if let Expr::Name(on) = obj.as_ref() {
                if bindings.contains_key(on) {
                    return format!("{}.{}", go_local_ident(on), go_export_name(field));
                }
            }
            if field == "isNone" {
                return format!("({} == nil)", emit_expr(obj, bindings, enum_values));
            }
            if field == "isSome" {
                return format!("({} != nil)", emit_expr(obj, bindings, enum_values));
            }
            format!("{}.{}", emit_expr(obj, bindings, enum_values), go_export_name(field))
        }
        Expr::Unary(op, inner) => {
            let s = emit_expr(inner, bindings, enum_values);
            match op.as_str() {
                "!" | "not" => format!("(!({s}))"),
                "-" => format!("(-({s}))"),
                _ => s,
            }
        }
        Expr::Binary(l, op, r) => {
            let ls = emit_expr(l, bindings, enum_values);
            let rs = emit_expr(r, bindings, enum_values);
            let go_op = match op.as_str() {
                "and" | "&&" => "&&",
                "or" | "||" => "||",
                "==" | "!=" | "+" | "-" | "*" | "/" | "%" | "<" | "<=" | ">" | ">=" => op.as_str(),
                _ => "==",
            };
            format!("(({ls}) {go_op} ({rs}))")
        }
        Expr::Call(func, args) => match (func.as_str(), args.as_slice()) {
            ("UUID.generate", []) => "newUUIDv4()".to_string(),
            ("Timestamp.now", []) => "nowEpochMs()".to_string(),
            ("abs", [a]) => format!("absInt64({})", emit_expr(a, bindings, enum_values)),
            ("min", [a, b]) => format!(
                "min({}, {})",
                emit_expr(a, bindings, enum_values),
                emit_expr(b, bindings, enum_values)
            ),
            ("max", [a, b]) => format!(
                "max({}, {})",
                emit_expr(a, bindings, enum_values),
                emit_expr(b, bindings, enum_values)
            ),
            _ => "nil".to_string(),
        },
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

fn emit_contract_stmts(
    stmts: &[Stmt],
    entities: &BTreeMap<&str, &Entity>,
    bindings: &mut BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    indent: &str,
    out: &mut Vec<String>,
) {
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
                        let k0_expr = emit_expr(k0, bindings, enum_values);
                        let k1_expr = emit_expr(k1, bindings, enum_values);
                        let rc0 = r0.as_deref().unwrap_or("NOT_FOUND");
                        let rc1 = r1.as_deref().unwrap_or("NOT_FOUND");
                        let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid FOR UPDATE");
                        let lb0 = go_local_ident(b0);
                        let lb1 = go_local_ident(b1);
                        out.push(format!("{indent}_k0 := {k0_expr}"));
                        out.push(format!("{indent}_k1 := {k1_expr}"));
                        out.push(format!("{indent}if _k0 == _k1 {{"));
                        out.push(format!("{indent}\twriteError(w, http.StatusConflict, \"ALIASED_ROW_MUTATION\")"));
                        out.push(format!("{indent}\treturn"));
                        out.push(format!("{indent}}}"));
                        out.push(format!("{indent}var {lb0}, {lb1} {sname}"));
                        out.push(format!("{indent}if _k0 <= _k1 {{"));
                        out.push(format!("{indent}\tvar _err error"));
                        out.push(format!("{indent}\t{lb0}, _err = {scan_fn}(tx.QueryRow(ctx, {}, _k0))", go_quote(&sql)));
                        out.push(format!("{indent}\tif errors.Is(_err, pgx.ErrNoRows) {{ writeError(w, http.StatusNotFound, {}); return }}", go_quote(rc0)));
                        out.push(format!("{indent}\tif _err != nil {{ writeDBErr(w, _err); return }}"));
                        out.push(format!("{indent}\t{lb1}, _err = {scan_fn}(tx.QueryRow(ctx, {}, _k1))", go_quote(&sql)));
                        out.push(format!("{indent}\tif errors.Is(_err, pgx.ErrNoRows) {{ writeError(w, http.StatusNotFound, {}); return }}", go_quote(rc1)));
                        out.push(format!("{indent}\tif _err != nil {{ writeDBErr(w, _err); return }}"));
                        out.push(format!("{indent}}} else {{"));
                        out.push(format!("{indent}\tvar _err error"));
                        out.push(format!("{indent}\t{lb1}, _err = {scan_fn}(tx.QueryRow(ctx, {}, _k1))", go_quote(&sql)));
                        out.push(format!("{indent}\tif errors.Is(_err, pgx.ErrNoRows) {{ writeError(w, http.StatusNotFound, {}); return }}", go_quote(rc1)));
                        out.push(format!("{indent}\tif _err != nil {{ writeDBErr(w, _err); return }}"));
                        out.push(format!("{indent}\t{lb0}, _err = {scan_fn}(tx.QueryRow(ctx, {}, _k0))", go_quote(&sql)));
                        out.push(format!("{indent}\tif errors.Is(_err, pgx.ErrNoRows) {{ writeError(w, http.StatusNotFound, {}); return }}", go_quote(rc0)));
                        out.push(format!("{indent}\tif _err != nil {{ writeDBErr(w, _err); return }}"));
                        out.push(format!("{indent}}}"));
                        out.push(format!("{indent}_ = {lb0}"));
                        out.push(format!("{indent}_ = {lb1}"));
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
                    let k_expr = emit_expr(key, bindings, enum_values);
                    let rc = reject.as_deref().unwrap_or("NOT_FOUND");
                    let sql = format!("SELECT {sel_cols} FROM {tbl} WHERE id = $1::TEXT::uuid FOR UPDATE");
                    let lb = go_local_ident(binding);
                    out.push(format!("{indent}{lb}, _err := {scan_fn}(tx.QueryRow(ctx, {}, {k_expr}))", go_quote(&sql)));
                    out.push(format!("{indent}if errors.Is(_err, pgx.ErrNoRows) {{ writeError(w, http.StatusNotFound, {}); return }}", go_quote(rc)));
                    out.push(format!("{indent}if _err != nil {{ writeDBErr(w, _err); return }}"));
                    out.push(format!("{indent}_ = {lb}"));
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
                            .map(|(_, e, _)| emit_expr(e, bindings, enum_values));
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
                }
            }
            Stmt::Ensure {
                condition, reject, ..
            } => {
                let cond = emit_expr(condition, bindings, enum_values);
                let rc = reject.as_deref().unwrap_or("PRECONDITION_FAILED");
                out.push(format!("{indent}if !({cond}) {{ writeError(w, http.StatusBadRequest, {}); return }}", go_quote(rc)));
            }
            Stmt::Let {
                binding, value, ..
            } => {
                let v = emit_expr(value, bindings, enum_values);
                let lb = go_local_ident(binding);
                out.push(format!("{indent}{lb} := {v}"));
                out.push(format!("{indent}_ = {lb}"));
            }
            Stmt::Assign {
                target, op, value, ..
            } => {
                let t = emit_expr(target, bindings, enum_values);
                let v = emit_expr(value, bindings, enum_values);
                match op.as_str() {
                    "+=" => {
                        out.push(format!("{indent}{{"));
                        out.push(format!("{indent}\t_nv, _ok := checkedAdd64({t}, {v})"));
                        out.push(format!("{indent}\tif !_ok {{ writeError(w, http.StatusBadRequest, \"ARITHMETIC_OVERFLOW\"); return }}"));
                        out.push(format!("{indent}\t{t} = _nv"));
                        out.push(format!("{indent}}}"));
                    }
                    "-=" => {
                        out.push(format!("{indent}{{"));
                        out.push(format!("{indent}\t_nv, _ok := checkedSub64({t}, {v})"));
                        out.push(format!("{indent}\tif !_ok {{ writeError(w, http.StatusBadRequest, \"ARITHMETIC_OVERFLOW\"); return }}"));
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
                let c = emit_expr(condition, bindings, enum_values);
                out.push(format!("{indent}if {c} {{"));
                let mut inner_b = bindings.clone();
                emit_contract_stmts(then_body, entities, &mut inner_b, enum_values, refinements, &format!("{indent}\t"), out);
                if else_body.is_empty() {
                    out.push(format!("{indent}}}"));
                } else {
                    out.push(format!("{indent}}} else {{"));
                    let mut else_b = bindings.clone();
                    emit_contract_stmts(else_body, entities, &mut else_b, enum_values, refinements, &format!("{indent}\t"), out);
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
                            let lb = go_local_ident(b);
                            let args: Vec<String> = fnames.iter().map(|fn_| format!("{lb}.{fn_}")).collect();
                            out.push(format!(
                                "{indent}if _, _err := tx.Exec(ctx, {}, {}); _err != nil {{ writeDBErr(w, _err); return }}",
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
                            let tbl = table_name(ename);
                            let sql = format!("DELETE FROM {tbl} WHERE id = $1::TEXT::uuid");
                            let lb = go_local_ident(binding);
                            out.push(format!(
                                "{indent}if _, _err := tx.Exec(ctx, {}, {lb}.Id); _err != nil {{ writeDBErr(w, _err); return }}",
                                go_quote(&sql)
                            ));
                        }
                    }
                }
            }
            Stmt::Outcome { name, .. } => {
                out.push(format!("{indent}_oc := {}", go_quote(name)));
                out.push(format!("{indent}_outcome = &_oc"));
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
    let input_struct = format!("{}Input", go_export_name(&con.name));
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

    let mut lines = Vec::new();
    lines.push(format!("type {input_struct} struct {{"));
    for p in &non_principal_params {
        let gty = go_json_input_type(&p.type_name, refinements);
        lines.push(format!("\t{} {gty} `json:\"{}\"`", go_export_name(&p.name), p.name));
    }
    lines.push("}".to_string());
    lines.push(String::new());

    lines.push(format!("func (s *server) {handler_fn}(w http.ResponseWriter, r *http.Request) {{"));
    if let Some((pname, pdecl)) = principal_info {
        let pstruct = go_export_name(&pdecl.name);
        let lp = go_local_ident(pname);
        lines.push(format!("\tvar {lp} {pstruct}"));
        lines.push(format!("\tif !verifyJWTPrincipal(r, s.jwtSecret, &{lp}) {{"));
        lines.push("\t\twriteError(w, http.StatusUnauthorized, \"UNAUTHORIZED\")".to_string());
        lines.push("\t\treturn".to_string());
        lines.push("\t}".to_string());
        lines.push(format!("\t_ = {lp}"));
    }

    lines.push(format!("\tvar input {input_struct}"));
    lines.push("\tif err := json.NewDecoder(r.Body).Decode(&input); err != nil {".to_string());
    lines.push("\t\twriteError(w, http.StatusBadRequest, \"INVALID_JSON\")".to_string());
    lines.push("\t\treturn".to_string());
    lines.push("\t}".to_string());

    for p in &non_principal_params {
        let ident = go_local_ident(&p.name);
        let gfield = go_export_name(&p.name);
        if is_currency_type(&p.type_name, refinements) {
            if unwrap_optional(&p.type_name).is_some() {
                lines.push(format!("\tvar {ident} *int64"));
                lines.push(format!("\tif input.{gfield} != nil {{"));
                lines.push(format!("\t\t_c, _ok := jsonToCents(input.{gfield})"));
                lines.push("\t\tif !_ok { writeError(w, http.StatusBadRequest, \"INVALID_CURRENCY\"); return }".to_string());
                lines.push(format!("\t\t{ident} = &_c"));
                lines.push("\t}".to_string());
            } else {
                lines.push(format!("\t{ident}, _ok := jsonToCents(input.{gfield})"));
                lines.push("\tif !_ok { writeError(w, http.StatusBadRequest, \"INVALID_CURRENCY\"); return }".to_string());
            }
        } else {
            lines.push(format!("\t{ident} := input.{gfield}"));
        }
        lines.push(format!("\t_ = {ident}"));
    }

    lines.push("\tctx := r.Context()".to_string());
    lines.push("\ttx, err := s.pool.Begin(ctx)".to_string());
    lines.push("\tif err != nil { writeDBErr(w, err); return }".to_string());
    lines.push("\tdefer tx.Rollback(ctx)".to_string());
    lines.push("\tvar _outcome *string".to_string());

    if is_idempotent {
        let cname = &con.name;
        lines.push("\t_idemKey := r.Header.Get(\"Idempotency-Key\")".to_string());
        lines.push("\tif _idemKey != \"\" {".to_string());
        lines.push("\t\tvar _cached []byte".to_string());
        lines.push(format!(
            "\t\t_qErr := tx.QueryRow(ctx, \"SELECT response FROM lx_contract_executions WHERE contract_name = $1 AND idempotency_key = $2::TEXT::uuid AND response IS NOT NULL\", {}, _idemKey).Scan(&_cached)",
            go_quote(cname)
        ));
        lines.push("\t\tif _qErr == nil {".to_string());
        lines.push("\t\t\tif _cErr := tx.Commit(ctx); _cErr != nil { writeDBErr(w, _cErr); return }".to_string());
        lines.push("\t\t\tw.Header().Set(\"Content-Type\", \"application/json\")".to_string());
        lines.push("\t\t\tw.WriteHeader(http.StatusOK)".to_string());
        lines.push("\t\t\t_, _ = w.Write(_cached)".to_string());
        lines.push("\t\t\treturn".to_string());
        lines.push("\t\t}".to_string());
        lines.push("\t\tif !errors.Is(_qErr, pgx.ErrNoRows) { writeDBErr(w, _qErr); return }".to_string());
        lines.push("\t}".to_string());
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
        "\t",
        &mut lines,
    );

    let cname = &con.name;
    lines.push(format!(
        "\t_respObj := map[string]any{{\"ok\": true, \"contract\": {}, \"outcome\": _outcome}}",
        go_quote(cname)
    ));
    lines.push("\t_respBytes, _mErr := json.Marshal(_respObj)".to_string());
    lines.push("\tif _mErr != nil { writeError(w, http.StatusInternalServerError, \"SERIALIZE_ERROR\"); return }".to_string());

    if is_idempotent {
        lines.push("\tif _idemKey != \"\" {".to_string());
        lines.push(format!(
            "\t\t_hash := strings.Repeat(\"0\", 64)\n\t\tif _, _iErr := tx.Exec(ctx, \"INSERT INTO lx_contract_executions (contract_name, idempotency_key, request_hash, response, http_status, completed_at) VALUES ($1, $2::TEXT::uuid, $3, $4::jsonb, 200, now()) ON CONFLICT (contract_name, idempotency_key) DO NOTHING\", {}, _idemKey, _hash, string(_respBytes)); _iErr != nil {{ writeDBErr(w, _iErr); return }}",
            go_quote(cname)
        ));
        lines.push("\t}".to_string());
    }

    lines.push("\tif err := tx.Commit(ctx); err != nil { writeDBErr(w, err); return }".to_string());
    lines.push("\tw.Header().Set(\"Content-Type\", \"application/json\")".to_string());
    lines.push("\tw.WriteHeader(http.StatusOK)".to_string());
    lines.push("\t_, _ = w.Write(_respBytes)".to_string());
    lines.push("}".to_string());
    lines.join("\n")
}

fn emit_query_handler(
    q: &QueryDecl,
    entities: &BTreeMap<&str, &Entity>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    let handler_fn = format!("handleQuery{}", go_export_name(&q.name));
    let target_ent = unwrap_page(&q.return_type)
        .map(|(e, _)| e)
        .or_else(|| {
            q.body.iter().find_map(|s| match s {
                Stmt::Where { entity, .. } => Some(entity.as_str()),
                _ => None,
            })
        });
    let mut lines = vec![format!("func (s *server) {handler_fn}(w http.ResponseWriter, r *http.Request) {{")];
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
            let sname = go_export_name(ename);
            let scan_fn = format!("scan{sname}");
            let sql = format!("SELECT {sel_cols} FROM {tbl} LIMIT {limit}");
            lines.push(format!("\trows, err := s.pool.Query(r.Context(), {})", go_quote(&sql)));
            lines.push("\tif err != nil { writeDBErr(w, err); return }".to_string());
            lines.push("\tdefer rows.Close()".to_string());
            lines.push(format!("\titems := make([]{sname}, 0)"));
            lines.push("\tfor rows.Next() {".to_string());
            lines.push(format!("\t\titem, err := {scan_fn}(rows)"));
            lines.push("\t\tif err != nil { writeDBErr(w, err); return }".to_string());
            lines.push("\t\titems = append(items, item)".to_string());
            lines.push("\t}".to_string());
            lines.push("\tif err := rows.Err(); err != nil { writeDBErr(w, err); return }".to_string());
            lines.push("\twriteJSON(w, http.StatusOK, map[string]any{\"ok\": true, \"items\": items})".to_string());
            lines.push("}".to_string());
            return lines.join("\n");
        }
    }
    lines.push("\twriteJSON(w, http.StatusOK, map[string]any{\"ok\": true, \"items\": []any{}})".to_string());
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
    let pkg_name = format!("{}-go", snake_col(&system.name).replace('_', "-"));

    let mut body = Vec::new();
    body.push(format!("const openapiJSON = {}", go_quote(openapi_json)));
    body.push(String::new());
    body.push(
        "type server struct {\n\
\tpool      *pgxpool.Pool\n\
\tjwtSecret string\n\
}\n\n\
func writeJSON(w http.ResponseWriter, status int, v any) {\n\
\tw.Header().Set(\"Content-Type\", \"application/json\")\n\
\tw.WriteHeader(status)\n\
\t_ = json.NewEncoder(w).Encode(v)\n\
}\n\n\
func writeError(w http.ResponseWriter, status int, code string) {\n\
\twriteJSON(w, status, map[string]any{\"error\": code})\n\
}\n\n\
func writeDBErr(w http.ResponseWriter, err error) {\n\
\tvar pgErr *pgconn.PgError\n\
\tif errors.As(err, &pgErr) && pgErr.Code == \"23505\" {\n\
\t\twriteError(w, http.StatusConflict, \"DUPLICATE_RESOURCE\")\n\
\t\treturn\n\
\t}\n\
\twriteError(w, http.StatusInternalServerError, \"TRANSACTION_FAILURE\")\n\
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
        decls.push(emit_query_handler(q, &entities, &refinements));
        decls.push(String::new());
    }

    let decls_str = decls.join("\n");

    // Emit only helpers referenced by the generated declarations to guarantee zero unused imports.
    if decls_str.contains("verifyJWTPrincipal(") {
        body.push(
            "func verifyJWTPrincipal(r *http.Request, secret string, dst any) bool {\n\
\tauth := r.Header.Get(\"Authorization\")\n\
\ttoken, ok := strings.CutPrefix(auth, \"Bearer \")\n\
\tif !ok {\n\
\t\treturn false\n\
\t}\n\
\tparts := strings.Split(token, \".\")\n\
\tif len(parts) != 3 {\n\
\t\treturn false\n\
\t}\n\
\tsigBytes, err := base64.RawURLEncoding.DecodeString(parts[2])\n\
\tif err != nil {\n\
\t\treturn false\n\
\t}\n\
\tmac := hmac.New(sha256.New, []byte(secret))\n\
\tmac.Write([]byte(parts[0] + \".\" + parts[1]))\n\
\tif !hmac.Equal(mac.Sum(nil), sigBytes) {\n\
\t\treturn false\n\
\t}\n\
\tpayloadBytes, err := base64.RawURLEncoding.DecodeString(parts[1])\n\
\tif err != nil {\n\
\t\treturn false\n\
\t}\n\
\treturn json.Unmarshal(payloadBytes, dst) == nil\n\
}\n"
                .to_string(),
        );
    }
    if decls_str.contains("newUUIDv4(") {
        body.push(
            "func newUUIDv4() string {\n\
\tvar b [16]byte\n\
\t_, _ = rand.Read(b[:])\n\
\tb[6] = (b[6] & 0x0f) | 0x40\n\
\tb[8] = (b[8] & 0x3f) | 0x80\n\
\treturn fmt.Sprintf(\"%08x-%04x-%04x-%04x-%012x\", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])\n\
}\n"
                .to_string(),
        );
    }
    if decls_str.contains("jsonToCents(") {
        body.push(
            "func jsonToCents(v any) (int64, bool) {\n\
\tswitch x := v.(type) {\n\
\tcase float64:\n\
\t\tif math.IsNaN(x) || math.IsInf(x, 0) {\n\
\t\t\treturn 0, false\n\
\t\t}\n\
\t\treturn int64(math.Round(x * 100.0)), true\n\
\tcase json.Number:\n\
\t\tf, err := x.Float64()\n\
\t\tif err != nil || math.IsNaN(f) || math.IsInf(f, 0) {\n\
\t\t\treturn 0, false\n\
\t\t}\n\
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
\tif (b > 0 && a > math.MaxInt64-b) || (b < 0 && a < math.MinInt64-b) {\n\
\t\treturn 0, false\n\
\t}\n\
\treturn a + b, true\n\
}\n"
                .to_string(),
        );
    }
    if decls_str.contains("checkedSub64(") {
        body.push(
            "func checkedSub64(a, b int64) (int64, bool) {\n\
\tif (b < 0 && a > math.MaxInt64+b) || (b > 0 && a < math.MinInt64+b) {\n\
\t\treturn 0, false\n\
\t}\n\
\treturn a - b, true\n\
}\n"
                .to_string(),
        );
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
    let sys_name = &system.name;
    body.push(format!(
        "func (s *server) handleHealth(w http.ResponseWriter, r *http.Request) {{\n\
\twriteJSON(w, http.StatusOK, map[string]any{{\n\
\t\t\"ok\":          true,\n\
\t\t\"system\":      {},\n\
\t\t\"target\":      \"go-pgx\",\n\
\t\t\"contracts\":   []string{{{}}},\n\
\t\t\"queries\":     []string{{{}}},\n\
\t\t\"seams\":       []string{{}},\n\
\t\t\"workflows\":   []string{{}},\n\
\t\t\"wasmModules\": []string{{}},\n\
\t}})\n\
}}\n\n\
func (s *server) handleOpenAPI(w http.ResponseWriter, r *http.Request) {{\n\
\tw.Header().Set(\"Content-Type\", \"application/json\")\n\
\tw.WriteHeader(http.StatusOK)\n\
\t_, _ = w.Write([]byte(openapiJSON))\n\
}}\n",
        go_quote(sys_name),
        c_names.join(", "),
        q_names.join(", ")
    ));

    body.push("func newHandler(pool *pgxpool.Pool, jwtSecret string) http.Handler {".to_string());
    body.push("\ts := &server{pool: pool, jwtSecret: jwtSecret}".to_string());
    body.push("\tmux := http.NewServeMux()".to_string());
    body.push("\tmux.HandleFunc(\"GET /api/health\", s.handleHealth)".to_string());
    body.push("\tmux.HandleFunc(\"GET /api/openapi.json\", s.handleOpenAPI)".to_string());
    for con in &system.contracts {
        let route = format!("POST /api/{}", con.name.to_lowercase());
        let h = format!("s.handle{}", go_export_name(&con.name));
        body.push(format!("\tmux.HandleFunc({}, {h})", go_quote(&route)));
    }
    for q in &system.queries {
        let route = format!("POST /api/{}", q.name.to_lowercase());
        let h = format!("s.handleQuery{}", go_export_name(&q.name));
        body.push(format!("\tmux.HandleFunc({}, {h})", go_quote(&route)));
    }
    body.push("\treturn mux".to_string());
    body.push("}".to_string());
    body.push(String::new());
    body.push(
        "func envOr(k1, k2, fallback string) string {\n\
\tif v := os.Getenv(k1); v != \"\" {\n\
\t\treturn v\n\
\t}\n\
\tif k2 != \"\" {\n\
\t\tif v := os.Getenv(k2); v != \"\" {\n\
\t\t\treturn v\n\
\t\t}\n\
\t}\n\
\treturn fallback\n\
}\n\n\
func main() {\n\
\tdbURL := envOr(\"DATABASE_URL\", \"LX_DATABASE_URL\", \"\")\n\
\tif dbURL == \"\" {\n\
\t\tpanic(\"DATABASE_URL or LX_DATABASE_URL must be set\")\n\
\t}\n\
\tjwtSecret := envOr(\"JWT_SECRET\", \"SKYLANG_JWT_SECRET\", \"dev-secret\")\n\
\tport := envOr(\"PORT\", \"\", \"3000\")\n\
\tctx := context.Background()\n\
\tpool, err := pgxpool.New(ctx, dbURL)\n\
\tif err != nil {\n\
\t\tpanic(err)\n\
\t}\n\
\tdefer pool.Close()\n\
\tif err := http.ListenAndServe(\":\"+port, newHandler(pool, jwtSecret)); err != nil {\n\
\t\tpanic(err)\n\
\t}\n\
}\n"
            .to_string(),
    );

    let full_body = body.join("\n");
    let mut std_imports = vec![
        "context",
        "encoding/json",
        "errors",
        "net/http",
        "os",
    ];
    if full_body.contains("hmac.") {
        std_imports.push("crypto/hmac");
    }
    if full_body.contains("rand.Read(") {
        std_imports.push("crypto/rand");
    }
    if full_body.contains("sha256.") {
        std_imports.push("crypto/sha256");
    }
    if full_body.contains("base64.") {
        std_imports.push("encoding/base64");
    }
    if full_body.contains("fmt.") {
        std_imports.push("fmt");
    }
    if full_body.contains("math.") {
        std_imports.push("math");
    }
    if full_body.contains("strings.") {
        std_imports.push("strings");
    }
    if full_body.contains("time.") {
        std_imports.push("time");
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
