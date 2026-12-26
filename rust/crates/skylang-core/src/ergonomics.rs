//! Centralized, idempotent desugaring for Loom ergonomics features.
//!
//! Port of `src/skylang/loom/semantics/ergonomics.py` (typed `error` declarations,
//! hygienic composable `guard` preconditions via `uses`, duplicate `retry_policy`
//! checks, and `default principal` implicit `caller` injection). Runs before
//! `contract_ir`, `verify_program_constructive`, and browser Live Run so downstream
//! phases see only canonical Loom AST nodes with zero Contract IR schema changes.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{
    ErrorDecl, Expr, GuardCall, GuardDecl, MatchArm, Param, Pattern, Program, RetryPolicyDecl,
    ScreenDecl, ScreenHandler, ScreenRejectCase, ScreenStmt, ScreenWhenBlock, ScreenWhenItem,
    SeamStmt, Span, Stmt, System, WorkflowStep,
};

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

fn screen_stmts_have_ident_reject(stmts: &[ScreenStmt]) -> bool {
    stmts.iter().any(|s| match s {
        ScreenStmt::Ensure {
            reject_is_ident, ..
        } => *reject_is_ident,
        ScreenStmt::If {
            then_body,
            else_body,
            ..
        } => screen_stmts_have_ident_reject(then_body) || screen_stmts_have_ident_reject(else_body),
        _ => false,
    })
}

fn seam_stmts_have_ident_reject(stmts: &[SeamStmt]) -> bool {
    stmts.iter().any(|s| match s {
        SeamStmt::Ensure {
            reject_is_ident, ..
        } => *reject_is_ident,
        SeamStmt::If {
            then_body,
            else_body,
            ..
        } => seam_stmts_have_ident_reject(then_body) || seam_stmts_have_ident_reject(else_body),
        SeamStmt::While { body, .. } => seam_stmts_have_ident_reject(body),
        SeamStmt::Match { arms, .. } => arms
            .iter()
            .any(|arm| seam_stmts_have_ident_reject(&arm.body)),
        SeamStmt::Invoke { .. } | SeamStmt::Assign { .. } | SeamStmt::Let { .. } => false,
    })
}

