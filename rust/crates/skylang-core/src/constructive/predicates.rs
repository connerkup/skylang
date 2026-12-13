//! Predicate checking, refinement, and policy/transition/refinement evaluation helpers.

use std::collections::BTreeMap;

use skylang_e3::certificate::MAX_CASES;
use skylang_e3::json::JsonValue;

use crate::ast::{Entity, Expr, Policy, Refinement};

use super::domain::*;

pub(super) fn split_bool_clauses<'a>(expr: &'a Expr, truth: bool) -> Result<Vec<Vec<(&'a Expr, bool)>>, ()> {
    match expr {
        Expr::Unary(op, inner) if op == "not" || op == "!" => split_bool_clauses(inner, !truth),
        Expr::Binary(l, op, r) => {
            let is_and = op == "and" || op == "&&";
            let is_or = op == "or" || op == "||";
            if (is_and && truth) || (is_or && !truth) {
                let ls = split_bool_clauses(l, truth)?;
                let rs = split_bool_clauses(r, truth)?;
                let mut out = Vec::with_capacity(ls.len() * rs.len());
                for a in &ls {
                    for b in &rs {
                        let mut c = a.clone();
                        c.extend(b.iter().copied());
                        out.push(c);
                        if out.len() > MAX_CASES {
                            return Err(());
                        }
                    }
                }
                Ok(out)
            } else if (is_or && truth) || (is_and && !truth) {
                let mut out = split_bool_clauses(l, truth)?;
                out.extend(split_bool_clauses(r, truth)?);
                if out.len() > MAX_CASES {
                    return Err(());
                }
                Ok(out)
            } else {
                Ok(vec![vec![(expr, truth)]])
            }
        }
        _ => Ok(vec![vec![(expr, truth)]]),
    }
}

