//! Zero-dependency WebAssembly entrypoint for SkyLang Academy & browser IDE.

pub mod clay;
pub mod emit_preview;
pub mod forge;
pub mod runtime;

use std::collections::BTreeMap;

use skylang_core::ast::{Program, Span};
use skylang_core::constructive::verify_program_constructive;
use skylang_core::emit::go_pgx::emit_go_pgx_files;
use skylang_core::emit::openapi::{emit_openapi_system, to_pretty_json};
use skylang_core::emit::rust_axum::emit_rust_axum_files;
use skylang_core::ergonomics::desugar_ergonomics;
use skylang_core::import::express::import_express;
use skylang_core::import::prisma::import_prisma;
use skylang_core::import::sql::import_sql;
use skylang_core::parser::parse_source;
use skylang_core::project::{
    load_project_from_map, normalize_virtual_path, LoadedProject, ProjectError,
};
use skylang_e3::certificate::verify_proof_certificate;
use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

use crate::emit_preview::{emit_sql_preview, emit_ts_preview};

fn symbols_json(prog: &Program) -> JsonValue {
    let mut sys_arr = Vec::new();
    for sys in &prog.systems {
        let mut children = Vec::new();
        for pr in &sys.principals {
            children.push(sym_obj(&pr.name, "principal", pr.span));
        }
        for rf in &sys.refinements {
            children.push(sym_obj(&rf.name, "refine", rf.span));
        }
        for ent in &sys.entities {
            children.push(sym_obj(&ent.name, "entity", ent.span));
            for tr in &ent.transitions {
                children.push(sym_obj(
                    &format!("{}.transitions.{}", ent.name, tr.field),
                    "transitions",
                    tr.span,
                ));
            }
        }
        for pol in &sys.policies {
            children.push(sym_obj(&pol.name, "policy", pol.span));
        }
        for st in &sys.stores {
            children.push(sym_obj(&st.name, &format!("store:{}", st.kind), st.span));
        }
        for sm in &sys.streams {
            children.push(sym_obj(&sm.name, &format!("stream:{}", sm.kind), sm.span));
        }
        for sx in &sys.stitches {
            children.push(sym_obj(&sx.name, "stitch", sx.span));
        }
        for se in &sys.seams {
            children.push(sym_obj(&se.name, "seam", se.span));
        }
        for con in &sys.contracts {
            children.push(sym_obj(&con.name, "contract", con.span));
        }
        let mut sm = BTreeMap::new();
        sm.insert("name".to_string(), JsonValue::Str(sys.name.clone()));
        sm.insert("kind".to_string(), JsonValue::Str("system".to_string()));
        sm.insert("line".to_string(), JsonValue::Int(sys.span.line as i128));
        sm.insert("col".to_string(), JsonValue::Int(sys.span.col as i128));
        sm.insert("children".to_string(), JsonValue::Array(children));
        sys_arr.push(JsonValue::Object(sm));
    }
    JsonValue::Array(sys_arr)
}

fn sym_obj(name: &str, kind: &str, span: Span) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("name".to_string(), JsonValue::Str(name.to_string()));
    m.insert("kind".to_string(), JsonValue::Str(kind.to_string()));
    m.insert("line".to_string(), JsonValue::Int(span.line as i128));
    m.insert("col".to_string(), JsonValue::Int(span.col as i128));
    JsonValue::Object(m)
}

pub(crate) fn load_project_from_json_value(req: &JsonValue) -> Result<LoadedProject, ProjectError> {
    let entry = req.get("entry").and_then(JsonValue::as_str).unwrap_or("");
    let Some(files_obj) = req.get("files").and_then(JsonValue::as_object) else {
        return Err(ProjectError::new(
            "LXP001",
            "project request missing `files` object",
            None,
            Span::zero(),
        ));
    };
    let mut files = BTreeMap::new();
    for (k, v) in files_obj {
        let Some(src) = v.as_str() else {
            return Err(ProjectError::new(
                "LXP001",
                format!("file `{k}` source must be a string"),
                Some(k.clone()),
                Span::zero(),
            ));
        };
        files.insert(k.clone(), src.to_string());
    }
    load_project_from_map(entry, &files)
}

