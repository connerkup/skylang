//! Unified zero-dependency native Rust CLI (`skylang` and `skylang-native`).

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Instant;

use skylang_e3::certificate::verify_proof_certificate;
use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

use crate::ast::{Program, Refinement};
use crate::collapse::{build_collapse_plan, collapse_program};
use crate::constructive::verify_program_constructive;
use crate::contract_ir::try_contract_ir;
use crate::dx::{format_doctor_report, init_project, run_doctor};
use crate::emit::migrate::{
    build_lockfile_json, diff_systems_for_migration,
    diff_systems_for_migration_with_entailment,
};
use crate::emit::openapi::emit_openapi_program;
use crate::emit::screens::emit_screen_files;
use crate::emit::sql::{emit_sql, emit_transition_sql};
use crate::emit::typescript::{
    emit_outbox_dispatcher, emit_terraform, emit_typescript_program,
};
use crate::ergonomics::desugar_ergonomics;
use crate::lsp::run_stdio_lsp;
use crate::mcp::run_stdio_mcp;
use crate::parser::parse_source;
use crate::project::{load_project_from_disk, ProjectError};
use crate::smt;
use crate::summary::{frontend_summary, r1_detail_summary, r1_full_summary};

fn print_help() {
    println!(
        "skylang {} - Zero-dependency verified Loom compiler and CLI\n\n\
Usage: skylang <command> [options]\n\n\
Commands:\n\
  check        Verify a .lx file or project directory (constructive E3 + optional --z3)\n\
  build        Verify and emit full-stack bundle (SQL, OpenAPI, server.ts, client.ts, screens)\n\
  verify-cert  Verify proof_cert.json via zero-dependency skylang-e3 (optional --source)\n\
  lock         Write or update skylang.lock.json\n\
  migrate      Generate verified numbered SQL migration against skylang.lock.json\n\
  diff-schema  Diff two .lx revisions or a lockfile against a revised system\n\
  worlds       Classify semantic WorldDiff across entities via optional Z3\n\
  collapse     Inspect (--plan) or collapse an open-DoF spec into a verified refinement\n\
  check-ui     Audit TS/TSX/JS files for UI membrane violations (LXU301-LXU303)\n\
  ui-conformance  Compare a browser bundle against generated screen core in jsdom\n\
  fabric       Manage polyglot fabrics (fabric new <name> --lang <python|typescript|rust|go>)\n\
  merge        Semantic 3-way merge of .lx files via Z3\n\
  git-merge-driver  Git custom merge driver for .lx files (base ours theirs)\n\
  studio       Launch zero-Python local SkyLang Studio HTTP + SSE workbench\n\
  publish      Verify locally with E3 and publish a .lx package to the registry\n\
  registry     Inspect the SkyLang registry (health | list | snippet <uuid>)\n\
  init         Scaffold a starter SkyLang project (--template e3|loom-forge)\n\
  import       Import SQL, Prisma, Express, or full project dir into .lx + lift plan\n\
  doctor       Check skylang, E3 kernel, and optional Z3/Node/PostgreSQL tools\n\
  lsp          Run JSON-RPC 2.0 Language Server over stdio\n\
  mcp          Run zero-dependency MCP guardrail server over stdio\n\
  parse        Print structural AST summary or Contract IR (--ir)\n\
  emit-sql     Emit PostgreSQL DDL (or --transitions)\n\
  emit-openapi Emit OpenAPI 3.0.3 JSON\n\
  emit-screens Emit framework-agnostic screens/*.ts files\n\
  emit-ts      Emit TypeScript/Express routers (--outbox | --terraform)\n\
  bench        Benchmark parse + constructive E3 verification latency\n\n\
Options:\n\
  -h, --help     Show this help text\n\
  -V, --version  Show version"
        ,
        env!("CARGO_PKG_VERSION")
    );
}

fn error_diag_json(err: &ProjectError) -> JsonValue {
    let mut dm = BTreeMap::new();
    dm.insert("code".to_string(), JsonValue::Str(err.code.clone()));
    dm.insert("message".to_string(), JsonValue::Str(err.message.clone()));
    dm.insert("line".to_string(), JsonValue::Int(err.line as i128));
    dm.insert("col".to_string(), JsonValue::Int(err.col as i128));
    if let Some(ref f) = err.file {
        dm.insert("file".to_string(), JsonValue::Str(f.clone()));
    }
    JsonValue::Object(dm)
}

fn load_single_file(path: &str) -> Result<Program, ProjectError> {
    let src = fs::read_to_string(path).map_err(|e| ProjectError {
        code: "LXP001".to_string(),
        message: format!("failed to read {path}: {e}"),
        file: Some(path.to_string()),
        line: 1,
        col: 1,
    })?;
    parse_source(&src).map_err(|e| ProjectError::from_parse(Some(path.to_string()), e))
}

fn load_target(path: &str, resolve_project: bool) -> Result<Program, ProjectError> {
    if resolve_project || Path::new(path).is_dir() {
        load_project_from_disk(Path::new(path)).map(|p| p.program)
    } else {
        load_single_file(path)
    }
}

fn resolve_entry_file(path: &Path) -> Result<(PathBuf, PathBuf), String> {
    if path.is_dir() {
        for cand in ["main.lx", "app.lx", "system.lx"] {
            let p = path.join(cand);
            if p.is_file() {
                return Ok((path.to_path_buf(), p));
            }
        }
        let mut lx_files: Vec<PathBuf> = fs::read_dir(path)
            .map_err(|e| format!("failed to read {}: {e}", path.display()))?
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.is_file() && p.extension().and_then(|s| s.to_str()) == Some("lx"))
            .collect();
        lx_files.sort();
        if let Some(first) = lx_files.into_iter().next() {
            return Ok((path.to_path_buf(), first));
        }
        Err(format!("no .lx entry file found in {}", path.display()))
    } else if path.is_file() {
        let dir = path
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or_else(|| Path::new("."))
            .to_path_buf();
        Ok((dir, path.to_path_buf()))
    } else {
        Err(format!("path not found: {}", path.display()))
    }
}

/// Shared Z3 fallback verification for `check --z3` and `build --z3`.
/// Returns `Some((failed, obs_json, diags_json))` if Z3 ran and covered obligations,
/// or `None` if Z3 was unavailable (with diagnostic pushed into `unavail_msg`).
fn run_z3_fallback(
    prog: &Program,
    rep: &crate::constructive::NativeCheckReport,
    unavail_msg: &mut Option<String>,
) -> Option<(bool, Vec<JsonValue>, Vec<JsonValue>)> {
    let sys = prog.systems.first()?;
    let mut z3_failed = false;
    let mut z3_diags = Vec::new();
    let mut z3_obs = Vec::new();
    let mut z3_covered: Vec<(String, String, String)> = Vec::new();
    for con in &sys.contracts {
        match smt::native::verify_contract_obligations_z3(sys, con, 5000) {
            Ok(results) => {
                for r in results {
                    let status_s = r.status.as_str().to_string();
                    z3_covered.push((
                        r.obligation.contract.clone(),
                        r.obligation.entity.clone(),
                        r.obligation.invariant.clone(),
                    ));
                    let mut om = BTreeMap::new();
                    om.insert("system".to_string(), JsonValue::Str(r.obligation.system.clone()));
                    om.insert("contract".to_string(), JsonValue::Str(r.obligation.contract.clone()));
                    om.insert("entity".to_string(), JsonValue::Str(r.obligation.entity.clone()));
                    om.insert("invariant".to_string(), JsonValue::Str(r.obligation.invariant.clone()));
                    om.insert("status".to_string(), JsonValue::Str(status_s));
                    om.insert("tier".to_string(), JsonValue::Str("z3_smtlib".to_string()));
                    match r.status {
                        smt::SmtStatus::Unsat => {
                            z3_obs.push(JsonValue::Object(om));
                        }
                        smt::SmtStatus::Sat(model) => {
                            z3_failed = true;
                            let cex_str = model
                                .iter()
                                .map(|(k, v)| format!("{k}={v}"))
                                .collect::<Vec<_>>()
                                .join(", ");
                            let mut dm = BTreeMap::new();
                            dm.insert("code".to_string(), JsonValue::Str("LXV001".to_string()));
                            dm.insert(
                                "message".to_string(),
                                JsonValue::Str(format!(
                                    "Z3 refuted {}.{} ({}): counterexample {{{cex_str}}}",
                                    r.obligation.entity, r.obligation.invariant, r.obligation.contract
                                )),
                            );
                            let cm: BTreeMap<String, JsonValue> = model
                                .into_iter()
                                .map(|(k, v)| (k, JsonValue::Str(v)))
                                .collect();
                            dm.insert("counterexample".to_string(), JsonValue::Object(cm));
                            z3_diags.push(JsonValue::Object(dm));
                            z3_obs.push(JsonValue::Object(om));
                        }
                        smt::SmtStatus::Unknown(reason) => {
                            z3_failed = true;
                            let mut dm = BTreeMap::new();
                            dm.insert("code".to_string(), JsonValue::Str("LXE303".to_string()));
                            dm.insert("message".to_string(), JsonValue::Str(reason));
                            z3_diags.push(JsonValue::Object(dm));
                            z3_obs.push(JsonValue::Object(om));
                        }
                        smt::SmtStatus::Unavailable(msg) => {
                            *unavail_msg = Some(msg);
                            return None;
                        }
                    }
                }
            }
            Err(e) => {
                *unavail_msg = Some(e);
                return None;
            }
        }
    }
    if z3_obs.is_empty() {
        return None;
    }
    for ob in &rep.obligations {
        if ob.status != "needs_z3" && ob.proof_tier != "requires_z3" {
            continue;
        }
        let prefix = format!("{}#path", ob.invariant);
        let covered = z3_covered.iter().any(|(c, e, inv)| {
            c == &ob.contract && e == &ob.entity && (inv == &ob.invariant || inv.starts_with(&prefix))
        });
        if !covered {
            z3_failed = true;
            let mut dm = BTreeMap::new();
            dm.insert("code".to_string(), JsonValue::Str("LXE301".to_string()));
            dm.insert(
                "message".to_string(),
                JsonValue::Str(format!(
                    "Obligation {} ({}.{}) was not discharged by Z3 bridge",
                    ob.contract, ob.entity, ob.invariant
                )),
            );
            z3_diags.push(JsonValue::Object(dm));
        }
    }
    Some((z3_failed, z3_obs, z3_diags))
}

fn cmd_verify_cert(args: &[String]) -> i32 {
    let mut cert_path: Option<String> = None;
    let mut source_path: Option<String> = None;
    let mut strict = false;
    let mut json_out = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--strict-no-oracle" => strict = true,
            "--json" => json_out = true,
            "--source" => {
                i += 1;
                if i < args.len() {
                    source_path = Some(args[i].clone());
                }
            }
            s if !s.starts_with('-') => cert_path = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let Some(path) = cert_path else {
        eprintln!("Usage: skylang verify-cert <cert.json> [--source <file.lx|dir>] [--strict-no-oracle] [--json]");
        return 2;
    };
    let raw = match fs::read_to_string(&path) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("failed to read {path}: {e}");
            return 1;
        }
    };
    let parsed = match parse_json(&raw) {
        Ok(v) => v,
        Err(e) => {
            eprintln!("invalid JSON: {e}");
            return 1;
        }
    };
    let expected_ir = if let Some(ref src_p) = source_path {
        let mut prog = match load_target(src_p, Path::new(src_p).is_dir()) {
            Ok(p) => p,
            Err(e) => {
                eprintln!("{}:{}: {}", e.code, src_p, e.message);
                return 2;
            }
        };
        if let Err(e) = desugar_ergonomics(&mut prog) {
            eprintln!("{}:{}: {}", e.code, src_p, e.message);
            return 2;
        }
        match try_contract_ir(&prog) {
            Ok(Some(ir)) => Some(ir),
            Ok(None) => {
                eprintln!("--source {src_p} declares no system to bind the certificate to");
                return 2;
            }
            Err(e) => {
                eprintln!("{}:{}: {}", e.code, src_p, e.message);
                return 2;
            }
        }
    } else {
        None
    };

    let res = verify_proof_certificate(&parsed, strict, expected_ir.as_ref());
    if json_out {
        println!("{}", to_canonical_json(&res.to_json()));
    } else if res.ok {
        println!("VERIFY_OK checked={} oracle={}", res.checked_count, res.oracle_count);
    } else {
        eprintln!("VERIFY_FAIL {}", res.reason);
    }
    if res.ok { 0 } else { 1 }
}

