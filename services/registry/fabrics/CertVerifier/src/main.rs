use std::collections::BTreeMap;
use std::io::{self, Read};

use skylang_core::contract_ir::try_contract_ir;
use skylang_core::ergonomics::desugar_ergonomics;
use skylang_core::parser::parse_source;
use skylang_e3::certificate::verify_proof_certificate;
use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

fn err_json(code: &str) -> String {
    let mut m = BTreeMap::new();
    m.insert("ok".to_string(), JsonValue::Bool(false));
    m.insert("error".to_string(), JsonValue::Str(code.to_string()));
    to_canonical_json(&JsonValue::Object(m))
}

fn ok_json(cert_sha256: &str, checked_count: usize) -> String {
    let mut val = BTreeMap::new();
    val.insert("certSha256".to_string(), JsonValue::Str(cert_sha256.to_string()));
    val.insert("checkedCount".to_string(), JsonValue::Int(checked_count as i128));
    let mut m = BTreeMap::new();
    m.insert("ok".to_string(), JsonValue::Bool(true));
    m.insert("value".to_string(), JsonValue::Object(val));
    to_canonical_json(&JsonValue::Object(m))
}

fn classify_cert_error(reason: &str) -> &'static str {
    let low = reason.to_ascii_lowercase();
    if low.contains("oracle") {
        "ORACLE_TIER_REJECTED"
    } else if low.contains("sha256") || low.contains("hash") || low.contains("digest") {
        "CERT_HASH_MISMATCH"
    } else if low.contains("contract_ir")
        || low.contains("source")
        || low.contains("mismatch")
        || low.contains("omits")
    {
        "SOURCE_IR_MISMATCH"
    } else {
        "CERT_VERIFICATION_FAILED"
    }
}

fn verify_e3_cert(cert_arg: &JsonValue, source_arg: &JsonValue) -> Result<(String, usize), &'static str> {
    let cert_val = match cert_arg {
        JsonValue::Str(raw) => {
            if raw.trim().is_empty() {
                return Err("INVALID_CERT_JSON");
            }
            parse_json(raw).map_err(|_| "INVALID_CERT_JSON")?
        }
        JsonValue::Object(_) => cert_arg.clone(),
        _ => return Err("INVALID_CERT_JSON"),
    };

    let source_lx = match source_arg {
        JsonValue::Str(s) if !s.trim().is_empty() => s.as_str(),
        _ => return Err("SOURCE_REQUIRED"),
    };

    let mut prog = parse_source(source_lx).map_err(|_| "INVALID_SOURCE_LX")?;
    desugar_ergonomics(&mut prog).map_err(|_| "INVALID_SOURCE_LX")?;
    let expected_ir = try_contract_ir(&prog)
        .map_err(|_| "INVALID_SOURCE_LX")?
        .ok_or("INVALID_SOURCE_LX")?;

    let res = verify_proof_certificate(&cert_val, true, Some(&expected_ir));
    if !res.ok {
        return Err(classify_cert_error(&res.reason));
    }
    if res.checked_count == 0 {
        return Err("ZERO_OBLIGATIONS");
    }

    let cert_sha = cert_val
        .as_object()
        .and_then(|m| m.get("certificate_sha256"))
        .and_then(JsonValue::as_str)
        .unwrap_or("")
        .to_string();
    Ok((cert_sha, res.checked_count))
}

fn handle_request(fn_name: Option<&str>, request_json: &str) -> String {
    let parsed = match parse_json(request_json) {
        Ok(v) => v,
        Err(_) => return err_json("INVALID_REQUEST"),
    };
    let Some(obj) = parsed.as_object() else {
        return err_json("INVALID_REQUEST");
    };
    let Some(args) = obj.get("args").and_then(JsonValue::as_array) else {
        return err_json("INVALID_REQUEST");
    };

    match (fn_name, args) {
        (Some("verify_e3_cert"), [cert_arg, source_arg]) => {
            match verify_e3_cert(cert_arg, source_arg) {
                Ok((sha, count)) => ok_json(&sha, count),
                Err(code) => err_json(code),
            }
        }
        _ => err_json("INVALID_REQUEST"),
    }
}

