//! Tier 1 zero-Z3 constructive interval, difference-bound, and refinement checker in Rust.

mod domain;
mod predicates;

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::certificate::{build_proof_certificate, check_ir_non_vacuity, MAX_CASES, TIER_CONSTRUCTION, TIER_REQUIRES_Z3};
use skylang_e3::json::JsonValue;

use crate::ast::{Contract, Entity, Expr, Policy, Principal, Program, Refinement, Stmt, INVALID_SAVE_ARGUMENTS};

pub use domain::{type_bounds, AbstractEnv, Interval};
use domain::*;
use predicates::*;

fn body_writes_saved(stmts: &[Stmt], saved: &BTreeSet<String>) -> Option<String> {
    if saved.is_empty() {
        return None;
    }
    for st in stmts {
        if let Some(binding) = st.written_binding().filter(|b| saved.contains(*b)) {
            return Some(binding.to_string());
        }
        match st {
            Stmt::If { then_body, else_body, .. } => {
                if let Some(b) = body_writes_saved(then_body, saved).or_else(|| body_writes_saved(else_body, saved)) {
                    return Some(b);
                }
            }
            Stmt::For { body, .. } | Stmt::While { body, .. } => {
                if let Some(b) = body_writes_saved(body, saved) {
                    return Some(b);
                }
            }
            _ => {}
        }
    }
    None
}

fn is_opaque_expr(e: &Expr) -> bool {
    matches!(
        e,
        Expr::Call(_, _)
            | Expr::IfExpr { .. }
            | Expr::Index(_, _)
            | Expr::Quantifier { .. }
            | Expr::Comprehension { .. }
            | Expr::Match { .. }
            | Expr::Patch { .. }
    )
}