fn cmd_check(args: &[String]) -> i32 {
    let mut file_path: Option<String> = None;
    let mut emit_cert: Option<String> = None;
    let mut json_out = false;
    let mut no_imports = false;
    let mut use_z3 = false;
    let mut no_z3 = false;
    let mut strict_no_oracle = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => json_out = true,
            "--no-imports" => no_imports = true,
            "--z3" => use_z3 = true,
            "--no-z3" => no_z3 = true,
            "--strict-no-oracle" => strict_no_oracle = true,
            "--emit-cert" => {
                i += 1;
                if i < args.len() {
                    emit_cert = Some(args[i].clone());
                }
            }
            s if !s.starts_with('-') => file_path = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let Some(path) = file_path else {
        eprintln!("Usage: skylang check <file.lx|dir> [--no-imports] [--json] [--emit-cert <path>] [--z3|--no-z3] [--strict-no-oracle]");
        return 2;
    };
    let loaded = if no_imports {
        load_single_file(&path)
    } else {
        load_project_from_disk(Path::new(&path)).map(|p| p.program)
    };
    match loaded {
        Err(perr) => {
            if json_out {
                let mut out = BTreeMap::new();
                out.insert("passed".to_string(), JsonValue::Bool(false));
                out.insert("halted".to_string(), JsonValue::Bool(true));
                out.insert(
                    "diagnostics".to_string(),
                    JsonValue::Array(vec![error_diag_json(&perr)]),
                );
                println!("{}", to_canonical_json(&JsonValue::Object(out)));
            } else {
                let loc = perr.file.as_deref().unwrap_or(&path);
                eprintln!("{}:{}:{}:{}: {}", perr.code, loc, perr.line, perr.col, perr.message);
            }
            2
        }
        Ok(prog) => {
            let mut rep = verify_program_constructive(&prog);
            if !strict_no_oracle {
                crate::verify_surface::discharge_queries_and_screens(&prog, &mut rep);
            }
            let can_use_z3 = use_z3 && !no_z3 && !strict_no_oracle;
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
            if can_use_z3 && rep.halted && !has_hard_err && !has_constructive_sat && has_needs_z3 {
                let mut unavail = None;
                if let Some((z3_failed, z3_obs, z3_diags)) = run_z3_fallback(&prog, &rep, &mut unavail) {
                    if json_out {
                        let mut out = BTreeMap::new();
                        out.insert("passed".to_string(), JsonValue::Bool(!z3_failed));
                        out.insert("halted".to_string(), JsonValue::Bool(z3_failed));
                        out.insert("tier".to_string(), JsonValue::Str("z3_smtlib".to_string()));
                        out.insert("proof_certificate".to_string(), JsonValue::Null);
                        out.insert("obligations".to_string(), JsonValue::Array(z3_obs));
                        out.insert("diagnostics".to_string(), JsonValue::Array(z3_diags));
                        println!("{}", to_canonical_json(&JsonValue::Object(out)));
                    } else {
                        println!("halted={z3_failed} passed={} tier=z3_smtlib", !z3_failed);
                    }
                    return if z3_failed { 2 } else { 0 };
                }
                if let Some(msg) = unavail {
                    rep.diagnostics.push(crate::constructive::Diagnostic {
                        code: "LXE303".to_string(),
                        message: msg,
                        line: 1,
                        col: 1,
                    });
                }
            }
            if let (Some(cert_out), Some(cert)) = (emit_cert, &rep.proof_certificate) {
                if let Err(e) = fs::write(&cert_out, to_canonical_json(cert)) {
                    eprintln!("failed to write cert {cert_out}: {e}");
                    return 2;
                }
            }
            if json_out {
                println!("{}", to_canonical_json(&rep.to_json()));
            } else {
                println!(
                    "halted={} passed={} obligations={}",
                    rep.halted, rep.passed, rep.obligations_count
                );
                for d in &rep.diagnostics {
                    println!("  {}: {}", d.code, d.message);
                }
            }
            if rep.passed { 0 } else { 2 }
        }
    }
}

fn cmd_parse(args: &[String]) -> i32 {
    let Some(path) = args.iter().find(|a| !a.starts_with('-')) else {
        eprintln!("Usage: skylang parse <file.lx|dir> [--project] --json [--ir | --detail | --full] [--desugar]");
        return 2;
    };
    let resolve_project = args.iter().any(|a| a == "--project") || Path::new(path).is_dir();
    match load_target(path, resolve_project) {
        Ok(mut prog) => {
            if args.iter().any(|a| a == "--ir") {
                match try_contract_ir(&prog) {
                    Ok(ir) => println!("{}", to_canonical_json(&ir.unwrap_or(JsonValue::Null))),
                    Err(e) => {
                        let perr = ProjectError::new(e.code, e.message, Some(path.clone()), e.span);
                        let mut top = BTreeMap::new();
                        top.insert("error".to_string(), error_diag_json(&perr));
                        println!("{}", to_canonical_json(&JsonValue::Object(top)));
                        return 2;
                    }
                }
            } else if args.iter().any(|a| a == "--detail" || a == "--full") {
                if args.iter().any(|a| a == "--desugar") {
                    if let Err(e) = desugar_ergonomics(&mut prog) {
                        let perr = ProjectError::new(e.code, e.message, Some(path.clone()), e.span);
                        let mut top = BTreeMap::new();
                        top.insert("error".to_string(), error_diag_json(&perr));
                        println!("{}", to_canonical_json(&JsonValue::Object(top)));
                        return 2;
                    }
                }
                let json = if args.iter().any(|a| a == "--full") {
                    r1_full_summary(&prog)
                } else {
                    r1_detail_summary(&prog)
                };
                println!("{}", to_canonical_json(&json));
            } else {
                println!("{}", to_canonical_json(&frontend_summary(&prog)));
            }
            0
        }
        Err(perr) => {
            let mut top = BTreeMap::new();
            top.insert("error".to_string(), error_diag_json(&perr));
            println!("{}", to_canonical_json(&JsonValue::Object(top)));
            2
        }
    }
}

fn cmd_bench(args: &[String]) -> i32 {
    let mut file_path: Option<String> = None;
    let mut iters: usize = 20;
    let mut json_out = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => json_out = true,
            "--iterations" => {
                i += 1;
                if i < args.len() {
                    iters = args[i].parse().unwrap_or(20).max(1);
                }
            }
            s if !s.starts_with('-') => file_path = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let Some(path) = file_path else {
        eprintln!("Usage: skylang bench <file.lx> [--iterations N] [--json]");
        return 2;
    };
    let src = match fs::read_to_string(&path) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("failed to read {path}: {e}");
            return 2;
        }
    };
    let mut times_ms = Vec::with_capacity(iters);
    for _ in 0..iters {
        let t0 = Instant::now();
        let prog = parse_source(&src).expect("valid bench file");
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed, "bench file must pass E3");
        times_ms.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    times_ms.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let median = times_ms[times_ms.len() / 2];
    let min_v = times_ms[0];
    let max_v = times_ms[times_ms.len() - 1];
    if json_out {
        println!(
            "{{\"iterations\":{iters},\"median_ms\":{median:.4},\"min_ms\":{min_v:.4},\"max_ms\":{max_v:.4}}}"
        );
    } else {
        println!("skylang E3 parse+verify ({iters} runs): median={median:.4}ms min={min_v:.4}ms max={max_v:.4}ms");
    }
    0
}

fn cmd_emit_sql(args: &[String]) -> i32 {
    let Some(path) = args.iter().find(|a| !a.starts_with('-')) else {
        eprintln!("Usage: skylang emit-sql <file.lx|dir> [--project] [--transitions]");
        return 2;
    };
    let resolve_project = args.iter().any(|a| a == "--project") || Path::new(path).is_dir();
    let mut prog = match load_target(path, resolve_project) {
        Ok(p) => p,
        Err(perr) => {
            eprintln!("{}:{}: {}", perr.code, path, perr.message);
            return 2;
        }
    };
    if let Err(e) = desugar_ergonomics(&mut prog) {
        eprintln!("{}:{}: {}", e.code, path, e.message);
        return 2;
    }
    if args.iter().any(|a| a == "--transitions") {
        match emit_transition_sql(&prog) {
            Ok(map) => {
                let obj: BTreeMap<String, JsonValue> = map
                    .into_iter()
                    .map(|(k, v)| (k, JsonValue::Str(v)))
                    .collect();
                println!("{}", to_canonical_json(&JsonValue::Object(obj)));
                0
            }
            Err(e) => {
                eprintln!("emit-sql error: {e}");
                2
            }
        }
    } else {
        let mut parts = Vec::new();
        for sys in &prog.systems {
            match emit_sql(sys) {
                Ok(sql) => parts.push(sql),
                Err(e) => {
                    eprintln!("emit-sql error: {e}");
                    return 2;
                }
            }
        }
        print!("{}", parts.join("\n"));
        0
    }
}

fn cmd_emit_openapi(args: &[String]) -> i32 {
    let Some(path) = args.iter().find(|a| !a.starts_with('-')) else {
        eprintln!("Usage: skylang emit-openapi <file.lx|dir> [--project]");
        return 2;
    };
    let resolve_project = args.iter().any(|a| a == "--project") || Path::new(path).is_dir();
    let mut prog = match load_target(path, resolve_project) {
        Ok(p) => p,
        Err(perr) => {
            eprintln!("{}:{}: {}", perr.code, path, perr.message);
            return 2;
        }
    };
    if let Err(e) = desugar_ergonomics(&mut prog) {
        eprintln!("{}:{}: {}", e.code, path, e.message);
        return 2;
    }
    match emit_openapi_program(&prog.systems) {
        Ok(doc) => {
            print!("{doc}");
            0
        }
        Err(e) => {
            eprintln!("emit-openapi error: {e}");
            2
        }
    }
}

fn cmd_emit_screens(args: &[String]) -> i32 {
    let mut path_arg: Option<String> = None;
    let mut out_dir: Option<String> = None;
    let resolve_project = args.iter().any(|a| a == "--project");
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--project" => {}
            "--out" => {
                i += 1;
                if i < args.len() {
                    out_dir = Some(args[i].clone());
                }
            }
            s if !s.starts_with('-') => path_arg = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let Some(path) = path_arg else {
        eprintln!("Usage: skylang emit-screens <file.lx|dir> [--project] [--out <dir>]");
        return 2;
    };
    let mut prog = match load_target(&path, resolve_project) {
        Ok(p) => p,
        Err(perr) => {
            eprintln!("{}:{}: {}", perr.code, path, perr.message);
            return 2;
        }
    };
    if let Err(e) = desugar_ergonomics(&mut prog) {
        eprintln!("{}:{}: {}", e.code, path, e.message);
        return 2;
    }
    let mut files: BTreeMap<String, String> = BTreeMap::new();
    for sys in &prog.systems {
        match emit_screen_files(sys) {
            Ok(sys_files) => files.extend(sys_files),
            Err(e) => {
                let mut err_obj = BTreeMap::new();
                err_obj.insert("code".to_string(), JsonValue::Str(e.code.clone()));
                err_obj.insert("message".to_string(), JsonValue::Str(e.message.clone()));
                err_obj.insert("line".to_string(), JsonValue::Int(e.span.line as i128));
                err_obj.insert("col".to_string(), JsonValue::Int(e.span.col as i128));
                let mut top = BTreeMap::new();
                top.insert("error".to_string(), JsonValue::Object(err_obj));
                eprintln!("{}", to_canonical_json(&JsonValue::Object(top)));
                return 2;
            }
        }
    }
    if let Some(dir) = out_dir {
        let base = Path::new(&dir);
        for (rel, content) in &files {
            let dest = base.join(rel);
            if let Some(parent) = dest.parent() {
                if let Err(e) = fs::create_dir_all(parent) {
                    eprintln!("failed to create dir {}: {e}", parent.display());
                    return 2;
                }
            }
            if let Err(e) = fs::write(&dest, content) {
                eprintln!("failed to write {}: {e}", dest.display());
                return 2;
            }
        }
    }
    let json_files: BTreeMap<String, JsonValue> = files
        .into_iter()
        .map(|(k, v)| (k, JsonValue::Str(v)))
        .collect();
    println!("{}", to_canonical_json(&JsonValue::Object(json_files)));
    0
}

fn cmd_lock(args: &[String]) -> i32 {
    let mut path_arg: Option<String> = None;
    let mut out_path: Option<String> = None;
    let mut stdout_only = false;
    let mut explicit_rev: Option<u64> = None;
    let mut applied: Vec<String> = Vec::new();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--stdout" => stdout_only = true,
            "--revision" => {
                i += 1;
                if i < args.len() {
                    explicit_rev = Some(args[i].parse().unwrap_or(1));
                }
            }
            "--applied" => {
                i += 1;
                if i < args.len() {
                    applied.push(args[i].clone());
                }
            }
            "--out" => {
                i += 1;
                if i < args.len() {
                    out_path = Some(args[i].clone());
                }
            }
            s if !s.starts_with('-') => path_arg = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let Some(raw_path) = path_arg else {
        eprintln!("Usage: skylang lock <file.lx|dir> [--revision N] [--applied <mig>] [--out <path>] [--stdout]");
        return 2;
    };
    let (proj_dir, entry_file) = match resolve_entry_file(Path::new(&raw_path)) {
        Ok(pair) => pair,
        Err(e) => {
            eprintln!("lock error: {e}");
            return 2;
        }
    };
    let canonical = match fs::read_to_string(&entry_file) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("failed to read {}: {e}", entry_file.display());
            return 2;
        }
    };
    let src_files = if Path::new(&raw_path).is_dir() {
        match load_project_from_disk(&proj_dir) {
            Ok(loaded) => loaded.modules,
            Err(_) => vec![entry_file
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_else(|| "main.lx".to_string())],
        }
    } else {
        vec![entry_file
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| raw_path.clone())]
    };

    let dest_path = out_path
        .as_ref()
        .map(PathBuf::from)
        .unwrap_or_else(|| proj_dir.join("skylang.lock.json"));

    let mut revision = explicit_rev.unwrap_or(1);
    let mut merged_applied: Vec<String> = Vec::new();
    if out_path.is_none() && !stdout_only && dest_path.is_file() {
        if let Ok(prev_raw) = fs::read_to_string(&dest_path) {
            if let Ok(prev_val) = parse_json(&prev_raw) {
                if explicit_rev.is_none() {
                    if let Some(prev_rev) = prev_val.get("revision").and_then(JsonValue::as_i128) {
                        revision = (prev_rev.max(0) as u64) + 1;
                    }
                }
                if let Some(prev_apps) = prev_val.get("applied_migrations").and_then(JsonValue::as_array) {
                    for a in prev_apps {
                        if let Some(s) = a.as_str() {
                            merged_applied.push(s.to_string());
                        }
                    }
                }
            }
        }
    }
    for a in applied {
        if !merged_applied.contains(&a) {
            merged_applied.push(a);
        }
    }

    let lock_val = build_lockfile_json(
        &canonical,
        &src_files,
        revision,
        &merged_applied,
        &BTreeMap::new(),
    );
    let encoded = to_canonical_json(&lock_val);
    if stdout_only {
        println!("{encoded}");
    } else {
        if let Some(parent) = dest_path.parent() {
            if !parent.as_os_str().is_empty() {
                if let Err(e) = fs::create_dir_all(parent) {
                    eprintln!("failed to create dir {}: {e}", parent.display());
                    return 2;
                }
            }
        }
        if let Err(e) = fs::write(&dest_path, format!("{encoded}\n")) {
            eprintln!("failed to write lockfile {}: {e}", dest_path.display());
            return 2;
        }
        println!("wrote {}", dest_path.display());
    }
    0
}

