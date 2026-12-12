//! Standalone zero-dependency CLI for verifying SkyLang E3 proof_cert.json files.

use std::env;
use std::fs;
use std::process;

use skylang_e3::certificate::verify_proof_certificate;
use skylang_e3::json::{parse_json, to_canonical_json};

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let mut cert_path: Option<String> = None;
    let mut strict_no_oracle = false;
    let mut json_out = false;
    let mut ir_path: Option<String> = None;

    let mut it = args.iter();
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--strict-no-oracle" => strict_no_oracle = true,
            "--ir" => match it.next() {
                Some(p) => ir_path = Some(p.clone()),
                None => {
                    eprintln!("--ir needs a contract IR JSON file");
                    process::exit(2);
                }
            },
            "--json" => json_out = true,
            "-h" | "--help" => {
                println!(
                    "Usage: skylang-verify <proof_cert.json> [--ir <contract_ir.json>] [--strict-no-oracle] [--json]"
                );
                process::exit(0);
            }
            s if s.starts_with('-') => {
                eprintln!("unknown flag: {s}");
                process::exit(2);
            }
            path => {
                if cert_path.is_some() {
                    eprintln!("unexpected extra argument: {path}");
                    process::exit(2);
                }
                cert_path = Some(path.to_string());
            }
        }
    }

    let path = match cert_path {
        Some(p) => p,
        None => {
            eprintln!("Usage: skylang-verify <proof_cert.json> [--ir <contract_ir.json>] [--strict-no-oracle] [--json]");
            process::exit(2);
        }
    };

    let raw = match fs::read_to_string(&path) {
        Ok(s) => s,
        Err(e) => {
            if json_out {
                println!(
                    "{{\"ok\":false,\"reason\":{},\"checked_count\":0,\"oracle_count\":0}}",
                    to_canonical_json(&skylang_e3::json::JsonValue::Str(format!(
                        "failed to read {path}: {e}"
                    )))
                );
            } else {
                eprintln!("VERIFY_FAIL failed to read {path}: {e}");
            }
            process::exit(1);
        }
    };

    let parsed = match parse_json(&raw) {
        Ok(v) => v,
        Err(e) => {
            if json_out {
                println!(
                    "{{\"ok\":false,\"reason\":{},\"checked_count\":0,\"oracle_count\":0}}",
                    to_canonical_json(&skylang_e3::json::JsonValue::Str(format!(
                        "invalid JSON: {e}"
                    )))
                );
            } else {
                eprintln!("VERIFY_FAIL invalid JSON: {e}");
            }
            process::exit(1);
        }
    };

    // The contract IR of the source the certificate claims to prove (`skylang-native parse
    // <file.lx> --json --ir` prints it bare; an object with a `contract_ir` field also works).
    let expected_ir = ir_path.map(|p| {
        let v = fs::read_to_string(&p).map_err(|e| e.to_string()).and_then(|raw| parse_json(&raw));
        match v {
            Ok(v) => v.get("contract_ir").cloned().unwrap_or(v),
            Err(e) => {
                eprintln!("VERIFY_FAIL cannot read contract IR {p}: {e}");
                process::exit(1);
            }
        }
    });
    let res = verify_proof_certificate(&parsed, strict_no_oracle, expected_ir.as_ref());
    if json_out {
        println!("{}", to_canonical_json(&res.to_json()));
    } else if res.ok {
        println!(
            "VERIFY_OK checked={} oracle={}",
            res.checked_count, res.oracle_count
        );
    } else {
        eprintln!("VERIFY_FAIL {}", res.reason);
    }
    process::exit(if res.ok { 0 } else { 1 });
}
