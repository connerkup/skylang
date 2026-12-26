//! Centralized, idempotent desugaring for Loom ergonomics features.
//!
//! Port of `src/skylang/loom/semantics/ergonomics.py` (typed `error` declarations,
//! hygienic composable `guard` preconditions via `uses`, duplicate `retry_policy`
//! checks, and `default principal` implicit `caller` injection). Runs before
//! `contract_ir`, `verify_program_constructive`, and browser Live Run so downstream
//! phases see only canonical Loom AST nodes with zero Contract IR schema changes.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{ErrorDecl, Expr, GuardCall, GuardDecl, Param, Program, Span, Stmt, System};

#[derive(Debug, Clone)]
pub struct ErgonomicsError {
    pub code: String,
    pub message: String,
    pub span: Span,
}

impl ErgonomicsError {
    fn new(code: &str, message: impl Into<String>, span: Span) -> Self {
        Self {
            code: code.to_string(),
            message: message.into(),
            span,
        }
    }
}

fn stmts_have_ident_reject(stmts: &[Stmt]) -> bool {
    stmts.iter().any(|s| match s {
        Stmt::Lookup { reject_is_ident, .. } | Stmt::Ensure { reject_is_ident, .. } => {
            *reject_is_ident
        }
        Stmt::If {
            then_body,
            else_body,
            ..
        } => stmts_have_ident_reject(then_body) || stmts_have_ident_reject(else_body),
        Stmt::For { body, .. } | Stmt::While { body, .. } => stmts_have_ident_reject(body),
        _ => false,
    })
}

/// True when `program` has not yet been desugared and carries ergonomics declarations
/// or unresolved identifier reject codes.
pub fn needs_ergonomics_desugar(program: &Program) -> bool {
    if program.ergonomics_desugared {
        return false;
    }
    program.systems.iter().any(|s| {
        !s.errors.is_empty()
            || !s.guards.is_empty()
            || !s.retry_policies.is_empty()
            || s.caller_principal.is_some()
            || s.contracts
                .iter()
                .any(|c| !c.guards.is_empty() || stmts_have_ident_reject(&c.body))
    })
}

fn error_map(system: &System) -> Result<BTreeMap<String, ErrorDecl>, ErgonomicsError> {
    let mut errors: BTreeMap<String, ErrorDecl> = BTreeMap::new();
    for err in &system.errors {
        if errors.contains_key(&err.name) {
            return Err(ErgonomicsError::new(
                "LXR001",
                format!("duplicate error declaration '{}'", err.name),
                err.span,
            ));
        }
        errors.insert(err.name.clone(), err.clone());
    }
    Ok(errors)
}

fn resolve_reject_code(
    code: &str,
    errors: &BTreeMap<String, ErrorDecl>,
    span: Span,
) -> Result<String, ErgonomicsError> {
    match errors.get(code) {
        Some(err) => Ok(err.code.clone()),
        None => Err(ErgonomicsError::new(
            "LXR002",
            format!("undeclared error '{code}'"),
            span,
        )),
    }
}

fn resolve_errors_in_stmts(
    stmts: &mut [Stmt],
    errors: &BTreeMap<String, ErrorDecl>,
) -> Result<(), ErgonomicsError> {
    for stmt in stmts.iter_mut() {
        match stmt {
            Stmt::Lookup {
                reject,
                reject_is_ident,
                span,
                ..
            }
            | Stmt::Ensure {
                reject,
                reject_is_ident,
                span,
                ..
            } => {
                if *reject_is_ident {
                    if let Some(name) = reject.as_deref() {
                        *reject = Some(resolve_reject_code(name, errors, *span)?);
                        *reject_is_ident = false;
                    }
                }
            }
            Stmt::If {
                then_body,
                else_body,
                ..
            } => {
                resolve_errors_in_stmts(then_body, errors)?;
                resolve_errors_in_stmts(else_body, errors)?;
            }
            Stmt::For { body, .. } | Stmt::While { body, .. } => {
                resolve_errors_in_stmts(body, errors)?;
            }
            _ => {}
        }
    }
    Ok(())
}

