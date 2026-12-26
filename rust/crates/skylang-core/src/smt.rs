//! Zero-dependency optional external Z3 SMT-LIB2 bridge (`R3`).
//!
//! SMT-LIB2 encoding and S-expression model parsing are pure Rust and 100%
//! Wasm-safe. Subprocess execution via `std::process::Command` is gated behind
//! `#[cfg(not(target_arch = "wasm32"))]`.
//!
//! Z3 remains strictly outside the proof-checking TCB (`skylang-e3`).

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::json::JsonValue;

use crate::ast::{Contract, Entity, Expr, Field, Pattern, Refinement, Stmt, System};
use crate::emit::{split_type_head_and_args, unwrap_optional, unwrap_ref};

// Numeric tower bounds matching `src/skylang/loom/semantics/numeric.py`.
const INT_MIN: i128 = -(1i128 << 31);
const INT_MAX: i128 = (1i128 << 31) - 1;
const QUANTITY_MIN: i128 = -((1i128 << 53) - 1);
const QUANTITY_MAX: i128 = (1i128 << 53) - 1;
const CURRENCY_MAX_MINOR: i128 = 999_999_999_999;
const CURRENCY_MIN_MINOR: i128 = -CURRENCY_MAX_MINOR;
const TIMESTAMP_MIN: i128 = 0;
const TIMESTAMP_MAX: i128 = 253_402_300_799_999;

/// Result of running an SMT-LIB2 query via an external `z3` binary.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SmtStatus {
    Unsat,
    Sat(BTreeMap<String, String>),
    Unknown(String),
    Unavailable(String),
}

impl SmtStatus {
    pub fn as_str(&self) -> &'static str {
        match self {
            SmtStatus::Unsat => "unsat",
            SmtStatus::Sat(_) => "sat",
            SmtStatus::Unknown(_) => "unknown",
            SmtStatus::Unavailable(_) => "unavailable",
        }
    }
}

/// One SMT-LIB2 verification obligation generated from a Loom contract.
#[derive(Debug, Clone)]
pub struct SmtObligation {
    pub system: String,
    pub contract: String,
    pub entity: String,
    pub invariant: String,
    pub script: String,
}

/// Result of checking one `SmtObligation`.
#[derive(Debug, Clone)]
pub struct SmtCheckResult {
    pub obligation: SmtObligation,
    pub status: SmtStatus,
}

/// Semantic world-diff classification for one entity across two revisions.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EntityWorldDiff {
    pub entity: String,
    pub relation: String, // "equivalent" | "tightened" | "relaxed" | "incomparable" | "added" | "removed" | "unknown"
    pub old_to_new_cex: BTreeMap<String, String>,
    pub new_to_old_cex: BTreeMap<String, String>,
}

impl EntityWorldDiff {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("entity".to_string(), JsonValue::Str(self.entity.clone()));
        m.insert("relation".to_string(), JsonValue::Str(self.relation.clone()));
        let o2n: BTreeMap<String, JsonValue> = self
            .old_to_new_cex
            .iter()
            .map(|(k, v)| (k.clone(), JsonValue::Str(v.clone())))
            .collect();
        let n2o: BTreeMap<String, JsonValue> = self
            .new_to_old_cex
            .iter()
            .map(|(k, v)| (k.clone(), JsonValue::Str(v.clone())))
            .collect();
        m.insert("old_to_new_cex".to_string(), JsonValue::Object(o2n));
        m.insert("new_to_old_cex".to_string(), JsonValue::Object(n2o));
        JsonValue::Object(m)
    }
}

/// Semantic world-diff report across two systems.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WorldDiffReport {
    pub old_system: String,
    pub new_system: String,
    pub entities: Vec<EntityWorldDiff>,
}

impl WorldDiffReport {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("old_system".to_string(), JsonValue::Str(self.old_system.clone()));
        m.insert("new_system".to_string(), JsonValue::Str(self.new_system.clone()));
        m.insert(
            "entities".to_string(),
            JsonValue::Array(self.entities.iter().map(EntityWorldDiff::to_json).collect()),
        );
        JsonValue::Object(m)
    }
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

fn smt_int(v: i128) -> String {
    if v < 0 {
        format!("(- {})", v.unsigned_abs())
    } else {
        v.to_string()
    }
}

fn smt_str_escape(s: &str) -> String {
    format!("\"{}\"", s.replace('"', "\"\""))
}

fn resolve_base_head<'a>(t: &'a str, refinements: &'a BTreeMap<String, Refinement>) -> &'a str {
    let unwrapped = unwrap_optional(t).unwrap_or(t);
    let (head, _) = split_type_head_and_args(unwrapped);
    let mut cur = head;
    let mut seen = BTreeSet::new();
    while let Some(rf) = refinements.get(cur) {
        if !seen.insert(cur) {
            break;
        }
        let inner = unwrap_optional(&rf.base_type).unwrap_or(&rf.base_type);
        let (next_h, _) = split_type_head_and_args(inner);
        cur = next_h;
    }
    cur
}

fn smt_sort_for_type(t: &str, refinements: &BTreeMap<String, Refinement>) -> &'static str {
    let head = resolve_base_head(t, refinements);
    if unwrap_ref(t).is_some() {
        return "String";
    }
    match head {
        "Bool" => "Bool",
        "Int" | "Quantity" | "Currency" | "Timestamp" => "Int",
        _ => "String",
    }
}

fn bounds_for_head(head: &str) -> Option<(i128, i128)> {
    match head {
        "Int" => Some((INT_MIN, INT_MAX)),
        "Quantity" => Some((QUANTITY_MIN, QUANTITY_MAX)),
        "Currency" => Some((CURRENCY_MIN_MINOR, CURRENCY_MAX_MINOR)),
        "Timestamp" => Some((TIMESTAMP_MIN, TIMESTAMP_MAX)),
        _ => None,
    }
}

fn field_enum_args(f: &Field) -> Vec<String> {
    if !f.type_args.is_empty() {
        return f.type_args.clone();
    }
    let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
    let (_, args) = split_type_head_and_args(inner);
    args.into_iter().map(str::to_string).collect()
}

