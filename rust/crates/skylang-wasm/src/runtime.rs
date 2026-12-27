//! Zero-dependency deterministic runtime interpreter, store seeder, and schema exporter for Loom.

use std::collections::{BTreeMap, BTreeSet};

use skylang_core::ast::{
    Entity, Expr, Field, Policy, Principal, Program, Refinement, Stmt, System,
};
use skylang_core::constructive::{type_bounds, verify_program_constructive};
use skylang_core::parser::parse_source;
use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Val {
    Int(i128),
    /// Fixed-point 2-decimal currency stored as exact minor units (* 100).
    Currency(i128),
    Str(String),
    Bool(bool),
    Null,
    Row(BTreeMap<String, Val>),
}

impl Val {
    fn to_json(&self) -> JsonValue {
        match self {
            Val::Int(i) => JsonValue::Int(*i),
            Val::Currency(mu) => JsonValue::Str(format_minor_units(*mu)),
            Val::Str(s) => JsonValue::Str(s.clone()),
            Val::Bool(b) => JsonValue::Bool(*b),
            Val::Null => JsonValue::Null,
            Val::Row(m) => JsonValue::Object(
                m.iter().map(|(k, v)| (k.clone(), v.to_json())).collect(),
            ),
        }
    }

    fn summary(&self) -> String {
        match self {
            Val::Int(i) => i.to_string(),
            Val::Currency(mu) => format_minor_units(*mu),
            Val::Str(s) => format!("{s:?}"),
            Val::Bool(b) => b.to_string(),
            Val::Null => "none".to_string(),
            Val::Row(m) => {
                if let Some(Val::Str(id)) = m.get("id") {
                    format!("Row({id})")
                } else {
                    format!("Row({} fields)", m.len())
                }
            }
        }
    }
}

fn base_head(ty: &str) -> &str {
    ty.split(['<', '(']).next().unwrap_or(ty).trim()
}

fn parse_enum(ty: &str) -> Option<Vec<String>> {
    let s: String = ty.chars().filter(|c| !c.is_whitespace()).collect();
    let vs: Vec<String> = s
        .strip_prefix("Enum(")?
        .strip_suffix(')')?
        .split(',')
        .filter(|x| !x.is_empty())
        .map(str::to_string)
        .collect();
    (!vs.is_empty()).then_some(vs)
}

fn ref_inner(ty: &str) -> Option<String> {
    let inner = ty.trim();
    let rest = inner
        .strip_prefix("Ref<")
        .or_else(|| inner.strip_prefix("ref<"))?
        .strip_suffix('>')?;
    Some(rest.trim().to_string())
}

fn resolve_base(ty: &str, refs: &BTreeMap<String, Refinement>) -> String {
    let mut seen = BTreeSet::new();
    let mut cur = ty.to_string();
    while let Some(r) = refs.get(&cur) {
        if !seen.insert(cur.clone()) {
            break;
        }
        cur = r.base_type.clone();
    }
    cur
}

fn is_currency(ty: &str, refs: &BTreeMap<String, Refinement>) -> bool {
    matches!(base_head(&resolve_base(ty, refs)), "Currency" | "Money")
}

fn parse_minor_units(s: &str) -> Option<i128> {
    let s = s.trim();
    let (neg, rest) = match s.strip_prefix('-') {
        Some(r) => (true, r),
        None => (false, s),
    };
    if rest.is_empty() {
        return None;
    }
    let (whole_s, raw_frac) = rest.split_once('.').unwrap_or((rest, ""));
    if whole_s.is_empty()
        || !whole_s.bytes().all(|b| b.is_ascii_digit())
        || !raw_frac.bytes().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    let frac_s = raw_frac.trim_end_matches('0');
    if frac_s.len() > 2 {
        return None;
    }
    let whole: i128 = whole_s.parse().ok()?;
    let frac: i128 = match frac_s.len() {
        0 => 0,
        1 => frac_s.parse::<i128>().ok()? * 10,
        2 => frac_s.parse().ok()?,
        _ => return None,
    };
    let mag = whole.checked_mul(100)?.checked_add(frac)?;
    if neg {
        mag.checked_neg()
    } else {
        Some(mag)
    }
}

fn format_minor_units(mu: i128) -> String {
    let neg = mu < 0;
    let mag = mu.unsigned_abs();
    let whole = mag / 100;
    let frac = mag % 100;
    if neg {
        format!("-{whole}.{frac:02}")
    } else {
        format!("{whole}.{frac:02}")
    }
}

fn obj(pairs: Vec<(&str, JsonValue)>) -> JsonValue {
    JsonValue::Object(
        pairs
            .into_iter()
            .map(|(k, v)| (k.to_string(), v))
            .collect(),
    )
}

fn field_schema_json(f: &Field, refs: &BTreeMap<String, Refinement>) -> JsonValue {
    let base = resolve_base(&f.type_name, refs);
    let enum_vals = parse_enum(&base)
        .map(|vs| JsonValue::Array(vs.into_iter().map(JsonValue::Str).collect()))
        .unwrap_or(JsonValue::Null);
    let ref_base = refs
        .get(&f.type_name)
        .map(|r| JsonValue::Str(r.base_type.clone()))
        .unwrap_or(JsonValue::Null);
    obj(vec![
        ("name", JsonValue::Str(f.name.clone())),
        ("type_name", JsonValue::Str(f.type_name.clone())),
        ("enum_values", enum_vals),
        ("refinement_base", ref_base),
    ])
}

/// Export structured UI metadata for parameters, entities, principals, refinements, and policies.
pub fn schema_json(prog: &Program) -> JsonValue {
    let Some(sys) = prog.systems.first() else {
        return JsonValue::Null;
    };
    let refs: BTreeMap<String, Refinement> = sys
        .refinements
        .iter()
        .map(|r| (r.name.clone(), r.clone()))
        .collect();
    let prin_names: BTreeSet<String> = sys.principals.iter().map(|p| p.name.clone()).collect();

    let entities = sys
        .entities
        .iter()
        .map(|ent| {
            let fields = ent
                .fields
                .iter()
                .map(|f| field_schema_json(f, &refs))
                .collect();
            let invs = ent
                .invariants
                .iter()
                .map(|i| {
                    obj(vec![
                        ("name", JsonValue::Str(i.name.clone())),
                        ("formula", JsonValue::Str(i.source.clone())),
                    ])
                })
                .collect();
            let trs = ent
                .transitions
                .iter()
                .map(|t| {
                    let rules = t
                        .rules
                        .iter()
                        .map(|(from, tos)| {
                            obj(vec![
                                ("from", JsonValue::Str(from.clone())),
                                (
                                    "to",
                                    JsonValue::Array(tos.iter().cloned().map(JsonValue::Str).collect()),
                                ),
                            ])
                        })
                        .collect();
                    obj(vec![
                        ("field", JsonValue::Str(t.field.clone())),
                        ("rules", JsonValue::Array(rules)),
                    ])
                })
                .collect();
            obj(vec![
                ("name", JsonValue::Str(ent.name.clone())),
                ("fields", JsonValue::Array(fields)),
                ("invariants", JsonValue::Array(invs)),
                ("transitions", JsonValue::Array(trs)),
            ])
        })
        .collect();

    let principals = sys
        .principals
        .iter()
        .map(|pr| {
            let fields = pr
                .fields
                .iter()
                .map(|f| field_schema_json(f, &refs))
                .collect();
            obj(vec![
                ("name", JsonValue::Str(pr.name.clone())),
                ("fields", JsonValue::Array(fields)),
            ])
        })
        .collect();

    let refinements = sys
        .refinements
        .iter()
        .map(|r| {
            obj(vec![
                ("name", JsonValue::Str(r.name.clone())),
                ("base_type", JsonValue::Str(r.base_type.clone())),
                ("formula", JsonValue::Str(r.predicate.to_source())),
            ])
        })
        .collect();

    let policies = sys
        .policies
        .iter()
        .map(|p| {
            obj(vec![
                ("name", JsonValue::Str(p.name.clone())),
                ("entity", JsonValue::Str(p.entity.clone())),
                (
                    "field",
                    p.field.clone().map(JsonValue::Str).unwrap_or(JsonValue::Null),
                ),
                ("formula", JsonValue::Str(p.expr.to_source())),
            ])
        })
        .collect();

    let contracts = sys
        .contracts
        .iter()
        .map(|c| {
            let params = c
                .params
                .iter()
                .map(|p| {
                    let base = resolve_base(&p.type_name, &refs);
                    let enum_vals = parse_enum(&base)
                        .map(|vs| JsonValue::Array(vs.into_iter().map(JsonValue::Str).collect()))
                        .unwrap_or(JsonValue::Null);
                    let ref_base = refs
                        .get(&p.type_name)
                        .map(|r| JsonValue::Str(r.base_type.clone()))
                        .unwrap_or(JsonValue::Null);
                    obj(vec![
                        ("name", JsonValue::Str(p.name.clone())),
                        ("type_name", JsonValue::Str(p.type_name.clone())),
                        ("enum_values", enum_vals),
                        ("refinement_base", ref_base),
                        (
                            "is_principal",
                            JsonValue::Bool(prin_names.contains(&p.type_name)),
                        ),
                    ])
                })
                .collect();
            obj(vec![
                ("name", JsonValue::Str(c.name.clone())),
                ("params", JsonValue::Array(params)),
                (
                    "guarantees",
                    JsonValue::Array(c.guarantees.iter().cloned().map(JsonValue::Str).collect()),
                ),
            ])
        })
        .collect();

    obj(vec![
        ("system", JsonValue::Str(sys.name.clone())),
        ("entities", JsonValue::Array(entities)),
        ("principals", JsonValue::Array(principals)),
        ("refinements", JsonValue::Array(refinements)),
        ("policies", JsonValue::Array(policies)),
        ("contracts", JsonValue::Array(contracts)),
    ])
}

struct SysCtx {
    entities: BTreeMap<String, Entity>,
    principals: BTreeMap<String, Principal>,
    refs: BTreeMap<String, Refinement>,
    pols_by_ent: BTreeMap<String, Vec<Policy>>,
    enum_variants: BTreeSet<String>,
}

impl SysCtx {
    fn from_system(sys: &System) -> Self {
        let mut entities = BTreeMap::new();
        let mut enum_variants = BTreeSet::new();
        let mut collect_enum = |t: &str| {
            if let Some(vs) = parse_enum(t) {
                enum_variants.extend(vs);
            }
        };
        for e in &sys.entities {
            for f in &e.fields {
                collect_enum(&f.type_name);
            }
            entities.insert(e.name.clone(), e.clone());
        }
        let mut principals = BTreeMap::new();
        for p in &sys.principals {
            for f in &p.fields {
                collect_enum(&f.type_name);
            }
            principals.insert(p.name.clone(), p.clone());
        }
        let mut refs = BTreeMap::new();
        for r in &sys.refinements {
            collect_enum(&r.base_type);
            refs.insert(r.name.clone(), r.clone());
        }
        let mut pols_by_ent: BTreeMap<String, Vec<Policy>> = BTreeMap::new();
        for pol in &sys.policies {
            pols_by_ent
                .entry(pol.entity.clone())
                .or_default()
                .push(pol.clone());
        }
        for c in &sys.contracts {
            for p in &c.params {
                collect_enum(&p.type_name);
            }
        }
        Self {
            entities,
            principals,
            refs,
            pols_by_ent,
            enum_variants,
        }
    }
}