fn subst_expr(expr: &Expr, mapping: &BTreeMap<String, Expr>) -> Expr {
    match expr {
        Expr::Name(n) => mapping.get(n).cloned().unwrap_or_else(|| expr.clone()),
        Expr::IntLit(_) | Expr::DecimalLit(_) | Expr::StrLit(_) | Expr::BoolLit(_) | Expr::NullLit => {
            expr.clone()
        }
        Expr::Field(obj, f) => Expr::Field(Box::new(subst_expr(obj, mapping)), f.clone()),
        Expr::Unary(op, inner) => Expr::Unary(op.clone(), Box::new(subst_expr(inner, mapping))),
        Expr::Binary(l, op, r) => Expr::Binary(
            Box::new(subst_expr(l, mapping)),
            op.clone(),
            Box::new(subst_expr(r, mapping)),
        ),
        Expr::Call(name, args) => Expr::Call(
            name.clone(),
            args.iter().map(|a| subst_expr(a, mapping)).collect(),
        ),
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => Expr::IfExpr {
            condition: Box::new(subst_expr(condition, mapping)),
            then_expr: Box::new(subst_expr(then_expr, mapping)),
            else_expr: Box::new(subst_expr(else_expr, mapping)),
        },
        Expr::Index(arr, idx) => Expr::Index(
            Box::new(subst_expr(arr, mapping)),
            Box::new(subst_expr(idx, mapping)),
        ),
        Expr::Quantifier {
            kind,
            collection,
            var,
            body,
        } => {
            let mut inner = mapping.clone();
            inner.remove(var);
            Expr::Quantifier {
                kind: kind.clone(),
                collection: Box::new(subst_expr(collection, mapping)),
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
            let mut inner = mapping.clone();
            inner.remove(var);
            Expr::Comprehension {
                kind: kind.clone(),
                expr: Box::new(subst_expr(body_expr, &inner)),
                var: var.clone(),
                collection: Box::new(subst_expr(collection, mapping)),
                filter: filter.as_ref().map(|f| Box::new(subst_expr(f, &inner))),
            }
        }
    }
}

fn fresh_name(prefix: &str, counter: &mut usize, base: &str) -> String {
    *counter += 1;
    format!("{prefix}_{}_{base}", *counter)
}

fn stmt_kind_name(stmt: &Stmt) -> &'static str {
    match stmt {
        Stmt::Save { .. } => "SaveStatement",
        Stmt::Delete { .. } => "DeleteStatement",
        Stmt::Emit { .. } => "EmitStatement",
        Stmt::Assign { .. } => "AssignmentStatement",
        Stmt::Outcome { .. } => "OutcomeStatement",
        Stmt::Return { .. } => "ReturnStatement",
        Stmt::Other { .. } => "OtherStatement",
        Stmt::Lookup { .. } => "LookupStatement",
        Stmt::Where { .. } => "WhereStatement",
        Stmt::Aggregate { .. } => "AggregateStatement",
        Stmt::Let { .. } => "LetStatement",
        Stmt::Construct { .. } => "ConstructStatement",
        Stmt::Ensure { .. } => "EnsureStatement",
        Stmt::If { .. } => "IfStatement",
        Stmt::For { .. } => "ForStatement",
        Stmt::While { .. } => "WhileStatement",
    }
}