fn cmd_diff_schema(args: &[String]) -> i32 {
    let mut positional: Vec<String> = Vec::new();
    let mut revision: u64 = 1;
    let resolve_project = args.iter().any(|a| a == "--project");
    let use_z3 = args.iter().any(|a| a == "--z3") && !args.iter().any(|a| a == "--no-z3");
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--project" | "--z3" | "--no-z3" => {}
            "--revision" => {
                i += 1;
                if i < args.len() {
                    revision = args[i].parse().unwrap_or(1);
                }
            }
            s if !s.starts_with('-') => positional.push(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    if positional.len() < 2 {
        eprintln!("Usage: skylang diff-schema <old.lx|lock.json> <new.lx|dir> [--project] [--revision N] [--z3|--no-z3]");
        return 2;
    }
    let old_path = &positional[0];
    let new_path = &positional[1];
    let old_raw = match fs::read_to_string(old_path) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("failed to read {old_path}: {e}");
            return 2;
        }
    };
    let old_src = if old_path.ends_with(".json") {
        let parsed = match parse_json(&old_raw) {
            Ok(v) => v,
            Err(e) => {
                eprintln!("invalid lockfile JSON {old_path}: {e}");
                return 2;
            }
        };
        if let JsonValue::Object(ref map) = parsed {
            if let Some(JsonValue::Int(r)) = map.get("revision") {
                revision = (*r).max(0) as u64;
            }
            match map.get("canonical_lx") {
                Some(JsonValue::Str(s)) => s.clone(),
                _ => {
                    eprintln!("lockfile {old_path} missing canonical_lx");
                    return 2;
                }
            }
        } else {
            eprintln!("lockfile {old_path} must be a JSON object");
            return 2;
        }
    } else {
        old_raw
    };
    let mut old_prog = match parse_source(&old_src) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("{}:{}: {}", e.code, old_path, e.message);
            return 2;
        }
    };
    if let Err(e) = desugar_ergonomics(&mut old_prog) {
        eprintln!("{}:{}: {}", e.code, old_path, e.message);
        return 2;
    }
    let mut new_prog = match load_target(new_path, resolve_project) {
        Ok(p) => p,
        Err(perr) => {
            eprintln!("{}:{}: {}", perr.code, new_path, perr.message);
            return 2;
        }
    };
    if let Err(e) = desugar_ergonomics(&mut new_prog) {
        eprintln!("{}:{}: {}", e.code, new_path, e.message);
        return 2;
    }
    let (Some(old_sys), Some(new_sys)) = (old_prog.systems.first(), new_prog.systems.first()) else {
        eprintln!("diff-schema requires at least one system in both old and new sources");
        return 2;
    };
    let res = if use_z3 {
        let mut refs: BTreeMap<String, Refinement> = BTreeMap::new();
        for r in old_sys.refinements.iter().chain(new_sys.refinements.iter()) {
            refs.insert(r.name.clone(), r.clone());
        }
        let mut entail = |oe: &crate::ast::Entity, ne: &crate::ast::Entity| {
            smt::native::check_entity_entailment_z3(oe, ne, &refs, 5000)
        };
        diff_systems_for_migration_with_entailment(old_sys, new_sys, revision, &mut entail)
    } else {
        diff_systems_for_migration(old_sys, new_sys, revision)
    };
    match res {
        Ok(report) => {
            println!("{}", to_canonical_json(&report.to_json()));
            if report.migration_safe { 0 } else { 2 }
        }
        Err(e) => {
            eprintln!("diff-schema error: {e}");
            2
        }
    }
}

fn cmd_migrate(args: &[String]) -> i32 {
    let mut target: Option<String> = None;
    let json_out = args.iter().any(|a| a == "--json");
    let apply = args.iter().any(|a| a == "--apply");
    let explicit_z3 = args.iter().any(|a| a == "--z3");
    let no_z3 = args.iter().any(|a| a == "--no-z3");
    for a in args {
        if !a.starts_with('-') {
            target = Some(a.clone());
        }
    }
    let target_str = target.unwrap_or_else(|| ".".to_string());
    let (proj_dir, entry_file) = match resolve_entry_file(Path::new(&target_str)) {
        Ok(pair) => pair,
        Err(e) => {
            eprintln!("migrate error: {e}");
            return 2;
        }
    };
    let lock_path = proj_dir.join("skylang.lock.json");
    if !lock_path.is_file() {
        eprintln!("migrate error: missing lockfile {} (run `skylang lock` first)", lock_path.display());
        return 2;
    }
    let lock_raw = match fs::read_to_string(&lock_path) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("failed to read {}: {e}", lock_path.display());
            return 2;
        }
    };
    let lock_val = match parse_json(&lock_raw) {
        Ok(v) => v,
        Err(e) => {
            eprintln!("invalid lockfile JSON: {e}");
            return 2;
        }
    };
    let prev_rev = lock_val.get("revision").and_then(JsonValue::as_i128).unwrap_or(1).max(0) as u64;
    let Some(old_src) = lock_val.get("canonical_lx").and_then(JsonValue::as_str) else {
        eprintln!("lockfile missing canonical_lx");
        return 2;
    };
    let mut old_prog = match parse_source(old_src) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("{}: {}", e.code, e.message);
            return 2;
        }
    };
    let mut new_prog = match load_target(&entry_file.display().to_string(), Path::new(&target_str).is_dir()) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("{}: {}", e.code, e.message);
            return 2;
        }
    };
    let _ = desugar_ergonomics(&mut old_prog);
    let _ = desugar_ergonomics(&mut new_prog);
    let (Some(old_sys), Some(new_sys)) = (old_prog.systems.first(), new_prog.systems.first()) else {
        eprintln!("migrate requires at least one system in lockfile and target");
        return 2;
    };
    let use_z3 = !no_z3 && (explicit_z3 || smt::native::find_z3_binary().is_some());
    let res = if use_z3 {
        let mut refs: BTreeMap<String, Refinement> = BTreeMap::new();
        for r in old_sys.refinements.iter().chain(new_sys.refinements.iter()) {
            refs.insert(r.name.clone(), r.clone());
        }
        let mut entail = |oe: &crate::ast::Entity, ne: &crate::ast::Entity| {
            smt::native::check_entity_entailment_z3(oe, ne, &refs, 5000)
        };
        diff_systems_for_migration_with_entailment(old_sys, new_sys, prev_rev, &mut entail)
    } else {
        diff_systems_for_migration(old_sys, new_sys, prev_rev)
    };
    let report = match res {
        Ok(r) => r,
        Err(e) => {
            eprintln!("migrate error: {e}");
            return 2;
        }
    };
    if json_out {
        println!("{}", to_canonical_json(&report.to_json()));
    }
    if !report.migration_safe {
        if !json_out {
            for d in &report.migration_diagnostics {
                eprintln!("  {}: {}", d.code, d.message);
            }
        }
        return 2;
    }
    if report.migration_sql.is_empty() {
        if !json_out {
            println!("no schema migration needed");
        }
        return 0;
    }
    let mig_dir = proj_dir.join("migrations");
    if let Err(e) = fs::create_dir_all(&mig_dir) {
        eprintln!("failed to create {}: {e}", mig_dir.display());
        return 2;
    }
    let mig_path = mig_dir.join(&report.migration_name);
    if let Err(e) = fs::write(&mig_path, &report.migration_sql) {
        eprintln!("failed to write {}: {e}", mig_path.display());
        return 2;
    }
    if !json_out {
        println!("wrote {}", mig_path.display());
    }
    if apply {
        let new_canonical = match fs::read_to_string(&entry_file) {
            Ok(s) => s,
            Err(e) => {
                eprintln!("failed to read {}: {e}", entry_file.display());
                return 2;
            }
        };
        let mut applied: Vec<String> = Vec::new();
        if let Some(prev_apps) = lock_val.get("applied_migrations").and_then(JsonValue::as_array) {
            for a in prev_apps {
                if let Some(s) = a.as_str() {
                    applied.push(s.to_string());
                }
            }
        }
        if !applied.contains(&report.migration_name) {
            applied.push(report.migration_name.clone());
        }
        let mut src_files: Vec<String> = Vec::new();
        if let Some(sf) = lock_val.get("source_files").and_then(JsonValue::as_array) {
            for s in sf {
                if let Some(v) = s.as_str() {
                    src_files.push(v.to_string());
                }
            }
        }
        if src_files.is_empty() {
            src_files.push(
                entry_file
                    .file_name()
                    .map(|n| n.to_string_lossy().to_string())
                    .unwrap_or_else(|| "main.lx".to_string()),
            );
        }
        let updated = build_lockfile_json(
            &new_canonical,
            &src_files,
            prev_rev + 1,
            &applied,
            &BTreeMap::new(),
        );
        if let Err(e) = fs::write(&lock_path, format!("{}\n", to_canonical_json(&updated))) {
            eprintln!("failed to update {}: {e}", lock_path.display());
            return 2;
        }
        if !json_out {
            println!("updated {}", lock_path.display());
        }
    }
    0
}

fn cmd_worlds(args: &[String]) -> i32 {
    let json_out = args.iter().any(|a| a == "--json");
    let pos: Vec<&String> = args.iter().filter(|a| !a.starts_with('-')).collect();
    if pos.len() < 2 {
        eprintln!("Usage: skylang worlds <old.lx> <new.lx> [--json]");
        return 2;
    }
    let old_p = match load_single_file(pos[0]) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("{}:{}: {}", e.code, pos[0], e.message);
            return 2;
        }
    };
    let new_p = match load_single_file(pos[1]) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("{}:{}: {}", e.code, pos[1], e.message);
            return 2;
        }
    };
    let (Some(old_sys), Some(new_sys)) = (old_p.systems.first(), new_p.systems.first()) else {
        eprintln!("worlds requires at least one system in both files");
        return 2;
    };
    match smt::native::world_diff_systems_z3(old_sys, new_sys, 5000) {
        Ok(rep) => {
            if json_out {
                println!("{}", to_canonical_json(&rep.to_json()));
            } else {
                for ent in &rep.entities {
                    println!("{}: {}", ent.entity, ent.relation);
                }
            }
            0
        }
        Err(e) => {
            eprintln!("worlds error: {e}");
            2
        }
    }
}

fn cmd_collapse(args: &[String]) -> i32 {
    let mut target: Option<String> = None;
    let mut plan_only = false;
    let mut choices_path: Option<String> = None;
    let mut impl_name: Option<String> = None;
    let mut out_path: Option<String> = None;
    let mut json_out = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--plan" => plan_only = true,
            "--defaults" => {}
            "--json" => json_out = true,
            "--choices" => {
                i += 1;
                if i < args.len() {
                    choices_path = Some(args[i].clone());
                }
            }
            "--impl" => {
                i += 1;
                if i < args.len() {
                    impl_name = Some(args[i].clone());
                }
            }
            "--out" => {
                i += 1;
                if i < args.len() {
                    out_path = Some(args[i].clone());
                }
            }
            s if !s.starts_with('-') => target = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let Some(path) = target else {
        eprintln!("Usage: skylang collapse <file.lx|dir> [--plan] [--defaults] [--choices <path.json>] [--impl <Name>] [--out <path.lx>] [--json]");
        return 2;
    };
    let prog = match load_target(&path, Path::new(&path).is_dir()) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("{}:{}: {}", e.code, path, e.message);
            return 2;
        }
    };
    if plan_only {
        let plan = build_collapse_plan(&prog);
        if json_out {
            println!("{}", to_canonical_json(&plan.to_json()));
        } else {
            println!(
                "spec={} has_empty={} open_scopes={}",
                plan.spec_system,
                plan.has_empty,
                plan.open_scopes.len()
            );
        }
        return if plan.has_empty { 2 } else { 0 };
    }
    let choices_val = if let Some(ref cp) = choices_path {
        let raw = match fs::read_to_string(cp) {
            Ok(s) => s,
            Err(e) => {
                eprintln!("failed to read choices {cp}: {e}");
                return 2;
            }
        };
        match parse_json(&raw) {
            Ok(v) => Some(v),
            Err(e) => {
                eprintln!("invalid choices JSON {cp}: {e}");
                return 2;
            }
        }
    } else {
        None
    };
    let res = collapse_program(&prog, choices_val.as_ref(), impl_name.as_deref());
    if res.ok {
        if let Some(ref dest_s) = out_path {
            let dest = Path::new(dest_s);
            if let Some(parent) = dest.parent() {
                if !parent.as_os_str().is_empty() {
                    if let Err(e) = fs::create_dir_all(parent) {
                        eprintln!("failed to create {}: {e}", parent.display());
                        return 2;
                    }
                }
            }
            if let Err(e) = fs::write(dest, &res.source_lx) {
                eprintln!("failed to write {}: {e}", dest.display());
                return 2;
            }
        }
    }
    if json_out {
        println!("{}", to_canonical_json(&res.to_json()));
    } else {
        println!(
            "ok={} spec={} impl={} refinement_passed={}",
            res.ok, res.spec_system, res.impl_system, res.refinement_passed
        );
    }
    if res.ok { 0 } else { 2 }
}

fn cmd_init(args: &[String]) -> i32 {
    let mut target_dir = ".".to_string();
    let mut name: Option<String> = None;
    let mut template = "e3".to_string();
    let mut force = false;
    let mut json_out = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--force" => force = true,
            "--json" => json_out = true,
            "--name" => {
                i += 1;
                if i < args.len() {
                    name = Some(args[i].clone());
                }
            }
            "--template" => {
                i += 1;
                if i < args.len() {
                    template = args[i].clone();
                }
            }
            s if !s.starts_with('-') => target_dir = s.to_string(),
            _ => {}
        }
        i += 1;
    }
    match init_project(Path::new(&target_dir), name.as_deref(), &template, force) {
        Ok(res) => {
            if json_out {
                println!("{}", to_canonical_json(&res));
            } else {
                let sys = res.get("system").and_then(JsonValue::as_str).unwrap_or("");
                let dir = res.get("dir").and_then(JsonValue::as_str).unwrap_or(&target_dir);
                let tmpl = res.get("template").and_then(JsonValue::as_str).unwrap_or(&template);
                println!("initialized {sys} ({tmpl}) in {dir}");
            }
            0
        }
        Err(e) => {
            eprintln!("init error: {e}");
            2
        }
    }
}

fn cmd_doctor(args: &[String]) -> i32 {
    let strict = args.iter().any(|a| a == "--strict");
    let json_out = args.iter().any(|a| a == "--json");
    let rep = run_doctor(strict);
    if json_out {
        println!("{}", to_canonical_json(&rep));
    } else {
        println!("{}", format_doctor_report(&rep));
    }
    let ok = rep.get("ok").and_then(JsonValue::as_bool).unwrap_or(false);
    if ok { 0 } else { 2 }
}

fn cmd_mcp(args: &[String]) -> i32 {
    let mut root: Option<PathBuf> = None;
    let mut no_z3 = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--no-z3" => no_z3 = true,
            "--root" => {
                i += 1;
                if i < args.len() {
                    root = Some(PathBuf::from(&args[i]));
                }
            }
            _ => {}
        }
        i += 1;
    }
    run_stdio_mcp(root.as_deref(), no_z3)
}

