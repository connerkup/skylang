//! Zero-dependency native Model Context Protocol (MCP) JSON-RPC 2.0 server over stdio.
//!
//! Supports both newline-delimited JSON (`ndjson`) and `Content-Length:` framed
//! stdio messages, echoing the client's framing. Exposes deterministic guardrail
//! tools returning `skylang.repair.v1` payloads with zero Python dependency.

use std::collections::BTreeMap;
use std::fs;
use std::io::{self, BufRead, BufReader, BufWriter, Read, Write};
use std::path::{Component, Path, PathBuf};

use skylang_e3::certificate::verify_proof_certificate;
use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

use crate::ast::Refinement;
use crate::collapse::{build_collapse_plan, build_repair_payload, collapse_program};
use crate::constructive::verify_program_constructive;
use crate::contract_ir::try_contract_ir;
use crate::emit::migrate::diff_systems_for_migration_with_entailment;
use crate::ergonomics::desugar_ergonomics;
use crate::parser::parse_source;
use crate::project::{load_project_from_disk, ProjectError};
use crate::smt;

const SUPPORTED_PROTOCOL_VERSIONS: &[&str] = &["2025-06-18", "2025-03-26", "2024-11-05"];

fn strip_win_verbatim(p: &Path) -> PathBuf {
    let s = p.to_string_lossy();
    if let Some(rest) = s.strip_prefix(r"\\?\") {
        PathBuf::from(rest)
    } else {
        p.to_path_buf()
    }
}

fn normalize_path(path: &Path) -> PathBuf {
    if path.exists() {
        if let Ok(c) = fs::canonicalize(path) {
            return strip_win_verbatim(&c);
        }
    }
    let mut existing = path;
    let mut tail: Vec<Component<'_>> = Vec::new();
    while !existing.exists() {
        if let Some(parent) = existing.parent() {
            if let Some(last) = existing.components().next_back() {
                tail.push(last);
            }
            if parent == existing {
                break;
            }
            existing = parent;
        } else {
            break;
        }
    }
    let mut base = if existing.exists() {
        fs::canonicalize(existing)
            .map(|c| strip_win_verbatim(&c))
            .unwrap_or_else(|_| existing.to_path_buf())
    } else {
        existing.to_path_buf()
    };
    for comp in tail.into_iter().rev() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                base.pop();
            }
            other => base.push(other.as_os_str()),
        }
    }
    base
}

fn resolve_confined_path(
    raw: &str,
    workspace_root: Option<&Path>,
    must_exist: bool,
) -> Result<PathBuf, String> {
    if raw.trim().is_empty() {
        return Err("path argument must be a non-empty string".to_string());
    }
    if raw.contains('\0') {
        return Err("path contains NUL byte".to_string());
    }
    let candidate = Path::new(raw);
    let combined = if !candidate.is_absolute() {
        if let Some(root) = workspace_root {
            root.join(candidate)
        } else {
            candidate.to_path_buf()
        }
    } else {
        candidate.to_path_buf()
    };
    let resolved = normalize_path(&combined);
    if let Some(root) = workspace_root {
        let canon_root = normalize_path(root);
        if !resolved.starts_with(&canon_root) {
            return Err(format!(
                "path '{}' escapes configured workspace root '{}'",
                raw,
                canon_root.display()
            ));
        }
    }
    if must_exist && !resolved.exists() {
        return Err(format!("path not found: {}", resolved.display()));
    }
    Ok(resolved)
}

fn load_target_program(path: &Path) -> Result<crate::ast::Program, ProjectError> {
    if path.is_dir() {
        load_project_from_disk(path).map(|p| p.program)
    } else {
        let src = fs::read_to_string(path).map_err(|e| ProjectError {
            code: "LXP001".to_string(),
            message: format!("failed to read {}: {e}", path.display()),
            file: Some(path.display().to_string()),
            line: 1,
            col: 1,
        })?;
        parse_source(&src).map_err(|e| ProjectError::from_parse(Some(path.display().to_string()), e))
    }
}

fn tool_ok(payload: JsonValue) -> JsonValue {
    let text = to_canonical_json(&payload);
    let mut content_item = BTreeMap::new();
    content_item.insert("type".to_string(), JsonValue::Str("text".to_string()));
    content_item.insert("text".to_string(), JsonValue::Str(text));
    let mut res = BTreeMap::new();
    res.insert("content".to_string(), JsonValue::Array(vec![JsonValue::Object(content_item)]));
    res.insert("structuredContent".to_string(), payload);
    res.insert("isError".to_string(), JsonValue::Bool(false));
    JsonValue::Object(res)
}

fn tool_err(message: String) -> JsonValue {
    let mut content_item = BTreeMap::new();
    content_item.insert("type".to_string(), JsonValue::Str("text".to_string()));
    content_item.insert("text".to_string(), JsonValue::Str(message));
    let mut res = BTreeMap::new();
    res.insert("content".to_string(), JsonValue::Array(vec![JsonValue::Object(content_item)]));
    res.insert("isError".to_string(), JsonValue::Bool(true));
    JsonValue::Object(res)
}

