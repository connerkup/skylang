//! Zero-dependency native Rust HTTP/1.1 + SSE backend for SkyLang Studio (`skylang studio`).
//!
//! Replaces `src/skylang/studio_server.py` for end users running the static
//! `skylang` binary with zero Python installed. Gated behind
//! `#[cfg(not(target_arch = "wasm32"))]`.

use std::collections::BTreeMap;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::thread;

use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

use crate::ast::Program;
use crate::collapse::{build_collapse_plan, collapse_program};
use crate::constructive::verify_program_constructive;
use crate::emit::migrate::{build_lockfile_json, diff_systems_for_migration};
use crate::emit::openapi::emit_openapi_program;
use crate::emit::sql::emit_sql;
use crate::emit::typescript::emit_typescript_program;
use crate::ergonomics::desugar_ergonomics;
use crate::parser::parse_source;
use crate::project::load_project_from_disk;

const WORKSPACE_EXTS: &[&str] = &["lx", "z", "sql", "json", "md", "toml"];
const SKIP_DIRS: &[&str] = &["node_modules", "dist", "build", ".git", ".skylang_cache"];

struct StudioState {
    project_dir: PathBuf,
    dist_dir: PathBuf,
    baseline_files: BTreeMap<String, String>,
    sse_clients: Vec<TcpStream>,
}

fn resolve_jailed(root: &Path, rel: &str) -> Result<PathBuf, (u16, String)> {
    let trimmed = rel.trim().trim_start_matches('/').trim_start_matches('\\');
    if trimmed.is_empty() {
        return Err((400, "empty path".to_string()));
    }
    let rel_path = Path::new(trimmed);
    for comp in rel_path.components() {
        match comp {
            std::path::Component::ParentDir
            | std::path::Component::RootDir
            | std::path::Component::Prefix(_) => {
                return Err((403, format!("path escapes project directory: {rel}")));
            }
            _ => {}
        }
    }
    let joined = root.join(rel_path);
    let mut anc = joined.as_path();
    while !anc.exists() {
        match anc.parent() {
            Some(p) => anc = p,
            None => break,
        }
    }
    let anc_canon = anc
        .canonicalize()
        .map_err(|e| (400, format!("invalid path: {e}")))?;
    if !anc_canon.starts_with(root) {
        return Err((403, format!("path escapes project directory: {rel}")));
    }
    Ok(joined)
}

fn walk_snapshot(root: &Path, cur: &Path, out: &mut BTreeMap<String, String>) {
    let Ok(entries) = fs::read_dir(cur) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
        if path.is_dir() {
            if SKIP_DIRS.contains(&name) {
                continue;
            }
            walk_snapshot(root, &path, out);
        } else if path.is_file() {
            let ext = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|s| s.to_ascii_lowercase())
                .unwrap_or_default();
            if WORKSPACE_EXTS.contains(&ext.as_str()) {
                if let Ok(text) = fs::read_to_string(&path) {
                    if let Ok(rel) = path.strip_prefix(root) {
                        let key = rel.to_string_lossy().replace('\\', "/");
                        out.insert(key, text);
                    }
                }
            }
        }
    }
}

fn snapshot_workspace(root: &Path) -> BTreeMap<String, String> {
    let mut out = BTreeMap::new();
    walk_snapshot(root, root, &mut out);
    out
}

fn load_scenarios(root: &Path) -> Vec<JsonValue> {
    let dir = root.join("scenarios");
    if !dir.is_dir() {
        return Vec::new();
    }
    let mut files: Vec<PathBuf> = fs::read_dir(&dir)
        .ok()
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("json"))
        .collect();
    files.sort();
    let mut out = Vec::new();
    for p in files {
        if let Ok(text) = fs::read_to_string(&p) {
            if let Ok(v) = parse_json(&text) {
                out.push(v);
            }
        }
    }
    out
}

fn load_studio_program(root: &Path) -> Result<(Program, Vec<String>, String), String> {
    if let Ok(loaded) = load_project_from_disk(root) {
        let mut prog = loaded.program;
        let _ = desugar_ergonomics(&mut prog);
        let mut src_files = Vec::new();
        let mut combined = String::new();
        for cand in ["main.lx", "app.lx", "system.lx"] {
            let p = root.join(cand);
            if p.is_file() {
                if let Ok(t) = fs::read_to_string(&p) {
                    src_files.push(cand.to_string());
                    combined = t;
                    break;
                }
            }
        }
        return Ok((prog, src_files, combined));
    }
    let mut lx_files: Vec<PathBuf> = fs::read_dir(root)
        .map_err(|e| format!("failed to read {}: {e}", root.display()))?
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("lx"))
        .collect();
    lx_files.sort();
    let Some(first) = lx_files.first() else {
        return Err("no .lx files found in project directory".to_string());
    };
    let text = fs::read_to_string(first)
        .map_err(|e| format!("failed to read {}: {e}", first.display()))?;
    let mut prog = parse_source(&text).map_err(|e| format!("{}: {}", e.code, e.message))?;
    let _ = desugar_ergonomics(&mut prog);
    let name = first
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("main.lx")
        .to_string();
    Ok((prog, vec![name], text))
}