fn cmd_emit_ts(args: &[String]) -> i32 {
    let Some(path) = args.iter().find(|a| !a.starts_with('-')) else {
        eprintln!("Usage: skylang emit-ts <file.lx|dir> [--project] [--outbox] [--terraform]");
        return 2;
    };
    let resolve_project = args.iter().any(|a| a == "--project") || Path::new(path).is_dir();
    let mut prog = match load_target(path, resolve_project) {
        Ok(p) => p,
        Err(perr) => {
            eprintln!("{}:{}: {}", perr.code, path, perr.message);
            return 2;
        }
    };
    if let Err(e) = desugar_ergonomics(&mut prog) {
        eprintln!("{}:{}: {}", e.code, path, e.message);
        return 2;
    }
    if args.iter().any(|a| a == "--terraform") {
        let mut out = String::new();
        for sys in &prog.systems {
            out.push_str(&emit_terraform(sys));
        }
        print!("{out}");
        return 0;
    }
    if args.iter().any(|a| a == "--outbox") {
        for sys in &prog.systems {
            let disp = emit_outbox_dispatcher(sys);
            if !disp.is_empty() {
                print!("{disp}");
                return 0;
            }
        }
        return 0;
    }
    match emit_typescript_program(&prog.systems) {
        Ok(ts) => {
            print!("{ts}");
            0
        }
        Err(e) => {
            eprintln!("emit-ts error: {e}");
            2
        }
    }
}

fn find_executable(name: &str) -> Option<PathBuf> {
    let path_var = std::env::var_os("PATH")?;
    #[allow(unused_mut)]
    let mut names = vec![name.to_string()];
    #[cfg(windows)]
    {
        if !name.contains('.') {
            names.push(format!("{name}.exe"));
            names.push(format!("{name}.cmd"));
        }
    }
    for dir in std::env::split_paths(&path_var) {
        for cand_name in &names {
            let p = dir.join(cand_name);
            if p.is_file() {
                return Some(p);
            }
        }
    }
    None
}

fn resolve_confined_asset(base_dir: &Path, raw_rel: &str) -> Result<PathBuf, String> {
    let base_canon = base_dir
        .canonicalize()
        .map_err(|e| format!("cannot resolve project directory {}: {e}", base_dir.display()))?;
    let joined = if Path::new(raw_rel).is_absolute() {
        PathBuf::from(raw_rel)
    } else {
        base_dir.join(raw_rel)
    };
    let canon = joined
        .canonicalize()
        .map_err(|_| format!("declared asset not found: {raw_rel}"))?;
    if !canon.starts_with(&base_canon) {
        return Err(format!("declared asset escapes project root: {raw_rel}"));
    }
    if !canon.is_file() {
        return Err(format!("declared asset is not a file: {raw_rel}"));
    }
    Ok(canon)
}

fn parse_cargo_bin_names(cargo_toml_text: &str) -> Vec<String> {
    let mut bin_names = Vec::new();
    let mut pkg_names = Vec::new();
    let mut section = "";
    for raw_line in cargo_toml_text.lines() {
        let line = raw_line.split('#').next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            let hdr = line.trim();
            section = match hdr {
                "[[bin]]" => "bin",
                "[package]" => "package",
                _ => "other",
            };
            continue;
        }
        if section != "bin" && section != "package" {
            continue;
        }
        let Some((k, v)) = line.split_once('=') else {
            continue;
        };
        if k.trim() != "name" {
            continue;
        }
        let val = v.trim().trim_matches('"').trim_matches('\'').trim();
        if !val.is_empty() {
            if section == "bin" {
                bin_names.push(val.to_string());
            } else {
                pkg_names.push(val.to_string());
            }
        }
    }
    bin_names.extend(pkg_names);
    bin_names
}

fn is_non_empty_executable_file(path: &Path) -> bool {
    let Ok(meta) = fs::metadata(path) else {
        return false;
    };
    if !meta.is_file() || meta.len() == 0 {
        return false;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if meta.permissions().mode() & 0o111 == 0 {
            return false;
        }
    }
    true
}

fn find_compiled_cargo_binary(rel_dir: &Path, cargo_toml: &Path) -> Option<PathBuf> {
    if let Ok(text) = fs::read_to_string(cargo_toml) {
        for raw_name in parse_cargo_bin_names(&text) {
            let mut candidates = vec![raw_name.clone()];
            let underscore = raw_name.replace('-', "_");
            if underscore != raw_name {
                candidates.push(underscore);
            }
            for cand in candidates {
                let fname = if cfg!(windows) {
                    format!("{cand}.exe")
                } else {
                    cand
                };
                let p = rel_dir.join(fname);
                if is_non_empty_executable_file(&p) {
                    return Some(p);
                }
            }
        }
    }
    let mut entries: Vec<(String, PathBuf)> = fs::read_dir(rel_dir)
        .ok()?
        .flatten()
        .filter_map(|ent| {
            let fname = ent.file_name().to_str()?.to_string();
            Some((fname, ent.path()))
        })
        .collect();
    entries.sort_by(|a, b| a.0.cmp(&b.0));
    for (fname, p) in entries {
        if fname.starts_with('.') {
            continue;
        }
        if !is_non_empty_executable_file(&p) {
            continue;
        }
        let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("");
        if cfg!(windows) {
            if ext == "exe" {
                return Some(p);
            }
        } else if ext.is_empty() {
            return Some(p);
        }
    }
    None
}

fn compile_native_fabric(
    lang: &str,
    src_canon: &Path,
    manifest_dir: Option<&Path>,
    fabric_name: &str,
) -> Result<Option<(String, Vec<u8>)>, String> {
    let bin_name = if cfg!(windows) { "fabric.exe" } else { "fabric" };
    let tmp_root = std::env::temp_dir().join(format!(
        "skylang_fab_{}_{}_{}",
        fabric_name.to_lowercase(),
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
    ));
    match lang {
        "rust" => {
            if let Some(mdir) = manifest_dir {
                let cargo_toml = mdir.join("Cargo.toml");
                if cargo_toml.is_file() {
                    let Some(cargo) = find_executable("cargo") else {
                        return Ok(None);
                    };
                    let _ = fs::create_dir_all(&tmp_root);
                    let status = std::process::Command::new(cargo)
                        .args(["build", "--release", "--manifest-path"])
                        .arg(&cargo_toml)
                        .env("CARGO_TARGET_DIR", &tmp_root)
                        .status()
                        .map_err(|e| format!("failed to run cargo for fabric {fabric_name}: {e}"))?;
                    if !status.success() {
                        let _ = fs::remove_dir_all(&tmp_root);
                        return Err(format!("cargo build failed for fabric {fabric_name}"));
                    }
                    let rel_dir = tmp_root.join("release");
                    let found = find_compiled_cargo_binary(&rel_dir, &cargo_toml);
                    let Some(bin_path) = found else {
                        let _ = fs::remove_dir_all(&tmp_root);
                        return Err(format!("no compiled binary found for Rust fabric {fabric_name}"));
                    };
                    let bytes = fs::read(&bin_path)
                        .map_err(|e| format!("failed to read compiled fabric {}: {e}", bin_path.display()))?;
                    let _ = fs::remove_dir_all(&tmp_root);
                    return Ok(Some((bin_name.to_string(), bytes)));
                }
            }
            let Some(rustc) = find_executable("rustc") else {
                return Ok(None);
            };
            let _ = fs::create_dir_all(&tmp_root);
            let out_bin = tmp_root.join(bin_name);
            let status = std::process::Command::new(rustc)
                .arg("-O")
                .arg(src_canon)
                .arg("-o")
                .arg(&out_bin)
                .status()
                .map_err(|e| format!("failed to run rustc for fabric {fabric_name}: {e}"))?;
            if !status.success() {
                let _ = fs::remove_dir_all(&tmp_root);
                return Err(format!("rustc failed for fabric {fabric_name}"));
            }
            let bytes = fs::read(&out_bin).map_err(|e| e.to_string())?;
            let _ = fs::remove_dir_all(&tmp_root);
            Ok(Some((bin_name.to_string(), bytes)))
        }
        "go" => {
            let Some(go_bin) = find_executable("go") else {
                return Ok(None);
            };
            let _ = fs::create_dir_all(&tmp_root);
            let out_bin = tmp_root.join(bin_name);
            let cwd = manifest_dir.unwrap_or_else(|| src_canon.parent().unwrap_or_else(|| Path::new(".")));
            let status = std::process::Command::new(go_bin)
                .args(["build", "-o"])
                .arg(&out_bin)
                .arg(src_canon)
                .current_dir(cwd)
                .status()
                .map_err(|e| format!("failed to run go build for fabric {fabric_name}: {e}"))?;
            if !status.success() {
                let _ = fs::remove_dir_all(&tmp_root);
                return Err(format!("go build failed for fabric {fabric_name}"));
            }
            let bytes = fs::read(&out_bin).map_err(|e| e.to_string())?;
            let _ = fs::remove_dir_all(&tmp_root);
            Ok(Some((bin_name.to_string(), bytes)))
        }
        _ => Ok(None),
    }
}

fn collect_external_build_assets(
    prog: &Program,
    src_dir: &Path,
    compile_fabrics: bool,
) -> Result<crate::emit::build::ExternalBuildAssets, (String, String)> {
    use crate::emit::build::ExternalBuildAssets;
    use skylang_e3::sha256::sha256_hex;

    let mut assets = ExternalBuildAssets::default();
    let Some(system) = prog.systems.first() else {
        return Ok(assets);
    };

    for fj in &system.forges {
        let canon = resolve_confined_asset(src_dir, &fj.path)
            .map_err(|m| ("LXF001".to_string(), m))?;
        let src_text = fs::read_to_string(&canon)
            .map_err(|e| ("LXF001".to_string(), format!("failed to read {}: {e}", fj.path)))?;
        let wasm = crate::forge_wasm::compile_forge_source_to_wasm(&src_text)
            .map_err(|e| ("LXF001".to_string(), format!("forge {} failed: {e}", fj.name)))?;
        assets.wasm_modules.insert(fj.name.clone(), wasm);
    }

    for fd in &system.fabrics {
        if fd.lang == "forge" {
            let canon = resolve_confined_asset(src_dir, &fd.path)
                .map_err(|m| ("LXF001".to_string(), m))?;
            let src_text = fs::read_to_string(&canon)
                .map_err(|e| ("LXF001".to_string(), format!("failed to read {}: {e}", fd.path)))?;
            let wasm = crate::forge_wasm::compile_forge_source_to_wasm(&src_text)
                .map_err(|e| ("LXF001".to_string(), format!("forge fabric {} failed: {e}", fd.name)))?;
            assets.wasm_modules.insert(fd.name.clone(), wasm);
            continue;
        }
        let canon = resolve_confined_asset(src_dir, &fd.path)
            .map_err(|m| ("LXF001".to_string(), m))?;
        let src_bytes = fs::read(&canon)
            .map_err(|e| ("LXF001".to_string(), format!("failed to read {}: {e}", fd.path)))?;
        let src_sha = sha256_hex(&src_bytes);
        let fname = canon
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("fabric")
            .to_string();
        let fabric_dir = format!("fabrics/{}", fd.name);
        let frel = format!("{fabric_dir}/{fname}");
        assets.fabric_files.insert(frel.clone(), src_bytes);
        let is_ts = fd.lang == "typescript";
        if is_ts {
            assets.ts_fabric_sources.push(frel);
        }

        let src_parent = canon.parent().unwrap_or(src_dir);
        let mut manifest_dir: Option<PathBuf> = None;
        let mut manifest_sha = String::new();
        let manifest_candidates: &[&str] = match fd.lang.as_str() {
            "rust" => &["Cargo.toml"],
            "go" => &["go.mod"],
            "python" => &["requirements.txt"],
            "typescript" => &["package.json"],
            _ => &[],
        };
        let parent_dirs: Vec<PathBuf> = if let Some(gp) = src_parent.parent() {
            if src_parent.file_name().and_then(|n| n.to_str()) == Some("src") {
                vec![src_parent.to_path_buf(), gp.to_path_buf()]
            } else {
                vec![src_parent.to_path_buf()]
            }
        } else {
            vec![src_parent.to_path_buf()]
        };
        'search_manifest: for dir in &parent_dirs {
            for mname in manifest_candidates {
                let mp = dir.join(mname);
                if mp.is_file() {
                    if let Ok(mbytes) = fs::read(&mp) {
                        manifest_sha = sha256_hex(&mbytes);
                        let dest_name = if is_ts { "package.json" } else { *mname };
                        assets
                            .fabric_files
                            .insert(format!("{fabric_dir}/{dest_name}"), mbytes);
                        if is_ts && !assets.ts_manifest_dirs.contains(&fabric_dir) {
                            assets.ts_manifest_dirs.push(fabric_dir.clone());
                        }
                        if fd.lang == "python" {
                            assets.has_py_manifest = true;
                        }
                        if fd.lang == "go" {
                            let sum_p = dir.join("go.sum");
                            if sum_p.is_file() {
                                if let Ok(sbytes) = fs::read(&sum_p) {
                                    assets
                                        .fabric_files
                                        .insert(format!("{fabric_dir}/go.sum"), sbytes);
                                }
                            }
                        }
                        manifest_dir = Some(dir.clone());
                        break 'search_manifest;
                    }
                }
            }
        }

        let mut compiled_bin_rel: Option<String> = None;
        if compile_fabrics && (fd.lang == "rust" || fd.lang == "go") {
            match compile_native_fabric(&fd.lang, &canon, manifest_dir.as_deref(), &fd.name) {
                Ok(Some((bname, bbytes))) => {
                    let brel = format!("{fabric_dir}/{bname}");
                    assets.fabric_files.insert(brel.clone(), bbytes);
                    compiled_bin_rel = Some(brel);
                }
                Ok(None) => {}
                Err(e) => return Err(("LXF001".to_string(), e)),
            }
        }

        let mut entry = BTreeMap::new();
        entry.insert("name".to_string(), JsonValue::Str(fd.name.clone()));
        entry.insert("lang".to_string(), JsonValue::Str(fd.lang.clone()));
        entry.insert("timeout_ms".to_string(), JsonValue::Int(fd.timeout_ms.unwrap_or(5000) as i128));
        entry.insert("pool_size".to_string(), JsonValue::Int(fd.pool_size.unwrap_or(1) as i128));
        entry.insert("memory_mb".to_string(), JsonValue::Int(fd.memory_mb.unwrap_or(256) as i128));
        entry.insert("persistent".to_string(), JsonValue::Bool(false));
        entry.insert("sha256".to_string(), JsonValue::Str(src_sha));
        entry.insert("manifest_sha256".to_string(), JsonValue::Str(manifest_sha));
        if let Some(cb) = compiled_bin_rel {
            entry.insert("compiled_bin".to_string(), JsonValue::Str(cb));
        }
        let fn_names: Vec<JsonValue> = fd
            .functions
            .iter()
            .map(|f| JsonValue::Str(f.name.clone()))
            .collect();
        entry.insert("functions".to_string(), JsonValue::Array(fn_names));
        assets.fabric_manifest.push(JsonValue::Object(entry));
    }
    Ok(assets)
}

