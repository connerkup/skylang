//! Declaration-level structural summary (`skylang.frontend_summary.v1`) for the v1.3
//! frontend parity harness. Must stay in lockstep with `python_summary` in
//! `tooling/frontend_parity.py`: same keys, same normalisation.
//!
//! Keys for constructs this parser does not model yet are emitted as empty lists or
//! `null`, so the harness reports them as mismatches instead of hiding them.

use std::collections::BTreeMap;

use skylang_e3::json::JsonValue;

use crate::ast::{Program, ScreenStmt, Stmt, System, WorkflowStep};

pub const SCHEMA: &str = "skylang.frontend_summary.v1";

fn s(v: &str) -> JsonValue {
    JsonValue::Str(v.to_string())
}

fn arr(v: Vec<JsonValue>) -> JsonValue {
    JsonValue::Array(v)
}

/// Type names compare with all whitespace removed (`List<T, 20>` == `List<T,20>`).
fn ty(name: &str) -> JsonValue {
    JsonValue::Str(name.chars().filter(|c| !c.is_whitespace()).collect())
}

fn sorted_names<'a>(items: impl Iterator<Item = &'a String>) -> JsonValue {
    let mut v: Vec<String> = items.cloned().collect();
    v.sort();
    arr(v.into_iter().map(JsonValue::Str).collect())
}

fn system_summary(sys: &System) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("name".into(), s(&sys.name));
    m.insert(
        "refines".into(),
        sys.refines.as_deref().map_or(JsonValue::Null, s),
    );
    m.insert(
        "dof".into(),
        sys.dof.map_or(JsonValue::Null, |d| JsonValue::Int(d as i128)),
    );
    let entities = sys
        .entities
        .iter()
        .map(|e| {
            let mut em = BTreeMap::new();
            em.insert("name".into(), s(&e.name));
            em.insert(
                "fields".into(),
                arr(e.fields.iter().map(|f| arr(vec![s(&f.name), ty(&f.type_name)])).collect()),
            );
            em.insert(
                "invariants".into(),
                arr(e.invariants.iter().map(|i| s(&i.name)).collect()),
            );
            let lists = |v: &Vec<Vec<String>>| arr(v.iter().map(|l| arr(l.iter().map(|x| s(x)).collect())).collect());
            em.insert("uniques".into(), lists(&e.uniques));
            em.insert("indexes".into(), lists(&e.indexes));
            em.insert(
                "transitions".into(),
                arr(e.transitions.iter().map(|t| s(&t.field)).collect()),
            );
            JsonValue::Object(em)
        })
        .collect();
    m.insert("entities".into(), arr(entities));
    let records = sys
        .records
        .iter()
        .map(|r| {
            let mut rm = BTreeMap::new();
            rm.insert("name".into(), s(&r.name));
            rm.insert(
                "fields".into(),
                arr(r.fields.iter().map(|f| arr(vec![s(&f.name), ty(&f.type_name)])).collect()),
            );
            JsonValue::Object(rm)
        })
        .collect();
    m.insert("records".into(), arr(records));
    m.insert("adts".into(), arr(sys.adts.iter().map(|a| s(&a.name)).collect()));
    m.insert(
        "refinements".into(),
        arr(sys.refinements.iter().map(|r| s(&r.name)).collect()),
    );
    let stores = sys
        .stores
        .iter()
        .map(|st| {
            let ents = st
                .entity
                .split(',')
                .map(str::trim)
                .filter(|e| !e.is_empty())
                .map(s)
                .collect();
            arr(vec![s(&st.name), s(&st.kind), arr(ents)])
        })
        .collect();
    m.insert("stores".into(), arr(stores));
    m.insert(
        "principals".into(),
        arr(sys.principals.iter().map(|p| s(&p.name)).collect()),
    );
    m.insert(
        "policies".into(),
        arr(sys.policies.iter().map(|p| s(&p.name)).collect()),
    );
    m.insert(
        "relations".into(),
        arr(sys.relations.iter().map(|r| s(&r.name)).collect()),
    );
    m.insert("defs".into(), arr(sys.defs.iter().map(|d| s(&d.name)).collect()));
    m.insert(
        "queries".into(),
        arr(sys.queries.iter().map(|q| s(&q.name)).collect()),
    );
    let contracts = sys
        .contracts
        .iter()
        .map(|c| {
            let mut cm = BTreeMap::new();
            cm.insert("name".into(), s(&c.name));
            cm.insert(
                "params".into(),
                arr(c.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
            );
            cm.insert(
                "guarantees".into(),
                arr(c.guarantees.iter().map(|g| s(g)).collect()),
            );
            JsonValue::Object(cm)
        })
        .collect();
    m.insert("contracts".into(), arr(contracts));
    m.insert(
        "abstract_contracts".into(),
        arr(sys.abstract_contracts.iter().map(|a| s(a)).collect()),
    );
    m.insert(
        "workflows".into(),
        arr(sys.workflows.iter().map(|w| s(&w.name)).collect()),
    );
    m.insert("views".into(), sorted_names(sys.views.iter()));
    m.insert("fabrics".into(), sorted_names(sys.fabrics.iter().map(|f| &f.0)));
    m.insert("forges".into(), sorted_names(sys.forges.iter().map(|f| &f.0)));
    JsonValue::Object(m)
}