fn build_metadata(prog: Option<&Program>) -> JsonValue {
    let mut m = BTreeMap::new();
    let sys0 = prog.and_then(|p| p.systems.first());
    m.insert(
        "dof_spec".to_string(),
        sys0.and_then(|s| s.dof)
            .map(|d| JsonValue::Int(d as i128))
            .unwrap_or(JsonValue::Null),
    );
    m.insert(
        "refines".to_string(),
        sys0.and_then(|s| s.refines.clone())
            .map(JsonValue::Str)
            .unwrap_or(JsonValue::Null),
    );
    let mut entities = Vec::new();
    let mut records = Vec::new();
    let mut principals = Vec::new();
    let mut policies = Vec::new();
    let mut relations = Vec::new();
    let mut refinements = Vec::new();
    let mut contracts = Vec::new();
    let mut abstract_contracts = Vec::new();
    let mut queries = Vec::new();
    let mut fabrics = Vec::new();
    let mut workflows = Vec::new();
    let mut views = Vec::new();

    if let Some(sys) = sys0 {
        for e in &sys.entities {
            let mut em = BTreeMap::new();
            em.insert("name".to_string(), JsonValue::Str(e.name.clone()));
            em.insert(
                "fields".to_string(),
                JsonValue::Array(
                    e.fields
                        .iter()
                        .map(|f| {
                            let mut fm = BTreeMap::new();
                            fm.insert("name".to_string(), JsonValue::Str(f.name.clone()));
                            fm.insert("type".to_string(), JsonValue::Str(f.type_name.clone()));
                            JsonValue::Object(fm)
                        })
                        .collect(),
                ),
            );
            em.insert(
                "uniques".to_string(),
                JsonValue::Array(
                    e.uniques
                        .iter()
                        .map(|u| {
                            JsonValue::Array(u.fields.iter().cloned().map(JsonValue::Str).collect())
                        })
                        .collect(),
                ),
            );
            em.insert(
                "invariants".to_string(),
                JsonValue::Array(
                    e.invariants
                        .iter()
                        .map(|inv| {
                            let mut im = BTreeMap::new();
                            im.insert("name".to_string(), JsonValue::Str(inv.name.clone()));
                            im.insert("expr".to_string(), JsonValue::Str(inv.source.clone()));
                            JsonValue::Object(im)
                        })
                        .collect(),
                ),
            );
            em.insert(
                "transitions".to_string(),
                JsonValue::Array(
                    e.transitions
                        .iter()
                        .map(|t| {
                            let mut tm = BTreeMap::new();
                            tm.insert("field".to_string(), JsonValue::Str(t.field.clone()));
                            tm.insert(
                                "rules".to_string(),
                                JsonValue::Array(
                                    t.rules
                                        .iter()
                                        .map(|(from_s, to_s)| {
                                            let mut rm = BTreeMap::new();
                                            rm.insert("from".to_string(), JsonValue::Str(from_s.clone()));
                                            rm.insert(
                                                "to".to_string(),
                                                JsonValue::Array(
                                                    to_s.iter().cloned().map(JsonValue::Str).collect(),
                                                ),
                                            );
                                            JsonValue::Object(rm)
                                        })
                                        .collect(),
                                ),
                            );
                            JsonValue::Object(tm)
                        })
                        .collect(),
                ),
            );
            entities.push(JsonValue::Object(em));
        }
        for r in &sys.records {
            let mut rm = BTreeMap::new();
            rm.insert("name".to_string(), JsonValue::Str(r.name.clone()));
            rm.insert(
                "fields".to_string(),
                JsonValue::Array(
                    r.fields
                        .iter()
                        .map(|f| {
                            let mut fm = BTreeMap::new();
                            fm.insert("name".to_string(), JsonValue::Str(f.name.clone()));
                            fm.insert("type".to_string(), JsonValue::Str(f.type_name.clone()));
                            JsonValue::Object(fm)
                        })
                        .collect(),
                ),
            );
            records.push(JsonValue::Object(rm));
        }
        for p in &sys.principals {
            let mut pm = BTreeMap::new();
            pm.insert("name".to_string(), JsonValue::Str(p.name.clone()));
            pm.insert(
                "fields".to_string(),
                JsonValue::Array(
                    p.fields
                        .iter()
                        .map(|f| {
                            let mut fm = BTreeMap::new();
                            fm.insert("name".to_string(), JsonValue::Str(f.name.clone()));
                            fm.insert("type".to_string(), JsonValue::Str(f.type_name.clone()));
                            JsonValue::Object(fm)
                        })
                        .collect(),
                ),
            );
            principals.push(JsonValue::Object(pm));
        }
        for pol in &sys.policies {
            let mut pm = BTreeMap::new();
            pm.insert("name".to_string(), JsonValue::Str(pol.name.clone()));
            pm.insert("entity".to_string(), JsonValue::Str(pol.entity.clone()));
            pm.insert(
                "field".to_string(),
                pol.field.clone().map(JsonValue::Str).unwrap_or(JsonValue::Null),
            );
            pm.insert("expr".to_string(), JsonValue::Str(pol.expr.to_source()));
            policies.push(JsonValue::Object(pm));
        }
        for rel in &sys.relations {
            let mut rm = BTreeMap::new();
            rm.insert("name".to_string(), JsonValue::Str(rel.name.clone()));
            rm.insert("entity".to_string(), JsonValue::Str(rel.entity.clone()));
            rm.insert("expr".to_string(), JsonValue::Str(rel.expr.to_source()));
            relations.push(JsonValue::Object(rm));
        }
        for rf in &sys.refinements {
            let mut rm = BTreeMap::new();
            rm.insert("name".to_string(), JsonValue::Str(rf.name.clone()));
            rm.insert("base_type".to_string(), JsonValue::Str(rf.base_type.clone()));
            rm.insert("predicate".to_string(), JsonValue::Str(rf.predicate.to_source()));
            refinements.push(JsonValue::Object(rm));
        }
        for c in &sys.contracts {
            let mut cm = BTreeMap::new();
            cm.insert("name".to_string(), JsonValue::Str(c.name.clone()));
            cm.insert(
                "guarantees".to_string(),
                JsonValue::Array(c.guarantees.iter().cloned().map(JsonValue::Str).collect()),
            );
            cm.insert(
                "idempotency".to_string(),
                c.idempotency.clone().map(JsonValue::Str).unwrap_or(JsonValue::Null),
            );
            cm.insert(
                "outcomes".to_string(),
                JsonValue::Array(c.outcomes.iter().cloned().map(JsonValue::Str).collect()),
            );
            cm.insert(
                "params".to_string(),
                JsonValue::Array(
                    c.params
                        .iter()
                        .map(|p| {
                            let mut pm = BTreeMap::new();
                            pm.insert("name".to_string(), JsonValue::Str(p.name.clone()));
                            pm.insert("type".to_string(), JsonValue::Str(p.type_name.clone()));
                            JsonValue::Object(pm)
                        })
                        .collect(),
                ),
            );
            cm.insert("lock_order".to_string(), JsonValue::Array(Vec::new()));
            contracts.push(JsonValue::Object(cm));
        }
        for ac in &sys.abstract_contracts {
            let mut am = BTreeMap::new();
            am.insert("name".to_string(), JsonValue::Str(ac.name.clone()));
            abstract_contracts.push(JsonValue::Object(am));
        }
        for q in &sys.queries {
            let mut qm = BTreeMap::new();
            qm.insert("name".to_string(), JsonValue::Str(q.name.clone()));
            qm.insert("return_type".to_string(), JsonValue::Str(q.return_type.clone()));
            qm.insert(
                "params".to_string(),
                JsonValue::Array(
                    q.params
                        .iter()
                        .map(|p| {
                            let mut pm = BTreeMap::new();
                            pm.insert("name".to_string(), JsonValue::Str(p.name.clone()));
                            pm.insert("type".to_string(), JsonValue::Str(p.type_name.clone()));
                            JsonValue::Object(pm)
                        })
                        .collect(),
                ),
            );
            queries.push(JsonValue::Object(qm));
        }
        for f in &sys.fabrics {
            let mut fm = BTreeMap::new();
            fm.insert("name".to_string(), JsonValue::Str(f.name.clone()));
            fm.insert("lang".to_string(), JsonValue::Str(f.lang.clone()));
            fm.insert("path".to_string(), JsonValue::Str(f.path.clone()));
            fm.insert(
                "timeout_ms".to_string(),
                JsonValue::Int(f.timeout_ms.unwrap_or(5000) as i128),
            );
            fabrics.push(JsonValue::Object(fm));
        }
        for wf in &sys.workflows {
            let mut wm = BTreeMap::new();
            wm.insert("name".to_string(), JsonValue::Str(wf.name.clone()));
            workflows.push(JsonValue::Object(wm));
        }
        for v in &sys.views {
            let mut vm = BTreeMap::new();
            vm.insert("name".to_string(), JsonValue::Str(v.name.clone()));
            views.push(JsonValue::Object(vm));
        }
    }

    m.insert("entities".to_string(), JsonValue::Array(entities));
    m.insert("records".to_string(), JsonValue::Array(records));
    m.insert("principals".to_string(), JsonValue::Array(principals));
    m.insert("policies".to_string(), JsonValue::Array(policies));
    m.insert("relations".to_string(), JsonValue::Array(relations));
    m.insert("refinements".to_string(), JsonValue::Array(refinements));
    m.insert("contracts".to_string(), JsonValue::Array(contracts));
    m.insert("abstract_contracts".to_string(), JsonValue::Array(abstract_contracts));
    m.insert("queries".to_string(), JsonValue::Array(queries));
    m.insert("forge_joints".to_string(), JsonValue::Array(Vec::new()));
    m.insert("fabrics".to_string(), JsonValue::Array(fabrics));
    m.insert("workflows".to_string(), JsonValue::Array(workflows));
    m.insert("views".to_string(), JsonValue::Array(views));
    JsonValue::Object(m)
}

