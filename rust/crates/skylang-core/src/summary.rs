//! Declaration-level structural summary (`skylang.frontend_summary.v1`) for the v1.3
//! frontend parity harness. Must stay in lockstep with `python_summary` in
//! `tooling/frontend_parity.py`: same keys, same normalisation.
//!
//! Keys for constructs this parser does not model yet are emitted as empty lists or
//! `null`, so the harness reports them as mismatches instead of hiding them.

use std::collections::BTreeMap;

use skylang_e3::json::JsonValue;

use crate::ast::{
    DofSpec, Expr, FnSig, MigrateStmt, Program, ScreenStmt, SeamStmt, Stmt, System, ViewBlock,
    WorkflowStep,
};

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
            em.insert(
                "uniques".into(),
                arr(e
                    .uniques
                    .iter()
                    .map(|u| arr(u.fields.iter().map(|x| s(x)).collect()))
                    .collect()),
            );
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
        arr(sys.abstract_contracts.iter().map(|a| s(&a.name)).collect()),
    );
    m.insert(
        "workflows".into(),
        arr(sys.workflows.iter().map(|w| s(&w.name)).collect()),
    );
    m.insert(
        "views".into(),
        sorted_names(
            sys.views
                .iter()
                .map(|v| &v.name)
                .chain(sys.surfaces.iter().map(|sf| &sf.name)),
        ),
    );
    m.insert("fabrics".into(), sorted_names(sys.fabrics.iter().map(|f| &f.name)));
    m.insert("forges".into(), sorted_names(sys.forges.iter().map(|f| &f.name)));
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
        arr(prog.transitions.iter().map(|t| s(&t.name)).collect()),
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
        Stmt::Patch { .. } => "patch",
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

fn dof_json(dof: Option<&DofSpec>) -> JsonValue {
    match dof {
        Some(DofSpec::Bound(n)) => JsonValue::Int(*n as i128),
        Some(DofSpec::Open) => s("open"),
        None => JsonValue::Null,
    }
}

