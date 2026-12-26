//! Pure-Rust Wasm-safe deterministic world-collapse protocol (`skylang collapse`).
//!
//! Matches `src/skylang/loom/worlds/collapse.py` shape and `skylang.repair.v1`
//! diagnostics without requiring Python or Z3. No filesystem or process access.

use std::collections::BTreeMap;

use skylang_e3::json::JsonValue;

use crate::ast::{DofSpec, Expr, Program, Stmt};
use crate::constructive::verify_program_constructive;
use crate::parser::parse_source;

pub const REPAIR_SCHEMA: &str = "skylang.repair.v1";

/// Build a standardized `skylang.repair.v1` JSON object.
pub fn build_repair_payload(items: Vec<JsonValue>, ok: bool, action: &str) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("schema".to_string(), JsonValue::Str(REPAIR_SCHEMA.to_string()));
    m.insert("ok".to_string(), JsonValue::Bool(ok));
    m.insert("action".to_string(), JsonValue::Str(action.to_string()));
    m.insert("items".to_string(), JsonValue::Array(items));
    JsonValue::Object(m)
}

#[derive(Debug, Clone)]
pub struct CollapsePlan {
    pub spec_system: String,
    pub dof_spec: JsonValue,
    pub has_empty: bool,
    pub open_scopes: Vec<JsonValue>,
    pub conflicts: Vec<JsonValue>,
    pub suggested_defaults: JsonValue,
}

impl CollapsePlan {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("spec_system".to_string(), JsonValue::Str(self.spec_system.clone()));
        m.insert("dof_spec".to_string(), self.dof_spec.clone());
        m.insert("has_empty".to_string(), JsonValue::Bool(self.has_empty));
        m.insert("open_scopes".to_string(), JsonValue::Array(self.open_scopes.clone()));
        m.insert("conflicts".to_string(), JsonValue::Array(self.conflicts.clone()));
        m.insert("suggested_defaults".to_string(), self.suggested_defaults.clone());
        JsonValue::Object(m)
    }
}

#[derive(Debug, Clone)]
pub struct CollapseResult {
    pub ok: bool,
    pub spec_system: String,
    pub impl_system: String,
    pub mode: String,
    pub source_lx: String,
    pub compile_halted: bool,
    pub refinement_passed: bool,
    pub diagnostics: Vec<JsonValue>,
    pub refinement_failures: Vec<JsonValue>,
}

impl CollapseResult {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("ok".to_string(), JsonValue::Bool(self.ok));
        m.insert("spec_system".to_string(), JsonValue::Str(self.spec_system.clone()));
        m.insert("impl_system".to_string(), JsonValue::Str(self.impl_system.clone()));
        m.insert("mode".to_string(), JsonValue::Str(self.mode.clone()));
        m.insert("source_lx".to_string(), JsonValue::Str(self.source_lx.clone()));
        m.insert("compile_halted".to_string(), JsonValue::Bool(self.compile_halted));
        m.insert("refinement_passed".to_string(), JsonValue::Bool(self.refinement_passed));
        m.insert("diagnostics".to_string(), JsonValue::Array(self.diagnostics.clone()));
        m.insert(
            "refinement_failures".to_string(),
            JsonValue::Array(self.refinement_failures.clone()),
        );
        JsonValue::Object(m)
    }
}

fn dof_to_json(dof_spec: &Option<DofSpec>) -> JsonValue {
    match dof_spec {
        Some(DofSpec::Open) => JsonValue::Str("open".to_string()),
        Some(DofSpec::Bound(n)) => JsonValue::Int(*n as i128),
        None => JsonValue::Int(1),
    }
}

fn format_type(type_name: &str, type_args: &[String]) -> String {
    if type_args.is_empty() || type_name.contains('(') || type_name.contains('<') {
        type_name.to_string()
    } else {
        format!("{type_name}({})", type_args.join(", "))
    }
}