#[allow(clippy::too_many_arguments)]
fn exec_paths(
    stmts: &[Stmt],
    mut paths: Vec<AbstractEnv>,
    entities: &BTreeMap<String, Entity>,
    refs: &BTreeMap<String, Refinement>,
    pols_by_ent: &BTreeMap<String, Vec<Policy>>,
    actor: Option<&str>,
    contract_name: &str,
    bindings: &mut BTreeMap<String, String>,
    needs_z3: &mut Vec<String>,
    overflows: &mut Vec<String>,
    trans_state: &mut BTreeMap<(String, String), TransState>,
    pol_state: &mut BTreeMap<(String, String), PolState>,
    ref_state: &mut BTreeMap<(String, String), RefState>,
) -> Result<Vec<AbstractEnv>, String> {
    for stmt in stmts {
        let mut nxt = Vec::new();
        for mut env in paths {
            if env.unreachable {
                continue;
            }
            if let Some(binding) = stmt.written_binding().filter(|binding| env.saved.contains(*binding)) {
                return Err(format!("cannot mutate binding {binding} after save"));
            }
            match stmt {
                Stmt::Lookup { binding, entity, .. } => {
                    if let Some(ent) = entities.get(entity) {
                        bindings.insert(binding.clone(), entity.clone());
                        env.bindings.insert(binding.clone(), entity.clone());
                        let seeded = entity_seed_env(ent, binding, true, refs);
                        env.intervals.extend(seeded.intervals);
                        env.var_types.extend(seeded.var_types);
                        env.diffs.extend(seeded.diffs);
                        env.enum_masks.extend(seeded.enum_masks);
                        env.lookups.insert(binding.clone(), entity.clone());
                        env.unreachable = env.unreachable || seeded.unreachable;
                    }
                    nxt.push(env);
                }
                Stmt::Ensure { condition, source, .. } => {
                    let Ok(clauses) = split_bool_clauses(condition, true) else {
                        needs_z3.push(source.clone());
                        nxt.push(env);
                        continue;
                    };
                    for cl in clauses {
                        let mut r = env.clone();
                        for (atom, tr_val) in cl {
                            if !refine_env(atom, tr_val, &mut r, "", refs, "") {
                                needs_z3.push(atom.to_source());
                            }
                        }
                        if !r.unreachable {
                            nxt.push(r);
                        }
                    }
                }
                Stmt::Let { binding, type_ref, value, source, .. } => {
                    env.drop_key(binding);
                    let ann = type_ref.as_deref().unwrap_or("");
                    if !ann.is_empty() {
                        env.var_types.insert(binding.clone(), ann.to_string());
                    }
                    let iv = eval_interval(value, &env, "", ann, refs, "", None);
                    if let Some(v) = iv {
                        env.intervals.insert(binding.clone(), v);
                    } else if matches!(value, Expr::NullLit) {
                        env.known_none.insert(binding.clone());
                    } else if is_opaque_expr(value) {
                        needs_z3.push(source.clone());
                    } else {
                        env.intervals.remove(binding);
                    }
                    bind_sec_val(binding, value, &mut env);
                    if let Some(r) = (!ann.is_empty()).then(|| refs.get(ann)).flatten() {
                        check_ref(r, value, iv, &env, refs, contract_name, ref_state);
                        refine_env(&r.predicate, true, &mut env, "", refs, binding);
                    }
                    nxt.push(env);
                }
                Stmt::Assign { target, op, value, source, .. } => {
                    if let Some(key) = var_key(target, "", "") {
                        let tname = env.var_types.get(&key).cloned().unwrap_or_else(|| "Int".to_string());
                        let rhs_expr = if op == "+=" || op == "-=" {
                            Expr::Binary(
                                Box::new(target.clone()),
                                op[..1].to_string(),
                                Box::new(value.clone()),
                            )
                        } else {
                            value.clone()
                        };
                        let target_b_ent: Option<(String, String, String)> =
                            if let Some((bname, fld)) = key.split_once('.') {
                                if let Some(ent) = env.bindings.get(bname).and_then(|en| entities.get(en)) {
                                    if op == "=" && env.lookups.contains_key(bname) {
                                        if let Some(td) = ent.transitions.iter().find(|t| t.field == fld) {
                                            let allowed: BTreeSet<(String, String)> = td
                                                .rules
                                                .iter()
                                                .flat_map(|(f, ts)| ts.iter().map(move |t| (f.clone(), t.clone())))
                                                .collect();
                                            let ts = trans_state
                                                .entry((ent.name.clone(), fld.to_string()))
                                                .or_insert_with(|| TransState {
                                                    sat: false,
                                                    unk: false,
                                                    rules: td.rules.clone(),
                                                });
                                            if let Some((vs, pre)) = env.enum_masks.get(&key).cloned() {
                                                if let Some(tgt) = resolve_enum_mask(value, &vs, &env) {
                                                    for s_i in 0..vs.len() {
                                                        if (pre & (1u64 << s_i)) != 0 {
                                                            for d_i in 0..vs.len() {
                                                                if (tgt & (1u64 << d_i)) != 0
                                                                    && s_i != d_i
                                                                    && !allowed.contains(&(vs[s_i].clone(), vs[d_i].clone()))
                                                                {
                                                                    ts.sat = true;
                                                                }
                                                            }
                                                        }
                                                    }
                                                } else {
                                                    ts.unk = true;
                                                }
                                            } else {
                                                ts.unk = true;
                                            }
                                        }
                                    }
                                    Some((bname.to_string(), ent.name.clone(), fld.to_string()))
                                } else {
                                    None
                                }
                            } else {
                                None
                            };

                        let iv = eval_interval(&rhs_expr, &env, "", &tname, refs, "", None);
                        let mut handled_diff = false;
                        if let Expr::Binary(ref rl, ref rop, ref rr) = rhs_expr {
                            if var_key(rl, "", "").as_deref() == Some(key.as_str()) && (rop == "+" || rop == "-") {
                                if let Some(d_iv) = eval_interval(rr, &env, "", "", refs, "", None) {
                                    let delta = if rop == "+" { d_iv } else { d_iv.neg() };
                                    if let Some(d_sym) = var_key(rr, "", "") {
                                        let mut next_diffs = BTreeMap::new();
                                        for ((a, b), div) in &env.diffs {
                                            if rop == "+" && b == &key && env.sym_diff_ge.get(&(a.clone(), b.clone())) == Some(&d_sym) {
                                                next_diffs.insert((a.clone(), b.clone()), Interval { lo: Some(0), hi: None });
                                                env.sym_diff_ge.remove(&(a.clone(), b.clone()));
                                            } else if rop == "-" && a == &key && env.sym_diff_ge.get(&(a.clone(), b.clone())) == Some(&d_sym) {
                                                next_diffs.insert((a.clone(), b.clone()), Interval { lo: Some(0), hi: None });
                                                env.sym_diff_ge.remove(&(a.clone(), b.clone()));
                                            } else if a == &key && b != &key {
                                                next_diffs.insert((a.clone(), b.clone()), div.add(delta));
                                            } else if b == &key && a != &key {
                                                next_diffs.insert((a.clone(), b.clone()), div.sub(delta));
                                            } else {
                                                next_diffs.insert((a.clone(), b.clone()), *div);
                                            }
                                        }
                                        env.diffs = next_diffs;
                                    } else {
                                        env.shift_diffs(&key, delta);
                                    }
                                    handled_diff = true;
                                }
                            }
                        }
                        if !handled_diff {
                            env.invalidate_diffs(&key);
                        }
                        if let Some((vs, _)) = env.enum_masks.get(&key).cloned() {
                            env.drop_key(&key);
                            if op == "=" {
                                bind_sec_val(&key, &rhs_expr, &mut env);
                            } else {
                                env.enum_masks.insert(key.clone(), (vs.clone(), all_mask(vs.len())));
                            }
                            if let Some((_, ref ename, _)) = target_b_ent {
                                if let Some(r) = refs.get(&tname) {
                                    check_ref(r, &rhs_expr, iv, &env, refs, ename, ref_state);
                                }
                            }
                        } else if let Expr::StrLit(s) = &rhs_expr {
                            env.drop_key(&key);
                            env.known_eq_str.insert(key.clone(), s.clone());
                        } else if iv.is_none() {
                            env.drop_key(&key);
                            if op == "=" {
                                bind_sec_val(&key, &rhs_expr, &mut env);
                            }
                            let base_t = resolve_base(&tname, refs);
                            let base_h = base_head(&base_t);
                            if matches!(base_h, "Int" | "Quantity" | "Currency" | "Timestamp")
                                || is_opaque_expr(&rhs_expr)
                            {
                                needs_z3.push(format!("{key} = {source}"));
                            }
                            env.intervals.remove(&key);
                            if let Some((_, ref ename, _)) = target_b_ent {
                                if let Some(r) = refs.get(&tname) {
                                    check_ref(r, &rhs_expr, None, &env, refs, ename, ref_state);
                                }
                            }
                        } else if let Some(v) = iv {
                            env.drop_key(&key);
                            let base_t = resolve_base(&tname, refs);
                            if let Some((blo, bhi)) = type_bounds(&base_t) {
                                if !v.within(blo, bhi) {
                                    overflows.push(format!("{key} interval exceeds {tname} bounds"));
                                }
                            }
                            env.intervals.insert(key.clone(), v);
                            if let Some((_, ref ename, _)) = target_b_ent {
                                if let Some(r) = refs.get(&tname) {
                                    check_ref(r, &rhs_expr, Some(v), &env, refs, ename, ref_state);
                                    refine_env(&r.predicate, true, &mut env, "", refs, &key);
                                }
                            }
                        }
                        if let Some((ref bname, ref ename, ref fld)) = target_b_ent {
                            env.written.insert(bname.clone());
                            if let Some(pols) = pols_by_ent.get(ename) {
                                let in_lu = env.lookups.contains_key(bname);
                                let fpols: Vec<&Policy> = pols
                                    .iter()
                                    .filter(|p| {
                                        p.field.as_deref() == Some(fld.as_str())
                                            && matches!(p.action.as_deref(), None | Some("update"))
                                            && (p.action.as_deref() != Some("update") || in_lu)
                                    })
                                    .collect();
                                eval_policies_on(&fpols, &env, actor, bname, pol_state);
                            }
                        }
                    }
                    nxt.push(env);
                }
                Stmt::Construct { binding, entity, fields, .. } => {
                    if let Some(ent) = entities.get(entity) {
                        bindings.insert(binding.clone(), entity.clone());
                        env.bindings.insert(binding.clone(), entity.clone());
                        let seeded = entity_seed_env(ent, binding, false, refs);
                        env.intervals.extend(seeded.intervals);
                        env.var_types.extend(seeded.var_types);
                        env.enum_masks.extend(seeded.enum_masks);
                        env.lookups.remove(binding);
                        for (fname, fval, fsrc) in fields {
                            let key = format!("{binding}.{fname}");
                            let fty = ent
                                .fields
                                .iter()
                                .find(|f| &f.name == fname)
                                .map(|f| f.type_name.as_str())
                                .unwrap_or("");
                            env.drop_key(&key);
                            bind_sec_val(&key, fval, &mut env);
                            let iv = eval_interval(fval, &env, "", fty, refs, "", None);
                            if let Some(v) = iv {
                                let base_t = resolve_base(fty, refs);
                                if let Some((blo, bhi)) = type_bounds(&base_t) {
                                    if !v.within(blo, bhi) {
                                        overflows.push(format!("{key} interval exceeds {fty} bounds"));
                                    }
                                }
                                env.intervals.insert(key.clone(), v);
                            } else {
                                env.intervals.remove(&key);
                                if matches!(fval, Expr::NullLit) {
                                    env.known_none.insert(key.clone());
                                } else if let Expr::StrLit(s) = fval {
                                    env.known_eq_str.insert(key.clone(), s.clone());
                                } else {
                                    let base_t = resolve_base(fty, refs);
                                    let base_h = base_head(&base_t);
                                    if (!fty.is_empty()
                                        && matches!(base_h, "Int" | "Quantity" | "Currency" | "Timestamp"))
                                        || is_opaque_expr(fval)
                                    {
                                        needs_z3.push(format!("{key} := {fsrc}"));
                                    }
                                }
                            }
                            if let Some(r) = (!fty.is_empty()).then(|| refs.get(fty)).flatten() {
                                check_ref(r, fval, iv, &env, refs, &ent.name, ref_state);
                            }
                        }
                    }
                    nxt.push(env);
                }
                Stmt::If { condition, source, then_body, else_body, .. } => {
                    for (truth, body) in [(true, then_body), (false, else_body)] {
                        let clauses = match split_bool_clauses(condition, truth) {
                            Ok(cs) => cs,
                            Err(()) => {
                                needs_z3.push(format!("if {source}"));
                                vec![vec![]]
                            }
                        };
                        let mut brs = Vec::new();
                        for cl in clauses {
                            let mut r = env.clone();
                            for (atom, tr_val) in cl {
                                if !refine_env(atom, tr_val, &mut r, "", refs, "") {
                                    needs_z3.push(format!("if {}", atom.to_source()));
                                }
                            }
                            if !r.unreachable {
                                brs.push(r);
                            }
                        }
                        if !brs.is_empty() {
                            nxt.extend(exec_paths(
                                body,
                                brs,
                                entities,
                                refs,
                                pols_by_ent,
                                actor,
                                contract_name,
                                bindings,
                                needs_z3,
                                overflows,
                                trans_state,
                                pol_state,
                                ref_state,
                            )?);
                        }
                    }
                }
                Stmt::For { body, .. } => {
                    if let Some(binding) = body_writes_saved(body, &env.saved) {
                        return Err(format!("cannot mutate binding {binding} after save"));
                    }
                    needs_z3.push("ForStatement".to_string());
                    nxt.push(env);
                }
                Stmt::While { body, .. } => {
                    if let Some(binding) = body_writes_saved(body, &env.saved) {
                        return Err(format!("cannot mutate binding {binding} after save"));
                    }
                    needs_z3.push("WhileStatement".to_string());
                    nxt.push(env);
                }
                Stmt::Emit { .. } => {
                    needs_z3.push("EmitStatement".to_string());
                    nxt.push(env);
                }
                Stmt::Delete { .. } => {
                    needs_z3.push("DeleteStatement".to_string());
                    nxt.push(env);
                }
                Stmt::Where { .. } => {
                    needs_z3.push("WhereStatement".to_string());
                    nxt.push(env);
                }
                Stmt::Aggregate { .. } => {
                    needs_z3.push("AggregateStatement".to_string());
                    nxt.push(env);
                }
                Stmt::Save { bindings, .. } => {
                    let targets: Vec<_> = if bindings.is_empty() {
                        env.bindings.keys().collect()
                    } else {
                        bindings.iter().collect()
                    };
                    for binding in targets {
                        if !env.saved.insert(binding.clone()) {
                            return Err(format!("duplicate save of binding {binding}"));
                        }
                    }
                    nxt.push(env);
                }
                Stmt::Return { .. } | Stmt::Outcome { .. } => {
                    nxt.push(env);
                }
                Stmt::Patch { .. } => {
                    needs_z3.push("PatchStatement".to_string());
                    nxt.push(env);
                }
                Stmt::Other { kind, .. } => {
                    if kind == INVALID_SAVE_ARGUMENTS {
                        return Err(kind.clone());
                    }
                    needs_z3.push(kind.clone());
                    nxt.push(env);
                }
            }
        }
        if nxt.len() > MAX_CASES {
            needs_z3.push("path_limit".to_string());
            return Ok(Vec::new());
        }
        paths = nxt;
    }
    Ok(paths)
}