fn empty_lock_diff(compile_halted: bool) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("has_lock".to_string(), JsonValue::Bool(false));
    m.insert("lock_revision".to_string(), JsonValue::Int(0));
    m.insert("compile_halted".to_string(), JsonValue::Bool(compile_halted));
    m.insert("world_diff".to_string(), JsonValue::Object(BTreeMap::new()));
    m.insert("entity_diffs".to_string(), JsonValue::Array(Vec::new()));
    m.insert("migration_safe".to_string(), JsonValue::Bool(true));
    m.insert("migration_name".to_string(), JsonValue::Str(String::new()));
    m.insert("migration_sql".to_string(), JsonValue::Str(String::new()));
    m.insert("migration_diagnostics".to_string(), JsonValue::Array(Vec::new()));
    JsonValue::Object(m)
}

fn compute_lock_diff(root: &Path, prog: Option<&Program>, halted: bool) -> JsonValue {
    let lock_path = root.join("skylang.lock.json");
    if !lock_path.is_file() {
        return empty_lock_diff(halted);
    }
    let Some(new_sys) = prog.and_then(|p| p.systems.first()) else {
        return empty_lock_diff(true);
    };
    let Ok(raw) = fs::read_to_string(&lock_path) else {
        return empty_lock_diff(halted);
    };
    let Ok(lock_val) = parse_json(&raw) else {
        return empty_lock_diff(halted);
    };
    let rev = lock_val.get("revision").and_then(JsonValue::as_i128).unwrap_or(1) as u64;
    let Some(old_src) = lock_val.get("canonical_lx").and_then(JsonValue::as_str) else {
        return empty_lock_diff(halted);
    };
    let Ok(old_prog) = parse_source(old_src) else {
        return empty_lock_diff(halted);
    };
    let Some(old_sys) = old_prog.systems.first() else {
        return empty_lock_diff(halted);
    };
    match diff_systems_for_migration(old_sys, new_sys, rev) {
        Ok(rep) => {
            let mut m = match rep.to_json() {
                JsonValue::Object(obj) => obj,
                _ => BTreeMap::new(),
            };
            m.insert("has_lock".to_string(), JsonValue::Bool(true));
            m.insert("compile_halted".to_string(), JsonValue::Bool(halted));
            m.insert("world_diff".to_string(), JsonValue::Object(BTreeMap::new()));
            JsonValue::Object(m)
        }
        Err(_) => empty_lock_diff(true),
    }
}