fn error_analysis_json(
    code: &str,
    message: &str,
    file: Option<&str>,
    line: usize,
    col: usize,
) -> String {
    let mut dm = BTreeMap::new();
    dm.insert("code".to_string(), JsonValue::Str(code.to_string()));
    dm.insert("message".to_string(), JsonValue::Str(message.to_string()));
    dm.insert("line".to_string(), JsonValue::Int(line as i128));
    dm.insert("col".to_string(), JsonValue::Int(col as i128));
    if let Some(f) = file {
        dm.insert("file".to_string(), JsonValue::Str(f.to_string()));
    }

    let mut out = BTreeMap::new();
    out.insert("passed".to_string(), JsonValue::Bool(false));
    out.insert("halted".to_string(), JsonValue::Bool(true));
    out.insert("obligations_count".to_string(), JsonValue::Int(0));
    out.insert(
        "diagnostics".to_string(),
        JsonValue::Array(vec![JsonValue::Object(dm)]),
    );
    out.insert("symbols".to_string(), JsonValue::Array(Vec::new()));
    out.insert("schema".to_string(), JsonValue::Null);
    out.insert("emitted_sql".to_string(), JsonValue::Str(String::new()));
    out.insert("emitted_ts".to_string(), JsonValue::Str(String::new()));
    out.insert("emitted_rust".to_string(), JsonValue::Str(String::new()));
    out.insert("emitted_go".to_string(), JsonValue::Str(String::new()));
    to_canonical_json(&JsonValue::Object(out))
}

fn analyze_program_to_json(
    prog: &Program,
    modules: Option<&[String]>,
    origin_file: Option<&BTreeMap<String, String>>,
) -> String {
    let mut desugared = prog.clone();
    if let Err(err) = desugar_ergonomics(&mut desugared) {
        return error_analysis_json(&err.code, &err.message, None, err.span.line, err.span.col);
    }
    let rep = verify_program_constructive(&desugared);
    let mut out = rep.to_json().as_object().cloned().unwrap_or_default();
    if let Some(ref cert) = rep.proof_certificate {
        let ir = skylang_core::contract_ir::contract_ir(&desugared);
        let chk = verify_proof_certificate(cert, true, ir.as_ref());
        out.insert("cert_verification".to_string(), chk.to_json());
    }
    out.insert("symbols".to_string(), symbols_json(&desugared));
    out.insert("schema".to_string(), runtime::schema_json(&desugared));
    out.insert(
        "emitted_sql".to_string(),
        JsonValue::Str(emit_sql_preview(&desugared)),
    );
    out.insert(
        "emitted_ts".to_string(),
        JsonValue::Str(emit_ts_preview(&desugared)),
    );
    let (emitted_rust, emitted_go) = if rep.passed && !desugared.systems.is_empty() {
        let sys = &desugared.systems[0];
        let openapi = to_pretty_json(&emit_openapi_system(sys), 2);
        let rs = emit_rust_axum_files(sys, &openapi)
            .ok()
            .and_then(|mut m| m.remove("src/lib.rs"))
            .unwrap_or_default();
        let go = emit_go_pgx_files(sys, &openapi)
            .ok()
            .and_then(|mut m| m.remove("main.go"))
            .unwrap_or_default();
        (rs, go)
    } else {
        (String::new(), String::new())
    };
    out.insert("emitted_rust".to_string(), JsonValue::Str(emitted_rust));
    out.insert("emitted_go".to_string(), JsonValue::Str(emitted_go));
    if let Some(mods) = modules {
        out.insert(
            "modules".to_string(),
            JsonValue::Array(mods.iter().cloned().map(JsonValue::Str).collect()),
        );
    }
    if let Some(origins) = origin_file {
        out.insert(
            "origin_file".to_string(),
            JsonValue::Object(
                origins
                    .iter()
                    .map(|(k, v)| (k.clone(), JsonValue::Str(v.clone())))
                    .collect(),
            ),
        );
    }
    to_canonical_json(&JsonValue::Object(out))
}

pub fn analyze_to_json(source: &str) -> String {
    match parse_source(source) {
        Err(perr) => error_analysis_json(&perr.code, &perr.message, None, perr.line, perr.col),
        Ok(prog) => analyze_program_to_json(&prog, None, None),
    }
}