#[derive(Debug, Clone)]
struct RtErr {
    kind: &'static str,
    code: Option<String>,
    message: String,
}

impl RtErr {
    fn new(kind: &'static str, message: impl Into<String>) -> Self {
        Self {
            kind,
            code: None,
            message: message.into(),
        }
    }
    fn reject(code: String, message: impl Into<String>) -> Self {
        Self {
            kind: "reject",
            code: Some(code),
            message: message.into(),
        }
    }
}

fn check_numeric_bounds(ty: &str, v: &Val, ctx: &SysCtx, label: &str) -> Result<(), RtErr> {
    let base = resolve_base(ty, &ctx.refs);
    let head = base_head(&base);
    if let Some((lo, hi)) = type_bounds(&base) {
        let n = match v {
            Val::Int(n) | Val::Currency(n) => *n,
            _ => return Err(RtErr::new("type_error", format!("{label} expects {base}, got {}", v.summary()))),
        };
        if lo.is_some_and(|l| n < l) || hi.is_some_and(|h| n > h) {
            let shown = if matches!(head, "Currency" | "Money") {
                format_minor_units(n)
            } else {
                n.to_string()
            };
            return Err(RtErr::new(
                "overflow",
                format!("{label} value {shown} exceeds {ty} bounds"),
            ));
        }
    }
    if let Some(vs) = parse_enum(&base) {
        match v {
            Val::Str(s) if vs.contains(s) => {}
            _ => {
                return Err(RtErr::new(
                    "type_error",
                    format!("{label} must be one of [{}], got {}", vs.join(", "), v.summary()),
                ));
            }
        }
    }
    Ok(())
}

fn eval_expr(
    expr: &Expr,
    vars: &BTreeMap<String, Val>,
    ctx: &SysCtx,
    in_curr: bool,
    step_ctr: &mut u64,
) -> Result<Val, RtErr> {
    match expr {
        Expr::IntLit(i) => {
            if in_curr && *i == 0 {
                Ok(Val::Currency(0))
            } else {
                Ok(Val::Int(*i))
            }
        }
        Expr::DecimalLit(d) => parse_minor_units(d)
            .map(Val::Currency)
            .ok_or_else(|| RtErr::new("type_error", format!("invalid decimal literal {d}"))),
        Expr::StrLit(s) => Ok(Val::Str(s.clone())),
        Expr::BoolLit(b) => Ok(Val::Bool(*b)),
        Expr::NullLit => Ok(Val::Null),
        Expr::Name(n) => {
            if let Some(v) = vars.get(n) {
                Ok(v.clone())
            } else if ctx.enum_variants.contains(n) {
                Ok(Val::Str(n.clone()))
            } else {
                Err(RtErr::new("runtime_error", format!("unbound identifier `{n}`")))
            }
        }
        Expr::Field(obj, fld) => {
            let target = eval_expr(obj, vars, ctx, false, step_ctr)?;
            if fld == "isSome" {
                return Ok(Val::Bool(!matches!(target, Val::Null)));
            }
            if fld == "isNone" {
                return Ok(Val::Bool(matches!(target, Val::Null)));
            }
            match target {
                Val::Row(map) => map.get(fld).cloned().ok_or_else(|| {
                    RtErr::new("runtime_error", format!("missing field `{fld}` on row"))
                }),
                other => Err(RtErr::new(
                    "type_error",
                    format!("cannot read `.{fld}` on {}", other.summary()),
                )),
            }
        }
        Expr::Unary(op, inner) => {
            let v = eval_expr(inner, vars, ctx, in_curr, step_ctr)?;
            match (op.as_str(), v) {
                ("-", Val::Int(i)) => i
                    .checked_neg()
                    .map(Val::Int)
                    .ok_or_else(|| RtErr::new("overflow", "integer negation overflow")),
                ("-", Val::Currency(mu)) => mu
                    .checked_neg()
                    .map(Val::Currency)
                    .ok_or_else(|| RtErr::new("overflow", "currency negation overflow")),
                ("!" | "not", Val::Bool(b)) => Ok(Val::Bool(!b)),
                _ => Err(RtErr::new("type_error", format!("invalid unary `{op}`"))),
            }
        }
        Expr::Binary(l, op, r) => eval_binary(l, op, r, vars, ctx, in_curr, step_ctr),
        Expr::Call(name, args) => eval_call(name, args, vars, ctx, step_ctr),
        Expr::IfExpr { condition, then_expr, else_expr } => {
            match eval_expr(condition, vars, ctx, false, step_ctr)? {
                Val::Bool(true) => eval_expr(then_expr, vars, ctx, in_curr, step_ctr),
                Val::Bool(false) => eval_expr(else_expr, vars, ctx, in_curr, step_ctr),
                other => Err(RtErr::new("type_error", format!("expected Bool in if-expression, got {}", other.summary()))),
            }
        }
        Expr::Index(_, _) => Err(RtErr::new("unsupported", "array indexing is outside the browser live runtime subset")),
        Expr::Quantifier { kind, .. } => Err(RtErr::new("unsupported", format!("quantifier `{kind}` is outside the browser live runtime subset"))),
        Expr::Comprehension { kind, .. } => Err(RtErr::new("unsupported", format!("comprehension `{kind}` is outside the browser live runtime subset"))),
        Expr::Match { .. } => Err(RtErr::new("unsupported", "match expression is outside the browser live runtime subset")),
        Expr::Patch { .. } => Err(RtErr::new("unsupported", "patch expression is outside the browser live runtime subset")),
    }
}

fn eval_binary(
    l: &Expr,
    op: &str,
    r: &Expr,
    vars: &BTreeMap<String, Val>,
    ctx: &SysCtx,
    in_curr: bool,
    step_ctr: &mut u64,
) -> Result<Val, RtErr> {
    if op == "&&" || op == "and" {
        let lv = eval_expr(l, vars, ctx, false, step_ctr)?;
        return match lv {
            Val::Bool(false) => Ok(Val::Bool(false)),
            Val::Bool(true) => match eval_expr(r, vars, ctx, false, step_ctr)? {
                Val::Bool(rb) => Ok(Val::Bool(rb)),
                other => Err(RtErr::new("type_error", format!("expected Bool, got {}", other.summary()))),
            },
            other => Err(RtErr::new("type_error", format!("expected Bool, got {}", other.summary()))),
        };
    }
    if op == "||" || op == "or" {
        let lv = eval_expr(l, vars, ctx, false, step_ctr)?;
        return match lv {
            Val::Bool(true) => Ok(Val::Bool(true)),
            Val::Bool(false) => match eval_expr(r, vars, ctx, false, step_ctr)? {
                Val::Bool(rb) => Ok(Val::Bool(rb)),
                other => Err(RtErr::new("type_error", format!("expected Bool, got {}", other.summary()))),
            },
            other => Err(RtErr::new("type_error", format!("expected Bool, got {}", other.summary()))),
        };
    }
    if op == "==>" {
        let lv = eval_expr(l, vars, ctx, false, step_ctr)?;
        return match lv {
            Val::Bool(false) => Ok(Val::Bool(true)),
            Val::Bool(true) => match eval_expr(r, vars, ctx, false, step_ctr)? {
                Val::Bool(rb) => Ok(Val::Bool(rb)),
                other => Err(RtErr::new("type_error", format!("expected Bool, got {}", other.summary()))),
            },
            other => Err(RtErr::new("type_error", format!("expected Bool, got {}", other.summary()))),
        };
    }
    let lv = eval_expr(l, vars, ctx, in_curr, step_ctr)?;
    let rv = eval_expr(
        r,
        vars,
        ctx,
        in_curr || matches!(lv, Val::Currency(_)),
        step_ctr,
    )?;
    match op {
        "+" => match (lv, rv) {
            (Val::Int(a), Val::Int(b)) => a
                .checked_add(b)
                .map(Val::Int)
                .ok_or_else(|| RtErr::new("overflow", "integer addition overflow")),
            (Val::Currency(a), Val::Currency(b)) => a
                .checked_add(b)
                .map(Val::Currency)
                .ok_or_else(|| RtErr::new("overflow", "currency addition overflow")),
            (Val::Currency(a), Val::Int(0)) | (Val::Int(0), Val::Currency(a)) => Ok(Val::Currency(a)),
            (Val::Str(a), Val::Str(b)) => Ok(Val::Str(format!("{a}{b}"))),
            (a, b) => Err(RtErr::new(
                "type_error",
                format!("cannot add {} and {}", a.summary(), b.summary()),
            )),
        },
        "-" => match (lv, rv) {
            (Val::Int(a), Val::Int(b)) => a
                .checked_sub(b)
                .map(Val::Int)
                .ok_or_else(|| RtErr::new("overflow", "integer subtraction overflow")),
            (Val::Currency(a), Val::Currency(b)) => a
                .checked_sub(b)
                .map(Val::Currency)
                .ok_or_else(|| RtErr::new("overflow", "currency subtraction overflow")),
            (Val::Currency(a), Val::Int(0)) => Ok(Val::Currency(a)),
            (Val::Int(0), Val::Currency(b)) => b
                .checked_neg()
                .map(Val::Currency)
                .ok_or_else(|| RtErr::new("overflow", "currency subtraction overflow")),
            (a, b) => Err(RtErr::new(
                "type_error",
                format!("cannot subtract {} from {}", b.summary(), a.summary()),
            )),
        },
        "*" => match (lv, rv) {
            (Val::Int(a), Val::Int(b)) => a
                .checked_mul(b)
                .map(Val::Int)
                .ok_or_else(|| RtErr::new("overflow", "integer multiplication overflow")),
            (Val::Currency(a), Val::Int(b)) | (Val::Int(b), Val::Currency(a)) => a
                .checked_mul(b)
                .map(Val::Currency)
                .ok_or_else(|| RtErr::new("overflow", "currency multiplication overflow")),
            (a, b) => Err(RtErr::new(
                "type_error",
                format!("cannot multiply {} and {}", a.summary(), b.summary()),
            )),
        },
        "/" => match (lv, rv) {
            (Val::Int(_), Val::Int(0)) => Err(RtErr::new("runtime_error", "division by zero")),
            (Val::Int(a), Val::Int(b)) => a
                .checked_div(b)
                .map(Val::Int)
                .ok_or_else(|| RtErr::new("overflow", "integer division overflow")),
            (a, b) => Err(RtErr::new(
                "type_error",
                format!("cannot divide {} by {}", a.summary(), b.summary()),
            )),
        },
        "%" => match (lv, rv) {
            (Val::Int(_), Val::Int(0)) => Err(RtErr::new("runtime_error", "modulo by zero")),
            (Val::Int(a), Val::Int(b)) => a
                .checked_rem(b)
                .map(Val::Int)
                .ok_or_else(|| RtErr::new("overflow", "integer modulo overflow")),
            (a, b) => Err(RtErr::new(
                "type_error",
                format!("cannot take modulo of {} by {}", a.summary(), b.summary()),
            )),
        },
        "==" | "!=" => {
            let eq = match (&lv, &rv) {
                (Val::Currency(a), Val::Int(0)) | (Val::Int(0), Val::Currency(a)) => *a == 0,
                _ => lv == rv,
            };
            Ok(Val::Bool(if op == "==" { eq } else { !eq }))
        }
        "<" | "<=" | ">" | ">=" => {
            let cmp = match (&lv, &rv) {
                (Val::Int(a), Val::Int(b)) | (Val::Currency(a), Val::Currency(b)) => a.cmp(b),
                (Val::Currency(a), Val::Int(0)) => a.cmp(&0),
                (Val::Int(0), Val::Currency(b)) => 0i128.cmp(b),
                (Val::Str(a), Val::Str(b)) => a.cmp(b),
                (a, b) => {
                    return Err(RtErr::new(
                        "type_error",
                        format!("cannot compare {} and {}", a.summary(), b.summary()),
                    ));
                }
            };
            let ok = match op {
                "<" => cmp.is_lt(),
                "<=" => cmp.is_le(),
                ">" => cmp.is_gt(),
                ">=" => cmp.is_ge(),
                _ => unreachable!(),
            };
            Ok(Val::Bool(ok))
        }
        _ => Err(RtErr::new("type_error", format!("unsupported operator `{op}`"))),
    }
}

