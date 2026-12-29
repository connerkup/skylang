//! Native Rust (Wasm-safe, zero-dep) surface verifier for read-only `query`
//! declarations and pure/guarded `screen` declarations.
//!
//! Discharges `LXE303` only for declarations whose safety obligations are
//! established constructively here; anything richer (joins, `ensures`, `send`,
//! `mirrors`, non-linear invariants, or unguarded invariant mutations) fails
//! closed so Python/Z3 still verifies it.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{
    Expr, Program, QueryDecl, ScreenDecl, ScreenStmt, Stmt, System,
};
use crate::constructive::NativeCheckReport;

fn parse_page_return_type(ret: &str) -> Option<(String, i128)> {
    let inner = ret.trim().strip_prefix("Page<")?.strip_suffix('>')?;
    let (ent, n_raw) = inner.split_once(',')?;
    let ent_name = ent.trim();
    let max_n: i128 = n_raw.trim().parse().ok()?;
    if ent_name.is_empty() {
        return None;
    }
    Some((ent_name.to_string(), max_n))
}

fn collect_conjuncts<'a>(expr: &'a Expr, out: &mut Vec<&'a Expr>) {
    match expr {
        Expr::Binary(l, op, r) if op == "&&" => {
            collect_conjuncts(l, out);
            collect_conjuncts(r, out);
        }
        other => out.push(other),
    }
}

fn subst_expr(expr: &Expr, row_var: &str, actor_var: Option<&str>) -> Expr {
    match expr {
        Expr::Name(n) => {
            if n == "row" {
                Expr::Name(row_var.to_string())
            } else if n == "actor" {
                if let Some(av) = actor_var {
                    Expr::Name(av.to_string())
                } else {
                    expr.clone()
                }
            } else {
                expr.clone()
            }
        }
        Expr::Field(obj, field) => Expr::Field(
            Box::new(subst_expr(obj, row_var, actor_var)),
            field.clone(),
        ),
        Expr::Unary(op, inner) => {
            Expr::Unary(op.clone(), Box::new(subst_expr(inner, row_var, actor_var)))
        }
        Expr::Binary(l, op, r) => Expr::Binary(
            Box::new(subst_expr(l, row_var, actor_var)),
            op.clone(),
            Box::new(subst_expr(r, row_var, actor_var)),
        ),
        _ => expr.clone(),
    }
}

fn expr_equiv(a: &Expr, b: &Expr) -> bool {
    match (a, b) {
        (Expr::BoolLit(x), Expr::BoolLit(y)) => x == y,
        (Expr::IntLit(x), Expr::IntLit(y)) => x == y,
        (Expr::StrLit(x), Expr::StrLit(y)) => x == y,
        (Expr::NullLit, Expr::NullLit) => true,
        (Expr::Name(x), Expr::Name(y)) => x == y,
        (Expr::Field(o1, f1), Expr::Field(o2, f2)) => f1 == f2 && expr_equiv(o1, o2),
        (Expr::Unary(op1, x1), Expr::Unary(op2, x2)) => op1 == op2 && expr_equiv(x1, x2),
        (Expr::Binary(l1, op1, r1), Expr::Binary(l2, op2, r2)) => {
            if op1 != op2 {
                return false;
            }
            if expr_equiv(l1, l2) && expr_equiv(r1, r2) {
                return true;
            }
            matches!(op1.as_str(), "==" | "!=") && expr_equiv(l1, r2) && expr_equiv(r1, l2)
        }
        _ => false,
    }
}

fn check_read_policies(
    sys: &System,
    entity: &str,
    row_var: &str,
    actor_var: Option<&str>,
    predicate: &Expr,
) -> bool {
    let mut pred_conjuncts = Vec::new();
    collect_conjuncts(predicate, &mut pred_conjuncts);
    for pol in &sys.policies {
        if pol.entity != entity || !matches!(pol.action.as_deref(), None | Some("read")) {
            continue;
        }
        if actor_var.is_none() {
            return false;
        }
        let expected = subst_expr(&pol.expr, row_var, actor_var);
        let mut expected_conjuncts = Vec::new();
        collect_conjuncts(&expected, &mut expected_conjuncts);
        for req in expected_conjuncts {
            if !pred_conjuncts.iter().any(|c| expr_equiv(req, c)) {
                return false;
            }
        }
    }
    true
}