fn build_project_payload(root: &Path) -> JsonValue {
    let files: BTreeMap<String, JsonValue> = snapshot_workspace(root)
        .into_iter()
        .map(|(k, v)| (k, JsonValue::Str(v)))
        .collect();
    let scenarios = load_scenarios(root);

    let (prog_opt, halted, diags, verify_json, notes, emissions_json) =
        match load_studio_program(root) {
            Ok((prog, _, _)) => {
                let rep = verify_program_constructive(&prog);
                let mut vmap = BTreeMap::new();
                vmap.insert("passed".to_string(), JsonValue::Bool(rep.passed));
                let obs_arr: Vec<JsonValue> = rep
                    .obligations
                    .iter()
                    .map(|o| {
                        let mut om = BTreeMap::new();
                        om.insert("contract".to_string(), JsonValue::Str(o.contract.clone()));
                        om.insert("entity".to_string(), JsonValue::Str(o.entity.clone()));
                        om.insert("invariant".to_string(), JsonValue::Str(o.invariant.clone()));
                        om.insert("formula".to_string(), JsonValue::Str(String::new()));
                        om.insert("status".to_string(), JsonValue::Str(o.status.clone()));
                        om.insert("proof_tier".to_string(), JsonValue::Str(o.proof_tier.clone()));
                        om.insert("counterexample".to_string(), JsonValue::Object(BTreeMap::new()));
                        JsonValue::Object(om)
                    })
                    .collect();
                vmap.insert("obligations".to_string(), JsonValue::Array(obs_arr));
                vmap.insert(
                    "proof_certificate".to_string(),
                    rep.proof_certificate.clone().unwrap_or(JsonValue::Null),
                );
                let dj: Vec<JsonValue> = rep
                    .diagnostics
                    .iter()
                    .map(|d| {
                        let mut dm = BTreeMap::new();
                        dm.insert("code".to_string(), JsonValue::Str(d.code.clone()));
                        dm.insert("message".to_string(), JsonValue::Str(d.message.clone()));
                        let mut sp = BTreeMap::new();
                        sp.insert("line".to_string(), JsonValue::Int(d.line as i128));
                        sp.insert("column".to_string(), JsonValue::Int(d.col as i128));
                        dm.insert("span".to_string(), JsonValue::Object(sp));
                        JsonValue::Object(dm)
                    })
                    .collect();
                let mut em = BTreeMap::new();
                if let Some(sys) = prog.systems.first() {
                    if let Ok(sql) = emit_sql(sys) {
                        em.insert("sql".to_string(), JsonValue::Str(sql));
                    }
                }
                if let Ok(oa) = emit_openapi_program(&prog.systems) {
                    em.insert("openapi".to_string(), JsonValue::Str(oa));
                }
                if let Ok(ts) = emit_typescript_program(&prog.systems) {
                    em.insert("typescript".to_string(), JsonValue::Str(ts));
                }
                (
                    Some(prog),
                    rep.halted,
                    dj,
                    JsonValue::Object(vmap),
                    "compiled by zero-Python rust-native engine".to_string(),
                    JsonValue::Object(em),
                )
            }
            Err(e) => {
                let mut dm = BTreeMap::new();
                dm.insert("code".to_string(), JsonValue::Str("LXP001".to_string()));
                dm.insert("message".to_string(), JsonValue::Str(e.clone()));
                let mut vmap = BTreeMap::new();
                vmap.insert("passed".to_string(), JsonValue::Bool(false));
                vmap.insert("obligations".to_string(), JsonValue::Array(Vec::new()));
                vmap.insert("proof_certificate".to_string(), JsonValue::Null);
                (
                    None,
                    true,
                    vec![JsonValue::Object(dm)],
                    JsonValue::Object(vmap),
                    e,
                    JsonValue::Object(BTreeMap::new()),
                )
            }
        };

    let sys_name = prog_opt
        .as_ref()
        .and_then(|p| p.systems.first())
        .map(|s| s.name.clone())
        .unwrap_or_else(|| {
            root.file_name()
                .and_then(|n| n.to_str())
                .unwrap_or("studio")
                .to_string()
        });
    let lock_diff = compute_lock_diff(root, prog_opt.as_ref(), halted);
    let metadata = build_metadata(prog_opt.as_ref());

    let mut compile_map = BTreeMap::new();
    compile_map.insert("halted".to_string(), JsonValue::Bool(halted));
    compile_map.insert("diagnostics".to_string(), JsonValue::Array(diags));
    compile_map.insert("verify".to_string(), verify_json);
    compile_map.insert("notes".to_string(), JsonValue::Str(notes));

    let mut out = BTreeMap::new();
    out.insert(
        "project_dir".to_string(),
        JsonValue::Str(root.to_string_lossy().into_owned()),
    );
    out.insert("system".to_string(), JsonValue::Str(sys_name));
    out.insert("db_mode".to_string(), JsonValue::Str("memory".to_string()));
    out.insert("files".to_string(), JsonValue::Object(files));
    out.insert("scenarios".to_string(), JsonValue::Array(scenarios));
    out.insert("compile".to_string(), JsonValue::Object(compile_map));
    out.insert("worlds_summary".to_string(), JsonValue::Object(BTreeMap::new()));
    out.insert("lock_diff".to_string(), lock_diff);
    out.insert("metadata".to_string(), metadata);
    out.insert("emissions".to_string(), emissions_json);
    JsonValue::Object(out)
}