fn eval_call(
    name: &str,
    args: &[Expr],
    vars: &BTreeMap<String, Val>,
    ctx: &SysCtx,
    step_ctr: &mut u64,
) -> Result<Val, RtErr> {
    if name == "old" {
        let [arg] = args else { return Err(RtErr::new("runtime_error", "old expects one argument")); };
        let Some(Val::Row(pre)) = vars.get("$old") else {
            return Err(RtErr::new("runtime_error", "old requires a pre-state snapshot"));
        };
        return eval_expr(arg, pre, ctx, false, step_ctr);
    }
    let mut vals = Vec::with_capacity(args.len());
    for a in args {
        vals.push(eval_expr(a, vars, ctx, false, step_ctr)?);
    }
    match (name, vals.as_slice()) {
        ("UUID.generate", []) => {
            *step_ctr += 1;
            Ok(Val::Str(format!("uuid-{step_ctr}")))
        }
        ("Clock.now", []) => {
            *step_ctr += 1;
            Ok(Val::Int(1_700_000_000_000 + *step_ctr as i128))
        }
        ("some", [x]) => Ok(x.clone()),
        ("str.len", [Val::Str(s)]) => Ok(Val::Int(s.chars().count() as i128)),
        ("str.contains", [Val::Str(a), Val::Str(b)]) => Ok(Val::Bool(a.contains(b.as_str()))),
        ("Duration.seconds", [Val::Int(n)]) => n
            .checked_mul(1_000)
            .map(Val::Int)
            .ok_or_else(|| RtErr::new("overflow", "duration overflow")),
        ("Duration.minutes", [Val::Int(n)]) => n
            .checked_mul(60_000)
            .map(Val::Int)
            .ok_or_else(|| RtErr::new("overflow", "duration overflow")),
        ("Duration.hours", [Val::Int(n)]) => n
            .checked_mul(3_600_000)
            .map(Val::Int)
            .ok_or_else(|| RtErr::new("overflow", "duration overflow")),
        ("Duration.days", [Val::Int(n)]) => n
            .checked_mul(86_400_000)
            .map(Val::Int)
            .ok_or_else(|| RtErr::new("overflow", "duration overflow")),
        _ => Err(RtErr::new(
            "unsupported",
            format!("unsupported call `{name}` in browser runtime"),
        )),
    }
}

fn check_refinement_chain(
    ty: &str,
    val: &Val,
    ctx: &SysCtx,
    label: &str,
    step_ctr: &mut u64,
    err_kind: &'static str,
) -> Result<(), RtErr> {
    check_numeric_bounds(ty, val, ctx, label)?;
    let mut cur = ty.to_string();
    let mut seen = BTreeSet::new();
    while let Some(rf) = ctx.refs.get(&cur) {
        if !seen.insert(cur.clone()) {
            break;
        }
        let mut scope = BTreeMap::new();
        scope.insert("self".to_string(), val.clone());
        let ok = eval_expr(
            &rf.predicate,
            &scope,
            ctx,
            is_currency(&rf.base_type, &ctx.refs),
            step_ctr,
        )?;
        if ok != Val::Bool(true) {
            return Err(RtErr::new(
                err_kind,
                format!(
                    "{label} value {} violates refinement {} ({})",
                    val.summary(),
                    rf.name,
                    rf.predicate.to_source()
                ),
            ));
        }
        cur = rf.base_type.clone();
    }
    Ok(())
}

fn check_entity_invariants(ent: &Entity, row: &BTreeMap<String, Val>, ctx: &SysCtx) -> Result<(), RtErr> {
    check_scoped_invariants(ent, row, None, ctx)
}

fn check_scoped_invariants(ent: &Entity, row: &BTreeMap<String, Val>, pre: Option<&BTreeMap<String, Val>>, ctx: &SysCtx) -> Result<(), RtErr> {
    let mut dummy = 0u64;
    let mut scope = row.clone();
    if let Some(pre) = pre { scope.insert("$old".into(), Val::Row(pre.clone())); }
    for inv in &ent.invariants {
        if matches!(inv.scope.as_deref(), Some("update")) && pre.is_none()
            || matches!(inv.scope.as_deref(), Some("create")) && pre.is_some() { continue; }
        match eval_expr(&inv.expr, &scope, ctx, false, &mut dummy)? {
            Val::Bool(true) => {}
            Val::Bool(false) => {
                return Err(RtErr::new(
                    "invariant",
                    format!(
                        "Invariant {}.{} violated ({}) on row {}",
                        ent.name,
                        inv.name,
                        inv.source,
                        Val::Row(row.clone()).to_json().to_display_string()
                    ),
                ));
            }
            other => {
                return Err(RtErr::new(
                    "type_error",
                    format!(
                        "Invariant {}.{} evaluated to non-bool {}",
                        ent.name,
                        inv.name,
                        other.summary()
                    ),
                ));
            }
        }
    }
    Ok(())
}

fn check_policy_list<'a>(
    pols: &[&'a Policy],
    actor_val: Option<&Val>,
    row_map: &BTreeMap<String, Val>,
    pre: Option<&BTreeMap<String, Val>>,
    vars: &BTreeMap<String, Val>,
    ctx: &SysCtx,
    step_ctr: &mut u64,
) -> Result<(), RtErr> {
    for pol in pols {
        let Some(act) = actor_val else {
            return Err(RtErr::new(
                "policy",
                format!("Policy `{}` requires a Principal parameter", pol.name),
            ));
        };
        let mut scope = vars.clone();
        scope.insert("actor".to_string(), act.clone());
        scope.insert("row".to_string(), Val::Row(row_map.clone()));
        if let Some(pre) = pre {
            let mut old_scope = vars.clone();
            old_scope.insert("actor".into(), act.clone());
            old_scope.insert("row".into(), Val::Row(pre.clone()));
            scope.insert("$old".into(), Val::Row(old_scope));
        }
        let ok = eval_expr(&pol.expr, &scope, ctx, false, step_ctr)?;
        if ok != Val::Bool(true) {
            return Err(RtErr::new(
                "policy",
                format!("Policy `{}` denied ({})", pol.name, pol.expr.to_source()),
            ));
        }
    }
    Ok(())
}

fn seed_default_val(
    f: &Field,
    ent_name: &str,
    row_idx: usize,
    ctx: &SysCtx,
    is_actor: bool,
) -> Val {
    let base = resolve_base(&f.type_name, &ctx.refs);
    let head = base_head(&base);
    let fname = f.name.as_str();
    if let Some(vs) = parse_enum(&base) {
        let pick = if is_actor {
            vs.iter()
                .find(|v| v.as_str() == "Admin")
                .or_else(|| vs.first())
                .cloned()
        } else {
            vs.first().cloned()
        };
        return Val::Str(pick.unwrap_or_default());
    }
    if fname == "id" {
        return Val::Str(if is_actor {
            "actor-1".to_string()
        } else {
            format!("{}-{}", ent_name.to_lowercase(), row_idx + 1)
        });
    }
    if matches!(fname, "orgId" | "tenantId") {
        return Val::Str(if is_actor || row_idx == 0 {
            "org-1".to_string()
        } else {
            "org-2".to_string()
        });
    }
    if let Some(target) = ref_inner(&base) {
        return Val::Str(format!("{}-1", target.to_lowercase()));
    }
    let secondary = matches!(
        fname.to_lowercase().as_str(),
        "reserved" | "allocated" | "quarantined" | "spent" | "used" | "debt" | "held" | "count" | "discount"
    );
    match head {
        "UUID" => Val::Str(format!("{}-{}-{}", ent_name.to_lowercase(), fname, row_idx + 1)),
        "String" | "Text" => Val::Str(format!("{fname}-{}", row_idx + 1)),
        "Boolean" | "Bool" => Val::Bool(false),
        "Optional" => Val::Null,
        "Timestamp" => Val::Int(1_700_000_000_000),
        "Currency" | "Money" => Val::Currency(if secondary { 0 } else { 10_000 }),
        "Int" | "Integer" | "Quantity" => {
            if secondary {
                Val::Int(0)
            } else if fname.to_lowercase().contains("min") {
                Val::Int(1)
            } else {
                Val::Int(100)
            }
        }
        "JSON" => Val::Str("{}".to_string()),
        _ => Val::Str(format!("{fname}-{}", row_idx + 1)),
    }
}

fn seed_entity_rows(ent: &Entity, ctx: &SysCtx) -> Vec<BTreeMap<String, Val>> {
    let mut rows = Vec::with_capacity(2);
    for idx in 0..2 {
        let mut row = BTreeMap::new();
        for f in &ent.fields {
            let mut v = seed_default_val(f, &ent.name, idx, ctx, false);
            if ctx.refs.contains_key(&f.type_name) {
                let mut dummy = 0u64;
                if check_refinement_chain(&f.type_name, &v, ctx, &f.name, &mut dummy, "refinement")
                    .is_err()
                {
                    let cands: Vec<Val> = if is_currency(&f.type_name, &ctx.refs) {
                        vec![Val::Currency(1), Val::Currency(100), Val::Currency(1_000), Val::Currency(10_000)]
                    } else {
                        vec![Val::Int(1), Val::Int(10), Val::Int(100)]
                    };
                    for cand in cands {
                        if check_refinement_chain(&f.type_name, &cand, ctx, &f.name, &mut dummy, "refinement").is_ok() {
                            v = cand;
                            break;
                        }
                    }
                }
            }
            row.insert(f.name.clone(), v);
        }
        // Heuristic adjustments so common patterns (lot conservation, balance >= reserved, isSome invariants) start valid.
        if check_entity_invariants(ent, &row, ctx).is_err() {
            if let (Some(Val::Int(a)), Some(Val::Int(b)), Some(Val::Int(c))) = (
                row.get("available").cloned(),
                row.get("allocated").cloned(),
                row.get("quarantined").cloned(),
            ) {
                if row.contains_key("onHand") {
                    let mut fixed = row.clone();
                    fixed.insert("available".to_string(), Val::Int(0));
                    fixed.insert("allocated".to_string(), Val::Int(0));
                    fixed.insert("quarantined".to_string(), Val::Int(100));
                    fixed.insert("onHand".to_string(), Val::Int(100));
                    if check_entity_invariants(ent, &fixed, ctx).is_ok() {
                        row = fixed;
                    } else {
                        let mut fixed2 = row.clone();
                        fixed2.insert("onHand".to_string(), Val::Int(a + b + c));
                        if check_entity_invariants(ent, &fixed2, ctx).is_ok() {
                            row = fixed2;
                        }
                    }
                }
            }
        }
        if check_entity_invariants(ent, &row, ctx).is_err() {
            // Try matching Optional timestamp fields if cleared/approved invariants demand `.isSome`.
            for f in &ent.fields {
                if matches!(base_head(&resolve_base(&f.type_name, &ctx.refs)), "Optional")
                    && row.get(&f.name) == Some(&Val::Null)
                {
                    let mut cand = row.clone();
                    let inner = f
                        .type_name
                        .strip_prefix("Optional<")
                        .and_then(|s| s.strip_suffix('>'))
                        .unwrap_or("String");
                    let v = match base_head(inner) {
                        "Timestamp" | "Int" | "Quantity" => Val::Int(1_700_000_000_000),
                        "Currency" | "Money" => Val::Currency(100),
                        "Boolean" | "Bool" => Val::Bool(true),
                        _ => Val::Str("ok".to_string()),
                    };
                    cand.insert(f.name.clone(), v);
                    if check_entity_invariants(ent, &cand, ctx).is_ok() {
                        row = cand;
                        break;
                    }
                }
            }
        }
        rows.push(row);
    }
    rows
}