pub(super) fn refine_env(
    expr: &Expr,
    truth: bool,
    env: &mut AbstractEnv,
    binding: &str,
    refs: &BTreeMap<String, Refinement>,
    self_key: &str,
) -> bool {
    match expr {
        Expr::Unary(op, inner) if op == "not" || op == "!" => {
            refine_env(inner, !truth, env, binding, refs, self_key)
        }
        Expr::BoolLit(b) => {
            if *b != truth {
                env.unreachable = true;
            }
            true
        }
        Expr::Binary(l, op, r) => {
            if (op == "and" || op == "&&") && truth {
                return refine_env(l, true, env, binding, refs, self_key)
                    && refine_env(r, true, env, binding, refs, self_key);
            }
            if (op == "or" || op == "||") && !truth {
                return refine_env(l, false, env, binding, refs, self_key)
                    && refine_env(r, false, env, binding, refs, self_key);
            }
            let effective_op = if truth {
                op.as_str()
            } else {
                match neg_op(op) {
                    Some(no) => no,
                    None => return false,
                }
            };
            let Some(flipped_op) = flip_op(effective_op) else {
                return false;
            };
            let lk = var_key(l, binding, self_key);
            let rk = var_key(r, binding, self_key);
            if matches!(r.as_ref(), Expr::NullLit) {
                if let Some(ref k) = lk {
                    if effective_op == "==" {
                        env.known_none.insert(k.clone());
                    } else {
                        env.known_some.insert(k.clone());
                    }
                    return true;
                }
            }
            if matches!(effective_op, "==" | "!=") {
                let mut handled_enum = false;
                for (ko, val_e) in [(&lk, r.as_ref()), (&rk, l.as_ref())] {
                    if let Some(k) = ko {
                        if let Some((vs, cur)) = env.enum_masks.get(k).cloned() {
                            if let Some(m) = resolve_enum_mask(val_e, &vs, env) {
                                let nxt = if effective_op == "==" {
                                    cur & m
                                } else if m.count_ones() == 1 {
                                    cur & (all_mask(vs.len()) ^ m)
                                } else {
                                    cur
                                };
                                env.enum_masks.insert(k.clone(), (vs, nxt));
                                if nxt == 0 {
                                    env.unreachable = true;
                                }
                                handled_enum = true;
                            }
                        }
                    }
                }
                if let (Some(la), Some(rb)) = (&lk, &rk) {
                    if effective_op == "==" {
                        env.union_path(la, rb);
                    } else {
                        env.disequal_path(la, rb);
                    }
                    return true;
                }
                if handled_enum {
                    return true;
                }
            }
            if let (Some(ref k), Expr::StrLit(s)) = (&lk, r.as_ref()) {
                if effective_op == "==" {
                    if env.known_neq_str.get(k).is_some_and(|set| set.contains(s)) {
                        env.unreachable = true;
                    }
                    env.known_eq_str.insert(k.clone(), s.clone());
                } else if effective_op == "!=" {
                    if env.known_eq_str.get(k) == Some(s) {
                        env.unreachable = true;
                    }
                    env.known_neq_str.entry(k.clone()).or_default().insert(s.clone());
                }
                return true;
            }
            if let Some(ref k) = lk {
                let is_curr = env.var_types.get(k).is_some_and(|t| is_currency(t, refs));
                if let Some(c) = const_minor(r, is_curr) {
                    if let Some(iv) = const_bound(effective_op, c) {
                        env.tighten(k, iv);
                    }
                    return true;
                }
            }
            if let Some(ref k) = rk {
                let is_curr = env.var_types.get(k).is_some_and(|t| is_currency(t, refs));
                if let Some(c) = const_minor(l, is_curr) {
                    if let Some(iv) = const_bound(flipped_op, c) {
                        env.tighten(k, iv);
                    }
                    return true;
                }
            }
            if let Expr::Binary(sub_l, sub_op, sub_r) = l.as_ref() {
                if sub_op == "-" && matches!(effective_op, ">=" | ">") {
                    if let (Some(a), Some(b)) = (
                        var_key(sub_l, binding, self_key),
                        var_key(sub_r, binding, self_key),
                    ) {
                        if let Some(riv) = eval_interval(r, env, binding, "", refs, self_key, None) {
                            let bump = if effective_op == ">" { 1 } else { 0 };
                            env.tighten_diff(
                                &a,
                                &b,
                                Interval {
                                    lo: riv.lo.map(|v| v + bump),
                                    hi: None,
                                },
                            );
                            if let Some(rk_sym) = rk.as_ref() {
                                if effective_op == ">=" {
                                    env.sym_diff_ge.insert((a, b), rk_sym.clone());
                                }
                            }
                            return true;
                        }
                    }
                }
            }
            if let (Some(ref lkey), Some(ref rkey)) = (&lk, &rk) {
                if matches!(effective_op, ">=" | ">" | "<=" | "<") {
                    let (a, b) = if matches!(effective_op, ">=" | ">") {
                        (lkey.as_str(), rkey.as_str())
                    } else {
                        (rkey.as_str(), lkey.as_str())
                    };
                    let min_diff = if matches!(effective_op, ">" | "<") { 1 } else { 0 };
                    env.tighten_diff(a, b, Interval { lo: Some(min_diff), hi: None });
                    let r_iv = eval_interval(r, env, binding, "", refs, self_key, None);
                    let l_iv = eval_interval(l, env, binding, "", refs, self_key, None);
                    if let (Some(riv), true) = (r_iv, matches!(effective_op, ">=" | ">")) {
                        if let Some(rlo) = riv.lo {
                            env.tighten(
                                lkey,
                                Interval {
                                    lo: Some(rlo + if effective_op == ">" { 1 } else { 0 }),
                                    hi: None,
                                },
                            );
                        }
                    }
                    if let (Some(liv), true) = (l_iv, matches!(effective_op, ">=" | ">")) {
                        if let Some(lhi) = liv.hi {
                            env.tighten(
                                rkey,
                                Interval {
                                    lo: None,
                                    hi: Some(lhi - if effective_op == ">" { 1 } else { 0 }),
                                },
                            );
                        }
                    }
                    return true;
                }
            }
            false
        }
        _ => false,
    }
}

pub(super) fn pol_var_key(e: &Expr, actor: &str, row: &str) -> Option<String> {
    let rep = |s: &str| -> String {
        match s {
            "actor" => actor.to_string(),
            "row" => row.to_string(),
            other => other.to_string(),
        }
    };
    match e {
        Expr::Name(n) => Some(rep(n)),
        Expr::Field(obj, fld) => {
            if let Expr::Name(base) = obj.as_ref() {
                Some(format!("{}.{fld}", rep(base)))
            } else {
                None
            }
        }
        _ => None,
    }
}