fn cmd_build(args: &[String]) -> i32 {
    let mut target: Option<String> = None;
    let mut out_dir: Option<String> = None;
    let mut build_target_raw = "node".to_string();
    let mut json_out = false;
    let mut skip_verify = false;
    let mut use_z3 = false;
    let mut compile_fabrics = true;
    let resolve_project = args.iter().any(|a| a == "--project");
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--project" => {}
            "--json" => json_out = true,
            "--skip-verify" => skip_verify = true,
            "--z3" => use_z3 = true,
            "--no-compile-fabrics" => compile_fabrics = false,
            "--out" => {
                i += 1;
                if i < args.len() {
                    out_dir = Some(args[i].clone());
                }
            }
            "--target" => {
                i += 1;
                if i < args.len() {
                    build_target_raw = args[i].clone();
                }
            }
            s if !s.starts_with('-') => target = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let build_target = match crate::emit::build::BuildTarget::parse(&build_target_raw) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("build error: {e}");
            return 2;
        }
    };
    let (Some(path), Some(dest_str)) = (target, out_dir) else {
        eprintln!("Usage: skylang build <file.lx|dir> --out <dir> [--target node|rust|go] [--project] [--json] [--z3] [--skip-verify] [--no-compile-fabrics]");
        return 2;
    };
    let prog = match load_target(&path, resolve_project) {
        Ok(p) => p,
        Err(perr) => {
            if json_out {
                let mut m = BTreeMap::new();
                m.insert("halted".to_string(), JsonValue::Bool(true));
                m.insert("diagnostics".to_string(), JsonValue::Array(vec![error_diag_json(&perr)]));
                println!("{}", to_canonical_json(&JsonValue::Object(m)));
            } else {
                eprintln!("{}:{}: {}", perr.code, path, perr.message);
            }
            return 2;
        }
    };
    let pretty_cert = if skip_verify {
        None
    } else {
        let mut rep = verify_program_constructive(&prog);
        crate::verify_surface::discharge_queries_and_screens(&prog, &mut rep);
        if rep.halted || !rep.passed {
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
            if use_z3 && !has_hard_err && !has_constructive_sat && has_needs_z3 {
                let mut unavail = None;
                if let Some((z3_failed, _z3_obs, z3_diags)) = run_z3_fallback(&prog, &rep, &mut unavail) {
                    if z3_failed {
                        if json_out {
                            let mut m = BTreeMap::new();
                            m.insert("halted".to_string(), JsonValue::Bool(true));
                            m.insert("tier".to_string(), JsonValue::Str("z3_smtlib".to_string()));
                            m.insert("diagnostics".to_string(), JsonValue::Array(z3_diags));
                            println!("{}", to_canonical_json(&JsonValue::Object(m)));
                        } else {
                            eprintln!("BUILD_HALTED tier=z3_smtlib");
                        }
                        return 2;
                    }
                    None
                } else {
                    if let Some(msg) = unavail {
                        rep.diagnostics.push(crate::constructive::Diagnostic {
                            code: "LXE303".to_string(),
                            message: msg,
                            line: 1,
                            col: 1,
                        });
                    }
                    if json_out {
                        println!("{}", to_canonical_json(&rep.to_json()));
                    } else {
                        eprintln!("BUILD_HALTED halted={} passed={}", rep.halted, rep.passed);
                        for d in &rep.diagnostics {
                            eprintln!("  {}: {}", d.code, d.message);
                        }
                    }
                    return 2;
                }
            } else {
                if json_out {
                    println!("{}", to_canonical_json(&rep.to_json()));
                } else {
                    eprintln!("BUILD_HALTED halted={} passed={}", rep.halted, rep.passed);
                    for d in &rep.diagnostics {
                        eprintln!("  {}: {}", d.code, d.message);
                    }
                }
                return 2;
            }
        } else {
            rep.proof_certificate.as_ref().map(to_canonical_json)
        }
    };
    let src_dir = if Path::new(&path).is_dir() {
        Path::new(&path).to_path_buf()
    } else {
        Path::new(&path)
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or_else(|| Path::new("."))
            .to_path_buf()
    };
    let assets = match collect_external_build_assets(&prog, &src_dir, compile_fabrics) {
        Ok(a) => a,
        Err((code, message)) => {
            if json_out {
                let mut dm = BTreeMap::new();
                dm.insert("code".to_string(), JsonValue::Str(code));
                dm.insert("message".to_string(), JsonValue::Str(message));
                let mut top = BTreeMap::new();
                top.insert("halted".to_string(), JsonValue::Bool(true));
                top.insert("diagnostics".to_string(), JsonValue::Array(vec![JsonValue::Object(dm)]));
                println!("{}", to_canonical_json(&JsonValue::Object(top)));
            } else {
                eprintln!("{code}: {message}");
            }
            return 2;
        }
    };
    let mut bundle = match crate::emit::build::emit_build_bundle_with_assets(
        &prog,
        pretty_cert.as_deref(),
        build_target,
        &assets,
    ) {
        Ok(b) => b,
        Err(err) => {
            if json_out {
                let mut dm = BTreeMap::new();
                dm.insert("code".to_string(), JsonValue::Str(err.code.clone()));
                dm.insert("message".to_string(), JsonValue::Str(err.message.clone()));
                let mut top = BTreeMap::new();
                top.insert("halted".to_string(), JsonValue::Bool(true));
                top.insert("diagnostics".to_string(), JsonValue::Array(vec![JsonValue::Object(dm)]));
                println!("{}", to_canonical_json(&JsonValue::Object(top)));
            } else {
                eprintln!("{}: {}", err.code, err.message);
            }
            return 2;
        }
    };
    let src_mig_dir = src_dir.join("migrations");
    if src_mig_dir.is_dir() {
        let mut custom_migs = Vec::new();
        if let Ok(entries) = fs::read_dir(&src_mig_dir) {
            for ent in entries.flatten() {
                let p = ent.path();
                if p.extension().and_then(|e| e.to_str()) == Some("sql") {
                    if let (Some(fname), Ok(content)) = (
                        p.file_name().and_then(|n| n.to_str()),
                        fs::read_to_string(&p),
                    ) {
                        custom_migs.push((format!("migrations/{fname}"), content));
                    }
                }
            }
        }
        if !custom_migs.is_empty() {
            bundle.files.remove("migrations/0001_initial.sql");
            for (k, v) in custom_migs {
                bundle.files.insert(k, v);
            }
        }
    }
    let out_base = Path::new(&dest_str);
    let mut written: Vec<String> = Vec::new();
    for (rel, content) in &bundle.files {
        let dest = out_base.join(rel);
        if let Some(parent) = dest.parent() {
            if let Err(e) = fs::create_dir_all(parent) {
                eprintln!("failed to create dir {}: {e}", parent.display());
                return 2;
            }
        }
        if let Err(e) = fs::write(&dest, content) {
            eprintln!("failed to write {}: {e}", dest.display());
            return 2;
        }
        written.push(rel.clone());
    }
    for (rel, bytes) in &bundle.binary_files {
        let dest = out_base.join(rel);
        if let Some(parent) = dest.parent() {
            if let Err(e) = fs::create_dir_all(parent) {
                eprintln!("failed to create dir {}: {e}", parent.display());
                return 2;
            }
        }
        if let Err(e) = fs::write(&dest, bytes) {
            eprintln!("failed to write {}: {e}", dest.display());
            return 2;
        }
        #[cfg(unix)]
        if rel.ends_with("/fabric") {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(&dest, fs::Permissions::from_mode(0o755));
        }
        written.push(rel.clone());
    }
    written.sort();
    if json_out {
        let mut m = BTreeMap::new();
        m.insert("halted".to_string(), JsonValue::Bool(false));
        m.insert("system".to_string(), JsonValue::Str(bundle.system));
        m.insert("target".to_string(), JsonValue::Str(build_target.as_str().to_string()));
        m.insert("out_dir".to_string(), JsonValue::Str(dest_str));
        m.insert(
            "files".to_string(),
            JsonValue::Array(written.into_iter().map(JsonValue::Str).collect()),
        );
        println!("{}", to_canonical_json(&JsonValue::Object(m)));
    } else {
        println!("BUILD_OK system={} files={} out={dest_str}", bundle.system, written.len());
    }
    0
}

const IMPORT_SKIP_DIRS: &[&str] = &[
    ".git",
    "node_modules",
    "dist",
    "build",
    "target",
    ".next",
    "coverage",
    "__tests__",
];

pub(crate) fn collect_files_recursive(dir: &Path, exts: &[&str], out: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    let mut children: Vec<PathBuf> = entries.flatten().map(|e| e.path()).collect();
    children.sort();
    for path in children {
        if path.is_dir() {
            if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
                if IMPORT_SKIP_DIRS.contains(&name) {
                    continue;
                }
            }
            collect_files_recursive(&path, exts, out);
        } else if path.is_file() {
            if let Some(ext) = path.extension().and_then(|e| e.to_str()) {
                if exts.contains(&ext.to_ascii_lowercase().as_str()) {
                    out.push(path);
                }
            }
        }
    }
}

pub(crate) fn read_files_concat(files: &[PathBuf]) -> Result<String, String> {
    let mut combined = String::new();
    for f in files {
        let text = fs::read_to_string(f)
            .map_err(|e| format!("failed to read {}: {e}", f.display()))?;
        combined.push_str(&text);
        combined.push('\n');
    }
    Ok(combined)
}

fn read_import_source(kind: &str, path_str: &str) -> Result<String, String> {
    let p = Path::new(path_str);
    if !p.exists() {
        return Err(format!("import path not found: {path_str}"));
    }
    if p.is_file() {
        return fs::read_to_string(p).map_err(|e| format!("failed to read {path_str}: {e}"));
    }
    let exts: &[&str] = match kind {
        "sql" => &["sql"],
        "prisma" => &["prisma"],
        "express" => &["ts", "js", "mjs", "cjs"],
        other => {
            return Err(format!(
                "unknown import kind '{other}' (expected sql, prisma, express, or project)"
            ));
        }
    };
    let mut files: Vec<PathBuf> = Vec::new();
    collect_files_recursive(p, exts, &mut files);
    files.sort();
    if files.is_empty() {
        return Err(format!("no matching {kind} files found in {path_str}"));
    }
    read_files_concat(&files)
}

pub(crate) fn run_import_project(path_str: &str, sys_name: Option<&str>) -> Result<crate::import::ImportResult, String> {
    let p = Path::new(path_str);
    if !p.exists() {
        return Err(format!("import path not found: {path_str}"));
    }
    let mut prisma_files = Vec::new();
    let mut sql_files = Vec::new();
    let mut exp_files = Vec::new();
    if p.is_dir() {
        collect_files_recursive(p, &["prisma"], &mut prisma_files);
        collect_files_recursive(p, &["sql"], &mut sql_files);
        collect_files_recursive(p, &["ts", "js", "mjs", "cjs"], &mut exp_files);
    }
    let prisma_src = if prisma_files.is_empty() {
        None
    } else {
        Some(read_files_concat(&prisma_files)?)
    };
    let sql_src = if sql_files.is_empty() {
        None
    } else {
        Some(read_files_concat(&sql_files)?)
    };
    let exp_src = if exp_files.is_empty() {
        None
    } else {
        Some(read_files_concat(&exp_files)?)
    };
    crate::import::import_project(
        sql_src.as_deref(),
        prisma_src.as_deref(),
        exp_src.as_deref(),
        sys_name,
    )
}