fn validate_guard_body(stmts: &[Stmt], guard_name: &str) -> Result<(), ErgonomicsError> {
    for stmt in stmts {
        match stmt {
            Stmt::Save { span, .. }
            | Stmt::Delete { span, .. }
            | Stmt::Emit { span, .. }
            | Stmt::Outcome { span }
            | Stmt::Return { span, .. } => {
                return Err(ErgonomicsError::new(
                    "LXR006",
                    format!(
                        "guard '{guard_name}' cannot contain mutating or returning statement {}",
                        stmt_kind_name(stmt)
                    ),
                    *span,
                ));
            }
            Stmt::Assign { target, span, .. } if !matches!(target, Expr::Name(_)) => {
                return Err(ErgonomicsError::new(
                    "LXR006",
                    format!(
                        "guard '{guard_name}' cannot contain mutating or returning statement AssignmentStatement"
                    ),
                    *span,
                ));
            }
            Stmt::If {
                then_body,
                else_body,
                ..
            } => {
                validate_guard_body(then_body, guard_name)?;
                validate_guard_body(else_body, guard_name)?;
            }
            Stmt::For { body, .. } | Stmt::While { body, .. } => {
                validate_guard_body(body, guard_name)?;
            }
            _ => {}
        }
    }
    Ok(())
}

