//! Zero-dependency native Rust TypeScript/Express router, query, workflow, seam,
//! outbox dispatcher, and Terraform emitter (`R2-C1`).
//!
//! Port of `src/skylang/loom/emitters/typescript.py`. Wasm-safe: no filesystem
//! or process access.

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::sha256::sha256_bytes;

use crate::ast::{
    Adt, Entity, Expr, Field, Param, Pattern, Policy, Principal, Record,
    Refinement, Seam, SeamStmt, Stmt, Stitch, System, WorkflowDecl, WorkflowStep,
};

use super::{
    inline_defs_in_system, snake_col, split_type_head_and_args, table_name, unwrap_list,
    unwrap_map, unwrap_optional, unwrap_page, unwrap_ref,
};

// Numeric tower bounds matching `src/skylang/loom/semantics/numeric.py`.
const INT_MIN: i128 = -(1i128 << 31);
const INT_MAX: i128 = (1i128 << 31) - 1;
const QUANTITY_MIN: i128 = -((1i128 << 53) - 1);
const QUANTITY_MAX: i128 = (1i128 << 53) - 1;
const CURRENCY_MAX_MINOR: i128 = 999_999_999_999;
const CURRENCY_MIN_MINOR: i128 = -CURRENCY_MAX_MINOR;
const TIMESTAMP_MIN: i128 = 0;
const TIMESTAMP_MAX: i128 = 253_402_300_799_999;

fn is_numeric_type(t: &str) -> bool {
    matches!(t, "Int" | "Quantity" | "Currency")
}

fn type_bounds(t: &str) -> Option<(i128, i128)> {
    match t {
        "Int" => Some((INT_MIN, INT_MAX)),
        "Quantity" => Some((QUANTITY_MIN, QUANTITY_MAX)),
        "Currency" => Some((CURRENCY_MIN_MINOR, CURRENCY_MAX_MINOR)),
        "Timestamp" => Some((TIMESTAMP_MIN, TIMESTAMP_MAX)),
        _ => None,
    }
}

fn norm_op(op: &str) -> &str {
    match op {
        "and" => "&&",
        "or" => "||",
        "not" => "!",
        other => other,
    }
}

pub(crate) fn router_name(contract_name: &str) -> String {
    let mut chars = contract_name.chars();
    match chars.next() {
        Some(c) => {
            let mut out = String::new();
            for lc in c.to_lowercase() {
                out.push(lc);
            }
            out.push_str(chars.as_str());
            out.push_str("Router");
            out
        }
        None => "Router".to_string(),
    }
}

fn ts_columns(cols: &[String]) -> String {
    let inner: Vec<String> = cols.iter().map(|c| format!("\"{c}\"")).collect();
    format!("[{}]", inner.join(", "))
}

pub(crate) fn json_quote(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// Match Python `repr(str)` quoting used throughout `typescript.py`.
fn py_repr(s: &str) -> String {
    let use_double = s.contains('\'') && !s.contains('"');
    let q = if use_double { '"' } else { '\'' };
    let mut out = String::with_capacity(s.len() + 2);
    out.push(q);
    for ch in s.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == q => {
                out.push('\\');
                out.push(q);
            }
            c => out.push(c),
        }
    }
    out.push(q);
    out
}

fn decimal_to_minor_units(raw: &str) -> i128 {
    let trimmed = raw.trim();
    let (neg, unsigned) = if let Some(rest) = trimmed.strip_prefix('-') {
        (true, rest)
    } else if let Some(rest) = trimmed.strip_prefix('+') {
        (false, rest)
    } else {
        (false, trimmed)
    };
    let (whole, frac) = unsigned.split_once('.').unwrap_or((unsigned, ""));
    let whole_n: i128 = whole.parse().unwrap_or(0);
    let mut f = frac.to_string();
    while f.len() < 2 {
        f.push('0');
    }
    let frac_n: i128 = f[..2].parse().unwrap_or(0);
    let mag = whole_n * 100 + frac_n;
    if neg { -mag } else { mag }
}

fn advisory_lock_key(system_name: &str, entity_name: &str) -> i32 {
    let digest = sha256_bytes(format!("{system_name}.{entity_name}").as_bytes());
    i32::from_be_bytes([digest[0], digest[1], digest[2], digest[3]])
}

fn resolve_base_type<'a>(t: &'a str, refinements: &'a BTreeMap<String, Refinement>) -> &'a str {
    let (head, _) = split_type_head_and_args(t);
    let mut cur = head;
    let mut seen = BTreeSet::new();
    while let Some(rf) = refinements.get(cur) {
        if !seen.insert(cur) {
            break;
        }
        let (next_head, _) = split_type_head_and_args(&rf.base_type);
        cur = next_head;
    }
    cur
}

pub(crate) fn ts_type(type_name: &str, refinements: Option<&BTreeMap<String, Refinement>>) -> String {
    let (head, _) = split_type_head_and_args(type_name);
    if let Some(refs) = refinements {
        if let Some(rf) = refs.get(head) {
            return ts_type(&rf.base_type, refinements);
        }
    }
    if let Some(opt_inner) = unwrap_optional(type_name) {
        return format!("{} | null", ts_type(opt_inner, refinements));
    }
    if let Some((elem_t, _)) = unwrap_list(type_name) {
        return format!("Array<{}>", ts_type(elem_t, refinements));
    }
    if let Some((_, vt, _)) = unwrap_map(type_name) {
        return format!("Record<string, {}>", ts_type(vt, refinements));
    }
    if unwrap_ref(type_name).is_some() {
        return "string".to_string();
    }
    match head {
        "Int" | "Quantity" | "Currency" | "Timestamp" => "number".to_string(),
        "Bool" => "boolean".to_string(),
        "UUID" | "String" | "Text" | "Email" | "Enum" => "string".to_string(),
        other => other.to_string(),
    }
}

pub(crate) fn field_enum_args(f: &Field) -> Vec<String> {
    if !f.type_args.is_empty() {
        return f.type_args.clone();
    }
    let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
    let (_, args) = split_type_head_and_args(inner);
    args.into_iter().map(str::to_string).collect()
}

fn has_fabric_call(expr: &Expr, fabric_names: &BTreeSet<String>) -> bool {
    if fabric_names.is_empty() {
        return false;
    }
    match expr {
        Expr::Call(func, args) => {
            if let Some((root, _)) = func.split_once('.') {
                if fabric_names.contains(root) {
                    return true;
                }
            }
            args.iter().any(|a| has_fabric_call(a, fabric_names))
        }
        Expr::Unary(_, inner) | Expr::Field(inner, _) => has_fabric_call(inner, fabric_names),
        Expr::Binary(l, _, r) | Expr::Index(l, r) => {
            has_fabric_call(l, fabric_names) || has_fabric_call(r, fabric_names)
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            has_fabric_call(condition, fabric_names)
                || has_fabric_call(then_expr, fabric_names)
                || has_fabric_call(else_expr, fabric_names)
        }
        Expr::Quantifier {
            collection, body, ..
        } => has_fabric_call(collection, fabric_names) || has_fabric_call(body, fabric_names),
        Expr::Comprehension {
            expr: body,
            collection,
            filter,
            ..
        } => {
            has_fabric_call(body, fabric_names)
                || has_fabric_call(collection, fabric_names)
                || filter.as_ref().is_some_and(|f| has_fabric_call(f, fabric_names))
        }
        Expr::Match { expr: subj, arms } => {
            has_fabric_call(subj, fabric_names)
                || arms.iter().any(|arm| {
                    arm.guard.as_ref().is_some_and(|g| has_fabric_call(g, fabric_names))
                        || has_fabric_call(&arm.body, fabric_names)
                })
        }
        _ => false,
    }
}

fn ts_foreign_call(func: &str, args: &str, fabric_names: &BTreeSet<String>) -> String {
    let name = func.replace('.', "_");
    if let Some((root, _)) = func.split_once('.') {
        if fabric_names.contains(root) {
            return format!("(await _fabric_{name}({args}))");
        }
    }
    format!("_forge_{name}({args})")
}