/// Analyze a multi-file Loom virtual workspace JSON payload: `{entry?, files: {path: source}}`.
pub fn analyze_project_to_json(req_json: &str) -> String {
    let req = match parse_json(req_json) {
        Ok(v) => v,
        Err(e) => {
            return error_analysis_json("LXP001", &format!("invalid JSON request: {e}"), None, 1, 1);
        }
    };
    match load_project_from_json_value(&req) {
        Err(perr) => error_analysis_json(
            &perr.code,
            &perr.message,
            perr.file.as_deref(),
            perr.line,
            perr.col,
        ),
        Ok(loaded) => analyze_program_to_json(
            &loaded.program,
            Some(&loaded.modules),
            Some(&loaded.origin_file),
        ),
    }
}

pub fn verify_cert_to_json(cert_json: &str, strict_no_oracle: bool) -> String {
    match parse_json(cert_json) {
        Err(e) => {
            let mut m = BTreeMap::new();
            m.insert("ok".to_string(), JsonValue::Bool(false));
            m.insert("reason".to_string(), JsonValue::Str(format!("invalid JSON: {e}")));
            m.insert("checked_count".to_string(), JsonValue::Int(0));
            m.insert("oracle_count".to_string(), JsonValue::Int(0));
            to_canonical_json(&JsonValue::Object(m))
        }
        Ok(val) => to_canonical_json(&verify_proof_certificate(&val, strict_no_oracle, None).to_json()),
    }
}

fn keyword_hover(token: &str) -> Option<&'static str> {
    match token {
        "system" => Some("system Name: — Top-level container for your app's data models (entities), database stores, and actions (contracts)."),
        "entity" => Some("entity Name: — Defines a database table / record with typed fields and invariants."),
        "store" => Some("store Db: Relational<Entity> — Declares a PostgreSQL table handle supporting Db.get(...) and Db.save(...)."),
        "Relational" => Some("Relational<Entity> — Backs a store with a PostgreSQL table and emits SQL DDL migrations."),
        "invariant" => Some("invariant name: rule — A law that must hold for every row at all times; SkyLang proves no contract can violate it."),
        "contract" => Some("contract Name(args): — A backend action / API endpoint that reads rows, checks rules, and saves updates."),
        "guarantee" => Some("guarantee: Atomic — Declares transaction guarantees (Atomic = all writes commit together or roll back cleanly)."),
        "Atomic" => Some("Atomic — Transaction guarantee: if any require/ensure fails, every write in the contract rolls back."),
        "Idempotent" => Some("Idempotent — Repeating the same request with the same key produces the same result without duplicate effects."),
        "ReadOnly" => Some("ReadOnly — Declares a contract that reads rows without mutating database state."),
        "require" => Some("require condition else \"CODE\" — Precondition guard. If false, stops execution immediately and returns \"CODE\"."),
        "ensure" => Some("ensure condition else reject(\"CODE\") — Guard check (brace syntax / Clay) that rejects and rolls back if false."),
        "else" => Some("else — Fallback branch on if/elif, or error code returned when require / Db.get fails."),
        "reject" => Some("reject(\"CODE\") — Aborts the current contract or function cleanly with error code \"CODE\"."),
        "dof" => Some("dof (Degrees of Freedom) — Optional setting for how many valid designs a spec allows. Default is 1 (one exact behavior); 0 means impossible/over-constrained (LXD002)."),
        "outcomes" => Some("outcomes: A, B — Named decision branches for a multi-outcome contract (when dof > 1)."),
        "principal" => Some("principal Actor: — Defines an authenticated caller identity (e.g. id, orgId, role) passed to contracts and checked by policies."),
        "policy" => Some("policy name on Entity: rule — Access-control rule statically checked before any contract may mutate the target entity or field."),
        "refine" => Some("refine TypeName: Base where self ... — Creates a reusable constrained type validated statically and at runtime."),
        "transitions" => Some("transitions field: — Declares allowed state-machine edges (e.g. Open -> Closed); illegal jumps fail verification."),
        "UUID" => Some("UUID — Universally unique identifier (PostgreSQL UUID / TypeScript string)."),
        "String" => Some("String — UTF-8 text value (PostgreSQL TEXT / TypeScript string)."),
        "Int" => Some("Int — Signed 32-bit integer (-2,147,483,648 to 2,147,483,647; PostgreSQL INT)."),
        "Quantity" => Some("Quantity — Signed 53-bit integer (±9,007,199,254,740,991) safe across PostgreSQL and JSON/JS."),
        "Currency" | "Money" => Some("Currency(USD) — Exact fixed-point money stored in integer cents (NUMERIC(12, 2)), avoiding float rounding bugs."),
        "Enum" => Some("Enum(A, B, ...) — Closed set of named states (e.g. Open, Closed), checked statically and via SQL CHECK."),
        "Boolean" | "Bool" => Some("Boolean — True/false flag (PostgreSQL BOOLEAN / TypeScript boolean)."),
        "Optional" => Some("Optional<T> — Nullable field that may hold a value of type T or none."),
        "Ref" | "ref" => Some("Ref<Entity> — Typed foreign-key reference to another entity's ID."),
        "get" => Some("Db.get(Entity, id) else \"CODE\" — Loads one row by ID (SELECT ... FOR UPDATE in Postgres) or stops with \"CODE\"."),
        "save" => Some("Db.save(row) — Persists your modified entity row back into the store inside the transaction."),
        "if" | "elif" => Some("if / elif / else — Path-sensitive conditional branch; SkyLang proves invariants hold on every branch."),
        "error" => Some("error Name(field: Type): Declares a typed domain rejection case usable in contracts, guards, and exhaustive screen on reject handlers."),
        "guard" => Some("guard name(args): Reusable, hygienic precondition block expanded into contracts via uses name(...)."),
        "uses" => Some("uses guardName(...): Composes a declared guard precondition into a contract before execution."),
        "default" => Some("default principal actor: Actor: Supplies an implicit authenticated caller parameter to contracts and workflows."),
        "caller" => Some("caller: Implicit authenticated principal injected when default principal is declared."),
        "Text" => Some("Text: Unbounded UTF-8 string value (PostgreSQL TEXT / TypeScript string)."),
        "cron" => Some("cron schedule: Triggers a workflow on a schedule with constant-time authenticated webhook execution."),
        "retry_policy" => Some("retry_policy name: Declares reusable retry count and backoff parameters for workflow steps."),
        "screen" => Some("screen Name via Stitch: Declares a verified client state machine with typed state, route, and event handlers."),
        "when" => Some("when condition: XState-style screen guard block restricting event dispatch to valid states."),
        "mirrors" => Some("mirrors Entity.field: Tracks server entity fields in screen state so preconditions and canDispatch stay sound."),
        "scope" => Some("scope key: Partitions screen state and collections by active tenant or record so cross-scope drift is impossible."),
        _ => None,
    }
}

