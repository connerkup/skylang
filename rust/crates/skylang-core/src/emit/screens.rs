//! Zero-dependency native Rust Loom screen resolver and TypeScript store emitter.
//!
//! Port of `src/skylang/loom/semantics/screens.py` (`LXU101`-`LXU108`) and
//! `src/skylang/screen_emitter.py` (`screens/*.ts`, `*.hooks.json`, `react.ts`,
//! `index.ts`). Wasm-safe: no filesystem or process access.

use std::collections::{BTreeMap, BTreeSet};

use crate::ast::{
    Entity, Expr, Param, QueryDecl, Record, ScreenDecl, ScreenHandler, ScreenStmt, ScreenValue,
    Span, Stmt, System, WorkflowDecl,
};

use super::{
    snake_col, split_type_head_and_args, unwrap_list, unwrap_map, unwrap_optional, unwrap_ref,
};

/// Diagnostic returned when screen resolution fails (`LXU101`-`LXU108`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ScreenEmitError {
    pub code: String,
    pub message: String,
    pub span: Span,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct ScreenType {
    name: String,
    args: Vec<String>,
}

impl ScreenType {
    fn new(name: impl Into<String>, args: Vec<String>) -> Self {
        Self {
            name: name.into(),
            args,
        }
    }

    fn bool_t() -> Self {
        Self::new("Bool", Vec::new())
    }
    fn int_t() -> Self {
        Self::new("Int", Vec::new())
    }
    fn string_t() -> Self {
        Self::new("String", Vec::new())
    }
    fn uuid_t() -> Self {
        Self::new("UUID", Vec::new())
    }
    fn none_t() -> Self {
        Self::new("Optional<None>", Vec::new())
    }
    fn text_t() -> Self {
        Self::new("Text", Vec::new())
    }
}

/// Normalize `(type_name, type_args)` into the `(base_or_opt, args)` pair used by
/// Python `screens.py::_type`, so `Enum(A, B)` becomes `("Enum", ["A", "B"])`,
/// `Currency(USD)` becomes `("Currency", ["USD"])`, and `Optional<Enum>` with
/// `type_args = ["A", "B"]` becomes `("Optional<Enum>", ["A", "B"])`.
fn decl_type(type_name: &str, type_args: &[String]) -> ScreenType {
    let trimmed = type_name.trim();
    if let Some(opt_inner) = unwrap_optional(trimmed) {
        let (head, inline_args) = split_type_head_and_args(opt_inner);
        let args = if !type_args.is_empty() {
            type_args.to_vec()
        } else {
            inline_args.into_iter().map(str::to_string).collect()
        };
        return ScreenType::new(format!("Optional<{head}>"), args);
    }
    let (head, inline_args) = split_type_head_and_args(trimmed);
    let args = if !type_args.is_empty() {
        type_args.to_vec()
    } else {
        inline_args.into_iter().map(str::to_string).collect()
    };
    ScreenType::new(head, args)
}

fn value_type(v: &ScreenValue) -> ScreenType {
    decl_type(&v.type_name, &v.type_args)
}

fn param_type(p: &Param) -> ScreenType {
    decl_type(&p.type_name, &p.type_args)
}

fn is_numeric_type(name: &str) -> bool {
    matches!(name, "Int" | "Quantity" | "Currency")
}

fn is_count_type(name: &str) -> bool {
    matches!(name, "Int" | "Quantity")
}

fn arithmetic_result(op: &str, left: &str, right: &str) -> Option<&'static str> {
    if !is_numeric_type(left) || !is_numeric_type(right) {
        return None;
    }
    match op {
        "+" | "-" => {
            if left == right {
                match left {
                    "Int" => Some("Int"),
                    "Quantity" => Some("Quantity"),
                    "Currency" => Some("Currency"),
                    _ => None,
                }
            } else if is_count_type(left) && is_count_type(right) {
                Some("Quantity")
            } else {
                None
            }
        }
        "*" => {
            if is_count_type(left) && is_count_type(right) {
                if left == "Quantity" || right == "Quantity" {
                    Some("Quantity")
                } else {
                    Some("Int")
                }
            } else if (left == "Currency" && is_count_type(right))
                || (right == "Currency" && is_count_type(left))
            {
                Some("Currency")
            } else {
                None
            }
        }
        "/" | "%" => {
            if is_count_type(left) && is_count_type(right) {
                if left == "Quantity" || right == "Quantity" {
                    Some("Quantity")
                } else {
                    Some("Int")
                }
            } else {
                None
            }
        }
        _ => None,
    }
}

fn comparison_ok(left: &str, right: &str) -> bool {
    if left == right {
        return is_numeric_type(left);
    }
    is_count_type(left) && is_count_type(right)
}

fn compatible(
    expected: &str,
    actual: &str,
    expr: &Expr,
    refinements: &BTreeSet<String>,
    refinement_bases: &BTreeMap<String, String>,
) -> bool {
    if expected == actual {
        return true;
    }
    if expected == "Text" && actual == "String" {
        return true;
    }
    if expected == "Quantity" && actual == "Int" {
        return true;
    }
    if let (Some(e_in), Some(a_in)) = (unwrap_optional(expected), unwrap_optional(actual)) {
        if a_in == "None" {
            return true;
        }
        return compatible(e_in, a_in, expr, refinements, refinement_bases);
    }
    if refinements.contains(expected) {
        if let Some(base) = refinement_bases.get(expected) {
            return compatible(base, actual, expr, refinements, refinement_bases);
        }
    }
    if refinements.contains(actual) {
        if let Some(base) = refinement_bases.get(actual) {
            return compatible(expected, base, expr, refinements, refinement_bases);
        }
    }
    let _ = expr;
    false
}

fn matches_type(
    expected: &ScreenType,
    actual: Option<&ScreenType>,
    expr: &Expr,
    sys_ctx: &SysCtx<'_>,
) -> bool {
    let Some(actual) = actual else {
        return false;
    };
    if expected.name == actual.name {
        return expected.args == actual.args;
    }
    compatible(
        &expected.name,
        &actual.name,
        expr,
        &sys_ctx.refinement_names,
        &sys_ctx.refinement_bases,
    )
}