fn fn_sig_json(f: &FnSig) -> JsonValue {
    let mut fm = BTreeMap::new();
    fm.insert("name".into(), s(&f.name));
    fm.insert(
        "params".into(),
        arr(f.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
    );
    fm.insert("return_type".into(), ty(&f.return_type));
    fm.insert("is_unbounded".into(), JsonValue::Bool(f.is_unbounded));
    fm.insert("is_effect".into(), JsonValue::Bool(f.is_effect));
    fm.insert("requires_count".into(), JsonValue::Int(f.requires.len() as i128));
    fm.insert("ensures_count".into(), JsonValue::Int(f.ensures.len() as i128));
    JsonValue::Object(fm)
}

fn view_block_json(b: &ViewBlock) -> JsonValue {
    let mut bm = BTreeMap::new();
    bm.insert("name".into(), s(&b.name));
    let mut keys: Vec<String> = b.props.iter().map(|(k, _)| k.clone()).collect();
    keys.sort();
    bm.insert("prop_keys".into(), arr(keys.into_iter().map(JsonValue::Str).collect()));
    JsonValue::Object(bm)
}

fn migrate_stmt_json(st: &MigrateStmt) -> JsonValue {
    let mut m = BTreeMap::new();
    match st {
        MigrateStmt::ForEach {
            entity,
            binding,
            body,
            ..
        } => {
            m.insert("kind".into(), s("for_each"));
            m.insert("entity".into(), s(entity));
            m.insert("binding".into(), s(binding));
            m.insert("body".into(), arr(body.iter().map(migrate_stmt_json).collect()));
        }
        MigrateStmt::Assign {
            target,
            field,
            op,
            ..
        } => {
            m.insert("kind".into(), s("assign"));
            m.insert("target".into(), s(target));
            m.insert("field".into(), s(field));
            m.insert("op".into(), s(op));
        }
        MigrateStmt::Patch { patches, .. } => {
            m.insert("kind".into(), s("patch"));
            m.insert("fabrics".into(), arr(patches.iter().map(|p| s(&p.fabric)).collect()));
        }
    }
    JsonValue::Object(m)
}

fn seam_stmt_json(st: &SeamStmt) -> JsonValue {
    let mut m = BTreeMap::new();
    match st {
        SeamStmt::Invoke { contract, args, .. } => {
            m.insert("kind".into(), s("invoke"));
            m.insert("contract".into(), s(contract));
            let mut ks: Vec<String> = args.iter().map(|(k, _)| k.clone()).collect();
            ks.sort();
            m.insert("arg_keys".into(), arr(ks.into_iter().map(JsonValue::Str).collect()));
        }
        SeamStmt::While { body, .. } => {
            m.insert("kind".into(), s("while"));
            m.insert("body".into(), arr(body.iter().map(seam_stmt_json).collect()));
        }
        SeamStmt::If {
            then_body,
            else_body,
            ..
        } => {
            m.insert("kind".into(), s("if"));
            m.insert("then_body".into(), arr(then_body.iter().map(seam_stmt_json).collect()));
            m.insert("else_body".into(), arr(else_body.iter().map(seam_stmt_json).collect()));
        }
        SeamStmt::Match { arms, .. } => {
            m.insert("kind".into(), s("match"));
            m.insert(
                "arms".into(),
                arr(arms
                    .iter()
                    .map(|a| {
                        let mut am = BTreeMap::new();
                        am.insert("pattern_kind".into(), s(&a.pattern_kind));
                        am.insert("name".into(), a.name.as_deref().map_or(JsonValue::Null, s));
                        am.insert("bindings".into(), arr(a.bindings.iter().map(|b| s(b)).collect()));
                        am.insert("body".into(), arr(a.body.iter().map(seam_stmt_json).collect()));
                        JsonValue::Object(am)
                    })
                    .collect()),
            );
        }
        SeamStmt::Assign { target, op, .. } => {
            m.insert("kind".into(), s("assign"));
            m.insert("target".into(), s(target));
            m.insert("op".into(), s(op));
        }
        SeamStmt::Ensure {
            reject,
            reject_is_ident,
            ..
        } => {
            m.insert("kind".into(), s("ensure"));
            m.insert("reject".into(), s(reject));
            m.insert("reject_is_ident".into(), JsonValue::Bool(*reject_is_ident));
        }
        SeamStmt::Let {
            binding,
            type_ref,
            is_linear,
            ..
        } => {
            m.insert("kind".into(), s("let"));
            m.insert("binding".into(), s(binding));
            m.insert("type_ref".into(), type_ref.as_deref().map_or(JsonValue::Null, ty));
            m.insert("is_linear".into(), JsonValue::Bool(*is_linear));
        }
    }
    JsonValue::Object(m)
}

/// Complete Loom AST summary for R1-C corpus parity.
pub fn r1_full_summary(prog: &Program) -> JsonValue {
    let transitions = prog
        .transitions
        .iter()
        .map(|tr| {
            let mut tm = BTreeMap::new();
            tm.insert("name".into(), s(&tr.name));
            tm.insert("from_system".into(), s(&tr.from_system));
            tm.insert("to_system".into(), s(&tr.to_system));
            tm.insert("body".into(), arr(tr.body.iter().map(migrate_stmt_json).collect()));
            JsonValue::Object(tm)
        })
        .collect();
    let systems = prog
        .systems
        .iter()
        .map(|sys| {
            let mut sm = BTreeMap::new();
            sm.insert("name".into(), s(&sys.name));
            sm.insert("dof_open".into(), JsonValue::Bool(sys.dof_open));
            sm.insert(
                "entities_extra".into(),
                arr(sys
                    .entities
                    .iter()
                    .map(|e| {
                        let mut em = BTreeMap::new();
                        em.insert("name".into(), s(&e.name));
                        em.insert(
                            "uniques".into(),
                            arr(e
                                .uniques
                                .iter()
                                .map(|u| {
                                    let mut um = BTreeMap::new();
                                    um.insert("fields".into(), arr(u.fields.iter().map(|f| s(f)).collect()));
                                    um.insert("has_where".into(), JsonValue::Bool(u.where_expr.is_some()));
                                    JsonValue::Object(um)
                                })
                                .collect()),
                        );
                        em.insert(
                            "pairwise".into(),
                            arr(e
                                .invariants
                                .iter()
                                .filter_map(|inv| {
                                    inv.pairwise_vars.as_ref().map(|(a, b)| {
                                        let mut pm = BTreeMap::new();
                                        pm.insert("name".into(), s(&inv.name));
                                        pm.insert("vars".into(), arr(vec![s(a), s(b)]));
                                        JsonValue::Object(pm)
                                    })
                                })
                                .collect()),
                        );
                        JsonValue::Object(em)
                    })
                    .collect()),
            );
            sm.insert(
                "contracts_meta".into(),
                arr(sys
                    .contracts
                    .iter()
                    .map(|c| {
                        let mut cm = BTreeMap::new();
                        cm.insert("name".into(), s(&c.name));
                        cm.insert("idempotency".into(), c.idempotency.as_deref().map_or(JsonValue::Null, s));
                        cm.insert("dof".into(), dof_json(c.dof_spec.as_ref()));
                        cm.insert("outcomes".into(), arr(c.outcomes.iter().map(|o| s(o)).collect()));
                        cm.insert("modifiers".into(), arr(c.modifiers.iter().map(|m| s(m)).collect()));
                        let patch_bindings: Vec<JsonValue> = c
                            .body
                            .iter()
                            .filter_map(|st| match st {
                                Stmt::Patch { binding, .. } => Some(s(binding)),
                                _ => None,
                            })
                            .collect();
                        cm.insert("patch_bindings".into(), arr(patch_bindings));
                        let linear_lets: Vec<JsonValue> = c
                            .body
                            .iter()
                            .filter_map(|st| match st {
                                Stmt::Let { binding, is_linear: true, .. } => Some(s(binding)),
                                _ => None,
                            })
                            .collect();
                        cm.insert("linear_lets".into(), arr(linear_lets));
                        JsonValue::Object(cm)
                    })
                    .collect()),
            );
            sm.insert(
                "defs".into(),
                arr(sys
                    .defs
                    .iter()
                    .map(|d| {
                        let mut dm = BTreeMap::new();
                        dm.insert("name".into(), s(&d.name));
                        dm.insert(
                            "params".into(),
                            arr(d.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
                        );
                        dm.insert("return_type".into(), ty(&d.return_type));
                        let (body_kind, match_arms) = match &d.body {
                            Some(Expr::Match { arms, .. }) => ("match", arms.len() as i128),
                            Some(Expr::Patch { .. }) => ("patch", 0),
                            Some(_) => ("expr", 0),
                            None => ("none", 0),
                        };
                        dm.insert("body_kind".into(), s(body_kind));
                        dm.insert("match_arms".into(), JsonValue::Int(match_arms));
                        JsonValue::Object(dm)
                    })
                    .collect()),
            );
            sm.insert(
                "fabrics".into(),
                arr(sys
                    .fabrics
                    .iter()
                    .map(|fb| {
                        let mut fm = BTreeMap::new();
                        fm.insert("name".into(), s(&fb.name));
                        fm.insert("lang".into(), s(&fb.lang));
                        fm.insert("path".into(), s(&fb.path));
                        fm.insert("timeout_ms".into(), JsonValue::Int(fb.timeout_ms.unwrap_or(5000) as i128));
                        fm.insert("manifest_path".into(), fb.manifest_path.as_deref().map_or(JsonValue::Null, s));
                        fm.insert("pool_size".into(), JsonValue::Int(fb.pool_size.unwrap_or(1) as i128));
                        fm.insert("memory_mb".into(), JsonValue::Int(fb.memory_mb.unwrap_or(256) as i128));
                        fm.insert("max_payload_kb".into(), JsonValue::Int(fb.max_payload_kb.unwrap_or(1024) as i128));
                        fm.insert("breaker_failures".into(), JsonValue::Int(fb.breaker_failures.unwrap_or(5) as i128));
                        fm.insert("breaker_cooldown_ms".into(), JsonValue::Int(fb.breaker_cooldown_ms.unwrap_or(10000) as i128));
                        fm.insert("functions".into(), arr(fb.functions.iter().map(fn_sig_json).collect()));
                        JsonValue::Object(fm)
                    })
                    .collect()),
            );
            sm.insert(
                "forges".into(),
                arr(sys
                    .forges
                    .iter()
                    .map(|fg| {
                        let mut fm = BTreeMap::new();
                        fm.insert("name".into(), s(&fg.name));
                        fm.insert("path".into(), s(&fg.path));
                        fm.insert("functions".into(), arr(fg.functions.iter().map(fn_sig_json).collect()));
                        JsonValue::Object(fm)
                    })
                    .collect()),
            );
            sm.insert(
                "abstract_contracts".into(),
                arr(sys
                    .abstract_contracts
                    .iter()
                    .map(|ac| {
                        let mut am = BTreeMap::new();
                        am.insert("name".into(), s(&ac.name));
                        am.insert(
                            "params".into(),
                            arr(ac.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
                        );
                        am.insert("requires_count".into(), JsonValue::Int(ac.requires.len() as i128));
                        am.insert("ensures_count".into(), JsonValue::Int(ac.ensures.len() as i128));
                        am.insert("dof".into(), dof_json(ac.dof_spec.as_ref()));
                        am.insert("outcomes".into(), arr(ac.outcomes.iter().map(|o| s(o)).collect()));
                        JsonValue::Object(am)
                    })
                    .collect()),
            );
            sm.insert(
                "views".into(),
                arr(sys
                    .views
                    .iter()
                    .map(|v| {
                        let mut vm = BTreeMap::new();
                        vm.insert("name".into(), s(&v.name));
                        vm.insert("binds".into(), s(&v.binds));
                        vm.insert("layout".into(), v.layout.as_deref().map_or(JsonValue::Null, s));
                        vm.insert("style".into(), v.style.as_deref().map_or(JsonValue::Null, s));
                        vm.insert("inputs".into(), arr(v.inputs.iter().map(view_block_json).collect()));
                        vm.insert("actions".into(), arr(v.actions.iter().map(view_block_json).collect()));
                        vm.insert("errors".into(), arr(v.errors.iter().map(view_block_json).collect()));
                        vm.insert("outcomes".into(), arr(v.outcomes.iter().map(view_block_json).collect()));
                        JsonValue::Object(vm)
                    })
                    .collect()),
            );
            sm.insert(
                "surfaces".into(),
                arr(sys
                    .surfaces
                    .iter()
                    .map(|sf| {
                        let mut fm = BTreeMap::new();
                        fm.insert("name".into(), s(&sf.name));
                        fm.insert("media".into(), s(&sf.media));
                        fm.insert("path".into(), s(&sf.path));
                        fm.insert("mode".into(), s(&sf.mode));
                        fm.insert("authority".into(), s(&sf.authority));
                        let mut pkeys: Vec<String> = sf.props.iter().map(|(k, _)| k.clone()).collect();
                        pkeys.sort();
                        fm.insert("prop_keys".into(), arr(pkeys.into_iter().map(JsonValue::Str).collect()));
                        JsonValue::Object(fm)
                    })
                    .collect()),
            );
            sm.insert(
                "seams".into(),
                arr(sys
                    .seams
                    .iter()
                    .map(|se| {
                        let mut sem = BTreeMap::new();
                        sem.insert("name".into(), s(&se.name));
                        sem.insert(
                            "params".into(),
                            arr(se.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
                        );
                        sem.insert("binds".into(), se.binds.as_deref().map_or(JsonValue::Null, s));
                        sem.insert("guarantees".into(), arr(se.guarantees.iter().map(|g| s(g)).collect()));
                        sem.insert("idempotency".into(), se.idempotency.as_deref().map_or(JsonValue::Null, s));
                        sem.insert("decreases".into(), se.decreases.as_deref().map_or(JsonValue::Null, s));
                        sem.insert("waivers".into(), arr(se.waivers.iter().map(|w| s(w)).collect()));
                        sem.insert("stitch_param".into(), se.stitch_param.as_deref().map_or(JsonValue::Null, s));
                        sem.insert("body".into(), arr(se.body.iter().map(seam_stmt_json).collect()));
                        sem.insert(
                            "on_stitch_body".into(),
                            arr(se.on_stitch_body.iter().map(seam_stmt_json).collect()),
                        );
                        JsonValue::Object(sem)
                    })
                    .collect()),
            );
            sm.insert(
                "import_patches".into(),
                arr(sys
                    .import_patches
                    .iter()
                    .map(|ip| {
                        let mut im = BTreeMap::new();
                        im.insert("name".into(), s(&ip.name));
                        im.insert(
                            "patches".into(),
                            arr(ip
                                .patches
                                .iter()
                                .map(|p| {
                                    let mut pm = BTreeMap::new();
                                    pm.insert("fabric".into(), s(&p.fabric));
                                    pm.insert("has_code".into(), JsonValue::Bool(p.code.is_some()));
                                    pm.insert("path".into(), s(p.path.as_deref().unwrap_or("")));
                                    JsonValue::Object(pm)
                                })
                                .collect()),
                        );
                        JsonValue::Object(im)
                    })
                    .collect()),
            );
            JsonValue::Object(sm)
        })
        .collect();
    let mut out = BTreeMap::new();
    out.insert("transitions".into(), arr(transitions));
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