pub fn verify_query_native(sys: &System, q: &QueryDecl) -> bool {
    if !q.ensures.is_empty() || !q.guards.is_empty() {
        return false;
    }
    let entities: BTreeSet<&str> = sys.entities.iter().map(|e| e.name.as_str()).collect();
    let rel_stores: BTreeSet<&str> = sys
        .stores
        .iter()
        .filter(|s| s.kind == "Relational")
        .map(|s| s.name.as_str())
        .collect();
    let principals: BTreeSet<&str> = sys.principals.iter().map(|p| p.name.as_str()).collect();

    let page_max = if q.return_type.trim().starts_with("Page<") {
        let Some((ent_name, max_n)) = parse_page_return_type(&q.return_type) else {
            return false;
        };
        if !entities.contains(ent_name.as_str()) || !(1..=100).contains(&max_n) {
            return false;
        }
        Some(max_n)
    } else {
        None
    };

    let actor_var = q
        .params
        .iter()
        .find(|p| principals.contains(p.type_name.as_str()))
        .map(|p| p.name.as_str());

    let mut has_return = false;
    for stmt in &q.body {
        match stmt {
            Stmt::Where {
                store,
                entity,
                row_var,
                predicate,
                limit,
                includes,
                ..
            } => {
                if !rel_stores.contains(store.as_str()) || !entities.contains(entity.as_str()) {
                    return false;
                }
                if !includes.is_empty() {
                    return false;
                }
                if let (Some(lim), Some(max_n)) = (limit, page_max) {
                    if *lim < 1 || *lim > max_n {
                        return false;
                    }
                }
                if !check_read_policies(sys, entity, row_var, actor_var, predicate) {
                    return false;
                }
            }
            Stmt::Aggregate {
                store,
                entity,
                row_var,
                predicate,
                ..
            } => {
                if !rel_stores.contains(store.as_str()) || !entities.contains(entity.as_str()) {
                    return false;
                }
                if !check_read_policies(sys, entity, row_var, actor_var, predicate) {
                    return false;
                }
            }
            Stmt::Return { .. } => has_return = true,
            Stmt::Ensure { .. } | Stmt::Let { .. } => {}
            _ => return false,
        }
    }
    has_return
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct IntBound<'a> {
    var: &'a str,
    op: &'a str,
    val: i128,
}

fn as_int_lit(expr: &Expr) -> Option<i128> {
    match expr {
        Expr::IntLit(k) => Some(*k),
        Expr::Unary(op, inner) if op == "-" => match inner.as_ref() {
            Expr::IntLit(k) => k.checked_neg(),
            _ => None,
        },
        _ => None,
    }
}

fn flip_op(op: &str) -> Option<&'static str> {
    match op {
        ">=" => Some("<="),
        "<=" => Some(">="),
        ">" => Some("<"),
        "<" => Some(">"),
        "==" => Some("=="),
        "!=" => Some("!="),
        _ => None,
    }
}

fn parse_single_int_bound(expr: &Expr) -> Option<IntBound<'_>> {
    let Expr::Binary(l, op, r) = expr else {
        return None;
    };
    if !matches!(op.as_str(), ">=" | "<=" | ">" | "<" | "==") {
        return None;
    }
    if let (Expr::Name(v), Some(k)) = (l.as_ref(), as_int_lit(r)) {
        return Some(IntBound {
            var: v.as_str(),
            op: op.as_str(),
            val: k,
        });
    }
    if let (Some(k), Expr::Name(v)) = (as_int_lit(l), r.as_ref()) {
        return Some(IntBound {
            var: v.as_str(),
            op: flip_op(op)?,
            val: k,
        });
    }
    None
}

fn parse_int_bounds<'a>(expr: &'a Expr, out: &mut Vec<IntBound<'a>>) -> bool {
    let mut parts = Vec::new();
    collect_conjuncts(expr, &mut parts);
    for p in parts {
        let Some(b) = parse_single_int_bound(p) else {
            return false;
        };
        out.push(b);
    }
    true
}

fn int_satisfies(val: i128, op: &str, bound: i128) -> bool {
    match op {
        ">=" => val >= bound,
        "<=" => val <= bound,
        ">" => val > bound,
        "<" => val < bound,
        "==" => val == bound,
        _ => false,
    }
}

fn bound_implies(held: IntBound<'_>, required: IntBound<'_>) -> bool {
    match (held.op, required.op) {
        (h, r) if h == r && h == "==" => held.val == required.val,
        ("==", ">=") => held.val >= required.val,
        ("==", "<=") => held.val <= required.val,
        ("==", ">") => held.val > required.val,
        ("==", "<") => held.val < required.val,
        (">=", ">=") => held.val >= required.val,
        (">", ">=") => held.val >= required.val,
        (">", ">") => held.val >= required.val,
        (">=", ">") => held.val > required.val,
        ("<=", "<=") => held.val <= required.val,
        ("<", "<=") => held.val <= required.val,
        ("<", "<") => held.val <= required.val,
        ("<=", "<") => held.val < required.val,
        _ => false,
    }
}