#[derive(Clone, Copy)]
enum SendTarget<'a> {
    Contract(&'a crate::ast::Contract),
    Query(&'a QueryDecl),
    Workflow(&'a WorkflowDecl),
}

impl<'a> SendTarget<'a> {
    fn params(&self) -> &[Param] {
        match self {
            SendTarget::Contract(c) => &c.params,
            SendTarget::Query(q) => &q.params,
            SendTarget::Workflow(w) => &w.params,
        }
    }

    fn has_outcomes(&self) -> bool {
        match self {
            SendTarget::Contract(c) => !c.outcomes.is_empty(),
            SendTarget::Query(_) | SendTarget::Workflow(_) => false,
        }
    }

    fn is_workflow(&self) -> bool {
        matches!(self, SendTarget::Workflow(_))
    }

    fn accept_type(&self) -> ScreenType {
        match self {
            SendTarget::Query(q) => ScreenType::new(q.return_type.clone(), Vec::new()),
            SendTarget::Workflow(_) => ScreenType::none_t(),
            SendTarget::Contract(c) => {
                for st in &c.body {
                    if let Stmt::Construct { entity, .. } = st {
                        return ScreenType::new(entity.clone(), Vec::new());
                    }
                }
                ScreenType::none_t()
            }
        }
    }
}

struct SysCtx<'a> {
    system: &'a System,
    entities: BTreeMap<&'a str, &'a Entity>,
    records: BTreeMap<&'a str, &'a Record>,
    principals: BTreeSet<&'a str>,
    fabrics: BTreeSet<&'a str>,
    forge_joints: BTreeSet<&'a str>,
    stitches: BTreeMap<&'a str, &'a crate::ast::Stitch>,
    refinement_names: BTreeSet<String>,
    refinement_bases: BTreeMap<String, String>,
    targets: BTreeMap<&'a str, SendTarget<'a>>,
    all_user_types: BTreeSet<&'a str>,
}

impl<'a> SysCtx<'a> {
    fn new(system: &'a System) -> Self {
        let entities: BTreeMap<_, _> = system.entities.iter().map(|e| (e.name.as_str(), e)).collect();
        let records: BTreeMap<_, _> = system.records.iter().map(|r| (r.name.as_str(), r)).collect();
        let principals: BTreeSet<_> = system.principals.iter().map(|p| p.name.as_str()).collect();
        let fabrics: BTreeSet<_> = system.fabrics.iter().map(|f| f.name.as_str()).collect();
        let forge_joints: BTreeSet<_> =
            system.forges.iter().map(|f| f.name.as_str()).collect();
        let stitches: BTreeMap<_, _> = system.stitches.iter().map(|s| (s.name.as_str(), s)).collect();
        let refinement_names: BTreeSet<_> = system.refinements.iter().map(|r| r.name.clone()).collect();
        let refinement_bases: BTreeMap<_, _> = system
            .refinements
            .iter()
            .map(|r| (r.name.clone(), r.base_type.clone()))
            .collect();
        let mut targets: BTreeMap<&'a str, SendTarget<'a>> = BTreeMap::new();
        for q in &system.queries {
            targets.insert(q.name.as_str(), SendTarget::Query(q));
        }
        for c in &system.contracts {
            targets.insert(c.name.as_str(), SendTarget::Contract(c));
        }
        for w in &system.workflows {
            targets.insert(w.name.as_str(), SendTarget::Workflow(w));
        }
        let mut all_user_types = BTreeSet::new();
        for k in records.keys() {
            all_user_types.insert(*k);
        }
        for k in entities.keys() {
            all_user_types.insert(*k);
        }
        for k in &principals {
            all_user_types.insert(*k);
        }
        for a in &system.adts {
            all_user_types.insert(a.name.as_str());
        }
        Self {
            system,
            entities,
            records,
            principals,
            fabrics,
            forge_joints,
            stitches,
            refinement_names,
            refinement_bases,
            targets,
            all_user_types,
        }
    }
}

fn screen_err(
    screen: &ScreenDecl,
    span: Span,
    message: String,
    hint: Option<&str>,
    code: &str,
) -> ScreenEmitError {
    let mut full = format!("screen {}: {message}", screen.name);
    if let Some(h) = hint {
        full.push_str("; hint: ");
        full.push_str(h);
    }
    ScreenEmitError {
        code: code.to_string(),
        message: full,
        span: if span.line > 0 { span } else { screen.span },
    }
}

fn norm_op(op: &str) -> &str {
    match op {
        "and" => "&&",
        "or" => "||",
        "not" => "!",
        other => other,
    }
}

fn expr_type(
    expr: &Expr,
    scope: &BTreeMap<String, ScreenType>,
    ctx: &SysCtx<'_>,
    expected: Option<&ScreenType>,
) -> Option<ScreenType> {
    match expr {
        Expr::Name(name) => {
            if let Some(t) = scope.get(name) {
                return Some(t.clone());
            }
            if let Some(exp) = expected {
                if exp.name == "Enum" && exp.args.iter().any(|a| a == name) {
                    return Some(exp.clone());
                }
            }
            let candidates: Vec<&ScreenType> = scope
                .values()
                .filter(|t| t.name == "Enum" && t.args.iter().any(|a| a == name))
                .collect();
            let mut uniq: Vec<&ScreenType> = Vec::new();
            for c in candidates {
                if !uniq.iter().any(|u| *u == c) {
                    uniq.push(c);
                }
            }
            if uniq.len() == 1 {
                Some(uniq[0].clone())
            } else {
                None
            }
        }
        Expr::BoolLit(_) => Some(ScreenType::bool_t()),
        Expr::IntLit(_) => Some(ScreenType::int_t()),
        Expr::NullLit => Some(ScreenType::none_t()),
        Expr::DecimalLit(_) => {
            if let Some(exp) = expected {
                if exp.name == "Currency" {
                    return Some(exp.clone());
                }
            }
            Some(ScreenType::new("Currency", Vec::new()))
        }
        Expr::StrLit(_) => {
            if let Some(exp) = expected {
                if exp.name == "Text" || unwrap_optional(&exp.name) == Some("Text") {
                    return Some(ScreenType::text_t());
                }
            }
            Some(ScreenType::string_t())
        }
        Expr::Unary(op, inner) => {
            let nop = norm_op(op);
            let operand = expr_type(inner, scope, ctx, expected)?;
            if nop == "!" && operand == ScreenType::bool_t() {
                return Some(ScreenType::bool_t());
            }
            if nop == "-" && is_numeric_type(&operand.name) {
                return Some(operand);
            }
            None
        }
        Expr::Binary(left_e, op, right_e) => {
            let nop = norm_op(op);
            let mut left = expr_type(left_e, scope, ctx, None);
            let right = expr_type(right_e, scope, ctx, left.as_ref());
            if left.is_none() && right.is_some() {
                left = expr_type(left_e, scope, ctx, right.as_ref());
            }
            if matches!(nop, "==" | "!=") {
                let l_ok = left
                    .as_ref()
                    .is_some_and(|l| matches_type(l, right.as_ref(), right_e, ctx));
                let r_ok = right
                    .as_ref()
                    .is_some_and(|r| matches_type(r, left.as_ref(), left_e, ctx));
                if l_ok || r_ok {
                    return Some(ScreenType::bool_t());
                }
            }
            if left.as_ref() == Some(&ScreenType::bool_t())
                && right.as_ref() == Some(&ScreenType::bool_t())
                && matches!(nop, "&&" | "||" | "==>")
            {
                return Some(ScreenType::bool_t());
            }
            if let (Some(l), Some(r)) = (left, right) {
                if is_numeric_type(&l.name) && is_numeric_type(&r.name) {
                    if matches!(nop, "<" | "<=" | ">" | ">=") {
                        if comparison_ok(&l.name, &r.name) {
                            return Some(ScreenType::bool_t());
                        }
                        return None;
                    }
                    if matches!(nop, "+" | "-" | "*" | "/" | "%") {
                        let res = arithmetic_result(nop, &l.name, &r.name)?;
                        return Some(if res == l.name { l } else { r });
                    }
                }
            }
            None
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            if expr_type(condition, scope, ctx, None) != Some(ScreenType::bool_t()) {
                return None;
            }
            let left = expr_type(then_expr, scope, ctx, expected);
            let right = expr_type(else_expr, scope, ctx, expected.or(left.as_ref()));
            if let Some(exp) = expected {
                if matches_type(exp, left.as_ref(), then_expr, ctx)
                    && matches_type(exp, right.as_ref(), else_expr, ctx)
                {
                    return Some(exp.clone());
                }
            }
            if left == right {
                left
            } else {
                None
            }
        }
        Expr::Field(target, field) => {
            let ty = expr_type(target, scope, ctx, None)?;
            if let Some(inner) = unwrap_optional(&ty.name) {
                if inner != "None" {
                    return match field.as_str() {
                        "isSome" | "isNone" => Some(ScreenType::bool_t()),
                        "unwrap" => Some(ScreenType::new(inner, ty.args)),
                        _ => None,
                    };
                }
            }
            if let Some(rec) = ctx.records.get(ty.name.as_str()) {
                return rec
                    .fields
                    .iter()
                    .find(|f| f.name == *field)
                    .map(|f| decl_type(&f.type_name, &f.type_args));
            }
            if let Some(ent) = ctx.entities.get(ty.name.as_str()) {
                return ent
                    .fields
                    .iter()
                    .find(|f| f.name == *field)
                    .map(|f| decl_type(&f.type_name, &f.type_args));
            }
            None
        }
        Expr::Call(func, args) => {
            if func == "UUID.generate" && args.is_empty() {
                return Some(ScreenType::uuid_t());
            }
            if func == "some" && args.len() == 1 {
                let inner = expected
                    .and_then(|e| unwrap_optional(&e.name).map(|n| ScreenType::new(n, e.args.clone())));
                let val = expr_type(&args[0], scope, ctx, inner.as_ref());
                if let Some(ref inn) = inner {
                    if matches_type(inn, val.as_ref(), &args[0], ctx) {
                        return Some(ScreenType::new(format!("Optional<{}>", inn.name), inn.args.clone()));
                    }
                }
                if let Some(v) = val {
                    if unwrap_optional(&v.name).is_none() {
                        return Some(ScreenType::new(format!("Optional<{}>", v.name), v.args));
                    }
                }
                return None;
            }
            if func == "unwrapOr" && args.len() == 2 {
                let opt = expr_type(&args[0], scope, ctx, None)?;
                let inner_name = unwrap_optional(&opt.name)?;
                if inner_name != "None" {
                    let inner = ScreenType::new(inner_name, opt.args);
                    let fallback = expr_type(&args[1], scope, ctx, Some(&inner));
                    if matches_type(&inner, fallback.as_ref(), &args[1], ctx) {
                        return Some(inner);
                    }
                }
                return None;
            }
            if func == "abs" && args.len() == 1 {
                let operand = expr_type(&args[0], scope, ctx, expected)?;
                if is_numeric_type(&operand.name) {
                    return Some(operand);
                }
            }
            None
        }
        _ => None,
    }
}

fn check_forbidden_and_pure(
    screen: &ScreenDecl,
    expr: &Expr,
    ctx: &SysCtx<'_>,
    context: &str,
    pure: bool,
) -> Result<(), ScreenEmitError> {
    match expr {
        Expr::Patch { .. } => Err(screen_err(
            screen,
            screen.span,
            "database and fabric calls are forbidden in screen expressions".to_string(),
            Some("Use state and handler inputs, or send a declared contract or query."),
            "LXU104",
        )),
        Expr::Call(func, args) => {
            let root = func.split('.').next().unwrap_or("");
            if root == "Db" || ctx.fabrics.contains(root) || ctx.forge_joints.contains(root) {
                return Err(screen_err(
                    screen,
                    screen.span,
                    "database and fabric calls are forbidden in screen expressions".to_string(),
                    Some("Use state and handler inputs, or send a declared contract or query."),
                    "LXU104",
                ));
            }
            if pure && func == "UUID.generate" {
                return Err(screen_err(
                    screen,
                    screen.span,
                    format!("{context} must be pure"),
                    Some("Generate UUIDs in state initializers or handlers."),
                    "LXU105",
                ));
            }
            for a in args {
                check_forbidden_and_pure(screen, a, ctx, context, pure)?;
            }
            Ok(())
        }
        Expr::Unary(_, inner) | Expr::Field(inner, _) => {
            check_forbidden_and_pure(screen, inner, ctx, context, pure)
        }
        Expr::Binary(l, _, r) | Expr::Index(l, r) => {
            check_forbidden_and_pure(screen, l, ctx, context, pure)?;
            check_forbidden_and_pure(screen, r, ctx, context, pure)
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            check_forbidden_and_pure(screen, condition, ctx, context, pure)?;
            check_forbidden_and_pure(screen, then_expr, ctx, context, pure)?;
            check_forbidden_and_pure(screen, else_expr, ctx, context, pure)
        }
        Expr::Quantifier { collection, body, .. } => {
            check_forbidden_and_pure(screen, collection, ctx, context, pure)?;
            check_forbidden_and_pure(screen, body, ctx, context, pure)
        }
        Expr::Comprehension {
            expr: body,
            collection,
            filter,
            ..
        } => {
            check_forbidden_and_pure(screen, body, ctx, context, pure)?;
            check_forbidden_and_pure(screen, collection, ctx, context, pure)?;
            if let Some(f) = filter {
                check_forbidden_and_pure(screen, f, ctx, context, pure)?;
            }
            Ok(())
        }
        Expr::Match { expr: subject, arms } => {
            check_forbidden_and_pure(screen, subject, ctx, context, pure)?;
            for arm in arms {
                if let Some(ref g) = arm.guard {
                    check_forbidden_and_pure(screen, g, ctx, context, pure)?;
                }
                check_forbidden_and_pure(screen, &arm.body, ctx, context, pure)?;
            }
            Ok(())
        }
        _ => Ok(()),
    }
}

fn check_expr(
    screen: &ScreenDecl,
    expr: &Expr,
    scope: &BTreeMap<String, ScreenType>,
    expected: &ScreenType,
    ctx: &SysCtx<'_>,
    context: &str,
    pure: bool,
) -> Result<(), ScreenEmitError> {
    check_forbidden_and_pure(screen, expr, ctx, context, pure)?;
    let actual = expr_type(expr, scope, ctx, Some(expected));
    if !matches_type(expected, actual.as_ref(), expr, ctx) {
        let got = actual
            .as_ref()
            .map(|t| t.name.as_str())
            .unwrap_or("an ill-typed expression");
        return Err(screen_err(
            screen,
            screen.span,
            format!("{context} expects {}, got {got}", expected.name),
            Some("Check the expression names, enum values, and operand types."),
            "LXU105",
        ));
    }
    Ok(())
}

fn collect_name_refs(expr: &Expr, out: &mut BTreeSet<String>) {
    match expr {
        Expr::Name(n) => {
            out.insert(n.clone());
        }
        Expr::Unary(_, inner) | Expr::Field(inner, _) => collect_name_refs(inner, out),
        Expr::Binary(l, _, r) | Expr::Index(l, r) => {
            collect_name_refs(l, out);
            collect_name_refs(r, out);
        }
        Expr::Call(_, args) => {
            for a in args {
                collect_name_refs(a, out);
            }
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            collect_name_refs(condition, out);
            collect_name_refs(then_expr, out);
            collect_name_refs(else_expr, out);
        }
        Expr::Quantifier { collection, body, .. } => {
            collect_name_refs(collection, out);
            collect_name_refs(body, out);
        }
        Expr::Comprehension {
            expr: body,
            collection,
            filter,
            ..
        } => {
            collect_name_refs(body, out);
            collect_name_refs(collection, out);
            if let Some(f) = filter {
                collect_name_refs(f, out);
            }
        }
        Expr::Match { expr: subject, arms } => {
            collect_name_refs(subject, out);
            for arm in arms {
                if let Some(ref g) = arm.guard {
                    collect_name_refs(g, out);
                }
                collect_name_refs(&arm.body, out);
            }
        }
        _ => {}
    }
}

fn detect_derive_cycle(
    deps: &BTreeMap<String, BTreeSet<String>>,
) -> Option<Vec<String>> {
    // 0 = unvisited, 1 = visiting, 2 = done
    let mut state: BTreeMap<&str, u8> = BTreeMap::new();
    let mut stack: Vec<String> = Vec::new();
    fn dfs<'a>(
        node: &'a str,
        deps: &'a BTreeMap<String, BTreeSet<String>>,
        state: &mut BTreeMap<&'a str, u8>,
        stack: &mut Vec<String>,
    ) -> Option<Vec<String>> {
        state.insert(node, 1);
        stack.push(node.to_string());
        if let Some(children) = deps.get(node) {
            for ch in children {
                match state.get(ch.as_str()).copied().unwrap_or(0) {
                    1 => {
                        let start = stack.iter().position(|s| s == ch).unwrap_or(0);
                        let mut cycle = stack[start..].to_vec();
                        cycle.push(ch.clone());
                        return Some(cycle);
                    }
                    0 => {
                        if let Some(c) = dfs(ch.as_str(), deps, state, stack) {
                            return Some(c);
                        }
                    }
                    _ => {}
                }
            }
        }
        stack.pop();
        state.insert(node, 2);
        None
    }
    for key in deps.keys() {
        if state.get(key.as_str()).copied().unwrap_or(0) == 0 {
            if let Some(c) = dfs(key.as_str(), deps, &mut state, &mut stack) {
                return Some(c);
            }
        }
    }
    None
}