fn cmd_import(args: &[String]) -> i32 {
    let mut pos: Vec<String> = Vec::new();
    let mut sys_name: Option<String> = None;
    let mut out_path: Option<String> = None;
    let mut plan_out: Option<String> = None;
    let mut json_out = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => json_out = true,
            "--name" => {
                i += 1;
                if i < args.len() {
                    sys_name = Some(args[i].clone());
                }
            }
            "--out" => {
                i += 1;
                if i < args.len() {
                    out_path = Some(args[i].clone());
                }
            }
            "--plan-out" => {
                i += 1;
                if i < args.len() {
                    plan_out = Some(args[i].clone());
                }
            }
            s if !s.starts_with('-') => pos.push(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    if pos.len() < 2 {
        eprintln!("Usage: skylang import <sql|prisma|express|project> <file|dir> [--name <System>] [--out <file.lx>] [--plan-out <plan.json>] [--json]");
        return 2;
    }
    let kind = pos[0].to_ascii_lowercase();
    let src_path = &pos[1];
    let report = if kind == "project" {
        run_import_project(src_path, sys_name.as_deref())
    } else {
        let source = match read_import_source(&kind, src_path) {
            Ok(s) => s,
            Err(e) => {
                eprintln!("import error: {e}");
                return 2;
            }
        };
        match kind.as_str() {
            "sql" => crate::import::sql::import_sql(&source, sys_name.as_deref()),
            "prisma" => crate::import::prisma::import_prisma(&source, sys_name.as_deref()),
            "express" => crate::import::express::import_express(&source, sys_name.as_deref()),
            other => Err(format!(
                "unknown import kind '{other}' (expected sql, prisma, express, or project)"
            )),
        }
    };
    let rep = match report {
        Ok(r) => r,
        Err(e) => {
            eprintln!("import error: {e}");
            return 2;
        }
    };
    if let Some(ref dest) = out_path {
        let dp = Path::new(dest);
        if let Some(parent) = dp.parent() {
            if !parent.as_os_str().is_empty() {
                if let Err(e) = fs::create_dir_all(parent) {
                    eprintln!("failed to create directory {}: {e}", parent.display());
                    return 2;
                }
            }
        }
        if let Err(e) = fs::write(dp, &rep.source_lx) {
            eprintln!("failed to write {dest}: {e}");
            return 2;
        }
    }
    if let Some(ref pdest) = plan_out {
        let pp = Path::new(pdest);
        if let Some(parent) = pp.parent() {
            if !parent.as_os_str().is_empty() {
                if let Err(e) = fs::create_dir_all(parent) {
                    eprintln!("failed to create directory {}: {e}", parent.display());
                    return 2;
                }
            }
        }
        if let Err(e) = fs::write(pp, to_canonical_json(&rep.lift_plan_json())) {
            eprintln!("failed to write {pdest}: {e}");
            return 2;
        }
    }
    if json_out {
        println!("{}", to_canonical_json(&rep.to_json()));
    } else {
        println!("{}", rep.format_summary());
        if out_path.is_none() {
            print!("{}", rep.source_lx);
        }
    }
    0
}

const UI_CONFORMANCE_MJS: &str = include_str!("ui_conformance.mjs");

fn cmd_ui_conformance(args: &[String]) -> i32 {
    let mut build_dir: Option<PathBuf> = None;
    let mut bundle: Option<PathBuf> = None;
    let mut seed: i64 = 1;
    let mut sequences: i64 = 200;
    let mut windows: i64 = 2;
    let mut screen = String::new();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--bundle" => {
                i += 1;
                if i < args.len() {
                    bundle = Some(PathBuf::from(&args[i]));
                }
            }
            "--seed" => {
                i += 1;
                if i < args.len() {
                    seed = args[i].parse().unwrap_or(1);
                }
            }
            "--sequences" => {
                i += 1;
                if i < args.len() {
                    sequences = args[i].parse().unwrap_or(0);
                }
            }
            "--windows" => {
                i += 1;
                if i < args.len() {
                    windows = args[i].parse().unwrap_or(0);
                }
            }
            "--screen" => {
                i += 1;
                if i < args.len() {
                    screen = args[i].clone();
                }
            }
            s if !s.starts_with('-') => {
                if build_dir.is_none() {
                    build_dir = Some(PathBuf::from(s));
                } else if bundle.is_none() {
                    bundle = Some(PathBuf::from(s));
                }
            }
            _ => {}
        }
        i += 1;
    }
    let (Some(bdir), Some(bpath)) = (build_dir, bundle) else {
        eprintln!("Usage: skylang ui-conformance <build_dir> --bundle <bundle.js> [--seed N] [--sequences N] [--windows N] [--screen Name]");
        return 2;
    };
    if sequences < 1 || windows < 1 {
        eprintln!("--sequences and --windows must be positive.");
        return 2;
    }
    let Some(node) = find_executable("node") else {
        eprintln!("ui-conformance requires Node.js 20 or later.");
        return 2;
    };
    let clean_abs = |p: PathBuf| -> String {
        let s = p.canonicalize().unwrap_or(p).to_string_lossy().to_string();
        s.strip_prefix(r"\\?\").unwrap_or(&s).to_string()
    };
    let bdir_abs = clean_abs(bdir);
    let bpath_abs = clean_abs(bpath);
    let driver_path = std::env::temp_dir().join(format!(
        "skylang_ui_conformance_{}_{}.mjs",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
    ));
    if let Err(e) = fs::write(&driver_path, UI_CONFORMANCE_MJS) {
        eprintln!("failed to write temporary ui-conformance driver: {e}");
        return 2;
    }
    let status = std::process::Command::new(node)
        .arg(&driver_path)
        .arg(&bdir_abs)
        .arg(&bpath_abs)
        .arg(seed.to_string())
        .arg(sequences.to_string())
        .arg(windows.to_string())
        .arg(&screen)
        .status();
    let _ = fs::remove_file(&driver_path);
    match status {
        Ok(s) => s.code().unwrap_or(1),
        Err(e) => {
            eprintln!("failed to run node for ui-conformance: {e}");
            2
        }
    }
}

fn cmd_check_ui(args: &[String]) -> i32 {
    let mut ui_path: Option<PathBuf> = None;
    let mut build_dir: Option<PathBuf> = None;
    let mut allow_files: Vec<PathBuf> = Vec::new();
    let mut json_out = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => json_out = true,
            "--build-dir" => {
                i += 1;
                if i < args.len() {
                    build_dir = Some(PathBuf::from(&args[i]));
                }
            }
            "--allow" => {
                i += 1;
                if i < args.len() {
                    allow_files.push(PathBuf::from(&args[i]));
                }
            }
            s if !s.starts_with('-') => ui_path = Some(PathBuf::from(s)),
            _ => {}
        }
        i += 1;
    }
    let Some(target) = ui_path else {
        eprintln!("Usage: skylang check-ui <ui_path> [--build-dir <dir>] [--allow <file>...] [--json]");
        return 2;
    };
    match crate::ui_audit::native::check_ui(&target, build_dir.as_deref(), &allow_files) {
        Ok(rep) => {
            if json_out {
                println!("{}", to_canonical_json(&rep.to_json()));
            } else if rep.ok {
                println!("check-ui: ok ({} files checked)", rep.checked_files.len());
            } else {
                for v in &rep.violations {
                    println!("{}:{}:{}: {} ({})", v.file, v.line, v.code, v.message, v.hint);
                }
            }
            if rep.ok { 0 } else { 1 }
        }
        Err(e) => {
            if json_out {
                let mut m = BTreeMap::new();
                m.insert("ok".to_string(), JsonValue::Bool(false));
                m.insert("error".to_string(), JsonValue::Str(e));
                println!("{}", to_canonical_json(&JsonValue::Object(m)));
            } else {
                eprintln!("check-ui error: {e}");
            }
            2
        }
    }
}

fn cmd_fabric(args: &[String]) -> i32 {
    if args.first().map(String::as_str) != Some("new") {
        eprintln!("Usage: skylang fabric new <name> --lang <python|typescript|rust|go> [--fn <fn>] [--effect] [--dir <dir>] [--json]");
        return 2;
    }
    let mut name: Option<String> = None;
    let mut lang: Option<String> = None;
    let mut func = "run".to_string();
    let mut effect = false;
    let mut dir = PathBuf::from(".");
    let mut json_out = false;
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--effect" => effect = true,
            "--json" => json_out = true,
            "--lang" => {
                i += 1;
                if i < args.len() {
                    lang = Some(args[i].clone());
                }
            }
            "--fn" => {
                i += 1;
                if i < args.len() {
                    func = args[i].clone();
                }
            }
            "--dir" => {
                i += 1;
                if i < args.len() {
                    dir = PathBuf::from(&args[i]);
                }
            }
            s if !s.starts_with('-') => name = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let (Some(name), Some(lang)) = (name, lang) else {
        eprintln!("Usage: skylang fabric new <name> --lang <python|typescript|rust|go> [--fn <fn>] [--effect] [--dir <dir>] [--json]");
        return 2;
    };
    match crate::fabric_scaffold::native::scaffold_fabric(&dir, &name, &lang, &func, effect) {
        Ok(plan) => {
            if json_out {
                println!("{}", to_canonical_json(&plan.to_json()));
            } else {
                for f in plan.files.keys() {
                    println!("created {f}");
                }
                println!("\n{}", plan.lx_snippet);
                if let Some(ref ws) = plan.workflow_snippet {
                    println!("\n{ws}");
                }
            }
            0
        }
        Err(e) => {
            if json_out {
                let mut m = BTreeMap::new();
                m.insert("ok".to_string(), JsonValue::Bool(false));
                m.insert("error".to_string(), JsonValue::Str(e));
                println!("{}", to_canonical_json(&JsonValue::Object(m)));
            } else {
                eprintln!("fabric new error: {e}");
            }
            2
        }
    }
}

fn cmd_merge(args: &[String], write_ours: bool) -> i32 {
    let mut paths: Vec<String> = Vec::new();
    let mut json_out = false;
    for a in args {
        if a == "--json" {
            json_out = true;
        } else if !a.starts_with('-') {
            paths.push(a.clone());
        }
    }
    if paths.len() != 3 {
        let cmd = if write_ours { "git-merge-driver" } else { "merge" };
        eprintln!("Usage: skylang {cmd} <base.lx> <ours.lx> <theirs.lx>{}", if write_ours { "" } else { " [--json]" });
        return 2;
    }
    let (base, ours, theirs) = (
        match load_single_file(&paths[0]) {
            Ok(p) => p,
            Err(e) => { eprintln!("merge error: {}", e.message); return 2; }
        },
        match load_single_file(&paths[1]) {
            Ok(p) => p,
            Err(e) => { eprintln!("merge error: {}", e.message); return 2; }
        },
        match load_single_file(&paths[2]) {
            Ok(p) => p,
            Err(e) => { eprintln!("merge error: {}", e.message); return 2; }
        },
    );
    match crate::merge::native::merge_programs_z3(&base, &ours, &theirs, 5000) {
        Ok(rep) => {
            if write_ours && rep.is_ok() {
                if let Some(ref merged) = rep.merged_lx {
                    if let Err(e) = fs::write(&paths[1], merged) {
                        eprintln!("failed to write {}: {e}", paths[1]);
                        return 2;
                    }
                }
            }
            if json_out {
                println!("{}", to_canonical_json(&rep.to_json()));
            } else {
                println!("merge verdict: {} ({} entities)", rep.verdict, rep.entities.len());
                for e in &rep.entities {
                    println!("  {}: {} (ours={}, theirs={})", e.entity, e.verdict, e.relation_ours, e.relation_theirs);
                }
            }
            if rep.is_ok() { 0 } else { 1 }
        }
        Err(e) => {
            if json_out {
                let mut m = BTreeMap::new();
                m.insert("ok".to_string(), JsonValue::Bool(false));
                m.insert("error".to_string(), JsonValue::Str(e));
                println!("{}", to_canonical_json(&JsonValue::Object(m)));
            } else {
                eprintln!("merge error: {e}");
            }
            2
        }
    }
}

fn json_str_field<'a>(val: &'a JsonValue, key: &str) -> Option<&'a str> {
    val.as_object()?.get(key)?.as_str()
}

fn gen_uuid_v4_like(seed: &str) -> String {
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(1);
    let seq = COUNTER.fetch_add(1, Ordering::Relaxed);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let input = format!("{nanos}:{}:{seq}:{seed}", std::process::id());
    let hex = skylang_e3::sha256::sha256_hex(input.as_bytes());
    let b = hex.as_bytes();
    format!(
        "{}-4{}-8{}-{}",
        std::str::from_utf8(&b[0..8]).unwrap_or("00000000"),
        std::str::from_utf8(&b[9..12]).unwrap_or("000"),
        std::str::from_utf8(&b[13..16]).unwrap_or("000"),
        format!(
            "{}-{}",
            std::str::from_utf8(&b[16..20]).unwrap_or("0000"),
            std::str::from_utf8(&b[20..32]).unwrap_or("000000000000")
        )
    )
}

fn b64url_decode(input: &str) -> Option<Vec<u8>> {
    fn val(c: u8) -> Option<u8> {
        match c {
            b'A'..=b'Z' => Some(c - b'A'),
            b'a'..=b'z' => Some(c - b'a' + 26),
            b'0'..=b'9' => Some(c - b'0' + 52),
            b'-' => Some(62),
            b'_' => Some(63),
            _ => None,
        }
    }
    let trimmed = input.trim_end_matches('=');
    let bytes = trimmed.as_bytes();
    let mut out = Vec::with_capacity(bytes.len() * 3 / 4);
    let mut i = 0;
    while i < bytes.len() {
        let a = val(bytes[i])?;
        let b = if i + 1 < bytes.len() { val(bytes[i + 1])? } else { return None };
        out.push((a << 2) | (b >> 4));
        if i + 2 < bytes.len() {
            let c = val(bytes[i + 2])?;
            out.push(((b & 0x0f) << 4) | (c >> 2));
            if i + 3 < bytes.len() {
                let d = val(bytes[i + 3])?;
                out.push(((c & 0x03) << 6) | d);
            }
        }
        i += 4;
    }
    Some(out)
}

fn extract_jwt_org_id(token: &str) -> Option<String> {
    let payload_b64 = token.split('.').nth(1)?;
    let bytes = b64url_decode(payload_b64)?;
    let text = String::from_utf8(bytes).ok()?;
    let val = parse_json(&text).ok()?;
    json_str_field(&val, "orgId")
        .or_else(|| json_str_field(&val, "org_id"))
        .map(str::to_string)
}

fn decode_chunked_body(raw: &[u8]) -> Result<Vec<u8>, String> {
    let mut out = Vec::new();
    let mut pos = 0;
    while pos < raw.len() {
        let rel_end = raw[pos..]
            .windows(2)
            .position(|w| w == b"\r\n")
            .ok_or_else(|| "invalid chunked HTTP framing".to_string())?;
        let size_line = std::str::from_utf8(&raw[pos..pos + rel_end])
            .map_err(|_| "invalid chunk size encoding".to_string())?;
        let size_hex = size_line.split(';').next().unwrap_or("").trim();
        let size = usize::from_str_radix(size_hex, 16)
            .map_err(|_| format!("invalid chunk size: {size_hex}"))?;
        pos += rel_end + 2;
        if size == 0 {
            break;
        }
        if pos + size > raw.len() {
            return Err("truncated chunked HTTP body".to_string());
        }
        out.extend_from_slice(&raw[pos..pos + size]);
        pos += size;
        if raw.get(pos..pos + 2) == Some(b"\r\n") {
            pos += 2;
        }
    }
    Ok(out)
}

fn curl_escape_cfg(s: &str) -> String {
    s.replace('\\', "\\\\").replace('"', "\\\"")
}