fn norm_op(op: &str) -> &str {
    match op {
        "and" => "&&",
        "or" => "||",
        "not" => "!",
        other => other,
    }
}

/// Encode a Loom expression as an SMT-LIB2 term string.
pub fn encode_expr_smt2(
    expr: &Expr,
    var_map: &BTreeMap<String, String>,
    enum_values: &BTreeSet<String>,
) -> Result<String, String> {
    match expr {
        Expr::BoolLit(b) => Ok(if *b { "true" } else { "false" }.to_string()),
        Expr::IntLit(i) => Ok(smt_int(*i)),
        Expr::DecimalLit(d) => Ok(smt_int(decimal_to_minor_units(d))),
        Expr::StrLit(s) => Ok(smt_str_escape(s)),
        Expr::NullLit => Ok("\"\"".to_string()),
        Expr::Name(n) => {
            if let Some(mapped) = var_map.get(n) {
                Ok(mapped.clone())
            } else if enum_values.contains(n) {
                Ok(smt_str_escape(n))
            } else {
                Err(format!("unbound symbol '{n}' in SMT-LIB2 encoding"))
            }
        }
        Expr::Field(obj, field) => {
            if let Expr::Name(on) = obj.as_ref() {
                let key = format!("{on}.{field}");
                if let Some(mapped) = var_map.get(&key) {
                    return Ok(mapped.clone());
                }
            }
            if field == "isNone" {
                let inner = encode_expr_smt2(obj, var_map, enum_values)?;
                return Ok(format!("(= {inner} \"\")"));
            }
            if field == "isSome" {
                let inner = encode_expr_smt2(obj, var_map, enum_values)?;
                return Ok(format!("(not (= {inner} \"\"))"));
            }
            if field == "unwrap" {
                return encode_expr_smt2(obj, var_map, enum_values);
            }
            Err(format!("unsupported field access '{field}' in SMT-LIB2 encoding"))
        }
        Expr::Unary(op, inner) => {
            let s = encode_expr_smt2(inner, var_map, enum_values)?;
            match norm_op(op) {
                "!" => Ok(format!("(not {s})")),
                "-" => Ok(format!("(- {s})")),
                other => Err(format!("unsupported unary op '{other}' in SMT-LIB2")),
            }
        }
        Expr::Binary(left, op, right) => {
            let l = encode_expr_smt2(left, var_map, enum_values)?;
            let r = encode_expr_smt2(right, var_map, enum_values)?;
            match norm_op(op) {
                "+" => Ok(format!("(+ {l} {r})")),
                "-" => Ok(format!("(- {l} {r})")),
                "*" => Ok(format!("(* {l} {r})")),
                "/" => Ok(format!("(div {l} {r})")),
                "%" => Ok(format!("(mod {l} {r})")),
                "==" => Ok(format!("(= {l} {r})")),
                "!=" => Ok(format!("(not (= {l} {r}))")),
                "<" => Ok(format!("(< {l} {r})")),
                "<=" => Ok(format!("(<= {l} {r})")),
                ">" => Ok(format!("(> {l} {r})")),
                ">=" => Ok(format!("(>= {l} {r})")),
                "&&" => Ok(format!("(and {l} {r})")),
                "||" => Ok(format!("(or {l} {r})")),
                "==>" => Ok(format!("(=> {l} {r})")),
                other => Err(format!("unsupported binary op '{other}' in SMT-LIB2")),
            }
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            let c = encode_expr_smt2(condition, var_map, enum_values)?;
            let t = encode_expr_smt2(then_expr, var_map, enum_values)?;
            let e = encode_expr_smt2(else_expr, var_map, enum_values)?;
            Ok(format!("(ite {c} {t} {e})"))
        }
        Expr::Call(func, args) => match (func.as_str(), args.as_slice()) {
            ("abs", [a]) => {
                let s = encode_expr_smt2(a, var_map, enum_values)?;
                Ok(format!("(ite (< {s} 0) (- {s}) {s})"))
            }
            ("min", [a, b]) => {
                let l = encode_expr_smt2(a, var_map, enum_values)?;
                let r = encode_expr_smt2(b, var_map, enum_values)?;
                Ok(format!("(ite (<= {l} {r}) {l} {r})"))
            }
            ("max", [a, b]) => {
                let l = encode_expr_smt2(a, var_map, enum_values)?;
                let r = encode_expr_smt2(b, var_map, enum_values)?;
                Ok(format!("(ite (>= {l} {r}) {l} {r})"))
            }
            ("str.len", [a]) => {
                let s = encode_expr_smt2(a, var_map, enum_values)?;
                Ok(format!("(str.len {s})"))
            }
            ("some", [a]) => encode_expr_smt2(a, var_map, enum_values),
            ("unwrapOr", [a, _b]) => encode_expr_smt2(a, var_map, enum_values),
            ("distinct", slice) if slice.len() >= 2 => {
                let rendered: Vec<String> = slice
                    .iter()
                    .map(|a| encode_expr_smt2(a, var_map, enum_values))
                    .collect::<Result<_, _>>()?;
                Ok(format!("(distinct {})", rendered.join(" ")))
            }
            _ => Err(format!("unsupported call '{func}' in SMT-LIB2")),
        },
        Expr::Match { expr: subject, arms } => {
            let subj = encode_expr_smt2(subject, var_map, enum_values)?;
            let mut acc: Option<String> = None;
            for arm in arms.iter().rev() {
                let body_s = encode_expr_smt2(&arm.body, var_map, enum_values)?;
                let mut cond_parts = Vec::new();
                match &arm.pattern {
                    Pattern::Wildcard => {}
                    Pattern::Var(v) => {
                        if enum_values.contains(v) {
                            cond_parts.push(format!("(= {subj} {})", smt_str_escape(v)));
                        }
                    }
                    Pattern::IntLit(i) => cond_parts.push(format!("(= {subj} {})", smt_int(*i))),
                    Pattern::DecimalLit(d) => {
                        cond_parts.push(format!("(= {subj} {})", smt_int(decimal_to_minor_units(d))))
                    }
                    Pattern::StrLit(s) => cond_parts.push(format!("(= {subj} {})", smt_str_escape(s))),
                    Pattern::Constructor { name, .. } => {
                        cond_parts.push(format!("(= {subj} {})", smt_str_escape(name)));
                    }
                }
                if let Some(ref g) = arm.guard {
                    cond_parts.push(encode_expr_smt2(g, var_map, enum_values)?);
                }
                acc = Some(match (cond_parts.is_empty(), acc) {
                    (true, _) => body_s,
                    (false, Some(else_s)) => {
                        let cond = if cond_parts.len() == 1 {
                            cond_parts[0].clone()
                        } else {
                            format!("(and {})", cond_parts.join(" "))
                        };
                        format!("(ite {cond} {body_s} {else_s})")
                    }
                    (false, None) => body_s,
                });
            }
            acc.ok_or_else(|| "empty match expression in SMT-LIB2".to_string())
        }
        other => Err(format!("unsupported expression in SMT-LIB2: {other:?}")),
    }
}

