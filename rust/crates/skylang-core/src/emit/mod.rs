//! Zero-dependency native Rust production emitters for Loom (`R2`).
//!
//! Pure string/JSON emission over the Rust `ast` types with zero filesystem
//! dependencies so every emitter works identically on native targets and
//! `wasm32-unknown-unknown`.

pub mod build;
pub mod go_pgx;
pub mod migrate;
pub mod openapi;
pub mod rust_axum;
pub mod screens;
pub mod sql;
pub mod typescript;

use std::collections::BTreeMap;

use crate::ast::{Def, Expr, MatchArm, Pattern, Program, Stmt, System};

/// Split `"Enum(A, B)"` into `("Enum", vec!["A", "B"])` or `"Currency(USD)"` into
/// `("Currency", vec!["USD"])`. Generic `<...>` types return `(type_name, vec![])`.
pub fn split_type_head_and_args(type_name: &str) -> (&str, Vec<&str>) {
    let trimmed = type_name.trim();
    if trimmed.contains('<') {
        return (trimmed, Vec::new());
    }
    if let Some(open) = trimmed.find('(') {
        if let Some(rest) = trimmed[open + 1..].strip_suffix(')') {
            let head = trimmed[..open].trim();
            let args = rest
                .split(',')
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .collect();
            return (head, args);
        }
    }
    (trimmed, Vec::new())
}

pub fn unwrap_optional(type_name: &str) -> Option<&str> {
    let t = type_name.trim();
    t.strip_prefix("Optional<")?.strip_suffix('>').map(str::trim)
}

pub fn unwrap_ref(type_name: &str) -> Option<&str> {
    let t = type_name.trim();
    t.strip_prefix("Ref<")
        .or_else(|| t.strip_prefix("ref<"))?
        .strip_suffix('>')
        .map(str::trim)
}

pub fn unwrap_list(type_name: &str) -> Option<(&str, i64)> {
    let t = type_name.trim();
    let inner = t.strip_prefix("List<")?.strip_suffix('>')?;
    let (elem, bound_s) = inner.rsplit_once(',')?;
    let bound = bound_s.trim().parse::<i64>().ok()?;
    Some((elem.trim(), bound))
}

pub fn unwrap_page(type_name: &str) -> Option<(&str, i64)> {
    let t = type_name.trim();
    let inner = t.strip_prefix("Page<")?.strip_suffix('>')?;
    let (entity, bound_s) = inner.rsplit_once(',')?;
    let bound = bound_s.trim().parse::<i64>().ok()?;
    Some((entity.trim(), bound))
}

pub fn unwrap_map(type_name: &str) -> Option<(&str, &str, i64)> {
    let t = type_name.trim();
    let inner = t.strip_prefix("Map<")?.strip_suffix('>')?;
    let (rest, bound_s) = inner.rsplit_once(',')?;
    let (k, v) = rest.rsplit_once(',')?;
    let bound = bound_s.trim().parse::<i64>().ok()?;
    Some((k.trim(), v.trim(), bound))
}

/// Convert camelCase / PascalCase identifier to snake_case matching `sql.py::_col`.
pub fn snake_col(name: &str) -> String {
    let mut out = String::with_capacity(name.len() + 4);
    for (i, ch) in name.chars().enumerate() {
        if ch.is_uppercase() && i > 0 {
            out.push('_');
            for lc in ch.to_lowercase() {
                out.push(lc);
            }
        } else {
            for lc in ch.to_lowercase() {
                out.push(lc);
            }
        }
    }
    out
}

pub fn table_name(entity_name: &str) -> String {
    format!("{}s", entity_name.to_lowercase())
}

fn collect_pattern_vars(pat: &Pattern, out: &mut Vec<String>) {
    match pat {
        Pattern::Var(v) => out.push(v.clone()),
        Pattern::Constructor { args, .. } => {
            for a in args {
                collect_pattern_vars(a, out);
            }
        }
        Pattern::Wildcard | Pattern::IntLit(_) | Pattern::DecimalLit(_) | Pattern::StrLit(_) => {}
    }
}