struct TempFileGuard(PathBuf);
impl Drop for TempFileGuard {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

fn http_request_json(
    method: &str,
    url: &str,
    bearer: Option<&str>,
    body: Option<&str>,
) -> Result<(u16, String), String> {
    if let Some(rest) = url.strip_prefix("http://") {
        use std::io::{Read, Write};
        use std::net::{TcpStream, ToSocketAddrs};
        let (authority, path) = match rest.find('/') {
            Some(idx) => (&rest[..idx], &rest[idx..]),
            None => (rest, "/"),
        };
        let (host_header, connect_addr) = if authority.contains(':') {
            (authority.to_string(), authority.to_string())
        } else {
            (authority.to_string(), format!("{authority}:80"))
        };
        let addr = connect_addr
            .to_socket_addrs()
            .map_err(|e| format!("failed to resolve {connect_addr}: {e}"))?
            .next()
            .ok_or_else(|| format!("no address for {connect_addr}"))?;
        let mut stream = TcpStream::connect_timeout(&addr, std::time::Duration::from_secs(10))
            .map_err(|e| format!("HTTP connect failed: {e}"))?;
        let _ = stream.set_read_timeout(Some(std::time::Duration::from_secs(30)));
        let _ = stream.set_write_timeout(Some(std::time::Duration::from_secs(30)));
        let payload = body.unwrap_or("").as_bytes();
        let mut req = format!(
            "{method} {path} HTTP/1.1\r\nHost: {host_header}\r\nUser-Agent: skylang-cli/1.8.0\r\nConnection: close\r\n"
        );
        if let Some(tok) = bearer {
            req.push_str(&format!("Authorization: Bearer {tok}\r\n"));
        }
        if body.is_some() {
            req.push_str("Content-Type: application/json\r\n");
            req.push_str(&format!("Content-Length: {}\r\n", payload.len()));
        }
        req.push_str("\r\n");
        stream
            .write_all(req.as_bytes())
            .and_then(|_| {
                if !payload.is_empty() {
                    stream.write_all(payload)
                } else {
                    Ok(())
                }
            })
            .map_err(|e| format!("HTTP write failed: {e}"))?;
        let mut resp_bytes = Vec::new();
        stream
            .read_to_end(&mut resp_bytes)
            .map_err(|e| format!("HTTP read failed: {e}"))?;
        let hdr_end = resp_bytes
            .windows(4)
            .position(|w| w == b"\r\n\r\n")
            .ok_or_else(|| "invalid HTTP response (missing header separator)".to_string())?;
        let hdr_str = String::from_utf8_lossy(&resp_bytes[..hdr_end]);
        let status_line = hdr_str.lines().next().unwrap_or("");
        let status: u16 = status_line
            .split_whitespace()
            .nth(1)
            .and_then(|s| s.parse().ok())
            .ok_or_else(|| format!("invalid HTTP status line: {status_line}"))?;
        let is_chunked = hdr_str.lines().any(|l| {
            let low = l.to_ascii_lowercase();
            low.starts_with("transfer-encoding:") && low.contains("chunked")
        });
        let raw_body = &resp_bytes[hdr_end + 4..];
        let body_bytes = if is_chunked {
            decode_chunked_body(raw_body)?
        } else {
            raw_body.to_vec()
        };
        let body_str = String::from_utf8_lossy(&body_bytes).to_string();
        return Ok((status, body_str));
    }

    if url.starts_with("https://") {
        use std::io::Write;
        use std::process::{Command, Stdio};
        let curl = find_executable("curl")
            .ok_or_else(|| "curl is required for HTTPS requests".to_string())?;
        let mut cfg = format!(
            "silent\nshow-error\nrequest = \"{}\"\nurl = \"{}\"\nuser-agent = \"skylang-cli/1.8.0\"\nwrite-out = \"\\n%{{http_code}}\"\n",
            curl_escape_cfg(method),
            curl_escape_cfg(url)
        );
        if let Some(tok) = bearer {
            cfg.push_str(&format!(
                "header = \"Authorization: Bearer {}\"\n",
                curl_escape_cfg(tok)
            ));
        }
        let mut _tmp_guard: Option<TempFileGuard> = None;
        if let Some(b) = body {
            let tmp_path = std::env::temp_dir().join(format!(
                "skylang_http_{}_{}.json",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_nanos())
                    .unwrap_or(0)
            ));
            fs::write(&tmp_path, b)
                .map_err(|e| format!("failed to write request body: {e}"))?;
            cfg.push_str("header = \"Content-Type: application/json\"\n");
            cfg.push_str(&format!(
                "data-binary = \"@{}\"\n",
                curl_escape_cfg(&tmp_path.to_string_lossy())
            ));
            _tmp_guard = Some(TempFileGuard(tmp_path));
        }
        let mut child = Command::new(curl)
            .args(["-K", "-"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("failed to spawn curl: {e}"))?;
        if let Some(mut stdin) = child.stdin.take() {
            let _ = stdin.write_all(cfg.as_bytes());
        }
        let out = child
            .wait_with_output()
            .map_err(|e| format!("curl failed: {e}"))?;
        if !out.status.success() {
            return Err(format!(
                "HTTPS request failed: {}",
                String::from_utf8_lossy(&out.stderr).trim()
            ));
        }
        let combined = String::from_utf8_lossy(&out.stdout).to_string();
        let (resp_body, code_str) = combined
            .rsplit_once('\n')
            .ok_or_else(|| "missing HTTP status trailer from curl".to_string())?;
        let status: u16 = code_str
            .trim()
            .parse()
            .map_err(|_| format!("invalid HTTP status from curl: {code_str}"))?;
        return Ok((status, resp_body.to_string()));
    }

    Err(format!("unsupported URL scheme: {url}"))
}

fn emit_cli_err(json_out: bool, code: &str, message: &str) -> i32 {
    if json_out {
        let mut m = BTreeMap::new();
        m.insert("ok".to_string(), JsonValue::Bool(false));
        m.insert("error".to_string(), JsonValue::Str(code.to_string()));
        m.insert("message".to_string(), JsonValue::Str(message.to_string()));
        println!("{}", to_canonical_json(&JsonValue::Object(m)));
    } else {
        eprintln!("{code}: {message}");
    }
    2
}

fn cmd_publish(args: &[String]) -> i32 {
    let mut target: Option<String> = None;
    let mut pkg_name: Option<String> = None;
    let mut version: Option<String> = None;
    let mut org_id: Option<String> = std::env::var("SKYLANG_REGISTRY_ORG")
        .ok()
        .filter(|s| !s.trim().is_empty());
    let mut registry = std::env::var("SKYLANG_REGISTRY_URL")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| "https://registry.skylang.dev".to_string());
    let mut token: Option<String> = std::env::var("SKYLANG_REGISTRY_TOKEN")
        .ok()
        .filter(|s| !s.trim().is_empty());
    let mut dry_run = false;
    let mut json_out = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--dry-run" => dry_run = true,
            "--json" => json_out = true,
            "--name" => {
                i += 1;
                if i < args.len() {
                    pkg_name = Some(args[i].clone());
                }
            }
            "--version" => {
                i += 1;
                if i < args.len() {
                    version = Some(args[i].clone());
                }
            }
            "--org" => {
                i += 1;
                if i < args.len() {
                    org_id = Some(args[i].clone());
                }
            }
            "--registry" => {
                i += 1;
                if i < args.len() {
                    registry = args[i].clone();
                }
            }
            "--token" => {
                i += 1;
                if i < args.len() {
                    token = Some(args[i].clone());
                }
            }
            s if !s.starts_with('-') => target = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }

    let Some(path) = target else {
        eprintln!("Usage: skylang publish <file.lx|dir> --name <pkg> --version <ver> [--org <uuid>] [--registry <url>] [--token <jwt>] [--dry-run] [--json]");
        return 2;
    };
    let Some(name) = pkg_name.filter(|s| !s.trim().is_empty()) else {
        return emit_cli_err(json_out, "MISSING_NAME", "--name is required");
    };
    let Some(ver) = version.filter(|s| !s.trim().is_empty()) else {
        return emit_cli_err(json_out, "MISSING_VERSION", "--version is required");
    };

    let target_path = Path::new(&path);
    let src_file = match resolve_entry_file(target_path) {
        Ok((_, entry)) => entry,
        Err(e) => return emit_cli_err(json_out, "SOURCE_NOT_FOUND", &e),
    };
    let source_lx = match fs::read_to_string(&src_file) {
        Ok(s) => s,
        Err(e) => return emit_cli_err(json_out, "SOURCE_READ_ERROR", &e.to_string()),
    };

    let mut prog = match load_target(&path, target_path.is_dir()) {
        Ok(p) => p,
        Err(e) => return emit_cli_err(json_out, &e.code, &e.message),
    };
    if let Err(e) = desugar_ergonomics(&mut prog) {
        return emit_cli_err(json_out, &e.code, &e.message);
    }
    let rep = verify_program_constructive(&prog);
    if rep.halted || !rep.passed {
        let msg = rep
            .diagnostics
            .first()
            .map(|d| format!("{}: {}", d.code, d.message))
            .unwrap_or_else(|| "constructive E3 verification failed".to_string());
        return emit_cli_err(json_out, "VERIFY_HALTED", &msg);
    }
    let Some(cert) = rep.proof_certificate else {
        return emit_cli_err(json_out, "MISSING_CERT", "no proof certificate emitted");
    };
    let expected_ir = match try_contract_ir(&prog) {
        Ok(Some(ir)) => ir,
        Ok(None) => return emit_cli_err(json_out, "MISSING_SYSTEM", "source declares no system"),
        Err(e) => return emit_cli_err(json_out, &e.code, &e.message),
    };
    let local_check = verify_proof_certificate(&cert, true, Some(&expected_ir));
    if !local_check.ok {
        return emit_cli_err(json_out, "CERT_VERIFY_FAILED", &local_check.reason);
    }
    let cert_sha256 = json_str_field(&cert, "certificate_sha256")
        .unwrap_or("")
        .to_string();
    let cert_json = to_canonical_json(&cert);

    if dry_run {
        if json_out {
            let mut m = BTreeMap::new();
            m.insert("ok".to_string(), JsonValue::Bool(true));
            m.insert("dry_run".to_string(), JsonValue::Bool(true));
            m.insert("name".to_string(), JsonValue::Str(name));
            m.insert("version".to_string(), JsonValue::Str(ver));
            m.insert("obligations_count".to_string(), JsonValue::Int(local_check.checked_count as i128));
            m.insert("cert_sha256".to_string(), JsonValue::Str(cert_sha256));
            println!("{}", to_canonical_json(&JsonValue::Object(m)));
        } else {
            println!(
                "DRY_RUN_OK name={name} version={ver} obligations={} cert_sha256={cert_sha256}",
                local_check.checked_count
            );
        }
        return 0;
    }

    let Some(tok) = token else {
        return emit_cli_err(
            json_out,
            "MISSING_TOKEN",
            "provide --token <jwt> or set SKYLANG_REGISTRY_TOKEN",
        );
    };
    let org = match org_id.or_else(|| extract_jwt_org_id(&tok)) {
        Some(o) if !o.trim().is_empty() => o,
        _ => {
            return emit_cli_err(
                json_out,
                "MISSING_ORG",
                "provide --org <uuid>, set SKYLANG_REGISTRY_ORG, or include orgId in JWT",
            );
        }
    };

    let base = registry.trim_end_matches('/');
    let release_id = gen_uuid_v4_like(&format!("rel:{name}:{ver}"));
    let attest_id = gen_uuid_v4_like(&format!("att:{release_id}"));

    let create_body = to_canonical_json(&JsonValue::Object(BTreeMap::from([
        ("id".to_string(), JsonValue::Str(release_id.clone())),
        ("orgId".to_string(), JsonValue::Str(org.clone())),
        ("name".to_string(), JsonValue::Str(name.clone())),
        ("version".to_string(), JsonValue::Str(ver.clone())),
    ])));
    let (create_status, create_resp) = match http_request_json(
        "POST",
        &format!("{base}/api/createrelease"),
        Some(&tok),
        Some(&create_body),
    ) {
        Ok(r) => r,
        Err(e) => return emit_cli_err(json_out, "HTTP_ERROR", &e),
    };
    if create_status != 200 {
        return emit_cli_err(
            json_out,
            "CREATE_RELEASE_FAILED",
            &format!("HTTP {create_status}: {create_resp}"),
        );
    }

    let wf_body = to_canonical_json(&JsonValue::Object(BTreeMap::from([
        ("releaseId".to_string(), JsonValue::Str(release_id.clone())),
        ("attestId".to_string(), JsonValue::Str(attest_id.clone())),
        ("orgId".to_string(), JsonValue::Str(org.clone())),
        ("certJson".to_string(), JsonValue::Str(cert_json)),
        ("sourceLx".to_string(), JsonValue::Str(source_lx)),
    ])));
    let (wf_status, wf_resp_raw) = match http_request_json(
        "POST",
        &format!("{base}/api/workflows/verifyAndPublish"),
        Some(&tok),
        Some(&wf_body),
    ) {
        Ok(r) => r,
        Err(e) => return emit_cli_err(json_out, "HTTP_ERROR", &e),
    };
    let wf_parsed = match parse_json(&wf_resp_raw) {
        Ok(v) => v,
        Err(_) => {
            return emit_cli_err(
                json_out,
                "INVALID_SERVER_RESPONSE",
                &format!("HTTP {wf_status}: {wf_resp_raw}"),
            );
        }
    };
    let wf_ok = wf_parsed
        .as_object()
        .and_then(|m| m.get("ok"))
        .and_then(JsonValue::as_bool)
        .unwrap_or(false);
    let wf_state = json_str_field(&wf_parsed, "status").unwrap_or("unknown");
    if wf_status != 200 || !wf_ok || wf_state != "completed" {
        let code = json_str_field(&wf_parsed, "error").unwrap_or("PUBLISH_REJECTED");
        return emit_cli_err(
            json_out,
            code,
            &format!("workflow status={wf_state} HTTP={wf_status}"),
        );
    }
    let run_id = json_str_field(&wf_parsed, "runId")
        .unwrap_or("")
        .to_string();

    let mut server_cert_step = JsonValue::Null;
    if !run_id.is_empty() {
        if let Ok((st, raw)) =
            http_request_json("GET", &format!("{base}/api/workflows/{run_id}"), None, None)
        {
            if st == 200 {
                if let Ok(run_doc) = parse_json(&raw) {
                    if let Some(cs) = run_doc
                        .as_object()
                        .and_then(|m| m.get("run"))
                        .and_then(JsonValue::as_object)
                        .and_then(|m| m.get("step_results"))
                        .and_then(JsonValue::as_object)
                        .and_then(|m| m.get("cert_step"))
                    {
                        server_cert_step = cs.clone();
                    }
                }
            }
        }
    }

    if json_out {
        let mut m = BTreeMap::new();
        m.insert("ok".to_string(), JsonValue::Bool(true));
        m.insert("status".to_string(), JsonValue::Str(wf_state.to_string()));
        m.insert("name".to_string(), JsonValue::Str(name));
        m.insert("version".to_string(), JsonValue::Str(ver));
        m.insert("release_id".to_string(), JsonValue::Str(release_id));
        m.insert("attest_id".to_string(), JsonValue::Str(attest_id));
        m.insert("run_id".to_string(), JsonValue::Str(run_id));
        m.insert("obligations_count".to_string(), JsonValue::Int(local_check.checked_count as i128));
        m.insert("cert_sha256".to_string(), JsonValue::Str(cert_sha256));
        m.insert("cert_step".to_string(), server_cert_step);
        println!("{}", to_canonical_json(&JsonValue::Object(m)));
    } else {
        println!(
            "PUBLISH_OK name={name} version={ver} release_id={release_id} run_id={run_id} obligations={} cert_sha256={cert_sha256}",
            local_check.checked_count
        );
    }
    0
}