fn workflow_steps_have_policy(steps: &[WorkflowStep]) -> bool {
    steps.iter().any(|st| match st {
        WorkflowStep::Call { policy, .. } => policy.is_some(),
        WorkflowStep::If {
            then_steps,
            else_steps,
            ..
        } => workflow_steps_have_policy(then_steps) || workflow_steps_have_policy(else_steps),
        WorkflowStep::Invoke { .. } => false,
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
            || s.queries
                .iter()
                .any(|q| !q.guards.is_empty() || stmts_have_ident_reject(&q.body))
            || s.workflows
                .iter()
                .any(|wf| workflow_steps_have_policy(&wf.steps))
            || s.screens.iter().any(|sc| {
                !sc.when_blocks.is_empty()
                    || !sc.reject_cases.is_empty()
                    || sc.handlers
                        .iter()
                        .any(|h| screen_stmts_have_ident_reject(&h.body))
            })
            || s.seams.iter().any(|sm| {
                seam_stmts_have_ident_reject(&sm.body)
                    || seam_stmts_have_ident_reject(&sm.on_stitch_body)
            })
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

fn pattern_bindings(pattern: &Pattern, bound: &mut BTreeSet<String>) {
    match pattern {
        Pattern::Var(name) => {
            bound.insert(name.clone());
        }
        Pattern::Constructor { args, .. } => {
            for arg in args {
                pattern_bindings(arg, bound);
            }
        }
        Pattern::Wildcard | Pattern::IntLit(_) | Pattern::DecimalLit(_) | Pattern::StrLit(_) => {}
    }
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
        Expr::Match { expr: subject, arms } => Expr::Match {
            expr: Box::new(subst_expr(subject, mapping)),
            arms: arms
                .iter()
                .map(|arm| {
                    let mut bound = BTreeSet::new();
                    pattern_bindings(&arm.pattern, &mut bound);
                    let mut inner = mapping.clone();
                    for name in bound {
                        inner.remove(&name);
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
        Expr::Patch { .. } => expr.clone(),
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
        Stmt::Patch { .. } => "PatchStatement",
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
            | Stmt::Outcome { span, .. }
            | Stmt::Return { span, .. }
            | Stmt::Patch { span, .. } => {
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
                field,
                group_by,
                group_limit,
                group_count,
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
                    field: field.clone(),
                    group_by: group_by.clone(),
                    group_limit: *group_limit,
                    group_count: *group_count,
                    span: *span,
                });
                local_map.insert(binding.clone(), Expr::Name(fresh));
            }
            Stmt::Let {
                binding,
                type_ref,
                is_linear,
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
                    is_linear: *is_linear,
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
                    | Stmt::Outcome { span, .. }
                    | Stmt::Patch { span, .. }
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
    for query in &mut system.queries {
        if query.guards.is_empty() {
            continue;
        }
        let uses = std::mem::take(&mut query.guards);
        let mut prefix = Vec::new();
        for call in &uses {
            let mut stack = Vec::new();
            prefix.extend(expand_guard_call(call, &guards, &mut counter, &mut stack, None)?);
        }
        prefix.append(&mut query.body);
        query.body = prefix;
    }
    Ok(())
}

fn resolve_errors_in_screen_stmts(
    stmts: &mut [ScreenStmt],
    errors: &BTreeMap<String, ErrorDecl>,
) -> Result<(), ErgonomicsError> {
    for stmt in stmts.iter_mut() {
        match stmt {
            ScreenStmt::Ensure {
                reject,
                reject_is_ident,
                span,
                ..
            } => {
                if *reject_is_ident {
                    *reject = resolve_reject_code(reject, errors, *span)?;
                    *reject_is_ident = false;
                }
            }
            ScreenStmt::If {
                then_body,
                else_body,
                ..
            } => {
                resolve_errors_in_screen_stmts(then_body, errors)?;
                resolve_errors_in_screen_stmts(else_body, errors)?;
            }
            ScreenStmt::Assign { .. } | ScreenStmt::Send { .. } => {}
        }
    }
    Ok(())
}

fn resolve_errors_in_when(
    block: &mut ScreenWhenBlock,
    errors: &BTreeMap<String, ErrorDecl>,
) -> Result<(), ErgonomicsError> {
    for item in &mut block.items {
        match item {
            ScreenWhenItem::When(inner) => resolve_errors_in_when(inner, errors)?,
            ScreenWhenItem::Handler(h) => resolve_errors_in_screen_stmts(&mut h.body, errors)?,
            ScreenWhenItem::RejectCase(rc) => {
                resolve_errors_in_screen_stmts(&mut rc.body, errors)?
            }
        }
    }
    Ok(())
}

fn expand_retry_policies_in_steps(
    steps: &mut [WorkflowStep],
    policies: &BTreeMap<String, RetryPolicyDecl>,
) -> Result<(), ErgonomicsError> {
    for step in steps.iter_mut() {
        match step {
            WorkflowStep::If {
                then_steps,
                else_steps,
                ..
            } => {
                expand_retry_policies_in_steps(then_steps, policies)?;
                expand_retry_policies_in_steps(else_steps, policies)?;
            }
            WorkflowStep::Call {
                policy,
                retries,
                retries_explicit,
                timeout_ms,
                span,
                ..
            } => {
                if let Some(pol_name) = policy.take() {
                    let Some(rp) = policies.get(&pol_name) else {
                        return Err(ErgonomicsError::new(
                            "LXR002",
                            format!("undeclared retry_policy '{pol_name}'"),
                            *span,
                        ));
                    };
                    if !*retries_explicit {
                        if let Some(r) = rp.retries {
                            *retries = r;
                        }
                    }
                    if timeout_ms.is_none() {
                        *timeout_ms = rp.timeout_ms;
                    }
                }
            }
            WorkflowStep::Invoke { .. } => {}
        }
    }
    Ok(())
}

fn expand_retry_policies(system: &mut System) -> Result<(), ErgonomicsError> {
    let mut policies: BTreeMap<String, RetryPolicyDecl> = BTreeMap::new();
    for rp in &system.retry_policies {
        if policies.contains_key(&rp.name) {
            return Err(ErgonomicsError::new(
                "LXR001",
                format!("duplicate retry_policy '{}'", rp.name),
                rp.span,
            ));
        }
        policies.insert(rp.name.clone(), rp.clone());
    }
    for wf in &mut system.workflows {
        expand_retry_policies_in_steps(&mut wf.steps, &policies)?;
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
        Expr::Match { expr: subject, arms } => {
            if expr_references_name(subject, target) {
                return true;
            }
            arms.iter().any(|arm| {
                let mut bound = BTreeSet::new();
                pattern_bindings(&arm.pattern, &mut bound);
                if bound.contains(target) {
                    return false;
                }
                arm.guard.as_ref().is_some_and(|g| expr_references_name(g, target))
                    || expr_references_name(&arm.body, target)
            })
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
            Stmt::Save { .. } | Stmt::Outcome { .. } | Stmt::Patch { .. } | Stmt::Other { .. } => false,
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
        type_args: Vec::new(),
    });
    Ok(())
}

fn walk_caller_steps(
    steps: &mut [WorkflowStep],
    caller_contracts: &BTreeSet<String>,
) -> bool {
    let mut used = false;
    for step in steps.iter_mut() {
        match step {
            WorkflowStep::If {
                condition,
                then_steps,
                else_steps,
                ..
            } => {
                if expr_references_name(condition, "caller") {
                    used = true;
                }
                if walk_caller_steps(then_steps, caller_contracts) {
                    used = true;
                }
                if walk_caller_steps(else_steps, caller_contracts) {
                    used = true;
                }
            }
            WorkflowStep::Invoke {
                contract,
                args,
                compensate_contract,
                compensate_args,
                outcome_routes,
                ..
            } => {
                if caller_contracts.contains(contract) && !args.iter().any(|(k, _)| k == "caller") {
                    args.push(("caller".to_string(), Expr::Name("caller".to_string())));
                }
                if let Some(cc) = compensate_contract.as_deref() {
                    if caller_contracts.contains(cc)
                        && !compensate_args.iter().any(|(k, _)| k == "caller")
                    {
                        compensate_args
                            .push(("caller".to_string(), Expr::Name("caller".to_string())));
                    }
                }
                for route in outcome_routes.iter_mut() {
                    if caller_contracts.contains(&route.contract)
                        && !route.args.iter().any(|(k, _)| k == "caller")
                    {
                        route
                            .args
                            .push(("caller".to_string(), Expr::Name("caller".to_string())));
                    }
                    if route.args.iter().any(|(_, v)| expr_references_name(v, "caller")) {
                        used = true;
                    }
                }
                if args.iter().any(|(_, v)| expr_references_name(v, "caller"))
                    || compensate_args
                        .iter()
                        .any(|(_, v)| expr_references_name(v, "caller"))
                {
                    used = true;
                }
            }
            WorkflowStep::Call {
                args,
                compensate_contract,
                compensate_args,
                ..
            } => {
                if let Some(cc) = compensate_contract.as_deref() {
                    if caller_contracts.contains(cc)
                        && !compensate_args.iter().any(|(k, _)| k == "caller")
                    {
                        compensate_args
                            .push(("caller".to_string(), Expr::Name("caller".to_string())));
                    }
                }
                if args.iter().any(|(_, v)| expr_references_name(v, "caller"))
                    || compensate_args
                        .iter()
                        .any(|(_, v)| expr_references_name(v, "caller"))
                {
                    used = true;
                }
            }
        }
    }
    used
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
    let mut caller_contracts: BTreeSet<String> = BTreeSet::new();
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
        if contract
            .params
            .iter()
            .any(|p| p.name == "caller" && p.type_name == principal_type)
        {
            caller_contracts.insert(contract.name.clone());
        }
    }
    for query in &mut system.queries {
        let uses_caller = stmts_reference_name(&query.body, "caller")
            || query
                .ensures
                .iter()
                .any(|e| expr_references_name(e, "caller"));
        if uses_caller {
            inject_caller_param(
                &query.name,
                &mut query.params,
                &principal_type,
                &principal_names,
                query.span,
            )?;
        }
    }
    for wf in &mut system.workflows {
        if walk_caller_steps(&mut wf.steps, &caller_contracts) {
            inject_caller_param(
                &wf.name,
                &mut wf.params,
                &principal_type,
                &principal_names,
                wf.span,
            )?;
        }
    }
    Ok(())
}

fn rename_screen_stmts(stmts: &[ScreenStmt], mapping: &BTreeMap<String, Expr>) -> Vec<ScreenStmt> {
    stmts
        .iter()
        .map(|stmt| match stmt {
            ScreenStmt::Assign {
                target,
                op,
                value,
                span,
            } => ScreenStmt::Assign {
                target: target.clone(),
                op: op.clone(),
                value: subst_expr(value, mapping),
                span: *span,
            },
            ScreenStmt::Ensure {
                condition,
                reject,
                reject_is_ident,
                span,
            } => ScreenStmt::Ensure {
                condition: subst_expr(condition, mapping),
                reject: reject.clone(),
                reject_is_ident: *reject_is_ident,
                span: *span,
            },
            ScreenStmt::If {
                condition,
                then_body,
                else_body,
                span,
            } => ScreenStmt::If {
                condition: subst_expr(condition, mapping),
                then_body: rename_screen_stmts(then_body, mapping),
                else_body: rename_screen_stmts(else_body, mapping),
                span: *span,
            },
            ScreenStmt::Send { target, args, span } => ScreenStmt::Send {
                target: target.clone(),
                args: args
                    .iter()
                    .map(|(k, v)| (k.clone(), subst_expr(v, mapping)))
                    .collect(),
                span: *span,
            },
        })
        .collect()
}

fn collect_stmt_reject_codes(stmts: &[Stmt], acc: &mut BTreeSet<String>) {
    for stmt in stmts {
        match stmt {
            Stmt::Lookup {
                reject: Some(code), ..
            }
            | Stmt::Ensure {
                reject: Some(code), ..
            } => {
                acc.insert(code.clone());
            }
            Stmt::If {
                then_body,
                else_body,
                ..
            } => {
                collect_stmt_reject_codes(then_body, acc);
                collect_stmt_reject_codes(else_body, acc);
            }
            Stmt::For { body, .. } | Stmt::While { body, .. } => {
                collect_stmt_reject_codes(body, acc);
            }
            _ => {}
        }
    }
}

fn collect_target_reject_codes(system: &System) -> BTreeMap<String, BTreeSet<String>> {
    let mut targets: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
    for c in &system.contracts {
        let mut codes = BTreeSet::new();
        collect_stmt_reject_codes(&c.body, &mut codes);
        targets.insert(c.name.clone(), codes);
    }
    for q in &system.queries {
        let mut codes = BTreeSet::new();
        collect_stmt_reject_codes(&q.body, &mut codes);
        targets.insert(q.name.clone(), codes);
    }
    fn walk_wf(
        steps: &[WorkflowStep],
        targets: &BTreeMap<String, BTreeSet<String>>,
        acc: &mut BTreeSet<String>,
    ) {
        for st in steps {
            match st {
                WorkflowStep::If {
                    then_steps,
                    else_steps,
                    ..
                } => {
                    walk_wf(then_steps, targets, acc);
                    walk_wf(else_steps, targets, acc);
                }
                WorkflowStep::Invoke {
                    contract,
                    outcome_routes,
                    ..
                } => {
                    if let Some(cs) = targets.get(contract) {
                        acc.extend(cs.iter().cloned());
                    }
                    for r in outcome_routes {
                        if let Some(cs) = targets.get(&r.contract) {
                            acc.extend(cs.iter().cloned());
                        }
                    }
                }
                WorkflowStep::Call {
                    compensate_contract: Some(cc),
                    ..
                } => {
                    if let Some(cs) = targets.get(cc) {
                        acc.extend(cs.iter().cloned());
                    }
                }
                WorkflowStep::Call { .. } => {}
            }
        }
    }
    for wf in &system.workflows {
        let mut codes = BTreeSet::new();
        codes.insert("WORKFLOW_FAILED".to_string());
        walk_wf(&wf.steps, &targets, &mut codes);
        targets.insert(wf.name.clone(), codes);
    }
    targets
}

fn align_screen_handler(arm: &ScreenHandler, canon_params: &[String]) -> Vec<ScreenStmt> {
    if arm.params == canon_params {
        return arm.body.clone();
    }
    let mapping: BTreeMap<String, Expr> = arm
        .params
        .iter()
        .zip(canon_params.iter())
        .map(|(old, new)| (old.clone(), Expr::Name(new.clone())))
        .collect();
    rename_screen_stmts(&arm.body, &mapping)
}

fn desugar_screen_when_and_reject_cases(
    screen: &mut ScreenDecl,
    errors: &BTreeMap<String, ErrorDecl>,
    target_codes: &BTreeMap<String, BTreeSet<String>>,
) -> Result<(), ErgonomicsError> {
    if screen.when_blocks.is_empty() && screen.reject_cases.is_empty() {
        return Ok(());
    }
    let when_blocks = std::mem::take(&mut screen.when_blocks);
    let reject_cases = std::mem::take(&mut screen.reject_cases);

    let mut guarded_handlers: BTreeMap<(String, String), Vec<(Expr, ScreenHandler)>> =
        BTreeMap::new();
    let mut all_reject_cases: Vec<(Option<Expr>, ScreenRejectCase)> = reject_cases
        .into_iter()
        .map(|rc| (None, rc))
        .collect();

    fn flatten_when(
        block: ScreenWhenBlock,
        outer: Option<Expr>,
        guarded: &mut BTreeMap<(String, String), Vec<(Expr, ScreenHandler)>>,
        rejects: &mut Vec<(Option<Expr>, ScreenRejectCase)>,
    ) {
        let cond = match outer {
            None => block.condition,
            Some(prev) => Expr::Binary(Box::new(prev), "&&".to_string(), Box::new(block.condition)),
        };
        for item in block.items {
            match item {
                ScreenWhenItem::When(inner) => {
                    flatten_when(inner, Some(cond.clone()), guarded, rejects);
                }
                ScreenWhenItem::RejectCase(rc) => {
                    rejects.push((Some(cond.clone()), rc));
                }
                ScreenWhenItem::Handler(h) => {
                    guarded
                        .entry((h.kind.clone(), h.name.clone()))
                        .or_default()
                        .push((cond.clone(), h));
                }
            }
        }
    }

    for block in when_blocks {
        flatten_when(block, None, &mut guarded_handlers, &mut all_reject_cases);
    }

    let mut unguarded_by_key: BTreeMap<(String, String), Vec<ScreenHandler>> = BTreeMap::new();
    let mut order: Vec<(String, String)> = Vec::new();
    for handler in std::mem::take(&mut screen.handlers) {
        let key = (handler.kind.clone(), handler.name.clone());
        if !unguarded_by_key.contains_key(&key) {
            order.push(key.clone());
        }
        unguarded_by_key.entry(key).or_default().push(handler);
    }
    for key in guarded_handlers.keys() {
        if !unguarded_by_key.contains_key(key) {
            order.push(key.clone());
        }
    }

    let mut merged_handlers: Vec<ScreenHandler> = Vec::new();
    for key in order {
        let unguarded = unguarded_by_key.remove(&key).unwrap_or_default();
        let guarded = guarded_handlers.remove(&key).unwrap_or_default();
        if guarded.is_empty() {
            merged_handlers.extend(unguarded);
            continue;
        }
        if unguarded.len() > 1 {
            merged_handlers.extend(unguarded);
            continue;
        }
        let fallback = unguarded.into_iter().next();
        let canonical = fallback.as_ref().unwrap_or(&guarded[0].1).clone();
        let canon_params = canonical.params.clone();
        for (_cond, arm) in &guarded {
            if arm.params.len() != canon_params.len() {
                return Err(ErgonomicsError::new(
                    "LXU101",
                    format!(
                        "handler for '{}' has mismatched parameter counts across when blocks",
                        arm.name
                    ),
                    arm.span,
                ));
            }
        }
        let body = if guarded.len() == 1 && fallback.is_none() {
            let (cond, arm) = &guarded[0];
            let mut stmts = vec![ScreenStmt::Ensure {
                condition: cond.clone(),
                reject: "INVALID_STATE".to_string(),
                reject_is_ident: false,
                span: arm.span,
            }];
            stmts.extend(align_screen_handler(arm, &canon_params));
            stmts
        } else {
            let mut else_branch = match fallback {
                Some(fb) => fb.body,
                None => vec![ScreenStmt::Ensure {
                    condition: Expr::BoolLit(false),
                    reject: "INVALID_STATE".to_string(),
                    reject_is_ident: false,
                    span: canonical.span,
                }],
            };
            for (cond, arm) in guarded.iter().rev() {
                else_branch = vec![ScreenStmt::If {
                    condition: cond.clone(),
                    then_body: align_screen_handler(arm, &canon_params),
                    else_body: else_branch,
                    span: arm.span,
                }];
            }
            else_branch
        };
        merged_handlers.push(ScreenHandler {
            kind: canonical.kind,
            name: canonical.name,
            params: canon_params,
            body,
            span: canonical.span,
        });
    }

    screen.handlers = merged_handlers;

    if all_reject_cases.is_empty() {
        return Ok(());
    }

    let mut cases_by_target: BTreeMap<String, Vec<(String, Vec<ScreenStmt>, Span)>> =
        BTreeMap::new();
    let mut target_order: Vec<String> = Vec::new();
    let mut seen_target_codes: BTreeSet<(String, String)> = BTreeSet::new();
    for (guard_cond, case) in all_reject_cases {
        let Some(known) = target_codes.get(&case.target) else {
            return Err(ErgonomicsError::new(
                "LXU103",
                format!("unknown reject target '{}'", case.target),
                case.span,
            ));
        };
        let resolved_code = if case.code_is_ident {
            if let Some(err) = errors.get(&case.code) {
                err.code.clone()
            } else if known.contains(&case.code) {
                case.code.clone()
            } else {
                let hint = if known.is_empty() {
                    String::new()
                } else {
                    let mut ks: Vec<&str> = known.iter().map(String::as_str).collect();
                    ks.sort();
                    format!(" (known codes: {})", ks.join(", "))
                };
                return Err(ErgonomicsError::new(
                    "LXU109",
                    format!("unknown reject code '{}' for {}{hint}", case.code, case.target),
                    case.span,
                ));
            }
        } else {
            if !known.is_empty() && !known.contains(&case.code) {
                let mut ks: Vec<&str> = known.iter().map(String::as_str).collect();
                ks.sort();
                return Err(ErgonomicsError::new(
                    "LXU109",
                    format!(
                        "unknown reject code '{}' for {} (known codes: {})",
                        case.code,
                        case.target,
                        ks.join(", ")
                    ),
                    case.span,
                ));
            }
            case.code.clone()
        };
        let dup_key = (case.target.clone(), resolved_code.clone());
        if !seen_target_codes.insert(dup_key) {
            return Err(ErgonomicsError::new(
                "LXU103",
                format!("duplicate reject case '{resolved_code}' for {}", case.target),
                case.span,
            ));
        }
        let mut body = case.body;
        if let Some(gc) = guard_cond {
            let mut guarded_body = vec![ScreenStmt::Ensure {
                condition: gc,
                reject: "INVALID_STATE".to_string(),
                reject_is_ident: false,
                span: case.span,
            }];
            guarded_body.append(&mut body);
            body = guarded_body;
        }
        if !cases_by_target.contains_key(&case.target) {
            target_order.push(case.target.clone());
        }
        cases_by_target
            .entry(case.target)
            .or_default()
            .push((resolved_code, body, case.span));
    }

    let mut catch_alls: BTreeMap<String, ScreenHandler> = BTreeMap::new();
    let mut remaining: Vec<ScreenHandler> = Vec::new();
    for handler in std::mem::take(&mut screen.handlers) {
        if handler.kind == "reject" && cases_by_target.contains_key(&handler.name) {
            catch_alls.insert(handler.name.clone(), handler);
        } else {
            remaining.push(handler);
        }
    }

    for target in target_order {
        let arms = cases_by_target.remove(&target).unwrap_or_default();
        let known = target_codes.get(&target).unwrap();
        let handled: BTreeSet<&str> = arms.iter().map(|(c, _, _)| c.as_str()).collect();
        let catch_all = catch_alls.remove(&target);
        if catch_all.is_none() {
            let missing: Vec<&str> = known
                .iter()
                .map(String::as_str)
                .filter(|k| !handled.contains(k))
                .collect();
            if !missing.is_empty() {
                return Err(ErgonomicsError::new(
                    "LXU110",
                    format!(
                        "non-exhaustive reject handlers for {target}: missing {}",
                        missing.join(", ")
                    ),
                    arms[0].2,
                ));
            }
            if !screen.scopes.is_empty() {
                return Err(ErgonomicsError::new(
                    "LXU110",
                    format!(
                        "non-exhaustive reject handlers for {target}: missing catch-all for scoped transport errors"
                    ),
                    arms[0].2,
                ));
            }
        }
        let (param_name, mut else_branch, hspan) = match catch_all {
            Some(ca) => (
                ca.params
                    .first()
                    .cloned()
                    .unwrap_or_else(|| "__reject_code".to_string()),
                ca.body,
                ca.span,
            ),
            None => ("__reject_code".to_string(), Vec::new(), arms[0].2),
        };
        for (code, arm_body, arm_span) in arms.into_iter().rev() {
            else_branch = vec![ScreenStmt::If {
                condition: Expr::Binary(
                    Box::new(Expr::Name(param_name.clone())),
                    "==".to_string(),
                    Box::new(Expr::StrLit(code)),
                ),
                then_body: arm_body,
                else_body: else_branch,
                span: arm_span,
            }];
        }
        remaining.push(ScreenHandler {
            kind: "reject".to_string(),
            name: target,
            params: vec![param_name],
            body: else_branch,
            span: hspan,
        });
    }

    screen.handlers = remaining;
    Ok(())
}

fn resolve_errors_in_seam_stmts(
    stmts: &mut [SeamStmt],
    errors: &BTreeMap<String, ErrorDecl>,
) -> Result<(), ErgonomicsError> {
    for stmt in stmts.iter_mut() {
        match stmt {
            SeamStmt::Ensure {
                reject,
                reject_is_ident,
                span,
                ..
            } => {
                if *reject_is_ident {
                    *reject = resolve_reject_code(reject, errors, *span)?;
                    *reject_is_ident = false;
                }
            }
            SeamStmt::If {
                then_body,
                else_body,
                ..
            } => {
                resolve_errors_in_seam_stmts(then_body, errors)?;
                resolve_errors_in_seam_stmts(else_body, errors)?;
            }
            SeamStmt::While { body, .. } => {
                resolve_errors_in_seam_stmts(body, errors)?;
            }
            SeamStmt::Match { arms, .. } => {
                for arm in arms.iter_mut() {
                    resolve_errors_in_seam_stmts(&mut arm.body, errors)?;
                }
            }
            SeamStmt::Invoke { .. } | SeamStmt::Assign { .. } | SeamStmt::Let { .. } => {}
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
        for query in &mut system.queries {
            resolve_errors_in_stmts(&mut query.body, &errors)?;
        }
        for screen in &mut system.screens {
            for handler in &mut screen.handlers {
                resolve_errors_in_screen_stmts(&mut handler.body, &errors)?;
            }
            for case in &mut screen.reject_cases {
                resolve_errors_in_screen_stmts(&mut case.body, &errors)?;
            }
            for block in &mut screen.when_blocks {
                resolve_errors_in_when(block, &errors)?;
            }
        }
        for seam in &mut system.seams {
            resolve_errors_in_seam_stmts(&mut seam.body, &errors)?;
            resolve_errors_in_seam_stmts(&mut seam.on_stitch_body, &errors)?;
        }
        expand_system_guards(system)?;
        expand_retry_policies(system)?;
        expand_default_caller(system)?;
        let target_codes = collect_target_reject_codes(system);
        for screen in &mut system.screens {
            desugar_screen_when_and_reject_cases(screen, &errors, &target_codes)?;
        }
    }
    program.ergonomics_desugared = true;
    Ok(())
}