fn check_scope(screen: &ScreenDecl) -> Result<(), ScreenEmitError> {
    if screen.scopes.len() > 1 {
        return Err(screen_err(
            screen,
            screen.scopes[1].span,
            "duplicate scope declaration".to_string(),
            None,
            "LXU107",
        ));
    }
    if let Some(sc) = screen.scopes.first() {
        if !screen.state.iter().any(|v| v.name == sc.field && !v.scoped) {
            return Err(screen_err(
                screen,
                sc.span,
                format!("scope '{}' must name a non-scoped state field", sc.field),
                None,
                "LXU107",
            ));
        }
    } else {
        for v in &screen.state {
            if v.scoped {
                return Err(screen_err(
                    screen,
                    v.span,
                    format!("scoped state '{}' requires a scope declaration", v.name),
                    None,
                    "LXU107",
                ));
            }
        }
    }
    Ok(())
}

fn check_value_scope(
    screen: &ScreenDecl,
    ctx: &SysCtx<'_>,
) -> Result<(BTreeMap<String, ScreenType>, BTreeMap<String, ScreenType>), ScreenEmitError> {
    let mut scope: BTreeMap<String, ScreenType> = BTreeMap::new();
    for val in screen.state.iter().chain(screen.derives.iter()) {
        let ty = value_type(val);
        let base = unwrap_optional(&ty.name).unwrap_or(&ty.name);
        if scope.contains_key(&val.name) {
            return Err(screen_err(
                screen,
                val.span,
                format!("duplicate value '{}'", val.name),
                Some("Give each state field and derive a unique name."),
                "LXU105",
            ));
        }
        if base == "Enum" {
            let uniq: BTreeSet<&str> = ty.args.iter().map(String::as_str).collect();
            if ty.args.is_empty() || uniq.len() != ty.args.len() {
                return Err(screen_err(
                    screen,
                    val.span,
                    format!("invalid Enum type for '{}'", val.name),
                    Some("Declare distinct enum values."),
                    "LXU105",
                ));
            }
        }
        scope.insert(val.name.clone(), ty);
    }

    let mut state: BTreeMap<String, ScreenType> = BTreeMap::new();
    for val in &screen.state {
        let ty = scope[&val.name].clone();
        if let Some((ref entity, ref field)) = val.mirrors {
            let Some(ent) = ctx.entities.get(entity.as_str()) else {
                return Err(screen_err(
                    screen,
                    val.span,
                    format!("unknown mirrored entity '{entity}'"),
                    None,
                    "LXU106",
                ));
            };
            let Some(declared) = ent.fields.iter().find(|f| f.name == *field) else {
                return Err(screen_err(
                    screen,
                    val.span,
                    format!("unknown mirrored field {entity}.{field}"),
                    None,
                    "LXU106",
                ));
            };
            if decl_type(&declared.type_name, &declared.type_args) != ty {
                return Err(screen_err(
                    screen,
                    val.span,
                    format!("state '{}' must match the type of {entity}.{field}", val.name),
                    None,
                    "LXU106",
                ));
            }
        }
        let base = unwrap_optional(&ty.name).unwrap_or(&ty.name);
        if !matches!(
            base,
            "Bool" | "Int" | "Quantity" | "Currency" | "Enum" | "UUID" | "String" | "Text"
        ) {
            return Err(screen_err(
                screen,
                val.span,
                format!("unsupported type for '{}': {}", val.name, ty.name),
                Some("Use Bool, Int, Quantity, Currency, Enum, UUID, String, Text, or Optional<...>."),
                "LXU105",
            ));
        }
        check_expr(
            screen,
            &val.expression,
            &state,
            &ty,
            ctx,
            &format!("initializer for {}", val.name),
            false,
        )?;
        state.insert(val.name.clone(), ty);
    }

    let derive_names: BTreeSet<&str> = screen.derives.iter().map(|d| d.name.as_str()).collect();
    let mut deps: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
    for val in &screen.derives {
        check_expr(
            screen,
            &val.expression,
            &scope,
            &scope[&val.name],
            ctx,
            &format!("derive {}", val.name),
            true,
        )?;
        let mut refs = BTreeSet::new();
        collect_name_refs(&val.expression, &mut refs);
        let d_refs: BTreeSet<String> = refs
            .into_iter()
            .filter(|r| derive_names.contains(r.as_str()))
            .collect();
        deps.insert(val.name.clone(), d_refs);
    }
    if let Some(cycle) = detect_derive_cycle(&deps) {
        return Err(screen_err(
            screen,
            screen.span,
            format!("derive cycle: {}", cycle.join(" -> ")),
            Some("Remove the circular reference between derives."),
            "LXU105",
        ));
    }

    let mut seen_inv = BTreeSet::new();
    let bool_t = ScreenType::bool_t();
    for inv in &screen.invariants {
        if !seen_inv.insert(inv.name.as_str()) {
            return Err(screen_err(
                screen,
                inv.span,
                format!("duplicate invariant '{}'", inv.name),
                Some("Give each invariant a unique name."),
                "LXU105",
            ));
        }
        check_expr(
            screen,
            &inv.expr,
            &scope,
            &bool_t,
            ctx,
            &format!("invariant {}", inv.name),
            true,
        )?;
    }
    Ok((state, scope))
}

fn check_collections(
    screen: &ScreenDecl,
    scope: &BTreeMap<String, ScreenType>,
    ctx: &SysCtx<'_>,
) -> Result<BTreeSet<String>, ScreenEmitError> {
    let mut collections = BTreeSet::new();
    for col in &screen.collections {
        if !ctx.all_user_types.contains(col.item_type.as_str()) {
            return Err(screen_err(
                screen,
                col.span,
                format!("unknown collection item type '{}'", col.item_type),
                None,
                "LXU108",
            ));
        }
        if scope.contains_key(&col.name) || collections.contains(&col.name) {
            return Err(screen_err(
                screen,
                col.span,
                format!("duplicate value '{}'", col.name),
                Some("Give each state field, derive, and collection a unique name."),
                "LXU105",
            ));
        }
        collections.insert(col.name.clone());
    }
    Ok(collections)
}

fn check_route(
    screen: &ScreenDecl,
    state: &BTreeMap<String, ScreenType>,
) -> Result<Option<ScreenType>, ScreenEmitError> {
    let Some(route) = screen.routes.first() else {
        return Ok(None);
    };
    if screen.routes.len() > 1 {
        return Err(screen_err(
            screen,
            screen.routes[1].span,
            "more than one route".to_string(),
            Some("Declare a single route for the screen."),
            "LXU105",
        ));
    }
    let Some(enum_ty) = state.get(&route.field) else {
        return Err(screen_err(
            screen,
            route.span,
            format!("route field '{}' is not Enum state", route.field),
            Some("Use the name of an Enum state field."),
            "LXU105",
        ));
    };
    if enum_ty.name != "Enum" {
        return Err(screen_err(
            screen,
            route.span,
            format!("route field '{}' is not Enum state", route.field),
            Some("Use the name of an Enum state field."),
            "LXU105",
        ));
    }
    let arm_set: BTreeSet<&str> = route.arms.iter().map(|(n, _)| n.as_str()).collect();
    let enum_set: BTreeSet<&str> = enum_ty.args.iter().map(String::as_str).collect();
    if route.arms.len() != enum_ty.args.len() || arm_set != enum_set {
        return Err(screen_err(
            screen,
            route.span,
            format!(
                "route for '{}' must cover {} exactly once",
                route.field,
                enum_ty.args.join(", ")
            ),
            Some("Add missing enum values and remove extra or duplicate arms."),
            "LXU105",
        ));
    }
    Ok(Some(enum_ty.clone()))
}

fn check_block(
    screen: &ScreenDecl,
    body: &[ScreenStmt],
    scope: &BTreeMap<String, ScreenType>,
    state: &BTreeMap<String, ScreenType>,
    collections: &BTreeSet<String>,
    ctx: &SysCtx<'_>,
    sends: &mut BTreeMap<String, Span>,
) -> Result<(), ScreenEmitError> {
    let bool_t = ScreenType::bool_t();
    for stmt in body {
        match stmt {
            ScreenStmt::Assign {
                target, value, span, ..
            } => {
                if collections.contains(target) {
                    return Err(screen_err(
                        screen,
                        *span,
                        format!("cannot assign to collection '{target}'"),
                        None,
                        "LXU108",
                    ));
                }
                let Some(expected) = state.get(target) else {
                    return Err(screen_err(
                        screen,
                        *span,
                        format!("cannot assign to '{target}'"),
                        Some("Assign to a declared state field."),
                        "LXU105",
                    ));
                };
                check_expr(
                    screen,
                    value,
                    scope,
                    expected,
                    ctx,
                    &format!("assignment to {target}"),
                    false,
                )?;
            }
            ScreenStmt::Ensure { condition, .. } => {
                check_expr(screen, condition, scope, &bool_t, ctx, "handler condition", false)?;
            }
            ScreenStmt::If {
                condition,
                then_body,
                else_body,
                ..
            } => {
                check_expr(screen, condition, scope, &bool_t, ctx, "handler condition", false)?;
                check_block(screen, then_body, scope, state, collections, ctx, sends)?;
                check_block(screen, else_body, scope, state, collections, ctx, sends)?;
            }
            ScreenStmt::Send { target, args, span } => {
                let Some(tgt) = ctx.targets.get(target.as_str()) else {
                    return Err(screen_err(
                        screen,
                        *span,
                        format!("unknown send target '{target}'"),
                        Some("Name a declared contract or query."),
                        "LXU105",
                    ));
                };
                let client_params: Vec<&Param> = tgt
                    .params()
                    .iter()
                    .filter(|p| !ctx.principals.contains(p.type_name.as_str()))
                    .collect();
                let mut arg_map: BTreeMap<&str, &Expr> = BTreeMap::new();
                for (an, ae) in args {
                    arg_map.insert(an.as_str(), ae);
                }
                let param_names: BTreeSet<&str> =
                    client_params.iter().map(|p| p.name.as_str()).collect();
                let arg_names: BTreeSet<&str> = arg_map.keys().copied().collect();
                if arg_map.len() != args.len() || arg_names != param_names {
                    let expected_list: Vec<String> = client_params
                        .iter()
                        .map(|p| format!("'{}'", p.name))
                        .collect();
                    return Err(screen_err(
                        screen,
                        *span,
                        format!("send {target} expects arguments [{}]", expected_list.join(", ")),
                        Some("Pass each declared parameter exactly once as name: value."),
                        "LXU105",
                    ));
                }
                for param in client_params {
                    let pt = param_type(param);
                    check_expr(
                        screen,
                        arg_map[param.name.as_str()],
                        scope,
                        &pt,
                        ctx,
                        &format!("send {target} argument {}", param.name),
                        false,
                    )?;
                }
                sends.entry(target.clone()).or_insert(*span);
            }
        }
    }
    Ok(())
}