/// Render a Loom AST expression as canonical `.lx` source text.
pub fn expr_to_lx(expr: &Expr) -> String {
    match expr {
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::IntLit(i) => i.to_string(),
        Expr::DecimalLit(d) => d.clone(),
        Expr::StrLit(s) => format!("{s:?}"),
        Expr::NullLit => "none".to_string(),
        Expr::Name(n) => n.clone(),
        Expr::Field(obj, f) => format!("{}.{f}", expr_to_lx(obj)),
        Expr::Unary(op, inner) => format!("{op}{}", expr_to_lx(inner)),
        Expr::Binary(l, op, r) => format!("({} {op} {})", expr_to_lx(l), expr_to_lx(r)),
        Expr::Call(func, args) => {
            let rendered: Vec<String> = args.iter().map(expr_to_lx).collect();
            format!("{func}({})", rendered.join(", "))
        }
        Expr::Index(arr, idx) => format!("{}[{}]", expr_to_lx(arr), expr_to_lx(idx)),
        Expr::IfExpr {
            condition,
            then_expr,
            else_expr,
        } => format!(
            "(if {} then {} else {})",
            expr_to_lx(condition),
            expr_to_lx(then_expr),
            expr_to_lx(else_expr)
        ),
        other => other.to_source(),
    }
}

fn render_reject(code: Option<&str>, is_ident: bool) -> String {
    match code {
        Some(c) if is_ident => format!("reject({c})"),
        Some(c) => format!("reject({c:?})"),
        None => "reject(\"REJECTED\")".to_string(),
    }
}

/// Render a Loom statement into `.lx` lines.
pub fn stmt_to_lx(stmt: &Stmt, store_name: &str, indent: &str) -> Result<Vec<String>, String> {
    match stmt {
        Stmt::Lookup {
            binding,
            entity,
            key,
            reject,
            reject_is_ident,
            ..
        } => Ok(vec![format!(
            "{indent}{binding} = {store_name}.get({entity}, {}) else {}",
            expr_to_lx(key),
            render_reject(reject.as_deref(), *reject_is_ident),
        )]),
        Stmt::Ensure {
            condition,
            reject,
            reject_is_ident,
            ..
        } => Ok(vec![format!(
            "{indent}ensure {} else {}",
            expr_to_lx(condition),
            render_reject(reject.as_deref(), *reject_is_ident),
        )]),
        Stmt::Let {
            binding,
            type_ref,
            value,
            ..
        } => {
            let tann = type_ref
                .as_deref()
                .map(|t| format!(": {t}"))
                .unwrap_or_default();
            Ok(vec![format!("{indent}let {binding}{tann} = {}", expr_to_lx(value))])
        }
        Stmt::Assign {
            target, op, value, ..
        } => Ok(vec![format!("{indent}{} {op} {}", expr_to_lx(target), expr_to_lx(value))]),
        Stmt::Construct {
            binding,
            entity,
            fields,
            ..
        } => {
            let fs: Vec<String> = fields
                .iter()
                .map(|(k, v, _)| format!("{k}: {}", expr_to_lx(v)))
                .collect();
            Ok(vec![format!("{indent}{binding} = {entity}({})", fs.join(", "))])
        }
        Stmt::Save { bindings, .. } => Ok(vec![format!(
            "{indent}{store_name}.save({})",
            bindings.join(", ")
        )]),
        Stmt::Delete { store, targets, .. } => {
            let ts: Vec<String> = targets.iter().map(expr_to_lx).collect();
            Ok(vec![format!("{indent}{store}.delete({})", ts.join(", "))])
        }
        Stmt::Emit { stream, value, .. } => Ok(vec![format!(
            "{indent}{stream}.emit({})",
            expr_to_lx(value)
        )]),
        Stmt::Return { value, .. } => Ok(vec![format!("{indent}return {}", expr_to_lx(value))]),
        Stmt::Outcome { name, .. } => Ok(vec![format!("{indent}outcome {name}")]),
        Stmt::If {
            condition,
            then_body,
            else_body,
            ..
        } => {
            let mut out = vec![format!("{indent}if {} {{", expr_to_lx(condition))];
            let inner = format!("{indent}  ");
            for s in then_body {
                out.extend(stmt_to_lx(s, store_name, &inner)?);
            }
            if !else_body.is_empty() {
                out.push(format!("{indent}}} else {{"));
                for s in else_body {
                    out.extend(stmt_to_lx(s, store_name, &inner)?);
                }
            }
            out.push(format!("{indent}}}"));
            Ok(out)
        }
        Stmt::While {
            condition,
            invariants,
            decreases,
            body,
            ..
        } => {
            let inv_s = invariants
                .iter()
                .map(expr_to_lx)
                .collect::<Vec<_>>()
                .join(" && ");
            let dec_s = if let Some(d) = decreases.first() {
                format!(" decreases {}", expr_to_lx(d))
            } else {
                String::new()
            };
            let mut out = vec![format!(
                "{indent}while {} invariant {inv_s}{dec_s} {{",
                expr_to_lx(condition)
            )];
            let inner = format!("{indent}  ");
            for s in body {
                out.extend(stmt_to_lx(s, store_name, &inner)?);
            }
            out.push(format!("{indent}}}"));
            Ok(out)
        }
        other => Err(format!("collapse cannot render statement {other:?}")),
    }
}