pub(super) fn eval_pol(expr: &Expr, env: &AbstractEnv, actor: &str, row: &str) -> Option<bool> {
    match expr {
        Expr::BoolLit(b) => Some(*b),
        Expr::Unary(op, inner) if op == "not" || op == "!" => eval_pol(inner, env, actor, row).map(|v| !v),
        Expr::Binary(l, op, r) if op == "and" || op == "&&" => {
            match (eval_pol(l, env, actor, row), eval_pol(r, env, actor, row)) {
                (Some(false), _) | (_, Some(false)) => Some(false),
                (Some(true), Some(true)) => Some(true),
                _ => None,
            }
        }
        Expr::Binary(l, op, r) if op == "or" || op == "||" => {
            match (eval_pol(l, env, actor, row), eval_pol(r, env, actor, row)) {
                (Some(true), _) | (_, Some(true)) => Some(true),
                (Some(false), Some(false)) => Some(false),
                _ => None,
            }
        }
        Expr::Binary(l, op, r) if op == "==" || op == "!=" => {
            let eq = op == "==";
            let lk = pol_var_key(l, actor, row);
            let rk = pol_var_key(r, actor, row);
            for (ko, ve) in [(&lk, r.as_ref()), (&rk, l.as_ref())] {
                if let Some(k) = ko {
                    if let Some((vs, m)) = env.enum_masks.get(k) {
                        let vname = match ve {
                            Expr::Name(s) | Expr::StrLit(s) => Some(s.as_str()),
                            _ => None,
                        };
                        if let Some(pos) = vname.and_then(|v| vs.iter().position(|x| x == v)) {
                            let bit = 1u64 << pos;
                            let res = if *m == bit { Some(true) } else if (*m & bit) == 0 { Some(false) } else { None };
                            return res.map(|b| if eq { b } else { !b });
                        }
                    }
                }
            }
            if let (Some(lk), Some(rk)) = (lk, rk) {
                if lk == rk || env.canon.get(&lk).is_some_and(|g| env.canon.get(&rk) == Some(g)) {
                    return Some(eq);
                }
                let pair = if lk <= rk { (lk.clone(), rk.clone()) } else { (rk.clone(), lk.clone()) };
                let (gl, gr) = (env.canon.get(&lk).copied(), env.canon.get(&rk).copied());
                if env.neqs.contains(&pair)
                    || (gl.is_some()
                        && gr.is_some()
                        && env.neqs.iter().any(|(x, y)| {
                            let p = (env.canon.get(x).copied(), env.canon.get(y).copied());
                            p == (gl, gr) || p == (gr, gl)
                        }))
                {
                    return Some(!eq);
                }
                if let (Some((lv, lm)), Some((rv, rm))) = (env.enum_masks.get(&lk), env.enum_masks.get(&rk)) {
                    if lv == rv && (*lm & *rm) == 0 {
                        return Some(!eq);
                    }
                }
            }
            None
        }
        _ => None,
    }
}

pub(super) fn interval_bound_witness(derived: Interval, g_lo: Option<i128>, g_hi: Option<i128>) -> JsonValue {
    let mut goal = BTreeMap::new();
    goal.insert(
        "lo".to_string(),
        g_lo.map(JsonValue::Int).unwrap_or(JsonValue::Null),
    );
    goal.insert(
        "hi".to_string(),
        g_hi.map(JsonValue::Int).unwrap_or(JsonValue::Null),
    );
    let mut w = BTreeMap::new();
    w.insert("kind".to_string(), JsonValue::Str("interval_bound".to_string()));
    w.insert("derived".to_string(), derived.to_json());
    w.insert("goal".to_string(), JsonValue::Object(goal));
    JsonValue::Object(w)
}

pub(super) fn check_predicate(
    expr: &Expr,
    env: &AbstractEnv,
    binding: &str,
    refs: &BTreeMap<String, Refinement>,
    self_key: &str,
) -> (Option<bool>, Option<JsonValue>) {
    if env.unreachable {
        return (None, None);
    }
    if let Expr::BoolLit(b) = expr {
        return if *b {
            (Some(true), Some(interval_bound_witness(Interval::exact(1), Some(1), Some(1))))
        } else {
            (Some(false), None)
        };
    }
    let Expr::Binary(l, op, r) = expr else {
        return (None, None);
    };
    if op == "and" || op == "&&" {
        let (lr, lw) = check_predicate(l, env, binding, refs, self_key);
        let (rr, rw) = check_predicate(r, env, binding, refs, self_key);
        if lr == Some(false) || rr == Some(false) {
            return (Some(false), None);
        }
        if let (Some(true), Some(true), Some(lwi), Some(rwi)) = (lr, rr, lw, rw) {
            let mut m = BTreeMap::new();
            m.insert("kind".to_string(), JsonValue::Str("case_split".to_string()));
            m.insert("branches".to_string(), JsonValue::Array(vec![lwi, rwi]));
            return (Some(true), Some(JsonValue::Object(m)));
        }
        return (None, None);
    }
    let lk = var_key(l, binding, self_key);
    if matches!(r.as_ref(), Expr::NullLit) {
        if let Some(ref k) = lk {
            if (op == "!=" && env.known_some.contains(k))
                || (op == "==" && env.known_none.contains(k))
            {
                return (
                    Some(true),
                    Some(interval_bound_witness(Interval::exact(1), Some(1), Some(1))),
                );
            }
            return (None, None);
        }
    }
    if let Some((g_lo, g_hi)) = goal_range(op) {
        let curr = has_currency_ctx(l, env, refs, binding, self_key, "")
            || has_currency_ctx(r, env, refs, binding, self_key, "");
        let diff_expr = Expr::Binary(l.clone(), "-".to_string(), r.clone());
        if let Some(diff_iv) = eval_interval(&diff_expr, env, binding, "", refs, self_key, Some(curr)) {
            if !diff_iv.is_empty() {
                if diff_iv.within(g_lo, g_hi) {
                    return (Some(true), Some(interval_bound_witness(diff_iv, g_lo, g_hi)));
                }
                if op == "==" {
                    if diff_iv.within(Some(1), None) || diff_iv.within(None, Some(-1)) {
                        return (Some(false), None);
                    }
                } else if let Some(nop) = neg_op(op) {
                    if let Some((nlo, nhi)) = goal_range(nop) {
                        if diff_iv.within(nlo, nhi) {
                            return (Some(false), None);
                        }
                    }
                }
            }
        }
    }
    (None, None)
}