#[derive(Debug, Clone)]
pub struct Diagnostic {
    pub code: String,
    pub message: String,
    pub line: usize,
    pub col: usize,
}

#[derive(Debug, Clone)]
pub struct NativeCheckReport {
    pub passed: bool,
    pub halted: bool,
    pub obligations_count: usize,
    pub diagnostics: Vec<Diagnostic>,
    pub proof_certificate: Option<JsonValue>,
    /// Per-obligation outcomes, named exactly like the Python E3 kernel's `Obligation`s
    /// (`side.overflow`, `e3.tier1_fragment`, entity invariants) for the v1.3 proof-parity
    /// harness (`tooling/proof_parity.py`).
    pub obligations: Vec<ObligationResult>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ObligationResult {
    pub contract: String,
    pub entity: String,
    pub invariant: String,
    /// `unsat` (proved), `sat` (refuted) or `needs_z3`.
    pub status: String,
    pub proof_tier: String,
}

fn ob(contract: &str, entity: &str, invariant: &str, status: &str, tier: &str) -> ObligationResult {
    ObligationResult {
        contract: contract.to_string(),
        entity: entity.to_string(),
        invariant: invariant.to_string(),
        status: status.to_string(),
        proof_tier: tier.to_string(),
    }
}

impl NativeCheckReport {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("passed".to_string(), JsonValue::Bool(self.passed));
        m.insert("halted".to_string(), JsonValue::Bool(self.halted));
        m.insert(
            "obligations_count".to_string(),
            JsonValue::Int(self.obligations_count as i128),
        );
        let diags: Vec<JsonValue> = self
            .diagnostics
            .iter()
            .map(|d| {
                let mut dm = BTreeMap::new();
                dm.insert("code".to_string(), JsonValue::Str(d.code.clone()));
                dm.insert("message".to_string(), JsonValue::Str(d.message.clone()));
                dm.insert("line".to_string(), JsonValue::Int(d.line as i128));
                dm.insert("col".to_string(), JsonValue::Int(d.col as i128));
                JsonValue::Object(dm)
            })
            .collect();
        m.insert("diagnostics".to_string(), JsonValue::Array(diags));
        if let Some(ref cert) = self.proof_certificate {
            m.insert("proof_certificate".to_string(), cert.clone());
        }
        let obs: Vec<JsonValue> = self
            .obligations
            .iter()
            .map(|o| {
                let mut om = BTreeMap::new();
                om.insert("contract".to_string(), JsonValue::Str(o.contract.clone()));
                om.insert("entity".to_string(), JsonValue::Str(o.entity.clone()));
                om.insert("invariant".to_string(), JsonValue::Str(o.invariant.clone()));
                om.insert("status".to_string(), JsonValue::Str(o.status.clone()));
                om.insert("proof_tier".to_string(), JsonValue::Str(o.proof_tier.clone()));
                JsonValue::Object(om)
            })
            .collect();
        m.insert("obligations".to_string(), JsonValue::Array(obs));
        JsonValue::Object(m)
    }
}