fn prop(ty: &str, desc: &str) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("type".to_string(), JsonValue::Str(ty.to_string()));
    m.insert("description".to_string(), JsonValue::Str(desc.to_string()));
    JsonValue::Object(m)
}

fn tool_def(name: &str, description: &str, props: Vec<(&str, JsonValue)>, required: Vec<&str>) -> JsonValue {
    let mut props_map = BTreeMap::new();
    for (k, v) in props {
        props_map.insert(k.to_string(), v);
    }
    let mut schema = BTreeMap::new();
    schema.insert("type".to_string(), JsonValue::Str("object".to_string()));
    schema.insert("properties".to_string(), JsonValue::Object(props_map));
    if !required.is_empty() {
        schema.insert(
            "required".to_string(),
            JsonValue::Array(required.into_iter().map(|s| JsonValue::Str(s.to_string())).collect()),
        );
    }
    let mut tool = BTreeMap::new();
    tool.insert("name".to_string(), JsonValue::Str(name.to_string()));
    tool.insert("description".to_string(), JsonValue::Str(description.to_string()));
    tool.insert("inputSchema".to_string(), JsonValue::Object(schema));
    JsonValue::Object(tool)
}

fn tools_list() -> JsonValue {
    let tools = vec![
        tool_def(
            "skylang_check",
            "Verify a SkyLang .lx file or project directory using constructive E3 (plus optional Z3 SMT-LIB2 fallback) and return a skylang.repair.v1 payload.",
            vec![
                ("target", prop("string", "Path to .lx file or project directory.")),
                ("no_z3", prop("boolean", "Disable optional Z3 fallback.")),
                ("strict_no_oracle", prop("boolean", "Require pure constructive E3 verification with no oracle.")),
            ],
            vec!["target"],
        ),
        tool_def(
            "skylang_build",
            "Verify and build a full-stack bundle (SQL, OpenAPI, server.ts, client.ts, screens, proof_cert.json) into out_dir.",
            vec![
                ("target", prop("string", "Path to .lx file or project directory.")),
                ("out_dir", prop("string", "Output directory for emitted artifacts.")),
                ("build_target", prop("string", "Deployment target: node (default), rust, or go.")),
                ("z3", prop("boolean", "Allow optional external Z3 fallback for LXE301 obligations.")),
            ],
            vec!["target", "out_dir"],
        ),
        tool_def(
            "skylang_collapse",
            "Inspect an open-DoF SkyLang spec (plan_only=true) or deterministically collapse it into a verified concrete .lx refinement.",
            vec![
                ("target", prop("string", "Path to .lx spec file or project directory.")),
                ("plan_only", prop("boolean", "Return the open-DoF collapse plan without emitting source.")),
                ("choices", prop("object", "Optional pins/abstract_contracts choices object.")),
                ("impl_name", prop("string", "Optional realization system name.")),
                ("out_path", prop("string", "Optional output path for collapsed .lx source.")),
            ],
            vec!["target"],
        ),
        tool_def(
            "skylang_world_diff",
            "Compare logical worlds between two .lx files (old_path/new_path) or diff a project against skylang.lock.json (lock_target).",
            vec![
                ("old_path", prop("string", "Previous .lx revision path.")),
                ("new_path", prop("string", "Revised .lx revision path.")),
                ("lock_target", prop("string", "Project directory containing skylang.lock.json.")),
            ],
            vec![],
        ),
        tool_def(
            "skylang_verify_cert",
            "Independently verify a proof_cert.json via zero-dependency skylang-e3, optionally bound to source Contract IR.",
            vec![
                ("cert_path", prop("string", "Path to proof_cert.json.")),
                ("source", prop("string", "Optional .lx file or project directory for source IR binding.")),
                ("strict_no_oracle", prop("boolean", "Reject any oracle-tier obligations.")),
            ],
            vec!["cert_path"],
        ),
        tool_def(
            "skylang_import",
            "Import PostgreSQL DDL (sql), Prisma schema (prisma), Express routes (express), or a full project directory (project) into a compilable .lx starter system plus deterministic lift_plan.",
            vec![
                ("kind", prop("string", "Source format: sql, prisma, express, or project.")),
                ("path", prop("string", "Path to source file or directory inside workspace.")),
                ("system_name", prop("string", "Optional Loom system identifier.")),
                ("out_path", prop("string", "Optional output path to write generated .lx file.")),
            ],
            vec!["kind", "path"],
        ),
        tool_def(
            "skylang_check_ui",
            "Audit TS/TSX/JS rendering code for UI membrane violations (LXU301 direct client import, LXU302 direct network call, LXU303 history mutation on routed screens).",
            vec![
                ("ui_path", prop("string", "Path to UI file or directory inside workspace.")),
                ("build_dir", prop("string", "Optional build directory containing ui_ir.json.")),
            ],
            vec!["ui_path"],
        ),
        tool_def(
            "skylang_fabric_new",
            "Scaffold a polyglot fabric file (python, typescript, rust, or go) inside the workspace without overwriting existing files.",
            vec![
                ("name", prop("string", "Loom fabric identifier.")),
                ("lang", prop("string", "Language: python, typescript, rust, or go.")),
                ("fn", prop("string", "Function identifier (default: run).")),
                ("effect", prop("boolean", "Mark fabric function as effectful for durable workflows.")),
                ("dir", prop("string", "Optional project directory inside workspace (default: root).")),
            ],
            vec!["name", "lang"],
        ),
    ];
    let mut out = BTreeMap::new();
    out.insert("tools".to_string(), JsonValue::Array(tools));
    JsonValue::Object(out)
}