/// Seed an initial deterministic relational store + default principal actor for a parsed `Program`.
fn seed_state_program(prog: &Program) -> String {
    let Some(sys) = prog.systems.first() else {
        return to_canonical_json(&obj(vec![
            ("ok", JsonValue::Bool(false)),
            ("error", JsonValue::Str("No system declared".to_string())),
        ]));
    };
    let ctx = SysCtx::from_system(sys);
    let mut tables = BTreeMap::new();
    for ent in &sys.entities {
        let rows: Vec<JsonValue> = seed_entity_rows(ent, &ctx)
            .into_iter()
            .map(|r| Val::Row(r).to_json())
            .collect();
        tables.insert(ent.name.clone(), JsonValue::Array(rows));
    }
    let default_actor = sys
        .principals
        .first()
        .map(|pr| {
            let mut m = BTreeMap::new();
            for f in &pr.fields {
                m.insert(f.name.clone(), seed_default_val(f, &pr.name, 0, &ctx, true));
            }
            Val::Row(m).to_json()
        })
        .unwrap_or(JsonValue::Null);

    to_canonical_json(&obj(vec![
        ("ok", JsonValue::Bool(true)),
        ("system", JsonValue::Str(sys.name.clone())),
        ("tables", JsonValue::Object(tables)),
        ("default_actor", default_actor),
    ]))
}

/// Seed an initial deterministic relational store + default principal actor for `source`.
pub fn seed_state_to_json(source: &str) -> String {
    let mut prog = match parse_source(source) {
        Ok(p) => p,
        Err(e) => {
            return to_canonical_json(&obj(vec![
                ("ok", JsonValue::Bool(false)),
                ("error", JsonValue::Str(e.message)),
            ]));
        }
    };
    let _ = skylang_core::ergonomics::desugar_ergonomics(&mut prog);
    seed_state_program(&prog)
}

/// Seed an initial deterministic relational store for a virtual multi-file project payload:
/// `{entry?, files: {path: source}}`.
pub fn seed_project_to_json(req_json: &str) -> String {
    let req = match parse_json(req_json) {
        Ok(v) => v,
        Err(e) => {
            return to_canonical_json(&obj(vec![
                ("ok", JsonValue::Bool(false)),
                ("error", JsonValue::Str(format!("invalid JSON request: {e}"))),
            ]));
        }
    };
    let mut loaded = match crate::load_project_from_json_value(&req) {
        Ok(lp) => lp,
        Err(e) => {
            return to_canonical_json(&obj(vec![
                ("ok", JsonValue::Bool(false)),
                ("error", JsonValue::Str(format!("{}: {}", e.code, e.message))),
            ]));
        }
    };
    let _ = skylang_core::ergonomics::desugar_ergonomics(&mut loaded.program);
    seed_state_program(&loaded.program)
}

fn coerce_field_json(
    jv: &JsonValue,
    ty: &str,
    ctx: &SysCtx,
    label: &str,
) -> Result<Val, RtErr> {
    let base = resolve_base(ty, &ctx.refs);
    let head = base_head(&base);
    if matches!(head, "Optional") && matches!(jv, JsonValue::Null) {
        return Ok(Val::Null);
    }
    let v = match head {
        "Currency" | "Money" => match jv {
            JsonValue::Str(s) => parse_minor_units(s)
                .map(Val::Currency)
                .ok_or_else(|| RtErr::new("arg_validation", format!("{label} expects decimal currency string (e.g. 10.50), got {s:?}")))?,
            JsonValue::Int(i) => i
                .checked_mul(100)
                .map(Val::Currency)
                .ok_or_else(|| RtErr::new("arg_validation", format!("{label} currency value overflows")))?,
            other => {
                return Err(RtErr::new(
                    "arg_validation",
                    format!("{label} expects currency string, got {}", other.to_display_string()),
                ));
            }
        },
        "Int" | "Integer" | "Quantity" | "Timestamp" => match jv {
            JsonValue::Int(i) => Val::Int(*i),
            JsonValue::Str(s) => s
                .trim()
                .parse::<i128>()
                .map(Val::Int)
                .map_err(|_| RtErr::new("arg_validation", format!("{label} expects integer, got {s:?}")))?,
            other => {
                return Err(RtErr::new(
                    "arg_validation",
                    format!("{label} expects integer, got {}", other.to_display_string()),
                ));
            }
        },
        "Boolean" | "Bool" => match jv {
            JsonValue::Bool(b) => Val::Bool(*b),
            JsonValue::Str(s) if s == "true" => Val::Bool(true),
            JsonValue::Str(s) if s == "false" => Val::Bool(false),
            other => {
                return Err(RtErr::new(
                    "arg_validation",
                    format!("{label} expects boolean, got {}", other.to_display_string()),
                ));
            }
        },
        "Null" => Val::Null,
        "Optional" => {
            let inner = base
                .strip_prefix("Optional<")
                .and_then(|s| s.strip_suffix('>'))
                .unwrap_or("String");
            return coerce_field_json(jv, inner, ctx, label);
        }
        _ => match jv {
            JsonValue::Null => Val::Null,
            JsonValue::Str(s) => Val::Str(s.clone()),
            JsonValue::Int(i) => Val::Str(i.to_string()),
            JsonValue::Bool(b) => Val::Str(b.to_string()),
            other => Val::Str(to_canonical_json(other)),
        },
    };
    let mut dummy = 0u64;
    check_refinement_chain(ty, &v, ctx, label, &mut dummy, "arg_validation")?;
    Ok(v)
}

struct ExecEnv<'a> {
    ctx: &'a SysCtx,
    tx_state: BTreeMap<String, Vec<BTreeMap<String, Val>>>,
    vars: BTreeMap<String, Val>,
    bindings: BTreeMap<String, String>,
    lookups: BTreeMap<String, String>,
    pre_rows: BTreeMap<String, BTreeMap<String, Val>>,
    dirty: BTreeSet<String>,
    saved: BTreeSet<String>,
    actor_param: Option<String>,
    trace: Vec<JsonValue>,
    step_ctr: u64,
    ret_val: Option<Val>,
}

impl<'a> ExecEnv<'a> {
    fn log(&mut self, line: usize, kind: &str, label: &str, detail: String, status: &str) {
        self.trace.push(obj(vec![
            ("line", JsonValue::Int(line as i128)),
            ("kind", JsonValue::Str(kind.to_string())),
            ("label", JsonValue::Str(label.to_string())),
            ("detail", JsonValue::Str(detail)),
            ("status", JsonValue::Str(status.to_string())),
        ]));
    }