#[allow(clippy::too_many_arguments)]
fn analyze_contract(
    con: &Contract,
    entities: &BTreeMap<String, Entity>,
    refs: &BTreeMap<String, Refinement>,
    principals: &BTreeMap<String, Principal>,
    pols_by_ent: &BTreeMap<String, Vec<Policy>>,
    cert_entries: &mut Vec<JsonValue>,
    diags: &mut Vec<Diagnostic>,
    results: &mut Vec<ObligationResult>,
    unmodelled: &BTreeMap<String, Vec<String>>,
) -> (usize, bool) {
    let mut env = AbstractEnv::default();
    let mut actor: Option<String> = None;
    for p in &con.params {
        env.var_types.insert(p.name.clone(), p.type_name.clone());
        let base_t = resolve_base(&p.type_name, refs);
        if let Some((lo, hi)) = type_bounds(&base_t) {
            env.tighten(&p.name, Interval { lo, hi });
        }
        if let Some(vs) = parse_enum(&p.type_name) {
            env.enum_masks.insert(p.name.clone(), (vs.clone(), all_mask(vs.len())));
        }
        if let Some(rf) = refs.get(&p.type_name) {
            refine_env(&rf.predicate, true, &mut env, "", refs, &p.name);
        }
        if actor.is_none() {
            if let Some(pr) = principals.get(&p.type_name) {
                actor = Some(p.name.clone());
                for f in &pr.fields {
                    let fk = format!("{}.{}", p.name, f.name);
                    env.var_types.insert(fk.clone(), f.type_name.clone());
                    if let Some(vs) = parse_enum(&f.type_name) {
                        env.enum_masks.insert(fk, (vs.clone(), all_mask(vs.len())));
                    }
                }
            }
        }
    }
    let mut bindings = BTreeMap::new();
    let mut needs_z3 = Vec::new();
    let mut overflows = Vec::new();
    let mut trans_state = BTreeMap::new();
    let mut pol_state = BTreeMap::new();
    let mut ref_state = BTreeMap::new();
    let end_paths = match exec_paths(
        &con.body,
        vec![env],
        entities,
        refs,
        pols_by_ent,
        actor.as_deref(),
        &con.name,
        &mut bindings,
        &mut needs_z3,
        &mut overflows,
        &mut trans_state,
        &mut pol_state,
        &mut ref_state,
    ) {
        Ok(paths) => paths,
        Err(message) => {
            diags.push(Diagnostic {
                code: "LXE303".to_string(),
                message: format!("{}: {message}", con.name),
                line: con.span.line,
                col: con.span.col,
            });
            return (0, false);
        }
    };
    for p in &end_paths {
        for (b, en) in &p.bindings {
            if let Some(pols) = pols_by_ent.get(en) {
                let epols: Vec<&Policy> = pols
                    .iter()
                    .filter(|pol| {
                        let act = pol.action.as_deref();
                        if p.lookups.contains_key(b) {
                            pol.field.is_none()
                                && (matches!(act, None | Some("read"))
                                    || (act == Some("update") && p.written.contains(b)))
                        } else {
                            matches!(act, None | Some("create"))
                        }
                    })
                    .collect();
                eval_policies_on(&epols, p, actor.as_deref(), b, &mut pol_state);
            }
        }
    }

    let mut obs_count = 0usize;
    let mut ok_all = true;
    if !overflows.is_empty() {
        ok_all = false;
        obs_count += 1;
        results.push(ob(&con.name, &con.name, "side.overflow", "sat", TIER_CONSTRUCTION));
        diags.push(Diagnostic {
            code: "LXV001".to_string(),
            message: format!("Arithmetic overflow in {}: {}", con.name, overflows.join("; ")),
            line: con.span.line,
            col: con.span.col,
        });
    }
    if !needs_z3.is_empty() && bindings.is_empty() {
        ok_all = false;
        obs_count += 1;
        results.push(ob(&con.name, &con.name, "e3.tier1_fragment", "needs_z3", TIER_REQUIRES_Z3));
        diags.push(Diagnostic {
            code: "LXE301".to_string(),
            message: format!("Contract {} requires Z3: {}", con.name, needs_z3.join("; ")),
            line: con.span.line,
            col: con.span.col,
        });
    }

    for (bname, ename) in &bindings {
        let Some(ent) = entities.get(ename) else {
            continue;
        };
        let rel_paths: Vec<&AbstractEnv> = end_paths
            .iter()
            .filter(|p| p.bindings.get(bname) == Some(ename))
            .collect();
        for inv in &ent.invariants {
            if let Some(sc) = inv.scope.as_deref() {
                let trig = !rel_paths.is_empty()
                    && rel_paths.iter().any(|p| {
                        (sc == "create" && !p.lookups.contains_key(bname))
                            || (sc == "update" && p.lookups.contains_key(bname) && p.written.contains(bname))
                    });
                if trig {
                    ok_all = false;
                    obs_count += 1;
                    results.push(ob(&con.name, ename, &inv.name, "needs_z3", TIER_REQUIRES_Z3));
                    diags.push(Diagnostic {
                        code: "LXE301".to_string(),
                        message: format!("Obligation {} ({}.{}) exceeds E3 Tier 1 ({})", con.name, ename, inv.name, TIER_REQUIRES_Z3),
                        line: con.span.line,
                        col: con.span.col,
                    });
                }
                continue;
            }
            obs_count += 1;
            let (ok, witness) = if rel_paths.is_empty() {
                (None, None)
            } else {
                let res: Vec<(Option<bool>, Option<JsonValue>)> = rel_paths
                    .iter()
                    .map(|p| check_predicate(&inv.expr, p, bname, refs, ""))
                    .collect();
                if res.iter().any(|(o, _)| *o == Some(false)) {
                    (Some(false), None)
                } else if res.iter().all(|(o, w)| *o == Some(true) && w.is_some()) {
                    let mut ws: Vec<JsonValue> = res.into_iter().filter_map(|(_, w)| w).collect();
                    let w = if ws.len() == 1 {
                        ws.remove(0)
                    } else {
                        let mut m = BTreeMap::new();
                        m.insert("kind".to_string(), JsonValue::Str("case_split".to_string()));
                        m.insert("branches".to_string(), JsonValue::Array(ws));
                        JsonValue::Object(m)
                    };
                    (Some(true), Some(w))
                } else {
                    (None, None)
                }
            };
            if ok == Some(true) && needs_z3.is_empty() && overflows.is_empty() {
                results.push(ob(&con.name, ename, &inv.name, "unsat", TIER_CONSTRUCTION));
                let mut e = BTreeMap::new();
                e.insert("contract".to_string(), JsonValue::Str(con.name.clone()));
                e.insert("entity".to_string(), JsonValue::Str(ename.clone()));
                e.insert("invariant".to_string(), JsonValue::Str(inv.name.clone()));
                e.insert("formula".to_string(), JsonValue::Str(inv.source.clone()));
                e.insert("status".to_string(), JsonValue::Str("unsat".to_string()));
                e.insert("proof_tier".to_string(), JsonValue::Str(TIER_CONSTRUCTION.to_string()));
                e.insert("witness".to_string(), witness.unwrap());
                cert_entries.push(JsonValue::Object(e));
            } else if ok == Some(false) {
                ok_all = false;
                results.push(ob(&con.name, ename, &inv.name, "sat", TIER_CONSTRUCTION));
                diags.push(Diagnostic {
                    code: "LXV001".to_string(),
                    message: format!("Invariant falsified in {} ({}.{}): {}", con.name, ename, inv.name, inv.source),
                    line: con.span.line,
                    col: con.span.col,
                });
            } else {
                ok_all = false;
                results.push(ob(&con.name, ename, &inv.name, "needs_z3", TIER_REQUIRES_Z3));
                diags.push(Diagnostic {
                    code: "LXE301".to_string(),
                    message: format!("Obligation {} ({}.{}) exceeds E3 Tier 1 ({})", con.name, ename, inv.name, TIER_REQUIRES_Z3),
                    line: con.span.line,
                    col: con.span.col,
                });
            }
        }
    }

    let emit_sec = |inv_name: String, target_ent: String, formula: String, sat: bool, ok: bool, witness: Option<JsonValue>, obs_count: &mut usize, ok_all: &mut bool, results: &mut Vec<ObligationResult>, cert_entries: &mut Vec<JsonValue>, diags: &mut Vec<Diagnostic>| {
        *obs_count += 1;
        if sat {
            *ok_all = false;
            results.push(ob(&con.name, &target_ent, &inv_name, "sat", TIER_CONSTRUCTION));
            diags.push(Diagnostic {
                code: "LXV001".to_string(),
                message: format!("Obligation falsified in {} ({target_ent}.{inv_name}): {formula}", con.name),
                line: con.span.line,
                col: con.span.col,
            });
        } else if ok {
            results.push(ob(&con.name, &target_ent, &inv_name, "unsat", TIER_CONSTRUCTION));
            let mut e = BTreeMap::new();
            e.insert("contract".to_string(), JsonValue::Str(con.name.clone()));
            e.insert("entity".to_string(), JsonValue::Str(target_ent));
            e.insert("invariant".to_string(), JsonValue::Str(inv_name));
            e.insert("formula".to_string(), JsonValue::Str(formula));
            e.insert("status".to_string(), JsonValue::Str("unsat".to_string()));
            e.insert("proof_tier".to_string(), JsonValue::Str(TIER_CONSTRUCTION.to_string()));
            e.insert("witness".to_string(), witness.unwrap());
            cert_entries.push(JsonValue::Object(e));
        } else {
            *ok_all = false;
            results.push(ob(&con.name, &target_ent, &inv_name, "needs_z3", TIER_REQUIRES_Z3));
            diags.push(Diagnostic {
                code: "LXE301".to_string(),
                message: format!("Obligation {} ({target_ent}.{inv_name}) exceeds E3 Tier 1 ({})", con.name, TIER_REQUIRES_Z3),
                line: con.span.line,
                col: con.span.col,
            });
        }
    };

    for ((ename, fld), st) in trans_state {
        let formula = st
            .rules
            .iter()
            .map(|(f, ts)| format!("{f} -> {}", ts.join(" | ")))
            .collect::<Vec<_>>()
            .join(", ");
        let ok = !st.sat && !st.unk && needs_z3.is_empty() && overflows.is_empty();
        let mut w = BTreeMap::new();
        w.insert("kind".to_string(), JsonValue::Str("ir_transitions".to_string()));
        emit_sec(
            format!("transitions.{fld}"),
            ename,
            formula,
            st.sat,
            ok,
            Some(JsonValue::Object(w)),
            &mut obs_count,
            &mut ok_all,
            results,
            cert_entries,
            diags,
        );
    }
    for ((ename, pname), st) in pol_state {
        let ok = !st.sat && !st.unk && needs_z3.is_empty() && overflows.is_empty();
        let mut w = BTreeMap::new();
        w.insert("kind".to_string(), JsonValue::Str("ir_policy".to_string()));
        emit_sec(
            format!("policy.{pname}"),
            ename,
            st.formula,
            st.sat,
            ok,
            Some(JsonValue::Object(w)),
            &mut obs_count,
            &mut ok_all,
            results,
            cert_entries,
            diags,
        );
    }
    for ((tent, rname), st) in ref_state {
        let ok = !st.sat && !st.unk && needs_z3.is_empty() && overflows.is_empty() && st.w.is_some();
        emit_sec(
            format!("refine.{rname}"),
            tent,
            st.formula,
            st.sat,
            ok,
            st.w,
            &mut obs_count,
            &mut ok_all,
            results,
            cert_entries,
            diags,
        );
    }

    // Fail closed on obligations the Z3 path checks but this prover does not model
    // (mirrors `_unmodelled_obligations` in kernel_e3/constructive.py).
    for idx in 0..con.ensures.len() {
        ok_all = false;
        obs_count += 1;
        let ename_e = con.name.clone();
        let inv_n = format!("ensures.{idx}");
        results.push(ob(&con.name, &ename_e, &inv_n, "needs_z3", TIER_REQUIRES_Z3));
        diags.push(Diagnostic {
            code: "LXE301".to_string(),
            message: format!("Obligation {} ({}.{}) exceeds E3 Tier 1 ({})", con.name, ename_e, inv_n, TIER_REQUIRES_Z3),
            line: con.span.line,
            col: con.span.col,
        });
    }
    let bound: BTreeSet<&String> = bindings.values().collect();
    for ename in bound {
        for name in unmodelled.get(ename).into_iter().flatten() {
            ok_all = false;
            obs_count += 1;
            results.push(ob(&con.name, ename, name, "needs_z3", TIER_REQUIRES_Z3));
            diags.push(Diagnostic {
                code: "LXE301".to_string(),
                message: format!("Obligation {} ({}.{}) is not modelled by the native prover", con.name, ename, name),
                line: con.span.line,
                col: con.span.col,
            });
        }
    }
    (obs_count, ok_all)
}