fn call_check(args: &JsonValue, workspace_root: Option<&Path>, default_no_z3: bool) -> JsonValue {
    let Some(raw_target) = args.get("target").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: target".to_string());
    };
    let target = match resolve_confined_path(raw_target, workspace_root, true) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let no_z3 = args.get("no_z3").and_then(JsonValue::as_bool).unwrap_or(default_no_z3);
    let strict_no_oracle = args
        .get("strict_no_oracle")
        .and_then(JsonValue::as_bool)
        .unwrap_or(false);
    let prog = match load_target_program(&target) {
        Ok(p) => p,
        Err(e) => {
            let mut item = BTreeMap::new();
            item.insert("code".to_string(), JsonValue::Str(e.code.clone()));
            item.insert("stage".to_string(), JsonValue::Str("parse".to_string()));
            item.insert("message".to_string(), JsonValue::Str(e.message.clone()));
            item.insert("line".to_string(), JsonValue::Int(e.line as i128));
            item.insert("col".to_string(), JsonValue::Int(e.col as i128));
            let repair = build_repair_payload(vec![JsonValue::Object(item.clone())], false, "fix_parse_or_syntax");
            let mut out = BTreeMap::new();
            out.insert("passed".to_string(), JsonValue::Bool(false));
            out.insert("halted".to_string(), JsonValue::Bool(true));
            out.insert("diagnostics".to_string(), JsonValue::Array(vec![JsonValue::Object(item)]));
            out.insert("obligations".to_string(), JsonValue::Array(Vec::new()));
            out.insert("repair".to_string(), repair);
            return tool_ok(JsonValue::Object(out));
        }
    };

    let rep = verify_program_constructive(&prog);
    let use_z3 = !no_z3 && !strict_no_oracle;
    let has_hard_err = rep.diagnostics.iter().any(|d| {
        d.code != "LXE301"
            && !(d.code == "LXE303"
                && d.message.starts_with("contract ")
                && d.message.contains(" ensures is verified only by the Python compiler"))
    });
    let has_needs_z3 = rep
        .obligations
        .iter()
        .any(|o| o.status == "needs_z3" || o.proof_tier == "requires_z3");
    let has_constructive_sat = rep
        .obligations
        .iter()
        .any(|o| o.status == "sat" && o.proof_tier != "requires_z3");

    if use_z3 && rep.halted && !has_hard_err && !has_constructive_sat && has_needs_z3 {
        if let Some(sys) = prog.systems.first() {
            let mut z3_unavail = false;
            let mut z3_failed = false;
            let mut z3_obs = Vec::new();
            let mut z3_diags = Vec::new();
            for con in &sys.contracts {
                match smt::native::verify_contract_obligations_z3(sys, con, 5000) {
                    Ok(results) => {
                        for r in results {
                            let mut om = BTreeMap::new();
                            om.insert("contract".to_string(), JsonValue::Str(r.obligation.contract.clone()));
                            om.insert("entity".to_string(), JsonValue::Str(r.obligation.entity.clone()));
                            om.insert("invariant".to_string(), JsonValue::Str(r.obligation.invariant.clone()));
                            om.insert("status".to_string(), JsonValue::Str(r.status.as_str().to_string()));
                            om.insert("tier".to_string(), JsonValue::Str("z3_smtlib".to_string()));
                            z3_obs.push(JsonValue::Object(om));
                            match r.status {
                                smt::SmtStatus::Unsat => {}
                                smt::SmtStatus::Sat(model) => {
                                    z3_failed = true;
                                    let mut dm = BTreeMap::new();
                                    dm.insert("code".to_string(), JsonValue::Str("LXV001".to_string()));
                                    dm.insert(
                                        "message".to_string(),
                                        JsonValue::Str(format!(
                                            "Z3 refuted {}.{} ({})",
                                            r.obligation.entity, r.obligation.invariant, r.obligation.contract
                                        )),
                                    );
                                    let cm: BTreeMap<String, JsonValue> = model
                                        .into_iter()
                                        .map(|(k, v)| (k, JsonValue::Str(v)))
                                        .collect();
                                    dm.insert("counterexample".to_string(), JsonValue::Object(cm));
                                    z3_diags.push(JsonValue::Object(dm));
                                }
                                smt::SmtStatus::Unknown(reason) => {
                                    z3_failed = true;
                                    let mut dm = BTreeMap::new();
                                    dm.insert("code".to_string(), JsonValue::Str("LXE303".to_string()));
                                    dm.insert("message".to_string(), JsonValue::Str(reason));
                                    z3_diags.push(JsonValue::Object(dm));
                                }
                                smt::SmtStatus::Unavailable(_) => {
                                    z3_unavail = true;
                                    break;
                                }
                            }
                        }
                    }
                    Err(_) => {
                        z3_unavail = true;
                        break;
                    }
                }
                if z3_unavail {
                    break;
                }
            }
            if !z3_unavail && !z3_obs.is_empty() {
                let repair = build_repair_payload(
                    z3_diags.clone(),
                    !z3_failed,
                    if z3_failed { "discharge_proof_obligations" } else { "none" },
                );
                let mut out = BTreeMap::new();
                out.insert("passed".to_string(), JsonValue::Bool(!z3_failed));
                out.insert("halted".to_string(), JsonValue::Bool(z3_failed));
                out.insert("tier".to_string(), JsonValue::Str("z3_smtlib".to_string()));
                out.insert("proof_certificate".to_string(), JsonValue::Null);
                out.insert("obligations".to_string(), JsonValue::Array(z3_obs));
                out.insert("diagnostics".to_string(), JsonValue::Array(z3_diags));
                out.insert("repair".to_string(), repair);
                return tool_ok(JsonValue::Object(out));
            }
        }
    }

    let items: Vec<JsonValue> = rep
        .diagnostics
        .iter()
        .map(|d| {
            let mut dm = BTreeMap::new();
            dm.insert("code".to_string(), JsonValue::Str(d.code.clone()));
            dm.insert("stage".to_string(), JsonValue::Str("verify".to_string()));
            dm.insert("message".to_string(), JsonValue::Str(d.message.clone()));
            dm.insert("line".to_string(), JsonValue::Int(d.line as i128));
            dm.insert("col".to_string(), JsonValue::Int(d.col as i128));
            JsonValue::Object(dm)
        })
        .collect();
    let repair = build_repair_payload(
        items,
        rep.passed,
        if rep.passed { "none" } else { "discharge_proof_obligations" },
    );
    let mut base = match rep.to_json() {
        JsonValue::Object(m) => m,
        _ => BTreeMap::new(),
    };
    base.insert("repair".to_string(), repair);
    tool_ok(JsonValue::Object(base))
}