/// Validate all screens in a system (`LXU101`-`LXU108`).
pub fn resolve_screens(system: &System) -> Result<(), ScreenEmitError> {
    let ctx = SysCtx::new(system);
    let mut screen_names = BTreeSet::new();
    for screen in &system.screens {
        if !screen_names.insert(screen.name.as_str()) {
            return Err(screen_err(
                screen,
                screen.span,
                format!("duplicate screen '{}'", screen.name),
                Some("Give each screen in the system a unique name."),
                "LXU105",
            ));
        }
        let Some(stitch) = ctx.stitches.get(screen.stitch.as_str()) else {
            return Err(screen_err(
                screen,
                screen.span,
                format!("unknown stitch '{}'", screen.stitch),
                Some("Name a declared stitch after via."),
                "LXU101",
            ));
        };
        let items: BTreeMap<&str, &[Param]> = stitch
            .items
            .iter()
            .map(|(n, ps)| (n.as_str(), ps.as_slice()))
            .collect();
        check_scope(screen)?;
        let (state, scope) = check_value_scope(screen, &ctx)?;
        let collections = check_collections(screen, &scope, &ctx)?;
        let route_type = check_route(screen, &state)?;
        let mut seen_handlers: BTreeSet<(&str, &str)> = BTreeSet::new();
        let mut sends: BTreeMap<String, Span> = BTreeMap::new();
        for handler in &screen.handlers {
            let kind = handler.kind.as_str();
            let name = handler.name.as_str();
            if kind == "stitch" && !items.contains_key(name) {
                return Err(screen_err(
                    screen,
                    handler.span,
                    format!("unknown stitch item '{name}'"),
                    Some("Use an item declared by the bound stitch."),
                    "LXU102",
                ));
            }
            if !seen_handlers.insert((kind, name)) {
                let code = match kind {
                    "stitch" | "accept" => "LXU101_OR_103",
                    "reject" => "LXU103",
                    _ => "LXU105",
                };
                let actual_code = if kind == "stitch" {
                    "LXU101"
                } else if kind == "accept" || kind == "reject" {
                    "LXU103"
                } else {
                    code
                };
                return Err(screen_err(
                    screen,
                    handler.span,
                    format!("duplicate {kind} handler for '{name}'"),
                    Some("Keep exactly one handler for this event."),
                    actual_code,
                ));
            }
            let param_types: Vec<ScreenType> = if kind == "stitch" {
                let types: Vec<ScreenType> =
                    items[name].iter().map(param_type).collect();
                if types.len() != handler.params.len() {
                    return Err(screen_err(
                        screen,
                        handler.span,
                        format!("handler for '{name}' expects {} parameters", types.len()),
                        Some("Match the bound stitch item's parameter count."),
                        "LXU101",
                    ));
                }
                types
            } else if kind == "navigate" {
                let Some(ref rt) = route_type else {
                    return Err(screen_err(
                        screen,
                        handler.span,
                        "on navigate requires a route".to_string(),
                        Some("Declare an Enum route for this screen."),
                        "LXU105",
                    ));
                };
                vec![rt.clone()]
            } else {
                let Some(tgt) = ctx.targets.get(name) else {
                    return Err(screen_err(
                        screen,
                        handler.span,
                        format!("unknown {kind} target '{name}'"),
                        Some("Name a declared contract or query."),
                        "LXU105",
                    ));
                };
                if kind == "reject" {
                    vec![ScreenType::string_t()]
                } else {
                    vec![tgt.accept_type()]
                }
            };
            let uniq_params: BTreeSet<&str> =
                handler.params.iter().map(String::as_str).collect();
            if uniq_params.len() != handler.params.len() {
                return Err(screen_err(
                    screen,
                    handler.span,
                    "duplicate handler parameters".to_string(),
                    Some("Give each parameter a distinct name."),
                    "LXU105",
                ));
            }
            let mut local = scope.clone();
            for (pname, pt) in handler.params.iter().zip(param_types.into_iter()) {
                local.insert(pname.clone(), pt);
            }
            check_block(screen, &handler.body, &local, &state, &collections, &ctx, &mut sends)?;
        }
        let mut missing: Vec<&str> = items
            .keys()
            .copied()
            .filter(|n| !seen_handlers.contains(&("stitch", *n)))
            .collect();
        missing.sort();
        if !missing.is_empty() {
            return Err(screen_err(
                screen,
                screen.span,
                format!("missing handlers for {}", missing.join(", ")),
                Some("Add one on Item(...) handler for each item of the bound stitch."),
                "LXU101",
            ));
        }
        for (name, span) in sends {
            let mut missing_kinds = Vec::new();
            for kind in ["accept", "reject"] {
                if !seen_handlers.contains(&(kind, name.as_str())) {
                    missing_kinds.push(kind);
                }
            }
            if !missing_kinds.is_empty() {
                return Err(screen_err(
                    screen,
                    span,
                    format!(
                        "send {name} is missing {} handlers",
                        missing_kinds.join(" and ")
                    ),
                    Some(&format!(
                        "Declare on accept {name}() and on reject {name}(code)."
                    )),
                    "LXU103",
                ));
            }
        }
    }
    Ok(())
}

// ---------- TypeScript code emission (matches `src/skylang/screen_emitter.py`) ----------

fn json_quote(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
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

fn ts_type(type_name: &str, refinement_bases: &BTreeMap<String, String>) -> String {
    if let Some(base) = refinement_bases.get(type_name) {
        return ts_type(base, refinement_bases);
    }
    if let Some(opt_inner) = unwrap_optional(type_name) {
        return format!("{} | null", ts_type(opt_inner, refinement_bases));
    }
    if let Some((elem_t, _)) = unwrap_list(type_name) {
        return format!("Array<{}>", ts_type(elem_t, refinement_bases));
    }
    if let Some((_, vt, _)) = unwrap_map(type_name) {
        return format!("Record<string, {}>", ts_type(vt, refinement_bases));
    }
    if unwrap_ref(type_name).is_some() {
        return "string".to_string();
    }
    match type_name {
        "Int" | "Quantity" | "Currency" | "Timestamp" => "number".to_string(),
        "Bool" => "boolean".to_string(),
        "UUID" | "String" | "Text" | "Email" | "Enum" => "string".to_string(),
        other => other.to_string(),
    }
}

fn qualify_sdk_types(rendered: &str, user_types: &BTreeSet<&str>) -> String {
    let mut out = String::with_capacity(rendered.len() + 8);
    let chars: Vec<char> = rendered.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        if chars[i].is_alphanumeric() || chars[i] == '_' {
            let start = i;
            while i < chars.len() && (chars[i].is_alphanumeric() || chars[i] == '_') {
                i += 1;
            }
            let word: String = chars[start..i].iter().collect();
            if user_types.contains(word.as_str()) {
                out.push_str("SDK.");
            }
            out.push_str(&word);
        } else {
            out.push(chars[i]);
            i += 1;
        }
    }
    out
}

fn screen_ts_type(ty: &ScreenType, ctx: &SysCtx<'_>) -> String {
    if let Some(inner) = unwrap_optional(&ty.name) {
        if inner == "None" {
            return "null".to_string();
        }
        let inner_ty = ScreenType::new(inner, ty.args.clone());
        return format!("{} | null", screen_ts_type(&inner_ty, ctx));
    }
    if ty.name == "Enum" && !ty.args.is_empty() {
        return ty
            .args
            .iter()
            .map(|a| json_quote(a))
            .collect::<Vec<_>>()
            .join(" | ");
    }
    let rendered = ts_type(&ty.name, &ctx.refinement_bases);
    qualify_sdk_types(&rendered, &ctx.all_user_types)
}

fn emit_expr(
    expr: &Expr,
    names: &BTreeMap<String, String>,
    scope: &BTreeMap<String, ScreenType>,
    ctx: &SysCtx<'_>,
    uuid: &str,
) -> String {
    match expr {
        Expr::Name(n) => names
            .get(n)
            .cloned()
            .unwrap_or_else(|| json_quote(n)),
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::NullLit => "null".to_string(),
        Expr::StrLit(s) => json_quote(s),
        Expr::IntLit(i) => i.to_string(),
        Expr::DecimalLit(d) => decimal_to_minor_units(d).to_string(),
        Expr::Unary(op, inner) => {
            let nop = norm_op(op);
            let inner_s = emit_expr(inner, names, scope, ctx, uuid);
            if nop == "-" {
                format!("(-{inner_s})")
            } else {
                format!("(!{inner_s})")
            }
        }
        Expr::Field(target, field) => {
            let t_s = emit_expr(target, names, scope, ctx, uuid);
            let ty = expr_type(target, scope, ctx, None);
            if let Some(ref t) = ty {
                if unwrap_optional(&t.name).is_none() {
                    let f_key = if ctx.entities.contains_key(t.name.as_str()) {
                        snake_col(field)
                    } else {
                        field.clone()
                    };
                    return format!("({t_s})[{}]", json_quote(&f_key));
                }
            }
            match field.as_str() {
                "isSome" => format!("({t_s} != null)"),
                "isNone" => format!("({t_s} == null)"),
                "unwrap" => format!("unwrapOptional({t_s})"),
                _ => format!("{t_s}.{field}"),
            }
        }
        Expr::Call(func, args) => {
            if func == "UUID.generate" {
                return uuid.to_string();
            }
            let rendered_args: Vec<String> = args
                .iter()
                .map(|a| emit_expr(a, names, scope, ctx, uuid))
                .collect();
            if func == "unwrapOr" {
                return format!("unwrapOr({})", rendered_args.join(", "));
            }
            if func == "some" && rendered_args.len() == 1 {
                return rendered_args[0].clone();
            }
            if func == "abs" && rendered_args.len() == 1 {
                return format!("Math.abs({})", rendered_args[0]);
            }
            format!("{func}({})", rendered_args.join(", "))
        }
        Expr::Binary(left, op, right) => {
            let nop = norm_op(op);
            let l_s = emit_expr(left, names, scope, ctx, uuid);
            let r_s = emit_expr(right, names, scope, ctx, uuid);
            if nop == "==" {
                return format!("equal({l_s}, {r_s})");
            }
            if nop == "!=" {
                return format!("!equal({l_s}, {r_s})");
            }
            if nop == "==>" {
                return format!("((!({l_s})) || ({r_s}))");
            }
            let rendered = format!("({l_s} {nop} {r_s})");
            if nop == "/" {
                format!("Math.trunc{rendered}")
            } else {
                rendered
            }
        }
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => {
            let c_s = emit_expr(condition, names, scope, ctx, uuid);
            let t_s = emit_expr(then_expr, names, scope, ctx, uuid);
            let e_s = emit_expr(else_expr, names, scope, ctx, uuid);
            format!("(({c_s}) ? ({t_s}) : ({e_s}))")
        }
        _ => expr.to_source(),
    }
}