fn rename_guard_stmts(
    stmts: &[Stmt],
    mapping: &BTreeMap<String, Expr>,
    counter: &mut usize,
    guard_name: &str,
) -> Result<Vec<Stmt>, ErgonomicsError> {
    let mut out = Vec::with_capacity(stmts.len());
    let mut local_map = mapping.clone();
    for stmt in stmts {
        match stmt {
            Stmt::Lookup {
                binding,
                entity,
                key,
                reject,
                reject_is_ident,
                span,
            } => {
                let new_key = subst_expr(key, &local_map);
                let fresh = fresh_name("__guard", counter, binding);
                out.push(Stmt::Lookup {
                    binding: fresh.clone(),
                    entity: entity.clone(),
                    key: new_key,
                    reject: reject.clone(),
                    reject_is_ident: *reject_is_ident,
                    span: *span,
                });
                local_map.insert(binding.clone(), Expr::Name(fresh));
            }
            Stmt::Where {
                binding,
                store,
                entity,
                row_var,
                predicate,
                limit,
                includes,
                order_by,
                span,
            } => {
                let fresh_row = fresh_name("__guard_row", counter, row_var);
                let mut row_map = local_map.clone();
                row_map.insert(row_var.clone(), Expr::Name(fresh_row.clone()));
                let new_pred = subst_expr(predicate, &row_map);
                let fresh = fresh_name("__guard", counter, binding);
                out.push(Stmt::Where {
                    binding: fresh.clone(),
                    store: store.clone(),
                    entity: entity.clone(),
                    row_var: fresh_row,
                    predicate: new_pred,
                    limit: *limit,
                    includes: includes.clone(),
                    order_by: order_by.clone(),
                    span: *span,
                });
                local_map.insert(binding.clone(), Expr::Name(fresh));
            }
            Stmt::Aggregate {
                binding,
                store,
                method,
                entity,
                row_var,
                predicate,
                span,
            } => {
                let fresh_row = fresh_name("__guard_row", counter, row_var);
                let mut row_map = local_map.clone();
                row_map.insert(row_var.clone(), Expr::Name(fresh_row.clone()));
                let new_pred = subst_expr(predicate, &row_map);
                let fresh = fresh_name("__guard", counter, binding);
                out.push(Stmt::Aggregate {
                    binding: fresh.clone(),
                    store: store.clone(),
                    method: method.clone(),
                    entity: entity.clone(),
                    row_var: fresh_row,
                    predicate: new_pred,
                    span: *span,
                });
                local_map.insert(binding.clone(), Expr::Name(fresh));
            }
            Stmt::Let {
                binding,
                type_ref,
                value,
                span,
                ..
            } => {
                let new_val = subst_expr(value, &local_map);
                let source = new_val.to_source();
                let fresh = fresh_name("__guard", counter, binding);
                out.push(Stmt::Let {
                    binding: fresh.clone(),
                    type_ref: type_ref.clone(),
                    value: new_val,
                    source,
                    span: *span,
                });
                local_map.insert(binding.clone(), Expr::Name(fresh));
            }
            Stmt::Construct {
                binding,
                entity,
                fields,
                span,
            } => {
                let new_fields = fields
                    .iter()
                    .map(|(k, v, _)| {
                        let nv = subst_expr(v, &local_map);
                        let src = nv.to_source();
                        (k.clone(), nv, src)
                    })
                    .collect();
                let fresh = fresh_name("__guard", counter, binding);
                out.push(Stmt::Construct {
                    binding: fresh.clone(),
                    entity: entity.clone(),
                    fields: new_fields,
                    span: *span,
                });
                local_map.insert(binding.clone(), Expr::Name(fresh));
            }
            Stmt::Ensure {
                condition,
                reject,
                reject_is_ident,
                span,
                ..
            } => {
                let new_cond = subst_expr(condition, &local_map);
                let source = new_cond.to_source();
                out.push(Stmt::Ensure {
                    condition: new_cond,
                    source,
                    reject: reject.clone(),
                    reject_is_ident: *reject_is_ident,
                    span: *span,
                });
            }
            Stmt::Assign {
                target,
                op,
                value,
                span,
                ..
            } => match target {
                Expr::Name(tname) => {
                    let new_val = subst_expr(value, &local_map);
                    let source = new_val.to_source();
                    let new_target = match local_map.get(tname) {
                        Some(Expr::Name(mapped)) => Expr::Name(mapped.clone()),
                        _ => Expr::Name(tname.clone()),
                    };
                    out.push(Stmt::Assign {
                        target: new_target,
                        op: op.clone(),
                        value: new_val,
                        source,
                        span: *span,
                    });
                }
                _ => {
                    return Err(ErgonomicsError::new(
                        "LXR006",
                        format!(
                            "statement AssignmentStatement is not allowed in guard '{guard_name}'"
                        ),
                        *span,
                    ));
                }
            },
            Stmt::If {
                condition,
                then_body,
                else_body,
                span,
                ..
            } => {
                let new_cond = subst_expr(condition, &local_map);
                let source = new_cond.to_source();
                out.push(Stmt::If {
                    condition: new_cond,
                    source,
                    then_body: rename_guard_stmts(then_body, &local_map, counter, guard_name)?,
                    else_body: rename_guard_stmts(else_body, &local_map, counter, guard_name)?,
                    span: *span,
                });
            }
            Stmt::For {
                var,
                iterable,
                body,
                span,
            } => {
                let new_iter = subst_expr(iterable, &local_map);
                let fresh = fresh_name("__guard", counter, var);
                let mut inner_map = local_map.clone();
                inner_map.insert(var.clone(), Expr::Name(fresh.clone()));
                out.push(Stmt::For {
                    var: fresh,
                    iterable: new_iter,
                    body: rename_guard_stmts(body, &inner_map, counter, guard_name)?,
                    span: *span,
                });
            }
            Stmt::While {
                condition,
                invariants,
                decreases,
                body,
                span,
            } => {
                out.push(Stmt::While {
                    condition: subst_expr(condition, &local_map),
                    invariants: invariants.iter().map(|i| subst_expr(i, &local_map)).collect(),
                    decreases: decreases.iter().map(|d| subst_expr(d, &local_map)).collect(),
                    body: rename_guard_stmts(body, &local_map, counter, guard_name)?,
                    span: *span,
                });
            }
            other => {
                let span = match other {
                    Stmt::Save { span, .. }
                    | Stmt::Delete { span, .. }
                    | Stmt::Emit { span, .. }
                    | Stmt::Return { span, .. }
                    | Stmt::Outcome { span }
                    | Stmt::Other { span, .. } => *span,
                    _ => Span::zero(),
                };
                return Err(ErgonomicsError::new(
                    "LXR006",
                    format!(
                        "statement {} is not allowed in guard '{guard_name}'",
                        stmt_kind_name(other)
                    ),
                    span,
                ));
            }
        }
    }
    Ok(out)
}

