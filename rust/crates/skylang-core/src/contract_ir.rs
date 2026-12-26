//! Canonical contract IR (`skylang.contract_ir.v1.5`), the source binding for E3 v2 certificates.
//!
//! Independent twin of `src/skylang/loom/ir/contract_ir.py`; format in
//! `docs/E3_CONTRACT_IR_V1.md`. Neither front end is trusted: the two must produce
//! byte-identical canonical JSON (`tests/test_e3_contract_ir_parity.py`), and the E3 checker
//! derives every obligation from the IR. Anything outside the modelled fragment becomes
//! `["other"]`, which the checker treats as unprovable.

use std::collections::BTreeMap;

use skylang_e3::json::{canonical_hash, JsonValue};

use crate::ast::{Expr, Program, Stmt};

pub const SCHEMA: &str = "skylang.contract_ir.v1.5";

fn s(v: &str) -> JsonValue {
    JsonValue::Str(v.to_string())
}

fn arr(items: Vec<JsonValue>) -> JsonValue {
    JsonValue::Array(items)
}

fn ty(name: &str) -> JsonValue {
    JsonValue::Str(name.chars().filter(|c| !c.is_whitespace()).collect())
}

fn op(o: &str) -> JsonValue {
    s(match o {
        "and" => "&&",
        "or" => "||",
        "not" => "!",
        other => other,
    })
}

pub fn expr_ir(e: &Expr) -> JsonValue {
    match e {
        Expr::IntLit(i) => arr(vec![s("int"), JsonValue::Int(*i)]),
        Expr::DecimalLit(d) => arr(vec![s("dec"), s(d)]),
        Expr::StrLit(v) => arr(vec![s("str"), s(v)]),
        Expr::BoolLit(b) => arr(vec![s("bool"), JsonValue::Bool(*b)]),
        Expr::NullLit => arr(vec![s("none")]),
        Expr::Name(n) => arr(vec![s("name"), s(n)]),
        Expr::Field(obj, f) => arr(vec![s("field"), expr_ir(obj), s(f)]),
        Expr::Unary(o, inner) => arr(vec![s("un"), op(o), expr_ir(inner)]),
        Expr::Binary(l, o, r) => arr(vec![s("bin"), op(o), expr_ir(l), expr_ir(r)]),
        Expr::Call(name, args) => arr(vec![s("call"), s(name), arr(args.iter().map(expr_ir).collect())]),
        Expr::IfExpr { .. }
        | Expr::Index(_, _)
        | Expr::Quantifier { .. }
        | Expr::Comprehension { .. }
        | Expr::Match { .. }
        | Expr::Patch { .. } => {
            arr(vec![s("other")])
        }
    }
}

fn path(e: &Expr) -> Option<String> {
    match e {
        Expr::Name(n) => Some(n.clone()),
        Expr::Field(obj, f) => path(obj).map(|b| format!("{b}.{f}")),
        _ => None,
    }
}

pub fn stmt_ir(st: &Stmt) -> JsonValue {
    match st {
        Stmt::Lookup { binding, entity, key, .. } => arr(vec![s("lookup"), s(binding), s(entity), expr_ir(key)]),
        Stmt::Ensure { condition, .. } => arr(vec![s("ensure"), expr_ir(condition)]),
        Stmt::Let { binding, type_ref, value, .. } => arr(vec![
            s("let"),
            s(binding),
            type_ref.as_deref().map(ty).unwrap_or(JsonValue::Null),
            expr_ir(value),
        ]),
        Stmt::Assign { target, op: o, value, .. } => match path(target) {
            Some(t) => arr(vec![s("assign"), s(&t), s(o), expr_ir(value)]),
            None => arr(vec![s("other")]),
        },
        Stmt::Construct { binding, entity, fields, .. } => {
            let fs = fields.iter().map(|(k, v, _)| arr(vec![s(k), expr_ir(v)])).collect();
            arr(vec![s("construct"), s(binding), s(entity), arr(fs)])
        }
        Stmt::If { condition, then_body, else_body, .. } => arr(vec![
            s("if"),
            expr_ir(condition),
            body(then_body),
            body(else_body),
        ]),
        Stmt::Save { .. } => arr(vec![s("save")]), // filtered out by `body`
        Stmt::Return { value, .. } => arr(vec![s("return"), expr_ir(value)]),
        Stmt::Outcome { .. } => arr(vec![s("outcome")]),
        Stmt::For { .. }
        | Stmt::While { .. }
        | Stmt::Emit { .. }
        | Stmt::Delete { .. }
        | Stmt::Where { .. }
        | Stmt::Aggregate { .. }
        | Stmt::Patch { .. }
        | Stmt::Other { .. } => arr(vec![s("other")]),
    }
}

/// Saves are omitted: no obligation depends on them, and Python's indented syntax inserts
/// implicit saves that this front end does not model.
fn body(stmts: &[Stmt]) -> JsonValue {
    arr(stmts.iter().filter(|x| !matches!(x, Stmt::Save { .. })).map(stmt_ir).collect())
}

