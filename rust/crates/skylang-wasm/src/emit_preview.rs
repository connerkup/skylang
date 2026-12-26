//! Deterministic SQL (PG16) & TypeScript (Express/Knex) preview emitters for the browser IDE.

use std::fmt::Write;

use skylang_core::ast::{Program, Stmt};

fn pg_type(t: &str) -> &'static str {
    let base = t.split(['<', '(']).next().unwrap_or(t).trim();
    match base {
        "UUID" | "Ref" | "ref" => "UUID",
        "Int" | "Integer" => "INT",
        "Quantity" => "NUMERIC(16, 0)",
        "Currency" | "Money" => "NUMERIC(12, 2)",
        "Boolean" | "Bool" => "BOOLEAN",
        "Timestamp" => "TIMESTAMPTZ",
        "JSON" => "JSONB",
        _ => "TEXT",
    }
}

fn parse_enum_preview(t: &str) -> Option<Vec<String>> {
    let s: String = t.chars().filter(|c| !c.is_whitespace()).collect();
    let vs: Vec<String> = s
        .strip_prefix("Enum(")?
        .strip_suffix(')')?
        .split(',')
        .filter(|x| !x.is_empty())
        .map(str::to_string)
        .collect();
    (!vs.is_empty()).then_some(vs)
}

fn ts_type(t: &str) -> &'static str {
    let base = t.split(['<', '(']).next().unwrap_or(t).trim();
    match base {
        "UUID" | "String" | "Text" | "Timestamp" => "string",
        "Quantity" | "Int" | "Integer" | "Currency" | "Money" => "number",
        "Boolean" | "Bool" => "boolean",
        _ => "unknown",
    }
}

pub fn emit_sql_preview(prog: &Program) -> String {
    let Some(sys) = prog.systems.first() else {
        return "-- Empty SkyLang program\n".to_string();
    };
    let mut out = String::new();
    let _ = writeln!(out, "-- Emitted PostgreSQL 16 DDL for system {}", sys.name);
    for ent in &sys.entities {
        let table = format!("{}s", ent.name.to_lowercase());
        let _ = writeln!(out, "CREATE TABLE {table} (");
        let mut constraints: Vec<String> = Vec::new();
        for f in &ent.fields {
            if let Some(vs) = parse_enum_preview(&f.type_name) {
                let quoted: Vec<String> = vs.iter().map(|v| format!("'{v}'")).collect();
                constraints.push(format!(
                    "  CONSTRAINT chk_{}_{}_enum CHECK ({} IN ({}))",
                    table,
                    f.name,
                    f.name,
                    quoted.join(", ")
                ));
            }
        }
        for inv in &ent.invariants {
            if inv.scope.is_some() { continue; }
            constraints.push(format!("  CONSTRAINT chk_{}_{} CHECK ({})", table, inv.name, inv.source));
        }
        for (i, f) in ent.fields.iter().enumerate() {
            let pk = if f.name == "id" { " PRIMARY KEY" } else { " NOT NULL" };
            let sep = if i + 1 < ent.fields.len() || !constraints.is_empty() {
                ","
            } else {
                ""
            };
            let _ = writeln!(out, "  {} {}{}{}", f.name, pg_type(&f.type_name), pk, sep);
        }
        for (i, chk) in constraints.iter().enumerate() {
            let sep = if i + 1 < constraints.len() { "," } else { "" };
            let _ = writeln!(out, "{chk}{sep}");
        }
        let _ = writeln!(out, ");\n");
    }
    if !sys.workflows.is_empty() {
        out.push_str(
            "CREATE TABLE lx_workflow_runs (\n  run_id UUID PRIMARY KEY,\n  workflow_name TEXT NOT NULL,\n  status TEXT NOT NULL,\n  locked_by TEXT,\n  locked_until TIMESTAMPTZ\n);\n",
        );
    }
    out
}

pub fn emit_ts_preview(prog: &Program) -> String {
    let Some(sys) = prog.systems.first() else {
        return "// Empty SkyLang program\n".to_string();
    };
    let mut out = String::new();
    let _ = writeln!(out, "// Emitted TypeScript Knex/Express routers for system {}", sys.name);
    for ent in &sys.entities {
        let props: Vec<String> = ent
            .fields
            .iter()
            .map(|f| format!("{}: {}", f.name, ts_type(&f.type_name)))
            .collect();
        let _ = writeln!(out, "export interface {} {{ {} }}", ent.name, props.join("; "));
        for tr in &ent.transitions {
            let rules: Vec<String> = tr
                .rules
                .iter()
                .map(|(f, ts)| format!("{f} -> {}", ts.join(" | ")))
                .collect();
            let _ = writeln!(out, "// transitions {}.{}: {}", ent.name, tr.field, rules.join(", "));
        }
    }
    for sm in &sys.streams {
        let _ = writeln!(out, "// stream {}: {}<{}>", sm.name, sm.kind, sm.payload);
    }
    for pol in &sys.policies {
        let target = match &pol.field {
            Some(f) => format!("{}.{f}", pol.entity),
            None => pol.entity.clone(),
        };
        let _ = writeln!(out, "// policy {} on {target}: {}", pol.name, pol.expr.to_source());
    }
    for con in &sys.contracts {
        let ps: Vec<String> = con
            .params
            .iter()
            .map(|p| format!("{}: {}", p.name, ts_type(&p.type_name)))
            .collect();
        let _ = writeln!(out, "\nexport async function {}(db: any, input: {{ {} }}) {{", con.name, ps.join("; "));
        let _ = writeln!(out, "  return db.transaction(async (trx: any) => {{");
        for st in &con.body {
            match st {
                Stmt::Lookup { binding, entity, .. } => {
                    let tbl = format!("{}s", entity.to_lowercase());
                    let _ = writeln!(out, "    const {binding} = await trx(\"{tbl}\").where({{ id: input.id }}).forUpdate().first();");
                    let _ = writeln!(out, "    if (!{binding}) throw new HttpError(404, \"NF\");");
                }
                Stmt::Ensure { source, .. } => {
                    let _ = writeln!(out, "    if (!({source})) throw new HttpError(400, \"GUARD_FAILED\");");
                }
                Stmt::Assign { target, op, source, .. } => {
                    let _ = writeln!(out, "    {} {op} {source};", target.to_source());
                }
                Stmt::Save { .. } => {
                    let _ = writeln!(out, "    await trx.saveAll();");
                }
                _ => {}
            }
        }
        let _ = writeln!(out, "    return {{ ok: true }};");
        let _ = writeln!(out, "  }});");
        let _ = writeln!(out, "}}");
    }
    out
}