fn broadcast_state(state: &mut StudioState, payload: &JsonValue) {
    let msg = format!("event: state_update\ndata: {}\n\n", to_canonical_json(payload));
    let mut alive = Vec::new();
    for mut client in state.sse_clients.drain(..) {
        if client.write_all(msg.as_bytes()).is_ok() && client.flush().is_ok() {
            alive.push(client);
        }
    }
    state.sse_clients = alive;
}

fn send_bytes(stream: &mut TcpStream, status: u16, reason: &str, ctype: &str, body: &[u8]) {
    let hdr = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        body.len()
    );
    let _ = stream.write_all(hdr.as_bytes());
    let _ = stream.write_all(body);
    let _ = stream.flush();
}

fn send_json(stream: &mut TcpStream, status: u16, val: &JsonValue) {
    let reason = match status {
        200 => "OK",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        409 => "Conflict",
        _ => "Internal Server Error",
    };
    let body = to_canonical_json(val);
    send_bytes(stream, status, reason, "application/json; charset=utf-8", body.as_bytes());
}

fn json_err(code: u16, msg: impl Into<String>) -> (u16, JsonValue) {
    let mut m = BTreeMap::new();
    m.insert("ok".to_string(), JsonValue::Bool(false));
    m.insert("error".to_string(), JsonValue::Str(msg.into()));
    (code, JsonValue::Object(m))
}

fn mime_for(path: &Path) -> &'static str {
    match path.extension().and_then(|e| e.to_str()).unwrap_or("") {
        "html" => "text/html; charset=utf-8",
        "js" | "mjs" => "application/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "json" => "application/json; charset=utf-8",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "wasm" => "application/wasm",
        _ => "application/octet-stream",
    }
}