fn subst_expr(expr: &Expr, env: &BTreeMap<String, Expr>) -> Expr {
    match expr {
        Expr::Name(n) => env.get(n).cloned().unwrap_or_else(|| expr.clone()),
        Expr::IntLit(_)
        | Expr::DecimalLit(_)
        | Expr::StrLit(_)
        | Expr::BoolLit(_)
        | Expr::NullLit
        | Expr::Patch { .. } => expr.clone(),
        Expr::Unary(op, inner) => Expr::Unary(op.clone(), Box::new(subst_expr(inner, env))),
        Expr::Field(target, f) => Expr::Field(Box::new(subst_expr(target, env)), f.clone()),
        Expr::Binary(l, op, r) => Expr::Binary(
            Box::new(subst_expr(l, env)),
            op.clone(),
            Box::new(subst_expr(r, env)),
        ),
        Expr::Call(func, args) => Expr::Call(
            func.clone(),
            args.iter().map(|a| subst_expr(a, env)).collect(),
        ),
        Expr::Index(arr, idx) => Expr::Index(
            Box::new(subst_expr(arr, env)),
            Box::new(subst_expr(idx, env)),
        ),
        Expr::Quantifier {
            kind,
            collection,
            var,
            body,
        } => {
            let mut inner = env.clone();
            inner.remove(var);
            Expr::Quantifier {
                kind: kind.clone(),
                collection: Box::new(subst_expr(collection, env)),
                var: var.clone(),
                body: Box::new(subst_expr(body, &inner)),
            }
        }
        Expr::Comprehension {
            kind,
            expr: body_expr,
            var,
            collection,
            filter,
        } => {
            let mut inner = env.clone();
            inner.remove(var);
            Expr::Comprehension {
                kind: kind.clone(),
                expr: Box::new(subst_expr(body_expr, &inner)),
                var: var.clone(),
                collection: Box::new(subst_expr(collection, env)),
                filter: filter.as_ref().map(|f| Box::new(subst_expr(f, &inner))),
            }
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => Expr::IfExpr {
            condition: Box::new(subst_expr(condition, env)),
            then_expr: Box::new(subst_expr(then_expr, env)),
            else_expr: Box::new(subst_expr(else_expr, env)),
        },
        Expr::Match { expr: subject, arms } => Expr::Match {
            expr: Box::new(subst_expr(subject, env)),
            arms: arms
                .iter()
                .map(|arm| {
                    let mut vars = Vec::new();
                    collect_pattern_vars(&arm.pattern, &mut vars);
                    let mut inner = env.clone();
                    for v in vars {
                        inner.remove(&v);
                    }
                    MatchArm {
                        pattern: arm.pattern.clone(),
                        guard: arm.guard.as_ref().map(|g| subst_expr(g, &inner)),
                        body: subst_expr(&arm.body, &inner),
                        span: arm.span,
                    }
                })
                .collect(),
        },
    }
}

fn rewrite_expr_defs(expr: &Expr, defs: &BTreeMap<String, Def>, depth: usize) -> Expr {
    if depth > 32 {
        return expr.clone();
    }
    match expr {
        Expr::Unary(op, inner) => {
            Expr::Unary(op.clone(), Box::new(rewrite_expr_defs(inner, defs, depth)))
        }
        Expr::Field(target, f) => {
            Expr::Field(Box::new(rewrite_expr_defs(target, defs, depth)), f.clone())
        }
        Expr::Binary(l, op, r) => Expr::Binary(
            Box::new(rewrite_expr_defs(l, defs, depth)),
            op.clone(),
            Box::new(rewrite_expr_defs(r, defs, depth)),
        ),
        Expr::Index(arr, idx) => Expr::Index(
            Box::new(rewrite_expr_defs(arr, defs, depth)),
            Box::new(rewrite_expr_defs(idx, defs, depth)),
        ),
        Expr::Quantifier {
            kind,
            collection,
            var,
            body,
        } => Expr::Quantifier {
            kind: kind.clone(),
            collection: Box::new(rewrite_expr_defs(collection, defs, depth)),
            var: var.clone(),
            body: Box::new(rewrite_expr_defs(body, defs, depth)),
        },
        Expr::Comprehension {
            kind,
            expr: body_expr,
            var,
            collection,
            filter,
        } => Expr::Comprehension {
            kind: kind.clone(),
            expr: Box::new(rewrite_expr_defs(body_expr, defs, depth)),
            var: var.clone(),
            collection: Box::new(rewrite_expr_defs(collection, defs, depth)),
            filter: filter
                .as_ref()
                .map(|f| Box::new(rewrite_expr_defs(f, defs, depth))),
        },
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => Expr::IfExpr {
            condition: Box::new(rewrite_expr_defs(condition, defs, depth)),
            then_expr: Box::new(rewrite_expr_defs(then_expr, defs, depth)),
            else_expr: Box::new(rewrite_expr_defs(else_expr, defs, depth)),
        },
        Expr::Match { expr: subject, arms } => Expr::Match {
            expr: Box::new(rewrite_expr_defs(subject, defs, depth)),
            arms: arms
                .iter()
                .map(|arm| MatchArm {
                    pattern: arm.pattern.clone(),
                    guard: arm.guard.as_ref().map(|g| rewrite_expr_defs(g, defs, depth)),
                    body: rewrite_expr_defs(&arm.body, defs, depth),
                    span: arm.span,
                })
                .collect(),
        },
        Expr::Call(func, args) => {
            let new_args: Vec<Expr> = args
                .iter()
                .map(|a| rewrite_expr_defs(a, defs, depth))
                .collect();
            if let Some(df) = defs.get(func) {
                if let Some(body) = &df.body {
                    if new_args.len() == df.params.len() {
                        let env: BTreeMap<String, Expr> = df
                            .params
                            .iter()
                            .zip(new_args.into_iter())
                            .map(|(p, a)| (p.name.clone(), a))
                            .collect();
                        return rewrite_expr_defs(&subst_expr(body, &env), defs, depth + 1);
                    }
                }
            }
            Expr::Call(func.clone(), new_args)
        }
        other => other.clone(),
    }
}

fn rewrite_stmts_defs(stmts: &mut [Stmt], defs: &BTreeMap<String, Def>) {
    for stmt in stmts.iter_mut() {
        match stmt {
            Stmt::Ensure {
                condition, source, ..
            } => {
                *condition = rewrite_expr_defs(condition, defs, 0);
                *source = condition.to_source();
            }
            Stmt::Let { value, source, .. } => {
                *value = rewrite_expr_defs(value, defs, 0);
                *source = value.to_source();
            }
            Stmt::Assign { value, source, .. } => {
                *value = rewrite_expr_defs(value, defs, 0);
                *source = value.to_source();
            }
            Stmt::Return { value, .. } => {
                *value = rewrite_expr_defs(value, defs, 0);
            }
            Stmt::Lookup { key, .. } => {
                *key = rewrite_expr_defs(key, defs, 0);
            }
            Stmt::Construct { fields, .. } => {
                for (_, v, src) in fields.iter_mut() {
                    *v = rewrite_expr_defs(v, defs, 0);
                    *src = v.to_source();
                }
            }
            Stmt::If {
                condition,
                source,
                then_body,
                else_body,
                ..
            } => {
                *condition = rewrite_expr_defs(condition, defs, 0);
                *source = condition.to_source();
                rewrite_stmts_defs(then_body, defs);
                rewrite_stmts_defs(else_body, defs);
            }
            Stmt::For { iterable, body, .. } => {
                *iterable = rewrite_expr_defs(iterable, defs, 0);
                rewrite_stmts_defs(body, defs);
            }
            Stmt::While {
                condition,
                invariants,
                decreases,
                body,
                ..
            } => {
                *condition = rewrite_expr_defs(condition, defs, 0);
                for iv in invariants.iter_mut() {
                    *iv = rewrite_expr_defs(iv, defs, 0);
                }
                for dec in decreases.iter_mut() {
                    *dec = rewrite_expr_defs(dec, defs, 0);
                }
                rewrite_stmts_defs(body, defs);
            }
            Stmt::Where { predicate, .. } | Stmt::Aggregate { predicate, .. } => {
                *predicate = rewrite_expr_defs(predicate, defs, 0);
            }
            Stmt::Emit { .. }
            | Stmt::Save { .. }
            | Stmt::Delete { .. }
            | Stmt::Outcome { .. }
            | Stmt::Patch { .. }
            | Stmt::Other { .. } => {}
        }
    }
}

/// Expand pure `def` helper calls across a system in place (mirrors `transition.py::inline_defs_in_program`).
pub fn inline_defs_in_system(sys: &mut System) {
    if sys.defs.is_empty() {
        return;
    }
    let defs: BTreeMap<String, Def> = sys
        .defs
        .iter()
        .map(|d| (d.name.clone(), d.clone()))
        .collect();
    for ent in &mut sys.entities {
        for inv in &mut ent.invariants {
            inv.expr = rewrite_expr_defs(&inv.expr, &defs, 0);
            inv.source = inv.expr.to_source();
        }
        for uq in &mut ent.uniques {
            if let Some(ref w) = uq.where_expr {
                uq.where_expr = Some(rewrite_expr_defs(w, &defs, 0));
            }
        }
    }
    for rf in &mut sys.refinements {
        rf.predicate = rewrite_expr_defs(&rf.predicate, &defs, 0);
    }
    for ac in &mut sys.abstract_contracts {
        for req in &mut ac.requires {
            *req = rewrite_expr_defs(req, &defs, 0);
        }
        for ens in &mut ac.ensures {
            *ens = rewrite_expr_defs(ens, &defs, 0);
        }
    }
    for pol in &mut sys.policies {
        pol.expr = rewrite_expr_defs(&pol.expr, &defs, 0);
    }
    for rel in &mut sys.relations {
        rel.expr = rewrite_expr_defs(&rel.expr, &defs, 0);
    }
    for c in &mut sys.contracts {
        rewrite_stmts_defs(&mut c.body, &defs);
        for ens in &mut c.ensures {
            *ens = rewrite_expr_defs(ens, &defs, 0);
        }
    }
    for q in &mut sys.queries {
        rewrite_stmts_defs(&mut q.body, &defs);
        for ens in &mut q.ensures {
            *ens = rewrite_expr_defs(ens, &defs, 0);
        }
    }
}

pub fn inline_defs_in_program(program: &mut Program) {
    for sys in &mut program.systems {
        inline_defs_in_system(sys);
    }
}