/// Encode entity invariant entailment (`old_ent` invariants => `new_ent` invariants).
pub fn encode_entity_entailment_smt2(
    old_ent: &Entity,
    new_ent: &Entity,
    refinements: &BTreeMap<String, Refinement>,
    timeout_ms: u64,
) -> Result<String, String> {
    let mut lines = vec![
        "(set-logic ALL)".to_string(),
        format!("(set-option :timeout {timeout_ms})"),
    ];
    let mut decls: BTreeMap<String, (&Field, String)> = BTreeMap::new();
    let mut enum_values: BTreeSet<String> = BTreeSet::new();

    for fld in old_ent.fields.iter().chain(new_ent.fields.iter()) {
        let head = resolve_base_head(&fld.type_name, refinements);
        if head == "Enum" {
            for v in field_enum_args(fld) {
                enum_values.insert(v);
            }
        }
        decls
            .entry(fld.name.clone())
            .or_insert_with(|| (fld, smt_sort_for_type(&fld.type_name, refinements).to_string()));
    }

    let mut var_map = BTreeMap::new();
    for (name, (fld, sort)) in &decls {
        lines.push(format!("(declare-const {name} {sort})"));
        var_map.insert(name.clone(), name.clone());
        let head = resolve_base_head(&fld.type_name, refinements);
        if let Some((lo, hi)) = bounds_for_head(head) {
            lines.push(format!("(assert (and (>= {name} {}) (<= {name} {})))", smt_int(lo), smt_int(hi)));
        }
        if head == "Enum" {
            let vals = field_enum_args(fld);
            if !vals.is_empty() {
                let disj: Vec<String> = vals
                    .iter()
                    .map(|v| format!("(= {name} {})", smt_str_escape(v)))
                    .collect();
                lines.push(format!("(assert (or {}))", disj.join(" ")));
            }
        }
    }

    for inv in &old_ent.invariants {
        if inv.scope.is_some() {
            continue;
        }
        let e = encode_expr_smt2(&inv.expr, &var_map, &enum_values)?;
        lines.push(format!("(assert {e})"));
    }

    let mut new_terms = Vec::new();
    for inv in &new_ent.invariants {
        if inv.scope.is_some() {
            continue;
        }
        new_terms.push(encode_expr_smt2(&inv.expr, &var_map, &enum_values)?);
    }
    if new_terms.is_empty() {
        lines.push("(assert false)".to_string());
    } else if new_terms.len() == 1 {
        lines.push(format!("(assert (not {}))", new_terms[0]));
    } else {
        lines.push(format!("(assert (not (and {})))", new_terms.join(" ")));
    }
    lines.push("(check-sat)".to_string());
    lines.push("(get-model)".to_string());
    Ok(lines.join("\n"))
}

/// Encode joint satisfiability (`ours` invariants AND `theirs` invariants) for 3-way merge.
pub fn encode_entity_joint_sat_smt2(
    ours_ent: &Entity,
    theirs_ent: &Entity,
    refinements: &BTreeMap<String, Refinement>,
    timeout_ms: u64,
) -> Result<String, String> {
    let mut lines = vec![
        "(set-logic ALL)".to_string(),
        format!("(set-option :timeout {timeout_ms})"),
    ];
    let mut decls: BTreeMap<String, (&Field, String)> = BTreeMap::new();
    let mut enum_values: BTreeSet<String> = BTreeSet::new();

    for fld in ours_ent.fields.iter().chain(theirs_ent.fields.iter()) {
        let head = resolve_base_head(&fld.type_name, refinements);
        if head == "Enum" {
            for v in field_enum_args(fld) {
                enum_values.insert(v);
            }
        }
        decls
            .entry(fld.name.clone())
            .or_insert_with(|| (fld, smt_sort_for_type(&fld.type_name, refinements).to_string()));
    }

    let mut var_map = BTreeMap::new();
    for (name, (fld, sort)) in &decls {
        lines.push(format!("(declare-const {name} {sort})"));
        var_map.insert(name.clone(), name.clone());
        let head = resolve_base_head(&fld.type_name, refinements);
        if let Some((lo, hi)) = bounds_for_head(head) {
            lines.push(format!("(assert (and (>= {name} {}) (<= {name} {})))", smt_int(lo), smt_int(hi)));
        }
        if head == "Enum" {
            let vals = field_enum_args(fld);
            if !vals.is_empty() {
                let disj: Vec<String> = vals
                    .iter()
                    .map(|v| format!("(= {name} {})", smt_str_escape(v)))
                    .collect();
                lines.push(format!("(assert (or {}))", disj.join(" ")));
            }
        }
    }

    for inv in ours_ent.invariants.iter().chain(theirs_ent.invariants.iter()) {
        if inv.scope.is_some() {
            continue;
        }
        let e = encode_expr_smt2(&inv.expr, &var_map, &enum_values)?;
        lines.push(format!("(assert {e})"));
    }
    lines.push("(check-sat)".to_string());
    lines.push("(get-model)".to_string());
    Ok(lines.join("\n"))
}