    fn exec_stmts(&mut self, stmts: &[Stmt]) -> Result<(), RtErr> {
        for stmt in stmts {
            if let Some(binding) = stmt.written_binding().filter(|binding| self.saved.contains(*binding)) {
                return Err(RtErr::new(
                    "unsupported",
                    format!("cannot mutate binding {binding} after save"),
                ));
            }
            match stmt {
                Stmt::Lookup { binding, entity, key, reject, span, .. } => {
                    let kv = eval_expr(key, &self.vars, self.ctx, false, &mut self.step_ctr)?;
                    let Some(rows) = self.tx_state.get(entity) else {
                        let code = reject.clone().unwrap_or_else(|| "NOT_FOUND".to_string());
                        self.log(span.line, "lookup", binding, format!("{entity} missing table"), "reject");
                        return Err(RtErr::reject(code.clone(), format!("{entity}.get rejected with {code}")));
                    };
                    let found = rows
                        .iter()
                        .find(|r| r.get("id") == Some(&kv))
                        .cloned();
                    match found {
                        Some(row) => {
                            self.pre_rows.insert(binding.clone(), row.clone());
                            self.vars.insert(binding.clone(), Val::Row(row));
                            self.bindings.insert(binding.clone(), entity.clone());
                            self.lookups.insert(binding.clone(), entity.clone());
                            self.log(
                                span.line,
                                "lookup",
                                &format!("{binding} = Db.get({entity}, {})", kv.summary()),
                                format!("locked row {}", kv.summary()),
                                "ok",
                            );
                        }
                        None => {
                            let code = reject.clone().unwrap_or_else(|| "NOT_FOUND".to_string());
                            self.log(
                                span.line,
                                "lookup",
                                &format!("{binding} = Db.get({entity}, {})", kv.summary()),
                                format!("row not found -> reject({code})"),
                                "reject",
                            );
                            return Err(RtErr::reject(
                                code.clone(),
                                format!("{entity} row {} not found ({code})", kv.summary()),
                            ));
                        }
                    }
                }
                Stmt::Ensure { condition, source, reject, span, .. } => {
                    let ok = eval_expr(condition, &self.vars, self.ctx, false, &mut self.step_ctr)?;
                    if ok == Val::Bool(true) {
                        self.log(span.line, "require", source, "guard satisfied".to_string(), "ok");
                    } else {
                        let code = reject.clone().unwrap_or_else(|| "GUARD_FAILED".to_string());
                        self.log(
                            span.line,
                            "require",
                            source,
                            format!("guard failed -> reject({code})"),
                            "reject",
                        );
                        return Err(RtErr::reject(
                            code.clone(),
                            format!("Precondition `{source}` rejected with {code}"),
                        ));
                    }
                }
                Stmt::Let { binding, type_ref, value, source, span, .. } => {
                    let in_curr = type_ref
                        .as_deref()
                        .is_some_and(|t| is_currency(t, &self.ctx.refs));
                    let mut v = eval_expr(value, &self.vars, self.ctx, in_curr, &mut self.step_ctr)?;
                    if in_curr && v == Val::Int(0) {
                        v = Val::Currency(0);
                    }
                    if let Some(ty) = type_ref {
                        check_refinement_chain(ty, &v, self.ctx, binding, &mut self.step_ctr, "refinement")?;
                    }
                    self.log(
                        span.line,
                        "let",
                        &format!("let {binding} = {source}"),
                        format!("{binding} = {}", v.summary()),
                        "ok",
                    );
                    self.vars.insert(binding.clone(), v);
                }
                Stmt::Assign { target, op, value, source, span } => {
                    self.exec_assign(target, op, value, source, span.line)?;
                }
                Stmt::Construct { binding, entity, fields, span } => {
                    let Some(ent) = self.ctx.entities.get(entity).cloned() else {
                        return Err(RtErr::new("runtime_error", format!("unknown entity `{entity}`")));
                    };
                    let mut row = BTreeMap::new();
                    for (fname, fexpr, _) in fields {
                        let fty = ent
                            .fields
                            .iter()
                            .find(|f| &f.name == fname)
                            .map(|f| f.type_name.as_str())
                            .unwrap_or("");
                        let in_curr = is_currency(fty, &self.ctx.refs);
                        let mut v = eval_expr(fexpr, &self.vars, self.ctx, in_curr, &mut self.step_ctr)?;
                        if in_curr && v == Val::Int(0) {
                            v = Val::Currency(0);
                        }
                        if !fty.is_empty() {
                            check_refinement_chain(
                                fty,
                                &v,
                                self.ctx,
                                &format!("{binding}.{fname}"),
                                &mut self.step_ctr,
                                "refinement",
                            )?;
                        }
                        row.insert(fname.clone(), v);
                    }
                    self.vars.insert(binding.clone(), Val::Row(row));
                    self.bindings.insert(binding.clone(), ent.name.clone());
                    self.dirty.insert(binding.clone());
                    self.lookups.remove(binding);
                    self.pre_rows.remove(binding);
                    self.log(span.line, "construct", &format!("{binding} = {entity}(...)"), "constructed row".to_string(), "ok");
                }
                Stmt::If { condition, source, then_body, else_body, span } => {
                    let cond = eval_expr(condition, &self.vars, self.ctx, false, &mut self.step_ctr)?;
                    let taken = cond == Val::Bool(true);
                    self.log(
                        span.line,
                        "if",
                        &format!("if {source}"),
                        format!("branch: {}", if taken { "then" } else { "else" }),
                        "ok",
                    );
                    self.exec_stmts(if taken { then_body } else { else_body })?;
                }
                Stmt::While { condition, body, span, .. } => {
                    let mut iters = 0usize;
                    loop {
                        let cond = eval_expr(condition, &self.vars, self.ctx, false, &mut self.step_ctr)?;
                        match cond {
                            Val::Bool(false) => break,
                            Val::Bool(true) => {
                                iters += 1;
                                self.step_ctr += 1;
                                if iters > 10_000 || self.step_ctr > 100_000 {
                                    self.log(span.line, "while", "while", "step budget exceeded".to_string(), "error");
                                    return Err(RtErr::new("runtime_error", "while loop exceeded browser step budget"));
                                }
                                self.exec_stmts(body)?;
                            }
                            other => {
                                return Err(RtErr::new("type_error", format!("expected Bool in while condition, got {}", other.summary())));
                            }
                        }
                    }
                }
                Stmt::For { span, .. } => {
                    self.log(span.line, "unsupported", "for", "for-loop outside browser runtime subset".to_string(), "error");
                    return Err(RtErr::new("unsupported", "For loop is outside the browser live runtime subset"));
                }
                Stmt::Emit { stream, span, .. } => {
                    self.log(span.line, "unsupported", &format!("{stream}.emit"), "stream emit outside browser runtime subset".to_string(), "error");
                    return Err(RtErr::new("unsupported", format!("Stream emit `{stream}.emit` is outside the browser live runtime subset")));
                }
                Stmt::Delete { span, .. } | Stmt::Where { span, .. } | Stmt::Aggregate { span, .. } => {
                    self.log(span.line, "unsupported", "db", "statement outside browser runtime subset".to_string(), "error");
                    return Err(RtErr::new("unsupported", "Db.delete/where/aggregate is outside the browser live runtime subset"));
                }
                Stmt::Save { bindings, span } => {
                    let dirty;
                    let targets = if bindings.is_empty() {
                        dirty = self.dirty.iter().cloned().collect::<Vec<_>>();
                        &dirty
                    } else {
                        bindings
                    };
                    for b in targets {
                        self.persist_binding(b)?;
                    }
                    self.log(
                        span.line,
                        "save",
                        "Db.save",
                        format!("staged {} binding(s)", targets.len()),
                        "ok",
                    );
                }
                Stmt::Return { value, span } => {
                    let v = eval_expr(value, &self.vars, self.ctx, false, &mut self.step_ctr)?;
                    self.log(span.line, "return", "return", v.summary(), "ok");
                    self.ret_val = Some(v);
                }
                Stmt::Outcome { span, .. } => {
                    self.log(span.line, "outcome", "outcome", "recorded".to_string(), "ok");
                }
                Stmt::Patch { binding, span, .. } => {
                    self.log(span.line, "unsupported", binding, "patch statement outside browser runtime subset".to_string(), "error");
                    return Err(RtErr::new(
                        "unsupported",
                        "PatchStatement is outside the browser live runtime subset",
                    ));
                }
                Stmt::Other { kind, span } => {
                    self.log(span.line, "unsupported", kind, "statement outside browser runtime subset".to_string(), "error");
                    return Err(RtErr::new(
                        "unsupported",
                        format!("Statement `{kind}` is outside the browser live runtime subset"),
                    ));
                }
            }
        }
        Ok(())
    }

    fn exec_assign(&mut self, target: &Expr, op: &str, value: &Expr, source: &str, line: usize) -> Result<(), RtErr> {
        match target {
            Expr::Field(obj, fld) => {
                let Expr::Name(bname) = obj.as_ref() else {
                    return Err(RtErr::new("runtime_error", "nested field assignment unsupported"));
                };
                let ent_name = self
                    .bindings
                    .get(bname)
                    .cloned()
                    .ok_or_else(|| RtErr::new("runtime_error", format!("unknown binding `{bname}`")))?;
                let ent = self
                    .ctx
                    .entities
                    .get(&ent_name)
                    .cloned()
                    .ok_or_else(|| RtErr::new("runtime_error", format!("unknown entity `{ent_name}`")))?;
                let fty = ent
                    .fields
                    .iter()
                    .find(|f| &f.name == fld)
                    .map(|f| f.type_name.clone())
                    .unwrap_or_else(|| "Int".to_string());
                let in_curr = is_currency(&fty, &self.ctx.refs);
                let rhs_expr = if op == "+=" || op == "-=" {
                    Expr::Binary(Box::new(target.clone()), op[..1].to_string(), Box::new(value.clone()))
                } else {
                    value.clone()
                };
                let mut new_val = eval_expr(&rhs_expr, &self.vars, self.ctx, in_curr, &mut self.step_ctr)?;
                if in_curr && new_val == Val::Int(0) {
                    new_val = Val::Currency(0);
                }

                let Val::Row(mut row_map) = self
                    .vars
                    .get(bname)
                    .cloned()
                    .ok_or_else(|| RtErr::new("runtime_error", format!("missing binding `{bname}`")))?
                else {
                    return Err(RtErr::new("type_error", format!("`{bname}` is not a row")));
                };
                let old_val = row_map.get(fld).cloned().unwrap_or(Val::Null);

                // 1. State-machine transition check before mutation.
                if op == "=" && self.lookups.contains_key(bname) {
                    if let Some(td) = ent.transitions.iter().find(|t| &t.field == fld) {
                        if let (Val::Str(from_s), Val::Str(to_s)) = (&old_val, &new_val) {
                            if from_s != to_s {
                                let allowed = td
                                    .rules
                                    .iter()
                                    .any(|(f, ts)| f == from_s && ts.contains(to_s));
                                if !allowed {
                                    self.log(
                                        line,
                                        "transition",
                                        &format!("{bname}.{fld} = {source}"),
                                        format!("disallowed transition {from_s} -> {to_s}"),
                                        "error",
                                    );
                                    return Err(RtErr::new(
                                        "transition",
                                        format!(
                                            "Disallowed transition on {}.{fld}: {from_s} -> {to_s}",
                                            ent.name
                                        ),
                                    ));
                                }
                            }
                        }
                    }
                }

                // 2. Type bounds & refinement check.
                check_refinement_chain(
                    &fty,
                    &new_val,
                    self.ctx,
                    &format!("{bname}.{fld}"),
                    &mut self.step_ctr,
                    "refinement",
                )?;

                // 3. Apply mutation.
                row_map.insert(fld.clone(), new_val.clone());

                // 4. Field-level policy check.
                let actor_val = self.actor_param.as_ref().and_then(|ap| self.vars.get(ap)).cloned();
                if let Some(pols) = self.ctx.pols_by_ent.get(&ent.name) {
                    let fpols: Vec<&Policy> = pols
                        .iter()
                        .filter(|p| p.field.as_deref() == Some(fld.as_str()) && (p.action.is_none() || (p.action.as_deref() == Some("update") && self.pre_rows.contains_key(bname))))
                        .collect();
                    check_policy_list(
                        &fpols,
                        actor_val.as_ref(),
                        &row_map,
                        self.pre_rows.get(bname),
                        &self.vars,
                        self.ctx,
                        &mut self.step_ctr,
                    )?;
                }

                self.vars.insert(bname.clone(), Val::Row(row_map));
                self.dirty.insert(bname.clone());
                self.log(
                    line,
                    "assign",
                    &format!("{bname}.{fld} {op} {source}"),
                    format!("{} -> {}", old_val.summary(), new_val.summary()),
                    "ok",
                );
                Ok(())
            }
            Expr::Name(vname) => {
                let rhs_expr = if op == "+=" || op == "-=" {
                    Expr::Binary(Box::new(target.clone()), op[..1].to_string(), Box::new(value.clone()))
                } else {
                    value.clone()
                };
                let new_val = eval_expr(&rhs_expr, &self.vars, self.ctx, false, &mut self.step_ctr)?;
                self.log(
                    line,
                    "assign",
                    &format!("{vname} {op} {source}"),
                    new_val.summary(),
                    "ok",
                );
                self.vars.insert(vname.clone(), new_val);
                Ok(())
            }
            _ => Err(RtErr::new("runtime_error", "invalid assignment target")),
        }
    }

    fn persist_binding(&mut self, bname: &str) -> Result<(), RtErr> {
        if self.saved.contains(bname) {
            return Err(RtErr::new("unsupported", format!("duplicate save of binding {bname}")));
        }
        let Some(ent_name) = self.bindings.get(bname).cloned() else {
            return Err(RtErr::new("runtime_error", format!("unknown binding `{bname}`")));
        };
        let Some(Val::Row(row)) = self.vars.get(bname).cloned() else {
            return Err(RtErr::new("runtime_error", format!("missing row `{bname}`")));
        };
        let id = row.get("id").cloned();
        let table = self.tx_state.entry(ent_name).or_default();
        if let Some(pos) = id.and_then(|k| table.iter().position(|r| r.get("id") == Some(&k))) {
            table[pos] = row;
        } else {
            table.push(row);
        }
        self.saved.insert(bname.to_string());
        Ok(())
    }