fn call_build(args: &JsonValue, workspace_root: Option<&Path>) -> JsonValue {
    let Some(raw_target) = args.get("target").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: target".to_string());
    };
    let Some(raw_out) = args.get("out_dir").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: out_dir".to_string());
    };
    let target = match resolve_confined_path(raw_target, workspace_root, true) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let out_dir = match resolve_confined_path(raw_out, workspace_root, false) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let allow_z3 = args.get("z3").and_then(JsonValue::as_bool).unwrap_or(false);
    let prog = match load_target_program(&target) {
        Ok(p) => p,
        Err(e) => return tool_err(format!("{}: {}", e.code, e.message)),
    };
    let rep = verify_program_constructive(&prog);
    let cert_json = if !rep.halted && rep.passed {
        rep.proof_certificate.as_ref().map(to_canonical_json)
    } else if allow_z3 {
        let has_hard_err = rep.diagnostics.iter().any(|d| {
        d.code != "LXE301"
            && !(d.code == "LXE303"
                && d.message.starts_with("contract ")
                && d.message.contains(" ensures is verified only by the Python compiler"))
    });
        if has_hard_err {
            return tool_err("build halted with non-Z3 verification errors".to_string());
        }
        if let Some(sys) = prog.systems.first() {
            for con in &sys.contracts {
                match smt::native::verify_contract_obligations_z3(sys, con, 5000) {
                    Ok(results) => {
                        if results.iter().any(|r| !matches!(r.status, smt::SmtStatus::Unsat)) {
                            return tool_err("build halted: Z3 did not prove all obligations".to_string());
                        }
                    }
                    Err(e) => return tool_err(format!("build halted: {e}")),
                }
            }
            None
        } else {
            return tool_err("build halted: no system declared".to_string());
        }
    } else {
        let items: Vec<JsonValue> = rep
            .diagnostics
            .iter()
            .map(|d| {
                let mut dm = BTreeMap::new();
                dm.insert("code".to_string(), JsonValue::Str(d.code.clone()));
                dm.insert("message".to_string(), JsonValue::Str(d.message.clone()));
                JsonValue::Object(dm)
            })
            .collect();
        let repair = build_repair_payload(items, false, "discharge_proof_obligations");
        let mut out = BTreeMap::new();
        out.insert("halted".to_string(), JsonValue::Bool(true));
        out.insert("repair".to_string(), repair);
        return tool_ok(JsonValue::Object(out));
    };

    let target_raw = args.get("build_target").and_then(JsonValue::as_str).unwrap_or("node");
    let build_target = match crate::emit::build::BuildTarget::parse(target_raw) {
        Ok(t) => t,
        Err(e) => return tool_err(e),
    };
    let bundle = match crate::emit::build::emit_build_bundle_for_target(&prog, cert_json.as_deref(), build_target) {
        Ok(b) => b,
        Err(err) => {
            let mut dm = BTreeMap::new();
            dm.insert("code".to_string(), JsonValue::Str(err.code.clone()));
            dm.insert("message".to_string(), JsonValue::Str(err.message.clone()));
            let repair = build_repair_payload(vec![JsonValue::Object(dm)], false, "collapse_open_dof");
            let mut out = BTreeMap::new();
            out.insert("halted".to_string(), JsonValue::Bool(true));
            out.insert("repair".to_string(), repair);
            return tool_ok(JsonValue::Object(out));
        }
    };

    let mut written = Vec::new();
    for (rel, content) in &bundle.files {
        let dest = out_dir.join(rel);
        if let Some(parent) = dest.parent() {
            if let Err(e) = fs::create_dir_all(parent) {
                return tool_err(format!("failed to create {}: {e}", parent.display()));
            }
        }
        if let Err(e) = fs::write(&dest, content) {
            return tool_err(format!("failed to write {}: {e}", dest.display()));
        }
        written.push(JsonValue::Str(rel.clone()));
    }
    let mut out = BTreeMap::new();
    out.insert("halted".to_string(), JsonValue::Bool(false));
    out.insert("system".to_string(), JsonValue::Str(bundle.system));
    out.insert("out_dir".to_string(), JsonValue::Str(out_dir.display().to_string()));
    out.insert("files".to_string(), JsonValue::Array(written));
    out.insert("repair".to_string(), build_repair_payload(Vec::new(), true, "none"));
    tool_ok(JsonValue::Object(out))
}