fn synth_val(key: &str, ty: &str, env: &AbstractEnv, ivs: &BTreeMap<String, Interval>, refs: &BTreeMap<String, Refinement>) -> JsonValue {
    let rty = resolve_base(ty, refs);
    if let Some(inner) = rty.strip_prefix("Optional<").and_then(|s| s.strip_suffix('>')) {
        return if env.known_some.contains(key) {
            synth_val(key, inner.trim(), env, ivs, refs)
        } else {
            JsonValue::Null
        };
    }
    let base = base_head(&rty);
    if let Some((blo, bhi)) = type_bounds(base) {
        let iv = ivs.get(key).copied().unwrap_or(Interval { lo: blo, hi: bhi });
        let mut v = 0i128;
        if let Some(lo) = iv.lo { if v < lo { v = lo; } }
        if let Some(hi) = iv.hi { if v > hi { v = hi; } }
        return JsonValue::Int(v);
    }
    if base == "Enum" {
        if let Some((vs, mask)) = env.enum_masks.get(key).cloned().or_else(|| parse_enum(&rty).map(|v| { let n = v.len(); (v, all_mask(n)) })) {
            let pick = vs.iter().enumerate().find(|(i, _)| (mask & (1u64 << i)) != 0).map(|(_, s)| s.clone()).unwrap_or_else(|| vs.first().cloned().unwrap_or_default());
            return JsonValue::Str(pick);
        }
        return JsonValue::Str(String::new());
    }
    if base == "List" { return JsonValue::Array(Vec::new()); }
    if matches!(base, "Bool" | "Boolean") { return JsonValue::Bool(false); }
    if matches!(base, "UUID" | "Ref" | "ref") {
        return JsonValue::Str(env.known_eq_str.get(key).cloned().unwrap_or_else(|| "u0".to_string()));
    }
    if base == "Email" {
        return JsonValue::Str(env.known_eq_str.get(key).cloned().unwrap_or_else(|| "a@b.c".to_string()));
    }
    if let Some(s) = env.known_eq_str.get(key) { return JsonValue::Str(s.clone()); }
    let neq = env.known_neq_str.get(key);
    let pick = ["s", "s1", "s2", "s3"].into_iter().find(|c| neq.is_none_or(|s| !s.contains(*c))).unwrap_or("s");
    JsonValue::Str(pick.to_string())
}