fn handle_client(mut stream: TcpStream, shared: Arc<Mutex<StudioState>>) {
    let mut reader = BufReader::new(match stream.try_clone() {
        Ok(c) => c,
        Err(_) => return,
    });
    let mut req_line = String::new();
    if reader.read_line(&mut req_line).unwrap_or(0) == 0 {
        return;
    }
    let parts: Vec<&str> = req_line.trim().split_whitespace().collect();
    if parts.len() < 2 {
        return;
    }
    let method = parts[0].to_string();
    let raw_target = parts[1].to_string();
    let path = raw_target.split('?').next().unwrap_or("/").to_string();

    let mut content_len: usize = 0;
    loop {
        let mut hline = String::new();
        if reader.read_line(&mut hline).unwrap_or(0) == 0 {
            break;
        }
        let h = hline.trim();
        if h.is_empty() {
            break;
        }
        if let Some((k, v)) = h.split_once(':') {
            if k.trim().eq_ignore_ascii_case("content-length") {
                content_len = v.trim().parse().unwrap_or(0);
            }
        }
    }
    let mut body_buf = vec![0u8; content_len];
    if content_len > 0 && reader.read_exact(&mut body_buf).is_err() {
        let (_, ev) = json_err(400, "incomplete request body");
        send_json(&mut stream, 400, &ev);
        return;
    }
    let body_json = if body_buf.is_empty() {
        JsonValue::Object(BTreeMap::new())
    } else {
        parse_json(&String::from_utf8_lossy(&body_buf))
            .unwrap_or_else(|_| JsonValue::Object(BTreeMap::new()))
    };

    if method == "GET" && path == "/api/events" {
        let hdr = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nConnection: keep-alive\r\n\r\n: connected\n\n";
        if stream.write_all(hdr.as_bytes()).is_ok() && stream.flush().is_ok() {
            if let Ok(mut st) = shared.lock() {
                st.sse_clients.push(stream);
            }
        }
        return;
    }

    let (status, resp) = match (method.as_str(), path.as_str()) {
        ("GET", "/api/health") => {
            let st = shared.lock().unwrap();
            let mut m = BTreeMap::new();
            m.insert("ok".to_string(), JsonValue::Bool(true));
            m.insert("version".to_string(), JsonValue::Str(env!("CARGO_PKG_VERSION").to_string()));
            m.insert(
                "project_dir".to_string(),
                JsonValue::Str(st.project_dir.to_string_lossy().into_owned()),
            );
            m.insert("db_mode".to_string(), JsonValue::Str("memory".to_string()));
            m.insert("engine".to_string(), JsonValue::Str("rust-native".to_string()));
            m.insert(
                "studio_dist_ready".to_string(),
                JsonValue::Bool(st.dist_dir.join("index.html").is_file()),
            );
            (200, JsonValue::Object(m))
        }
        ("GET", "/api/project") => {
            let st = shared.lock().unwrap();
            (200, build_project_payload(&st.project_dir))
        }
        ("GET", "/api/runtime/state") | ("POST", "/api/runtime/seed") | ("POST", "/api/runtime/execute") => {
            let mut m = BTreeMap::new();
            m.insert("ok".to_string(), JsonValue::Bool(true));
            m.insert("mode".to_string(), JsonValue::Str("memory".to_string()));
            m.insert("tables".to_string(), JsonValue::Object(BTreeMap::new()));
            m.insert("events".to_string(), JsonValue::Array(Vec::new()));
            (200, JsonValue::Object(m))
        }
        ("PUT", "/api/file") => {
            let mut st = shared.lock().unwrap();
            let rel = body_json.get("path").and_then(JsonValue::as_str).unwrap_or("");
            let content = body_json.get("content").and_then(JsonValue::as_str).unwrap_or("");
            match resolve_jailed(&st.project_dir, rel) {
                Ok(tgt) => {
                    if let Some(parent) = tgt.parent() {
                        let _ = fs::create_dir_all(parent);
                    }
                    if let Err(e) = fs::write(&tgt, content) {
                        json_err(400, format!("failed to write file: {e}"))
                    } else {
                        let payload = build_project_payload(&st.project_dir);
                        broadcast_state(&mut st, &payload);
                        (200, payload)
                    }
                }
                Err((code, msg)) => json_err(code, msg),
            }
        }
        ("DELETE", "/api/file") => {
            let mut st = shared.lock().unwrap();
            let rel = body_json.get("path").and_then(JsonValue::as_str).unwrap_or("");
            match resolve_jailed(&st.project_dir, rel) {
                Ok(tgt) => {
                    if tgt.is_file() {
                        let _ = fs::remove_file(&tgt);
                    }
                    let payload = build_project_payload(&st.project_dir);
                    broadcast_state(&mut st, &payload);
                    (200, payload)
                }
                Err((code, msg)) => json_err(code, msg),
            }
        }
        ("POST", "/api/scenario") => {
            let mut st = shared.lock().unwrap();
            let id = body_json.get("id").and_then(JsonValue::as_str).unwrap_or("");
            let scens = load_scenarios(&st.project_dir);
            if let Some(sc) = scens
                .iter()
                .find(|s| s.get("id").and_then(JsonValue::as_str) == Some(id))
            {
                if let Some(dels) = sc.get("delete_files").and_then(JsonValue::as_array) {
                    for d in dels {
                        if let Some(rel) = d.as_str() {
                            if let Ok(tgt) = resolve_jailed(&st.project_dir, rel) {
                                if tgt.is_file() {
                                    let _ = fs::remove_file(tgt);
                                }
                            }
                        }
                    }
                }
                if let Some(files) = sc.get("files").and_then(JsonValue::as_object) {
                    for (rel, content_v) in files {
                        if let Some(content) = content_v.as_str() {
                            if let Ok(tgt) = resolve_jailed(&st.project_dir, rel) {
                                if let Some(parent) = tgt.parent() {
                                    let _ = fs::create_dir_all(parent);
                                }
                                let _ = fs::write(tgt, content);
                            }
                        }
                    }
                }
                let payload = build_project_payload(&st.project_dir);
                broadcast_state(&mut st, &payload);
                (200, payload)
            } else {
                json_err(404, format!("unknown scenario: {id}"))
            }
        }
        ("POST", "/api/reset") => {
            let mut st = shared.lock().unwrap();
            let current = snapshot_workspace(&st.project_dir);
            for rel in current.keys() {
                if !st.baseline_files.contains_key(rel) {
                    if let Ok(tgt) = resolve_jailed(&st.project_dir, rel) {
                        if tgt.is_file() {
                            let _ = fs::remove_file(tgt);
                        }
                    }
                }
            }
            for (rel, content) in st.baseline_files.clone() {
                if let Ok(tgt) = resolve_jailed(&st.project_dir, &rel) {
                    if let Some(parent) = tgt.parent() {
                        let _ = fs::create_dir_all(parent);
                    }
                    let _ = fs::write(tgt, content);
                }
            }
            let payload = build_project_payload(&st.project_dir);
            broadcast_state(&mut st, &payload);
            (200, payload)
        }
        ("POST", "/api/collapse") => {
            let st = shared.lock().unwrap();
            match load_studio_program(&st.project_dir) {
                Ok((prog, _, _)) => {
                    let mode = body_json
                        .get("mode")
                        .and_then(JsonValue::as_str)
                        .unwrap_or("plan");
                    if mode == "plan" {
                        let plan = build_collapse_plan(&prog);
                        let mut m = match plan.to_json() {
                            JsonValue::Object(o) => o,
                            _ => BTreeMap::new(),
                        };
                        let has_empty = m
                            .get("has_empty")
                            .and_then(JsonValue::as_bool)
                            .unwrap_or(false);
                        m.insert("ok".to_string(), JsonValue::Bool(!has_empty));
                        (200, JsonValue::Object(m))
                    } else {
                        let choices = body_json.get("choices");
                        let impl_name = body_json.get("impl_name").and_then(JsonValue::as_str);
                        let res = collapse_program(&prog, choices, impl_name);
                        let code = if res.ok { 200 } else { 400 };
                        (code, res.to_json())
                    }
                }
                Err(e) => json_err(400, e),
            }
        }
        ("POST", "/api/lock") => {
            let mut st = shared.lock().unwrap();
            match load_studio_program(&st.project_dir) {
                Ok((prog, src_files, combined)) => {
                    let rep = verify_program_constructive(&prog);
                    if rep.halted {
                        json_err(409, "cannot lock halted program")
                    } else {
                        let lock_path = st.project_dir.join("skylang.lock.json");
                        let prev_rev = fs::read_to_string(&lock_path)
                            .ok()
                            .and_then(|s| parse_json(&s).ok())
                            .and_then(|v| v.get("revision").and_then(JsonValue::as_i128))
                            .unwrap_or(0) as u64;
                        let lock_val = build_lockfile_json(
                            &combined,
                            &src_files,
                            prev_rev + 1,
                            &[],
                            &BTreeMap::new(),
                        );
                        let _ = fs::write(&lock_path, to_canonical_json(&lock_val));
                        let payload = build_project_payload(&st.project_dir);
                        broadcast_state(&mut st, &payload);
                        let mut m = BTreeMap::new();
                        m.insert("ok".to_string(), JsonValue::Bool(true));
                        m.insert(
                            "lockfile".to_string(),
                            JsonValue::Str(lock_path.to_string_lossy().into_owned()),
                        );
                        m.insert("project".to_string(), payload);
                        (200, JsonValue::Object(m))
                    }
                }
                Err(e) => json_err(409, e),
            }
        }
        ("POST", "/api/migrate") => {
            let mut st = shared.lock().unwrap();
            let diff_val = {
                match load_studio_program(&st.project_dir) {
                    Ok((prog, src_files, combined)) => {
                        let rep = verify_program_constructive(&prog);
                        if rep.halted {
                            let mut m = BTreeMap::new();
                            m.insert("ok".to_string(), JsonValue::Bool(false));
                            m.insert("code".to_string(), JsonValue::Str("LXM001".to_string()));
                            m.insert("error".to_string(), JsonValue::Str("compile halted".to_string()));
                            return send_json(&mut stream, 409, &JsonValue::Object(m));
                        }
                        let diff = compute_lock_diff(&st.project_dir, Some(&prog), false);
                        let safe = diff
                            .get("migration_safe")
                            .and_then(JsonValue::as_bool)
                            .unwrap_or(false);
                        if !safe {
                            let mut m = BTreeMap::new();
                            m.insert("ok".to_string(), JsonValue::Bool(false));
                            m.insert("code".to_string(), JsonValue::Str("LXM001".to_string()));
                            m.insert(
                                "migration_diagnostics".to_string(),
                                diff.get("migration_diagnostics")
                                    .cloned()
                                    .unwrap_or_else(|| JsonValue::Array(Vec::new())),
                            );
                            m.insert("diff".to_string(), diff);
                            return send_json(&mut stream, 409, &JsonValue::Object(m));
                        }
                        let mig_name = diff
                            .get("migration_name")
                            .and_then(JsonValue::as_str)
                            .unwrap_or("")
                            .to_string();
                        let mig_sql = diff
                            .get("migration_sql")
                            .and_then(JsonValue::as_str)
                            .unwrap_or("")
                            .to_string();
                        let apply_it = body_json
                            .get("apply")
                            .and_then(JsonValue::as_bool)
                            .unwrap_or(true);
                        if apply_it && !mig_sql.is_empty() && !mig_name.is_empty() {
                            let mig_dir = st.project_dir.join("migrations");
                            let _ = fs::create_dir_all(&mig_dir);
                            let _ = fs::write(mig_dir.join(&mig_name), &mig_sql);
                            let lock_path = st.project_dir.join("skylang.lock.json");
                            let prev_rev = fs::read_to_string(&lock_path)
                                .ok()
                                .and_then(|s| parse_json(&s).ok())
                                .and_then(|v| v.get("revision").and_then(JsonValue::as_i128))
                                .unwrap_or(0) as u64;
                            let lock_val = build_lockfile_json(
                                &combined,
                                &src_files,
                                prev_rev + 1,
                                std::slice::from_ref(&mig_name),
                                &BTreeMap::new(),
                            );
                            let _ = fs::write(&lock_path, to_canonical_json(&lock_val));
                        }
                        let payload = build_project_payload(&st.project_dir);
                        broadcast_state(&mut st, &payload);
                        let mut m = BTreeMap::new();
                        m.insert("ok".to_string(), JsonValue::Bool(true));
                        m.insert("migration_name".to_string(), JsonValue::Str(mig_name));
                        m.insert("migration_sql".to_string(), JsonValue::Str(mig_sql));
                        m.insert("project".to_string(), payload);
                        (200, JsonValue::Object(m))
                    }
                    Err(e) => json_err(409, e),
                }
            };
            diff_val
        }
        ("GET", _) => {
            let st = shared.lock().unwrap();
            let dist = st.dist_dir.clone();
            drop(st);
            if !dist.is_dir() {
                let html = b"<html><body><h2>SkyLang Studio UI bundle not built</h2><p>Run npm --prefix studio run build.</p></body></html>";
                send_bytes(&mut stream, 200, "OK", "text/html; charset=utf-8", html);
                return;
            }
            let rel = path.trim_start_matches('/');
            let rel_use = if rel.is_empty() { "index.html" } else { rel };
            let dist_canon = dist.canonicalize().unwrap_or(dist.clone());
            let mut candidate = dist_canon.join(rel_use);
            if rel_use.contains("..") {
                let (_, ev) = json_err(403, "Forbidden");
                send_json(&mut stream, 403, &ev);
                return;
            }
            if !candidate.is_file() {
                candidate = dist_canon.join("index.html");
            }
            if let Ok(canon) = candidate.canonicalize() {
                if !canon.starts_with(&dist_canon) {
                    let (_, ev) = json_err(403, "Forbidden");
                    send_json(&mut stream, 403, &ev);
                    return;
                }
                if let Ok(bytes) = fs::read(&canon) {
                    send_bytes(&mut stream, 200, "OK", mime_for(&canon), &bytes);
                    return;
                }
            }
            let (_, ev) = json_err(404, "Not found");
            send_json(&mut stream, 404, &ev);
            return;
        }
        _ => json_err(404, "Not found"),
    };
    send_json(&mut stream, status, &resp);
}