pub(super) fn entity_seed_env(
    ent: &Entity,
    binding: &str,
    apply_invs: bool,
    refs: &BTreeMap<String, Refinement>,
) -> AbstractEnv {
    let mut env = AbstractEnv::default();
    for f in &ent.fields {
        let key = format!("{binding}.{}", f.name);
        env.var_types.insert(key.clone(), f.type_name.clone());
        let base_t = resolve_base(&f.type_name, refs);
        if let Some((lo, hi)) = type_bounds(&base_t) {
            env.tighten(&key, Interval { lo, hi });
        }
        if let Some(vs) = parse_enum(&f.type_name) {
            env.enum_masks.insert(key, (vs.clone(), all_mask(vs.len())));
        }
    }
    if apply_invs {
        for f in &ent.fields {
            if let Some(r) = refs.get(&f.type_name) {
                let key = format!("{binding}.{}", f.name);
                refine_env(&r.predicate, true, &mut env, "", refs, &key);
            }
        }
        for inv in &ent.invariants {
            if inv.scope.is_none() {
                refine_env(&inv.expr, true, &mut env, binding, refs, "");
            }
        }
    }
    env
}

pub(super) struct TransState {
    pub(super) sat: bool,
    pub(super) unk: bool,
    pub(super) rules: Vec<(String, Vec<String>)>,
}

pub(super) struct PolState {
    pub(super) sat: bool,
    pub(super) unk: bool,
    pub(super) formula: String,
}

pub(super) struct RefState {
    pub(super) sat: bool,
    pub(super) unk: bool,
    pub(super) w: Option<JsonValue>,
    pub(super) formula: String,
}

pub(super) fn check_ref(
    rf: &Refinement,
    rhs: &Expr,
    iv: Option<Interval>,
    env: &AbstractEnv,
    refs: &BTreeMap<String, Refinement>,
    target_ent: &str,
    ref_state: &mut BTreeMap<(String, String), RefState>,
) {
    let st = ref_state
        .entry((target_ent.to_string(), rf.name.clone()))
        .or_insert_with(|| RefState {
            sat: false,
            unk: false,
            w: None,
            formula: rf.predicate.to_source(),
        });
    let mut tmp = env.clone();
    tmp.var_types.insert("__self".to_string(), rf.base_type.clone());
    if let Some(v) = iv.filter(|v| !v.is_empty()) {
        tmp.intervals.insert("__self".to_string(), v);
    } else if let Some((lo, hi)) = type_bounds(&resolve_base(&rf.name, refs)) {
        tmp.intervals.insert("__self".to_string(), Interval { lo, hi });
    }
    if let Some(rk) = var_key(rhs, "", "") {
        tmp.union_path("__self", &rk);
        if let Some(m) = env.enum_masks.get(&rk).cloned() {
            tmp.enum_masks.insert("__self".to_string(), m);
        }
    }
    let (ok, w) = check_predicate(&rf.predicate, &tmp, "", refs, "__self");
    match ok {
        Some(false) => st.sat = true,
        Some(true) if st.w.is_none() => st.w = w,
        None => st.unk = true,
        _ => {}
    }
}

pub(super) fn eval_policies_on<'a>(
    pols: &[&'a Policy],
    env: &AbstractEnv,
    actor: Option<&str>,
    binding: &str,
    pol_state: &mut BTreeMap<(String, String), PolState>,
) {
    for pol in pols {
        let st = pol_state
            .entry((pol.entity.clone(), pol.name.clone()))
            .or_insert_with(|| PolState {
                sat: false,
                unk: false,
                formula: pol.expr.to_source(),
            });
        let Some(act) = actor else {
            st.sat = true;
            continue;
        };
        match eval_pol(&pol.expr, env, act, binding) {
            Some(false) => st.sat = true,
            None => st.unk = true,
            Some(true) => {}
        }
    }
}