fn has_send_stmt(stmts: &[ScreenStmt]) -> bool {
    for stmt in stmts {
        match stmt {
            ScreenStmt::Send { .. } => return true,
            ScreenStmt::If {
                then_body,
                else_body,
                ..
            } => {
                if has_send_stmt(then_body) || has_send_stmt(else_body) {
                    return true;
                }
            }
            _ => {}
        }
    }
    false
}

fn check_screen_assigns(
    stmts: &[ScreenStmt],
    guarded_vars: &BTreeSet<&str>,
    bounds_by_var: &BTreeMap<&str, Vec<IntBound<'_>>>,
    ensures: &[IntBound<'_>],
) -> bool {
    for stmt in stmts {
        match stmt {
            ScreenStmt::Assign {
                target, op, value, ..
            } => {
                if !guarded_vars.contains(target.as_str()) {
                    continue;
                }
                if op != "=" {
                    return false;
                }
                let reqs = &bounds_by_var[target.as_str()];
                if let Some(k) = as_int_lit(value) {
                    if !reqs.iter().all(|b| int_satisfies(k, b.op, b.val)) {
                        return false;
                    }
                } else if let Expr::Name(param) = value {
                    for req in reqs {
                        let satisfied = ensures
                            .iter()
                            .any(|held| held.var == param.as_str() && bound_implies(*held, *req));
                        if !satisfied {
                            return false;
                        }
                    }
                } else {
                    return false;
                }
            }
            ScreenStmt::If {
                then_body,
                else_body,
                ..
            } => {
                if !check_screen_assigns(then_body, guarded_vars, bounds_by_var, ensures)
                    || !check_screen_assigns(else_body, guarded_vars, bounds_by_var, ensures)
                {
                    return false;
                }
            }
            ScreenStmt::Send { .. } => return false,
            ScreenStmt::Ensure { .. } => {}
        }
    }
    true
}

pub fn verify_screen_native(sys: &System, sc: &ScreenDecl) -> bool {
    if !sc.when_blocks.is_empty() {
        return false;
    }
    if sc.state.iter().any(|v| v.mirrors.is_some()) {
        return false;
    }
    if sc.handlers.iter().any(|h| has_send_stmt(&h.body)) {
        return false;
    }
    if crate::emit::screens::emit_screen_files(sys).is_err() {
        return false;
    }
    if sc.invariants.is_empty() {
        return true;
    }

    let mut bounds: Vec<IntBound<'_>> = Vec::new();
    for inv in &sc.invariants {
        if !parse_int_bounds(&inv.expr, &mut bounds) {
            return false;
        }
    }
    let state_by_name: BTreeMap<&str, &crate::ast::ScreenValue> =
        sc.state.iter().map(|v| (v.name.as_str(), v)).collect();
    let mut bounds_by_var: BTreeMap<&str, Vec<IntBound<'_>>> = BTreeMap::new();
    for b in bounds {
        if !state_by_name.contains_key(b.var) {
            return false;
        }
        bounds_by_var.entry(b.var).or_default().push(b);
    }
    for (var, reqs) in &bounds_by_var {
        let Some(init_val) = as_int_lit(&state_by_name[var].expression) else {
            return false;
        };
        if !reqs.iter().all(|b| int_satisfies(init_val, b.op, b.val)) {
            return false;
        }
    }

    let guarded_vars: BTreeSet<&str> = bounds_by_var.keys().copied().collect();
    for handler in &sc.handlers {
        // Collect top-level unconditional `ensure` bounds declared before assignments.
        let mut handler_ensures: Vec<IntBound<'_>> = Vec::new();
        for stmt in &handler.body {
            if let ScreenStmt::Ensure { condition, .. } = stmt {
                let mut tmp = Vec::new();
                if parse_int_bounds(condition, &mut tmp) {
                    handler_ensures.extend(tmp);
                }
            }
        }
        if !check_screen_assigns(&handler.body, &guarded_vars, &bounds_by_var, &handler_ensures) {
            return false;
        }
    }
    true
}

/// Discharge native-verifiable `query` and `screen` `LXE303` diagnostics on `rep`.
pub fn discharge_queries_and_screens(prog: &Program, rep: &mut NativeCheckReport) {
    let mut discharged_queries: BTreeSet<String> = BTreeSet::new();
    let mut discharged_screens: BTreeSet<String> = BTreeSet::new();

    for sys in &prog.systems {
        for q in &sys.queries {
            if verify_query_native(sys, q) {
                discharged_queries.insert(q.name.clone());
            }
        }
        for sc in &sys.screens {
            if verify_screen_native(sys, sc) {
                discharged_screens.insert(sc.name.clone());
            }
        }
    }

    if discharged_queries.is_empty() && discharged_screens.is_empty() {
        return;
    }

    rep.diagnostics.retain(|d| {
        if d.code != "LXE303" {
            return true;
        }
        for qn in &discharged_queries {
            if d.message == format!("query `{qn}` is verified only by the Python compiler; check it with the Python compiler (`skylang check`)") {
                return false;
            }
        }
        for sn in &discharged_screens {
            if d.message == format!("screen `{sn}` is verified only by the Python compiler; check it with the Python compiler (`skylang check`)") {
                return false;
            }
        }
        true
    });

    if rep.diagnostics.is_empty() && rep.obligations.iter().all(|o| o.status == "unsat") {
        rep.halted = false;
        rep.passed = true;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::constructive::verify_program_constructive;
    use crate::parser::parse_source;

    #[test]
    fn discharges_safe_query_and_blocks_missing_read_policy() {
        let ok_src = r#"
system QueryOk {
  principal User { id: UUID }
  entity Note { id: UUID ownerId: UUID }
  store Notes: Relational<Note>
  policy note_read on read Note: row.ownerId == actor.id
  query ListNotes(actor: User) -> Page<Note, 25> {
    rows = Notes.where(Note, n => n.ownerId == actor.id)
    return rows
  }
}
"#;
        let prog = parse_source(ok_src).expect("parse");
        let mut rep = verify_program_constructive(&prog);
        discharge_queries_and_screens(&prog, &mut rep);
        assert!(rep.passed && !rep.halted, "diags={:?}", rep.diagnostics);

        let bad_src = r#"
system QueryBad {
  principal User { id: UUID }
  entity Note { id: UUID ownerId: UUID }
  store Notes: Relational<Note>
  policy note_read on read Note: row.ownerId == actor.id
  query ListAllNotes(actor: User) -> Page<Note, 25> {
    rows = Notes.where(Note, n => n.id == n.id)
    return rows
  }
}
"#;
        let prog_bad = parse_source(bad_src).expect("parse");
        let mut rep_bad = verify_program_constructive(&prog_bad);
        discharge_queries_and_screens(&prog_bad, &mut rep_bad);
        assert!(rep_bad.halted && !rep_bad.passed);
        assert!(rep_bad.diagnostics.iter().any(|d| d.code == "LXE303" && d.message.contains("ListAllNotes")));
    }

    #[test]
    fn discharges_guarded_scoped_screen_and_blocks_unguarded_or_send() {
        let ok_src = r#"
system ScreenOk {
  stitch Events {
    Bind(ws: String)
    GoToStep(nextStep: Int)
  }
  screen Wizard via Events {
    state workspaceId: String = ""
    scope workspaceId
    scoped state step: Int = 1
    invariant step_bounds: step >= 1 && step <= 5
    on Bind(ws) {
      workspaceId = ws
    }
    on GoToStep(nextStep) {
      ensure nextStep >= 1 && nextStep <= 5 else reject("INVALID_STEP")
      step = nextStep
    }
  }
}
"#;
        let prog = parse_source(ok_src).expect("parse");
        let mut rep = verify_program_constructive(&prog);
        discharge_queries_and_screens(&prog, &mut rep);
        assert!(rep.passed && !rep.halted, "diags={:?}", rep.diagnostics);

        let bad_src = ok_src.replace("ensure nextStep >= 1 && nextStep <= 5 else reject(\"INVALID_STEP\")", "");
        let prog_bad = parse_source(&bad_src).expect("parse");
        let mut rep_bad = verify_program_constructive(&prog_bad);
        discharge_queries_and_screens(&prog_bad, &mut rep_bad);
        assert!(rep_bad.halted && !rep_bad.passed);
        assert!(rep_bad.diagnostics.iter().any(|d| d.code == "LXE303" && d.message.contains("Wizard")));

        let send_src = r#"
system ScreenSend {
  entity Item { id: UUID }
  store Items: Relational<Item>
  contract Ping(id: UUID) {
    guarantee: Atomic
    onExecute {
      it = Items.get(Item, id) else reject("NF")
      Items.save(it)
    }
  }
  stitch Events {
    Trigger(id: UUID)
  }
  screen Console via Events {
    state busy: Bool = false
    on Trigger(id) {
      busy = true
      send Ping(id: id)
    }
    on accept Ping(res) {
      busy = false
    }
    on reject Ping(code) {
      busy = false
    }
  }
}
"#;
        let prog_send = parse_source(send_src).expect("parse");
        let mut rep_send = verify_program_constructive(&prog_send);
        discharge_queries_and_screens(&prog_send, &mut rep_send);
        assert!(rep_send.halted && !rep_send.passed);
        assert!(rep_send.diagnostics.iter().any(|d| d.code == "LXE303" && d.message.contains("Console")));
    }
}