/// Encode bidirectional semantic `WorldDiff` checks (`old => new`, `new => old`).
pub fn encode_entity_world_diff_smt2(
    old_ent: &Entity,
    new_ent: &Entity,
    refinements: &BTreeMap<String, Refinement>,
    timeout_ms: u64,
) -> Result<(String, String), String> {
    let o2n = encode_entity_entailment_smt2(old_ent, new_ent, refinements, timeout_ms)?;
    let n2o = encode_entity_entailment_smt2(new_ent, old_ent, refinements, timeout_ms)?;
    Ok((o2n, n2o))
}

#[derive(Clone)]
struct SymPath {
    decls: Vec<String>,
    asserts: Vec<String>,
    var_map: BTreeMap<String, String>,
    initial_fields: BTreeMap<(String, String), String>, // (binding, field) -> initial sym at lookup
    bindings: BTreeMap<String, String>, // binding -> entity name
    constructed_bindings: BTreeSet<String>,
    mutated_fields: BTreeSet<(String, String)>, // (binding, field)
    ver: usize,
}

impl SymPath {
    fn fresh(&mut self, prefix: &str) -> String {
        self.ver += 1;
        format!("{prefix}_{}", self.ver)
    }
}

fn collect_enum_values(system: &System) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    for e in &system.entities {
        for f in &e.fields {
            let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
            let (head, _) = split_type_head_and_args(inner);
            if head == "Enum" {
                for v in field_enum_args(f) {
                    out.insert(v);
                }
            }
        }
    }
    for p in &system.principals {
        for f in &p.fields {
            let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
            let (head, _) = split_type_head_and_args(inner);
            if head == "Enum" {
                for v in field_enum_args(f) {
                    out.insert(v);
                }
            }
        }
    }
    out
}

fn declare_field_constraints(
    sym: &str,
    fld: &Field,
    refinements: &BTreeMap<String, Refinement>,
    enum_values: &BTreeSet<String>,
    decls: &mut Vec<String>,
    asserts: &mut Vec<String>,
) {
    let sort = smt_sort_for_type(&fld.type_name, refinements);
    decls.push(format!("(declare-const {sym} {sort})"));
    let head = resolve_base_head(&fld.type_name, refinements);
    if let Some((lo, hi)) = bounds_for_head(head) {
        asserts.push(format!("(assert (and (>= {sym} {}) (<= {sym} {})))", smt_int(lo), smt_int(hi)));
    }
    if head == "Enum" {
        let vals = field_enum_args(fld);
        if !vals.is_empty() {
            let disj: Vec<String> = vals
                .iter()
                .map(|v| format!("(= {sym} {})", smt_str_escape(v)))
                .collect();
            asserts.push(format!("(assert (or {}))", disj.join(" ")));
        }
    }
    // Enforce refinement predicates along the refinement chain.
    let mut cur = split_type_head_and_args(unwrap_optional(&fld.type_name).unwrap_or(&fld.type_name)).0;
    let mut seen = BTreeSet::new();
    while let Some(rf) = refinements.get(cur) {
        if !seen.insert(cur) {
            break;
        }
        let mut rmap = BTreeMap::new();
        rmap.insert("self".to_string(), sym.to_string());
        if let Ok(pred_s) = encode_expr_smt2(&rf.predicate, &rmap, enum_values) {
            asserts.push(format!("(assert {pred_s})"));
        }
        let inner = unwrap_optional(&rf.base_type).unwrap_or(&rf.base_type);
        cur = split_type_head_and_args(inner).0;
    }
}