fn hover_markdown_json(md: &str) -> String {
    let mut m = BTreeMap::new();
    m.insert("markdown".to_string(), JsonValue::Str(md.to_string()));
    to_canonical_json(&JsonValue::Object(m))
}

fn token_at_cursor(source: &str, line: usize, col: usize) -> Option<&str> {
    let row = source.lines().nth(line)?;
    let bytes = row.as_bytes();
    if bytes.is_empty() {
        return None;
    }
    let mut idx = col.min(bytes.len() - 1);
    let is_id = |b: u8| b.is_ascii_alphanumeric() || b == b'_';
    if !is_id(bytes[idx]) && idx > 0 && is_id(bytes[idx - 1]) {
        idx -= 1;
    }
    if !is_id(bytes[idx]) {
        return None;
    }
    let mut start = idx;
    while start > 0 && is_id(bytes[start - 1]) {
        start -= 1;
    }
    let mut end = idx + 1;
    while end < bytes.len() && is_id(bytes[end]) {
        end += 1;
    }
    Some(&row[start..end])
}

fn hover_in_program(
    prog: &Program,
    token: &str,
    origin_file: Option<&BTreeMap<String, String>>,
    current_file: &str,
) -> String {
    let origin_tag = |kind: &str, name: &str| -> String {
        let Some(origins) = origin_file else {
            return String::new();
        };
        let key = format!("{kind}:{name}");
        match origins.get(&key) {
            Some(f) if !current_file.is_empty() && f != current_file => format!(" (defined in `{f}`)"),
            _ => String::new(),
        }
    };
    let rep = verify_program_constructive(prog);
    for sys in &prog.systems {
        if sys.name == token {
            return hover_markdown_json(&format!(
                "system `{}` — {} entities, {} contracts (E3: {})",
                sys.name,
                sys.entities.len(),
                sys.contracts.len(),
                if rep.passed { "passed" } else { "failed" }
            ));
        }
        for pr in &sys.principals {
            if pr.name == token {
                let flds: Vec<String> = pr
                    .fields
                    .iter()
                    .map(|f| format!("{}: {}", f.name, f.type_name))
                    .collect();
                return hover_markdown_json(&format!(
                    "principal `{}` — fields: {}{}",
                    pr.name,
                    flds.join(", "),
                    origin_tag("principal", &pr.name)
                ));
            }
        }
        for rf in &sys.refinements {
            if rf.name == token {
                return hover_markdown_json(&format!(
                    "refine `{}`: `{}` where `{}`{}",
                    rf.name,
                    rf.base_type,
                    rf.predicate.to_source(),
                    origin_tag("refinement", &rf.name)
                ));
            }
        }
        for pol in &sys.policies {
            if pol.name == token {
                let target = match &pol.field {
                    Some(f) => format!("{}.{f}", pol.entity),
                    None => pol.entity.clone(),
                };
                return hover_markdown_json(&format!(
                    "policy `{}` on `{target}`: `{}`{}",
                    pol.name,
                    pol.expr.to_source(),
                    origin_tag("policy", &pol.name)
                ));
            }
        }
        for ent in &sys.entities {
            if ent.name == token {
                let flds: Vec<String> = ent
                    .fields
                    .iter()
                    .map(|f| format!("{}: {}", f.name, f.type_name))
                    .collect();
                let trs: Vec<String> = ent.transitions.iter().map(|t| t.field.clone()).collect();
                let tr_note = if trs.is_empty() {
                    String::new()
                } else {
                    format!(" | transitions: {}", trs.join(", "))
                };
                return hover_markdown_json(&format!(
                    "entity `{}` — fields: {} | invariants: {}{}{}",
                    ent.name,
                    flds.join(", "),
                    ent.invariants.len(),
                    tr_note,
                    origin_tag("entity", &ent.name)
                ));
            }
        }
        for con in &sys.contracts {
            if con.name == token {
                return hover_markdown_json(&format!(
                    "contract `{}` — guarantees: {} | E3: {}{}",
                    con.name,
                    if con.guarantees.is_empty() {
                        "none".to_string()
                    } else {
                        con.guarantees.join(", ")
                    },
                    if rep.passed {
                        "proved_by_construction"
                    } else {
                        "unverified"
                    },
                    origin_tag("contract", &con.name)
                ));
            }
        }
    }
    if let Some(doc) = keyword_hover(token) {
        return hover_markdown_json(doc);
    }
    "null".to_string()
}