fn synth_entity_row(ent: &Entity, env: &AbstractEnv, refs: &BTreeMap<String, Refinement>) -> BTreeMap<String, JsonValue> {
    let mut ivs = env.intervals.clone();
    for _ in 0..ent.fields.len().max(1) {
        for ((a, b), d) in &env.diffs {
            let (Some(ia), Some(ib)) = (ivs.get(a).copied(), ivs.get(b).copied()) else { continue };
            let mut na = ia;
            let mut nb = ib;
            if let (Some(dl), Some(blo)) = (d.lo, ib.lo) { if let Some(v) = blo.checked_add(dl) { na = na.intersect(Interval { lo: Some(v), hi: None }); } }
            if let (Some(dh), Some(bhi)) = (d.hi, ib.hi) { if let Some(v) = bhi.checked_add(dh) { na = na.intersect(Interval { lo: None, hi: Some(v) }); } }
            if let (Some(dl), Some(ahi)) = (d.lo, ia.hi) { if let Some(v) = ahi.checked_sub(dl) { nb = nb.intersect(Interval { lo: None, hi: Some(v) }); } }
            if let (Some(dh), Some(alo)) = (d.hi, ia.lo) { if let Some(v) = alo.checked_sub(dh) { nb = nb.intersect(Interval { lo: Some(v), hi: None }); } }
            ivs.insert(a.clone(), na);
            ivs.insert(b.clone(), nb);
        }
    }
    ent.fields.iter().map(|f| (f.name.clone(), synth_val(&format!("{}.{}", ent.name, f.name), &f.type_name, env, &ivs, refs))).collect()
}

fn non_vacuity_entry(sys_name: &str, ent_name: &str, inv: &str, rows: BTreeMap<String, JsonValue>) -> BTreeMap<String, JsonValue> {
    BTreeMap::from([
        ("contract".to_string(), JsonValue::Str(sys_name.to_string())),
        ("entity".to_string(), JsonValue::Str(ent_name.to_string())),
        ("invariant".to_string(), JsonValue::Str(inv.to_string())),
        ("formula".to_string(), JsonValue::Str("exists row".to_string())),
        ("status".to_string(), JsonValue::Str("unsat".to_string())),
        ("proof_tier".to_string(), JsonValue::Str(TIER_CONSTRUCTION.to_string())),
        ("witness".to_string(), JsonValue::Object(BTreeMap::from([
            ("kind".to_string(), JsonValue::Str("ir_non_vacuity".to_string())),
            ("rows".to_string(), JsonValue::Object(rows)),
        ]))),
        ("assumes".to_string(), JsonValue::Array(Vec::new())),
    ])
}

fn is_valid_cron_segment(seg: &str) -> bool {
    if let Some(rest) = seg.strip_prefix('*') {
        if rest.is_empty() {
            return true;
        }
        return rest
            .strip_prefix('/')
            .is_some_and(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()));
    }
    seg.split(',').all(|p| {
        let (base, step) = match p.split_once('/') {
            Some((b, s)) => (b, Some(s)),
            None => (p, None),
        };
        if let Some(s) = step {
            if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) {
                return false;
            }
        }
        match base.split_once('-') {
            Some((a, b)) => {
                !a.is_empty()
                    && !b.is_empty()
                    && a.bytes().all(|c| c.is_ascii_digit())
                    && b.bytes().all(|c| c.is_ascii_digit())
            }
            None => !base.is_empty() && base.bytes().all(|c| c.is_ascii_digit()),
        }
    })
}