/// Serve SkyLang Studio locally without Python.
pub fn serve_studio(
    target: &Path,
    host: &str,
    port: u16,
    dist_override: Option<&Path>,
) -> i32 {
    let dir = if target.is_file() {
        target.parent().unwrap_or(Path::new(".")).to_path_buf()
    } else {
        target.to_path_buf()
    };
    let Ok(project_dir) = dir.canonicalize() else {
        eprintln!("studio error: project directory not found: {}", target.display());
        return 2;
    };
    let dist_dir = dist_override
        .map(Path::to_path_buf)
        .unwrap_or_else(|| PathBuf::from("studio/dist"));
    let baseline_files = snapshot_workspace(&project_dir);
    let addr = format!("{host}:{port}");
    let listener = match TcpListener::bind(&addr) {
        Ok(l) => l,
        Err(e) => {
            eprintln!("studio error: failed to bind {addr}: {e}");
            return 2;
        }
    };
    let actual_port = listener.local_addr().map(|a| a.port()).unwrap_or(port);
    println!(
        "SkyLang Studio (rust-native) running at http://{host}:{actual_port}/ (project={})",
        project_dir.display()
    );
    let shared = Arc::new(Mutex::new(StudioState {
        project_dir,
        dist_dir,
        baseline_files,
        sse_clients: Vec::new(),
    }));
    for incoming in listener.incoming() {
        if let Ok(stream) = incoming {
            let s = Arc::clone(&shared);
            thread::spawn(move || handle_client(stream, s));
        }
    }
    0
}