fn json_pin_to_lx(v: &JsonValue) -> String {
    match v {
        JsonValue::Bool(b) => if *b { "true" } else { "false" }.to_string(),
        JsonValue::Int(i) => i.to_string(),
        JsonValue::Float(f) => f.to_string(),
        JsonValue::Null => "none".to_string(),
        JsonValue::Str(s) => {
            if s == "true" || s == "false" || s.parse::<i128>().is_ok() {
                s.clone()
            } else {
                format!("{s:?}")
            }
        }
        other => other.to_display_string(),
    }
}

/// Inspect an open-DoF or abstract-contract system and build a deterministic collapse plan.
pub fn build_collapse_plan(prog: &Program) -> CollapsePlan {
    let Some(sys) = prog.systems.first() else {
        return CollapsePlan {
            spec_system: String::new(),
            dof_spec: JsonValue::Int(1),
            has_empty: true,
            open_scopes: Vec::new(),
            conflicts: Vec::new(),
            suggested_defaults: JsonValue::Object(BTreeMap::new()),
        };
    };

    let dof_spec = if sys.dof_open {
        JsonValue::Str("open".to_string())
    } else {
        JsonValue::Int(sys.dof.unwrap_or(1) as i128)
    };

    let mut open_scopes = Vec::new();
    let mut suggested_pins: BTreeMap<String, JsonValue> = BTreeMap::new();
    let mut suggested_abs: BTreeMap<String, JsonValue> = BTreeMap::new();

    for c in &sys.contracts {
        let is_open = matches!(c.dof_spec, Some(DofSpec::Open))
            || matches!(c.dof_spec, Some(DofSpec::Bound(n)) if n > 1);
        if is_open {
            let mut sc = BTreeMap::new();
            sc.insert("kind".to_string(), JsonValue::Str("contract".to_string()));
            sc.insert(
                "scope".to_string(),
                JsonValue::Str(format!("{}/{}", sys.name, c.name)),
            );
            sc.insert("status".to_string(), JsonValue::Str("open".to_string()));
            sc.insert("declared_dof".to_string(), dof_to_json(&c.dof_spec));
            open_scopes.push(JsonValue::Object(sc));
            suggested_pins.insert(c.name.clone(), JsonValue::Object(BTreeMap::new()));
        }
    }

    for ac in &sys.abstract_contracts {
        let mut sc = BTreeMap::new();
        sc.insert(
            "kind".to_string(),
            JsonValue::Str("abstract_contract".to_string()),
        );
        sc.insert(
            "scope".to_string(),
            JsonValue::Str(format!("{}/{}", sys.name, ac.name)),
        );
        sc.insert("status".to_string(), JsonValue::Str("open".to_string()));
        sc.insert("declared_dof".to_string(), dof_to_json(&ac.dof_spec));
        open_scopes.push(JsonValue::Object(sc));

        let mut strat = BTreeMap::new();
        strat.insert("strategy".to_string(), JsonValue::Str("default".to_string()));
        suggested_abs.insert(ac.name.clone(), JsonValue::Object(strat));
    }

    if sys.dof_open && open_scopes.is_empty() {
        let mut sc = BTreeMap::new();
        sc.insert("kind".to_string(), JsonValue::Str("system".to_string()));
        sc.insert("scope".to_string(), JsonValue::Str(sys.name.clone()));
        sc.insert("status".to_string(), JsonValue::Str("open".to_string()));
        sc.insert("declared_dof".to_string(), JsonValue::Str("open".to_string()));
        open_scopes.push(JsonValue::Object(sc));
    }

    let mut defaults = BTreeMap::new();
    defaults.insert("pins".to_string(), JsonValue::Object(suggested_pins));
    defaults.insert(
        "abstract_contracts".to_string(),
        JsonValue::Object(suggested_abs),
    );

    CollapsePlan {
        spec_system: sys.name.clone(),
        dof_spec,
        has_empty: false,
        open_scopes,
        conflicts: Vec::new(),
        suggested_defaults: JsonValue::Object(defaults),
    }
}