fn bind_guard_args(
    call: &GuardCall,
    guard: &GuardDecl,
) -> Result<BTreeMap<String, Expr>, ErgonomicsError> {
    let param_names: Vec<&str> = guard.params.iter().map(|p| p.name.as_str()).collect();
    if call.positional_args.len() > param_names.len() {
        return Err(ErgonomicsError::new(
            "LXR005",
            format!(
                "guard '{}' expects {} argument(s), got {}",
                guard.name,
                param_names.len(),
                call.positional_args.len()
            ),
            call.span,
        ));
    }
    let mut bound: BTreeMap<String, Expr> = BTreeMap::new();
    for (name, expr) in param_names.iter().zip(call.positional_args.iter()) {
        bound.insert((*name).to_string(), expr.clone());
    }
    for (name, expr) in &call.named_args {
        if !param_names.contains(&name.as_str()) {
            return Err(ErgonomicsError::new(
                "LXR005",
                format!("unknown argument '{name}' for guard '{}'", guard.name),
                call.span,
            ));
        }
        if bound.contains_key(name) {
            return Err(ErgonomicsError::new(
                "LXR005",
                format!("duplicate argument '{name}' for guard '{}'", guard.name),
                call.span,
            ));
        }
        bound.insert(name.clone(), expr.clone());
    }
    let missing: Vec<&str> = param_names
        .iter()
        .copied()
        .filter(|p| !bound.contains_key(*p))
        .collect();
    if !missing.is_empty() {
        return Err(ErgonomicsError::new(
            "LXR005",
            format!(
                "missing argument(s) {} for guard '{}'",
                missing.join(", "),
                guard.name
            ),
            call.span,
        ));
    }
    Ok(bound)
}

fn expand_guard_call(
    call: &GuardCall,
    guards: &BTreeMap<String, GuardDecl>,
    counter: &mut usize,
    stack: &mut Vec<String>,
    outer_mapping: Option<&BTreeMap<String, Expr>>,
) -> Result<Vec<Stmt>, ErgonomicsError> {
    let Some(guard) = guards.get(&call.name) else {
        return Err(ErgonomicsError::new(
            "LXR002",
            format!("undeclared guard '{}'", call.name),
            call.span,
        ));
    };
    if let Some(pos) = stack.iter().position(|n| n == &call.name) {
        let mut chain: Vec<&str> = stack[pos..].iter().map(String::as_str).collect();
        chain.push(&call.name);
        return Err(ErgonomicsError::new(
            "LXR005",
            format!("cyclic guard dependency: {}", chain.join(" -> ")),
            call.span,
        ));
    }
    let subst_call = if let Some(mapping) = outer_mapping {
        GuardCall {
            name: call.name.clone(),
            positional_args: call.positional_args.iter().map(|a| subst_expr(a, mapping)).collect(),
            named_args: call
                .named_args
                .iter()
                .map(|(k, v)| (k.clone(), subst_expr(v, mapping)))
                .collect(),
            span: call.span,
        }
    } else {
        call.clone()
    };
    let arg_map = bind_guard_args(&subst_call, guard)?;
    let mut expanded = Vec::new();
    stack.push(call.name.clone());
    for nested in &guard.guards {
        expanded.extend(expand_guard_call(nested, guards, counter, stack, Some(&arg_map))?);
    }
    stack.pop();
    expanded.extend(rename_guard_stmts(&guard.body, &arg_map, counter, &guard.name)?);
    Ok(expanded)
}