fn sym_exec_stmts(
    stmts: &[Stmt],
    mut paths: Vec<SymPath>,
    entities: &BTreeMap<&str, &Entity>,
    refinements: &BTreeMap<String, Refinement>,
    enum_values: &BTreeSet<String>,
) -> Result<Vec<SymPath>, String> {
    for stmt in stmts {
        let mut next_paths = Vec::new();
        for mut path in paths {
            match stmt {
                Stmt::Lookup {
                    binding, entity, ..
                } => {
                    let Some(ent) = entities.get(entity.as_str()) else {
                        return Err(format!("unknown entity '{entity}'"));
                    };
                    path.bindings.insert(binding.clone(), entity.clone());
                    for fld in &ent.fields {
                        let sym = path.fresh(&format!("{binding}_{}", fld.name));
                        declare_field_constraints(&sym, fld, refinements, enum_values, &mut path.decls, &mut path.asserts);
                        path.var_map.insert(format!("{binding}.{}", fld.name), sym.clone());
                        path.initial_fields.insert((binding.clone(), fld.name.clone()), sym);
                    }
                    for inv in &ent.invariants {
                        if inv.scope.is_some() {
                            continue;
                        }
                        let mut inv_map = path.var_map.clone();
                        for fld in &ent.fields {
                            if let Some(s) = path.var_map.get(&format!("{binding}.{}", fld.name)) {
                                inv_map.insert(fld.name.clone(), s.clone());
                            }
                        }
                        let e = encode_expr_smt2(&inv.expr, &inv_map, enum_values)?;
                        path.asserts.push(format!("(assert {e})"));
                    }
                    next_paths.push(path);
                }
                Stmt::Construct {
                    binding,
                    entity,
                    fields,
                    ..
                } => {
                    let Some(ent) = entities.get(entity.as_str()) else {
                        return Err(format!("unknown entity '{entity}'"));
                    };
                    path.bindings.insert(binding.clone(), entity.clone());
                    path.constructed_bindings.insert(binding.clone());
                    for (fname, fexpr, _) in fields {
                        let fld = ent
                            .fields
                            .iter()
                            .find(|f| f.name == *fname)
                            .ok_or_else(|| format!("unknown field {entity}.{fname}"))?;
                        let sort = smt_sort_for_type(&fld.type_name, refinements);
                        let sym = path.fresh(&format!("{binding}_{fname}"));
                        path.decls.push(format!("(declare-const {sym} {sort})"));
                        let val_s = encode_expr_smt2(fexpr, &path.var_map, enum_values)?;
                        path.asserts.push(format!("(assert (= {sym} {val_s}))"));
                        path.var_map.insert(format!("{binding}.{fname}"), sym);
                        path.mutated_fields.insert((binding.clone(), fname.clone()));
                    }
                    next_paths.push(path);
                }
                Stmt::Ensure { condition, .. } => {
                    let c = encode_expr_smt2(condition, &path.var_map, enum_values)?;
                    path.asserts.push(format!("(assert {c})"));
                    next_paths.push(path);
                }
                Stmt::Let {
                    binding,
                    type_ref,
                    value,
                    ..
                } => {
                    let val_s = encode_expr_smt2(value, &path.var_map, enum_values)?;
                    let sort = type_ref
                        .as_deref()
                        .map(|t| smt_sort_for_type(t, refinements))
                        .unwrap_or("Int");
                    let sym = path.fresh(&format!("let_{binding}"));
                    path.decls.push(format!("(declare-const {sym} {sort})"));
                    path.asserts.push(format!("(assert (= {sym} {val_s}))"));
                    path.var_map.insert(binding.clone(), sym);
                    next_paths.push(path);
                }
                Stmt::Assign {
                    target, op, value, ..
                } => {
                    if let Expr::Field(obj, fname) = target {
                        if let Expr::Name(bn) = obj.as_ref() {
                            let ent_name = path
                                .bindings
                                .get(bn)
                                .cloned()
                                .ok_or_else(|| format!("unknown binding '{bn}'"))?;
                            let ent = entities[ent_name.as_str()];
                            let fld = ent
                                .fields
                                .iter()
                                .find(|f| f.name == *fname)
                                .ok_or_else(|| format!("unknown field {ent_name}.{fname}"))?;
                            let prev = path
                                .var_map
                                .get(&format!("{bn}.{fname}"))
                                .cloned()
                                .ok_or_else(|| format!("unbound field {bn}.{fname}"))?;
                            let rhs = encode_expr_smt2(value, &path.var_map, enum_values)?;
                            let sort = smt_sort_for_type(&fld.type_name, refinements);
                            let nxt = path.fresh(&format!("{bn}_{fname}"));
                            path.decls.push(format!("(declare-const {nxt} {sort})"));
                            let expr_s = match op.as_str() {
                                "=" => rhs,
                                "+=" => format!("(+ {prev} {rhs})"),
                                "-=" => format!("(- {prev} {rhs})"),
                                other => return Err(format!("unsupported assign op '{other}'")),
                            };
                            path.asserts.push(format!("(assert (= {nxt} {expr_s}))"));
                            path.var_map.insert(format!("{bn}.{fname}"), nxt);
                            path.mutated_fields.insert((bn.clone(), fname.clone()));
                        }
                    }
                    next_paths.push(path);
                }
                Stmt::If {
                    condition,
                    then_body,
                    else_body,
                    ..
                } => {
                    let c = encode_expr_smt2(condition, &path.var_map, enum_values)?;
                    let mut then_p = path.clone();
                    then_p.asserts.push(format!("(assert {c})"));
                    let t_res = sym_exec_stmts(then_body, vec![then_p], entities, refinements, enum_values)?;
                    next_paths.extend(t_res);
                    let mut else_p = path;
                    else_p.asserts.push(format!("(assert (not {c}))"));
                    let e_res = sym_exec_stmts(else_body, vec![else_p], entities, refinements, enum_values)?;
                    next_paths.extend(e_res);
                }
                Stmt::Where { binding, .. } => {
                    let sym = path.fresh(&format!("where_{binding}"));
                    path.decls.push(format!("(declare-const {sym} Int)"));
                    path.var_map.insert(binding.clone(), sym);
                    next_paths.push(path);
                }
                Stmt::Aggregate { binding, method, .. } => {
                    let sym = path.fresh(&format!("agg_{binding}"));
                    path.decls.push(format!("(declare-const {sym} Int)"));
                    if method == "count" {
                        path.asserts.push(format!("(assert (>= {sym} 0))"));
                    }
                    path.var_map.insert(binding.clone(), sym);
                    next_paths.push(path);
                }
                Stmt::Patch { .. } => {
                    next_paths.push(path);
                }
                Stmt::Save { .. }
                | Stmt::Delete { .. }
                | Stmt::Emit { .. }
                | Stmt::Return { .. }
                | Stmt::Outcome { .. } => {
                    next_paths.push(path);
                }
                other => {
                    return Err(format!("unsupported statement in SMT-LIB2 contract encoder: {other:?}"));
                }
            }
        }
        paths = next_paths;
    }
    Ok(paths)
}