fn emit_stmts(
    body: &[ScreenStmt],
    names: &BTreeMap<String, String>,
    scope: &BTreeMap<String, ScreenType>,
    ctx: &SysCtx<'_>,
    principal_params: &BTreeMap<String, String>,
    indent: &str,
) -> Vec<String> {
    let mut lines = Vec::new();
    for stmt in body {
        match stmt {
            ScreenStmt::Assign { target, value, .. } => {
                let v = emit_expr(value, names, scope, ctx, "(yield)");
                lines.push(format!("{indent}draft[{}] = {v};", json_quote(target)));
            }
            ScreenStmt::Ensure {
                condition, reject, ..
            } => {
                let c = emit_expr(condition, names, scope, ctx, "(yield)");
                lines.push(format!(
                    "{indent}if (!({c})) return {{ refusal: {} }};",
                    json_quote(reject)
                ));
            }
            ScreenStmt::If {
                condition,
                then_body,
                else_body,
                ..
            } => {
                let c = emit_expr(condition, names, scope, ctx, "(yield)");
                lines.push(format!("{indent}if ({c}) {{"));
                let inner_indent = format!("{indent}  ");
                lines.extend(emit_stmts(
                    then_body,
                    names,
                    scope,
                    ctx,
                    principal_params,
                    &inner_indent,
                ));
                if !else_body.is_empty() {
                    lines.push(format!("{indent}}} else {{"));
                    lines.extend(emit_stmts(
                        else_body,
                        names,
                        scope,
                        ctx,
                        principal_params,
                        &inner_indent,
                    ));
                }
                lines.push(format!("{indent}}}"));
            }
            ScreenStmt::Send { target, args, .. } => {
                let rendered_args: Vec<String> = args
                    .iter()
                    .map(|(n, e)| {
                        format!(
                            "[{}]: {}",
                            json_quote(n),
                            emit_expr(e, names, scope, ctx, "(yield)")
                        )
                    })
                    .collect();
                let arg_str = rendered_args.join(", ");
                if let Some(principal) = principal_params.get(target) {
                    lines.push(format!("{indent}{{"));
                    lines.push(format!(
                        "{indent}  const {{ [{}]: _principal, ...input }} = {{ {arg_str} }};",
                        json_quote(principal)
                    ));
                    lines.push(format!(
                        "{indent}  effects.push({{ target: {}, input }});",
                        json_quote(target)
                    ));
                    lines.push(format!("{indent}}}"));
                } else {
                    lines.push(format!(
                        "{indent}effects.push({{ target: {}, input: {{ {arg_str} }} }});",
                        json_quote(target)
                    ));
                }
            }
        }
    }
    lines
}

fn collect_sends_from_stmts(stmts: &[ScreenStmt], out: &mut BTreeSet<String>) {
    for st in stmts {
        match st {
            ScreenStmt::Send { target, .. } => {
                out.insert(target.clone());
            }
            ScreenStmt::If {
                then_body,
                else_body,
                ..
            } => {
                collect_sends_from_stmts(then_body, out);
                collect_sends_from_stmts(else_body, out);
            }
            _ => {}
        }
    }
}

fn collect_sends(handlers: &[ScreenHandler]) -> Vec<String> {
    let mut set = BTreeSet::new();
    for h in handlers {
        collect_sends_from_stmts(&h.body, &mut set);
    }
    set.into_iter().collect()
}

fn ts_union(name: &str, arms: &[String], export: bool) -> String {
    let prefix = if export { "export " } else { "" };
    if arms.is_empty() {
        format!("{prefix}type {name} = never;")
    } else {
        format!("{prefix}type {name} =\n  | {};", arms.join("\n  | "))
    }
}

fn lower_first(s: &str) -> String {
    let mut chars = s.chars();
    match chars.next() {
        Some(c) => {
            let mut out = String::new();
            for lc in c.to_lowercase() {
                out.push(lc);
            }
            out.push_str(chars.as_str());
            out
        }
        None => String::new(),
    }
}