fn call_collapse(args: &JsonValue, workspace_root: Option<&Path>) -> JsonValue {
    let Some(raw_target) = args.get("target").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: target".to_string());
    };
    let target = match resolve_confined_path(raw_target, workspace_root, true) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let prog = match load_target_program(&target) {
        Ok(p) => p,
        Err(e) => return tool_err(format!("{}: {}", e.code, e.message)),
    };
    if args.get("plan_only").and_then(JsonValue::as_bool).unwrap_or(false) {
        let plan = build_collapse_plan(&prog);
        let mut out = match plan.to_json() {
            JsonValue::Object(m) => m,
            _ => BTreeMap::new(),
        };
        out.insert(
            "repair".to_string(),
            build_repair_payload(Vec::new(), !plan.has_empty, if plan.has_empty { "resolve_dof_conflict" } else { "collapse_open_dof" }),
        );
        return tool_ok(JsonValue::Object(out));
    }
    let choices = args.get("choices");
    if let Some(c) = choices {
        if !matches!(c, JsonValue::Object(_)) {
            return tool_err("choices must be a JSON object".to_string());
        }
    }
    let impl_name = args.get("impl_name").and_then(JsonValue::as_str);
    let res = collapse_program(&prog, choices, impl_name);
    if res.ok {
        if let Some(raw_out) = args.get("out_path").and_then(JsonValue::as_str) {
            let out_p = match resolve_confined_path(raw_out, workspace_root, false) {
                Ok(p) => p,
                Err(e) => return tool_err(e),
            };
            if let Some(parent) = out_p.parent() {
                if let Err(e) = fs::create_dir_all(parent) {
                    return tool_err(format!("failed to create {}: {e}", parent.display()));
                }
            }
            if let Err(e) = fs::write(&out_p, &res.source_lx) {
                return tool_err(format!("failed to write {}: {e}", out_p.display()));
            }
        }
    }
    let repair = build_repair_payload(
        res.diagnostics.clone(),
        res.ok,
        if res.ok { "none" } else { "collapse_open_dof" },
    );
    let mut out = match res.to_json() {
        JsonValue::Object(m) => m,
        _ => BTreeMap::new(),
    };
    out.insert("repair".to_string(), repair);
    tool_ok(JsonValue::Object(out))
}