fn is_valid_cron_schedule(schedule: &str) -> bool {
    let fields: Vec<&str> = schedule.split_whitespace().collect();
    fields.len() == 5 && fields.iter().all(|f| is_valid_cron_segment(f))
}

pub fn verify_program_constructive(prog: &Program) -> NativeCheckReport {
    let desugared_owned;
    let prog = if crate::ergonomics::needs_ergonomics_desugar(prog) {
        let mut cloned = prog.clone();
        if let Err(err) = crate::ergonomics::desugar_ergonomics(&mut cloned) {
            return NativeCheckReport {
                passed: false,
                halted: true,
                obligations_count: 0,
                diagnostics: vec![Diagnostic {
                    code: err.code,
                    message: err.message,
                    line: err.span.line,
                    col: err.span.col,
                }],
                proof_certificate: None,
                obligations: Vec::new(),
            };
        }
        desugared_owned = cloned;
        &desugared_owned
    } else {
        prog
    };
    // Fail closed: never report a pass for input the native subset skipped. Contracts
    // are still analysed below so per-obligation results stay visible, but any
    // unsupported construct forces `passed = false` and withholds the certificate.
    let unsupported_diags: Vec<Diagnostic> = prog
        .unsupported
        .iter()
        .map(|u| Diagnostic {
            code: "LXE303".to_string(),
            message: format!("{}; check it with the Python compiler (`skylang check`)", u.construct),
            line: u.span.line,
            col: u.span.col,
        })
        .collect();
    let Some(sys) = prog.systems.first() else {
        let ok = unsupported_diags.is_empty();
        return NativeCheckReport {
            passed: ok,
            halted: !ok,
            obligations_count: 0,
            diagnostics: unsupported_diags,
            proof_certificate: None,
            obligations: Vec::new(),
        };
    };

    if sys.dof == Some(0) {
        return NativeCheckReport {
            passed: false,
            halted: true,
            obligations_count: 0,
            diagnostics: vec![Diagnostic {
                code: "LXD002".to_string(),
                message: format!("System {} has dof: 0 (overspecified)", sys.name),
                line: sys.span.line,
                col: sys.span.col,
            }],
            proof_certificate: None,
            obligations: Vec::new(),
        };
    }

    let mut entities = BTreeMap::new();
    for ent in &sys.entities {
        entities.insert(ent.name.clone(), ent.clone());
    }
    let refs: BTreeMap<String, Refinement> = sys
        .refinements
        .iter()
        .map(|r| (r.name.clone(), r.clone()))
        .collect();
    let principals: BTreeMap<String, Principal> = sys
        .principals
        .iter()
        .map(|p| (p.name.clone(), p.clone()))
        .collect();
    let mut pols_by_ent: BTreeMap<String, Vec<Policy>> = BTreeMap::new();
    for pol in &sys.policies {
        pols_by_ent.entry(pol.entity.clone()).or_default().push(pol.clone());
    }

    let mut unmodelled: BTreeMap<String, Vec<String>> = BTreeMap::new();
    for rel in &sys.relations {
        unmodelled.entry(rel.entity.clone()).or_default().push(format!("relation.{}", rel.name));
    }

    let mut cert_entries = Vec::new();
    let mut diags = unsupported_diags;
    let mut results = Vec::new();
    let mut total_obs = 0usize;
    let mut all_ok = prog.unsupported.is_empty();

    if !sys.forges.is_empty() || !sys.workflows.is_empty() {
        all_ok = false;
        total_obs += 1;
        results.push(ob(&sys.name, &sys.name, "e3.external_boundary", "needs_z3", TIER_REQUIRES_Z3));
        diags.push(Diagnostic {
            code: "LXE301".to_string(),
            message: format!("System {} uses forge/workflow boundaries requiring Z3 ({})", sys.name, TIER_REQUIRES_Z3),
            line: sys.span.line,
            col: sys.span.col,
        });
    }
    for st in &sys.streams {
        if st.kind != "EventQueue" {
            all_ok = false;
            diags.push(Diagnostic {
                code: "LXR002".to_string(),
                message: format!(
                    "unknown or unsupported stream kind '{}' on {}; only EventQueue is supported",
                    st.kind, st.name
                ),
                line: st.span.line,
                col: st.span.col,
            });
        } else if !st.payload.is_empty() && !entities.contains_key(&st.payload) {
            all_ok = false;
            diags.push(Diagnostic {
                code: "LXR001".to_string(),
                message: format!(
                    "stream {} references unknown payload {}",
                    st.name, st.payload
                ),
                line: st.span.line,
                col: st.span.col,
            });
        }
    }
    for sm in &sys.seams {
        if let Some(ref st_name) = sm.binds {
            if !sys.stitches.iter().any(|s| &s.name == st_name) {
                all_ok = false;
                diags.push(Diagnostic {
                    code: "LXR001".to_string(),
                    message: format!("seam {} binds unknown stitch {}", sm.name, st_name),
                    line: sm.span.line,
                    col: sm.span.col,
                });
            }
        }
    }
    for st in &sys.stores {
        if st.kind != "Relational" {
            all_ok = false;
            diags.push(Diagnostic {
                code: "LXR002".to_string(),
                message: format!(
                    "unknown or unsupported store kind '{}' on {}; only Relational is supported",
                    st.kind, st.name
                ),
                line: st.span.line,
                col: st.span.col,
            });
        }
    }
    let mut seen_crons: BTreeSet<&str> = BTreeSet::new();
    let contracts_by_name: BTreeMap<&str, &Contract> =
        sys.contracts.iter().map(|c| (c.name.as_str(), c)).collect();
    for cr in &sys.crons {
        if !seen_crons.insert(cr.name.as_str()) {
            all_ok = false;
            diags.push(Diagnostic {
                code: "LXR001".to_string(),
                message: format!("duplicate cron '{}'", cr.name),
                line: cr.span.line,
                col: cr.span.col,
            });
            continue;
        }
        if !is_valid_cron_schedule(&cr.schedule) {
            all_ok = false;
            diags.push(Diagnostic {
                code: "LXR008".to_string(),
                message: format!("cron '{}' has invalid 5-field schedule '{}'", cr.name, cr.schedule),
                line: cr.span.line,
                col: cr.span.col,
            });
            continue;
        }
        if cr.action_kind == "invoke" {
            let Some(target) = contracts_by_name.get(cr.target.as_str()) else {
                all_ok = false;
                diags.push(Diagnostic {
                    code: "LXR002".to_string(),
                    message: format!("cron '{}' invokes unknown contract '{}'", cr.name, cr.target),
                    line: cr.span.line,
                    col: cr.span.col,
                });
                continue;
            };
            if let Some(pp) = target.params.iter().find(|p| principals.contains_key(&p.type_name)) {
                all_ok = false;
                diags.push(Diagnostic {
                    code: "LXR008".to_string(),
                    message: format!(
                        "cron '{}' cannot target principal-gated '{}' (requires {}: {})",
                        cr.name, cr.target, pp.name, pp.type_name
                    ),
                    line: cr.span.line,
                    col: cr.span.col,
                });
                continue;
            }
            let expected: BTreeSet<&str> = target.params.iter().map(|p| p.name.as_str()).collect();
            let got: BTreeSet<&str> = cr.args.iter().map(|(k, _)| k.as_str()).collect();
            if expected != got {
                all_ok = false;
                diags.push(Diagnostic {
                    code: "LXR008".to_string(),
                    message: format!(
                        "cron '{}' args mismatch for '{}': expected {:?}, got {:?}",
                        cr.name, cr.target, expected, got
                    ),
                    line: cr.span.line,
                    col: cr.span.col,
                });
            }
        } else {
            let Some(wf) = sys.workflows.iter().find(|w| w.name == cr.target) else {
                all_ok = false;
                diags.push(Diagnostic {
                    code: "LXR002".to_string(),
                    message: format!("cron '{}' triggers unknown workflow '{}'", cr.name, cr.target),
                    line: cr.span.line,
                    col: cr.span.col,
                });
                continue;
            };
            if let Some(pp) = wf.params.iter().find(|p| principals.contains_key(&p.type_name)) {
                all_ok = false;
                diags.push(Diagnostic {
                    code: "LXR008".to_string(),
                    message: format!(
                        "cron '{}' cannot target principal-gated '{}' (requires {}: {})",
                        cr.name, cr.target, pp.name, pp.type_name
                    ),
                    line: cr.span.line,
                    col: cr.span.col,
                });
                continue;
            }
            let expected: BTreeSet<&str> = wf.params.iter().map(|p| p.name.as_str()).collect();
            let got: BTreeSet<&str> = cr.args.iter().map(|(k, _)| k.as_str()).collect();
            if expected != got {
                all_ok = false;
                diags.push(Diagnostic {
                    code: "LXR008".to_string(),
                    message: format!(
                        "cron '{}' args mismatch for '{}': expected {:?}, got {:?}",
                        cr.name, cr.target, expected, got
                    ),
                    line: cr.span.line,
                    col: cr.span.col,
                });
            }
        }
    }

    let ir = crate::contract_ir::contract_ir(prog).unwrap_or(JsonValue::Null);
    let mut seed_rows: BTreeMap<String, BTreeMap<String, JsonValue>> = BTreeMap::new();
    for ent in entities.values() {
        let seeded = entity_seed_env(ent, &ent.name, true, &refs);
        if seeded.unreachable {
            all_ok = false;
            total_obs += 1;
            results.push(ob(&sys.name, &ent.name, "dof.overspecified", "sat", TIER_CONSTRUCTION));
            diags.push(Diagnostic {
                code: "LXD002".to_string(),
                message: format!("Entity {}.{} has contradicting invariants", sys.name, ent.name),
                line: ent.span.line,
                col: ent.span.col,
            });
        } else {
            let row = synth_entity_row(ent, &seeded, &refs);
            let has_ax = ent.invariants.iter().any(|i| i.scope.is_none()) || ent.fields.iter().any(|f| refs.contains_key(&f.type_name));
            if !matches!(ir, JsonValue::Null) && has_ax {
                let rows = BTreeMap::from([("row".to_string(), JsonValue::Object(row.clone()))]);
                let entry_map = non_vacuity_entry(&sys.name, &ent.name, "non_vacuity.entity", rows);
                if check_ir_non_vacuity(&ir, &entry_map).is_ok() {
                    total_obs += 1;
                    results.push(ob(&sys.name, &ent.name, "non_vacuity.entity", "unsat", TIER_CONSTRUCTION));
                    cert_entries.push(JsonValue::Object(entry_map));
                }
            }
            seed_rows.insert(ent.name.clone(), row);
        }
    }
    for rel in &sys.relations {
        if matches!(ir, JsonValue::Null) || rel.scope.is_some() { continue; }
        let Some(src) = seed_rows.get(&rel.entity).cloned() else { continue };
        let mut rows_map = BTreeMap::from([("row".to_string(), JsonValue::Object(src.clone()))]);
        let mut ok_fk = true;
        for (fk, tent) in &rel.bindings {
            let (Some(mut tgt), Some(fk_val)) = (seed_rows.get(tent).cloned(), src.get(fk).filter(|v| !matches!(v, JsonValue::Null)).cloned()) else {
                ok_fk = false;
                break;
            };
            tgt.insert("id".to_string(), fk_val);
            rows_map.insert(fk.clone(), JsonValue::Object(tgt));
        }
        if ok_fk {
            let inv = format!("non_vacuity.relation.{}", rel.name);
            let entry_map = non_vacuity_entry(&sys.name, &rel.entity, &inv, rows_map);
            if check_ir_non_vacuity(&ir, &entry_map).is_ok() {
                total_obs += 1;
                results.push(ob(&sys.name, &rel.entity, &inv, "unsat", TIER_CONSTRUCTION));
                cert_entries.push(JsonValue::Object(entry_map));
            }
        }
    }

    for con in &sys.contracts {
        let (n, ok) = analyze_contract(
            con,
            &entities,
            &refs,
            &principals,
            &pols_by_ent,
            &mut cert_entries,
            &mut diags,
            &mut results,
            &unmodelled,
        );
        total_obs += n;
        if !ok {
            all_ok = false;
        }
    }

    let cert = if all_ok {
        Some(build_proof_certificate(&sys.name, cert_entries, ir))
    } else {
        None
    };

    NativeCheckReport {
        passed: all_ok,
        halted: !all_ok,
        obligations_count: total_obs,
        diagnostics: diags,
        proof_certificate: cert,
        obligations: results,
    }
}