fn check_guard_cycles(guards: &BTreeMap<String, GuardDecl>) -> Result<(), ErgonomicsError> {
    let mut visiting: BTreeSet<String> = BTreeSet::new();
    let mut visited: BTreeSet<String> = BTreeSet::new();

    fn dfs(
        name: &str,
        trail: &mut Vec<String>,
        guards: &BTreeMap<String, GuardDecl>,
        visiting: &mut BTreeSet<String>,
        visited: &mut BTreeSet<String>,
    ) -> Result<(), ErgonomicsError> {
        if visiting.contains(name) {
            let pos = trail.iter().position(|t| t == name).unwrap_or(0);
            let mut chain: Vec<&str> = trail[pos..].iter().map(String::as_str).collect();
            chain.push(name);
            let span = guards.get(name).map(|g| g.span).unwrap_or_else(Span::zero);
            return Err(ErgonomicsError::new(
                "LXR005",
                format!("cyclic guard dependency: {}", chain.join(" -> ")),
                span,
            ));
        }
        if visited.contains(name) {
            return Ok(());
        }
        visiting.insert(name.to_string());
        if let Some(gd) = guards.get(name) {
            for call in &gd.guards {
                if !guards.contains_key(&call.name) {
                    return Err(ErgonomicsError::new(
                        "LXR002",
                        format!("undeclared guard '{}'", call.name),
                        call.span,
                    ));
                }
                trail.push(call.name.clone());
                dfs(&call.name, trail, guards, visiting, visited)?;
                trail.pop();
            }
        }
        visiting.remove(name);
        visited.insert(name.to_string());
        Ok(())
    }

    let names: Vec<String> = guards.keys().cloned().collect();
    for name in names {
        let mut trail = vec![name.clone()];
        dfs(&name, &mut trail, guards, &mut visiting, &mut visited)?;
    }
    Ok(())
}

fn expand_system_guards(system: &mut System) -> Result<(), ErgonomicsError> {
    let mut guards: BTreeMap<String, GuardDecl> = BTreeMap::new();
    for gd in &system.guards {
        if guards.contains_key(&gd.name) {
            return Err(ErgonomicsError::new(
                "LXR001",
                format!("duplicate guard declaration '{}'", gd.name),
                gd.span,
            ));
        }
        validate_guard_body(&gd.body, &gd.name)?;
        guards.insert(gd.name.clone(), gd.clone());
    }
    if !guards.is_empty() {
        check_guard_cycles(&guards)?;
    }
    let mut counter: usize = 0;
    for contract in &mut system.contracts {
        if contract.guards.is_empty() {
            continue;
        }
        let uses = std::mem::take(&mut contract.guards);
        let mut prefix = Vec::new();
        for call in &uses {
            let mut stack = Vec::new();
            prefix.extend(expand_guard_call(call, &guards, &mut counter, &mut stack, None)?);
        }
        prefix.append(&mut contract.body);
        contract.body = prefix;
    }
    Ok(())
}

fn check_retry_policies(system: &System) -> Result<(), ErgonomicsError> {
    let mut seen: BTreeSet<&str> = BTreeSet::new();
    for rp in &system.retry_policies {
        if !seen.insert(rp.name.as_str()) {
            return Err(ErgonomicsError::new(
                "LXR001",
                format!("duplicate retry_policy '{}'", rp.name),
                rp.span,
            ));
        }
    }
    Ok(())
}

fn expr_references_name(expr: &Expr, target: &str) -> bool {
    match expr {
        Expr::Name(n) => n == target,
        Expr::Field(obj, _) => expr_references_name(obj, target),
        Expr::Unary(_, inner) => expr_references_name(inner, target),
        Expr::Binary(l, _, r) => expr_references_name(l, target) || expr_references_name(r, target),
        Expr::Call(_, args) => args.iter().any(|a| expr_references_name(a, target)),
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            expr_references_name(condition, target)
                || expr_references_name(then_expr, target)
                || expr_references_name(else_expr, target)
        }
        Expr::Index(arr, idx) => expr_references_name(arr, target) || expr_references_name(idx, target),
        Expr::Quantifier {
            collection,
            var,
            body,
            ..
        } => {
            expr_references_name(collection, target)
                || (var != target && expr_references_name(body, target))
        }
        Expr::Comprehension {
            expr: body_expr,
            var,
            collection,
            filter,
            ..
        } => {
            expr_references_name(collection, target)
                || (var != target
                    && (expr_references_name(body_expr, target)
                        || filter.as_deref().is_some_and(|f| expr_references_name(f, target))))
        }
        _ => false,
    }
}