fn call_world_diff(args: &JsonValue, workspace_root: Option<&Path>) -> JsonValue {
    if let Some(raw_lock) = args.get("lock_target").and_then(JsonValue::as_str) {
        let dir = match resolve_confined_path(raw_lock, workspace_root, true) {
            Ok(p) => p,
            Err(e) => return tool_err(e),
        };
        let proj_dir = if dir.is_dir() {
            dir.clone()
        } else {
            dir.parent().unwrap_or_else(|| Path::new(".")).to_path_buf()
        };
        let lock_path = proj_dir.join("skylang.lock.json");
        let lock_raw = match fs::read_to_string(&lock_path) {
            Ok(s) => s,
            Err(e) => return tool_err(format!("failed to read {}: {e}", lock_path.display())),
        };
        let lock_val = match parse_json(&lock_raw) {
            Ok(v) => v,
            Err(e) => return tool_err(format!("invalid lockfile JSON: {e}")),
        };
        let rev = lock_val.get("revision").and_then(JsonValue::as_i128).unwrap_or(1).max(0) as u64;
        let Some(old_src) = lock_val.get("canonical_lx").and_then(JsonValue::as_str) else {
            return tool_err("lockfile missing canonical_lx".to_string());
        };
        let mut old_prog = match parse_source(old_src) {
            Ok(p) => p,
            Err(e) => return tool_err(format!("{}: {}", e.code, e.message)),
        };
        let mut new_prog = match load_target_program(&dir) {
            Ok(p) => p,
            Err(e) => return tool_err(format!("{}: {}", e.code, e.message)),
        };
        let _ = desugar_ergonomics(&mut old_prog);
        let _ = desugar_ergonomics(&mut new_prog);
        let (Some(old_sys), Some(new_sys)) = (old_prog.systems.first(), new_prog.systems.first()) else {
            return tool_err("world_diff requires at least one system in old and new sources".to_string());
        };
        let mut refs: BTreeMap<String, Refinement> = BTreeMap::new();
        for r in old_sys.refinements.iter().chain(new_sys.refinements.iter()) {
            refs.insert(r.name.clone(), r.clone());
        }
        let mut entail = |oe: &crate::ast::Entity, ne: &crate::ast::Entity| {
            if smt::native::find_z3_binary().is_some() {
                smt::native::check_entity_entailment_z3(oe, ne, &refs, 5000)
            } else {
                let mut m = BTreeMap::new();
                m.insert("reason".to_string(), "z3 unavailable".to_string());
                (false, m)
            }
        };
        return match diff_systems_for_migration_with_entailment(old_sys, new_sys, rev, &mut entail) {
            Ok(rep) => tool_ok(rep.to_json()),
            Err(e) => tool_err(e),
        };
    }

    let (Some(raw_old), Some(raw_new)) = (
        args.get("old_path").and_then(JsonValue::as_str),
        args.get("new_path").and_then(JsonValue::as_str),
    ) else {
        return tool_err("provide either old_path and new_path, or lock_target".to_string());
    };
    let old_p = match resolve_confined_path(raw_old, workspace_root, true) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let new_p = match resolve_confined_path(raw_new, workspace_root, true) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let old_prog = match load_target_program(&old_p) {
        Ok(p) => p,
        Err(e) => return tool_err(format!("{}: {}", e.code, e.message)),
    };
    let new_prog = match load_target_program(&new_p) {
        Ok(p) => p,
        Err(e) => return tool_err(format!("{}: {}", e.code, e.message)),
    };
    let (Some(old_sys), Some(new_sys)) = (old_prog.systems.first(), new_prog.systems.first()) else {
        return tool_err("world_diff requires at least one system in both files".to_string());
    };
    match smt::native::world_diff_systems_z3(old_sys, new_sys, 5000) {
        Ok(rep) => tool_ok(rep.to_json()),
        Err(e) => tool_err(e),
    }
}

fn call_verify_cert(args: &JsonValue, workspace_root: Option<&Path>) -> JsonValue {
    let Some(raw_cert) = args.get("cert_path").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: cert_path".to_string());
    };
    let cert_p = match resolve_confined_path(raw_cert, workspace_root, true) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let strict = args
        .get("strict_no_oracle")
        .and_then(JsonValue::as_bool)
        .unwrap_or(false);
    let cert_raw = match fs::read_to_string(&cert_p) {
        Ok(s) => s,
        Err(e) => return tool_err(format!("failed to read {}: {e}", cert_p.display())),
    };
    let cert_val = match parse_json(&cert_raw) {
        Ok(v) => v,
        Err(e) => return tool_err(format!("invalid certificate JSON: {e}")),
    };
    let expected_ir = if let Some(raw_src) = args.get("source").and_then(JsonValue::as_str) {
        let src_p = match resolve_confined_path(raw_src, workspace_root, true) {
            Ok(p) => p,
            Err(e) => return tool_err(e),
        };
        let mut prog = match load_target_program(&src_p) {
            Ok(p) => p,
            Err(e) => return tool_err(format!("{}: {}", e.code, e.message)),
        };
        if let Err(e) = desugar_ergonomics(&mut prog) {
            return tool_err(format!("{}: {}", e.code, e.message));
        }
        match try_contract_ir(&prog) {
            Ok(Some(ir)) => Some(ir),
            Ok(None) => return tool_err("source declares no system".to_string()),
            Err(e) => return tool_err(format!("{}: {}", e.code, e.message)),
        }
    } else {
        None
    };
    let res = verify_proof_certificate(&cert_val, strict, expected_ir.as_ref());
    tool_ok(res.to_json())
}