    fn commit_checks(&mut self) -> Result<(), RtErr> {
        // Check policies against final rows before committing.
        let actor_val = self.actor_param.as_ref().and_then(|ap| self.vars.get(ap)).cloned();
        for (bname, ent_name) in &self.bindings {
            let Some(Val::Row(row_map)) = self.vars.get(bname) else {
                continue;
            };
            if let Some(pols) = self.ctx.pols_by_ent.get(ent_name) {
                let epols: Vec<&Policy> = pols.iter().filter(|p| {
                    let act = p.action.as_deref();
                    if self.lookups.contains_key(bname) {
                        p.field.is_none() && (matches!(act, None | Some("read"))
                            || (act == Some("update") && self.dirty.contains(bname)))
                    } else {
                        matches!(act, None | Some("create"))
                    }
                }).collect();
                check_policy_list(
                    &epols,
                    actor_val.as_ref(),
                    row_map,
                    self.pre_rows.get(bname),
                    &self.vars,
                    self.ctx,
                    &mut self.step_ctr,
                )?;
            }
        }
        // Flush any dirty/constructed bindings not explicitly saved only if Save wasn't used,
        // and verify invariants on ALL touched/saved rows.
        let to_check: BTreeSet<String> = self.dirty.union(&self.saved).cloned().collect();
        for bname in &to_check {
            if let (Some(ent_name), Some(Val::Row(row))) = (self.bindings.get(bname), self.vars.get(bname)) {
                if let Some(ent) = self.ctx.entities.get(ent_name) {
                    check_scoped_invariants(ent, row, self.pre_rows.get(bname), self.ctx)?;
                }
            }
        }
        // Check all declared unique constraints across committed tx_state.
        for (ent_name, rows) in &self.tx_state {
            let Some(ent) = self.ctx.entities.get(ent_name) else {
                continue;
            };
            for uniq in &ent.uniques {
                if uniq.where_expr.is_some() {
                    continue;
                }
                for i in 0..rows.len() {
                    for j in (i + 1)..rows.len() {
                        if uniq.fields.iter().all(|col| rows[i].get(col) == rows[j].get(col)) {
                            return Err(RtErr::new(
                                "unique",
                                format!("Unique constraint ({}) violated on {}", uniq.fields.join(", "), ent.name),
                            ));
                        }
                    }
                }
            }
        }
        Ok(())
    }
}

fn decode_tables(
    val: Option<&JsonValue>,
    ctx: &SysCtx,
) -> Result<BTreeMap<String, Vec<BTreeMap<String, Val>>>, RtErr> {
    let Some(obj_map) = val.and_then(JsonValue::as_object) else {
        return Ok(BTreeMap::new());
    };
    let mut out = BTreeMap::new();
    for (ent_name, arr_val) in obj_map {
        let Some(ent) = ctx.entities.get(ent_name) else {
            continue;
        };
        let mut rows = Vec::new();
        for item in arr_val.as_array().unwrap_or(&[]) {
            let Some(rmap) = item.as_object() else {
                continue;
            };
            let mut row = BTreeMap::new();
            for f in &ent.fields {
                if let Some(fv) = rmap.get(&f.name) {
                    row.insert(
                        f.name.clone(),
                        coerce_field_json(fv, &f.type_name, ctx, &format!("{ent_name}.{}", f.name))?,
                    );
                }
            }
            for (k, v) in rmap {
                row.entry(k.clone()).or_insert_with(|| match v {
                    JsonValue::Int(i) => Val::Int(*i),
                    JsonValue::Bool(b) => Val::Bool(*b),
                    JsonValue::Null => Val::Null,
                    JsonValue::Str(s) => Val::Str(s.clone()),
                    other => Val::Str(to_canonical_json(other)),
                });
            }
            rows.push(row);
        }
        out.insert(ent_name.clone(), rows);
    }
    Ok(out)
}

fn encode_tables(tables: &BTreeMap<String, Vec<BTreeMap<String, Val>>>) -> JsonValue {
    JsonValue::Object(
        tables
            .iter()
            .map(|(ent, rows)| {
                (
                    ent.clone(),
                    JsonValue::Array(rows.iter().map(|r| Val::Row(r.clone()).to_json()).collect()),
                )
            })
            .collect(),
    )
}

fn compute_diff(
    before: &BTreeMap<String, Vec<BTreeMap<String, Val>>>,
    after: &BTreeMap<String, Vec<BTreeMap<String, Val>>>,
) -> Vec<JsonValue> {
    let mut diffs = Vec::new();
    for (ent, a_rows) in after {
        let b_rows = before.get(ent).map(Vec::as_slice).unwrap_or(&[]);
        for a in a_rows {
            let id = a.get("id").cloned();
            let id_json = id.as_ref().map(Val::to_json).unwrap_or(JsonValue::Null);
            if let Some(b) = id.as_ref().and_then(|k| b_rows.iter().find(|r| r.get("id") == Some(k))) {
                if b != a {
                    diffs.push(obj(vec![
                        ("entity", JsonValue::Str(ent.clone())),
                        ("id", id_json),
                        ("kind", JsonValue::Str("updated".to_string())),
                        ("before", Val::Row(b.clone()).to_json()),
                        ("after", Val::Row(a.clone()).to_json()),
                    ]));
                }
            } else {
                diffs.push(obj(vec![
                    ("entity", JsonValue::Str(ent.clone())),
                    ("id", id_json),
                    ("kind", JsonValue::Str("created".to_string())),
                    ("before", JsonValue::Null),
                    ("after", Val::Row(a.clone()).to_json()),
                ]));
            }
        }
    }
    diffs
}

fn rollback_json(
    verified: bool,
    err: RtErr,
    orig_state: JsonValue,
    trace: Vec<JsonValue>,
) -> String {
    to_canonical_json(&obj(vec![
        ("ok", JsonValue::Bool(false)),
        ("verified", JsonValue::Bool(verified)),
        ("error_kind", JsonValue::Str(err.kind.to_string())),
        (
            "code",
            err.code.map(JsonValue::Str).unwrap_or(JsonValue::Null),
        ),
        ("error", JsonValue::Str(err.message)),
        ("state", orig_state),
        ("trace", JsonValue::Array(trace)),
        ("diff", JsonValue::Array(Vec::new())),
        ("return_value", JsonValue::Null),
    ]))
}

/// Execute one Loom contract transaction atomically against an in-memory relational state.
pub fn execute_to_json(req_json: &str) -> String {
    let req = match parse_json(req_json) {
        Ok(v) => v,
        Err(e) => {
            return rollback_json(
                false,
                RtErr::new("invalid_request", format!("invalid JSON request: {e}")),
                JsonValue::Object(BTreeMap::new()),
                Vec::new(),
            );
        }
    };
    let source = req.get("source").and_then(JsonValue::as_str).unwrap_or("");
    let cname = req.get("contract").and_then(JsonValue::as_str).unwrap_or("");
    let allow_unverified = req
        .get("allow_unverified")
        .and_then(JsonValue::as_bool)
        .unwrap_or(true);
    let orig_state_raw = req
        .get("state")
        .cloned()
        .unwrap_or_else(|| JsonValue::Object(BTreeMap::new()));

    let mut prog = if req.get("files").is_some() {
        match crate::load_project_from_json_value(&req) {
            Ok(loaded) => loaded.program,
            Err(e) => {
                let loc = e.file.as_deref().map(|f| format!("{f}:")).unwrap_or_default();
                return rollback_json(
                    false,
                    RtErr::new("parse_error", format!("{}: {} ({}Ln {})", e.code, e.message, loc, e.line)),
                    orig_state_raw,
                    Vec::new(),
                );
            }
        }
    } else {
        match parse_source(source) {
            Ok(p) => p,
            Err(e) => {
                return rollback_json(
                    false,
                    RtErr::new("parse_error", format!("{} (Ln {})", e.message, e.line)),
                    orig_state_raw,
                    Vec::new(),
                );
            }
        }
    };
    let verified = verify_program_constructive(&prog).passed;
    if skylang_core::ergonomics::needs_ergonomics_desugar(&prog) {
        if let Err(e) = skylang_core::ergonomics::desugar_ergonomics(&mut prog) {
            return rollback_json(
                false,
                RtErr::new("ergonomics_error", format!("{}: {} (Ln {})", e.code, e.message, e.span.line)),
                orig_state_raw,
                Vec::new(),
            );
        }
    }
    if !allow_unverified && !verified {
        return rollback_json(
            false,
            RtErr::new("unverified", "Contract failed static E3 verification"),
            orig_state_raw,
            Vec::new(),
        );
    }
    let Some(sys) = prog.systems.first() else {
        return rollback_json(
            verified,
            RtErr::new("runtime_error", "No system declared"),
            orig_state_raw,
            Vec::new(),
        );
    };
    let Some(con) = sys.contracts.iter().find(|c| c.name == cname) else {
        return rollback_json(
            verified,
            RtErr::new("runtime_error", format!("Unknown contract `{cname}`")),
            orig_state_raw,
            Vec::new(),
        );
    };

    let ctx = SysCtx::from_system(sys);
    let orig_tables = match decode_tables(req.get("state"), &ctx) {
        Ok(t) => t,
        Err(e) => return rollback_json(verified, e, orig_state_raw, Vec::new()),
    };
    let args_map = req.get("args").and_then(JsonValue::as_object);
    let mut vars = BTreeMap::new();
    let mut actor_param = None;

    for prm in &con.params {
        let Some(raw) = args_map.and_then(|m| m.get(&prm.name)) else {
            return rollback_json(
                verified,
                RtErr::new("arg_validation", format!("Missing parameter `{}`", prm.name)),
                orig_state_raw,
                Vec::new(),
            );
        };
        if let Some(pr) = ctx.principals.get(&prm.type_name) {
            if actor_param.is_none() {
                actor_param = Some(prm.name.clone());
            }
            let Some(pm) = raw.as_object() else {
                return rollback_json(
                    verified,
                    RtErr::new("arg_validation", format!("Principal `{}` must be an object", prm.name)),
                    orig_state_raw,
                    Vec::new(),
                );
            };
            let mut pro = BTreeMap::new();
            for f in &pr.fields {
                let Some(fv) = pm.get(&f.name) else {
                    return rollback_json(
                        verified,
                        RtErr::new(
                            "arg_validation",
                            format!("Missing field `{}.{}` on principal `{}`", pr.name, f.name, prm.name),
                        ),
                        orig_state_raw,
                        Vec::new(),
                    );
                };
                match coerce_field_json(fv, &f.type_name, &ctx, &format!("{}.{}", prm.name, f.name)) {
                    Ok(v) => {
                        pro.insert(f.name.clone(), v);
                    }
                    Err(e) => return rollback_json(verified, e, orig_state_raw, Vec::new()),
                }
            }
            vars.insert(prm.name.clone(), Val::Row(pro));
        } else {
            match coerce_field_json(raw, &prm.type_name, &ctx, &prm.name) {
                Ok(v) => {
                    vars.insert(prm.name.clone(), v);
                }
                Err(e) => return rollback_json(verified, e, orig_state_raw, Vec::new()),
            }
        }
    }

    let mut env = ExecEnv {
        ctx: &ctx,
        tx_state: orig_tables.clone(),
        vars,
        bindings: BTreeMap::new(),
        lookups: BTreeMap::new(),
        pre_rows: BTreeMap::new(),
        dirty: BTreeSet::new(),
        saved: BTreeSet::new(),
        actor_param,
        trace: Vec::new(),
        step_ctr: 0,
        ret_val: None,
    };

    if let Err(err) = env.exec_stmts(&con.body).and_then(|()| env.commit_checks()) {
        return rollback_json(verified, err, orig_state_raw, env.trace);
    }

    let diff = compute_diff(&orig_tables, &env.tx_state);
    to_canonical_json(&obj(vec![
        ("ok", JsonValue::Bool(true)),
        ("verified", JsonValue::Bool(verified)),
        ("state", encode_tables(&env.tx_state)),
        ("diff", JsonValue::Array(diff)),
        ("trace", JsonValue::Array(env.trace)),
        (
            "return_value",
            env.ret_val
                .as_ref()
                .map(Val::to_json)
                .unwrap_or(JsonValue::Null),
        ),
    ]))
}

