//! Unified native Rust CLI (`skylang-native`) for verify-cert, check, parse, lsp, and bench.

use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::Path;
use std::process;
use std::time::Instant;

use skylang_core::ast::Program;
use skylang_core::constructive::verify_program_constructive;
use skylang_core::lsp::run_stdio_lsp;
use skylang_core::parser::parse_source;
use skylang_core::project::{load_project_from_disk, ProjectError};
use skylang_core::summary::frontend_summary;
use skylang_e3::certificate::verify_proof_certificate;
use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

fn cmd_verify_cert(args: &[String]) -> i32 {
    let mut cert_path: Option<String> = None;
    let mut strict = false;
    let mut json_out = false;
    for a in args {
        match a.as_str() {
            "--strict-no-oracle" => strict = true,
            "--json" => json_out = true,
            _ => cert_path = Some(a.clone()),
        }
    }
    let Some(path) = cert_path else {
        eprintln!("Usage: skylang-native verify-cert <cert.json> [--strict-no-oracle] [--json]");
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
    let res = verify_proof_certificate(&parsed, strict, None);
    if json_out {
        println!("{}", to_canonical_json(&res.to_json()));
    } else if res.ok {
        println!("VERIFY_OK checked={} oracle={}", res.checked_count, res.oracle_count);
    } else {
        eprintln!("VERIFY_FAIL {}", res.reason);
    }
    if res.ok { 0 } else { 1 }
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

fn cmd_check(args: &[String]) -> i32 {
    let mut file_path: Option<String> = None;
    let mut emit_cert: Option<String> = None;
    let mut json_out = false;
    let mut no_imports = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--json" => json_out = true,
            "--no-imports" => no_imports = true,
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
        eprintln!("Usage: skylang-native check <file.lx|dir> [--no-imports] [--json] [--emit-cert <path>]");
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
            let rep = verify_program_constructive(&prog);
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

/// `parse <file.lx|dir> [--project] --json [--ir]`: structural summary or contract IR.
/// Single-file mode is preserved when `--project` is omitted and the path is a file so
/// single-file parity harnesses (`tooling/frontend_parity.py`) keep inspecting raw `imports`.
fn cmd_parse(args: &[String]) -> i32 {
    let Some(path) = args.iter().find(|a| !a.starts_with('-')) else {
        eprintln!("Usage: skylang-native parse <file.lx|dir> [--project] --json [--ir | --detail | --full] [--desugar]");
        return 2;
    };
    let resolve_project = args.iter().any(|a| a == "--project") || Path::new(path).is_dir();
    let loaded = if resolve_project {
        load_project_from_disk(Path::new(path)).map(|p| p.program)
    } else {
        load_single_file(path)
    };
    match loaded {
        Ok(mut prog) => {
            if args.iter().any(|a| a == "--ir") {
                // Canonical contract IR (E3 v2 source binding); `null` without a system.
                match skylang_core::contract_ir::try_contract_ir(&prog) {
                    Ok(ir) => {
                        println!("{}", to_canonical_json(&ir.unwrap_or(JsonValue::Null)));
                    }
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
                    if let Err(e) = skylang_core::ergonomics::desugar_ergonomics(&mut prog) {
                        let perr = ProjectError::new(e.code, e.message, Some(path.clone()), e.span);
                        let mut top = BTreeMap::new();
                        top.insert("error".to_string(), error_diag_json(&perr));
                        println!("{}", to_canonical_json(&JsonValue::Object(top)));
                        return 2;
                    }
                }
                let json = if args.iter().any(|a| a == "--full") {
                    skylang_core::summary::r1_full_summary(&prog)
                } else {
                    skylang_core::summary::r1_detail_summary(&prog)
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
        eprintln!("Usage: skylang-native bench <file.lx> [--iterations N] [--json]");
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
        println!("skylang-native E3 parse+verify ({iters} runs): median={median:.4}ms min={min_v:.4}ms max={max_v:.4}ms");
    }
    0
}

fn cmd_emit_sql(args: &[String]) -> i32 {
    let Some(path) = args.iter().find(|a| !a.starts_with('-')) else {
        eprintln!("Usage: skylang-native emit-sql <file.lx|dir> [--project] [--transitions]");
        return 2;
    };
    let resolve_project = args.iter().any(|a| a == "--project") || Path::new(path).is_dir();
    let loaded = if resolve_project {
        load_project_from_disk(Path::new(path)).map(|p| p.program)
    } else {
        load_single_file(path)
    };
    let mut prog = match loaded {
        Ok(p) => p,
        Err(perr) => {
            eprintln!("{}:{}: {}", perr.code, path, perr.message);
            return 2;
        }
    };
    if let Err(e) = skylang_core::ergonomics::desugar_ergonomics(&mut prog) {
        eprintln!("{}:{}: {}", e.code, path, e.message);
        return 2;
    }
    if args.iter().any(|a| a == "--transitions") {
        match skylang_core::emit::sql::emit_transition_sql(&prog) {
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
            match skylang_core::emit::sql::emit_sql(sys) {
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
        eprintln!("Usage: skylang-native emit-openapi <file.lx|dir> [--project]");
        return 2;
    };
    let resolve_project = args.iter().any(|a| a == "--project") || Path::new(path).is_dir();
    let loaded = if resolve_project {
        load_project_from_disk(Path::new(path)).map(|p| p.program)
    } else {
        load_single_file(path)
    };
    let mut prog = match loaded {
        Ok(p) => p,
        Err(perr) => {
            eprintln!("{}:{}: {}", perr.code, path, perr.message);
            return 2;
        }
    };
    if let Err(e) = skylang_core::ergonomics::desugar_ergonomics(&mut prog) {
        eprintln!("{}:{}: {}", e.code, path, e.message);
        return 2;
    }
    match skylang_core::emit::openapi::emit_openapi_program(&prog.systems) {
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

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.is_empty() {
        eprintln!("Usage: skylang-native <verify-cert|check|parse|emit-sql|emit-openapi|lsp|bench> ...");
        process::exit(2);
    }
    let code = match args[0].as_str() {
        "verify-cert" => cmd_verify_cert(&args[1..]),
        "check" => cmd_check(&args[1..]),
        "parse" => cmd_parse(&args[1..]),
        "emit-sql" => cmd_emit_sql(&args[1..]),
        "emit-openapi" => cmd_emit_openapi(&args[1..]),
        "lsp" => run_stdio_lsp(),
        "bench" => cmd_bench(&args[1..]),
        other => {
            eprintln!("unknown subcommand: {other}");
            2
        }
    };
    process::exit(code);
}