fn call_import(args: &JsonValue, workspace_root: Option<&Path>) -> JsonValue {
    let Some(raw_kind) = args.get("kind").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: kind".to_string());
    };
    let Some(raw_path) = args.get("path").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: path".to_string());
    };
    let kind = raw_kind.to_ascii_lowercase();
    let src_p = match resolve_confined_path(raw_path, workspace_root, true) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let sys_name = args.get("system_name").and_then(JsonValue::as_str);
    let rep = if kind == "project" {
        crate::cli::run_import_project(&src_p.to_string_lossy(), sys_name)
    } else {
        let source = if src_p.is_file() {
            match fs::read_to_string(&src_p) {
                Ok(s) => s,
                Err(e) => return tool_err(format!("failed to read {}: {e}", src_p.display())),
            }
        } else {
            let exts: &[&str] = match kind.as_str() {
                "sql" => &["sql"],
                "prisma" => &["prisma"],
                "express" => &["ts", "js", "mjs", "cjs"],
                other => return tool_err(format!("unknown import kind: {other}")),
            };
            let mut files: Vec<PathBuf> = Vec::new();
            crate::cli::collect_files_recursive(&src_p, exts, &mut files);
            files.sort();
            match crate::cli::read_files_concat(&files) {
                Ok(s) => s,
                Err(e) => return tool_err(e),
            }
        };
        match kind.as_str() {
            "sql" => crate::import::sql::import_sql(&source, sys_name),
            "prisma" => crate::import::prisma::import_prisma(&source, sys_name),
            "express" => crate::import::express::import_express(&source, sys_name),
            other => Err(format!("unknown import kind: {other}")),
        }
    };
    let report = match rep {
        Ok(r) => r,
        Err(e) => return tool_err(e),
    };
    if let Some(raw_out) = args.get("out_path").and_then(JsonValue::as_str) {
        let out_p = match resolve_confined_path(raw_out, workspace_root, false) {
            Ok(p) => p,
            Err(e) => return tool_err(e),
        };
        if let Some(parent) = out_p.parent() {
            if !parent.as_os_str().is_empty() {
                if let Err(e) = fs::create_dir_all(parent) {
                    return tool_err(format!("failed to create directory {}: {e}", parent.display()));
                }
            }
        }
        if let Err(e) = fs::write(&out_p, &report.source_lx) {
            return tool_err(format!("failed to write {}: {e}", out_p.display()));
        }
    }
    tool_ok(report.to_json())
}

fn call_check_ui(args: &JsonValue, workspace_root: Option<&Path>) -> JsonValue {
    let Some(raw_ui) = args.get("ui_path").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: ui_path".to_string());
    };
    let ui_p = match resolve_confined_path(raw_ui, workspace_root, true) {
        Ok(p) => p,
        Err(e) => return tool_err(e),
    };
    let bd = match args.get("build_dir").and_then(JsonValue::as_str) {
        Some(raw_bd) => match resolve_confined_path(raw_bd, workspace_root, true) {
            Ok(p) => Some(p),
            Err(e) => return tool_err(e),
        },
        None => None,
    };
    match crate::ui_audit::native::check_ui(&ui_p, bd.as_deref(), &[]) {
        Ok(rep) => tool_ok(rep.to_json()),
        Err(e) => tool_err(e),
    }
}

fn call_fabric_new(args: &JsonValue, workspace_root: Option<&Path>) -> JsonValue {
    let Some(name) = args.get("name").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: name".to_string());
    };
    let Some(lang) = args.get("lang").and_then(JsonValue::as_str) else {
        return tool_err("missing required string argument: lang".to_string());
    };
    let func = args.get("fn").and_then(JsonValue::as_str).unwrap_or("run");
    let effect = args.get("effect").and_then(JsonValue::as_bool).unwrap_or(false);
    let dir = match args.get("dir").and_then(JsonValue::as_str) {
        Some(raw) => match resolve_confined_path(raw, workspace_root, true) {
            Ok(p) => p,
            Err(e) => return tool_err(e),
        },
        None => workspace_root.unwrap_or_else(|| Path::new(".")).to_path_buf(),
    };
    match crate::fabric_scaffold::native::scaffold_fabric(&dir, name, lang, func, effect) {
        Ok(plan) => tool_ok(plan.to_json()),
        Err(e) => tool_err(e),
    }
}

fn rpc_ok(id: JsonValue, result: JsonValue) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("jsonrpc".to_string(), JsonValue::Str("2.0".to_string()));
    m.insert("id".to_string(), id);
    m.insert("result".to_string(), result);
    JsonValue::Object(m)
}

fn rpc_err(id: JsonValue, code: i128, message: String) -> JsonValue {
    let mut err = BTreeMap::new();
    err.insert("code".to_string(), JsonValue::Int(code));
    err.insert("message".to_string(), JsonValue::Str(message));
    let mut m = BTreeMap::new();
    m.insert("jsonrpc".to_string(), JsonValue::Str("2.0".to_string()));
    m.insert("id".to_string(), id);
    m.insert("error".to_string(), JsonValue::Object(err));
    JsonValue::Object(m)
}