fn emit_core(screen: &ScreenDecl, ctx: &SysCtx<'_>) -> String {
    let stitch = ctx.stitches[screen.stitch.as_str()];
    let items: BTreeMap<&str, &[Param]> = stitch
        .items
        .iter()
        .map(|(n, ps)| (n.as_str(), ps.as_slice()))
        .collect();
    let route = screen.routes.first();
    let scope_field = screen.scopes.first().map(|s| json_quote(&s.field));
    let scope_type = scope_field
        .as_ref()
        .map(|sf| format!("State[{sf}]"))
        .unwrap_or_else(|| "undefined".to_string());

    let mut state: BTreeMap<String, ScreenType> = BTreeMap::new();
    for v in &screen.state {
        state.insert(v.name.clone(), value_type(v));
    }
    let mut scope = state.clone();
    for v in &screen.derives {
        scope.insert(v.name.clone(), value_type(v));
    }

    let mut methods: BTreeMap<&str, String> = BTreeMap::new();
    for (name, tgt) in &ctx.targets {
        let m = if tgt.is_workflow() {
            format!("run{name}")
        } else {
            lower_first(name)
        };
        methods.insert(*name, m);
    }
    let sends = collect_sends(&screen.handlers);
    let mut principal_params: BTreeMap<String, String> = BTreeMap::new();
    for (name, tgt) in &ctx.targets {
        if let Some(p) = tgt
            .params()
            .iter()
            .find(|p| ctx.principals.contains(p.type_name.as_str()))
        {
            principal_params.insert((*name).to_string(), p.name.clone());
        }
    }

    let format_fields = |values: &[ScreenValue]| -> String {
        values
            .iter()
            .map(|v| format!("  {}: {};", json_quote(&v.name), screen_ts_type(&value_type(v), ctx)))
            .collect::<Vec<_>>()
            .join("\n")
    };

    let format_event = |name: &str, params: &[(&str, ScreenType)]| -> String {
        let mut s = format!("{{ type: {};", json_quote(name));
        for (k, ty) in params {
            s.push_str(&format!(" {}: {};", json_quote(k), screen_ts_type(ty, ctx)));
        }
        s.push_str(" }");
        s
    };

    let events: Vec<String> = stitch
        .items
        .iter()
        .map(|(iname, iparams)| {
            let ps: Vec<(&str, ScreenType)> = iparams
                .iter()
                .map(|p| (p.name.as_str(), param_type(p)))
                .collect();
            format_event(iname, &ps)
        })
        .collect();
    let public_event = if route.is_some() {
        "StitchEvent | NavigateEvent"
    } else {
        "StitchEvent"
    };

    let mut completions = Vec::new();
    let mut effects = Vec::new();
    let mut perform = Vec::new();
    for name in &sends {
        let tgt = ctx.targets[name.as_str()];
        let method = &methods[name.as_str()];
        let (result, result_type) = if tgt.has_outcomes() {
            (
                "result.result",
                format!("Awaited<ReturnType<ScreenClient[\"{method}\"]>>[\"result\"]"),
            )
        } else {
            (
                "result",
                format!("Awaited<ReturnType<ScreenClient[\"{method}\"]>>"),
            )
        };
        completions.push(format!("{{ type: \"accept {name}\"; value: {result_type} }}"));
        completions.push(format_event(&format!("reject {name}"), &[("code", ScreenType::string_t())]));
        effects.push(format!(
            "{{ target: {}; input: Parameters<ScreenClient[\"{method}\"]>[0] }}",
            json_quote(name)
        ));
        let call_expr = if tgt.is_workflow() {
            format!("client.{method}({{ ...effect.input, runId: crypto.randomUUID() }})")
        } else {
            format!("client.{method}(effect.input, {{ idempotencyKey: crypto.randomUUID() }})")
        };
        perform.push(format!("      case {}:", json_quote(name)));
        perform.push("        event = await Promise.resolve()".to_string());
        perform.push(format!("          .then(() => {call_expr})"));
        perform.push("          .then(".to_string());
        perform.push(format!(
            "            (result) => ({{ type: \"accept {name}\", value: {result} }}),"
        ));
        perform.push(format!(
            "            (error: unknown) => ({{ type: \"reject {name}\", code: rejectCode(error) }}),"
        ));
        perform.push("          );".to_string());
        perform.push("        break;".to_string());
    }

    let method_keys = if sends.is_empty() {
        "never".to_string()
    } else {
        sends
            .iter()
            .map(|n| json_quote(&methods[n.as_str()]))
            .collect::<Vec<_>>()
            .join(" | ")
    };
    let mut state_lines = vec![format_fields(&screen.state)];
    for col in &screen.collections {
        state_lines.push(format!(
            "  readonly {}: readonly SDK.{}[];",
            json_quote(&col.name),
            col.item_type
        ));
    }
    let mut types = vec![
        format!("export interface State {{\n{}\n}}", state_lines.join("\n")),
        format!("export interface Derived {{\n{}\n}}", format_fields(&screen.derives)),
        format!("export type ScreenClient = Pick<ReturnType<typeof SDK.createClient>, {method_keys}>;"),
        ts_union("StitchEvent", &events, true),
    ];
    if let Some(r) = route {
        let rt = state[&r.field].clone();
        types.push(format!(
            "export type NavigateEvent = {};",
            format_event("navigate", &[("target", rt)])
        ));
    }
    types.push(format!("export type ScreenEvent = {public_event};"));
    types.push(ts_union("Completion", &completions, false));
    types.push(ts_union("Effect", &effects, false));

    let mut init_lines = Vec::new();
    let mut initial_names: BTreeMap<String, String> = BTreeMap::new();
    let mut initial_scope: BTreeMap<String, ScreenType> = BTreeMap::new();
    let state_names: BTreeMap<String, String> = state
        .keys()
        .map(|k| (k.clone(), format!("draft[{}]", json_quote(k))))
        .collect();
    for v in &screen.state {
        let rendered = emit_expr(&v.expression, &initial_names, &initial_scope, ctx, "crypto.randomUUID()");
        init_lines.push(format!("  {} = {rendered};", state_names[&v.name]));
        initial_names.insert(v.name.clone(), state_names[&v.name].clone());
        initial_scope.insert(v.name.clone(), state[&v.name].clone());
    }
    let empty_collections: String = screen
        .collections
        .iter()
        .map(|c| format!(", [{}]: Object.freeze([])", json_quote(&c.name)))
        .collect();

    let derive_names: BTreeMap<String, String> = screen
        .derives
        .iter()
        .enumerate()
        .map(|(idx, v)| (v.name.clone(), format!("derive{idx}")))
        .collect();
    let derive_calls: BTreeMap<String, String> = derive_names
        .iter()
        .map(|(k, fn_name)| (k.clone(), format!("{fn_name}(draft)")))
        .collect();
    let mut names = state_names.clone();
    for (k, v) in &derive_calls {
        names.insert(k.clone(), v.clone());
    }
    let mut derive_fns = Vec::new();
    for v in &screen.derives {
        let rendered = emit_expr(&v.expression, &names, &scope, ctx, "(yield)");
        derive_fns.push(format!(
            "function {}(draft: State): Derived[{}] {{\n  return {rendered};\n}}",
            derive_names[&v.name],
            json_quote(&v.name)
        ));
    }
    let derived_fields = screen
        .derives
        .iter()
        .map(|v| format!("[{}]: {}", json_quote(&v.name), derive_calls[&v.name]))
        .collect::<Vec<_>>()
        .join(", ");

    let monitor = if screen.invariants.is_empty() {
        String::new()
    } else {
        let mut lines = vec!["function assertInvariants(draft: State, trace: string[]) {".to_string()];
        for inv in &screen.invariants {
            let cond = emit_expr(&inv.expr, &names, &scope, ctx, "(yield)");
            let msg = json_quote(&format!(
                "Screen {} invariant {} violated. Event trace: ",
                screen.name, inv.name
            ));
            lines.push(format!(
                "  if (!({cond})) throw new Error({msg} + \"[\" + trace.join(\",\") + \"]\");"
            ));
        }
        lines.push("}".to_string());
        lines.join("\n")
    };

    let sends_set: BTreeSet<&str> = sends.iter().map(String::as_str).collect();
    let mut cases = Vec::new();
    for handler in &screen.handlers {
        let (tag, params): (String, Vec<(&str, ScreenType)>) = match handler.kind.as_str() {
            "stitch" => {
                let ps = items[handler.name.as_str()]
                    .iter()
                    .map(|p| (p.name.as_str(), param_type(p)))
                    .collect();
                (handler.name.clone(), ps)
            }
            "navigate" => {
                let r = route.unwrap();
                ("navigate".to_string(), vec![("target", state[&r.field].clone())])
            }
            kind if sends_set.contains(handler.name.as_str()) => {
                let ps = if kind == "reject" {
                    vec![("code", ScreenType::string_t())]
                } else {
                    vec![("value", ctx.targets[handler.name.as_str()].accept_type())]
                };
                (format!("{kind} {}", handler.name), ps)
            }
            _ => continue,
        };
        let mut local_names = names.clone();
        let mut local_scope = scope.clone();
        for (alias, (key, ty)) in handler.params.iter().zip(params.into_iter()) {
            local_names.insert(alias.clone(), format!("event[{}]", json_quote(key)));
            local_scope.insert(alias.clone(), ty);
        }
        cases.push(format!("    case {}: {{", json_quote(&tag)));
        cases.extend(emit_stmts(
            &handler.body,
            &local_names,
            &local_scope,
            ctx,
            &principal_params,
            "      ",
        ));
        cases.push("      break;".to_string());
        cases.push("    }".to_string());
    }
    let switch = if cases.is_empty() {
        String::new()
    } else {
        format!("  switch (event.type) {{\n{}\n  }}", cases.join("\n"))
    };

    let history_selector = if let Some(ref sf) = scope_field {
        format!("entryKey: (state: Readonly<State>) => {scope_type} | string = (s) => s[{sf}]")
    } else {
        "entryKey?: (state: Readonly<State>) => string".to_string()
    };
    let (route_table, route_read, history) = if let Some(r) = route {
        let arms = r
            .arms
            .iter()
            .map(|(n, h)| format!("[{}]: {}", json_quote(n), json_quote(h)))
            .collect::<Vec<_>>()
            .join(", ");
        let order = r
            .arms
            .iter()
            .map(|(n, _)| json_quote(n))
            .collect::<Vec<_>>()
            .join(", ");
        let scope_setup = if scope_field.is_some() {
            format!(
                "  const scopeKey = {};\n",
                json_quote(&format!("__skylangScope:{}.{}", ctx.system.name, screen.name))
            )
        } else {
            String::new()
        };
        let pushed_state = if scope_field.is_some() {
            "{ [scopeKey]: key }"
        } else {
            "null"
        };
        let check_scope = if scope_field.is_some() {
            CHECK_HISTORY_SCOPE
        } else {
            ""
        };
        let replace_if = if scope_field.is_some() {
            "!hasScope || entry[scopeKey] !== key || "
        } else {
            ""
        };
        let replaced_state = if scope_field.is_some() {
            "{ ...entry, [scopeKey]: key }"
        } else {
            "window.history.state"
        };
        let hist = HISTORY_TEMPLATE
            .replace("$order", &format!("[{order}]"))
            .replace("$selector", &history_selector)
            .replace("$scope_setup", &scope_setup)
            .replace("$pushed_state", pushed_state)
            .replace("$check_scope", check_scope)
            .replace("${replace_if}", replace_if)
            .replace("$replaced_state", replaced_state);
        (
            format!("const routes = {{ {arms} }} as const;"),
            format!("routes[state[{}]]", json_quote(&r.field)),
            hist,
        )
    } else {
        let no_route_selector = if scope_field.is_some() {
            format!(", _{history_selector}")
        } else {
            String::new()
        };
        (
            String::new(),
            "null".to_string(),
            format!(
                "export function bindHistory(_screen: Screen, _window: Window{no_route_selector}): () => void {{\n  return () => {{}};\n}}\n"
            ),
        )
    };

    let effect_runner = if sends.is_empty() {
        String::new()
    } else {
        format!(
            "\n  async function perform(effect: Effect): Promise<void> {{\n    let event: Completion;\n    switch (effect.target) {{\n{}\n    }}\n    pending.set(effect.target, (pending.get(effect.target) ?? 1) - 1);\n    apply(event);\n  }}\n",
            perform.join("\n")
        )
    };

    let mut public_tags: Vec<String> = stitch.items.iter().map(|(n, _)| n.clone()).collect();
    if route.is_some() {
        public_tags.push("navigate".to_string());
    }
    let public_events_json = format!(
        "[{}]",
        public_tags
            .iter()
            .map(|t| json_quote(t))
            .collect::<Vec<_>>()
            .join(", ")
    );

    let (set_collection, collection_method) = if screen.collections.is_empty() {
        (String::new(), String::new())
    } else {
        let cnames = screen
            .collections
            .iter()
            .map(|c| json_quote(&c.name))
            .collect::<Vec<_>>()
            .join(", ");
        let ckeys = screen
            .collections
            .iter()
            .map(|c| json_quote(&c.name))
            .collect::<Vec<_>>()
            .join(" | ");
        let scope_value = scope_field
            .as_ref()
            .map(|sf| format!("state[{sf}]"))
            .unwrap_or_else(|| "undefined".to_string());
        let sc = SET_COLLECTION_TEMPLATE
            .replace("$collection_names", &cnames)
            .replace("$collection_keys", &ckeys)
            .replace("$scope_type", &scope_type)
            .replace("$scope_value", &scope_value);
        (sc, "    setCollection,\n".to_string())
    };
    let scoped_fields: Vec<String> = screen
        .state
        .iter()
        .filter(|v| v.scoped)
        .map(|v| json_quote(&v.name))
        .collect();
    let reset_collections = match (&scope_field, screen.collections.is_empty(), scoped_fields.is_empty()) {
        (Some(sf), _, false) => {
            let scoped_resets: String = scoped_fields
                .iter()
                .map(|f| format!(", [{f}]: reset[{f}]"))
                .collect();
            format!(
                "    if (!(\"refusal\" in result) && result.draft[{sf}] !== state[{sf}]) {{\n      const reset = initialState();\n      result.draft = {{ ...result.draft{scoped_resets}{empty_collections} }};\n    }}\n"
            )
        }
        (Some(sf), false, true) => format!(
            "    if (!(\"refusal\" in result) && result.draft[{sf}] !== state[{sf}]) {{\n      result.draft = {{ ...result.draft{empty_collections} }};\n    }}\n"
        ),
        _ => String::new(),
    };

    let trace_setup = if monitor.is_empty() {
        ""
    } else {
        "  const trace = opts.monitor ? [] as string[] : null;\n  if (trace) assertInvariants(state, trace);"
    };
    let monitor_step = if monitor.is_empty() {
        ""
    } else {
        "    if (trace) {\n      trace.push(JSON.stringify(event));\n      assertInvariants(\"refusal\" in result ? state : result.draft, trace);\n    }"
    };
    let pending_state = if sends.is_empty() {
        ""
    } else {
        "  const pending = new Map<string, number>();"
    };
    let pending = if sends.is_empty() {
        ""
    } else {
        PENDING_BLOCK.trim_matches('\n')
    };
    let notify = if sends.is_empty() {
        "    if (notifyCommit) notify();"
    } else {
        NOTIFY_WITH_EFFECTS.trim_matches('\n')
    };
    let pending_preview = if sends.is_empty() {
        ""
    } else {
        " || [...pending.values()].some(count => count > 0)"
    };

    let store = STORE_TEMPLATE
        .replace("$route_read", &route_read)
        .replace("$effect_runner", &effect_runner)
        .replace("$trace_setup", trace_setup)
        .replace("$monitor_step", monitor_step)
        .replace("$pending_state", pending_state)
        .replace("$pending_preview", pending_preview)
        .replace("$pending", pending)
        .replace("$notify", notify)
        .replace("$public_events", &public_events_json)
        .replace("$set_collection", &set_collection)
        .replace("$collection_method", &collection_method)
        .replace("$reset_collections", &reset_collections);

    let mut sections: Vec<String> = Vec::new();
    sections.push("import type * as SDK from \"../client\";".to_string());
    sections.push(types.join("\n\n"));
    sections.push(EXPRESSION_HELPERS.trim().to_string());
    let mut init_block = vec![
        "function initialState(): State {".to_string(),
        "  const draft: State = Object.create(null);".to_string(),
    ];
    init_block.extend(init_lines);
    init_block.push(format!("  return {{ ...draft{empty_collections} }};"));
    init_block.push("}".to_string());
    sections.push(init_block.join("\n"));
    sections.extend(derive_fns);
    sections.push(format!(
        "function calculate(draft: State): Readonly<Derived> {{\n  return {{ {derived_fields} }};\n}}"
    ));
    sections.push(monitor);
    sections.push(
        [
            "type Reduction = { refusal: string } | { draft: State; effects: Effect[] };",
            "",
            "function* reduce(state: State, event: ScreenEvent | Completion): Generator<void, Reduction, string> {",
            "  const draft = { ...state };",
            "  const effects: Effect[] = [];",
            &switch,
            "  return { draft, effects };",
            "}",
        ]
        .join("\n"),
    );
    sections.push(route_table);
    sections.push(store.trim().to_string());
    sections.push(history);
    sections.join("\n\n")
}