pub fn frontend_summary(prog: &Program) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("schema".into(), s(SCHEMA));
    m.insert(
        "imports".into(),
        arr(prog.imports.iter().map(|(p, _)| s(p)).collect()),
    );
    m.insert(
        "transitions".into(),
        arr(prog.transitions.iter().map(|t| s(t)).collect()),
    );
    m.insert(
        "systems".into(),
        arr(prog.systems.iter().map(system_summary).collect()),
    );
    JsonValue::Object(m)
}

fn stmt_kind(st: &Stmt) -> &'static str {
    match st {
        Stmt::Lookup { .. } => "lookup",
        Stmt::Ensure { .. } => "ensure",
        Stmt::Let { .. } => "let",
        Stmt::Assign { .. } => "assign",
        Stmt::Construct { .. } => "construct",
        Stmt::If { .. } => "if",
        Stmt::For { .. } => "for",
        Stmt::While { .. } => "while",
        Stmt::Emit { .. } => "emit",
        Stmt::Save { .. } => "save",
        Stmt::Delete { .. } => "delete",
        Stmt::Where { .. } => "where",
        Stmt::Aggregate { .. } => "aggregate",
        Stmt::Return { .. } => "return",
        Stmt::Outcome { .. } => "outcome",
        Stmt::Other { .. } => "other",
    }
}

fn screen_stmt_kind(st: &ScreenStmt) -> &'static str {
    match st {
        ScreenStmt::Assign { .. } => "assign",
        ScreenStmt::Ensure { .. } => "ensure",
        ScreenStmt::If { .. } => "if",
        ScreenStmt::Send { .. } => "send",
    }
}

fn workflow_step_detail(step: &WorkflowStep) -> JsonValue {
    let mut m = BTreeMap::new();
    match step {
        WorkflowStep::Invoke {
            name,
            contract,
            args,
            compensate_contract,
            outcome_routes,
            ..
        } => {
            m.insert("kind".into(), s("invoke"));
            m.insert("name".into(), s(name));
            m.insert("contract".into(), s(contract));
            let mut arg_keys: Vec<String> = args.iter().map(|(k, _)| k.clone()).collect();
            arg_keys.sort();
            m.insert("arg_keys".into(), arr(arg_keys.into_iter().map(JsonValue::Str).collect()));
            m.insert(
                "compensate".into(),
                compensate_contract.as_deref().map_or(JsonValue::Null, s),
            );
            m.insert(
                "outcomes".into(),
                arr(outcome_routes
                    .iter()
                    .map(|r| {
                        let mut om = BTreeMap::new();
                        om.insert("outcome".into(), s(&r.outcome));
                        om.insert("contract".into(), s(&r.contract));
                        let mut ok: Vec<String> = r.args.iter().map(|(k, _)| k.clone()).collect();
                        ok.sort();
                        om.insert("arg_keys".into(), arr(ok.into_iter().map(JsonValue::Str).collect()));
                        JsonValue::Object(om)
                    })
                    .collect()),
            );
        }
        WorkflowStep::Call {
            name,
            function,
            args,
            result,
            policy,
            retries,
            timeout_ms,
            compensate_contract,
            ..
        } => {
            m.insert("kind".into(), s("call"));
            m.insert("name".into(), s(name));
            m.insert("function".into(), s(function));
            let mut arg_keys: Vec<String> = args.iter().map(|(k, _)| k.clone()).collect();
            arg_keys.sort();
            m.insert("arg_keys".into(), arr(arg_keys.into_iter().map(JsonValue::Str).collect()));
            m.insert("result".into(), result.as_deref().map_or(JsonValue::Null, s));
            m.insert("policy".into(), policy.as_deref().map_or(JsonValue::Null, s));
            m.insert("retries".into(), JsonValue::Int(*retries as i128));
            m.insert(
                "timeout_ms".into(),
                timeout_ms.map_or(JsonValue::Null, |t| JsonValue::Int(t as i128)),
            );
            m.insert(
                "compensate".into(),
                compensate_contract.as_deref().map_or(JsonValue::Null, s),
            );
        }
        WorkflowStep::If {
            then_steps,
            else_steps,
            ..
        } => {
            m.insert("kind".into(), s("if"));
            m.insert(
                "then_steps".into(),
                arr(then_steps.iter().map(workflow_step_detail).collect()),
            );
            m.insert(
                "else_steps".into(),
                arr(else_steps.iter().map(workflow_step_detail).collect()),
            );
        }
    }
    JsonValue::Object(m)
}