pub fn hover_to_json(source: &str, line: usize, col: usize) -> String {
    let Some(token) = token_at_cursor(source, line, col) else {
        return "null".to_string();
    };
    let Ok(prog) = parse_source(source) else {
        if let Some(doc) = keyword_hover(token) {
            return hover_markdown_json(doc);
        }
        return "null".to_string();
    };
    hover_in_program(&prog, token, None, "")
}

/// Hover lookup inside a virtual multi-file project JSON payload:
/// `{entry?, file?, line, col, files: {path: source}}`.
pub fn hover_project_to_json(req_json: &str) -> String {
    let Ok(req) = parse_json(req_json) else {
        return "null".to_string();
    };
    let Some(files_obj) = req.get("files").and_then(JsonValue::as_object) else {
        return "null".to_string();
    };
    let mut norm_files = BTreeMap::new();
    for (k, v) in files_obj {
        if let Some(s) = v.as_str() {
            norm_files.insert(normalize_virtual_path(k), s.to_string());
        }
    }
    let line = req
        .get("line")
        .and_then(JsonValue::as_i128)
        .and_then(|v| usize::try_from(v).ok())
        .unwrap_or(0);
    let col = req
        .get("col")
        .and_then(JsonValue::as_i128)
        .and_then(|v| usize::try_from(v).ok())
        .unwrap_or(0);
    let loaded = load_project_from_json_value(&req);
    let req_file = req
        .get("file")
        .and_then(JsonValue::as_str)
        .map(normalize_virtual_path)
        .filter(|s| !s.is_empty());
    let target_file = match (&req_file, &loaded) {
        (Some(f), _) => f.clone(),
        (None, Ok(lp)) => lp.entry.clone(),
        (None, Err(_)) => req
            .get("entry")
            .and_then(JsonValue::as_str)
            .map(normalize_virtual_path)
            .unwrap_or_else(|| "main.lx".to_string()),
    };
    let Some(src) = norm_files.get(&target_file) else {
        return "null".to_string();
    };
    let Some(token) = token_at_cursor(src, line, col) else {
        return "null".to_string();
    };
    match loaded {
        Ok(lp) => hover_in_program(&lp.program, token, Some(&lp.origin_file), &target_file),
        Err(_) => keyword_hover(token)
            .map(hover_markdown_json)
            .unwrap_or_else(|| "null".to_string()),
    }
}