#[cfg(test)]
mod tests {
    use super::*;

    const SAVE_ACCOUNT_AND_HOLD: &str = r#"system AccountHold:
  principal Operator:
    id: UUID
    org_id: UUID
  entity Account:
    id: UUID
    balance: Int
    invariant non_neg: balance >= 0
  entity Hold:
    id: UUID
    org_id: UUID
  store Db: Relational<Account, Hold>
  contract PlaceHold(actor: Operator, aid: UUID, hid: UUID):
    guarantee: Atomic
    acct = Db.get(Account, aid) else "NF"
    acct.balance = 75
    h = Hold(id: hid, org_id: actor.org_id)
    Db.save(acct, h)
"#;

    fn execute_save_test(source: &str, contract: &str, state: &JsonValue, args: &str, allow_unverified: bool) -> JsonValue {
        let req = obj(vec![
            ("source", JsonValue::Str(source.into())),
            ("contract", JsonValue::Str(contract.into())),
            ("state", state.clone()),
            ("args", parse_json(args).unwrap()),
            ("allow_unverified", JsonValue::Bool(allow_unverified)),
        ]);
        parse_json(&execute_to_json(&to_canonical_json(&req))).unwrap()
    }

    #[test]
    fn multi_argument_save_persists_both_rows_and_freezes_the_second() {
        let state = parse_json(r#"{"Account":[{"id":"acct-1","balance":100}],"Hold":[]}"#).unwrap();
        let args = r#"{"actor":{"id":"op-1","org_id":"org-1"},"aid":"acct-1","hid":"hold-1"}"#;
        let saved = execute_save_test(SAVE_ACCOUNT_AND_HOLD, "PlaceHold", &state, args, false);
        let expected = parse_json(r#"{"Account":[{"id":"acct-1","balance":75}],"Hold":[{"id":"hold-1","org_id":"org-1"}]}"#).unwrap();
        assert_eq!(saved.get("ok").and_then(JsonValue::as_bool), Some(true), "{saved:?}");
        assert_eq!(saved.get("state"), Some(&expected));

        let source = format!("{SAVE_ACCOUNT_AND_HOLD}    h.org_id = actor.org_id\n");
        let denied = execute_save_test(&source, "PlaceHold", &state, args, true);
        assert_eq!(denied.get("error_kind").and_then(JsonValue::as_str), Some("unsupported"), "{denied:?}");
        assert_eq!(denied.get("state"), Some(&state));
    }

    #[test]
    fn looked_up_row_mutation_after_save_rolls_back() {
        let source = r#"system GhostSave:
  principal Operator:
    id: UUID
    org_id: UUID
  entity Vault:
    id: UUID
    org_id: UUID
    balance: Int
    invariant non_neg: balance >= 0
  store Db: Relational<Vault>
  policy vault_tenant on Vault: row.org_id == actor.org_id
  contract EvilUpdate(actor: Operator, vid: UUID, victim_org: UUID):
    guarantee: Atomic
    v = Db.get(Vault, vid) else "NF"
    require v.org_id == actor.org_id else "DENY"
    v.balance = 0 - 999
    v.org_id = victim_org
    Db.save(v)
    v.balance = 0
    v.org_id = actor.org_id
"#;
        let state = parse_json(r#"{"Vault":[{"id":"v1","org_id":"org-1","balance":100}]}"#).unwrap();
        let args = r#"{"actor":{"id":"op-1","org_id":"org-1"},"vid":"v1","victim_org":"org-2"}"#;
        let denied = execute_save_test(source, "EvilUpdate", &state, args, true);
        assert_eq!(denied.get("error_kind").and_then(JsonValue::as_str), Some("unsupported"), "{denied:?}");
        assert_eq!(denied.get("state"), Some(&state));
    }

    #[test]
    fn duplicate_save_rolls_back() {
        let source = r#"system DuplicateSave:
  entity Vault:
    id: UUID
    balance: Int
  store Db: Relational<Vault>
  contract CreateVault(vid: UUID):
    guarantee: Atomic
    v = Vault(id: vid, balance: 10)
    Db.save(v)
    Db.save(v)
"#;
        let state = parse_json(r#"{"Vault":[]}"#).unwrap();
        let denied = execute_save_test(source, "CreateVault", &state, r#"{"vid":"v1"}"#, true);
        assert_eq!(denied.get("error_kind").and_then(JsonValue::as_str), Some("unsupported"), "{denied:?}");
        assert_eq!(denied.get("state"), Some(&state));
    }

    const WALLET_SRC: &str = r#"system WalletApp:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    reserved: Quantity
    invariant nonneg: balance >= 0
    invariant cover: balance >= reserved
  store Db: Relational<Wallet>

  contract Reserve(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 else "BAD_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance - w.reserved >= amount else "INSUFFICIENT"
    w.reserved = w.reserved + amount
    Db.save(w)

  contract UnsafeDebit(id: UUID, amount: Quantity):
    guarantee: Atomic
    w = Db.get(Wallet, id) else "NF"
    w.balance = w.balance - amount
    Db.save(w)
"#;

    #[test]
    fn seed_and_execute_atomic_rollback_and_invariant_guard() {
        let seeded = parse_json(&seed_state_to_json(WALLET_SRC)).unwrap();
        assert_eq!(seeded.get("ok").and_then(JsonValue::as_bool), Some(true));
        let tables = seeded.get("tables").unwrap().clone();
        let req_ok = obj(vec![
            ("source", JsonValue::Str(WALLET_SRC.to_string())),
            ("contract", JsonValue::Str("Reserve".to_string())),
            ("state", tables.clone()),
            (
                "args",
                obj(vec![
                    ("id", JsonValue::Str("wallet-1".to_string())),
                    ("amount", JsonValue::Int(25)),
                ]),
            ),
        ]);
        let res1 = parse_json(&execute_to_json(&to_canonical_json(&req_ok))).unwrap();
        assert_eq!(res1.get("ok").and_then(JsonValue::as_bool), Some(true));
        let st1 = res1.get("state").unwrap().clone();
        assert_eq!(
            st1.get("Wallet").unwrap().as_array().unwrap()[0]
                .get("reserved")
                .and_then(JsonValue::as_i128),
            Some(25)
        );
        assert_eq!(res1.get("diff").unwrap().as_array().unwrap().len(), 1);

        // Reject guard & keep state unchanged.
        let req_rej = obj(vec![
            ("source", JsonValue::Str(WALLET_SRC.to_string())),
            ("contract", JsonValue::Str("Reserve".to_string())),
            ("state", st1.clone()),
            (
                "args",
                obj(vec![
                    ("id", JsonValue::Str("wallet-1".to_string())),
                    ("amount", JsonValue::Int(999)),
                ]),
            ),
        ]);
        let res2 = parse_json(&execute_to_json(&to_canonical_json(&req_rej))).unwrap();
        assert_eq!(res2.get("ok").and_then(JsonValue::as_bool), Some(false));
        assert_eq!(res2.get("error_kind").and_then(JsonValue::as_str), Some("reject"));
        assert_eq!(res2.get("code").and_then(JsonValue::as_str), Some("INSUFFICIENT"));
        assert_eq!(res2.get("state"), Some(&st1));

        // Unverified contract still caught at commit by runtime invariant check & rolled back.
        let req_inv = obj(vec![
            ("source", JsonValue::Str(WALLET_SRC.to_string())),
            ("contract", JsonValue::Str("UnsafeDebit".to_string())),
            ("state", st1.clone()),
            (
                "args",
                obj(vec![
                    ("id", JsonValue::Str("wallet-1".to_string())),
                    ("amount", JsonValue::Int(500)),
                ]),
            ),
            ("allow_unverified", JsonValue::Bool(true)),
        ]);
        let res3 = parse_json(&execute_to_json(&to_canonical_json(&req_inv))).unwrap();
        assert_eq!(res3.get("ok").and_then(JsonValue::as_bool), Some(false));
        assert_eq!(res3.get("error_kind").and_then(JsonValue::as_str), Some("invariant"));
        assert_eq!(res3.get("state"), Some(&st1));
    }

    #[test]
    fn executes_currency_transitions_policies_refinements_elif_and_unique() {
        let src = r#"system Treasury:
  principal Actor:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  refine PosAmount: Currency(USD) where self >= 0.01 && self <= 5000.00

  entity Account:
    id: UUID
    orgId: UUID
    code: String
    balance: Currency(USD)
    st: Enum(Open, Closed)
    unique (orgId, code)
    transitions st:
      Open -> Closed
    invariant nonneg: balance >= 0.00

  store Db: Relational<Account>
  policy tenant on Account: actor.orgId == row.orgId || actor.role == Admin
  policy close_role on Account.st: actor.role == Admin

  contract Update(actor: Actor, id: UUID, delta: PosAmount, mode: Int):
    guarantee: Atomic
    a = Db.get(Account, id) else "NF"
    if (mode == 0):
      a.balance += delta
    elif (mode == 1):
      a.balance = a.balance
    else:
      a.st = Closed
    Db.save(a)

  contract Create(actor: Actor, orgId: UUID, code: String):
    guarantee: Atomic
    a = Account(id: UUID.generate(), orgId: orgId, code: code, balance: 10.50, st: Open)
    Db.save(a)

  contract Reopen(actor: Actor, id: UUID):
    guarantee: Atomic
    a = Db.get(Account, id) else "NF"
    a.st = Open
    Db.save(a)
"#;
        let seeded = parse_json(&seed_state_to_json(src)).unwrap();
        let tables = seeded.get("tables").unwrap().clone();
        let admin = seeded.get("default_actor").unwrap().clone();

        // Currency arithmetic: 100.00 + 12.50 = 112.50
        let req1 = obj(vec![
            ("source", JsonValue::Str(src.to_string())),
            ("contract", JsonValue::Str("Update".to_string())),
            ("state", tables.clone()),
            (
                "args",
                obj(vec![
                    ("actor", admin.clone()),
                    ("id", JsonValue::Str("account-1".to_string())),
                    ("delta", JsonValue::Str("12.50".to_string())),
                    ("mode", JsonValue::Int(0)),
                ]),
            ),
        ]);
        let r1 = parse_json(&execute_to_json(&to_canonical_json(&req1))).unwrap();
        assert_eq!(r1.get("ok").and_then(JsonValue::as_bool), Some(true));
        let st1 = r1.get("state").unwrap().clone();
        assert_eq!(
            st1.get("Account").unwrap().as_array().unwrap()[0]
                .get("balance")
                .and_then(JsonValue::as_str),
            Some("112.50")
        );

        // Policy rejection: Member accessing org-2 row.
        let member = obj(vec![
            ("id", JsonValue::Str("m1".to_string())),
            ("orgId", JsonValue::Str("org-1".to_string())),
            ("role", JsonValue::Str("Member".to_string())),
        ]);
        let req_pol = obj(vec![
            ("source", JsonValue::Str(src.to_string())),
            ("contract", JsonValue::Str("Update".to_string())),
            ("state", st1.clone()),
            (
                "args",
                obj(vec![
                    ("actor", member.clone()),
                    ("id", JsonValue::Str("account-2".to_string())),
                    ("delta", JsonValue::Str("1.00".to_string())),
                    ("mode", JsonValue::Int(1)),
                ]),
            ),
        ]);
        let r_pol = parse_json(&execute_to_json(&to_canonical_json(&req_pol))).unwrap();
        assert_eq!(r_pol.get("error_kind").and_then(JsonValue::as_str), Some("policy"));
        assert_eq!(r_pol.get("state"), Some(&st1));

        // Field policy rejection: Member closing account-1.
        let req_fpol = obj(vec![
            ("source", JsonValue::Str(src.to_string())),
            ("contract", JsonValue::Str("Update".to_string())),
            ("state", st1.clone()),
            (
                "args",
                obj(vec![
                    ("actor", member),
                    ("id", JsonValue::Str("account-1".to_string())),
                    ("delta", JsonValue::Str("1.00".to_string())),
                    ("mode", JsonValue::Int(2)),
                ]),
            ),
        ]);
        let r_fp = parse_json(&execute_to_json(&to_canonical_json(&req_fpol))).unwrap();
        assert_eq!(r_fp.get("error_kind").and_then(JsonValue::as_str), Some("policy"));

        // Transition check: close account-1 as Admin, then Reopen (Closed -> Open) rejects.
        let req_close = obj(vec![
            ("source", JsonValue::Str(src.to_string())),
            ("contract", JsonValue::Str("Update".to_string())),
            ("state", st1.clone()),
            (
                "args",
                obj(vec![
                    ("actor", admin.clone()),
                    ("id", JsonValue::Str("account-1".to_string())),
                    ("delta", JsonValue::Str("1.00".to_string())),
                    ("mode", JsonValue::Int(2)),
                ]),
            ),
        ]);
        let r_cl = parse_json(&execute_to_json(&to_canonical_json(&req_close))).unwrap();
        assert_eq!(r_cl.get("ok").and_then(JsonValue::as_bool), Some(true));
        let st_closed = r_cl.get("state").unwrap().clone();
        let req_reopen = obj(vec![
            ("source", JsonValue::Str(src.to_string())),
            ("contract", JsonValue::Str("Reopen".to_string())),
            ("state", st_closed),
            (
                "args",
                obj(vec![
                    ("actor", admin.clone()),
                    ("id", JsonValue::Str("account-1".to_string())),
                ]),
            ),
        ]);
        let r_ro = parse_json(&execute_to_json(&to_canonical_json(&req_reopen))).unwrap();
        assert_eq!(r_ro.get("error_kind").and_then(JsonValue::as_str), Some("transition"));

        // Refinement rejection on PosAmount = 0.00.
        let req_ref = obj(vec![
            ("source", JsonValue::Str(src.to_string())),
            ("contract", JsonValue::Str("Update".to_string())),
            ("state", st1.clone()),
            (
                "args",
                obj(vec![
                    ("actor", admin.clone()),
                    ("id", JsonValue::Str("account-1".to_string())),
                    ("delta", JsonValue::Str("0.00".to_string())),
                    ("mode", JsonValue::Int(0)),
                ]),
            ),
        ]);
        let r_rf = parse_json(&execute_to_json(&to_canonical_json(&req_ref))).unwrap();
        assert_eq!(r_rf.get("error_kind").and_then(JsonValue::as_str), Some("arg_validation"));

        // Unique constraint on Create.
        let req_uniq = obj(vec![
            ("source", JsonValue::Str(src.to_string())),
            ("contract", JsonValue::Str("Create".to_string())),
            ("state", st1),
            (
                "args",
                obj(vec![
                    ("actor", admin),
                    ("orgId", JsonValue::Str("org-1".to_string())),
                    ("code", JsonValue::Str("code-1".to_string())),
                ]),
            ),
        ]);
        let r_un = parse_json(&execute_to_json(&to_canonical_json(&req_uniq))).unwrap();
        assert_eq!(r_un.get("error_kind").and_then(JsonValue::as_str), Some("unique"));
    }

    #[test]
    fn seed_and_execute_virtual_project() {
        let ledger = r#"system MultiWallet:
  dof: 1
  entity Wallet:
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  store Db: Relational<Wallet>
"#;
        let main = r#"import "./ledger.lx"

system MultiWallet:
  contract Credit(id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 1000 else "BAD_AMT"
    w = Db.get(Wallet, id) else "NF"
    require w.balance <= 1000000 else "CAP"
    w.balance += amount
    Db.save(w)
"#;
        let files = obj(vec![
            ("ledger.lx", JsonValue::Str(ledger.to_string())),
            ("main.lx", JsonValue::Str(main.to_string())),
        ]);
        let seed_req = obj(vec![
            ("entry", JsonValue::Str("main.lx".to_string())),
            ("files", files.clone()),
        ]);
        let seeded = parse_json(&seed_project_to_json(&to_canonical_json(&seed_req))).unwrap();
        assert_eq!(seeded.get("ok").and_then(JsonValue::as_bool), Some(true));
        let tables = seeded.get("tables").unwrap().clone();
        let req = obj(vec![
            ("entry", JsonValue::Str("main.lx".to_string())),
            ("files", files),
            ("contract", JsonValue::Str("Credit".to_string())),
            ("state", tables),
            (
                "args",
                obj(vec![
                    ("id", JsonValue::Str("wallet-1".to_string())),
                    ("amount", JsonValue::Int(25)),
                ]),
            ),
        ]);
        let res = parse_json(&execute_to_json(&to_canonical_json(&req))).unwrap();
        assert_eq!(res.get("ok").and_then(JsonValue::as_bool), Some(true));
        assert_eq!(res.get("verified").and_then(JsonValue::as_bool), Some(true));
        assert_eq!(
            res.get("state").unwrap().get("Wallet").unwrap().as_array().unwrap()[0]
                .get("balance")
                .and_then(JsonValue::as_i128),
            Some(125)
        );
    }
    #[test]
    fn scoped_invariants_use_entry_snapshot() {
        let src = r#"system Scoped:
  entity Item:
    id: UUID
    n: Int
    invariant initial on create: n == 0
    invariant monotone on update: n >= old(n)
"#;
        let program = parse_source(src).unwrap();
        let sql = crate::emit_preview::emit_sql_preview(&program);
        assert!(!sql.contains("old(") && !sql.contains("_initial"), "{sql}");
        let ctx = SysCtx::from_system(&program.systems[0]);
        let ent = &program.systems[0].entities[0];
        let pre = BTreeMap::from([("n".into(), Val::Int(5))]);
        let row = BTreeMap::from([("n".into(), Val::Int(6))]);
        assert!(check_scoped_invariants(ent, &row, Some(&pre), &ctx).is_ok());
        assert!(check_scoped_invariants(ent, &pre, Some(&row), &ctx).is_err());
        assert!(check_scoped_invariants(ent, &row, None, &ctx).is_err());
        assert!(check_scoped_invariants(ent, &BTreeMap::from([("n".into(), Val::Int(0))]), None, &ctx).is_ok());
    }

    #[test]
    fn scoped_policies_select_action_and_use_snapshot() {
        let source = r#"system Scoped:
  principal Operator:
    id: UUID
  entity Item:
    id: UUID
    n: Int
    invariant initial on create: n == 0
    invariant monotone on update: n >= old(n)
  store Db: Relational<Item>
  policy create_zero on create Item: row.n == 0
  policy read_nonnegative on read Item: row.n >= 0
  policy update_once on update Item: row.n == old(row.n) + 1
  policy first_step on update Item.n: old(row.n) == 0
  contract Create(actor: Operator, id: UUID):
    guarantee: Atomic
    i = Item(id: id, n: 0)
    Db.save(i)
  contract Read(actor: Operator, id: UUID):
    guarantee: Atomic
    i = Db.get(Item, id) else "NF"
  contract Update(actor: Operator, id: UUID):
    guarantee: Atomic
    i = Db.get(Item, id) else "NF"
    i.n += 1
    Db.save(i)
"#;
        let run = |contract: &str, state| {
            let req = obj(vec![
                ("source", JsonValue::Str(source.into())),
                ("contract", JsonValue::Str(contract.into())),
                ("state", state),
                ("args", parse_json(r#"{"actor":{"id":"operator-1"},"id":"item-1"}"#).unwrap()),
            ]);
            parse_json(&execute_to_json(&to_canonical_json(&req))).unwrap()
        };
        let created = run("Create", parse_json(r#"{"Item":[]}"#).unwrap());
        assert_eq!(created.get("ok"), Some(&JsonValue::Bool(true)), "{created:?}");
        let state = created.get("state").unwrap();
        assert_eq!(run("Read", state.clone()).get("ok"), Some(&JsonValue::Bool(true)));
        let updated = run("Update", state.clone());
        assert_eq!(updated.get("ok"), Some(&JsonValue::Bool(true)), "{updated:?}");
        let denied = run("Update", updated.get("state").unwrap().clone());
        assert_eq!(denied.get("error_kind").and_then(JsonValue::as_str), Some("policy"));
    }

    #[test]
    fn construct_policies_check_final_rows_before_commit() {
        let source = r#"system EvilTenant:
  principal Operator:
    id: UUID
    org_id: UUID
  entity Vault:
    id: UUID
    org_id: UUID
    creator_id: UUID
    invariant present: id == id
  store Db: Relational<Vault>
  policy vault_tenant on Vault: row.org_id == actor.org_id
  policy creator_is_actor on create Vault: row.creator_id == actor.id
  contract SpoofCreate(actor: Operator, vid: UUID, victim_org: UUID, victim_user: UUID):
    guarantee: Atomic
    v = Vault(id: vid, org_id: actor.org_id, creator_id: actor.id)
    v.org_id = victim_org
    v.creator_id = victim_user
    Db.save(v)
"#;
        let state = parse_json(r#"{"Vault":[]}"#).unwrap();
        let run = |source: &str, org, user| {
            let req = obj(vec![
                ("source", JsonValue::Str(source.into())),
                ("contract", JsonValue::Str("SpoofCreate".into())),
                ("state", state.clone()),
                ("allow_unverified", JsonValue::Bool(true)),
                ("args", parse_json(&format!(
                    r#"{{"actor":{{"id":"operator-1","org_id":"org-1"}},"vid":"vault-1","victim_org":"{org}","victim_user":"{user}"}}"#
                )).unwrap()),
            ]);
            parse_json(&execute_to_json(&to_canonical_json(&req))).unwrap()
        };
        for (org, user) in [("org-victim", "user-victim"), ("org-1", "user-victim")] {
            let denied = run(source, org, user);
            assert_eq!(denied.get("error_kind").and_then(JsonValue::as_str), Some("policy"), "{denied:?}");
            assert_eq!(denied.get("state"), Some(&state));
        }

        let repaired = source
            .replace("org_id: actor.org_id, creator_id: actor.id", "org_id: victim_org, creator_id: victim_user")
            .replace("v.org_id = victim_org", "v.org_id = actor.org_id")
            .replace("v.creator_id = victim_user", "v.creator_id = actor.id");
        let created = run(&repaired, "org-victim", "user-victim");
        assert_eq!(created.get("ok").and_then(JsonValue::as_bool), Some(true), "{created:?}");

        let too_late = repaired.replace("    v.org_id = actor.org_id", "    Db.save(v)\n    v.org_id = actor.org_id");
        let denied = run(&too_late, "org-victim", "user-victim");
        assert_eq!(denied.get("error_kind").and_then(JsonValue::as_str), Some("unsupported"), "{denied:?}");
        assert_eq!(denied.get("state"), Some(&state));
    }

}