fn emit_hooks_json(screen: &ScreenDecl, stitch: &crate::ast::Stitch) -> String {
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str("  \"data-lx-state\": ");
    push_json_str_list(&mut out, &screen.state.iter().map(|s| s.name.as_str()).collect::<Vec<_>>(), 2);
    out.push_str(",\n");
    out.push_str("  \"data-lx-derive\": ");
    push_json_str_list(&mut out, &screen.derives.iter().map(|s| s.name.as_str()).collect::<Vec<_>>(), 2);
    out.push_str(",\n");
    out.push_str("  \"data-lx-action\": ");
    if stitch.items.is_empty() {
        out.push_str("{}");
    } else {
        out.push_str("{\n");
        for (i, (iname, iparams)) in stitch.items.iter().enumerate() {
            out.push_str("    ");
            out.push_str(&json_quote(iname));
            out.push_str(": ");
            let pnames: Vec<&str> = iparams.iter().map(|p| p.name.as_str()).collect();
            push_json_str_list(&mut out, &pnames, 4);
            if i + 1 < stitch.items.len() {
                out.push(',');
            }
            out.push('\n');
        }
        out.push_str("  }");
    }
    out.push_str("\n}\n");
    out
}

fn push_json_str_list(out: &mut String, items: &[&str], indent: usize) {
    if items.is_empty() {
        out.push_str("[]");
        return;
    }
    out.push_str("[\n");
    let pad = " ".repeat(indent + 2);
    for (i, s) in items.iter().enumerate() {
        out.push_str(&pad);
        out.push_str(&json_quote(s));
        if i + 1 < items.len() {
            out.push(',');
        }
        out.push('\n');
    }
    out.push_str(&" ".repeat(indent));
    out.push(']');
}

/// Resolve and emit `screens/*.ts`, `*.hooks.json`, `react.ts`, and `index.ts`.
pub fn emit_screen_files(system: &System) -> Result<BTreeMap<String, String>, ScreenEmitError> {
    if system.screens.is_empty() {
        return Ok(BTreeMap::new());
    }
    resolve_screens(system)?;
    let ctx = SysCtx::new(system);
    let mut files = BTreeMap::new();
    for screen in &system.screens {
        let stitch = ctx.stitches[screen.stitch.as_str()];
        files.insert(
            format!("screens/{}.ts", screen.name),
            emit_core(screen, &ctx),
        );
        files.insert(
            format!("screens/{}.hooks.json", screen.name),
            emit_hooks_json(screen, stitch),
        );
    }
    files.insert("screens/react.ts".to_string(), REACT_ADAPTER.to_string());
    let mut index = String::new();
    for screen in &system.screens {
        index.push_str(&format!(
            "export * as {} from \"./{}\";\n",
            screen.name, screen.name
        ));
    }
    index.push_str("export { useScreen } from \"./react\";\n");
    files.insert("screens/index.ts".to_string(), index);
    Ok(files)
}

fn ui_ir_type_str(value: &ScreenValue) -> String {
    if value.type_name == "Enum" || value.type_name == "Optional<Enum>" {
        let enum_s = format!("Enum({})", value.type_args.join(","));
        if value.type_name == "Enum" {
            enum_s
        } else {
            format!("Optional<{enum_s}>")
        }
    } else {
        value.type_name.clone()
    }
}

fn ui_ir_value_json(v: &ScreenValue, expr_key: &str) -> skylang_e3::json::JsonValue {
    use skylang_e3::json::JsonValue;
    let mut m = BTreeMap::new();
    m.insert("name".to_string(), JsonValue::Str(v.name.clone()));
    m.insert("type".to_string(), JsonValue::Str(ui_ir_type_str(v)));
    m.insert(expr_key.to_string(), JsonValue::Str(v.expression.to_source()));
    if v.scoped {
        m.insert("scoped".to_string(), JsonValue::Bool(true));
    }
    if let Some((ref ent, ref fld)) = v.mirrors {
        let mut mm = BTreeMap::new();
        mm.insert("entity".to_string(), JsonValue::Str(ent.clone()));
        mm.insert("field".to_string(), JsonValue::Str(fld.clone()));
        m.insert("mirrors".to_string(), JsonValue::Object(mm));
    }
    JsonValue::Object(m)
}

fn ui_ir_body_json(
    stmts: &[ScreenStmt],
    sends: &mut BTreeSet<String>,
) -> skylang_e3::json::JsonValue {
    use skylang_e3::json::JsonValue;
    let mut out = Vec::new();
    for st in stmts {
        let mut m = BTreeMap::new();
        match st {
            ScreenStmt::Assign { target, value, .. } => {
                m.insert("kind".to_string(), JsonValue::Str("assign".to_string()));
                m.insert("target".to_string(), JsonValue::Str(target.clone()));
                m.insert("value".to_string(), JsonValue::Str(value.to_source()));
            }
            ScreenStmt::If {
                condition,
                then_body,
                else_body,
                ..
            } => {
                m.insert("kind".to_string(), JsonValue::Str("if".to_string()));
                m.insert(
                    "condition".to_string(),
                    JsonValue::Str(condition.to_source()),
                );
                m.insert("then".to_string(), ui_ir_body_json(then_body, sends));
                m.insert("else".to_string(), ui_ir_body_json(else_body, sends));
            }
            ScreenStmt::Ensure {
                condition, reject, ..
            } => {
                m.insert("kind".to_string(), JsonValue::Str("ensure".to_string()));
                m.insert(
                    "condition".to_string(),
                    JsonValue::Str(condition.to_source()),
                );
                m.insert("reject".to_string(), JsonValue::Str(reject.clone()));
            }
            ScreenStmt::Send { target, args, .. } => {
                sends.insert(target.clone());
                m.insert("kind".to_string(), JsonValue::Str("send".to_string()));
                m.insert("target".to_string(), JsonValue::Str(target.clone()));
                let mut am = BTreeMap::new();
                for (k, expr) in args {
                    am.insert(k.clone(), JsonValue::Str(expr.to_source()));
                }
                m.insert("args".to_string(), JsonValue::Object(am));
            }
        }
        out.push(JsonValue::Object(m));
    }
    JsonValue::Array(out)
}

fn pretty_json(val: &skylang_e3::json::JsonValue, indent: usize, out: &mut String) {
    use skylang_e3::json::JsonValue;
    match val {
        JsonValue::Null => out.push_str("null"),
        JsonValue::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        JsonValue::Int(i) => out.push_str(&i.to_string()),
        JsonValue::Float(f) => out.push_str(&f.to_string()),
        JsonValue::Str(s) => out.push_str(&json_quote(s)),
        JsonValue::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            let pad = " ".repeat(indent + 2);
            let close_pad = " ".repeat(indent);
            for (i, item) in items.iter().enumerate() {
                out.push_str(&pad);
                pretty_json(item, indent + 2, out);
                if i + 1 < items.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&close_pad);
            out.push(']');
        }
        JsonValue::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            let pad = " ".repeat(indent + 2);
            let close_pad = " ".repeat(indent);
            for (i, (k, v)) in map.iter().enumerate() {
                out.push_str(&pad);
                out.push_str(&json_quote(k));
                out.push_str(": ");
                pretty_json(v, indent + 2, out);
                if i + 1 < map.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&close_pad);
            out.push('}');
        }
    }
}

/// Emit canonical `ui_ir.json` (`skylang.ui_ir.v0.1`) for all screens in `program`.
pub fn emit_ui_ir_json(program: &crate::ast::Program) -> Option<String> {
    use skylang_e3::json::JsonValue;
    let mut systems_sorted: Vec<&System> = program.systems.iter().collect();
    systems_sorted.sort_by(|a, b| a.name.cmp(&b.name));
    let mut screen_entries = Vec::new();
    for sys in systems_sorted {
        let mut screens_sorted: Vec<&ScreenDecl> = sys.screens.iter().collect();
        screens_sorted.sort_by(|a, b| a.name.cmp(&b.name));
        for screen in screens_sorted {
            let mut sends = BTreeSet::new();
            let mut handlers_sorted: Vec<&ScreenHandler> = screen.handlers.iter().collect();
            handlers_sorted.sort_by(|a, b| (&a.kind, &a.name).cmp(&(&b.kind, &b.name)));
            let handlers_json: Vec<JsonValue> = handlers_sorted
                .into_iter()
                .map(|h| {
                    let mut hm = BTreeMap::new();
                    hm.insert("kind".to_string(), JsonValue::Str(h.kind.clone()));
                    hm.insert("name".to_string(), JsonValue::Str(h.name.clone()));
                    hm.insert(
                        "params".to_string(),
                        JsonValue::Array(
                            h.params.iter().map(|p| JsonValue::Str(p.clone())).collect(),
                        ),
                    );
                    hm.insert("body".to_string(), ui_ir_body_json(&h.body, &mut sends));
                    JsonValue::Object(hm)
                })
                .collect();
            let route_json = if let Some(rt) = screen.routes.first() {
                let mut arms_m = BTreeMap::new();
                for (k, v) in &rt.arms {
                    arms_m.insert(k.clone(), JsonValue::Str(v.clone()));
                }
                let mut rm = BTreeMap::new();
                rm.insert("field".to_string(), JsonValue::Str(rt.field.clone()));
                rm.insert("arms".to_string(), JsonValue::Object(arms_m));
                JsonValue::Object(rm)
            } else {
                JsonValue::Null
            };
            let mut entry = BTreeMap::new();
            entry.insert("system".to_string(), JsonValue::Str(sys.name.clone()));
            entry.insert("name".to_string(), JsonValue::Str(screen.name.clone()));
            entry.insert("stitch".to_string(), JsonValue::Str(screen.stitch.clone()));
            entry.insert(
                "state".to_string(),
                JsonValue::Array(
                    screen
                        .state
                        .iter()
                        .map(|v| ui_ir_value_json(v, "init"))
                        .collect(),
                ),
            );
            entry.insert(
                "derives".to_string(),
                JsonValue::Array(
                    screen
                        .derives
                        .iter()
                        .map(|v| ui_ir_value_json(v, "expression"))
                        .collect(),
                ),
            );
            entry.insert(
                "invariants".to_string(),
                JsonValue::Array(
                    screen
                        .invariants
                        .iter()
                        .map(|inv| {
                            let mut im = BTreeMap::new();
                            im.insert("name".to_string(), JsonValue::Str(inv.name.clone()));
                            im.insert(
                                "expression".to_string(),
                                JsonValue::Str(inv.expr.to_source()),
                            );
                            JsonValue::Object(im)
                        })
                        .collect(),
                ),
            );
            entry.insert("route".to_string(), route_json);
            entry.insert("handlers".to_string(), JsonValue::Array(handlers_json));
            entry.insert(
                "sends".to_string(),
                JsonValue::Array(sends.into_iter().map(JsonValue::Str).collect()),
            );
            if let Some(sc) = screen.scopes.first() {
                entry.insert("scope".to_string(), JsonValue::Str(sc.field.clone()));
            }
            if !screen.collections.is_empty() {
                entry.insert(
                    "collections".to_string(),
                    JsonValue::Array(
                        screen
                            .collections
                            .iter()
                            .map(|c| {
                                let mut cm = BTreeMap::new();
                                cm.insert("name".to_string(), JsonValue::Str(c.name.clone()));
                                cm.insert(
                                    "item_type".to_string(),
                                    JsonValue::Str(c.item_type.clone()),
                                );
                                JsonValue::Object(cm)
                            })
                            .collect(),
                    ),
                );
            }
            screen_entries.push(JsonValue::Object(entry));
        }
    }
    if screen_entries.is_empty() {
        return None;
    }
    let mut top = BTreeMap::new();
    top.insert(
        "schema".to_string(),
        JsonValue::Str("skylang.ui_ir.v0.1".to_string()),
    );
    top.insert("screens".to_string(), JsonValue::Array(screen_entries));
    let mut rendered = String::new();
    pretty_json(&JsonValue::Object(top), 0, &mut rendered);
    rendered.push('\n');
    Some(rendered)
}