/// Encode all post-state invariant & overflow obligations for a contract.
pub fn encode_contract_obligations_smt2(
    system: &System,
    contract: &Contract,
    timeout_ms: u64,
) -> Result<Vec<SmtObligation>, String> {
    let entities: BTreeMap<&str, &Entity> =
        system.entities.iter().map(|e| (e.name.as_str(), e)).collect();
    let refinements: BTreeMap<String, Refinement> = system
        .refinements
        .iter()
        .map(|r| (r.name.clone(), r.clone()))
        .collect();
    let enum_values = collect_enum_values(system);

    let mut init = SymPath {
        decls: Vec::new(),
        asserts: Vec::new(),
        var_map: BTreeMap::new(),
        initial_fields: BTreeMap::new(),
        bindings: BTreeMap::new(),
        constructed_bindings: BTreeSet::new(),
        mutated_fields: BTreeSet::new(),
        ver: 0,
    };
    let mut principal_param: Option<(String, String)> = None;
    for p in &system.principals {
        for param in &contract.params {
            if param.type_name == p.name {
                principal_param = Some((param.name.clone(), p.name.clone()));
                for fld in &p.fields {
                    let sym = init.fresh(&format!("param_{}_{}", param.name, fld.name));
                    declare_field_constraints(&sym, fld, &refinements, &enum_values, &mut init.decls, &mut init.asserts);
                    init.var_map.insert(format!("{}.{}", param.name, fld.name), sym);
                }
            }
        }
    }
    for param in &contract.params {
        if system.principals.iter().any(|p| p.name == param.type_name) {
            continue;
        }
        let fake_field = Field {
            name: param.name.clone(),
            type_name: param.type_name.clone(),
            type_args: param.type_args.clone(),
            span: crate::ast::Span::zero(),
        };
        let sym = format!("param_{}", param.name);
        declare_field_constraints(&sym, &fake_field, &refinements, &enum_values, &mut init.decls, &mut init.asserts);
        init.var_map.insert(param.name.clone(), sym);
    }

    let paths = sym_exec_stmts(&contract.body, vec![init], &entities, &refinements, &enum_values)?;
    let mut obligations = Vec::new();
    for (pidx, path) in paths.iter().enumerate() {
        let mut mutated_bindings: BTreeSet<&str> = BTreeSet::new();
        for (b, _) in &path.mutated_fields {
            mutated_bindings.insert(b.as_str());
        }
        for b in mutated_bindings {
            let Some(ent_name) = path.bindings.get(b) else { continue };
            let Some(ent) = entities.get(ent_name.as_str()) else { continue };
            let mut post_map = path.var_map.clone();
            for fld in &ent.fields {
                if let Some(s) = path.var_map.get(&format!("{b}.{}", fld.name)) {
                    post_map.insert(fld.name.clone(), s.clone());
                }
            }
            for inv in &ent.invariants {
                if inv.scope.is_some() {
                    continue;
                }
                let pred = encode_expr_smt2(&inv.expr, &post_map, &enum_values)?;
                let mut script_lines = vec![
                    "(set-logic ALL)".to_string(),
                    format!("(set-option :timeout {timeout_ms})"),
                ];
                script_lines.extend(path.decls.iter().cloned());
                script_lines.extend(path.asserts.iter().cloned());
                script_lines.push(format!("(assert (not {pred}))"));
                script_lines.push("(check-sat)".to_string());
                script_lines.push("(get-model)".to_string());
                obligations.push(SmtObligation {
                    system: system.name.clone(),
                    contract: contract.name.clone(),
                    entity: ent_name.clone(),
                    invariant: if paths.len() == 1 {
                        inv.name.clone()
                    } else {
                        format!("{}#path{pidx}", inv.name)
                    },
                    script: script_lines.join("\n"),
                });
            }
            // Check numeric overflow bounds on mutated numeric fields.
            for (mb, mf) in &path.mutated_fields {
                if mb != b {
                    continue;
                }
                let Some(fld) = ent.fields.iter().find(|f| f.name == *mf) else { continue };
                let head = resolve_base_head(&fld.type_name, &refinements);
                let Some((lo, hi)) = bounds_for_head(head) else { continue };
                let Some(sym) = path.var_map.get(&format!("{b}.{mf}")) else { continue };
                let mut script_lines = vec![
                    "(set-logic ALL)".to_string(),
                    format!("(set-option :timeout {timeout_ms})"),
                ];
                script_lines.extend(path.decls.iter().cloned());
                script_lines.extend(path.asserts.iter().cloned());
                script_lines.push(format!("(assert (not (and (>= {sym} {}) (<= {sym} {}))))", smt_int(lo), smt_int(hi)));
                script_lines.push("(check-sat)".to_string());
                script_lines.push("(get-model)".to_string());
                obligations.push(SmtObligation {
                    system: system.name.clone(),
                    contract: contract.name.clone(),
                    entity: ent_name.clone(),
                    invariant: format!("overflow.{b}.{mf}"),
                    script: script_lines.join("\n"),
                });
            }
            // Check state-machine transition rules on mutated fields of looked-up bindings.
            if !path.constructed_bindings.contains(b) {
                for tr in &ent.transitions {
                    if !path.mutated_fields.contains(&(b.to_string(), tr.field.clone())) {
                        continue;
                    }
                    let Some(pre_sym) = path.initial_fields.get(&(b.to_string(), tr.field.clone())) else {
                        continue;
                    };
                    let Some(post_sym) = path.var_map.get(&format!("{b}.{}", tr.field)) else {
                        continue;
                    };
                    let mut allowed = vec![format!("(= {post_sym} {pre_sym})")];
                    for (from_st, to_list) in &tr.rules {
                        for to_st in to_list {
                            allowed.push(format!(
                                "(and (= {pre_sym} {}) (= {post_sym} {}))",
                                smt_str_escape(from_st),
                                smt_str_escape(to_st)
                            ));
                        }
                    }
                    let mut script_lines = vec![
                        "(set-logic ALL)".to_string(),
                        format!("(set-option :timeout {timeout_ms})"),
                    ];
                    script_lines.extend(path.decls.iter().cloned());
                    script_lines.extend(path.asserts.iter().cloned());
                    script_lines.push(format!("(assert (not (or {})))", allowed.join(" ")));
                    script_lines.push("(check-sat)".to_string());
                    script_lines.push("(get-model)".to_string());
                    obligations.push(SmtObligation {
                        system: system.name.clone(),
                        contract: contract.name.clone(),
                        entity: ent_name.clone(),
                        invariant: format!("transition.{b}.{}", tr.field),
                        script: script_lines.join("\n"),
                    });
                }
            }
            // Check declared policies when a principal parameter is present.
            if let Some((ref p_param, _)) = principal_param {
                let is_create = path.constructed_bindings.contains(b);
                for pol in &system.policies {
                    if pol.entity != *ent_name {
                        continue;
                    }
                    let action_match = match pol.action.as_deref() {
                        Some("create") => is_create,
                        Some("update") => !is_create,
                        Some("read") => false,
                        _ => true,
                    };
                    if !action_match {
                        continue;
                    }
                    let mut pol_map = path.var_map.clone();
                    for fld in &ent.fields {
                        if let Some(s) = path.var_map.get(&format!("{b}.{}", fld.name)) {
                            pol_map.insert(format!("row.{}", fld.name), s.clone());
                        }
                    }
                    if let Some(pr) = system.principals.iter().find(|pr| {
                        contract.params.iter().any(|cp| cp.name == *p_param && cp.type_name == pr.name)
                    }) {
                        for fld in &pr.fields {
                            if let Some(s) = path.var_map.get(&format!("{p_param}.{}", fld.name)) {
                                pol_map.insert(format!("actor.{}", fld.name), s.clone());
                            }
                        }
                    }
                    if let Ok(pol_s) = encode_expr_smt2(&pol.expr, &pol_map, &enum_values) {
                        let mut script_lines = vec![
                            "(set-logic ALL)".to_string(),
                            format!("(set-option :timeout {timeout_ms})"),
                        ];
                        script_lines.extend(path.decls.iter().cloned());
                        script_lines.extend(path.asserts.iter().cloned());
                        script_lines.push(format!("(assert (not {pol_s}))"));
                        script_lines.push("(check-sat)".to_string());
                        script_lines.push("(get-model)".to_string());
                        obligations.push(SmtObligation {
                            system: system.name.clone(),
                            contract: contract.name.clone(),
                            entity: ent_name.clone(),
                            invariant: format!("policy.{}.{b}", pol.name),
                            script: script_lines.join("\n"),
                        });
                    }
                }
            }
        }
        // Check contract-level `ensures` postconditions.
        for (eidx, ens) in contract.ensures.iter().enumerate() {
            if let Ok(ens_s) = encode_expr_smt2(ens, &path.var_map, &enum_values) {
                let mut script_lines = vec![
                    "(set-logic ALL)".to_string(),
                    format!("(set-option :timeout {timeout_ms})"),
                ];
                script_lines.extend(path.decls.iter().cloned());
                script_lines.extend(path.asserts.iter().cloned());
                script_lines.push(format!("(assert (not {ens_s}))"));
                script_lines.push("(check-sat)".to_string());
                script_lines.push("(get-model)".to_string());
                obligations.push(SmtObligation {
                    system: system.name.clone(),
                    contract: contract.name.clone(),
                    entity: contract.name.clone(),
                    invariant: format!("ensures.{eidx}"),
                    script: script_lines.join("\n"),
                });
            }
        }
    }
    Ok(obligations)
}