fn main() -> io::Result<()> {
    let mut request = String::new();
    io::stdin().read_to_string(&mut request)?;
    let fn_arg = std::env::args().nth(1);
    println!("{}", handle_request(fn_arg.as_deref(), &request));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use skylang_core::constructive::verify_program_constructive;

    const VALID_SRC: &str = r#"system SampleVault {
  entity Vault {
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Vault>
  contract Deposit(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 1 && amount <= 1000 else reject("BAD_AMT")
      v = Db.get(Vault, id) else reject("NO_VAULT")
      ensure v.balance <= 100000 else reject("CAP")
      v.balance = v.balance + amount
      Db.save(v)
    }
  }
}"#;

    const OTHER_SRC: &str = r#"system OtherVault {
  entity Vault {
    id: UUID
    balance: Quantity
    invariant nonneg: balance >= 0
  }
  store Db: Relational<Vault>
  contract Credit(id: UUID, amount: Quantity) {
    guarantee: Atomic
    onExecute {
      ensure amount >= 1 && amount <= 500 else reject("BAD_AMT")
      v = Db.get(Vault, id) else reject("NO_VAULT")
      ensure v.balance <= 50000 else reject("CAP")
      v.balance = v.balance + amount
      Db.save(v)
    }
  }
}"#;

    fn make_cert(src: &str) -> JsonValue {
        let mut prog = parse_source(src).expect("parse");
        desugar_ergonomics(&mut prog).expect("desugar");
        let rep = verify_program_constructive(&prog);
        assert!(rep.passed && !rep.halted, "{:?}", rep.diagnostics);
        rep.proof_certificate.expect("certificate")
    }

    #[test]
    fn accepts_valid_source_bound_certificate() {
        let cert = make_cert(VALID_SRC);
        let req = to_canonical_json(&JsonValue::Object(BTreeMap::from([(
            "args".to_string(),
            JsonValue::Array(vec![
                JsonValue::Str(to_canonical_json(&cert)),
                JsonValue::Str(VALID_SRC.to_string()),
            ]),
        )])));
        let resp = parse_json(&handle_request(Some("verify_e3_cert"), &req)).unwrap();
        let obj = resp.as_object().unwrap();
        assert_eq!(obj.get("ok").and_then(JsonValue::as_bool), Some(true), "{resp:?}");
        let val = obj.get("value").and_then(JsonValue::as_object).unwrap();
        assert!(
            val.get("certSha256")
                .and_then(JsonValue::as_str)
                .unwrap()
                .starts_with("sha256:")
        );
        assert!(matches!(val.get("checkedCount"), Some(JsonValue::Int(n)) if *n >= 1));
    }

    #[test]
    fn rejects_tampered_certificate_hash() {
        let mut cert_map = make_cert(VALID_SRC).as_object().unwrap().clone();
        cert_map.insert(
            "certificate_sha256".to_string(),
            JsonValue::Str(format!("sha256:{}", "0".repeat(64))),
        );
        let req = to_canonical_json(&JsonValue::Object(BTreeMap::from([(
            "args".to_string(),
            JsonValue::Array(vec![
                JsonValue::Str(to_canonical_json(&JsonValue::Object(cert_map))),
                JsonValue::Str(VALID_SRC.to_string()),
            ]),
        )])));
        let resp = parse_json(&handle_request(Some("verify_e3_cert"), &req)).unwrap();
        let obj = resp.as_object().unwrap();
        assert_eq!(obj.get("ok").and_then(JsonValue::as_bool), Some(false));
        assert_eq!(
            obj.get("error").and_then(JsonValue::as_str),
            Some("CERT_HASH_MISMATCH")
        );
    }

    #[test]
    fn rejects_mismatched_source_ir() {
        let cert = make_cert(VALID_SRC);
        let req = to_canonical_json(&JsonValue::Object(BTreeMap::from([(
            "args".to_string(),
            JsonValue::Array(vec![
                JsonValue::Str(to_canonical_json(&cert)),
                JsonValue::Str(OTHER_SRC.to_string()),
            ]),
        )])));
        let resp = parse_json(&handle_request(Some("verify_e3_cert"), &req)).unwrap();
        let obj = resp.as_object().unwrap();
        assert_eq!(obj.get("ok").and_then(JsonValue::as_bool), Some(false));
        assert_eq!(
            obj.get("error").and_then(JsonValue::as_str),
            Some("SOURCE_IR_MISMATCH")
        );
    }

    #[test]
    fn rejects_empty_source() {
        let cert = make_cert(VALID_SRC);
        let req = to_canonical_json(&JsonValue::Object(BTreeMap::from([(
            "args".to_string(),
            JsonValue::Array(vec![
                JsonValue::Str(to_canonical_json(&cert)),
                JsonValue::Str("   ".to_string()),
            ]),
        )])));
        let resp = parse_json(&handle_request(Some("verify_e3_cert"), &req)).unwrap();
        let obj = resp.as_object().unwrap();
        assert_eq!(obj.get("ok").and_then(JsonValue::as_bool), Some(false));
        assert_eq!(
            obj.get("error").and_then(JsonValue::as_str),
            Some("SOURCE_REQUIRED")
        );
    }
}