#[allow(clippy::too_many_arguments)]
fn ts_expr(
    expr: &Expr,
    entity_bindings: &BTreeSet<String>,
    enum_names: &BTreeSet<String>,
    name_map: &BTreeMap<String, String>,
    fabric_names: &BTreeSet<String>,
    adts: &BTreeMap<String, &Adt>,
    entity_list_vars: &BTreeSet<String>,
) -> Result<String, String> {
    match expr {
        Expr::Name(name) => {
            if let Some(mapped) = name_map.get(name) {
                return Ok(mapped.clone());
            }
            if enum_names.contains(name) && !entity_bindings.contains(name) {
                return Ok(py_repr(name));
            }
            Ok(name.clone())
        }
        Expr::BoolLit(b) => Ok(if *b { "true" } else { "false" }.to_string()),
        Expr::NullLit => Ok("null".to_string()),
        Expr::StrLit(s) => Ok(py_repr(s)),
        Expr::DecimalLit(d) => Ok(decimal_to_minor_units(d).to_string()),
        Expr::IntLit(i) => Ok(i.to_string()),
        Expr::Unary(op, inner) => {
            let nop = norm_op(op);
            let inner_s = ts_expr(inner, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            if nop == "-" {
                Ok(format!("(-{inner_s})"))
            } else {
                Ok(format!("(!{inner_s})"))
            }
        }
        Expr::Field(target, field) => {
            if let Expr::Name(tn) = target.as_ref() {
                if let Some(fv) = name_map.get(&format!("{tn}.{field}")) {
                    return Ok(fv.clone());
                }
            }
            if field == "isSome" {
                let inner = ts_expr(target, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("({inner} !== null && {inner} !== undefined)"));
            }
            if field == "isNone" {
                let inner = ts_expr(target, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("({inner} === null || {inner} === undefined)"));
            }
            if field == "unwrap" {
                let inner = ts_expr(target, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("unwrapOptional({inner})"));
            }
            if let Expr::Name(tn) = target.as_ref() {
                if entity_bindings.contains(tn) {
                    return Ok(format!("{tn}.{}", snake_col(field)));
                }
            }
            if let Expr::Index(arr, _) = target.as_ref() {
                if let Expr::Name(an) = arr.as_ref() {
                    if entity_list_vars.contains(an) {
                        let t_s = ts_expr(target, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                        return Ok(format!("{t_s}.{}", snake_col(field)));
                    }
                }
            }
            let t_s = ts_expr(target, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            Ok(format!("{t_s}.{field}"))
        }
        Expr::Binary(left, op, right) => {
            let nop = norm_op(op);
            if nop == "==>" {
                let lhs = ts_expr(left, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                let rhs = ts_expr(right, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("((!({lhs})) || ({rhs}))"));
            }
            if matches!(nop, "==" | "!=") && name_map.contains_key("$readPolicy") {
                let lhs = ts_expr(left, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                let rhs = ts_expr(right, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                let neg = if nop == "!=" { "!" } else { "" };
                return Ok(format!("{neg}$policyEqual({lhs}, {rhs})"));
            }
            let ts_op = match nop {
                "==" => "===",
                "!=" => "!==",
                other => other,
            };
            let lhs = ts_expr(left, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            let rhs = ts_expr(right, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            let rendered = format!("({lhs} {ts_op} {rhs})");
            if nop == "/" {
                Ok(format!("Math.trunc{rendered}"))
            } else {
                Ok(rendered)
            }
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            let c_js = ts_expr(condition, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            let t_js = ts_expr(then_expr, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            let e_js = ts_expr(else_expr, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            Ok(format!("(({c_js}) ? ({t_js}) : ({e_js}))"))
        }
        Expr::Index(arr, idx) => {
            let a_js = ts_expr(arr, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            let i_js = ts_expr(idx, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            Ok(format!("({a_js}[{i_js}])"))
        }
        Expr::Quantifier {
            kind,
            collection,
            var,
            body,
        } => {
            let arr_js = ts_expr(collection, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            let mut inner_bindings = entity_bindings.clone();
            if let Expr::Name(cn) = collection.as_ref() {
                if entity_list_vars.contains(cn) {
                    inner_bindings.insert(var.clone());
                }
            }
            let prefix = format!("{var}.");
            let inner_names: BTreeMap<String, String> = name_map
                .iter()
                .filter(|(k, _)| *k != var && !k.starts_with(&prefix))
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect();
            let body_js = ts_expr(body, &inner_bindings, enum_names, &inner_names, fabric_names, adts, entity_list_vars)?;
            if has_fabric_call(body, fabric_names) {
                let (update, result, init) = match kind.as_str() {
                    "forall" => (format!("if (!({body_js})) return false;"), "true", ""),
                    "exists" => (format!("if ({body_js}) return true;"), "false", ""),
                    "count" => (
                        format!("$total += (({body_js}) ? 1 : 0);"),
                        "$total",
                        "let $total = 0; ",
                    ),
                    _ => (
                        format!("$total += ({body_js});"),
                        "$total",
                        "let $total = 0; ",
                    ),
                };
                return Ok(format!(
                    "(await (async ($items) => {{ {init}for (const {var} of $items) {{ {update} }} return {result}; }})({arr_js}))"
                ));
            }
            match kind.as_str() {
                "forall" => Ok(format!("({arr_js}.every(({var}: any) => ({body_js})))")),
                "exists" => Ok(format!("({arr_js}.some(({var}: any) => ({body_js})))")),
                "count" => Ok(format!(
                    "({arr_js}.reduce((_acc: number, {var}: any) => _acc + (({body_js}) ? 1 : 0), 0))"
                )),
                "sum" => Ok(format!(
                    "({arr_js}.reduce((_acc: number, {var}: any) => _acc + ({body_js}), 0))"
                )),
                other => Err(format!("unsupported quantifier {other}")),
            }
        }
        Expr::Match { expr: subj, arms } => {
            let subj_js = ts_expr(subj, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
            let policy_match = name_map.contains_key("$readPolicy");
            let mut cases = Vec::new();
            let mut async_match = false;
            for arm in arms {
                let mut arm_map = name_map.clone();
                let (case_hdr, mut applies) = match &arm.pattern {
                    Pattern::Wildcard => ("default".to_string(), "true".to_string()),
                    Pattern::Constructor { name: vname, args } => {
                        for adt in adts.values() {
                            if let Some((_, vfields)) = adt.variants.iter().find(|(vn, _)| vn == vname) {
                                for (p_arg, fld) in args.iter().zip(vfields.iter()) {
                                    if let Pattern::Var(pv) = p_arg {
                                        if policy_match {
                                            let pfx = format!("{pv}.");
                                            arm_map.retain(|k, _| !k.starts_with(&pfx));
                                        }
                                        arm_map.insert(pv.clone(), format!("_m.{}", fld.name));
                                    }
                                }
                                break;
                            }
                        }
                        (format!("case \"{vname}\""), format!("_m.tag === \"{vname}\""))
                    }
                    _ => continue,
                };
                if has_fabric_call(&arm.body, fabric_names)
                    || (policy_match
                        && arm.guard.as_ref().is_some_and(|g| has_fabric_call(g, fabric_names)))
                {
                    async_match = true;
                }
                let body_js = ts_expr(&arm.body, entity_bindings, enum_names, &arm_map, fabric_names, adts, entity_list_vars)?;
                if policy_match {
                    if let Some(ref g) = arm.guard {
                        let g_js = ts_expr(g, entity_bindings, enum_names, &arm_map, fabric_names, adts, entity_list_vars)?;
                        applies = format!("({applies}) && ({g_js})");
                    }
                    cases.push(format!("if ({applies}) return {body_js};"));
                } else {
                    cases.push(format!("{case_hdr}: return {body_js};"));
                }
            }
            let switch = if policy_match {
                format!(
                    "(_m: any) => {{ {} throw new HttpError(500, \"INVALID_POLICY_MATCH\"); }}",
                    cases.join(" ")
                )
            } else {
                format!("(_m: any) => {{ switch (_m.tag) {{ {} }} }}", cases.join(" "))
            };
            if async_match {
                Ok(format!("(await (async {switch})({subj_js}))"))
            } else {
                Ok(format!("({switch})({subj_js})"))
            }
        }
        Expr::Call(func, args) => {
            if func == "UUID.generate" {
                return Ok("randomUUID()".to_string());
            }
            if func == "Clock.now" {
                return Ok(name_map
                    .get("Clock.now")
                    .cloned()
                    .unwrap_or_else(|| "txNow".to_string()));
            }
            if func == "str.len" && args.len() == 1 {
                let text = ts_expr(&args[0], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return if name_map.contains_key("$readPolicy") {
                    Ok(format!("Array.from({text}).length"))
                } else {
                    Ok(format!("({text}).length"))
                };
            }
            if func == "str.contains" && args.len() == 2 {
                let a = ts_expr(&args[0], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                let b = ts_expr(&args[1], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("({a}).includes({b})"));
            }
            if matches!(
                func.as_str(),
                "Duration.seconds" | "Duration.minutes" | "Duration.hours" | "Duration.days"
            ) && args.len() == 1
            {
                let mult = match func.as_str() {
                    "Duration.seconds" => 1000,
                    "Duration.minutes" => 60000,
                    "Duration.hours" => 3600000,
                    _ => 86400000,
                };
                let a = ts_expr(&args[0], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("(({a}) * {mult})"));
            }
            if func == "abs" && args.len() == 1 {
                let a = ts_expr(&args[0], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("Math.abs({a})"));
            }
            if (func == "min" || func == "max") && args.len() == 2 {
                let a = ts_expr(&args[0], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                let b = ts_expr(&args[1], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("Math.{func}({a}, {b})"));
            }
            if func == "distinct" && args.len() >= 2 {
                let rendered: Vec<String> = args
                    .iter()
                    .map(|a| ts_expr(a, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars))
                    .collect::<Result<_, _>>()?;
                let policy_cmp = name_map.contains_key("$readPolicy");
                if rendered.len() == 2 {
                    return if policy_cmp {
                        Ok(format!("(!$policyEqual({}, {}))", rendered[0], rendered[1]))
                    } else {
                        Ok(format!("({} !== {})", rendered[0], rendered[1]))
                    };
                }
                let params_d: Vec<String> = (0..rendered.len()).map(|i| format!("_d{i}: any")).collect();
                let mut checks_d = Vec::new();
                for i in 0..rendered.len() {
                    for j in (i + 1)..rendered.len() {
                        if policy_cmp {
                            checks_d.push(format!("!$policyEqual(_d{i}, _d{j})"));
                        } else {
                            checks_d.push(format!("(_d{i} !== _d{j})"));
                        }
                    }
                }
                return Ok(format!(
                    "(({}) => ({}))({})",
                    params_d.join(", "),
                    checks_d.join(" && "),
                    rendered.join(", ")
                ));
            }
            if func == "some" && args.len() == 1 {
                return ts_expr(&args[0], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars);
            }
            if func == "unwrapOr" && args.len() == 2 {
                let a = ts_expr(&args[0], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                let b = ts_expr(&args[1], entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                return Ok(format!("({a} ?? {b})"));
            }
            for adt in adts.values() {
                if let Some((vname, vfields)) = adt.variants.iter().find(|(vn, _)| vn == func) {
                    let mut f_parts = vec![format!("tag: \"{vname}\"")];
                    for (fld, arg) in vfields.iter().zip(args.iter()) {
                        let av = ts_expr(arg, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars)?;
                        f_parts.push(format!("{}: {av}", fld.name));
                    }
                    return Ok(format!("({{ {} }})", f_parts.join(", ")));
                }
            }
            if func.contains('.') {
                let rendered_args: Vec<String> = args
                    .iter()
                    .map(|a| ts_expr(a, entity_bindings, enum_names, name_map, fabric_names, adts, entity_list_vars))
                    .collect::<Result<_, _>>()?;
                return Ok(ts_foreign_call(func, &rendered_args.join(", "), fabric_names));
            }
            Err(format!("unsupported TypeScript call {func}"))
        }
        other => Err(format!("unsupported TypeScript expression {other:?}")),
    }
}

fn constructor_value(
    expr: &Expr,
    value_names: &BTreeSet<String>,
    entity_bindings: &BTreeSet<String>,
    fabric_names: &BTreeSet<String>,
    adts: &BTreeMap<String, &Adt>,
) -> Result<String, String> {
    if let Expr::Name(n) = expr {
        if !value_names.contains(n) {
            return Ok(py_repr(n));
        }
    }
    let empty_enums = BTreeSet::new();
    let empty_map = BTreeMap::new();
    let empty_lists = BTreeSet::new();
    ts_expr(expr, entity_bindings, &empty_enums, &empty_map, fabric_names, adts, &empty_lists)
}

fn uses_clock_now_expr(e: &Expr) -> bool {
    match e {
        Expr::Call(f, args) => f == "Clock.now" || args.iter().any(uses_clock_now_expr),
        Expr::Unary(_, inner) | Expr::Field(inner, _) => uses_clock_now_expr(inner),
        Expr::Binary(l, _, r) | Expr::Index(l, r) => uses_clock_now_expr(l) || uses_clock_now_expr(r),
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => uses_clock_now_expr(condition) || uses_clock_now_expr(then_expr) || uses_clock_now_expr(else_expr),
        Expr::Quantifier {
            collection, body, ..
        } => uses_clock_now_expr(collection) || uses_clock_now_expr(body),
        Expr::Comprehension {
            expr: body,
            collection,
            filter,
            ..
        } => {
            uses_clock_now_expr(body)
                || uses_clock_now_expr(collection)
                || filter.as_ref().is_some_and(|f| uses_clock_now_expr(f))
        }
        Expr::Match { expr: subj, arms } => {
            uses_clock_now_expr(subj)
                || arms.iter().any(|arm| {
                    arm.guard.as_ref().is_some_and(uses_clock_now_expr)
                        || uses_clock_now_expr(&arm.body)
                })
        }
        _ => false,
    }
}

fn uses_clock_now_stmts(ops: &[Stmt]) -> bool {
    ops.iter().any(|st| match st {
        Stmt::Lookup { key, .. } => uses_clock_now_expr(key),
        Stmt::Ensure { condition, .. } => uses_clock_now_expr(condition),
        Stmt::Let { value, .. } => uses_clock_now_expr(value),
        Stmt::Assign { value, .. } => uses_clock_now_expr(value),
        Stmt::Return { value, .. } => uses_clock_now_expr(value),
        Stmt::Emit { value, .. } => uses_clock_now_expr(value),
        Stmt::Construct { fields, .. } => fields.iter().any(|(_, v, _)| uses_clock_now_expr(v)),
        Stmt::If {
            condition,
            then_body,
            else_body,
            ..
        } => {
            uses_clock_now_expr(condition)
                || uses_clock_now_stmts(then_body)
                || uses_clock_now_stmts(else_body)
        }
        Stmt::For { iterable, body, .. } => {
            uses_clock_now_expr(iterable) || uses_clock_now_stmts(body)
        }
        Stmt::While {
            condition, body, ..
        } => uses_clock_now_expr(condition) || uses_clock_now_stmts(body),
        Stmt::Where { predicate, .. } | Stmt::Aggregate { predicate, .. } => {
            uses_clock_now_expr(predicate)
        }
        _ => false,
    })
}

fn scalar_validation(
    expr_js: &str,
    type_name: &str,
    reject_code: &str,
    refinements: &BTreeMap<String, Refinement>,
    exact_numeric: bool,
) -> Result<Vec<String>, String> {
    let (head, _) = split_type_head_and_args(type_name);
    if let Some(rf) = refinements.get(head) {
        let mut checks = scalar_validation(expr_js, &rf.base_type, reject_code, refinements, exact_numeric)?;
        let mut nmap = BTreeMap::new();
        nmap.insert("self".to_string(), expr_js.to_string());
        let empty_s = BTreeSet::new();
        let empty_a = BTreeMap::new();
        let cond_js = ts_expr(&rf.predicate, &empty_s, &empty_s, &nmap, &empty_s, &empty_a, &empty_s)?;
        checks.push(format!("  if (!({cond_js})) throw new HttpError(400, \"{reject_code}\");"));
        return Ok(checks);
    }
    if exact_numeric {
        if let Some(inner) = unwrap_optional(type_name) {
            let checks = scalar_validation(expr_js, inner, reject_code, refinements, true)?;
            return Ok(checks
                .into_iter()
                .map(|line| format!("  if ({expr_js} != null) {{\n  {line}\n  }}"))
                .collect());
        }
        if let Some((low, high)) = type_bounds(head) {
            if is_numeric_type(head) {
                return Ok(vec![format!(
                    "  if (typeof {expr_js} !== \"number\" || !Number.isSafeInteger({expr_js}) || {expr_js} < {low} || {expr_js} > {high}) throw new HttpError(400, \"{reject_code}\");"
                )]);
            }
        }
    }
    if head == "UUID" || unwrap_ref(type_name).is_some() {
        return Ok(vec![format!(
            "  if (typeof {expr_js} !== \"string\" || !UUID_RE.test({expr_js})) throw new HttpError(400, \"{reject_code}\");"
        )]);
    }
    if head == "Email" {
        return Ok(vec![format!(
            "  if (typeof {expr_js} !== \"string\" || !EMAIL_RE.test({expr_js})) throw new HttpError(400, \"{reject_code}\");"
        )]);
    }
    if matches!(head, "String" | "Text") {
        return Ok(vec![format!(
            "  if (typeof {expr_js} !== \"string\") throw new HttpError(400, \"{reject_code}\");"
        )]);
    }
    if head == "Bool" {
        return Ok(vec![format!(
            "  if (typeof {expr_js} !== \"boolean\") throw new HttpError(400, \"{reject_code}\");"
        )]);
    }
    if head == "Int" {
        return Ok(vec![format!(
            "  if (typeof {expr_js} !== \"number\" || !Number.isInteger({expr_js})) throw new HttpError(400, \"{reject_code}\");"
        )]);
    }
    if matches!(head, "Quantity" | "Currency") {
        return Ok(vec![format!(
            "  if (typeof {expr_js} !== \"number\" || !Number.isSafeInteger({expr_js})) throw new HttpError(400, \"{reject_code}\");"
        )]);
    }
    if head == "Timestamp" {
        return Ok(vec![format!(
            "  if (typeof {expr_js} !== \"number\" || !Number.isSafeInteger({expr_js}) || {expr_js} < 0 || {expr_js} > {TIMESTAMP_MAX}) throw new HttpError(400, \"{reject_code}\");"
        )]);
    }
    if let Some((_, _, bound)) = unwrap_map(type_name) {
        return Ok(vec![format!(
            "  if (!{expr_js} || typeof {expr_js} !== \"object\" || Array.isArray({expr_js}) || Object.keys({expr_js}).length > {bound}) throw new HttpError(400, \"{reject_code}\");"
        )]);
    }
    Ok(Vec::new())
}

pub(crate) fn emit_record_decl(record: &Record, refinements: &BTreeMap<String, Refinement>) -> String {
    let props: Vec<String> = record
        .fields
        .iter()
        .map(|f| format!("{}: {}", f.name, ts_type(&f.type_name, Some(refinements))))
        .collect();
    format!("export interface {} {{ {}; }}\n", record.name, props.join("; "))
}

pub(crate) fn emit_principal_decl(principal: &Principal, refinements: &BTreeMap<String, Refinement>) -> String {
    let props: Vec<String> = principal
        .fields
        .iter()
        .map(|f| format!("{}: {}", f.name, ts_type(&f.type_name, Some(refinements))))
        .collect();
    format!("export interface {} {{ {}; }}\n", principal.name, props.join("; "))
}

pub(crate) fn emit_adt_decl(adt: &Adt, refinements: &BTreeMap<String, Refinement>) -> String {
    let mut lines = vec![format!("export type {} =", adt.name)];
    for (vname, vfields) in &adt.variants {
        if vfields.is_empty() {
            lines.push(format!("  | {{ tag: \"{vname}\" }}"));
        } else {
            let fstr: Vec<String> = vfields
                .iter()
                .map(|f| format!("{}: {}", f.name, ts_type(&f.type_name, Some(refinements))))
                .collect();
            lines.push(format!("  | {{ tag: \"{vname}\"; {} }}", fstr.join("; ")));
        }
    }
    lines.push(";".to_string());
    lines.join("\n")
}

pub(crate) fn emit_stitch_decl(stitch: &Stitch, refinements: Option<&BTreeMap<String, Refinement>>) -> String {
    if stitch.items.is_empty() {
        return format!("export type {} = never;", stitch.name);
    }
    let mut lines = vec![format!("export type {} =", stitch.name)];
    for (iname, iparams) in &stitch.items {
        if iparams.is_empty() {
            lines.push(format!("  | {{ type: \"{iname}\" }}"));
        } else {
            let props: Vec<String> = iparams
                .iter()
                .map(|p| format!("{}: {}", p.name, ts_type(&p.type_name, refinements)))
                .collect();
            lines.push(format!("  | {{ type: \"{iname}\"; {} }}", props.join("; ")));
        }
    }
    lines.push(";".to_string());
    lines.join("\n")
}

fn collect_name_refs(expr: &Expr, out: &mut BTreeSet<String>) {
    match expr {
        Expr::Name(n) => {
            out.insert(n.clone());
        }
        Expr::Unary(_, inner) | Expr::Field(inner, _) => collect_name_refs(inner, out),
        Expr::Binary(l, _, r) | Expr::Index(l, r) => {
            collect_name_refs(l, out);
            collect_name_refs(r, out);
        }
        Expr::Call(_, args) => {
            for a in args {
                collect_name_refs(a, out);
            }
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            collect_name_refs(condition, out);
            collect_name_refs(then_expr, out);
            collect_name_refs(else_expr, out);
        }
        Expr::Quantifier {
            collection, body, ..
        } => {
            collect_name_refs(collection, out);
            collect_name_refs(body, out);
        }
        Expr::Comprehension {
            expr: body,
            collection,
            filter,
            ..
        } => {
            collect_name_refs(body, out);
            collect_name_refs(collection, out);
            if let Some(f) = filter {
                collect_name_refs(f, out);
            }
        }
        Expr::Match { expr: subj, arms } => {
            collect_name_refs(subj, out);
            for arm in arms {
                if let Some(ref g) = arm.guard {
                    collect_name_refs(g, out);
                }
                collect_name_refs(&arm.body, out);
            }
        }
        _ => {}
    }
}

fn expr_to_py_source(expr: &Expr) -> String {
    match expr {
        Expr::Name(n) => n.clone(),
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::NullLit => "none".to_string(),
        Expr::StrLit(s) => json_quote(s),
        Expr::IntLit(i) => i.to_string(),
        Expr::DecimalLit(d) => d.clone(),
        Expr::Field(t, f) => format!("{}.{f}", expr_to_py_source(t)),
        Expr::Call(f, args) => {
            let a: Vec<String> = args.iter().map(expr_to_py_source).collect();
            format!("{f}({})", a.join(", "))
        }
        Expr::Binary(l, op, r) => format!("({} {op} {})", expr_to_py_source(l), expr_to_py_source(r)),
        Expr::Unary(op, inner) => format!("{op}{}", expr_to_py_source(inner)),
        other => other.to_source(),
    }
}

// ---------- AST-level transition analysis (pure Rust) ----------

struct QueryInclude<'a> {
    field: String,
    target: String,
    policies: Vec<&'a Policy>,
}

struct ExecAnalysis<'a> {
    name: &'a str,
    params: &'a [Param],
    param_names: BTreeSet<String>,
    guarantees: &'a [String],
    idempotency: Option<&'a str>,
    body: &'a [Stmt],
    return_type: &'a str,
    outcomes: &'a [String],
    is_query: bool,
    bindings: BTreeMap<String, String>,
    lookups: BTreeMap<String, (&'a str, &'a Expr, String)>, // binding -> (entity, key, reject_code)
    constructs: BTreeSet<String>,
    mutated_bindings: BTreeSet<String>,
    lock_order: Vec<(String, String, String)>, // (table, binding, key_src)
    principal_param: Option<(String, String)>,
    query_includes: BTreeMap<String, Vec<QueryInclude<'a>>>,
    query_page_binding: Option<String>,
    local_types: BTreeMap<String, String>,
    reads_by_table: Vec<(String, String)>, // (table, binding) for mutated lookups
}

fn collect_exec_facts<'a>(
    stmts: &'a [Stmt],
    bindings: &mut BTreeMap<String, String>,
    lookups: &mut BTreeMap<String, (&'a str, &'a Expr, String)>,
    constructs: &mut BTreeSet<String>,
    mutated: &mut BTreeSet<String>,
    reads_order: &mut Vec<(&'a str, String)>,
    emits: &mut bool,
    local_types: &mut BTreeMap<String, String>,
    entities: &BTreeMap<&str, &Entity>,
    records: &BTreeMap<&str, &Record>,
    param_types: &BTreeMap<String, String>,
) {
    for st in stmts {
        match st {
            Stmt::Lookup {
                binding,
                entity,
                key,
                reject,
                ..
            } => {
                bindings.insert(binding.clone(), entity.clone());
                let code = reject.clone().unwrap_or_else(|| "NOT_FOUND".to_string());
                lookups.insert(binding.clone(), (entity.as_str(), key, code));
                reads_order.push((entity.as_str(), binding.clone()));
            }
            Stmt::Construct {
                binding, entity, ..
            } => {
                bindings.insert(binding.clone(), entity.clone());
                constructs.insert(binding.clone());
            }
            Stmt::Where {
                binding, entity, ..
            } => {
                local_types.insert(binding.clone(), format!("List<{entity}, 100>"));
            }
            Stmt::Aggregate {
                binding,
                method,
                entity,
                field,
                group_by,
                group_limit,
                ..
            } => {
                if let Some(gb) = group_by {
                    let lim = group_limit.unwrap_or(100);
                    // Find matching record name or synthesize standard aggregate row type
                    let ent = entities.get(entity.as_str());
                    let key_t = ent
                        .and_then(|e| e.fields.iter().find(|f| f.name == *gb))
                        .map(|f| f.type_name.as_str())
                        .unwrap_or("String");
                    let val_t = field
                        .as_deref()
                        .and_then(|fnm| ent.and_then(|e| e.fields.iter().find(|f| f.name == fnm)))
                        .map(|f| f.type_name.as_str())
                        .unwrap_or("Int");
                    let matched_rec = records.values().find(|r| {
                        let names: BTreeSet<&str> = r.fields.iter().map(|f| f.name.as_str()).collect();
                        names.contains("key") && names.contains("count") && names.contains("sum")
                            && r.fields.iter().any(|f| f.name == "key" && (f.type_name == key_t || unwrap_optional(&f.type_name) == Some(key_t)))
                    });
                    if let Some(rec) = matched_rec {
                        local_types.insert(binding.clone(), format!("List<{}, {lim}>", rec.name));
                    } else {
                        let _ = val_t;
                        local_types.insert(binding.clone(), format!("List<GroupRow, {lim}>"));
                    }
                } else {
                    let ty = match method.as_str() {
                        "count" => "Int".to_string(),
                        "min" | "max" => {
                            let ft = field
                                .as_deref()
                                .and_then(|fnm| {
                                    entities
                                        .get(entity.as_str())
                                        .and_then(|e| e.fields.iter().find(|f| f.name == fnm))
                                })
                                .map(|f| unwrap_optional(&f.type_name).unwrap_or(&f.type_name))
                                .unwrap_or("Int");
                            format!("Optional<{ft}>")
                        }
                        _ => field
                            .as_deref()
                            .and_then(|fnm| {
                                entities
                                    .get(entity.as_str())
                                    .and_then(|e| e.fields.iter().find(|f| f.name == fnm))
                            })
                            .map(|f| {
                                let base = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
                                if base == "Currency" { "Currency" } else { "Quantity" }
                            })
                            .unwrap_or("Int")
                            .to_string(),
                    };
                    local_types.insert(binding.clone(), ty);
                }
            }
            Stmt::Let {
                binding,
                type_ref,
                value,
                ..
            } => {
                if let Some(tr) = type_ref {
                    local_types.insert(binding.clone(), tr.clone());
                } else if let Some(inferred) = infer_simple_type(value, param_types, local_types, bindings, entities) {
                    local_types.insert(binding.clone(), inferred);
                }
            }
            Stmt::Assign { target, .. } => {
                if let Expr::Field(obj, _) = target {
                    if let Expr::Name(bn) = obj.as_ref() {
                        mutated.insert(bn.clone());
                    }
                }
            }
            Stmt::Emit { .. } => {
                *emits = true;
            }
            Stmt::If {
                then_body,
                else_body,
                ..
            } => {
                collect_exec_facts(
                    then_body, bindings, lookups, constructs, mutated, reads_order, emits, local_types,
                    entities, records, param_types,
                );
                collect_exec_facts(
                    else_body, bindings, lookups, constructs, mutated, reads_order, emits, local_types,
                    entities, records, param_types,
                );
            }
            Stmt::For { body, .. } | Stmt::While { body, .. } => {
                collect_exec_facts(
                    body, bindings, lookups, constructs, mutated, reads_order, emits, local_types,
                    entities, records, param_types,
                );
            }
            _ => {}
        }
    }
}

fn infer_simple_type(
    expr: &Expr,
    params: &BTreeMap<String, String>,
    locals: &BTreeMap<String, String>,
    bindings: &BTreeMap<String, String>,
    entities: &BTreeMap<&str, &Entity>,
) -> Option<String> {
    match expr {
        Expr::BoolLit(_) => Some("Bool".to_string()),
        Expr::IntLit(_) => Some("Int".to_string()),
        Expr::DecimalLit(_) => Some("Currency".to_string()),
        Expr::StrLit(_) => Some("String".to_string()),
        Expr::NullLit => Some("Optional<None>".to_string()),
        Expr::Name(n) => params
            .get(n)
            .or_else(|| locals.get(n))
            .or_else(|| bindings.get(n))
            .cloned(),
        Expr::Field(obj, field) => {
            if field == "isSome" || field == "isNone" {
                return Some("Bool".to_string());
            }
            if let Expr::Name(bn) = obj.as_ref() {
                let owner = bindings
                    .get(bn)
                    .or_else(|| params.get(bn))
                    .or_else(|| locals.get(bn))?;
                if field == "unwrap" {
                    return unwrap_optional(owner).map(str::to_string);
                }
                if let Some(ent) = entities.get(owner.as_str()) {
                    return ent
                        .fields
                        .iter()
                        .find(|f| f.name == *field)
                        .map(|f| f.type_name.clone());
                }
            }
            None
        }
        Expr::Binary(l, op, r) => {
            let nop = norm_op(op);
            if matches!(nop, "==" | "!=" | "<" | "<=" | ">" | ">=" | "&&" | "||" | "==>") {
                return Some("Bool".to_string());
            }
            infer_simple_type(l, params, locals, bindings, entities)
                .or_else(|| infer_simple_type(r, params, locals, bindings, entities))
        }
        Expr::Call(f, _) if f == "UUID.generate" => Some("UUID".to_string()),
        Expr::Call(f, _) if f == "Clock.now" => Some("Timestamp".to_string()),
        _ => None,
    }
}

fn analyze_exec<'a>(
    system: &'a System,
    name: &'a str,
    params: &'a [Param],
    guarantees: &'a [String],
    idempotency: Option<&'a str>,
    body: &'a [Stmt],
    return_type: &'a str,
    outcomes: &'a [String],
    is_query: bool,
) -> ExecAnalysis<'a> {
    let entities: BTreeMap<&str, &Entity> =
        system.entities.iter().map(|e| (e.name.as_str(), e)).collect();
    let records: BTreeMap<&str, &Record> =
        system.records.iter().map(|r| (r.name.as_str(), r)).collect();
    let principals: BTreeSet<&str> = system.principals.iter().map(|p| p.name.as_str()).collect();
    let param_names: BTreeSet<String> = params.iter().map(|p| p.name.clone()).collect();
    let param_types: BTreeMap<String, String> = params
        .iter()
        .map(|p| (p.name.clone(), p.type_name.clone()))
        .collect();
    let principal_param = params
        .iter()
        .find(|p| principals.contains(p.type_name.as_str()))
        .map(|p| (p.name.clone(), p.type_name.clone()));

    let mut bindings = BTreeMap::new();
    let mut lookups = BTreeMap::new();
    let mut constructs = BTreeSet::new();
    let mut mutated_bindings = BTreeSet::new();
    let mut reads_order = Vec::new();
    let mut emits = false;
    let _ = emits;
    let mut local_types = BTreeMap::new();

    collect_exec_facts(
        body,
        &mut bindings,
        &mut lookups,
        &mut constructs,
        &mut mutated_bindings,
        &mut reads_order,
        &mut emits,
        &mut local_types,
        &entities,
        &records,
        &param_types,
    );

    // Canonical lock order for top-level independent lookups.
    let mut indep_lookups: Vec<(String, String, String)> = Vec::new();
    if !is_query {
        let mut seen_non_param: BTreeSet<String> = BTreeSet::new();
        for st in body {
            match st {
                Stmt::Lookup {
                    binding,
                    entity,
                    key,
                    ..
                } => {
                    let mut refs = BTreeSet::new();
                    collect_name_refs(key, &mut refs);
                    if refs.is_disjoint(&seen_non_param) {
                        indep_lookups.push((
                            table_name(entity),
                            binding.clone(),
                            expr_to_py_source(key),
                        ));
                    }
                    seen_non_param.insert(binding.clone());
                }
                Stmt::Let { binding, .. }
                | Stmt::Construct { binding, .. }
                | Stmt::Where { binding, .. }
                | Stmt::Aggregate { binding, .. } => {
                    seen_non_param.insert(binding.clone());
                }
                _ => {}
            }
        }
        indep_lookups.sort_by(|a, b| (&a.0, &a.2, &a.1).cmp(&(&b.0, &b.2, &b.1)));
    }

    let mut reads_by_table = Vec::new();
    for (ent, bname) in reads_order {
        if mutated_bindings.contains(&bname) {
            let tbl = table_name(ent);
            let pair = (tbl, bname);
            if !reads_by_table.contains(&pair) {
                reads_by_table.push(pair);
            }
        }
    }

    // Resolve query includes & page binding.
    let mut query_includes: BTreeMap<String, Vec<QueryInclude<'a>>> = BTreeMap::new();
    let mut query_page_binding: Option<String> = None;
    if is_query {
        let page_info = unwrap_page(return_type);
        let mut where_bindings: BTreeSet<String> = BTreeSet::new();
        for st in body {
            if let Stmt::Where {
                binding,
                entity,
                includes,
                ..
            } = st
            {
                where_bindings.insert(binding.clone());
                if !includes.is_empty() {
                    if let Some(ent) = entities.get(entity.as_str()) {
                        let mut resolved_joins = Vec::new();
                        for inc in includes {
                            if let Some(fld) = ent.fields.iter().find(|f| f.name == *inc) {
                                let inner = unwrap_optional(&fld.type_name).unwrap_or(&fld.type_name);
                                if let Some(target) = unwrap_ref(inner) {
                                    let policies: Vec<&'a Policy> = system
                                        .policies
                                        .iter()
                                        .filter(|p| {
                                            p.entity == target
                                                && matches!(
                                                    p.action.as_deref(),
                                                    None | Some("read")
                                                )
                                        })
                                        .collect();
                                    resolved_joins.push(QueryInclude {
                                        field: inc.clone(),
                                        target: target.to_string(),
                                        policies,
                                    });
                                }
                            }
                        }
                        if !resolved_joins.is_empty() {
                            query_includes.insert(binding.clone(), resolved_joins);
                        }
                    }
                }
            }
            if page_info.is_some() {
                if let Stmt::Return { value, .. } = st {
                    if let Expr::Name(n) = value {
                        if where_bindings.contains(n) {
                            query_page_binding = Some(n.clone());
                        }
                    }
                }
            }
        }
    }

    ExecAnalysis {
        name,
        params,
        param_names,
        guarantees,
        idempotency,
        body,
        return_type,
        outcomes,
        is_query,
        bindings,
        lookups,
        constructs,
        mutated_bindings,
        lock_order: indep_lookups,
        principal_param,
        query_includes,
        query_page_binding,
        local_types,
        reads_by_table,
    }
}

fn flatten_and<'a>(expr: &'a Expr, out: &mut Vec<&'a Expr>) {
    if let Expr::Binary(l, op, r) = expr {
        if norm_op(op) == "&&" {
            flatten_and(l, out);
            flatten_and(r, out);
            return;
        }
    }
    out.push(expr);
}

fn flatten_or<'a>(expr: &'a Expr, out: &mut Vec<&'a Expr>) {
    if let Expr::Binary(l, op, r) = expr {
        if norm_op(op) == "||" {
            flatten_or(l, out);
            flatten_or(r, out);
            return;
        }
    }
    out.push(expr);
}

fn is_row_field<'a>(expr: &'a Expr, row_var: &str) -> Option<&'a str> {
    if let Expr::Field(obj, field) = expr {
        if matches!(obj.as_ref(), Expr::Name(n) if n == row_var) {
            return Some(field.as_str());
        }
    }
    None
}

fn emit_where_clause(
    clause: &Expr,
    row_var: &str,
    entity_bindings: &BTreeSet<String>,
    value_names: &BTreeSet<String>,
    fabric_names: &BTreeSet<String>,
    adts: &BTreeMap<String, &Adt>,
    table_alias: &str,
    target: &str,
    or_mode: bool,
) -> Result<String, String> {
    let w = if or_mode { "orWhere" } else { "where" };
    let w_null = if or_mode { "orWhereNull" } else { "whereNull" };
    let w_not_null = if or_mode { "orWhereNotNull" } else { "whereNotNull" };
    let w_raw = if or_mode { "orWhereRaw" } else { "whereRaw" };
    let w_not = if or_mode { "orWhereNot" } else { "whereNot" };

    if let Expr::BoolLit(b) = clause {
        if *b {
            return Ok(if !target.is_empty() || or_mode {
                format!("{target}.{w_raw}(\"TRUE\")")
            } else {
                String::new()
            });
        }
        return Ok(format!("{target}.{w_raw}(\"FALSE\")"));
    }
    if let Expr::Field(inner, meth) = clause {
        if let Some(rf) = is_row_field(inner, row_var) {
            let col = format!("{table_alias}{}", snake_col(rf));
            if meth == "isNone" {
                return Ok(format!("{target}.{w_null}(\"{col}\")"));
            }
            if meth == "isSome" {
                return Ok(format!("{target}.{w_not_null}(\"{col}\")"));
            }
        }
    }
    if let Some(rf) = is_row_field(clause, row_var) {
        let col = format!("{table_alias}{}", snake_col(rf));
        return Ok(format!("{target}.{w}(\"{col}\", \"=\", true)"));
    }
    if let Expr::Unary(op, inner) = clause {
        if norm_op(op) == "!" {
            if let Some(rf) = is_row_field(inner, row_var) {
                let col = format!("{table_alias}{}", snake_col(rf));
                return Ok(format!("{target}.{w}(\"{col}\", \"=\", false)"));
            }
            if let Expr::Field(f_inner, meth) = inner.as_ref() {
                if let Some(rf) = is_row_field(f_inner, row_var) {
                    let col = format!("{table_alias}{}", snake_col(rf));
                    if meth == "isNone" {
                        return Ok(format!("{target}.{w_not_null}(\"{col}\")"));
                    }
                    if meth == "isSome" {
                        return Ok(format!("{target}.{w_null}(\"{col}\")"));
                    }
                }
            }
            let inner_sql = emit_where_clause(
                inner, row_var, entity_bindings, value_names, fabric_names, adts, table_alias, "this", false,
            )?;
            return Ok(format!("{target}.{w_not}(function (this: any) {{ {inner_sql}; }})"));
        }
    }
    if let Expr::Binary(_, op, _) = clause {
        let nop = norm_op(op);
        if nop == "||" {
            let mut arms = Vec::new();
            flatten_or(clause, &mut arms);
            let mut rendered = Vec::new();
            for (idx, arm) in arms.iter().enumerate() {
                rendered.push(emit_where_clause(
                    arm,
                    row_var,
                    entity_bindings,
                    value_names,
                    fabric_names,
                    adts,
                    table_alias,
                    if idx == 0 { "this" } else { "" },
                    idx > 0,
                )?);
            }
            return Ok(format!("{target}.{w}(function (this: any) {{ {}; }})", rendered.join("")));
        }
        if nop == "&&" {
            let mut sub = Vec::new();
            flatten_and(clause, &mut sub);
            let mut rendered = Vec::new();
            for (idx, item) in sub.iter().enumerate() {
                rendered.push(emit_where_clause(
                    item,
                    row_var,
                    entity_bindings,
                    value_names,
                    fabric_names,
                    adts,
                    table_alias,
                    if idx == 0 { "this" } else { "" },
                    false,
                )?);
            }
            return Ok(format!("{target}.{w}(function (this: any) {{ {}; }})", rendered.join("")));
        }
    }
    if let Expr::Call(func, args) = clause {
        if (func == "contains" || func == "starts_with") && args.len() == 2 {
            if let Some(rf) = is_row_field(&args[0], row_var) {
                let col = format!("{table_alias}{}", snake_col(rf));
                let arg_js = constructor_value(&args[1], value_names, entity_bindings, fabric_names, adts)?;
                let escaped = format!("String({arg_js}).replace(/[\\\\%_]/g, \"\\\\$&\")");
                let pattern = if func == "contains" {
                    format!("`%${{{escaped}}}%`")
                } else {
                    format!("`${{{escaped}}}%`")
                };
                return Ok(format!("{target}.{w_raw}(\"{col} ILIKE ? ESCAPE '\\\\'\", [{pattern}])"));
            }
        }
        if func == "in_list" && args.len() == 2 {
            if let Some(rf) = is_row_field(&args[0], row_var) {
                let col = format!("{table_alias}{}", snake_col(rf));
                let list_js = constructor_value(&args[1], value_names, entity_bindings, fabric_names, adts)?;
                let w_in = if or_mode { "orWhereIn" } else { "whereIn" };
                return Ok(format!("{target}.{w_in}(\"{col}\", {list_js})"));
            }
        }
    }
    if let Expr::Binary(left, op, right) = clause {
        if matches!(op.as_str(), "==" | "!=" | "<" | "<=" | ">" | ">=") {
            let l_rf = is_row_field(left, row_var);
            let r_rf = is_row_field(right, row_var);
            if let (Some(lf), Some(rf)) = (l_rf, r_rf) {
                let col_l = format!("{table_alias}{}", snake_col(lf));
                let col_r = format!("{table_alias}{}", snake_col(rf));
                let sql_op = match op.as_str() {
                    "==" => "IS NOT DISTINCT FROM",
                    "!=" => "IS DISTINCT FROM",
                    other => other,
                };
                return Ok(format!(
                    "{target}.{w_raw}({}, [{}, {}])",
                    json_quote(&format!("?? {sql_op} ??")),
                    json_quote(&col_l),
                    json_quote(&col_r)
                ));
            }
            if let Some(lf) = l_rf {
                let col = format!("{table_alias}{}", snake_col(lf));
                let rhs_js = constructor_value(right, value_names, entity_bindings, fabric_names, adts)?;
                if op == "==" && rhs_js == "null" {
                    return Ok(format!("{target}.{w_null}(\"{col}\")"));
                }
                if op == "!=" && rhs_js == "null" {
                    return Ok(format!("{target}.{w_not_null}(\"{col}\")"));
                }
                let sql_op = match op.as_str() {
                    "==" => "=",
                    "!=" => "<>",
                    other => other,
                };
                return Ok(format!("{target}.{w}(\"{col}\", \"{sql_op}\", {rhs_js})"));
            }
            if let Some(rf) = r_rf {
                let col = format!("{table_alias}{}", snake_col(rf));
                let lhs_js = constructor_value(left, value_names, entity_bindings, fabric_names, adts)?;
                if op == "==" && lhs_js == "null" {
                    return Ok(format!("{target}.{w_null}(\"{col}\")"));
                }
                if op == "!=" && lhs_js == "null" {
                    return Ok(format!("{target}.{w_not_null}(\"{col}\")"));
                }
                let sql_op = match op.as_str() {
                    "==" => "=",
                    "!=" => "<>",
                    "<" => ">",
                    "<=" => ">=",
                    ">" => "<",
                    ">=" => "<=",
                    other => other,
                };
                return Ok(format!("{target}.{w}(\"{col}\", \"{sql_op}\", {lhs_js})"));
            }
        }
    }
    Err(format!("unsupported Db.where predicate clause {clause:?}"))
}

fn emit_where_filters(
    pred: &Expr,
    row_var: &str,
    entity_bindings: &BTreeSet<String>,
    value_names: &BTreeSet<String>,
    fabric_names: &BTreeSet<String>,
    adts: &BTreeMap<String, &Adt>,
    table_alias: &str,
) -> Result<String, String> {
    let mut clauses = Vec::new();
    flatten_and(pred, &mut clauses);
    let mut out = String::new();
    for c in clauses {
        let part = emit_where_clause(c, row_var, entity_bindings, value_names, fabric_names, adts, table_alias, "", false)?;
        out.push_str(&part);
    }
    Ok(out)
}

fn join_policy_sql(
    expr: &Expr,
    row_fields: &BTreeMap<&str, &str>,
    actor_fields: &BTreeMap<&str, &str>,
    alias: &str,
    actor: &str,
    enums: &BTreeSet<String>,
) -> Option<(String, Vec<String>)> {
    match expr {
        Expr::NullLit => Some(("NULL".to_string(), Vec::new())),
        Expr::BoolLit(b) => Some((if *b { "TRUE" } else { "FALSE" }.to_string(), Vec::new())),
        Expr::StrLit(s) => Some(("?::text COLLATE \"C\"".to_string(), vec![json_quote(s)])),
        Expr::IntLit(i) if *i >= INT_MIN && *i <= INT_MAX => {
            Some(("?::integer".to_string(), vec![i.to_string()]))
        }
        Expr::Name(n) if enums.contains(n) && n != "actor" && n != "row" => {
            Some(("?::text COLLATE \"C\"".to_string(), vec![json_quote(n)]))
        }
        Expr::Field(obj, field) => {
            if let Expr::Name(on) = obj.as_ref() {
                if on == "row" {
                    let ft = *row_fields.get(field.as_str())?;
                    let col = format!("{alias}.{}", snake_col(field));
                    if matches!(ft, "UUID" | "String" | "Text" | "Email") || unwrap_ref(ft).is_some() || ft.starts_with("Enum") {
                        return Some((format!("??::text COLLATE \"C\""), vec![json_quote(&col)]));
                    }
                    return Some(("??".to_string(), vec![json_quote(&col)]));
                }
                if on == "actor" {
                    let ft = *actor_fields.get(field.as_str())?;
                    let val = format!("({actor}.{field} ?? null)");
                    if ft == "Bool" {
                        return Some(("?::boolean".to_string(), vec![val]));
                    }
                    if ft == "Int" {
                        return Some(("?::integer".to_string(), vec![val]));
                    }
                    if matches!(ft, "UUID" | "String" | "Text" | "Email") || unwrap_ref(ft).is_some() || ft.starts_with("Enum") {
                        return Some(("?::text COLLATE \"C\"".to_string(), vec![val]));
                    }
                    return Some(("?".to_string(), vec![val]));
                }
            }
            None
        }
        Expr::Binary(l, op, r) => {
            let sql_op = match norm_op(op) {
                "&&" => "AND",
                "||" => "OR",
                "==" => "IS NOT DISTINCT FROM",
                "!=" => "IS DISTINCT FROM",
                "<" => "<",
                "<=" => "<=",
                ">" => ">",
                ">=" => ">=",
                _ => return None,
            };
            let (ls, mut la) = join_policy_sql(l, row_fields, actor_fields, alias, actor, enums)?;
            let (rs, ra) = join_policy_sql(r, row_fields, actor_fields, alias, actor, enums)?;
            la.extend(ra);
            Some((format!("({ls} {sql_op} {rs})"), la))
        }
        Expr::Unary(op, inner) if norm_op(op) == "!" => {
            let (s, a) = join_policy_sql(inner, row_fields, actor_fields, alias, actor, enums)?;
            Some((format!("(NOT {s})"), a))
        }
        _ => None,
    }
}

fn aggregate_number(value: &str, type_name: &str) -> String {
    let (head, _) = split_type_head_and_args(type_name);
    let (low, high) = type_bounds(head).unwrap_or((INT_MIN, INT_MAX));
    format!("$aggregateNumber({value}, {low}, {high})")
}

#[allow(clippy::too_many_arguments)]
fn aggregate_predicate_sql(
    expr: &Expr,
    row_var: &str,
    entity_fields: &BTreeMap<&str, &Field>,
    refinements: &BTreeMap<String, Refinement>,
    param_types: &BTreeMap<String, String>,
    local_types: &BTreeMap<String, String>,
    entity_bindings: &BTreeSet<String>,
    enum_names: &BTreeSet<String>,
    fabric_names: &BTreeSet<String>,
    adts: &BTreeMap<String, &Adt>,
) -> Result<(String, Vec<String>), String> {
    if let Expr::Binary(l, op, r) = expr {
        let sql_op = match norm_op(op) {
            "&&" => Some("AND"),
            "||" => Some("OR"),
            "==" => Some("IS NOT DISTINCT FROM"),
            "!=" => Some("IS DISTINCT FROM"),
            "<" => Some("<"),
            "<=" => Some("<="),
            ">" => Some(">"),
            ">=" => Some(">="),
            _ => None,
        };
        if let Some(sop) = sql_op {
            let (ls, mut la) = aggregate_predicate_sql(l, row_var, entity_fields, refinements, param_types, local_types, entity_bindings, enum_names, fabric_names, adts)?;
            let (rs, ra) = aggregate_predicate_sql(r, row_var, entity_fields, refinements, param_types, local_types, entity_bindings, enum_names, fabric_names, adts)?;
            la.extend(ra);
            return Ok((format!("({ls} {sop} {rs})"), la));
        }
    }
    if let Expr::Unary(op, inner) = expr {
        let nop = norm_op(op);
        if nop == "!" || nop == "-" {
            let (s, a) = aggregate_predicate_sql(inner, row_var, entity_fields, refinements, param_types, local_types, entity_bindings, enum_names, fabric_names, adts)?;
            let pfx = if nop == "!" { "NOT " } else { "-" };
            return Ok((format!("({pfx}{s})"), a));
        }
    }
    if let Expr::Field(obj, meth) = expr {
        if meth == "isSome" || meth == "isNone" {
            let (s, a) = aggregate_predicate_sql(obj, row_var, entity_fields, refinements, param_types, local_types, entity_bindings, enum_names, fabric_names, adts)?;
            let kw = if meth == "isSome" { "NOT " } else { "" };
            return Ok((format!("({s} IS {kw}NULL)"), a));
        }
    }
    if matches!(expr, Expr::NullLit) {
        return Ok(("NULL".to_string(), Vec::new()));
    }
    let is_rf = is_row_field(expr, row_var);
    let declared: String = if let Some(rf) = is_rf {
        entity_fields
            .get(rf)
            .map(|f| f.type_name.clone())
            .unwrap_or_else(|| "String".to_string())
    } else {
        match expr {
            Expr::BoolLit(_) => "Bool".to_string(),
            Expr::IntLit(_) => "Int".to_string(),
            Expr::DecimalLit(_) => "Currency".to_string(),
            Expr::StrLit(_) => "String".to_string(),
            Expr::Name(n) => param_types
                .get(n)
                .or_else(|| local_types.get(n))
                .cloned()
                .unwrap_or_else(|| {
                    if enum_names.contains(n) { "Enum" } else { "String" }.to_string()
                }),
            _ => "String".to_string(),
        }
    };
    let unwrapped = unwrap_optional(&declared).unwrap_or(&declared);
    let kind = resolve_base_type(unwrapped, refinements);
    let placeholder = if is_rf.is_some() { "??" } else { "?" };
    let sql = if kind == "Bool" {
        format!("{placeholder}::boolean")
    } else if is_numeric_type(kind) || kind == "Timestamp" {
        if is_rf.is_some() && kind == "Currency" {
            "(?? * 100)".to_string()
        } else if is_rf.is_some() && kind == "Timestamp" {
            "floor(extract(epoch FROM ??) * 1000)".to_string()
        } else {
            format!("{placeholder}::numeric")
        }
    } else {
        format!("{placeholder}::text COLLATE \"C\"")
    };
    let empty_map = BTreeMap::new();
    let empty_lists = BTreeSet::new();
    let mut arg = if let Some(rf) = is_rf {
        json_quote(&snake_col(rf))
    } else if matches!(expr, Expr::IntLit(_) | Expr::DecimalLit(_)) && is_numeric_type(kind) {
        json_quote(&ts_expr(expr, entity_bindings, enum_names, &empty_map, fabric_names, adts, &empty_lists)?)
    } else {
        ts_expr(expr, entity_bindings, enum_names, &empty_map, fabric_names, adts, &empty_lists)?
    };
    if is_rf.is_none() && unwrap_optional(&declared).is_some() {
        arg = format!("({arg} ?? null)");
    }
    Ok((sql, vec![arg]))
}

pub(crate) fn emit_contract_result_construct(ops: &[Stmt]) -> Option<&str> {
    for st in ops {
        if let Stmt::Construct { binding, .. } = st {
            return Some(binding.as_str());
        }
    }
    None
}

fn emit_save_stmt(
    bindings: &[String],
    selected: &ExecAnalysis<'_>,
    money_cols: &BTreeMap<String, Vec<String>>,
    qty_cols: &BTreeMap<String, Vec<String>>,
    ts_cols: &BTreeMap<String, Vec<String>>,
    json_cols: &BTreeMap<String, Vec<String>>,
    pending_mutations: &mut BTreeMap<String, Vec<String>>,
    fabric_lock_keys: &BTreeMap<String, String>,
    entity_bindings: &BTreeSet<String>,
    enum_names: &BTreeSet<String>,
    fabric_names: &BTreeSet<String>,
    adts: &BTreeMap<String, &Adt>,
) -> Result<Vec<String>, String> {
    let mut lines = Vec::new();
    let empty_map = BTreeMap::new();
    let empty_lists = BTreeSet::new();
    for binding in bindings {
        let Some(entity) = selected.bindings.get(binding) else {
            return Err(format!("cannot save unknown binding {binding}"));
        };
        let empty = Vec::new();
        let money = money_cols.get(entity).unwrap_or(&empty);
        let qty = qty_cols.get(entity).unwrap_or(&empty);
        let ts = ts_cols.get(entity).unwrap_or(&empty);
        let jsons = json_cols.get(entity).unwrap_or(&empty);
        if selected.constructs.contains(binding) {
            let mut payload = binding.clone();
            let mut restore = String::new();
            if !money.is_empty() {
                payload = format!("writeMoney({payload}, {})", ts_columns(money));
                restore.push_str(&format!("\n    readMoney({binding}, {});", ts_columns(money)));
            }
            if !qty.is_empty() {
                payload = format!("writeQuantity({payload}, {})", ts_columns(qty));
                restore.push_str(&format!("\n    readQuantity({binding}, {});", ts_columns(qty)));
            }
            if !ts.is_empty() {
                payload = format!("writeTimestamp({payload}, {})", ts_columns(ts));
                restore.push_str(&format!("\n    readTimestamp({binding}, {});", ts_columns(ts)));
            }
            if !jsons.is_empty() {
                payload = format!("writeJson({payload}, {})", ts_columns(jsons));
                restore.push_str(&format!("\n    readJson({binding}, {});", ts_columns(jsons)));
            }
            lines.push(format!(
                "    const [{binding}Row] = await trx(\"{}\").insert({payload}).returning(\"*\");\n    Object.assign({binding}, {binding}Row);{restore}",
                table_name(entity)
            ));
        } else if let Some((_, lk_key, _)) = selected.lookups.get(binding) {
            let muts = pending_mutations.get(binding).cloned().unwrap_or_default();
            if muts.is_empty() {
                continue;
            }
            let mut seen = Vec::new();
            let mut col_pairs = Vec::new();
            for col in muts {
                if !seen.contains(&col) {
                    col_pairs.push(format!("{col}: {binding}.{col}"));
                    seen.push(col);
                }
            }
            let mut changes = format!("{{ {} }}", col_pairs.join(", "));
            let upd_money: Vec<String> = seen.iter().filter(|c| money.contains(c)).cloned().collect();
            if !upd_money.is_empty() {
                changes = format!("writeMoney({changes}, {})", ts_columns(&upd_money));
            }
            let upd_qty: Vec<String> = seen.iter().filter(|c| qty.contains(c)).cloned().collect();
            if !upd_qty.is_empty() {
                changes = format!("writeQuantity({changes}, {})", ts_columns(&upd_qty));
            }
            let upd_ts: Vec<String> = seen.iter().filter(|c| ts.contains(c)).cloned().collect();
            if !upd_ts.is_empty() {
                changes = format!("writeTimestamp({changes}, {})", ts_columns(&upd_ts));
            }
            let upd_json: Vec<String> = seen.iter().filter(|c| jsons.contains(c)).cloned().collect();
            if !upd_json.is_empty() {
                changes = format!("writeJson({changes}, {})", ts_columns(&upd_json));
            }
            let key = match fabric_lock_keys.get(binding) {
                Some(k) => k.clone(),
                None => ts_expr(lk_key, entity_bindings, enum_names, &empty_map, fabric_names, adts, &empty_lists)?,
            };
            lines.push(format!(
                "    await trx(\"{}\").where({{ id: {key} }}).update({changes});",
                table_name(entity)
            ));
            pending_mutations.insert(binding.clone(), Vec::new());
        }
    }
    Ok(lines)
}

fn stmts_def_returns(ops: &[Stmt]) -> bool {
    ops.iter().any(|op| match op {
        Stmt::Return { .. } => true,
        Stmt::If {
            then_body,
            else_body,
            ..
        } if !else_body.is_empty() => stmts_def_returns(then_body) && stmts_def_returns(else_body),
        _ => false,
    })
}

fn stmts_has_aggregate(ops: &[Stmt]) -> bool {
    ops.iter().any(|op| match op {
        Stmt::Aggregate { .. } => true,
        Stmt::If {
            then_body,
            else_body,
            ..
        } => stmts_has_aggregate(then_body) || stmts_has_aggregate(else_body),
        Stmt::For { body, .. } | Stmt::While { body, .. } => stmts_has_aggregate(body),
        _ => false,
    })
}

fn emit_router_body(system: &System, selected: &ExecAnalysis<'_>) -> Result<String, String> {
    let records: BTreeMap<&str, &Record> = system.records.iter().map(|r| (r.name.as_str(), r)).collect();
    let principals: BTreeMap<&str, &Principal> = system.principals.iter().map(|p| (p.name.as_str(), p)).collect();
    let refinements: BTreeMap<String, Refinement> = system.refinements.iter().map(|r| (r.name.clone(), r.clone())).collect();
    let entities_map: BTreeMap<&str, &Entity> = system.entities.iter().map(|e| (e.name.as_str(), e)).collect();
    let record_names: BTreeSet<&str> = records.keys().copied().collect();
    let adts: BTreeMap<String, &Adt> = system.adts.iter().map(|a| (a.name.clone(), a)).collect();
    let adt_names: BTreeSet<&str> = adts.keys().map(String::as_str).collect();
    let fabric_names: BTreeSet<String> = system.fabrics.iter().filter(|f| f.lang != "forge").map(|f| f.name.clone()).collect();
    let mut entity_bindings: BTreeSet<String> = selected.bindings.keys().cloned().collect();
    let mut enum_names: BTreeSet<String> = BTreeSet::new();
    for e in &system.entities {
        for f in &e.fields {
            let (h, _) = split_type_head_and_args(&f.type_name);
            if h == "Enum" {
                for v in field_enum_args(f) {
                    enum_names.insert(v);
                }
            }
        }
    }
    for p in &system.principals {
        for f in &p.fields {
            let (h, _) = split_type_head_and_args(&f.type_name);
            if h == "Enum" {
                for v in field_enum_args(f) {
                    enum_names.insert(v);
                }
            }
        }
    }

    let idempotency = selected.idempotency;
    let exactly_once = !selected.is_query && selected.guarantees.iter().any(|g| g == "ExactlyOnce");
    if exactly_once && idempotency.is_none() {
        return Err("TypeScript ExactlyOnce emission requires idempotency key".to_string());
    }

    let router = router_name(selected.name);
    let execute_fn = format!("{router}Execute");
    let input_iface = format!("{}Input", selected.name);
    let has_aggregates = stmts_has_aggregate(selected.body);

    let mut iface_fields = Vec::new();
    let mut extract_lines = Vec::new();
    let mut validations = Vec::new();
    let param_types: BTreeMap<String, String> = selected
        .params
        .iter()
        .map(|p| (p.name.clone(), p.type_name.clone()))
        .collect();

    for param in selected.params {
        let reject = format!("INVALID_{}", param.name.to_uppercase());
        if let Some(opt_inner) = unwrap_optional(&param.type_name) {
            let is_uuid_opt = opt_inner == "UUID" || unwrap_ref(opt_inner).is_some();
            iface_fields.push(format!("  {}?: {} | null;", param.name, ts_type(opt_inner, Some(&refinements))));
            if is_uuid_opt {
                extract_lines.push(format!(
                    "  const {} = typeof input.{} === \"string\" ? input.{}.toLowerCase() : (input.{} ?? null);",
                    param.name, param.name, param.name, param.name
                ));
            } else {
                extract_lines.push(format!("  const {} = input.{} ?? null;", param.name, param.name));
            }
            for check in scalar_validation(&param.name, opt_inner, &reject, &refinements, has_aggregates)? {
                validations.push(format!("  if ({} !== null) {{\n  {check}\n  }}", param.name));
            }
        } else if let Some((elem_t, bound)) = unwrap_list(&param.type_name) {
            iface_fields.push(format!("  {}: {};", param.name, ts_type(&param.type_name, Some(&refinements))));
            extract_lines.push(format!("  const {} = input.{};", param.name, param.name));
            validations.push(format!(
                "  if (!Array.isArray({}) || {}.length > {bound}) throw new HttpError(400, \"{reject}\");",
                param.name, param.name
            ));
            validations.push(format!("  for (const _item of {}) {{", param.name));
            if let Some(rec) = records.get(elem_t) {
                validations.push(format!("    if (!_item || typeof _item !== \"object\") throw new HttpError(400, \"{reject}\");"));
                for fld in &rec.fields {
                    for check in scalar_validation(&format!("_item.{}", fld.name), &fld.type_name, &reject, &refinements, has_aggregates)? {
                        validations.push(format!("  {check}"));
                    }
                }
            } else {
                for check in scalar_validation("_item", elem_t, &reject, &refinements, has_aggregates)? {
                    validations.push(format!("  {check}"));
                }
            }
            validations.push("  }".to_string());
        } else if let Some(pr) = principals.get(param.type_name.as_str()) {
            iface_fields.push(format!("  {}: {};", param.name, param.type_name));
            extract_lines.push(format!(
                "  const {} = input.{} && typeof input.{} === \"object\" ? {{ ...input.{} }} : input.{};",
                param.name, param.name, param.name, param.name, param.name
            ));
            validations.push(format!(
                "  if (!{} || typeof {} !== \"object\") throw new HttpError(400, \"{reject}\");",
                param.name, param.name
            ));
            for fld in &pr.fields {
                validations.extend(scalar_validation(
                    &format!("{}.{}", param.name, fld.name),
                    &fld.type_name,
                    &reject,
                    &refinements,
                    has_aggregates,
                )?);
                if fld.type_name == "UUID" || unwrap_ref(&fld.type_name).is_some() {
                    validations.push(format!(
                        "  {}.{} = {}.{}.toLowerCase();",
                        param.name, fld.name, param.name, fld.name
                    ));
                }
                let (fh, _) = split_type_head_and_args(&fld.type_name);
                let fargs = field_enum_args(fld);
                if fh == "Enum" && !fargs.is_empty() {
                    let allowed: Vec<String> = fargs.iter().map(|v| py_repr(v)).collect();
                    validations.push(format!(
                        "  if (![{}].includes({}.{})) throw new HttpError(400, \"{reject}\");",
                        allowed.join(", "),
                        param.name,
                        fld.name
                    ));
                }
            }
        } else {
            let is_uuid_p = param.type_name == "UUID" || unwrap_ref(&param.type_name).is_some();
            iface_fields.push(format!("  {}: {};", param.name, ts_type(&param.type_name, Some(&refinements))));
            if is_uuid_p {
                extract_lines.push(format!(
                    "  const {} = typeof input.{} === \"string\" ? input.{}.toLowerCase() : input.{};",
                    param.name, param.name, param.name, param.name
                ));
            } else {
                extract_lines.push(format!("  const {} = input.{};", param.name, param.name));
            }
            validations.extend(scalar_validation(&param.name, &param.type_name, &reject, &refinements, has_aggregates)?);
        }
    }

    let page = unwrap_page(selected.return_type);
    if page.is_some() {
        iface_fields.push("  cursor?: string | null;".to_string());
        iface_fields.push("  limit?: number;".to_string());
    }
    let params_csv = selected.params.iter().map(|p| p.name.as_str()).collect::<Vec<_>>().join(", ");

    let columns_of = |kinds: &[&str], inc_list: bool, inc_rec: bool| -> BTreeMap<String, Vec<String>> {
        let mut out = BTreeMap::new();
        for ent in &system.entities {
            let mut cols = Vec::new();
            for f in &ent.fields {
                let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
                let (h, _) = split_type_head_and_args(inner);
                if kinds.contains(&h) {
                    cols.push(snake_col(&f.name));
                } else if inc_list && unwrap_list(&f.type_name).is_some() {
                    cols.push(snake_col(&f.name));
                } else if inc_rec && (record_names.contains(h) || adt_names.contains(h) || unwrap_map(&f.type_name).is_some()) {
                    cols.push(snake_col(&f.name));
                }
            }
            out.insert(ent.name.clone(), cols);
        }
        out
    };
    let money_cols = columns_of(&["Currency"], false, false);
    let qty_cols = columns_of(&["Quantity"], false, false);
    let ts_cols = columns_of(&["Timestamp"], false, false);
    let json_cols = columns_of(&[], true, true);

    let mut operation_lines = Vec::new();
    let mut clock_needed = uses_clock_now_stmts(selected.body);
    if !clock_needed {
        for joins in selected.query_includes.values() {
            for j in joins {
                if j.policies.iter().any(|p| uses_clock_now_expr(&p.expr)) {
                    clock_needed = true;
                }
            }
        }
    }
    if clock_needed {
        operation_lines.push("    const txNow = Date.now();".to_string());
    }
    if !selected.query_includes.is_empty() {
        operation_lines.push("    const $includes = new WeakMap<object, Record<string, unknown>>();".to_string());
        operation_lines.push("    const $projectRow = (row: any) => {".to_string());
        operation_lines.push("      const included = $includes.get(row);".to_string());
        operation_lines.push("      return included === undefined ? row : { ...row, included };".to_string());
        operation_lines.push("    };".to_string());
        operation_lines.push("    const $project = (value: any) => Array.isArray(value) ? value.map($projectRow) : $projectRow(value);".to_string());
    }

    let mut result_binding = emit_contract_result_construct(selected.body).map(str::to_string);
    let mut value_names: BTreeSet<String> = selected
        .param_names
        .union(&selected.bindings.keys().cloned().collect())
        .cloned()
        .collect();
    let mut entity_list_types: BTreeMap<String, String> = BTreeMap::new();
    let mut pending_mutations: BTreeMap<String, Vec<String>> = BTreeMap::new();

    // Multi-table canonical lock order + alias checks.
    let mut all_mutated_by_table: BTreeMap<String, Vec<String>> = BTreeMap::new();
    if !selected.is_query {
        for (tbl, bname) in &selected.reads_by_table {
            let entry = all_mutated_by_table.entry(tbl.clone()).or_default();
            if !entry.contains(bname) {
                entry.push(bname.clone());
            }
        }
    }
    let mut emitted_early_lookups: BTreeSet<String> = BTreeSet::new();
    let mut fabric_lock_keys: BTreeMap<String, String> = BTreeMap::new();
    let mut early_lock_lines: Vec<String> = Vec::new();
    let mut early_checked_tables: BTreeSet<String> = BTreeSet::new();

    let pk_norm = |entity_name: &str, js_expr: &str| -> String {
        let id_t = entities_map
            .get(entity_name)
            .and_then(|e| e.fields.iter().find(|f| f.name == "id"))
            .map(|f| f.type_name.as_str())
            .unwrap_or("String");
        if id_t == "UUID" || unwrap_ref(id_t).is_some() {
            format!("String({js_expr}).toLowerCase()")
        } else if matches!(id_t, "Int" | "Quantity" | "Currency" | "Timestamp") {
            format!("Number({js_expr})")
        } else {
            format!("String({js_expr})")
        }
    };

    if !selected.is_query && selected.lock_order.len() > 1 {
        let summary: Vec<String> = selected
            .lock_order
            .iter()
            .map(|(t, b, _)| format!("{t}({b})"))
            .collect();
        early_lock_lines.push(format!("    // Canonical lock order: [{}]", summary.join(", ")));

        let mut grouped: Vec<(String, Vec<(String, &str, &Expr, String)>)> = Vec::new();
        let mut g_idx: BTreeMap<String, usize> = BTreeMap::new();
        for (_tbl, bname, _ksrc) in &selected.lock_order {
            let Some(&(ent, key, ref rcode)) = selected.lookups.get(bname) else {
                continue;
            };
            let tbl = table_name(ent);
            let idx = *g_idx.entry(tbl.clone()).or_insert_with(|| {
                let i = grouped.len();
                grouped.push((tbl.clone(), Vec::new()));
                i
            });
            grouped[idx].1.push((bname.clone(), ent, key, rcode.clone()));
        }

        let empty_map = BTreeMap::new();
        let empty_lists = BTreeSet::new();
        for (tbl_name, ops_group) in &grouped {
            let ent_name = ops_group[0].1;
            let id_t = entities_map
                .get(ent_name)
                .and_then(|e| e.fields.iter().find(|f| f.name == "id"))
                .map(|f| f.type_name.as_str())
                .unwrap_or("String");
            let is_num_pk = matches!(id_t, "Int" | "Quantity" | "Currency" | "Timestamp");
            let sort_call = if is_num_pk { ".sort((a, b) => a - b)" } else { ".sort()" };
            let group_mutated: Vec<&str> = ops_group
                .iter()
                .filter(|(b, _, _, _)| selected.mutated_bindings.contains(b))
                .map(|(b, _, _, _)| b.as_str())
                .collect();

            if ops_group.len() == 1 {
                let (b, _, key, rcode) = &ops_group[0];
                emitted_early_lookups.insert(b.clone());
                let key_js = ts_expr(key, &entity_bindings, &enum_names, &empty_map, &fabric_names, &adts, &empty_lists)?;
                early_lock_lines.push(format!("    const {b} = await trx(\"{tbl_name}\").where({{ id: {key_js} }}).forUpdate().first();"));
                early_lock_lines.push(format!("    if (!{b}) throw new HttpError(404, \"{rcode}\");"));
            } else if ops_group.len() == 2 {
                let (b0, _, key0, rcode0) = &ops_group[0];
                let (b1, _, key1, rcode1) = &ops_group[1];
                emitted_early_lookups.insert(b0.clone());
                emitted_early_lookups.insert(b1.clone());
                let mut k0 = ts_expr(key0, &entity_bindings, &enum_names, &empty_map, &fabric_names, &adts, &empty_lists)?;
                if has_fabric_call(key0, &fabric_names) {
                    let kv = format!("_lkKey_{b0}");
                    fabric_lock_keys.insert(b0.clone(), kv.clone());
                    early_lock_lines.push(format!("    const {kv} = {k0};"));
                    k0 = kv;
                }
                let mut k1 = ts_expr(key1, &entity_bindings, &enum_names, &empty_map, &fabric_names, &adts, &empty_lists)?;
                if has_fabric_call(key1, &fabric_names) {
                    let kv = format!("_lkKey_{b1}");
                    fabric_lock_keys.insert(b1.clone(), kv.clone());
                    early_lock_lines.push(format!("    const {kv} = {k1};"));
                    k1 = kv;
                }
                let nk0 = pk_norm(ent_name, &k0);
                let nk1 = pk_norm(ent_name, &k1);
                if group_mutated.len() >= 2 {
                    early_lock_lines.push(format!("    if ({nk0} === {nk1}) throw new HttpError(409, \"ALIASED_ROW_MUTATION\");"));
                    if all_mutated_by_table.get(tbl_name).is_some_and(|v| v.len() == group_mutated.len()) {
                        early_checked_tables.insert(tbl_name.clone());
                    }
                }
                early_lock_lines.extend([
                    format!("    let {b0}: any;"),
                    format!("    let {b1}: any;"),
                    format!("    if ({nk0} <= {nk1}) {{"),
                    format!("      {b0} = await trx(\"{tbl_name}\").where({{ id: {k0} }}).forUpdate().first();"),
                    format!("      {b1} = {nk1} === {nk0}"),
                    format!("        ? ({b0} ? structuredClone({b0}) : {b0})"),
                    format!("        : await trx(\"{tbl_name}\").where({{ id: {k1} }}).forUpdate().first();"),
                    "    } else {".to_string(),
                    format!("      {b1} = await trx(\"{tbl_name}\").where({{ id: {k1} }}).forUpdate().first();"),
                    format!("      {b0} = await trx(\"{tbl_name}\").where({{ id: {k0} }}).forUpdate().first();"),
                    "    }".to_string(),
                    format!("    if (!{b0}) throw new HttpError(404, \"{rcode0}\");"),
                    format!("    if (!{b1}) throw new HttpError(404, \"{rcode1}\");"),
                ]);
            } else {
                let mut key_vars = Vec::new();
                let mut mut_norm_vars = Vec::new();
                for (b, _, key, _) in ops_group {
                    emitted_early_lookups.insert(b.clone());
                    let kv = format!("_lkKey_{b}");
                    let key_js = ts_expr(key, &entity_bindings, &enum_names, &empty_map, &fabric_names, &adts, &empty_lists)?;
                    early_lock_lines.push(format!("    const {kv} = {key_js};"));
                    if selected.mutated_bindings.contains(b) {
                        mut_norm_vars.push(pk_norm(ent_name, &kv));
                    }
                    key_vars.push(kv);
                }
                if mut_norm_vars.len() >= 2 {
                    let seen_var = format!("_seenMut_{tbl_name}");
                    early_lock_lines.push(format!("    const {seen_var} = new Set<any>();"));
                    early_lock_lines.push(format!("    for (const _mk of [{}]) {{", mut_norm_vars.join(", ")));
                    early_lock_lines.push(format!("      if ({seen_var}.has(_mk)) throw new HttpError(409, \"ALIASED_ROW_MUTATION\");"));
                    early_lock_lines.push(format!("      {seen_var}.add(_mk);"));
                    early_lock_lines.push("    }".to_string());
                    if all_mutated_by_table.get(tbl_name).is_some_and(|v| v.len() == mut_norm_vars.len()) {
                        early_checked_tables.insert(tbl_name.clone());
                    }
                }
                let orig_var = format!("_origKeys_{tbl_name}");
                let map_var = format!("_lockedRows_{tbl_name}");
                early_lock_lines.push(format!("    const {orig_var} = new Map<any, any>();"));
                for kv in &key_vars {
                    let nk = pk_norm(ent_name, kv);
                    early_lock_lines.push(format!("    if (!{orig_var}.has({nk})) {orig_var}.set({nk}, {kv});"));
                }
                early_lock_lines.push(format!("    const {map_var} = new Map<any, any>();"));
                early_lock_lines.push(format!("    for (const _nk of [...{orig_var}.keys()]{sort_call}) {{"));
                early_lock_lines.push(format!("      const _row = await trx(\"{tbl_name}\").where({{ id: {orig_var}.get(_nk) }}).forUpdate().first();"));
                early_lock_lines.push(format!("      if (_row) {map_var}.set({}, _row);", pk_norm(ent_name, "_row.id")));
                early_lock_lines.push("    }".to_string());
                for ((b, _, _, rcode), kv) in ops_group.iter().zip(key_vars.iter()) {
                    let raw_var = format!("_raw_{b}");
                    early_lock_lines.push(format!("    const {raw_var} = {map_var}.get({});", pk_norm(ent_name, kv)));
                    early_lock_lines.push(format!("    if (!{raw_var}) throw new HttpError(404, \"{rcode}\");"));
                    early_lock_lines.push(format!("    const {b} = structuredClone({raw_var});"));
                }
            }
            for (b, ent, _, _) in ops_group {
                for (fn_name, cmap) in [
                    ("readMoney", &money_cols),
                    ("readQuantity", &qty_cols),
                    ("readTimestamp", &ts_cols),
                    ("readJson", &json_cols),
                ] {
                    if let Some(cols) = cmap.get(*ent) {
                        if !cols.is_empty() {
                            early_lock_lines.push(format!("    {fn_name}({b}, {});", ts_columns(cols)));
                        }
                    }
                }
            }
        }
    }

    let universal_alias_tables: BTreeSet<String> = all_mutated_by_table
        .iter()
        .filter(|(t, bs)| bs.len() >= 2 && !early_checked_tables.contains(*t))
        .map(|(t, _)| t.clone())
        .collect();
    for utbl in &universal_alias_tables {
        operation_lines.push(format!("    const _seenMutPk_{utbl} = new Set<any>();"));
    }

    let mut early_locks_flushed = false;

    #[allow(clippy::too_many_arguments)]
    fn emit_ops<'a>(
        ops: &'a [Stmt],
        indent: usize,
        selected: &ExecAnalysis<'a>,
        system: &'a System,
        entities_map: &BTreeMap<&'a str, &'a Entity>,
        records: &BTreeMap<&'a str, &'a Record>,
        principals: &BTreeMap<&'a str, &'a Principal>,
        refinements: &BTreeMap<String, Refinement>,
        param_types: &BTreeMap<String, String>,
        entity_bindings: &mut BTreeSet<String>,
        enum_names: &BTreeSet<String>,
        fabric_names: &BTreeSet<String>,
        adts: &BTreeMap<String, &'a Adt>,
        money_cols: &BTreeMap<String, Vec<String>>,
        qty_cols: &BTreeMap<String, Vec<String>>,
        ts_cols: &BTreeMap<String, Vec<String>>,
        json_cols: &BTreeMap<String, Vec<String>>,
        emitted_early_lookups: &BTreeSet<String>,
        early_lock_lines: &[String],
        early_locks_flushed: &mut bool,
        universal_alias_tables: &BTreeSet<String>,
        fabric_lock_keys: &BTreeMap<String, String>,
        value_names: &mut BTreeSet<String>,
        entity_list_types: &mut BTreeMap<String, String>,
        pending_mutations: &mut BTreeMap<String, Vec<String>>,
        result_binding: &mut Option<String>,
        validations: &mut Vec<String>,
        operation_lines: &mut Vec<String>,
        page: Option<(&str, i64)>,
        pk_norm: &dyn Fn(&str, &str) -> String,
    ) -> Result<(), String> {
        let pad = " ".repeat(indent);
        let empty_map: BTreeMap<String, String> = BTreeMap::new();
        for op in ops {
            match op {
                Stmt::Lookup {
                    binding,
                    entity,
                    key,
                    reject,
                    ..
                } => {
                    if emitted_early_lookups.contains(binding) {
                        if !*early_locks_flushed {
                            operation_lines.extend(early_lock_lines.iter().cloned());
                            for eb in emitted_early_lookups {
                                if selected.mutated_bindings.contains(eb) {
                                    let e_ent = selected.bindings.get(eb).map(String::as_str).unwrap_or("");
                                    let e_tbl = table_name(e_ent);
                                    if universal_alias_tables.contains(&e_tbl) {
                                        let epk = pk_norm(e_ent, &format!("{eb}.id"));
                                        operation_lines.push(format!(
                                            "    if (_seenMutPk_{e_tbl}.has({epk})) throw new HttpError(409, \"ALIASED_ROW_MUTATION\");"
                                        ));
                                        operation_lines.push(format!("    _seenMutPk_{e_tbl}.add({epk});"));
                                    }
                                }
                            }
                            *early_locks_flushed = true;
                        }
                        continue;
                    }
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let key_js = ts_expr(key, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    let lock_suffix = if selected.is_query { "" } else { ".forUpdate()" };
                    let rcode = reject.as_deref().unwrap_or("NOT_FOUND");
                    let tbl = table_name(entity);
                    operation_lines.push(format!(
                        "{pad}const {binding} = await trx(\"{tbl}\").where({{ id: {key_js} }}){lock_suffix}.first();"
                    ));
                    operation_lines.push(format!(
                        "{pad}if (!{binding}) throw new HttpError(404, \"{rcode}\");"
                    ));
                    for (fn_name, cmap) in [
                        ("readMoney", money_cols),
                        ("readQuantity", qty_cols),
                        ("readTimestamp", ts_cols),
                        ("readJson", json_cols),
                    ] {
                        if let Some(cols) = cmap.get(entity) {
                            if !cols.is_empty() {
                                operation_lines.push(format!("{pad}{fn_name}({binding}, {});", ts_columns(cols)));
                            }
                        }
                    }
                    if !selected.is_query
                        && selected.mutated_bindings.contains(binding)
                        && universal_alias_tables.contains(&tbl)
                    {
                        let lpk = pk_norm(entity, &format!("{binding}.id"));
                        operation_lines.push(format!(
                            "{pad}if (_seenMutPk_{tbl}.has({lpk})) throw new HttpError(409, \"ALIASED_ROW_MUTATION\");"
                        ));
                        operation_lines.push(format!("{pad}_seenMutPk_{tbl}.add({lpk});"));
                    }
                }
                Stmt::Aggregate {
                    binding,
                    method,
                    entity,
                    row_var,
                    predicate,
                    field,
                    group_by,
                    group_limit,
                    ..
                } => {
                    let ent = entities_map
                        .get(entity.as_str())
                        .ok_or_else(|| format!("unknown aggregate entity {entity}"))?;
                    let ent_fields: BTreeMap<&str, &Field> =
                        ent.fields.iter().map(|f| (f.name.as_str(), f)).collect();
                    let agg_enums: BTreeSet<String> = enum_names
                        .iter()
                        .filter(|e| !param_types.contains_key(*e) && !selected.local_types.contains_key(*e))
                        .cloned()
                        .collect();
                    let (sql, args) = aggregate_predicate_sql(
                        predicate,
                        row_var,
                        &ent_fields,
                        refinements,
                        param_types,
                        &selected.local_types,
                        entity_bindings,
                        &agg_enums,
                        fabric_names,
                        adts,
                    )?;
                    let source = format!(
                        "trx(\"{}\").whereRaw({}, [{}])",
                        table_name(entity),
                        json_quote(&sql),
                        args.join(", ")
                    );
                    let numeric_sql = |m: &str| -> String {
                        if m == "count" {
                            return ".select(trx.raw(\"count(*)::text as count\"))".to_string();
                        }
                        let fnm = field.as_deref().unwrap_or("id");
                        let ft = ent_fields.get(fnm).map(|f| f.type_name.as_str()).unwrap_or("Int");
                        let kind = resolve_base_type(unwrap_optional(ft).unwrap_or(ft), refinements);
                        let val_expr = if kind == "Currency" { "(?? * 100)::bigint" } else { "??::bigint" };
                        let mut agg_expr = format!("{m}({val_expr})");
                        if m == "sum" {
                            agg_expr = format!("coalesce({agg_expr}, 0)");
                        }
                        format!(
                            ".select(trx.raw(\"{agg_expr}::text as {m}\", [{}]))",
                            json_quote(&snake_col(fnm))
                        )
                    };
                    let res_type = selected
                        .local_types
                        .get(binding)
                        .map(String::as_str)
                        .unwrap_or("Int");
                    let raw = format!("$aggregate_{binding}");
                    if let Some(gb) = group_by {
                        let rec_name = unwrap_list(res_type).map(|(n, _)| n).unwrap_or("GroupRow");
                        let rec = records.get(rec_name);
                        let key_t = rec
                            .and_then(|r| r.fields.iter().find(|f| f.name == "key"))
                            .map(|f| f.type_name.as_str())
                            .unwrap_or("String");
                        let cnt_t = rec
                            .and_then(|r| r.fields.iter().find(|f| f.name == "count"))
                            .map(|f| f.type_name.as_str())
                            .unwrap_or("Int");
                        let sum_t = rec
                            .and_then(|r| r.fields.iter().find(|f| f.name == "sum"))
                            .map(|f| f.type_name.as_str())
                            .unwrap_or("Quantity");
                        let key_col = json_quote(&format!("{}.{}", table_name(entity), snake_col(gb)));
                        let key_kind = resolve_base_type(unwrap_optional(key_t).unwrap_or(key_t), refinements);
                        let key_sql = match key_kind {
                            "Currency" => "(?? * 100)::text",
                            "Timestamp" => "floor(extract(epoch FROM ??) * 1000)::text",
                            k if is_numeric_type(k) => "??::text",
                            _ => "??",
                        };
                        let mut key_js = "$row.key".to_string();
                        if type_bounds(key_kind).is_some() {
                            key_js = aggregate_number(&key_js, key_kind);
                            if unwrap_optional(key_t).is_some() {
                                key_js = format!("$row.key === null ? null : {key_js}");
                            }
                        }
                        let lim = group_limit.unwrap_or(100);
                        operation_lines.push(format!(
                            "{pad}const {raw} = await {source}.select(trx.raw(\"{key_sql} as key\", [{key_col}])){}{}.groupBy({key_col}).orderBy({key_col}).limit({lim});",
                            numeric_sql("count"),
                            numeric_sql("sum")
                        ));
                        operation_lines.push(format!(
                            "{pad}const {binding} = {raw}.map(($row: any) => ({{ key: {key_js}, count: {}, sum: {} }}));",
                            aggregate_number("$row.count", cnt_t),
                            aggregate_number("$row.sum", sum_t)
                        ));
                    } else {
                        let val = format!("{raw}.{method}");
                        let mut conv = aggregate_number(&val, unwrap_optional(res_type).unwrap_or(res_type));
                        if method == "min" || method == "max" {
                            conv = format!("{val} === null ? null : {conv}");
                        }
                        operation_lines.push(format!("{pad}const {raw} = await {source}{}.first();", numeric_sql(method)));
                        operation_lines.push(format!("{pad}const {binding} = {conv};"));
                    }
                    value_names.insert(binding.clone());
                }
                Stmt::Where {
                    binding,
                    entity,
                    row_var,
                    predicate,
                    limit,
                    order_by,
                    ..
                } => {
                    let joins = selected.query_includes.get(binding);
                    let tbl = table_name(entity);
                    let base_prefix = if joins.is_some() { "$base." } else { "" };
                    let filters = emit_where_filters(
                        predicate,
                        row_var,
                        entity_bindings,
                        value_names,
                        fabric_names,
                        adts,
                        base_prefix,
                    )?;
                    let mut source = format!("trx(\"{tbl}\")");
                    let mut join_projections = Vec::new();
                    if let Some(join_list) = joins {
                        source = format!("trx({{ $base: \"{tbl}\" }}).select(\"$base.*\")");
                        for (index, join) in join_list.iter().enumerate() {
                            let table_alias = format!("$join{index}");
                            let target = entities_map[join.target.as_str()];
                            let mut on = Vec::new();
                            let mut proj_pols = Vec::new();
                            let mut field_vals = BTreeMap::new();
                            let mut actor_value = String::new();
                            if !join.policies.is_empty() {
                                if let Some((ref actor_name, ref p_type)) = selected.principal_param {
                                    let pr = principals[p_type.as_str()];
                                    let actor_fields: BTreeMap<&str, &str> = pr.fields.iter().map(|f| (f.name.as_str(), f.type_name.as_str())).collect();
                                    let row_fields: BTreeMap<&str, &str> = target.fields.iter().map(|f| (f.name.as_str(), f.type_name.as_str())).collect();
                                    for name in actor_fields.keys() {
                                        field_vals.insert(format!("actor.{name}"), format!("actor.{name}"));
                                    }
                                    for name in row_fields.keys() {
                                        field_vals.insert(format!("row.{name}"), format!("row.{}", snake_col(name)));
                                    }
                                    field_vals.insert("actor".to_string(), "actor".to_string());
                                    field_vals.insert("$readPolicy".to_string(), String::new());
                                    for pol in &join.policies {
                                        if let Some((sql, args)) = join_policy_sql(&pol.expr, &row_fields, &actor_fields, &table_alias, actor_name, enum_names) {
                                            on.push(format!(".andOn(trx.raw({}, [{}]))", json_quote(&sql), args.join(", ")));
                                        } else {
                                            proj_pols.push(*pol);
                                        }
                                    }
                                    if !proj_pols.is_empty() {
                                        let props: Vec<String> = pr
                                            .fields
                                            .iter()
                                            .map(|f| {
                                                let mut v = format!("{actor_name}.{}", f.name);
                                                if unwrap_optional(&f.type_name).is_some() {
                                                    v.push_str(" ?? null");
                                                }
                                                format!("[\"{}\"]: {v}", f.name)
                                            })
                                            .collect();
                                        actor_value = format!("{{ {} }}", props.join(", "));
                                    }
                                }
                            }
                            let fk = format!("\"$base.{}\", \"{table_alias}.id\"", snake_col(&join.field));
                            let join_table = format!("{{ {table_alias}: \"{}\" }}", table_name(&join.target));
                            if !on.is_empty() {
                                source.push_str(&format!(".leftJoin({join_table}, function (this: any) {{ this.on({fk}){}; }})", on.join("")));
                            } else {
                                source.push_str(&format!(".leftJoin({join_table}, {fk})"));
                            }
                            let cols: Vec<(String, String)> = target
                                .fields
                                .iter()
                                .enumerate()
                                .map(|(pos, f)| (snake_col(&f.name), format!("$joined{index}_{pos}")))
                                .collect();
                            let aliases: Vec<String> = cols.iter().map(|(c, a)| format!("{a}: \"{table_alias}.{c}\"")).collect();
                            source.push_str(&format!(".select({{ {} }})", aliases.join(", ")));
                            join_projections.push((cols, proj_pols, field_vals, actor_value));
                        }
                    }
                    let columns: Vec<(String, &str)> = order_by
                        .iter()
                        .map(|(n, d)| (format!("{base_prefix}{}", snake_col(n)), d.as_str()))
                        .collect();
                    let ordering: String = columns
                        .iter()
                        .map(|(c, d)| format!(".orderBy(\"{c}\", \"{d}\")"))
                        .collect();
                    if selected.query_page_binding.as_deref() == Some(binding.as_str()) {
                        let (_, max_lim) = page.unwrap_or((entity, 100));
                        let ent = entities_map[entity.as_str()];
                        let fields_map: BTreeMap<&str, &Field> = ent.fields.iter().map(|f| (f.name.as_str(), f)).collect();
                        let mut order_keys_json = Vec::new();
                        let mut cursor_cols = Vec::new();
                        let mut ts_aliases = Vec::new();
                        for (index, ((name, _), (col, dir))) in order_by.iter().zip(columns.iter()).enumerate() {
                            let fld = fields_map[name.as_str()];
                            let inner = unwrap_optional(&fld.type_name);
                            let base = resolve_base_type(inner.unwrap_or(&fld.type_name), refinements);
                            let nullable = inner.is_some() && name != "id";
                            let kind = if unwrap_ref(base).is_some() { "UUID" } else { base };
                            let mut obj = format!(
                                "{{\"column\": {}, \"direction\": {}, \"nullable\": {nullable}, \"kind\": {}",
                                json_quote(col),
                                json_quote(dir),
                                json_quote(kind)
                            );
                            if base == "Enum" {
                                let vars: Vec<String> = field_enum_args(fld).iter().map(|v| json_quote(v)).collect();
                                obj.push_str(&format!(", \"variants\": [{}]", vars.join(", ")));
                            }
                            obj.push('}');
                            order_keys_json.push(obj);
                            if base == "Timestamp" {
                                let alias = format!("$cursor{index}");
                                let fmt = "to_char(?? AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"') as ??";
                                if joins.is_none() && ts_aliases.is_empty() {
                                    source.push_str(".select(\"*\")");
                                }
                                source.push_str(&format!(
                                    ".select(trx.raw({}, [{}, {}]))",
                                    json_quote(fmt),
                                    json_quote(col),
                                    json_quote(&alias)
                                ));
                                cursor_cols.push(format!("$lastRow.{alias}"));
                                ts_aliases.push(alias);
                            } else {
                                cursor_cols.push(format!("$lastRow.{}", snake_col(name)));
                            }
                        }
                        let lim_val = limit.map(|l| l as i64).unwrap_or(max_lim);
                        validations.push(format!("  const $pageOrder = [{}] as const;", order_keys_json.join(", ")));
                        validations.push("  const $pageCursor = $decodePageCursor(input.cursor, $pageOrder);".to_string());
                        validations.push(format!("  const $limit = $pageLimit(input.limit, {lim_val}, {max_lim});"));
                        operation_lines.push(format!("{pad}const $pageQuery = {source}{filters}{ordering};"));
                        operation_lines.push(format!("{pad}if ($pageCursor) $afterPageCursor($pageQuery, $pageOrder, $pageCursor);"));
                        operation_lines.push(format!("{pad}const {binding} = await $pageQuery.limit($limit + 1);"));
                        operation_lines.push(format!("{pad}let $nextCursor: string | null = null;"));
                        operation_lines.push(format!("{pad}if ({binding}.length > $limit) {{"));
                        operation_lines.push(format!("{pad}  {binding}.pop();"));
                        operation_lines.push(format!("{pad}  const $lastRow = {binding}[$limit - 1];"));
                        operation_lines.push(format!(
                            "{pad}  $nextCursor = Buffer.from(JSON.stringify([{}])).toString(\"base64url\");",
                            cursor_cols.join(", ")
                        ));
                        operation_lines.push(format!("{pad}}}"));
                        if !ts_aliases.is_empty() {
                            let dels: Vec<String> = ts_aliases.iter().map(|a| format!("delete $row.{a};")).collect();
                            operation_lines.push(format!("{pad}for (const $row of {binding}) {{ {} }}", dels.join(" ")));
                        }
                    } else {
                        let lim = limit.unwrap_or(100);
                        operation_lines.push(format!("{pad}const {binding} = await {source}{filters}{ordering}.limit({lim});"));
                    }
                    if let Some(join_list) = joins {
                        operation_lines.push(format!("{pad}for (const $row of {binding}) {{"));
                        operation_lines.push(format!("{pad}  const $joined: Record<string, unknown> = Object.create(null);"));
                        for (index, (join, (cols, proj_pols, field_vals, actor_val))) in join_list.iter().zip(join_projections.iter()).enumerate() {
                            let target_var = format!("$target{index}");
                            let mapped: Vec<String> = cols.iter().map(|(c, a)| format!("[\"{c}\"]: $row.{a}")).collect();
                            operation_lines.push(format!("{pad}  const {target_var} = {{ {} }};", mapped.join(", ")));
                            for (_, a) in cols {
                                operation_lines.push(format!("{pad}  delete $row.{a};"));
                            }
                            let prop = format!("$joined[\"{}\"]", join.field);
                            operation_lines.push(format!("{pad}  {prop} = null;"));
                            operation_lines.push(format!("{pad}  if ({target_var}.id != null) {{"));
                            for (fn_name, cmap) in [
                                ("readMoney", money_cols),
                                ("readQuantity", qty_cols),
                                ("readTimestamp", ts_cols),
                                ("readJson", json_cols),
                            ] {
                                if let Some(cs) = cmap.get(&join.target) {
                                    if !cs.is_empty() {
                                        operation_lines.push(format!("{pad}    {fn_name}({target_var}, {});", ts_columns(cs)));
                                    }
                                }
                            }
                            if !proj_pols.is_empty() {
                                let row_set: BTreeSet<String> = ["row".to_string()].into_iter().collect();
                                let empty_l = BTreeSet::new();
                                let mut conds = Vec::new();
                                for pol in proj_pols {
                                    let e = ts_expr(&pol.expr, &row_set, enum_names, field_vals, fabric_names, adts, &empty_l)?;
                                    conds.push(format!("({e} === true)"));
                                }
                                operation_lines.push(format!(
                                    "{pad}    if (await (async (row: any, actor: any) => {})({target_var}, {actor_val})) {prop} = {target_var};",
                                    conds.join(" && ")
                                ));
                            } else {
                                operation_lines.push(format!("{pad}    {prop} = {target_var};"));
                            }
                            operation_lines.push(format!("{pad}  }}"));
                        }
                        operation_lines.push(format!("{pad}  $includes.set($row, $joined);"));
                        operation_lines.push(format!("{pad}}}"));
                    }
                    let mut ent_cols_ops = Vec::new();
                    for (fn_name, cmap) in [
                        ("readMoney", money_cols),
                        ("readQuantity", qty_cols),
                        ("readTimestamp", ts_cols),
                        ("readJson", json_cols),
                    ] {
                        if let Some(cols) = cmap.get(entity) {
                            if !cols.is_empty() {
                                ent_cols_ops.push(format!("{fn_name}(_row, {});", ts_columns(cols)));
                            }
                        }
                    }
                    if !ent_cols_ops.is_empty() {
                        operation_lines.push(format!("{pad}for (const _row of {binding}) {{"));
                        for l in ent_cols_ops {
                            operation_lines.push(format!("{pad}  {l}"));
                        }
                        operation_lines.push(format!("{pad}}}"));
                    }
                    value_names.insert(binding.clone());
                    entity_list_types.insert(binding.clone(), entity.clone());
                }
                Stmt::Return { value, .. } => {
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let mut body = ts_expr(value, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    if selected.is_query {
                        if !selected.query_includes.is_empty() {
                            body = format!("$project({body})");
                        }
                        if page.is_some() {
                            body = format!("{{ items: {body}, next_cursor: $nextCursor }}");
                        }
                        operation_lines.push(format!("{pad}return {{ status: 200, body: {body} }};"));
                    } else {
                        let rb = format!("_ret_{}", selected.name);
                        operation_lines.push(format!("{pad}const {rb} = {body};"));
                        *result_binding = Some(rb);
                    }
                }
                Stmt::Ensure {
                    condition, reject, ..
                } => {
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let c_js = ts_expr(condition, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    let rcode = reject.as_deref().unwrap_or("INVALID");
                    operation_lines.push(format!("{pad}if (!({c_js})) throw new HttpError(400, \"{rcode}\");"));
                }
                Stmt::Let {
                    binding,
                    type_ref,
                    value,
                    ..
                } => {
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let ann = type_ref
                        .as_ref()
                        .map(|t| format!(": {}", ts_type(t, None)))
                        .unwrap_or_default();
                    let v_js = ts_expr(value, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    operation_lines.push(format!("{pad}let {binding}{ann} = {v_js};"));
                    value_names.insert(binding.clone());
                }
                Stmt::Assign {
                    target, op, value, ..
                } => {
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let v_js = ts_expr(value, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    match target {
                        Expr::Name(nm) => {
                            operation_lines.push(format!("{pad}{nm} {op} {v_js};"));
                        }
                        Expr::Field(obj, fld) => {
                            if let Expr::Name(bn) = obj.as_ref() {
                                if selected.lookups.contains_key(bn) {
                                    pending_mutations
                                        .entry(bn.clone())
                                        .or_default()
                                        .push(snake_col(fld));
                                } else if !selected.constructs.contains(bn) {
                                    return Err(format!("mutation target {bn} has no preceding lookup or construction"));
                                }
                                operation_lines.push(format!("{pad}{bn}.{} {op} {v_js};", snake_col(fld)));
                            }
                        }
                        _ => return Err("non-name mutation target".to_string()),
                    }
                }
                Stmt::If {
                    condition,
                    then_body,
                    else_body,
                    ..
                } => {
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let c_js = ts_expr(condition, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    operation_lines.push(format!("{pad}if ({c_js}) {{"));
                    emit_ops(
                        then_body, indent + 2, selected, system, entities_map, records, principals,
                        refinements, param_types, entity_bindings, enum_names, fabric_names, adts,
                        money_cols, qty_cols, ts_cols, json_cols, emitted_early_lookups, early_lock_lines,
                        early_locks_flushed, universal_alias_tables, fabric_lock_keys, value_names,
                        entity_list_types, pending_mutations, result_binding, validations, operation_lines,
                        page, pk_norm,
                    )?;
                    if !else_body.is_empty() {
                        operation_lines.push(format!("{pad}}} else {{"));
                        emit_ops(
                            else_body, indent + 2, selected, system, entities_map, records, principals,
                            refinements, param_types, entity_bindings, enum_names, fabric_names, adts,
                            money_cols, qty_cols, ts_cols, json_cols, emitted_early_lookups, early_lock_lines,
                            early_locks_flushed, universal_alias_tables, fabric_lock_keys, value_names,
                            entity_list_types, pending_mutations, result_binding, validations, operation_lines,
                            page, pk_norm,
                        )?;
                    }
                    operation_lines.push(format!("{pad}}}"));
                }
                Stmt::For {
                    var, iterable, body, ..
                } => {
                    value_names.insert(var.clone());
                    let mut added_eb = false;
                    if let Expr::Name(it_name) = iterable {
                        if entity_list_types.contains_key(it_name) && !entity_bindings.contains(var) {
                            entity_bindings.insert(var.clone());
                            added_eb = true;
                        }
                    }
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let it_js = ts_expr(iterable, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    operation_lines.push(format!("{pad}for (const {var} of {it_js}) {{"));
                    emit_ops(
                        body, indent + 2, selected, system, entities_map, records, principals,
                        refinements, param_types, entity_bindings, enum_names, fabric_names, adts,
                        money_cols, qty_cols, ts_cols, json_cols, emitted_early_lookups, early_lock_lines,
                        early_locks_flushed, universal_alias_tables, fabric_lock_keys, value_names,
                        entity_list_types, pending_mutations, result_binding, validations, operation_lines,
                        page, pk_norm,
                    )?;
                    operation_lines.push(format!("{pad}}}"));
                    if added_eb {
                        entity_bindings.remove(var);
                    }
                }
                Stmt::While {
                    condition, body, ..
                } => {
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let c_js = ts_expr(condition, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    operation_lines.push(format!("{pad}while ({c_js}) {{"));
                    emit_ops(
                        body, indent + 2, selected, system, entities_map, records, principals,
                        refinements, param_types, entity_bindings, enum_names, fabric_names, adts,
                        money_cols, qty_cols, ts_cols, json_cols, emitted_early_lookups, early_lock_lines,
                        early_locks_flushed, universal_alias_tables, fabric_lock_keys, value_names,
                        entity_list_types, pending_mutations, result_binding, validations, operation_lines,
                        page, pk_norm,
                    )?;
                    operation_lines.push(format!("{pad}}}"));
                }
                Stmt::Construct {
                    binding, fields, ..
                } => {
                    let mut vals = Vec::new();
                    for (fnm, fval, _) in fields {
                        let rendered = constructor_value(fval, value_names, entity_bindings, fabric_names, adts)?;
                        vals.push(format!("{pad}  {}: {rendered}", snake_col(fnm)));
                    }
                    operation_lines.push(format!("{pad}const {binding} = {{\n{}\n{pad}}};", vals.join(",\n")));
                }
                Stmt::Delete { targets, .. } => {
                    for tgt in targets {
                        let b = match tgt {
                            Expr::Name(n) => n.as_str(),
                            _ => return Err("delete target must be binding name".to_string()),
                        };
                        let ent = selected
                            .bindings
                            .get(b)
                            .ok_or_else(|| format!("cannot delete unknown binding '{b}'"))?;
                        operation_lines.push(format!(
                            "{pad}await trx(\"{}\").where({{ id: {b}.id }}).delete();",
                            table_name(ent)
                        ));
                    }
                }
                Stmt::Save { bindings, .. } => {
                    let saved = emit_save_stmt(
                        bindings, selected, money_cols, qty_cols, ts_cols, json_cols,
                        pending_mutations, fabric_lock_keys, entity_bindings, enum_names,
                        fabric_names, adts,
                    )?;
                    operation_lines.extend(saved);
                }
                Stmt::Outcome { name, .. } => {
                    operation_lines.push(format!("{pad}_lxOutcome = {};", json_quote(name)));
                }
                Stmt::Emit { stream, value, .. } => {
                    let is_eo = !selected.is_query
                        && selected.guarantees.iter().any(|g| g == "ExactlyOnce");
                    if !is_eo {
                        return Err("durable emit requires ExactlyOnce with an explicit idempotency key".to_string());
                    }
                    let idem = selected.idempotency.unwrap_or("idempotencyKey");
                    let el_vars: BTreeSet<String> = entity_list_types.keys().cloned().collect();
                    let v_js = ts_expr(value, entity_bindings, enum_names, &empty_map, fabric_names, adts, &el_vars)?;
                    operation_lines.push(format!(
                        "{pad}await trx(\"lx_outbox\").insert({{\n{pad}  event_id: stableEventId({idem}, \"{stream}\"),\n{pad}  contract_name: \"{}\",\n{pad}  idempotency_key: {idem},\n{pad}  effect_name: \"{stream}\",\n{pad}  payload: JSON.stringify({{ eventId: stableEventId({idem}, \"{stream}\"), data: {v_js} }})\n{pad}}});",
                        selected.name
                    ));
                }
                Stmt::Patch { .. } | Stmt::Other { .. } => {}
            }
        }
        let _ = (system, empty_map);
        Ok(())
    }

    emit_ops(
        selected.body,
        4,
        selected,
        system,
        &entities_map,
        &records,
        &principals,
        &refinements,
        &param_types,
        &mut entity_bindings,
        &enum_names,
        &fabric_names,
        &adts,
        &money_cols,
        &qty_cols,
        &ts_cols,
        &json_cols,
        &emitted_early_lookups,
        &early_lock_lines,
        &mut early_locks_flushed,
        &universal_alias_tables,
        &fabric_lock_keys,
        &mut value_names,
        &mut entity_list_types,
        &mut pending_mutations,
        &mut result_binding,
        &mut validations,
        &mut operation_lines,
        page,
        &pk_norm,
    )?;

    let body_expr = if !selected.outcomes.is_empty() {
        operation_lines.insert(
            0,
            format!("    let _lxOutcome: string = {};", json_quote(&selected.outcomes[0])),
        );
        format!(
            "{{ ok: true, outcome: _lxOutcome, result: {} }}",
            result_binding.as_deref().unwrap_or("null")
        )
    } else {
        result_binding.unwrap_or_else(|| "null".to_string())
    };

    let (claim_block, hash_line) = if exactly_once {
        let idem = idempotency.unwrap();
        operation_lines.push(format!(
            "    const result = {{ status: 200, body: {body_expr} }};\n    await trx(\"lx_contract_executions\")\n      .where({{ contract_name: \"{}\", idempotency_key: {idem} }})\n      .update({{ response: JSON.stringify(result.body), http_status: result.status, completed_at: trx.fn.now() }});\n    return result;",
            selected.name
        ));
        let claim = format!(
            "      const [claim] = await trx(\"lx_contract_executions\").insert({{\n        contract_name: \"{}\",\n        idempotency_key: {idem},\n        request_hash: requestHash\n      }}).onConflict([\"contract_name\", \"idempotency_key\"]).ignore().returning(\"*\");\n      if (!claim) {{\n        const prior = await trx(\"lx_contract_executions\")\n          .where({{ contract_name: \"{}\", idempotency_key: {idem} }})\n          .forUpdate().first();\n        if (!prior) throw new HttpError(409, \"IDEMPOTENCY_CLAIM_LOST\");\n        if (prior.request_hash !== requestHash) throw new HttpError(409, \"IDEMPOTENCY_KEY_REUSED\");\n        // A committed claim with no completion means the earlier attempt died\n        // before commit, so its effects rolled back and re-execution is safe.\n        if (prior.completed_at !== null) return {{ status: prior.http_status, body: prior.response }};\n      }}\n",
            selected.name, selected.name
        );
        let hline = format!("  const requestHash = createHash(\"sha256\").update(canonical({{ {params_csv} }})).digest(\"hex\");\n");
        (claim, hline)
    } else {
        if !(selected.is_query && stmts_def_returns(selected.body)) {
            operation_lines.push(format!("    return {{ status: 200, body: {body_expr} }};"));
        }
        (String::new(), String::new())
    };

    let mut advisory_lock_lines = String::new();
    if !selected.is_query {
        let mut touched: BTreeSet<&str> = BTreeSet::new();
        for b in selected.mutated_bindings.iter().chain(selected.constructs.iter()) {
            if let Some(ent) = selected.bindings.get(b) {
                touched.insert(ent.as_str());
            }
        }
        for ent_name in touched {
            if let Some(ent) = entities_map.get(ent_name) {
                let needs_lock = ent.invariants.iter().any(|i| i.scope.as_deref() == Some("pairwise"))
                    || ent.uniques.iter().any(|u| u.where_expr.is_some());
                if needs_lock {
                    let lk = advisory_lock_key(&system.name, ent_name);
                    advisory_lock_lines.push_str(&format!(
                        "    if (typeof (trx as any).raw === \"function\") await (trx as any).raw(\"SELECT pg_advisory_xact_lock(?)\", [{lk}]);\n"
                    ));
                }
            }
        }
    }

    let route_method = if selected.is_query { "get" } else { "post" };
    let catch_block = "  } catch (err) {\n    if (err instanceof HttpError) return res.status(err.status).json({ error: err.code });\n    const pgCode = (err as { code?: unknown } | null)?.code;\n    if (pgCode === \"23505\") return res.status(409).json({ error: \"DUPLICATE_RESOURCE\" });\n    return res.status(500).json({ error: \"TRANSACTION_FAILURE\" });\n  }";
    let route_handler = if !params_csv.is_empty() || page.is_some() {
        let (principal_guard, extract_stmt, input_src) = if let Some((ref pp, _)) = selected.principal_param {
            let non_p: Vec<&str> = selected.params.iter().filter(|p| p.name != *pp).map(|p| p.name.as_str()).collect();
            let non_p_csv = non_p.join(", ");
            let guard = "\n  const _principal = (res.locals as Record<string, unknown>).__skylangPrincipal;\n  if (!_principal) return res.status(401).json({ error: \"UNAUTHORIZED\" });".to_string();
            if selected.is_query {
                (guard, String::new(), format!("{{ ...((req.query ?? {{}}) as Record<string, unknown>), {pp}: _principal }}"))
            } else if !non_p_csv.is_empty() {
                (
                    guard,
                    format!("\n  const {{ {non_p_csv} }} = (req.body ?? {{}}) as Record<string, unknown>;"),
                    format!("{{ {non_p_csv}, {pp}: _principal }}"),
                )
            } else {
                (guard, String::new(), format!("{{ {pp}: _principal }}"))
            }
        } else {
            let es = if selected.is_query {
                String::new()
            } else {
                format!("\n  const {{ {params_csv} }} = req.body ?? {{}};")
            };
            let isrc = if selected.is_query {
                "((req.query ?? {}) as Record<string, unknown>)".to_string()
            } else {
                format!("{{ {params_csv} }}")
            };
            (String::new(), es, isrc)
        };
        format!(
            "export const {router} = Router();\n\n{router}.{route_method}(\"/{}\", async (req, res) => {{{principal_guard}{extract_stmt}\n  try {{\n    const result = await {execute_fn}({input_src} as {input_iface});\n    return res.status(result.status).json(result.body);\n{catch_block}\n}});\n",
            selected.name.to_lowercase()
        )
    } else {
        format!(
            "export const {router} = Router();\n\n{router}.{route_method}(\"/{}\", async (req, res) => {{\n  try {{\n    const result = await {execute_fn}((req.body ?? {{}}) as {input_iface});\n    return res.status(result.status).json(result.body);\n{catch_block}\n}});\n",
            selected.name.to_lowercase()
        )
    };

    Ok(format!(
        "export interface {input_iface} {{\n{}\n}}\n\nexport async function {execute_fn}(input: {input_iface}): Promise<{{ status: number; body: any }}> {{\n{}\n{}\n{hash_line}  return await db.transaction(async (trx: any) => {{\n{advisory_lock_lines}{claim_block}{}\n  }});\n}}\n\n{route_handler}",
        iface_fields.join("\n"),
        extract_lines.join("\n"),
        validations.join("\n"),
        operation_lines.join("\n")
    ))
}

// ---------- Seams ----------

fn ts_seam_expr(
    expr: &Expr,
    member_vars: &BTreeSet<String>,
    local_vars: &BTreeSet<String>,
    fabric_names: &BTreeSet<String>,
    adts: &BTreeMap<String, &Adt>,
) -> Result<String, String> {
    match expr {
        Expr::Name(n) => {
            if local_vars.contains(n) {
                Ok(n.clone())
            } else if member_vars.contains(n) {
                Ok(format!("this.{n}"))
            } else {
                Ok(n.clone())
            }
        }
        Expr::BoolLit(b) => Ok(if *b { "true" } else { "false" }.to_string()),
        Expr::NullLit => Ok("null".to_string()),
        Expr::StrLit(s) => Ok(py_repr(s)),
        Expr::DecimalLit(d) => Ok(decimal_to_minor_units(d).to_string()),
        Expr::IntLit(i) => Ok(i.to_string()),
        Expr::Unary(op, inner) => {
            let nop = norm_op(op);
            let s = ts_seam_expr(inner, member_vars, local_vars, fabric_names, adts)?;
            if nop == "-" { Ok(format!("(-{s})")) } else { Ok(format!("(!{s})")) }
        }
        Expr::Field(obj, fld) => {
            if let Expr::Name(on) = obj.as_ref() {
                if local_vars.contains(on) {
                    return Ok(format!("{on}.{fld}"));
                }
            }
            let s = ts_seam_expr(obj, member_vars, local_vars, fabric_names, adts)?;
            Ok(format!("{s}.{}", snake_col(fld)))
        }
        Expr::Binary(l, op, r) => {
            let ls = ts_seam_expr(l, member_vars, local_vars, fabric_names, adts)?;
            let rs = ts_seam_expr(r, member_vars, local_vars, fabric_names, adts)?;
            let nop = norm_op(op);
            if nop == "==>" {
                return Ok(format!("((!({ls})) || ({rs}))"));
            }
            let ts_op = match nop {
                "==" => "===",
                "!=" => "!==",
                other => other,
            };
            let rendered = format!("({ls} {ts_op} {rs})");
            if nop == "/" {
                Ok(format!("Math.trunc{rendered}"))
            } else {
                Ok(rendered)
            }
        }
        Expr::Call(func, args) => {
            if func == "UUID.generate" {
                return Ok("randomUUID()".to_string());
            }
            if func == "distinct" && args.len() >= 2 {
                let rendered: Vec<String> = args
                    .iter()
                    .map(|a| ts_seam_expr(a, member_vars, local_vars, fabric_names, adts))
                    .collect::<Result<_, _>>()?;
                if rendered.len() == 2 {
                    return Ok(format!("({} !== {})", rendered[0], rendered[1]));
                }
                let ps: Vec<String> = (0..rendered.len()).map(|i| format!("_d{i}: any")).collect();
                let mut cs = Vec::new();
                for i in 0..rendered.len() {
                    for j in (i + 1)..rendered.len() {
                        cs.push(format!("(_d{i} !== _d{j})"));
                    }
                }
                return Ok(format!("(({}) => ({}))({})", ps.join(", "), cs.join(" && "), rendered.join(", ")));
            }
            for adt in adts.values() {
                if let Some((vname, vfields)) = adt.variants.iter().find(|(vn, _)| vn == func) {
                    let mut parts = vec![format!("tag: \"{vname}\"")];
                    for (fld, arg) in vfields.iter().zip(args.iter()) {
                        let av = ts_seam_expr(arg, member_vars, local_vars, fabric_names, adts)?;
                        parts.push(format!("{}: {av}", fld.name));
                    }
                    return Ok(format!("({{ {} }})", parts.join(", ")));
                }
            }
            if func.contains('.') {
                let rendered: Vec<String> = args
                    .iter()
                    .map(|a| ts_seam_expr(a, member_vars, local_vars, fabric_names, adts))
                    .collect::<Result<_, _>>()?;
                return Ok(ts_foreign_call(func, &rendered.join(", "), fabric_names));
            }
            Err(format!("unsupported seam call {func}"))
        }
        other => Err(format!("unsupported seam expression {other:?}")),
    }
}

fn ts_seam_stmt(
    stmt: &SeamStmt,
    member_vars: &BTreeSet<String>,
    indent: usize,
    local_vars: &mut BTreeSet<String>,
    fabric_names: &BTreeSet<String>,
    bound_stitch: Option<&Stitch>,
    adts: &BTreeMap<String, &Adt>,
) -> Result<String, String> {
    let sp = " ".repeat(indent);
    match stmt {
        SeamStmt::Ensure {
            condition, reject, ..
        } => {
            let c = ts_seam_expr(condition, member_vars, local_vars, fabric_names, adts)?;
            Ok(format!("{sp}if (!({c})) throw new HttpError(400, \"{reject}\");"))
        }
        SeamStmt::Let { binding, value, .. } => {
            let v = ts_seam_expr(value, member_vars, local_vars, fabric_names, adts)?;
            local_vars.insert(binding.clone());
            Ok(format!("{sp}let {binding} = {v};"))
        }
        SeamStmt::Assign {
            target, op, value, ..
        } => {
            let v = ts_seam_expr(value, member_vars, local_vars, fabric_names, adts)?;
            let pfx = if member_vars.contains(target) && !local_vars.contains(target) {
                "this."
            } else {
                ""
            };
            Ok(format!("{sp}{pfx}{target} {op} {v};"))
        }
        SeamStmt::While {
            condition, body, ..
        } => {
            let c = ts_seam_expr(condition, member_vars, local_vars, fabric_names, adts)?;
            let mut inner_l = local_vars.clone();
            let mut blines = Vec::new();
            for s in body {
                blines.push(ts_seam_stmt(s, member_vars, indent + 4, &mut inner_l, fabric_names, bound_stitch, adts)?);
            }
            Ok(format!("{sp}while ({c}) {{\n{}\n{sp}}}", blines.join("\n")))
        }
        SeamStmt::If {
            condition,
            then_body,
            else_body,
            ..
        } => {
            let c = ts_seam_expr(condition, member_vars, local_vars, fabric_names, adts)?;
            let mut tl = local_vars.clone();
            let mut tlines = Vec::new();
            for s in then_body {
                tlines.push(ts_seam_stmt(s, member_vars, indent + 4, &mut tl, fabric_names, bound_stitch, adts)?);
            }
            let mut out = format!("{sp}if ({c}) {{\n{}\n{sp}}}", tlines.join("\n"));
            if !else_body.is_empty() {
                let mut el = local_vars.clone();
                let mut elines = Vec::new();
                for s in else_body {
                    elines.push(ts_seam_stmt(s, member_vars, indent + 4, &mut el, fabric_names, bound_stitch, adts)?);
                }
                out.push_str(&format!(" else {{\n{}\n{sp}}}", elines.join("\n")));
            }
            Ok(out)
        }
        SeamStmt::Match { subject, arms, .. } => {
            let subj = ts_seam_expr(subject, member_vars, local_vars, fabric_names, adts)?;
            let items: BTreeMap<&str, &[Param]> = bound_stitch
                .map(|st| st.items.iter().map(|(n, ps)| (n.as_str(), ps.as_slice())).collect())
                .unwrap_or_default();
            let mut lines = vec![format!("{sp}switch ({subj}.type) {{")];
            let mut has_wild = false;
            for arm in arms {
                let mut al = local_vars.clone();
                if arm.pattern_kind == "wildcard" {
                    has_wild = true;
                    let mut ab = Vec::new();
                    for s in &arm.body {
                        ab.push(ts_seam_stmt(s, member_vars, indent + 4, &mut al, fabric_names, bound_stitch, adts)?);
                    }
                    lines.push(format!("{sp}  default: {{\n{}\n{sp}    break;\n{sp}  }}", ab.join("\n")));
                } else {
                    let vname = arm.name.as_deref().unwrap_or("");
                    let mut ab = Vec::new();
                    if let Some(ps) = items.get(vname) {
                        for (bname, pdef) in arm.bindings.iter().zip(ps.iter()) {
                            al.insert(bname.clone());
                            ab.push(format!("{sp}    const {bname} = {subj}.{};", pdef.name));
                        }
                    }
                    for s in &arm.body {
                        ab.push(ts_seam_stmt(s, member_vars, indent + 4, &mut al, fabric_names, bound_stitch, adts)?);
                    }
                    lines.push(format!("{sp}  case \"{vname}\": {{\n{}\n{sp}    break;\n{sp}  }}", ab.join("\n")));
                }
            }
            if !has_wild {
                let exh = if items.len() != 1 {
                    format!("{sp}    const _exhaustive: never = {subj};\n")
                } else {
                    String::new()
                };
                lines.push(format!("{sp}  default: {{\n{exh}{sp}    throw new HttpError(400, \"UNKNOWN_STITCH_EVENT\");\n{sp}  }}"));
            }
            lines.push(format!("{sp}}}"));
            Ok(lines.join("\n"))
        }
        SeamStmt::Invoke { contract, args, .. } => {
            let mut a_list = Vec::new();
            for (n, v) in args {
                let rendered = ts_seam_expr(v, member_vars, local_vars, fabric_names, adts)?;
                a_list.push(format!("{n}: {rendered}"));
            }
            Ok(format!("{sp}await {}Execute({{ {} }});", router_name(contract), a_list.join(", ")))
        }
    }
}

fn emit_seam_decl(
    seam: &Seam,
    stitches: &BTreeMap<&str, &Stitch>,
    fabric_names: &BTreeSet<String>,
    adts: &BTreeMap<String, &Adt>,
) -> Result<String, String> {
    let member_vars: BTreeSet<String> = seam.params.iter().map(|p| p.name.clone()).collect();
    let ctor_str: String = seam
        .params
        .iter()
        .map(|p| format!("public {}: {}", p.name, ts_type(&p.type_name, None)))
        .collect::<Vec<_>>()
        .join(", ");
    let bound_stitch = seam.binds.as_deref().and_then(|b| stitches.get(b).copied());
    let mut run_locals = BTreeSet::new();
    let mut body_lines = Vec::new();
    for s in &seam.body {
        body_lines.push(ts_seam_stmt(s, &member_vars, 4, &mut run_locals, fabric_names, bound_stitch, adts)?);
    }
    let binds_str = seam.binds.as_deref().map(|b| format!(" // binds {b}")).unwrap_or_default();
    let mut extra_methods = String::new();
    let mut runner_cls = String::new();
    if let Some(ref stitch_type) = seam.binds {
        let sp = seam.stitch_param.as_deref().unwrap_or("event");
        let mut d_locals: BTreeSet<String> = [sp.to_string()].into_iter().collect();
        let mut d_lines = Vec::new();
        for s in &seam.on_stitch_body {
            d_lines.push(ts_seam_stmt(s, &member_vars, 4, &mut d_locals, fabric_names, bound_stitch, adts)?);
        }
        let d_body = if d_lines.is_empty() {
            "    await this.run();".to_string()
        } else {
            d_lines.join("\n")
        };
        extra_methods = format!("\n  public async dispatch({sp}: {stitch_type}): Promise<void> {{\n{d_body}\n  }}");
        let pnames = seam.params.iter().map(|p| p.name.as_str()).collect::<Vec<_>>().join(", ");
        runner_cls = format!(
            "\nexport class {}Runner {{\n  private listeners: Array<(event: {stitch_type}) => void> = [];\n  public readonly seam: {};\n\n  constructor({ctor_str}) {{\n    this.seam = new {}({pnames});\n  }}\n\n  public subscribe(listener: (event: {stitch_type}) => void): () => void {{\n    this.listeners.push(listener);\n    return () => {{\n      this.listeners = this.listeners.filter((fn) => fn !== listener);\n    }};\n  }}\n\n  public async send(event: {stitch_type}): Promise<void> {{\n    await this.seam.dispatch(event);\n    for (const listener of this.listeners) listener(event);\n  }}\n}}\n",
            seam.name, seam.name, seam.name
        );
    }
    Ok(format!(
        "export class {} {{{binds_str}\n  constructor({ctor_str}) {{}}\n\n  public async run(): Promise<void> {{\n{}\n  }}{extra_methods}\n}}\n{runner_cls}",
        seam.name,
        body_lines.join("\n")
    ))
}

// ---------- Workflows ----------

fn wf_has_call_steps(steps: &[WorkflowStep]) -> bool {
    steps.iter().any(|st| match st {
        WorkflowStep::Call { .. } => true,
        WorkflowStep::If {
            then_steps,
            else_steps,
            ..
        } => wf_has_call_steps(then_steps) || wf_has_call_steps(else_steps),
        _ => false,
    })
}

fn emit_workflow_decl(
    wf: &WorkflowDecl,
    refinements: &BTreeMap<String, Refinement>,
    adts: &BTreeMap<String, &Adt>,
    fn_sigs: &BTreeMap<&str, &crate::ast::FnSig>,
) -> Result<String, String> {
    let fn_name = format!("run{}Workflow", wf.name);
    let input_iface = format!("{}WorkflowInput", wf.name);
    let fields_str: String = wf
        .params
        .iter()
        .map(|p| format!("{}: {}", p.name, ts_type(&p.type_name, Some(refinements))))
        .collect::<Vec<_>>()
        .join("; ");
    let has_calls = wf_has_call_steps(&wf.steps);
    let mut name_map: BTreeMap<String, String> = BTreeMap::new();
    let extract = if has_calls {
        for p in &wf.params {
            name_map.insert(p.name.clone(), format!("input.{}", p.name));
        }
        name_map.insert("Clock.now".to_string(), "Date.now()".to_string());
        String::new()
    } else {
        wf.params
            .iter()
            .map(|p| format!("  const {} = input.{};", p.name, p.name))
            .collect::<Vec<_>>()
            .join("\n")
    };
    let mut step_lines = vec!["  const runId = opts?.runId || randomUUID();".to_string()];
    if has_calls {
        step_lines.push("  await db('lx_workflow_runs').insert({".to_string());
        step_lines.push(format!("    run_id: runId, workflow_name: {}, input_json: JSON.stringify(input), status: 'running',", json_quote(&wf.name)));
        step_lines.push("  }).onConflict('run_id').ignore();".to_string());
        step_lines.push("  return _withWorkflowLease(runId, opts?.claimedBy, async () => {".to_string());
    }
    let lease_body = step_lines.len();
    step_lines.push("  const existingRun = await db('lx_workflow_runs').where({ run_id: runId }).first();".to_string());
    if has_calls {
        step_lines.push(format!("  if (existingRun.workflow_name !== {}) throw new HttpError(409, 'WORKFLOW_RUN_MISMATCH');", json_quote(&wf.name)));
    }
    step_lines.extend([
        "  if (existingRun && existingRun.status === 'completed') {".to_string(),
        "    const cSteps = typeof existingRun.completed_steps === 'string' ? JSON.parse(existingRun.completed_steps) : (existingRun.completed_steps || []);".to_string(),
        "    const cOuts = typeof existingRun.outcomes === 'string' ? JSON.parse(existingRun.outcomes) : (existingRun.outcomes || {});".to_string(),
        "    return { ok: true, runId, status: 'completed', completedSteps: cSteps, outcomes: cOuts };".to_string(),
        "  }".to_string(),
    ]);
    if has_calls {
        step_lines.extend([
            "  if (existingRun.status === 'failed' || existingRun.status === 'compensated') {".to_string(),
            "    throw new HttpError(409, existingRun.error_code || 'WORKFLOW_FAILED');".to_string(),
            "  }".to_string(),
            "  input = typeof existingRun.input_json === 'string' ? JSON.parse(existingRun.input_json) : existingRun.input_json;".to_string(),
            "  const stepResults = _workflowStepResults(existingRun);".to_string(),
        ]);
    } else {
        step_lines.extend([
            "  if (!existingRun) {".to_string(),
            "    await db('lx_workflow_runs').insert({".to_string(),
            "      run_id: runId,".to_string(),
            format!("      workflow_name: {},", json_quote(&wf.name)),
            "      input_json: JSON.stringify(input),".to_string(),
            "      status: 'running',".to_string(),
            "      completed_steps: JSON.stringify([]),".to_string(),
            "      outcomes: JSON.stringify({}),".to_string(),
            "    });".to_string(),
            "  } else {".to_string(),
            "    await db('lx_workflow_runs').where({ run_id: runId }).update({ status: 'running', error_code: null, updated_at: db.fn.now() });".to_string(),
            "  }".to_string(),
        ]);
    }
    step_lines.extend([
        "  const compensations: Array<{ stepIndex: number; fn: () => Promise<void> }> = [];".to_string(),
        "  const completedSteps: string[] = [];".to_string(),
        "  const outcomes: Record<string, string> = {};".to_string(),
        "  try {".to_string(),
    ]);

    let mut step_counter = 0usize;
    let empty_s = BTreeSet::new();
    let emit_steps = |steps: &[WorkflowStep],
                      pad: &str,
                      step_lines: &mut Vec<String>,
                      step_counter: &mut usize,
                      name_map: &mut BTreeMap<String, String>|
     -> Result<(), String> {
        fn rec(
            steps: &[WorkflowStep],
            pad: &str,
            step_lines: &mut Vec<String>,
            step_counter: &mut usize,
            name_map: &mut BTreeMap<String, String>,
            refinements: &BTreeMap<String, Refinement>,
            adts: &BTreeMap<String, &Adt>,
            fn_sigs: &BTreeMap<&str, &crate::ast::FnSig>,
            empty_s: &BTreeSet<String>,
        ) -> Result<(), String> {
            for st in steps {
                match st {
                    WorkflowStep::If {
                        condition,
                        then_steps,
                        else_steps,
                        ..
                    } => {
                        let c = ts_expr(condition, empty_s, empty_s, name_map, empty_s, adts, empty_s)?;
                        step_lines.push(format!("{pad}if ({c}) {{"));
                        let inner_pad = format!("{pad}  ");
                        rec(then_steps, &inner_pad, step_lines, step_counter, name_map, refinements, adts, fn_sigs, empty_s)?;
                        if !else_steps.is_empty() {
                            step_lines.push(format!("{pad}}} else {{"));
                            rec(else_steps, &inner_pad, step_lines, step_counter, name_map, refinements, adts, fn_sigs, empty_s)?;
                        }
                        step_lines.push(format!("{pad}}}"));
                    }
                    WorkflowStep::Call {
                        name,
                        function,
                        args,
                        result,
                        retries,
                        timeout_ms,
                        compensate_contract,
                        compensate_args,
                        ..
                    } => {
                        let idx = *step_counter;
                        *step_counter += 1;
                        let res_var = format!("_stepRes_{idx}");
                        let ex_var = format!("_existingStep_{idx}");
                        let sname = json_quote(name);
                        let by_name: BTreeMap<&str, &Expr> = args.iter().map(|(k, v)| (k.as_str(), v)).collect();
                        let sig = fn_sigs.get(function.as_str()).ok_or_else(|| format!("unknown workflow call {function}"))?;
                        let mut a_js = Vec::new();
                        for p in &sig.params {
                            let e = by_name.get(p.name.as_str()).ok_or_else(|| format!("missing arg {}", p.name))?;
                            a_js.push(ts_expr(e, empty_s, empty_s, name_map, empty_s, adts, empty_s)?);
                        }
                        let mut opts = format!("idempotencyKey: existingRun.run_id + ':' + {sname}");
                        if let Some(t) = timeout_ms {
                            opts.push_str(&format!(", timeoutMs: {t}"));
                        }
                        let ffn = function.replace('.', "_");
                        step_lines.push(format!("{pad}const {ex_var} = Object.hasOwn(stepResults, {sname});"));
                        step_lines.push(format!("{pad}let {res_var} = stepResults[{sname}] as {};", ts_type(&sig.return_type, Some(refinements))));
                        step_lines.push(format!("{pad}if (!{ex_var}) {{"));
                        step_lines.push(format!("{pad}  const _callArgs = [{}] as const;", a_js.join(", ")));
                        step_lines.push(format!("{pad}  const result = await _retryWorkflowFabric({retries}, () => _fabric_{ffn}(..._callArgs, {{ {opts} }}));"));
                        step_lines.push(format!("{pad}  {res_var} = await _checkpointWorkflowCall(runId, {idx}, {sname}, result, completedSteps, outcomes);"));
                        step_lines.push(format!("{pad}}}"));
                        step_lines.push(format!("{pad}completedSteps.push({sname});"));
                        if let Some(rname) = result {
                            name_map.insert(rname.clone(), res_var);
                        }
                        if let Some(cc) = compensate_contract {
                            let mut cargs = Vec::new();
                            for (k, v) in compensate_args {
                                cargs.push(format!("{k}: {}", ts_expr(v, empty_s, empty_s, name_map, empty_s, adts, empty_s)?));
                            }
                            step_lines.push(format!(
                                "{pad}compensations.push({{ stepIndex: {idx}, fn: async () => {{ await {}Execute({{ {} }}); }} }});",
                                router_name(cc),
                                cargs.join(", ")
                            ));
                        }
                        step_lines.push(format!("{pad}if (!{ex_var} && opts?.crashAfterStep === {sname}) throw new HttpError(503, 'WORKFLOW_CRASH_SIMULATED');"));
                    }
                    WorkflowStep::Invoke {
                        name,
                        contract,
                        args,
                        compensate_contract,
                        compensate_args,
                        outcome_routes,
                        ..
                    } => {
                        let idx = *step_counter;
                        *step_counter += 1;
                        let res_var = format!("_stepRes_{idx}");
                        let ex_var = format!("_existingStep_{idx}");
                        let out_var = format!("_stepOutcome_{idx}");
                        let mut a_js = Vec::new();
                        for (k, v) in args {
                            a_js.push(format!("{k}: {}", ts_expr(v, empty_s, empty_s, name_map, empty_s, adts, empty_s)?));
                        }
                        let sname_r = py_repr(name);
                        step_lines.extend([
                            format!("{pad}const {ex_var} = await db('lx_workflow_steps').where({{ run_id: runId, step_index: {idx} }}).first();"),
                            format!("{pad}let {out_var}: string | null = null;"),
                            format!("{pad}if ({ex_var} && {ex_var}.status === 'completed') {{"),
                            format!("{pad}  {out_var} = {ex_var}.outcome ? String({ex_var}.outcome) : null;"),
                            format!("{pad}  completedSteps.push({sname_r});"),
                            format!("{pad}  if ({out_var}) outcomes[{sname_r}] = {out_var};"),
                            format!("{pad}}} else {{"),
                            format!("{pad}  const {res_var} = await {}Execute({{ {} }});", router_name(contract), a_js.join(", ")),
                            format!("{pad}  {out_var} = {res_var}?.body?.outcome ? String({res_var}.body.outcome) : null;"),
                            format!("{pad}  if ({ex_var}) {{"),
                            format!("{pad}    await db('lx_workflow_steps').where({{ run_id: runId, step_index: {idx} }}).update({{ status: 'completed', outcome: {out_var}, error_code: null, updated_at: db.fn.now() }});"),
                            format!("{pad}  }} else {{"),
                            format!("{pad}    await db('lx_workflow_steps').insert({{ run_id: runId, step_index: {idx}, step_name: {sname_r}, status: 'completed', outcome: {out_var} }});"),
                            format!("{pad}  }}"),
                            format!("{pad}  completedSteps.push({sname_r});"),
                            format!("{pad}  if ({out_var}) outcomes[{sname_r}] = {out_var};"),
                            format!("{pad}  await db('lx_workflow_runs').where({{ run_id: runId }}).update({{ completed_steps: JSON.stringify(completedSteps), outcomes: JSON.stringify(outcomes), updated_at: db.fn.now() }});"),
                            format!("{pad}}}"),
                        ]);
                        if let Some(cc) = compensate_contract {
                            let mut cargs = Vec::new();
                            for (k, v) in compensate_args {
                                cargs.push(format!("{k}: {}", ts_expr(v, empty_s, empty_s, name_map, empty_s, adts, empty_s)?));
                            }
                            step_lines.push(format!(
                                "{pad}compensations.push({{ stepIndex: {idx}, fn: async () => {{ await {}Execute({{ {} }}); }} }});",
                                router_name(cc),
                                cargs.join(", ")
                            ));
                        }
                        step_lines.push(format!("{pad}if (!{ex_var} && opts?.crashAfterStep === {}) throw new HttpError(503, 'WORKFLOW_CRASH_SIMULATED');", json_quote(name)));
                        if !outcome_routes.is_empty() {
                            let r_idx = 1000 + idx;
                            let rex_var = format!("_existingRoute_{idx}");
                            step_lines.extend([
                                format!("{pad}const {rex_var} = await db('lx_workflow_steps').where({{ run_id: runId, step_index: {r_idx} }}).first();"),
                                format!("{pad}if ({rex_var} && {rex_var}.status === 'completed') {{"),
                                format!("{pad}  if ({out_var}) completedSteps.push({sname_r} + ':' + {out_var});"),
                                format!("{pad}}} else {{"),
                                format!("{pad}  switch ({out_var}) {{"),
                            ]);
                            for rt in outcome_routes {
                                let mut r_args = Vec::new();
                                for (k, v) in &rt.args {
                                    r_args.push(format!("{k}: {}", ts_expr(v, empty_s, empty_s, name_map, empty_s, adts, empty_s)?));
                                }
                                let rname_r = py_repr(&format!("{name}:route"));
                                let rkey_r = py_repr(&format!("{name}:{}", rt.outcome));
                                step_lines.extend([
                                    format!("{pad}    case {}: {{", json_quote(&rt.outcome)),
                                    format!("{pad}      await {}Execute({{ {} }});", router_name(&rt.contract), r_args.join(", ")),
                                    format!("{pad}      if ({rex_var}) {{"),
                                    format!("{pad}        await db('lx_workflow_steps').where({{ run_id: runId, step_index: {r_idx} }}).update({{ status: 'completed', outcome: {out_var}, error_code: null, updated_at: db.fn.now() }});"),
                                    format!("{pad}      }} else {{"),
                                    format!("{pad}        await db('lx_workflow_steps').insert({{ run_id: runId, step_index: {r_idx}, step_name: {rname_r}, status: 'completed', outcome: {out_var} }});"),
                                    format!("{pad}      }}"),
                                    format!("{pad}      completedSteps.push({rkey_r});"),
                                    format!("{pad}      await db('lx_workflow_runs').where({{ run_id: runId }}).update({{ completed_steps: JSON.stringify(completedSteps), outcomes: JSON.stringify(outcomes), updated_at: db.fn.now() }});"),
                                    format!("{pad}      break;"),
                                    format!("{pad}    }}"),
                                ]);
                            }
                            step_lines.extend([
                                format!("{pad}    default: throw new HttpError(500, \"UNHANDLED_OUTCOME\");"),
                                format!("{pad}  }}"),
                                format!("{pad}}}"),
                            ]);
                        }
                    }
                }
            }
            Ok(())
        }
        rec(steps, pad, step_lines, step_counter, name_map, refinements, adts, fn_sigs, &empty_s)
    };
    emit_steps(&wf.steps, "    ", &mut step_lines, &mut step_counter, &mut name_map)?;

    let failed_status = if has_calls { "failed" } else { "compensated" };
    step_lines.extend([
        "    await db('lx_workflow_runs').where({ run_id: runId }).update({ status: 'completed', completed_steps: JSON.stringify(completedSteps), outcomes: JSON.stringify(outcomes), updated_at: db.fn.now() });".to_string(),
        "    return { ok: true, runId, status: 'completed', completedSteps, outcomes };".to_string(),
        "  } catch (err: any) {".to_string(),
        "    if (err instanceof HttpError && err.code === 'WORKFLOW_CRASH_SIMULATED') {".to_string(),
        "      throw err;".to_string(),
        "    }".to_string(),
        "    await db('lx_workflow_runs').where({ run_id: runId }).update({ status: 'compensating', updated_at: db.fn.now() });".to_string(),
        "    for (let i = compensations.length - 1; i >= 0; i--) {".to_string(),
        "      await compensations[i].fn();".to_string(),
        "      await db('lx_workflow_steps').where({ run_id: runId, step_index: compensations[i].stepIndex }).update({ status: 'compensated', updated_at: db.fn.now() });".to_string(),
        "    }".to_string(),
        "    const errCode = String(err?.code || err?.message || 'WORKFLOW_FAILED');".to_string(),
        format!("    await db('lx_workflow_runs').where({{ run_id: runId }}).update({{ status: '{failed_status}', error_code: errCode, updated_at: db.fn.now() }});"),
        "    throw err;".to_string(),
        "  }".to_string(),
    ]);
    if has_calls {
        for line in step_lines.iter_mut().skip(lease_body) {
            *line = format!("  {line}");
        }
        step_lines.push("  });".to_string());
    }
    let claim_opt = if has_calls { "; claimedBy?: string" } else { "" };
    Ok(format!(
        "export interface {input_iface} {{ {fields_str}; }}\nexport async function {fn_name}(input: {input_iface}, opts?: {{ runId?: string; crashAfterStep?: string{claim_opt} }}): Promise<{{ ok: boolean; runId: string; status: string; completedSteps: string[]; outcomes: Record<string, string> }}> {{\n{extract}\n{}\n}}\n",
        step_lines.join("\n")
    ))
}

fn emit_workflow_resume_helper(workflows: &[WorkflowDecl]) -> String {
    if workflows.is_empty() {
        return String::new();
    }
    let cases: Vec<String> = workflows
        .iter()
        .map(|wf| {
            let claimed = if wf_has_call_steps(&wf.steps) {
                ", claimedBy: workerId"
            } else {
                ""
            };
            format!(
                "      case {}: await run{}Workflow(parsedInput, {{ runId: row.run_id{claimed} }}); completed++; break;",
                json_quote(&wf.name),
                wf.name
            )
        })
        .collect();
    WORKFLOW_RESUME_TEMPLATE.replace("$cases", &cases.join("\n"))
}

// ---------- Public entry points ----------

/// Emit one TypeScript module for many systems (matches `emit_typescript_program`).
pub fn emit_typescript_program(systems: &[System]) -> Result<String, String> {
    let owned: Vec<System>;
    let sys_slice: &[System] = if systems.iter().any(|s| !s.defs.is_empty()) {
        owned = systems
            .iter()
            .map(|s| {
                if s.defs.is_empty() {
                    s.clone()
                } else {
                    let mut c = s.clone();
                    inline_defs_in_system(&mut c);
                    c
                }
            })
            .collect();
        &owned
    } else {
        systems
    };

    let mut bodies: Vec<String> = Vec::new();
    if sys_slice.iter().any(|s| s.workflows.iter().any(|wf| wf_has_call_steps(&wf.steps))) {
        bodies.push(WORKFLOW_FABRIC_HELPER.to_string());
    }
    let mut seen_routers: BTreeMap<String, String> = BTreeMap::new();
    for sys in sys_slice {
        let refs: BTreeMap<String, Refinement> =
            sys.refinements.iter().map(|r| (r.name.clone(), r.clone())).collect();
        for rec in &sys.records {
            bodies.push(emit_record_decl(rec, &refs));
        }
        for pr in &sys.principals {
            bodies.push(emit_principal_decl(pr, &refs));
        }
        for adt in &sys.adts {
            bodies.push(emit_adt_decl(adt, &refs));
        }
        if !sys.forges.is_empty() {
            bodies.push(FORGE_WASM_HELPER.to_string());
        }
        let stitches: BTreeMap<&str, &Stitch> =
            sys.stitches.iter().map(|st| (st.name.as_str(), st)).collect();
        let fabric_names: BTreeSet<String> = sys
            .fabrics
            .iter()
            .filter(|f| f.lang != "forge")
            .map(|f| f.name.clone())
            .collect();
        let adts: BTreeMap<String, &Adt> =
            sys.adts.iter().map(|a| (a.name.clone(), a)).collect();
        let fn_sigs: BTreeMap<&str, &crate::ast::FnSig> =
            sys.functions.iter().map(|f| (f.name.as_str(), f)).collect();
        for st in &sys.stitches {
            bodies.push(emit_stitch_decl(st, None));
        }
        for sm in &sys.seams {
            bodies.push(emit_seam_decl(sm, &stitches, &fabric_names, &adts)?);
        }
        for c in &sys.contracts {
            let rn = router_name(&c.name);
            if let Some(prev) = seen_routers.get(&rn) {
                return Err(format!(
                    "contract {}.{} collides with {prev} on router export {rn}",
                    sys.name, c.name
                ));
            }
            seen_routers.insert(rn, format!("{}.{}", sys.name, c.name));
            let empty_outs: &[String] = &[];
            let _ = empty_outs;
            let analysis = analyze_exec(
                sys,
                &c.name,
                &c.params,
                &c.guarantees,
                c.idempotency.as_deref(),
                &c.body,
                "",
                &c.outcomes,
                false,
            );
            bodies.push(emit_router_body(sys, &analysis)?);
        }
        for q in &sys.queries {
            let rn = router_name(&q.name);
            if let Some(prev) = seen_routers.get(&rn) {
                return Err(format!(
                    "query {}.{} collides with {prev} on router export {rn}",
                    sys.name, q.name
                ));
            }
            seen_routers.insert(rn, format!("{}.{}", sys.name, q.name));
            let analysis = analyze_exec(
                sys,
                &q.name,
                &q.params,
                &[],
                None,
                &q.body,
                &q.return_type,
                &[],
                true,
            );
            bodies.push(emit_router_body(sys, &analysis)?);
        }
        for wf in &sys.workflows {
            bodies.push(emit_workflow_decl(wf, &refs, &adts, &fn_sigs)?);
        }
        if !sys.workflows.is_empty() {
            bodies.push(emit_workflow_resume_helper(&sys.workflows));
        }
    }
    if bodies.is_empty() {
        return Ok(String::new());
    }
    if bodies.iter().any(|b| b.contains("$decodePageCursor(input.cursor")) {
        bodies.insert(0, PAGE_HELPERS.to_string());
    }
    if bodies.iter().any(|b| b.contains("$aggregateNumber(")) {
        bodies.insert(0, AGGREGATE_NUMBER_HELPER.to_string());
    }
    if bodies.iter().any(|b| b.contains("$policyEqual(")) {
        bodies.insert(0, POLICY_EQUAL_HELPER.to_string());
    }
    Ok(format!("{TS_MODULE_PREAMBLE}\n{}", bodies.join("\n")))
}

/// Emit one TypeScript module for a single system.
pub fn emit_typescript_system(system: &System) -> Result<String, String> {
    if system.contracts.is_empty()
        && system.queries.is_empty()
        && system.workflows.is_empty()
        && system.stitches.is_empty()
        && system.seams.is_empty()
        && system.fabrics.is_empty()
        && system.records.is_empty()
        && system.principals.is_empty()
    {
        return Ok(String::new());
    }
    emit_typescript_program(std::slice::from_ref(system))
}

fn stmts_have_emit(ops: &[Stmt]) -> bool {
    ops.iter().any(|op| match op {
        Stmt::Emit { .. } => true,
        Stmt::If {
            then_body,
            else_body,
            ..
        } => stmts_have_emit(then_body) || stmts_have_emit(else_body),
        Stmt::For { body, .. } | Stmt::While { body, .. } => stmts_have_emit(body),
        _ => false,
    })
}

/// Emit `dispatchOutboxBatch` if any contract emits to a stream.
pub fn emit_outbox_dispatcher(system: &System) -> String {
    if !system.contracts.iter().any(|c| stmts_have_emit(&c.body)) {
        return String::new();
    }
    OUTBOX_DISPATCHER.to_string()
}

/// Emit Terraform resources for stores and streams (`emit_terraform`).
pub fn emit_terraform(system: &System) -> String {
    let mut lines = Vec::new();
    for store in &system.stores {
        lines.push(format!(
            "resource \"aws_db_instance\" \"{}\" {{\n  allocated_storage    = 20\n  engine               = \"postgres\"\n  engine_version       = \"15\"\n  instance_class       = \"db.t4g.micro\"\n  db_name              = \"{}\"\n  skip_final_snapshot  = true\n}}\n",
            store.name.to_lowercase(),
            store.name
        ));
    }
    for stream in &system.streams {
        lines.push(format!(
            "resource \"aws_sqs_queue\" \"{}\" {{\n  name                      = \"{}\"\n  message_retention_seconds = 86400\n}}\n",
            stream.name.to_lowercase(),
            stream.name
        ));
    }
    lines.join("\n")
}

// ---------- Exact static TypeScript runtime blocks ----------

const FORGE_WASM_HELPER: &str = r#"type _ForgeWasmModule = {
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
}"#;

const POLICY_EQUAL_HELPER: &str = "import { isDeepStrictEqual } from \"node:util\";\nconst $policyEqual = (left: unknown, right: unknown): boolean => left === right || isDeepStrictEqual(left, right);\n";

const AGGREGATE_NUMBER_HELPER: &str = r#"
function $aggregateNumber(value: string | number, low: number, high: number): number {
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < low || number > high) {
    throw new HttpError(400, "AGGREGATE_OVERFLOW");
  }
  return number;
}
"#;

const TS_MODULE_PREAMBLE: &str = r#"import { createHash, randomUUID } from "node:crypto";
import { Router } from "express";
import { db } from "./infrastructure";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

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
  if (!/^-?\d+$/.test(text)) throw new HttpError(500, "QUANTITY_REPRESENTATION");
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
    const ms = /^-?\d+$/.test(trimmed) ? Number(trimmed) : Date.parse(trimmed);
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
"#;

const PAGE_HELPERS: &str = r#"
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
"#;

const WORKFLOW_FABRIC_HELPER: &str = r#"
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
"#;

const WORKFLOW_RESUME_TEMPLATE: &str = r#"
export async function resumePendingWorkflows(
  limit = 50,
  opts: { workerId?: string; leaseMs?: number } = {}
): Promise<{ resumed: number; completed: number; compensated: number }> {
  const workerId = opts.workerId || process.env.WORKER_ID || `w-${process.pid}`;
  const leaseMs = Math.max(1000, Number(opts.leaseMs ?? 30000));
  let claimed: Array<Record<string, any>> = [];
  const isPg = Boolean((db as any)?.client?.config?.client) && typeof (db as any).raw === "function";
  if (isPg) {
    claimed = await db.transaction(async (trx: any) => {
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
        .update({
          locked_by: workerId,
          locked_until: trx.raw("now() + (? * interval '1 millisecond')", [leaseMs]),
          updated_at: trx.fn.now(),
        });
      return rows;
    });
  } else {
    const nowMs = Date.now();
    const candidates = await db("lx_workflow_runs").where({ status: "running" }).orderBy("created_at", "asc").limit(limit);
    for (const row of candidates) {
      if (row.locked_until && Number(row.locked_until) > nowMs) continue;
      await db("lx_workflow_runs").where({ run_id: row.run_id }).update({ locked_by: workerId, locked_until: nowMs + leaseMs });
      claimed.push(row);
    }
  }
  let resumed = 0;
  let completed = 0;
  let compensated = 0;
  for (const row of claimed) {
    resumed++;
    const parsedInput = typeof row.input_json === "string" ? JSON.parse(row.input_json) : row.input_json;
    try {
      switch (row.workflow_name) {
$cases
      }
    } catch (err) {
      if (!(err instanceof HttpError && err.code === "WORKFLOW_ALREADY_RUNNING")) compensated++;
    } finally {
      try {
        await db("lx_workflow_runs").where({ run_id: row.run_id, locked_by: workerId }).update({ locked_by: null, locked_until: null });
      } catch {}
    }
  }
  return { resumed, completed, compensated };
}
"#;

const OUTBOX_DISPATCHER: &str = r#"import { db, eventQueue } from "./infrastructure";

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
"#;