/// Deterministically collapse an open-DoF spec into a concrete verified `.lx` refinement.
pub fn collapse_program(
    prog: &Program,
    choices: Option<&JsonValue>,
    impl_name: Option<&str>,
) -> CollapseResult {
    let mode = if choices.is_some() {
        "choices".to_string()
    } else {
        "defaults".to_string()
    };
    let Some(spec) = prog.systems.first() else {
        let mut dm = BTreeMap::new();
        dm.insert("code".to_string(), JsonValue::Str("LXD002".to_string()));
        dm.insert("message".to_string(), JsonValue::Str("no system found".to_string()));
        return CollapseResult {
            ok: false,
            spec_system: String::new(),
            impl_system: String::new(),
            mode,
            source_lx: String::new(),
            compile_halted: true,
            refinement_passed: false,
            diagnostics: vec![JsonValue::Object(dm)],
            refinement_failures: Vec::new(),
        };
    };

    let target_impl = impl_name
        .map(str::to_string)
        .unwrap_or_else(|| format!("{}Collapsed", spec.name));
    let store_name = spec
        .stores
        .first()
        .map(|s| s.name.as_str())
        .unwrap_or("Db");

    let pins_root = choices.and_then(|c| c.get("pins")).and_then(JsonValue::as_object);
    let abs_root = choices
        .and_then(|c| c.get("abstract_contracts"))
        .and_then(JsonValue::as_object);

    let mut lines: Vec<String> = vec![
        format!("system {target_impl} refines {} {{", spec.name),
        "  dof: 1".to_string(),
    ];

    for rf in &spec.refinements {
        lines.push(format!(
            "  refine {}: {} where {}",
            rf.name,
            rf.base_type,
            expr_to_lx(&rf.predicate)
        ));
    }

    for p in &spec.principals {
        lines.push(format!("  principal {} {{", p.name));
        for f in &p.fields {
            lines.push(format!(
                "    {}: {}",
                f.name,
                format_type(&f.type_name, &f.type_args)
            ));
        }
        lines.push("  }".to_string());
    }

    for e in &spec.entities {
        lines.push(format!("  entity {} {{", e.name));
        for f in &e.fields {
            lines.push(format!(
                "    {}: {}",
                f.name,
                format_type(&f.type_name, &f.type_args)
            ));
        }
        for u in &e.uniques {
            if let Some(ref w) = u.where_expr {
                lines.push(format!(
                    "    unique({}) where {}",
                    u.fields.join(", "),
                    expr_to_lx(w)
                ));
            } else {
                lines.push(format!("    unique({})", u.fields.join(", ")));
            }
        }
        for idx in &e.indexes {
            lines.push(format!("    index({})", idx.join(", ")));
        }
        for tr in &e.transitions {
            lines.push(format!("    transitions {} {{", tr.field));
            for (src, dsts) in &tr.rules {
                lines.push(format!("      {src} -> {}", dsts.join(" | ")));
            }
            lines.push("    }".to_string());
        }
        for inv in &e.invariants {
            if let Some(ref sc) = inv.scope {
                lines.push(format!(
                    "    invariant {sc} {}: {}",
                    inv.name,
                    expr_to_lx(&inv.expr)
                ));
            } else {
                lines.push(format!("    invariant {}: {}", inv.name, expr_to_lx(&inv.expr)));
            }
        }
        lines.push("  }".to_string());
    }

    for st in &spec.stores {
        lines.push(format!("  store {}: {}<{}>", st.name, st.kind, st.entity));
    }

    for pol in &spec.policies {
        let act = pol
            .action
            .as_deref()
            .map(|a| format!("{a} "))
            .unwrap_or_default();
        let fld = pol
            .field
            .as_deref()
            .map(|f| format!(".{f}"))
            .unwrap_or_default();
        lines.push(format!(
            "  policy {} on {act}{}{fld}: {}",
            pol.name,
            pol.entity,
            expr_to_lx(&pol.expr)
        ));
    }

    for c in &spec.contracts {
        let pstr = c
            .params
            .iter()
            .map(|p| format!("{}: {}", p.name, format_type(&p.type_name, &p.type_args)))
            .collect::<Vec<_>>()
            .join(", ");
        lines.push(format!("  contract {}({pstr}) {{", c.name));
        if matches!(c.dof_spec, Some(DofSpec::Bound(n)) if n >= 1) && !c.outcomes.is_empty() {
            if let Some(DofSpec::Bound(n)) = c.dof_spec {
                lines.push(format!("    dof: {n}"));
                lines.push(format!("    outcomes: {}", c.outcomes.join(", ")));
            }
        } else {
            lines.push("    dof: 1".to_string());
        }
        for g in &c.guarantees {
            lines.push(format!("    guarantee: {g}"));
        }
        if let Some(ref idem) = c.idempotency {
            lines.push(format!("    idempotency: {idem}"));
        }
        lines.push("    onExecute {".to_string());
        if let Some(pins) = pins_root
            .and_then(|pm| pm.get(&c.name))
            .and_then(JsonValue::as_object)
        {
            for (k, v) in pins {
                lines.push(format!(
                    "      ensure {k} == {} else reject(\"COLLAPSE_PIN\")",
                    json_pin_to_lx(v)
                ));
            }
        }
        for stmt in &c.body {
            match stmt_to_lx(stmt, store_name, "      ") {
                Ok(rendered) => lines.extend(rendered),
                Err(e) => {
                    let mut dm = BTreeMap::new();
                    dm.insert("code".to_string(), JsonValue::Str("LXD002".to_string()));
                    dm.insert("message".to_string(), JsonValue::Str(e));
                    return CollapseResult {
                        ok: false,
                        spec_system: spec.name.clone(),
                        impl_system: target_impl,
                        mode,
                        source_lx: String::new(),
                        compile_halted: true,
                        refinement_passed: false,
                        diagnostics: vec![JsonValue::Object(dm)],
                        refinement_failures: Vec::new(),
                    };
                }
            }
        }
        lines.push("    }".to_string());
        lines.push("  }".to_string());
    }

    for ac in &spec.abstract_contracts {
        let pstr = ac
            .params
            .iter()
            .map(|p| format!("{}: {}", p.name, format_type(&p.type_name, &p.type_args)))
            .collect::<Vec<_>>()
            .join(", ");
        lines.push(format!("  contract {}({pstr}) {{", ac.name));
        lines.push("    dof: 1".to_string());
        lines.push("    guarantee: Atomic".to_string());
        lines.push("    onExecute {".to_string());
        for req in &ac.requires {
            lines.push(format!(
                "      ensure {} else reject(\"REQ_FAIL\")",
                expr_to_lx(req)
            ));
        }
        if let Some(ac_cfg) = abs_root.and_then(|am| am.get(&ac.name)) {
            if let Some(pins) = ac_cfg.get("pins").and_then(JsonValue::as_object) {
                for (k, v) in pins {
                    lines.push(format!(
                        "      ensure {k} == {} else reject(\"COLLAPSE_PIN\")",
                        json_pin_to_lx(v)
                    ));
                }
            }
            if let Some(body_lines) = ac_cfg.get("body_lines").and_then(JsonValue::as_array) {
                for bl in body_lines {
                    if let Some(s) = bl.as_str() {
                        lines.push(format!("      {s}"));
                    }
                }
            }
        }
        lines.push("    }".to_string());
        lines.push("  }".to_string());
    }

    lines.push("}".to_string());
    let source_lx = format!("{}\n", lines.join("\n"));

    let impl_prog = match parse_source(&source_lx) {
        Ok(p) => p,
        Err(e) => {
            let mut dm = BTreeMap::new();
            dm.insert("code".to_string(), JsonValue::Str(e.code));
            dm.insert("message".to_string(), JsonValue::Str(e.message));
            dm.insert("line".to_string(), JsonValue::Int(e.line as i128));
            dm.insert("col".to_string(), JsonValue::Int(e.col as i128));
            return CollapseResult {
                ok: false,
                spec_system: spec.name.clone(),
                impl_system: target_impl,
                mode,
                source_lx,
                compile_halted: true,
                refinement_passed: false,
                diagnostics: vec![JsonValue::Object(dm)],
                refinement_failures: Vec::new(),
            };
        }
    };

    let rep = verify_program_constructive(&impl_prog);
    let compile_halted = rep.halted || !rep.passed;
    let diags: Vec<JsonValue> = rep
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

    CollapseResult {
        ok: !compile_halted,
        spec_system: spec.name.clone(),
        impl_system: target_impl,
        mode,
        source_lx,
        compile_halted,
        refinement_passed: !compile_halted,
        diagnostics: diags,
        refinement_failures: Vec::new(),
    }
}