// ---------- Pure Rust S-expression parser for Z3 stdout ----------

#[derive(Debug, Clone, PartialEq, Eq)]
enum SExpr {
    Atom(String),
    Str(String),
    List(Vec<SExpr>),
}

fn tokenize_sexpr(input: &str) -> Vec<SExpr> {
    let chars: Vec<char> = input.chars().collect();
    let mut i = 0;

    fn parse_list(chars: &[char], i: &mut usize) -> Vec<SExpr> {
        let mut items = Vec::new();
        while *i < chars.len() {
            let c = chars[*i];
            if c.is_whitespace() {
                *i += 1;
                continue;
            }
            if c == ';' {
                while *i < chars.len() && chars[*i] != '\n' {
                    *i += 1;
                }
                continue;
            }
            if c == '(' {
                *i += 1;
                let sub = parse_list(chars, i);
                items.push(SExpr::List(sub));
                continue;
            }
            if c == ')' {
                *i += 1;
                break;
            }
            if c == '"' {
                *i += 1;
                let mut s = String::new();
                while *i < chars.len() {
                    if chars[*i] == '"' {
                        if *i + 1 < chars.len() && chars[*i + 1] == '"' {
                            s.push('"');
                            *i += 2;
                        } else {
                            *i += 1;
                            break;
                        }
                    } else {
                        s.push(chars[*i]);
                        *i += 1;
                    }
                }
                items.push(SExpr::Str(s));
                continue;
            }
            let start = *i;
            while *i < chars.len()
                && !chars[*i].is_whitespace()
                && chars[*i] != '('
                && chars[*i] != ')'
            {
                *i += 1;
            }
            let atom: String = chars[start..*i].iter().collect();
            items.push(SExpr::Atom(atom));
        }
        items
    }

    parse_list(&chars, &mut i)
}

fn format_sexpr_value(val: &SExpr) -> String {
    match val {
        SExpr::Atom(a) => a.clone(),
        SExpr::Str(s) => s.clone(),
        SExpr::List(xs) => {
            if xs.len() == 2 {
                if let (SExpr::Atom(op), SExpr::Atom(num)) = (&xs[0], &xs[1]) {
                    if op == "-" {
                        return format!("-{num}");
                    }
                }
            }
            let inner: Vec<String> = xs.iter().map(format_sexpr_value).collect();
            format!("({})", inner.join(" "))
        }
    }
}

/// Parse stdout returned by `z3 -smt2 -in` into `SmtStatus`.
pub fn parse_z3_output(stdout: &str) -> SmtStatus {
    let trimmed = stdout.trim();
    let Some(first_line) = trimmed.lines().next().map(str::trim) else {
        return SmtStatus::Unknown("empty z3 output".to_string());
    };
    match first_line {
        "unsat" => SmtStatus::Unsat,
        "unknown" => SmtStatus::Unknown("z3 returned unknown".to_string()),
        "sat" => {
            let mut model = BTreeMap::new();
            let rest = trimmed.split_once('\n').map(|(_, r)| r).unwrap_or("");
            let exprs = tokenize_sexpr(rest);
            for expr in exprs {
                if let SExpr::List(entries) = expr {
                    for entry in entries {
                        if let SExpr::List(parts) = entry {
                            if parts.len() == 5 {
                                if let (SExpr::Atom(kw), SExpr::Atom(name)) = (&parts[0], &parts[1]) {
                                    if kw == "define-fun" {
                                        model.insert(name.clone(), format_sexpr_value(&parts[4]));
                                    }
                                }
                            }
                        }
                    }
                }
            }
            SmtStatus::Sat(model)
        }
        other => SmtStatus::Unknown(format!("unexpected z3 response: {other}")),
    }
}

// ---------- Native subprocess runner (non-Wasm only) ----------

#[cfg(not(target_arch = "wasm32"))]
pub mod native {
    use std::collections::BTreeMap;
    use std::env;
    use std::io::Write;
    use std::path::{Path, PathBuf};
    use std::process::{Command, Stdio};

    use crate::ast::{Contract, Entity, Refinement, System};

    use super::{
        encode_contract_obligations_smt2, encode_entity_entailment_smt2,
        encode_entity_world_diff_smt2, parse_z3_output, EntityWorldDiff, SmtCheckResult,
        SmtStatus, WorldDiffReport,
    };

    /// Locate an optional external `z3` binary without Python.
    pub fn find_z3_binary() -> Option<PathBuf> {
        if let Ok(explicit) = env::var("SKYLANG_Z3_BIN") {
            let p = PathBuf::from(explicit);
            if p.is_file() {
                return Some(p);
            }
        }
        if let Some(paths) = env::var_os("PATH") {
            for dir in env::split_paths(&paths) {
                for cand in ["z3.exe", "z3"] {
                    let p = dir.join(cand);
                    if p.is_file() {
                        return Some(p);
                    }
                }
            }
        }
        for rel in [".venv/bin/z3.exe", ".venv/bin/z3", ".venv/Scripts/z3.exe"] {
            let p = PathBuf::from(rel);
            if p.is_file() {
                return Some(p);
            }
        }
        None
    }