fn pack_output(s: String) -> u64 {
    let boxed = s.into_bytes().into_boxed_slice();
    let len = boxed.len() as u64;
    let ptr = Box::into_raw(boxed) as *mut u8 as usize as u64;
    (ptr << 32) | (len & 0xffff_ffff)
}

#[no_mangle]
pub extern "C" fn wasm_alloc(len: usize) -> *mut u8 {
    if len == 0 {
        return std::ptr::null_mut();
    }
    let boxed = vec![0u8; len].into_boxed_slice();
    Box::into_raw(boxed) as *mut u8
}

#[no_mangle]
pub unsafe extern "C" fn wasm_dealloc(ptr: *mut u8, len: usize) {
    if !ptr.is_null() && len > 0 {
        let _ = Box::from_raw(std::ptr::slice_from_raw_parts_mut(ptr, len));
    }
}

#[no_mangle]
pub unsafe extern "C" fn wasm_analyze(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(ptr, len)
    };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(analyze_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_verify_cert(ptr: *const u8, len: usize, strict_no_oracle: i32) -> u64 {
    let slice = if ptr.is_null() || len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(ptr, len)
    };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(verify_cert_to_json(s, strict_no_oracle != 0))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_hover(ptr: *const u8, len: usize, line: usize, col: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(ptr, len)
    };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(hover_to_json(s, line, col))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_seed_state(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(ptr, len)
    };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(runtime::seed_state_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_execute(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(ptr, len)
    };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(runtime::execute_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_analyze_forge(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 { &[] } else { std::slice::from_raw_parts(ptr, len) };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(forge::analyze_forge_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_execute_forge(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 { &[] } else { std::slice::from_raw_parts(ptr, len) };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(forge::execute_forge_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_analyze_clay(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 { &[] } else { std::slice::from_raw_parts(ptr, len) };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(clay::analyze_clay_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_execute_clay(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 { &[] } else { std::slice::from_raw_parts(ptr, len) };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(clay::execute_clay_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_analyze_project(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 { &[] } else { std::slice::from_raw_parts(ptr, len) };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(analyze_project_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_hover_project(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 { &[] } else { std::slice::from_raw_parts(ptr, len) };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(hover_project_to_json(s))
}

#[no_mangle]
pub unsafe extern "C" fn wasm_seed_project(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 { &[] } else { std::slice::from_raw_parts(ptr, len) };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(runtime::seed_project_to_json(s))
}

fn import_error_json(msg: &str) -> String {
    let mut m = BTreeMap::new();
    m.insert("ok".to_string(), JsonValue::Bool(false));
    m.insert("error".to_string(), JsonValue::Str(msg.to_string()));
    m.insert("source_lx".to_string(), JsonValue::Str(String::new()));
    m.insert("lift_plan".to_string(), JsonValue::Array(Vec::new()));
    m.insert("verified_e3".to_string(), JsonValue::Bool(false));
    to_canonical_json(&JsonValue::Object(m))
}

/// Brownfield import entrypoint for browser Wasm:
/// `{kind: "sql"|"prisma"|"express", source: "...", name?: "..."}`.
pub fn import_to_json(req_json: &str) -> String {
    let req = match parse_json(req_json) {
        Ok(v) => v,
        Err(e) => return import_error_json(&format!("invalid JSON request: {e}")),
    };
    let kind = req.get("kind").and_then(JsonValue::as_str).unwrap_or("");
    let source = req.get("source").and_then(JsonValue::as_str).unwrap_or("");
    let name_opt = req
        .get("name")
        .and_then(JsonValue::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let res = match kind {
        "sql" => import_sql(source, name_opt),
        "prisma" => import_prisma(source, name_opt),
        "express" => import_express(source, name_opt),
        other => {
            return import_error_json(&format!(
                "unsupported import kind '{other}' (expected sql, prisma, or express)"
            ));
        }
    };
    match res {
        Ok(imported) => {
            let mut obj = imported.to_json().as_object().cloned().unwrap_or_default();
            obj.insert("ok".to_string(), JsonValue::Bool(true));
            to_canonical_json(&JsonValue::Object(obj))
        }
        Err(err) => import_error_json(&err),
    }
}

#[no_mangle]
pub unsafe extern "C" fn wasm_import(ptr: *const u8, len: usize) -> u64 {
    let slice = if ptr.is_null() || len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(ptr, len)
    };
    let s = std::str::from_utf8(slice).unwrap_or("");
    pack_output(import_to_json(s))
}

#[cfg(test)]
mod tests {
    use super::{analyze_to_json, import_to_json};
    use skylang_e3::json::{parse_json, JsonValue};

    #[test]
    fn import_to_json_supports_sql_prisma_and_express() {
        let cases = [
            (
                "sql",
                "CREATE TABLE wallets (id UUID PRIMARY KEY, balance BIGINT NOT NULL CHECK (balance >= 0));",
            ),
            (
                "prisma",
                "model Account {\n  id String @id @default(uuid())\n  orgId String\n  balance Int\n}\n",
            ),
            (
                "express",
                "app.post('/api/payouts', requireAuth, async (req, res) => {\n  const { id, amount } = req.body;\n  res.json({ ok: true });\n});\n",
            ),
        ];
        for (kind, src) in cases {
            let mut req = std::collections::BTreeMap::new();
            req.insert("kind".to_string(), JsonValue::Str(kind.to_string()));
            req.insert("source".to_string(), JsonValue::Str(src.to_string()));
            let raw = import_to_json(&skylang_e3::json::to_canonical_json(&JsonValue::Object(req)));
            let parsed = parse_json(&raw).expect("valid JSON");
            assert_eq!(parsed.get("ok").and_then(JsonValue::as_bool), Some(true), "{kind}: {raw}");
            assert_eq!(
                parsed.get("verified_e3").and_then(JsonValue::as_bool),
                Some(true),
                "{kind}: {raw}"
            );
            let lx = parsed
                .get("source_lx")
                .and_then(JsonValue::as_str)
                .unwrap_or("");
            assert!(!lx.is_empty(), "{kind} produced empty source_lx");
        }
    }

    #[test]
    fn analyze_desugars_v18_guards_and_emits_rust_and_go_fail_closed() {
        let fixed = r#"
system GuardedVault {
  dof: 1
  error NotFound
  error Forbidden
  error BadAmount
  error InsufficientFunds
  principal Operator {
    id: UUID
    orgId: UUID
    role: Enum(Viewer, Approver)
  }
  default principal Operator
  entity Vault {
    id: UUID
    orgId: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Vault>
  policy org_approver on Vault: actor.orgId == row.orgId && actor.role == Approver
  guard ApproverGuard(amt: Quantity) {
    ensure caller.role == Approver else reject(Forbidden)
    ensure amt >= 1 && amt <= 10000 else reject(BadAmount)
  }
  contract Withdraw(id: UUID, amount: Quantity) uses ApproverGuard(amount) {
    guarantee: Atomic
    onExecute {
      v = Db.get(Vault, id) else reject(NotFound)
      ensure caller.orgId == v.orgId else reject(Forbidden)
      let next_bal: Quantity = v.balance - amount
      ensure next_bal >= 0 else reject(InsufficientFunds)
      v.balance = next_bal
      Db.save(v)
    }
  }
}
"#;
        let ok_raw = analyze_to_json(fixed);
        let ok_val = parse_json(&ok_raw).expect("valid JSON");
        assert_eq!(ok_val.get("passed").and_then(JsonValue::as_bool), Some(true), "{ok_raw}");
        let rust_code = ok_val.get("emitted_rust").and_then(JsonValue::as_str).unwrap_or("");
        let go_code = ok_val.get("emitted_go").and_then(JsonValue::as_str).unwrap_or("");
        assert!(rust_code.contains("Router") && rust_code.contains("PgPool"), "missing Rust Axum preview");
        assert!(go_code.contains("package main") && go_code.contains("pgxpool"), "missing Go pgx preview");

        let buggy = fixed.replace(" uses ApproverGuard(amount)", "");
        let bad_raw = analyze_to_json(&buggy);
        let bad_val = parse_json(&bad_raw).expect("valid JSON");
        assert_eq!(bad_val.get("passed").and_then(JsonValue::as_bool), Some(false), "{bad_raw}");
        assert_eq!(bad_val.get("emitted_rust").and_then(JsonValue::as_str), Some(""));
        assert_eq!(bad_val.get("emitted_go").and_then(JsonValue::as_str), Some(""));
    }
}