/// Handle a single decoded MCP JSON-RPC 2.0 request object.
/// Returns `None` for notifications (requests with no `id` member).
pub fn handle_mcp_request(
    msg: &JsonValue,
    workspace_root: Option<&Path>,
    default_no_z3: bool,
) -> Option<JsonValue> {
    let id = msg.get("id")?.clone();
    let method = msg.get("method").and_then(JsonValue::as_str).unwrap_or("");
    let empty_params = JsonValue::Object(BTreeMap::new());
    let params = msg.get("params").unwrap_or(&empty_params);

    match method {
        "initialize" => {
            let req_ver = params
                .get("protocolVersion")
                .and_then(JsonValue::as_str)
                .unwrap_or("");
            let ver = if SUPPORTED_PROTOCOL_VERSIONS.contains(&req_ver) {
                req_ver
            } else {
                SUPPORTED_PROTOCOL_VERSIONS[0]
            };
            let mut caps = BTreeMap::new();
            caps.insert("tools".to_string(), JsonValue::Object(BTreeMap::new()));
            let mut info = BTreeMap::new();
            info.insert("name".to_string(), JsonValue::Str("skylang".to_string()));
            info.insert(
                "version".to_string(),
                JsonValue::Str(env!("CARGO_PKG_VERSION").to_string()),
            );
            let mut res = BTreeMap::new();
            res.insert("protocolVersion".to_string(), JsonValue::Str(ver.to_string()));
            res.insert("capabilities".to_string(), JsonValue::Object(caps));
            res.insert("serverInfo".to_string(), JsonValue::Object(info));
            Some(rpc_ok(id, JsonValue::Object(res)))
        }
        "ping" => Some(rpc_ok(id, JsonValue::Object(BTreeMap::new()))),
        "tools/list" => Some(rpc_ok(id, tools_list())),
        "tools/call" => {
            let name = params.get("name").and_then(JsonValue::as_str).unwrap_or("");
            let empty_args = JsonValue::Object(BTreeMap::new());
            let args = params.get("arguments").unwrap_or(&empty_args);
            let result = match name {
                "skylang_check" => call_check(args, workspace_root, default_no_z3),
                "skylang_build" => call_build(args, workspace_root),
                "skylang_collapse" => call_collapse(args, workspace_root),
                "skylang_world_diff" => call_world_diff(args, workspace_root),
                "skylang_verify_cert" => call_verify_cert(args, workspace_root),
                "skylang_import" => call_import(args, workspace_root),
                "skylang_check_ui" => call_check_ui(args, workspace_root),
                "skylang_fabric_new" => call_fabric_new(args, workspace_root),
                other => tool_err(format!("unknown tool: {other}")),
            };
            Some(rpc_ok(id, result))
        }
        other => Some(rpc_err(id, -32601, format!("method not found: {other}"))),
    }
}

/// Run the stdio MCP server, auto-detecting `Content-Length:` vs `ndjson` framing.
pub fn run_stdio_mcp(workspace_root: Option<&Path>, default_no_z3: bool) -> i32 {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut reader = BufReader::new(stdin.lock());
    let mut writer = BufWriter::new(stdout.lock());
    let mut line = String::new();

    loop {
        line.clear();
        let n = match reader.read_line(&mut line) {
            Ok(n) => n,
            Err(_) => return 1,
        };
        if n == 0 {
            return 0;
        }
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }

        let (body, framed) = if trimmed.len() >= 15
            && trimmed[..15].eq_ignore_ascii_case("content-length:")
        {
            let mut content_len: usize = match trimmed[15..].trim().parse() {
                Ok(v) => v,
                Err(_) => return 1,
            };
            loop {
                line.clear();
                match reader.read_line(&mut line) {
                    Ok(0) => return 0,
                    Ok(_) => {
                        let hdr = line.trim();
                        if hdr.is_empty() {
                            break;
                        }
                        if hdr.len() >= 15 && hdr[..15].eq_ignore_ascii_case("content-length:") {
                            if let Ok(v) = hdr[15..].trim().parse() {
                                content_len = v;
                            }
                        }
                    }
                    Err(_) => return 1,
                }
            }
            let mut buf = vec![0u8; content_len];
            if reader.read_exact(&mut buf).is_err() {
                return 0;
            }
            let text = match String::from_utf8(buf) {
                Ok(s) => s,
                Err(_) => return 1,
            };
            (text, true)
        } else {
            (trimmed.to_string(), false)
        };

        let msg = match parse_json(&body) {
            Ok(v) => v,
            Err(e) => {
                let err = rpc_err(JsonValue::Null, -32700, format!("parse error: {e}"));
                let out = to_canonical_json(&err);
                if framed {
                    let _ = write!(writer, "Content-Length: {}\r\n\r\n{out}", out.len());
                } else {
                    let _ = writeln!(writer, "{out}");
                }
                let _ = writer.flush();
                continue;
            }
        };

        if let Some(resp) = handle_mcp_request(&msg, workspace_root, default_no_z3) {
            let out = to_canonical_json(&resp);
            if framed {
                if write!(writer, "Content-Length: {}\r\n\r\n{out}", out.len()).is_err() {
                    return 0;
                }
            } else if writeln!(writer, "{out}").is_err() {
                return 0;
            }
            if writer.flush().is_err() {
                return 0;
            }
        }
    }
}