/// Structured AST summary for R1-B differential parity (`query`, `workflow`, `screen`).
pub fn r1_detail_summary(prog: &Program) -> JsonValue {
    let systems = prog
        .systems
        .iter()
        .map(|sys| {
            let mut sm = BTreeMap::new();
            sm.insert("name".into(), s(&sys.name));
            let queries = sys
                .queries
                .iter()
                .map(|q| {
                    let mut qm = BTreeMap::new();
                    qm.insert("name".into(), s(&q.name));
                    qm.insert(
                        "params".into(),
                        arr(q.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
                    );
                    qm.insert("return_type".into(), ty(&q.return_type));
                    qm.insert("guards".into(), arr(q.guards.iter().map(|g| s(&g.name)).collect()));
                    qm.insert("ensures_count".into(), JsonValue::Int(q.ensures.len() as i128));
                    qm.insert("stmt_kinds".into(), arr(q.body.iter().map(|st| s(stmt_kind(st))).collect()));
                    JsonValue::Object(qm)
                })
                .collect();
            sm.insert("queries".into(), arr(queries));
            let workflows = sys
                .workflows
                .iter()
                .map(|w| {
                    let mut wm = BTreeMap::new();
                    wm.insert("name".into(), s(&w.name));
                    wm.insert(
                        "params".into(),
                        arr(w.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
                    );
                    wm.insert("steps".into(), arr(w.steps.iter().map(workflow_step_detail).collect()));
                    JsonValue::Object(wm)
                })
                .collect();
            sm.insert("workflows".into(), arr(workflows));
            let screens = sys
                .screens
                .iter()
                .map(|sc| {
                    let mut scm = BTreeMap::new();
                    scm.insert("name".into(), s(&sc.name));
                    scm.insert("stitch".into(), s(&sc.stitch));
                    scm.insert("scopes".into(), arr(sc.scopes.iter().map(|x| s(&x.field)).collect()));
                    scm.insert(
                        "state".into(),
                        arr(sc
                            .state
                            .iter()
                            .map(|v| {
                                let mut vm = BTreeMap::new();
                                vm.insert("name".into(), s(&v.name));
                                vm.insert("type".into(), ty(&v.type_name));
                                vm.insert("scoped".into(), JsonValue::Bool(v.scoped));
                                vm.insert(
                                    "mirrors".into(),
                                    v.mirrors
                                        .as_ref()
                                        .map_or(JsonValue::Null, |(e, f)| arr(vec![s(e), s(f)])),
                                );
                                JsonValue::Object(vm)
                            })
                            .collect()),
                    );
                    scm.insert(
                        "collections".into(),
                        arr(sc
                            .collections
                            .iter()
                            .map(|c| arr(vec![s(&c.name), s(&c.item_type)]))
                            .collect()),
                    );
                    scm.insert(
                        "derives".into(),
                        arr(sc.derives.iter().map(|d| arr(vec![s(&d.name), ty(&d.type_name)])).collect()),
                    );
                    scm.insert(
                        "invariants".into(),
                        arr(sc.invariants.iter().map(|i| s(&i.name)).collect()),
                    );
                    scm.insert(
                        "routes".into(),
                        arr(sc
                            .routes
                            .iter()
                            .map(|r| {
                                let mut rm = BTreeMap::new();
                                rm.insert("field".into(), s(&r.field));
                                rm.insert(
                                    "arms".into(),
                                    arr(r.arms.iter().map(|(k, v)| arr(vec![s(k), s(v)])).collect()),
                                );
                                JsonValue::Object(rm)
                            })
                            .collect()),
                    );
                    scm.insert(
                        "handlers".into(),
                        arr(sc
                            .handlers
                            .iter()
                            .map(|h| {
                                let mut hm = BTreeMap::new();
                                hm.insert("kind".into(), s(&h.kind));
                                hm.insert("name".into(), s(&h.name));
                                hm.insert("params".into(), arr(h.params.iter().map(|p| s(p)).collect()));
                                hm.insert(
                                    "stmt_kinds".into(),
                                    arr(h.body.iter().map(|st| s(screen_stmt_kind(st))).collect()),
                                );
                                JsonValue::Object(hm)
                            })
                            .collect()),
                    );
                    scm.insert("when_blocks_count".into(), JsonValue::Int(sc.when_blocks.len() as i128));
                    scm.insert("reject_cases_count".into(), JsonValue::Int(sc.reject_cases.len() as i128));
                    JsonValue::Object(scm)
                })
                .collect();
            sm.insert("screens".into(), arr(screens));
            JsonValue::Object(sm)
        })
        .collect();
    let mut out = BTreeMap::new();
    out.insert("systems".into(), arr(systems));
    JsonValue::Object(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parser::parse_source;
    use skylang_e3::json::to_canonical_json;

    #[test]
    fn summary_normalises_types_and_store_entities() {
        let src = "system S {\n  entity A {\n    id: UUID\n    xs: List<Int, 4>\n  }\n  entity B {\n    id: UUID\n  }\n  store Db: Relational<A, B>\n}\n";
        let prog = parse_source(src).expect("parse");
        let out = to_canonical_json(&frontend_summary(&prog));
        assert!(out.contains(r#"["xs","List<Int,4>"]"#), "{out}");
        assert!(out.contains(r#"["Db","Relational",["A","B"]]"#), "{out}");
        assert!(out.contains(SCHEMA));
    }
}