fn obj(pairs: Vec<(&str, JsonValue)>) -> JsonValue {
    JsonValue::Object(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect::<BTreeMap<_, _>>())
}

/// Fallible contract IR emission that runs idempotent ergonomics desugaring first so
/// certificates bind to canonical Loom nodes (matching Python `compile.py`).
pub fn try_contract_ir(prog: &Program) -> Result<Option<JsonValue>, crate::ergonomics::ErgonomicsError> {
    if crate::ergonomics::needs_ergonomics_desugar(prog) {
        let mut desugared = prog.clone();
        crate::ergonomics::desugar_ergonomics(&mut desugared)?;
        return Ok(contract_ir_inner(&desugared));
    }
    Ok(contract_ir_inner(prog))
}

/// IR of the first system (the one both E3 provers analyse), or `None` without a system.
pub fn contract_ir(prog: &Program) -> Option<JsonValue> {
    try_contract_ir(prog).ok().flatten()
}

fn contract_ir_inner(prog: &Program) -> Option<JsonValue> {
    let sys = prog.systems.first()?;
    let entities = sys
        .entities
        .iter()
        .map(|ent| {
            let transitions = ent
                .transitions
                .iter()
                .map(|t| {
                    let mut edges: Vec<(String, String)> = t
                        .rules
                        .iter()
                        .flat_map(|(from, tos)| tos.iter().map(move |to| (from.clone(), to.clone())))
                        .collect();
                    edges.sort();
                    let edges = edges.into_iter().map(|(a, b)| arr(vec![s(&a), s(&b)])).collect();
                    arr(vec![s(&t.field), arr(edges)])
                })
                .collect();
            obj(vec![
                ("name", s(&ent.name)),
                ("fields", arr(ent.fields.iter().map(|f| arr(vec![s(&f.name), ty(&f.type_name)])).collect())),
                (
                    "invariants",
                    arr(ent
                        .invariants
                        .iter()
                        .map(|i| match i.scope.as_deref() {
                            Some(sc) => arr(vec![s(&i.name), expr_ir(&i.expr), s(sc)]),
                            None => arr(vec![s(&i.name), expr_ir(&i.expr)]),
                        })
                        .collect()),
                ),
                ("transitions", arr(transitions)),
            ])
        })
        .collect();
    let policies = sys
        .policies
        .iter()
        .map(|p| {
            let field = p.field.as_deref().map(s).unwrap_or(JsonValue::Null);
            match p.action.as_deref() {
                Some(act) => arr(vec![s(&p.name), s(&p.entity), field, expr_ir(&p.expr), s(act)]),
                None => arr(vec![s(&p.name), s(&p.entity), field, expr_ir(&p.expr)]),
            }
        })
        .collect();
    let contracts = sys
        .contracts
        .iter()
        .map(|c| {
            let mut pairs = vec![
                ("name", s(&c.name)),
                ("params", arr(c.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect())),
                ("body", body(&c.body)),
            ];
            if !c.ensures.is_empty() {
                pairs.push(("ensures", arr(c.ensures.iter().map(expr_ir).collect())));
            }
            obj(pairs)
        })
        .collect();
    let mut sigs: Vec<_> = sys.functions.iter().collect();
    sigs.sort_by(|a, b| a.name.cmp(&b.name));
    let functions = sigs
        .into_iter()
        .map(|f| {
            arr(vec![
                s(&f.name),
                arr(f.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
                ty(&f.return_type),
                arr(f.requires.iter().map(expr_ir).collect()),
                arr(f.ensures.iter().map(expr_ir).collect()),
            ])
        })
        .collect();
    let principals = sys
        .principals
        .iter()
        .map(|p| {
            let fs = p.fields.iter().map(|f| arr(vec![s(&f.name), ty(&f.type_name)])).collect();
            arr(vec![s(&p.name), arr(fs)])
        })
        .collect();
    let refinements = sys
        .refinements
        .iter()
        .map(|r| arr(vec![s(&r.name), ty(&r.base_type), expr_ir(&r.predicate)]))
        .collect();
    let relations = sys
        .relations
        .iter()
        .map(|r| {
            let bs = r.bindings.iter().map(|(f, t)| arr(vec![s(f), s(t)])).collect();
            match r.scope.as_deref() {
                Some(sc) => arr(vec![s(&r.name), s(&r.entity), arr(bs), expr_ir(&r.expr), s(sc)]),
                None => arr(vec![s(&r.name), s(&r.entity), arr(bs), expr_ir(&r.expr)]),
            }
        })
        .collect();
    Some(obj(vec![
        ("schema", s(SCHEMA)),
        ("system", s(&sys.name)),
        ("principals", arr(principals)),
        ("refinements", arr(refinements)),
        ("entities", arr(entities)),
        ("functions", arr(functions)),
        ("policies", arr(policies)),
        ("relations", arr(relations)),
        ("contracts", arr(contracts)),
    ]))
}

pub fn ir_digest(ir: &JsonValue) -> String {
    canonical_hash(ir)
}