    /// Execute an SMT-LIB2 script via external `z3 -smt2 -in` over stdin/stdout pipes.
    pub fn run_z3_smt2(script: &str, z3_override: Option<&Path>) -> SmtStatus {
        let bin = match z3_override {
            Some(p) => p.to_path_buf(),
            None => match find_z3_binary() {
                Some(p) => p,
                None => {
                    return SmtStatus::Unavailable(
                        "external z3 binary not found (set SKYLANG_Z3_BIN or add z3 to PATH)"
                            .to_string(),
                    );
                }
            },
        };
        let mut child = match Command::new(&bin)
            .args(["-smt2", "-in"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
        {
            Ok(c) => c,
            Err(e) => return SmtStatus::Unavailable(format!("failed to spawn {}: {e}", bin.display())),
        };
        if let Some(mut stdin) = child.stdin.take() {
            if let Err(e) = stdin.write_all(script.as_bytes()) {
                return SmtStatus::Unknown(format!("failed to write SMT-LIB2 to z3 stdin: {e}"));
            }
        }
        let out = match child.wait_with_output() {
            Ok(o) => o,
            Err(e) => return SmtStatus::Unknown(format!("failed waiting on z3: {e}")),
        };
        let stdout = String::from_utf8_lossy(&out.stdout);
        parse_z3_output(&stdout)
    }

    /// Check whether `old_ent` invariants entail `new_ent` invariants using Z3.
    pub fn check_entity_entailment_z3(
        old_ent: &Entity,
        new_ent: &Entity,
        refinements: &BTreeMap<String, Refinement>,
        timeout_ms: u64,
    ) -> (bool, BTreeMap<String, String>) {
        let script = match encode_entity_entailment_smt2(old_ent, new_ent, refinements, timeout_ms) {
            Ok(s) => s,
            Err(e) => {
                let mut m = BTreeMap::new();
                m.insert("reason".to_string(), e);
                return (false, m);
            }
        };
        match run_z3_smt2(&script, None) {
            SmtStatus::Unsat => (true, BTreeMap::new()),
            SmtStatus::Sat(model) => (false, model),
            SmtStatus::Unknown(reason) | SmtStatus::Unavailable(reason) => {
                let mut m = BTreeMap::new();
                m.insert("reason".to_string(), reason);
                (false, m)
            }
        }
    }

    /// Verify all encoded SMT-LIB2 obligations for a contract using external `z3`.
    pub fn verify_contract_obligations_z3(
        system: &System,
        contract: &Contract,
        timeout_ms: u64,
    ) -> Result<Vec<SmtCheckResult>, String> {
        let obs = encode_contract_obligations_smt2(system, contract, timeout_ms)?;
        let mut results = Vec::with_capacity(obs.len());
        for ob in obs {
            let status = run_z3_smt2(&ob.script, None);
            results.push(SmtCheckResult {
                obligation: ob,
                status,
            });
        }
        Ok(results)
    }

    /// Classify semantic `WorldDiff` across all entities of two systems via Z3.
    pub fn world_diff_systems_z3(
        old_sys: &System,
        new_sys: &System,
        timeout_ms: u64,
    ) -> Result<WorldDiffReport, String> {
        let mut refs: BTreeMap<String, Refinement> = BTreeMap::new();
        for r in old_sys.refinements.iter().chain(new_sys.refinements.iter()) {
            refs.insert(r.name.clone(), r.clone());
        }
        let old_map: BTreeMap<&str, &Entity> =
            old_sys.entities.iter().map(|e| (e.name.as_str(), e)).collect();
        let new_map: BTreeMap<&str, &Entity> =
            new_sys.entities.iter().map(|e| (e.name.as_str(), e)).collect();

        let mut entities = Vec::new();
        for old_ent in &old_sys.entities {
            if !new_map.contains_key(old_ent.name.as_str()) {
                entities.push(EntityWorldDiff {
                    entity: old_ent.name.clone(),
                    relation: "removed".to_string(),
                    old_to_new_cex: BTreeMap::new(),
                    new_to_old_cex: BTreeMap::new(),
                });
            }
        }
        for new_ent in &new_sys.entities {
            let Some(old_ent) = old_map.get(new_ent.name.as_str()) else {
                entities.push(EntityWorldDiff {
                    entity: new_ent.name.clone(),
                    relation: "added".to_string(),
                    old_to_new_cex: BTreeMap::new(),
                    new_to_old_cex: BTreeMap::new(),
                });
                continue;
            };
            let (o2n_script, n2o_script) =
                encode_entity_world_diff_smt2(old_ent, new_ent, &refs, timeout_ms)?;
            let o2n = run_z3_smt2(&o2n_script, None);
            let n2o = run_z3_smt2(&n2o_script, None);
            let (relation, o2n_cex, n2o_cex) = match (o2n, n2o) {
                (SmtStatus::Unsat, SmtStatus::Unsat) => ("equivalent", BTreeMap::new(), BTreeMap::new()),
                (SmtStatus::Sat(c1), SmtStatus::Unsat) => ("tightened", c1, BTreeMap::new()),
                (SmtStatus::Unsat, SmtStatus::Sat(c2)) => ("relaxed", BTreeMap::new(), c2),
                (SmtStatus::Sat(c1), SmtStatus::Sat(c2)) => ("incomparable", c1, c2),
                _ => ("unknown", BTreeMap::new(), BTreeMap::new()),
            };
            entities.push(EntityWorldDiff {
                entity: new_ent.name.clone(),
                relation: relation.to_string(),
                old_to_new_cex: o2n_cex,
                new_to_old_cex: n2o_cex,
            });
        }
        Ok(WorldDiffReport {
            old_system: old_sys.name.clone(),
            new_system: new_sys.name.clone(),
            entities,
        })
    }
}