fn cmd_registry(args: &[String]) -> i32 {
    if args.is_empty() {
        eprintln!("Usage: skylang registry <health|list|snippet <uuid>> [--limit <n>] [--registry <url>] [--json]");
        return 2;
    }
    let sub = args[0].as_str();
    let mut registry = std::env::var("SKYLANG_REGISTRY_URL")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| "https://registry.skylang.dev".to_string());
    let mut json_out = false;
    let mut limit: Option<String> = None;
    let mut snippet_id: Option<String> = None;
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => json_out = true,
            "--registry" => {
                i += 1;
                if i < args.len() {
                    registry = args[i].clone();
                }
            }
            "--limit" => {
                i += 1;
                if i < args.len() {
                    limit = Some(args[i].clone());
                }
            }
            s if !s.starts_with('-') && snippet_id.is_none() => snippet_id = Some(s.to_string()),
            _ => {}
        }
        i += 1;
    }
    let base = registry.trim_end_matches('/');
    match sub {
        "health" => match http_request_json("GET", &format!("{base}/api/health"), None, None) {
            Ok((200, raw)) => {
                println!("{raw}");
                0
            }
            Ok((st, raw)) => emit_cli_err(json_out, "HTTP_ERROR", &format!("HTTP {st}: {raw}")),
            Err(e) => emit_cli_err(json_out, "HTTP_ERROR", &e),
        },
        "list" => {
            let url = match limit {
                Some(n) => format!("{base}/api/listpublishedreleases?limit={n}"),
                None => format!("{base}/api/listpublishedreleases"),
            };
            match http_request_json("GET", &url, None, None) {
                Ok((200, raw)) => {
                    if json_out {
                        println!("{raw}");
                    } else if let Ok(v) = parse_json(&raw) {
                        let items = v
                            .as_object()
                            .and_then(|m| m.get("items"))
                            .and_then(JsonValue::as_array);
                        if let Some(arr) = items {
                            for it in arr {
                                let name = json_str_field(it, "name").unwrap_or("?");
                                let ver = json_str_field(it, "version").unwrap_or("?");
                                let status = json_str_field(it, "status").unwrap_or("?");
                                let id = json_str_field(it, "id").unwrap_or("?");
                                println!("{name}@{ver} [{status}] ({id})");
                            }
                        }
                    } else {
                        println!("{raw}");
                    }
                    0
                }
                Ok((st, raw)) => emit_cli_err(json_out, "HTTP_ERROR", &format!("HTTP {st}: {raw}")),
                Err(e) => emit_cli_err(json_out, "HTTP_ERROR", &e),
            }
        }
        "snippet" => {
            let Some(sid) = snippet_id else {
                return emit_cli_err(json_out, "MISSING_ID", "usage: skylang registry snippet <uuid>");
            };
            match http_request_json(
                "GET",
                &format!("{base}/api/getsnippet?id={sid}"),
                None,
                None,
            ) {
                Ok((200, raw)) => {
                    if json_out {
                        println!("{raw}");
                    } else if let Ok(v) = parse_json(&raw) {
                        if let Some(code) = json_str_field(&v, "source_code") {
                            print!("{code}");
                            if !code.ends_with('\n') {
                                println!();
                            }
                        } else {
                            println!("{raw}");
                        }
                    } else {
                        println!("{raw}");
                    }
                    0
                }
                Ok((st, raw)) => emit_cli_err(json_out, "HTTP_ERROR", &format!("HTTP {st}: {raw}")),
                Err(e) => emit_cli_err(json_out, "HTTP_ERROR", &e),
            }
        }
        other => emit_cli_err(json_out, "UNKNOWN_SUBCOMMAND", other),
    }
}

fn cmd_studio(args: &[String]) -> i32 {
    let mut target: Option<PathBuf> = None;
    let mut host = "127.0.0.1".to_string();
    let mut port: u16 = 4173;
    let mut dist: Option<PathBuf> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--host" => {
                i += 1;
                if i < args.len() {
                    host = args[i].clone();
                }
            }
            "--port" => {
                i += 1;
                if i < args.len() {
                    port = args[i].parse().unwrap_or(4173);
                }
            }
            "--dist" => {
                i += 1;
                if i < args.len() {
                    dist = Some(PathBuf::from(&args[i]));
                }
            }
            s if !s.starts_with('-') => target = Some(PathBuf::from(s)),
            _ => {}
        }
        i += 1;
    }
    let Some(t) = target else {
        eprintln!("Usage: skylang studio <project_dir|file.lx> [--host 127.0.0.1] [--port 4173] [--dist <dir>]");
        return 2;
    };
    crate::studio::serve_studio(&t, &host, port, dist.as_deref())
}

/// Dispatch the unified native SkyLang CLI.
pub fn run_cli(args: &[String]) -> i32 {
    if args.is_empty() {
        print_help();
        return 2;
    }
    match args[0].as_str() {
        "-V" | "--version" => {
            println!("skylang {}", env!("CARGO_PKG_VERSION"));
            0
        }
        "-h" | "--help" => {
            print_help();
            0
        }
        "verify-cert" => cmd_verify_cert(&args[1..]),
        "check" => cmd_check(&args[1..]),
        "parse" => cmd_parse(&args[1..]),
        "emit-sql" => cmd_emit_sql(&args[1..]),
        "emit-openapi" => cmd_emit_openapi(&args[1..]),
        "emit-screens" => cmd_emit_screens(&args[1..]),
        "emit-ts" => cmd_emit_ts(&args[1..]),
        "build" => cmd_build(&args[1..]),
        "lock" => cmd_lock(&args[1..]),
        "diff-schema" => cmd_diff_schema(&args[1..]),
        "migrate" => cmd_migrate(&args[1..]),
        "worlds" => cmd_worlds(&args[1..]),
        "collapse" => cmd_collapse(&args[1..]),
        "check-ui" => cmd_check_ui(&args[1..]),
        "ui-conformance" => cmd_ui_conformance(&args[1..]),
        "fabric" => cmd_fabric(&args[1..]),
        "merge" => cmd_merge(&args[1..], false),
        "git-merge-driver" => cmd_merge(&args[1..], true),
        "studio" => cmd_studio(&args[1..]),
        "publish" => cmd_publish(&args[1..]),
        "registry" => cmd_registry(&args[1..]),
        "init" => cmd_init(&args[1..]),
        "import" => cmd_import(&args[1..]),
        "doctor" => cmd_doctor(&args[1..]),
        "lsp" => run_stdio_lsp(),
        "mcp" => cmd_mcp(&args[1..]),
        "bench" => cmd_bench(&args[1..]),
        other => {
            eprintln!("unknown subcommand: {other}");
            2
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_temp_dir(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "skylang_cli_test_{tag}_{}_{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_nanos())
                .unwrap_or(0)
        ));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn write_test_bin(path: &Path, bytes: &[u8]) {
        fs::write(path, bytes).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o755));
        }
    }

    #[test]
    fn find_compiled_cargo_binary_skips_cargo_lock_and_uses_manifest_name() {
        let root = make_temp_dir("manifest");
        let rel = root.join("release");
        fs::create_dir_all(&rel).unwrap();
        let cargo_toml = root.join("Cargo.toml");
        fs::write(
            &cargo_toml,
            "[package]\nname = \"skylang_fabric_certverifier\"\nversion = \"0.1.0\"\n",
        )
        .unwrap();
        fs::write(rel.join(".cargo-lock"), b"").unwrap();
        let bin_name = if cfg!(windows) {
            "skylang_fabric_certverifier.exe"
        } else {
            "skylang_fabric_certverifier"
        };
        let expected = rel.join(bin_name);
        write_test_bin(&expected, b"bin-payload");
        let found = find_compiled_cargo_binary(&rel, &cargo_toml);
        let _ = fs::remove_dir_all(&root);
        assert_eq!(found, Some(expected));
    }

    #[test]
    fn find_compiled_cargo_binary_fallback_skips_dotfiles_and_empty_files() {
        let root = make_temp_dir("fallback");
        let rel = root.join("release");
        fs::create_dir_all(&rel).unwrap();
        let cargo_toml = root.join("Cargo.toml");
        fs::write(&cargo_toml, "").unwrap();
        fs::write(rel.join(".cargo-lock"), b"").unwrap();
        fs::write(rel.join(".hidden"), b"hidden").unwrap();
        let empty_name = if cfg!(windows) { "a_empty.exe" } else { "a_empty" };
        let valid_name = if cfg!(windows) { "z_valid.exe" } else { "z_valid" };
        write_test_bin(&rel.join(empty_name), b"");
        let expected = rel.join(valid_name);
        write_test_bin(&expected, b"valid-bin");
        let found = find_compiled_cargo_binary(&rel, &cargo_toml);
        let _ = fs::remove_dir_all(&root);
        assert_eq!(found, Some(expected));
    }

    #[test]
    fn extract_jwt_org_id_supports_camel_and_snake() {
        // {"orgId":"org-camel"} -> eyJvcmdJZCI6Im9yZy1jYW1lbCJ9
        let camel_tok = "a.eyJvcmdJZCI6Im9yZy1jYW1lbCJ9.c";
        assert_eq!(extract_jwt_org_id(camel_tok).as_deref(), Some("org-camel"));
        // {"org_id":"org-snake"} -> eyJvcmdfaWQiOiJvcmctc25ha2UifQ
        let snake_tok = "a.eyJvcmdfaWQiOiJvcmctc25ha2UifQ.c";
        assert_eq!(extract_jwt_org_id(snake_tok).as_deref(), Some("org-snake"));
        assert_eq!(extract_jwt_org_id("invalid"), None);
    }

    #[test]
    fn decode_chunked_body_decodes_multiple_chunks() {
        let raw = b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n";
        assert_eq!(decode_chunked_body(raw).unwrap(), b"hello world");
    }

    #[test]
    fn cmd_publish_dry_run_and_loopback_handshake() {
        use std::io::{Read, Write};
        use std::net::TcpListener;

        let dir = make_temp_dir("publish");
        let lx_path = dir.join("mini.lx");
        fs::write(
            &lx_path,
            r#"system MiniPub {
  entity Counter {
    id: UUID
    n: Quantity
    invariant nonneg: n >= 0
  }
  store Db: Relational<Counter>
  contract Bump(id: UUID) {
    guarantee: Atomic
    onExecute {
      c = Db.get(Counter, id) else reject("MISSING")
      ensure c.n <= 100 else reject("CAP")
      c.n = c.n + 1
      Db.save(c)
    }
  }
}
"#,
        )
        .unwrap();

        let rc_dry = cmd_publish(&[
            lx_path.to_string_lossy().to_string(),
            "--name".to_string(),
            "mini-pub".to_string(),
            "--version".to_string(),
            "1.0.0".to_string(),
            "--dry-run".to_string(),
            "--json".to_string(),
        ]);
        assert_eq!(rc_dry, 0);

        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let handle = std::thread::spawn(move || {
            let mut seen_paths = Vec::new();
            for _ in 0..3 {
                let (mut sock, _) = listener.accept().unwrap();
                let mut raw = Vec::new();
                let mut tmp = [0u8; 4096];
                let mut header_end = None;
                let mut content_len = 0usize;
                loop {
                    let n = sock.read(&mut tmp).unwrap();
                    if n == 0 {
                        break;
                    }
                    raw.extend_from_slice(&tmp[..n]);
                    if header_end.is_none() {
                        if let Some(pos) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                            let end = pos + 4;
                            let hdr = String::from_utf8_lossy(&raw[..end]);
                            for line in hdr.lines() {
                                if let Some((k, v)) = line.split_once(':') {
                                    if k.trim().eq_ignore_ascii_case("content-length") {
                                        content_len = v.trim().parse::<usize>().unwrap_or(0);
                                    }
                                }
                            }
                            header_end = Some(end);
                        }
                    }
                    if let Some(end) = header_end {
                        if raw.len() >= end + content_len {
                            break;
                        }
                    }
                }
                let req = String::from_utf8_lossy(&raw).to_string();
                let first_line = req.lines().next().unwrap_or("");
                let path = first_line.split_whitespace().nth(1).unwrap_or("").to_string();
                let body = match path.as_str() {
                    "/api/createrelease" => r#"{"ok":true,"contract":"CreateRelease"}"#,
                    "/api/workflows/verifyAndPublish" => {
                        r#"{"ok":true,"runId":"run-1","status":"completed","completedSteps":["verify_step","cert_step","attest_step","publish_step"]}"#
                    }
                    "/api/workflows/run-1" => {
                        r#"{"ok":true,"run":{"status":"completed","step_results":{"cert_step":{"checkedCount":2,"certSha256":"sha256:abc"}}}}"#
                    }
                    _ => r#"{"ok":false,"error":"UNEXPECTED"}"#,
                };
                seen_paths.push(path);
                let resp = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
                sock.write_all(resp.as_bytes()).unwrap();
                let _ = sock.flush();
                let _ = sock.shutdown(std::net::Shutdown::Write);
            }
            seen_paths
        });

        let tok = "a.eyJvcmdJZCI6IjExMTExMTExLTExMTEtMTExMS0xMTExLTExMTExMTExMTExMSJ9.c";
        let rc_live = cmd_publish(&[
            lx_path.to_string_lossy().to_string(),
            "--name".to_string(),
            "mini-pub".to_string(),
            "--version".to_string(),
            "1.0.0".to_string(),
            "--registry".to_string(),
            format!("http://{addr}"),
            "--token".to_string(),
            tok.to_string(),
            "--json".to_string(),
        ]);
        let seen = handle.join().unwrap();
        let _ = fs::remove_dir_all(&dir);
        assert_eq!(rc_live, 0);
        assert_eq!(
            seen,
            vec![
                "/api/createrelease".to_string(),
                "/api/workflows/verifyAndPublish".to_string(),
                "/api/workflows/run-1".to_string(),
            ]
        );
    }
}