const EXPRESSION_HELPERS: &str = r#"
function unwrapOptional<T>(value: T | null | undefined): T {
  if (value == null) throw new Error("OPTIONAL_UNWRAP");
  return value;
}

function unwrapOr<T>(value: T | null, fallback: T): T {
  return value ?? fallback;
}

function equal(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (left === null || right === null || typeof left !== "object" || typeof right !== "object") return false;
  if (Array.isArray(left) && Array.isArray(right) && left.length !== right.length) return false;
  const other = right as Record<string, unknown>;
  return Object.entries(left).every(([key, value]) => !Object.hasOwn(other, key) || equal(value, other[key]));
}

function rejectCode(error: unknown): string {
  return error !== null && typeof error === "object" && "code" in error && typeof error.code === "string"
    ? error.code : "REQUEST_FAILED";
}
void [unwrapOptional, unwrapOr, equal, rejectCode];
"#;

const STORE_TEMPLATE: &str = r#"
export interface ScreenOptions {
  /** Check single-flight at runtime. Enabled by default. */
  dev?: boolean;
  /** Check screen invariants and retain the event trace for failures. */
  monitor?: boolean;
}

export function createScreen(client: ScreenClient, opts: ScreenOptions = {}) {
  void client;
  void opts;
  let state = Object.freeze(initialState());
$trace_setup
  let lastRefusal: string | null = null;
  const listeners = new Set<() => void>();
$pending_state
  const publicEvents = new Set<string>($public_events);

  function isPublicEvent(event: { type: string }): boolean {
    return publicEvents.has(event.type);
  }

  function notify() {
    for (const listener of [...listeners]) listener();
  }

  function evaluate(event: ScreenEvent | Completion, freshUuid: () => string): Reduction {
    // The reducer yields only when a Loom expression needs a fresh UUID.
    const reducer = reduce(state, event);
    let step = reducer.next();
    while (!step.done) step = reducer.next(freshUuid());
    return step.value;
  }

  function canDispatch(event: ScreenEvent): boolean {
    if (!isPublicEvent(event)$pending_preview) return false;
    // Loom UUIDs can only be compared for equality. A unique token models a fresh UUID.
    return !("refusal" in evaluate(event, () => Symbol() as unknown as string));
  }

  function apply(event: ScreenEvent | Completion) {
    const result = evaluate(event, () => crypto.randomUUID());
$reset_collections$monitor_step
    if ("refusal" in result) {
      if (lastRefusal !== result.refusal) {
        lastRefusal = result.refusal;
        notify();
      }
      return;
    }

$pending
    const changed = (Object.keys(result.draft) as (keyof State)[]).some(
      (key) => !Object.is(state[key], result.draft[key]),
    );
    const notifyCommit = changed || lastRefusal !== null;
    lastRefusal = null;
    if (changed) state = Object.freeze(result.draft);
$notify
  }
$effect_runner$set_collection
  return {
    getState: () => state,
    derived: () => calculate(state),
    dispatch: (event: ScreenEvent) => { if (isPublicEvent(event)) apply(event); },
    canDispatch,
$collection_method    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    route: () => $route_read,
    get lastRefusal() { return lastRefusal; },
  };
}

export type Screen = ReturnType<typeof createScreen>;
"#;

const SET_COLLECTION_TEMPLATE: &str = r#"
  const collectionNames = new Set<string>([$collection_names]);

  function setCollection<Name extends $collection_keys>(
    name: Name, scopeValue: $scope_type, items: State[Name],
  ): void {
    if (scopeValue !== $scope_value || !collectionNames.has(name)) return;
    state = Object.freeze({ ...state, [name]: Object.freeze([...items]) });
    notify();
  }
"#;

const PENDING_BLOCK: &str = r#"
    const counts = new Map(pending);
    for (const effect of result.effects) {
      const count = counts.get(effect.target) ?? 0;
      if ((opts.dev ?? true) && count > 0) throw new Error(`send ${effect.target} while pending`);
      counts.set(effect.target, count + 1);
    }
    for (const [target, count] of counts) pending.set(target, count);
"#;

const NOTIFY_WITH_EFFECTS: &str = r#"
    try {
      if (notifyCommit) notify();
    } finally {
      for (const effect of result.effects) void perform(effect);
    }
"#;

const CHECK_HISTORY_SCOPE: &str = r#"    const entry = window.history.state;
    const hasScope = entry != null && Object.hasOwn(entry, scopeKey);
    if (hasScope && entry[scopeKey] !== key) {
      if (routeUrl(route).hash !== hash) window.history.replaceState(entry, "", routeUrl(route));
      return;
    }
"#;

const HISTORY_TEMPLATE: &str = r#"export function bindHistory(
  screen: Screen, window: Window, $selector,
): () => void {
  const order: NavigateEvent["target"][] = $order;
  const routeUrl = (hash: string) => {
    const url = new URL(window.location.href);
    url.hash = hash;
    return url;
  };
$scope_setup  let route = screen.route();
  let key = entryKey?.(screen.getState());
  let navigating = false;

  const unsubscribe = screen.subscribe(() => {
    const next = screen.route();
    const nextKey = entryKey?.(screen.getState());
    const keyChanged = nextKey !== key;
    key = nextKey;
    if (next === route && !keyChanged) return;
    route = next;
    if (!navigating && (keyChanged || routeUrl(route).hash !== window.location.hash)) {
      window.history.pushState($pushed_state, "", routeUrl(route));
    }
  });

  function readHash(initial = false) {
    const hash = window.location.hash;
$check_scope    const index = order.findIndex((target) => routeUrl(routes[target]).hash === hash);
    navigating = true;
    try {
      if (index >= 0 && (initial || routeUrl(screen.route()).hash !== hash)) {
        // Walk back through the declared routes until the screen permits entry.
        for (let position = index; position >= 0; position--) {
          screen.dispatch({ type: "navigate", target: order[position] });
          if (screen.lastRefusal === null) break;
        }
      }
      route = screen.route();
      if (${replace_if}routeUrl(route).hash !== hash) {
        window.history.replaceState($replaced_state, "", routeUrl(route));
      }
    } finally {
      navigating = false;
    }
  }

  const navigate = () => readHash();
  readHash(true);
  window.addEventListener("popstate", navigate);
  window.addEventListener("hashchange", navigate);
  return () => {
    unsubscribe();
    window.removeEventListener("popstate", navigate);
    window.removeEventListener("hashchange", navigate);
  };
}
"#;

const REACT_ADAPTER: &str = r#"import { useSyncExternalStore } from "react";

export function useScreen<State, Derived, Event, Route>(screen: {
  subscribe: (listener: () => void) => () => void;
  getState: () => State;
  derived: () => Derived;
  dispatch: (event: Event) => void;
  canDispatch: (event: Event) => boolean;
  route: () => Route;
  readonly lastRefusal: string | null;
}) {
  const state = useSyncExternalStore(screen.subscribe, screen.getState, screen.getState);
  const getRefusal = () => screen.lastRefusal;
  const lastRefusal = useSyncExternalStore(screen.subscribe, getRefusal, getRefusal);
  return { state, derived: screen.derived(), dispatch: screen.dispatch, canDispatch: screen.canDispatch,
           route: screen.route(), lastRefusal };
}
"#;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn emits_void_opts_and_scoped_state_auto_reset_before_monitor() {
        let src = r#"system ScopedResetDemo {
  stitch Events {
    Switch(nextScope: String)
    SetStep(nextStep: Int)
  }
  screen DemoScreen via Events {
    state scopeId: String = ""
    scope scopeId
    scoped state step: Int = 1
    scoped state note: Optional<String> = none
    invariant step_ok: step >= 1
    on Switch(nextScope) {
      scopeId = nextScope
    }
    on SetStep(nextStep) {
      step = nextStep
    }
  }
  stitch BareEvents {
    Toggle()
  }
  screen BareScreen via BareEvents {
    state open: Bool = false
    on Toggle() {
      open = !open
    }
  }
}
"#;
        let prog = crate::parser::parse_source(src).expect("parse screen fixture");
        let files = emit_screen_files(&prog.systems[0]).expect("emit screens");

        let bare = &files["screens/BareScreen.ts"];
        assert!(
            bare.contains("  void client;\n  void opts;\n"),
            "BareScreen should mark opts used:\n{bare}"
        );

        let demo = &files["screens/DemoScreen.ts"];
        assert!(
            demo.contains("  void client;\n  void opts;\n"),
            "DemoScreen should mark opts used:\n{demo}"
        );
        let reset_snippet = "    if (!(\"refusal\" in result) && result.draft[\"scopeId\"] !== state[\"scopeId\"]) {\n      const reset = initialState();\n      result.draft = { ...result.draft, [\"step\"]: reset[\"step\"], [\"note\"]: reset[\"note\"] };\n    }\n";
        assert!(
            demo.contains(reset_snippet),
            "DemoScreen should auto-reset scoped state fields:\n{demo}"
        );
        let reset_pos = demo.find(reset_snippet).expect("reset snippet position");
        let monitor_pos = demo.find("if (trace) {").expect("monitor step position");
        assert!(
            reset_pos < monitor_pos,
            "scoped state reset must run before assertInvariants monitor check"
        );
    }
}