fn stmts_reference_name(stmts: &[Stmt], target: &str) -> bool {
    for stmt in stmts {
        let hit = match stmt {
            Stmt::Lookup { key, .. } => expr_references_name(key, target),
            Stmt::Ensure { condition, .. } => expr_references_name(condition, target),
            Stmt::Where {
                row_var, predicate, ..
            }
            | Stmt::Aggregate {
                row_var, predicate, ..
            } => row_var != target && expr_references_name(predicate, target),
            Stmt::Assign { target: lhs, value, .. } => {
                expr_references_name(lhs, target) || expr_references_name(value, target)
            }
            Stmt::Construct { fields, .. } => {
                fields.iter().any(|(_, v, _)| expr_references_name(v, target))
            }
            Stmt::Delete { targets, .. } => targets.iter().any(|t| expr_references_name(t, target)),
            Stmt::Emit { value, .. } | Stmt::Let { value, .. } | Stmt::Return { value, .. } => {
                expr_references_name(value, target)
            }
            Stmt::If {
                condition,
                then_body,
                else_body,
                ..
            } => {
                expr_references_name(condition, target)
                    || stmts_reference_name(then_body, target)
                    || stmts_reference_name(else_body, target)
            }
            Stmt::For {
                var,
                iterable,
                body,
                ..
            } => {
                expr_references_name(iterable, target)
                    || (var != target && stmts_reference_name(body, target))
            }
            Stmt::While {
                condition,
                invariants,
                decreases,
                body,
                ..
            } => {
                expr_references_name(condition, target)
                    || invariants.iter().any(|i| expr_references_name(i, target))
                    || decreases.iter().any(|d| expr_references_name(d, target))
                    || stmts_reference_name(body, target)
            }
            Stmt::Save { .. } | Stmt::Outcome { .. } | Stmt::Other { .. } => false,
        };
        if hit {
            return true;
        }
    }
    false
}

fn inject_caller_param(
    name: &str,
    params: &mut Vec<Param>,
    principal_type: &str,
    principal_names: &BTreeSet<String>,
    span: Span,
) -> Result<(), ErgonomicsError> {
    if params.iter().any(|p| p.name == "caller") {
        return Ok(());
    }
    if let Some(explicit) = params.iter().find(|p| principal_names.contains(&p.type_name)) {
        return Err(ErgonomicsError::new(
            "LXR007",
            format!(
                "'{name}' cannot mix implicit caller with explicit principal parameter '{}': {}",
                explicit.name, explicit.type_name
            ),
            span,
        ));
    }
    params.push(Param {
        name: "caller".to_string(),
        type_name: principal_type.to_string(),
    });
    Ok(())
}

fn expand_default_caller(system: &mut System) -> Result<(), ErgonomicsError> {
    let Some(principal_type) = system.caller_principal.clone() else {
        return Ok(());
    };
    let principal_names: BTreeSet<String> =
        system.principals.iter().map(|p| p.name.clone()).collect();
    if !principal_names.contains(&principal_type) {
        return Err(ErgonomicsError::new(
            "LXR002",
            format!("default principal '{principal_type}' does not name a declared principal"),
            system.span,
        ));
    }
    for contract in &mut system.contracts {
        let uses_caller = stmts_reference_name(&contract.body, "caller")
            || contract
                .ensures
                .iter()
                .any(|e| expr_references_name(e, "caller"));
        if uses_caller {
            inject_caller_param(
                &contract.name,
                &mut contract.params,
                &principal_type,
                &principal_names,
                contract.span,
            )?;
        }
    }
    Ok(())
}

/// Apply all Loom ergonomics desugaring passes in place (idempotent).
pub fn desugar_ergonomics(program: &mut Program) -> Result<(), ErgonomicsError> {
    if program.ergonomics_desugared {
        return Ok(());
    }
    for system in &mut program.systems {
        let errors = error_map(system)?;
        for gd in &mut system.guards {
            resolve_errors_in_stmts(&mut gd.body, &errors)?;
        }
        for contract in &mut system.contracts {
            resolve_errors_in_stmts(&mut contract.body, &errors)?;
        }
        expand_system_guards(system)?;
        check_retry_policies(system)?;
        expand_default_caller(system)?;
    }
    program.ergonomics_desugared = true;
    Ok(())
}
