use std::io::{self, Read};

mod fabric {
    pub fn verify_cert_hash(value: i64) -> Result<i64, &'static str> {
        if value <= 0 {
            return Err("ZERO_OBLIGATIONS");
        }
        value
            .checked_mul(31)
            .and_then(|v| v.checked_add(7))
            .ok_or("OVERFLOW")
    }
}

fn parse_first_i64_arg(json: &str) -> Option<i64> {
    let idx = json.find("\"args\"")?;
    let after_key = &json[idx + 6..];
    let colon = after_key.find(':')?;
    let after_colon = &after_key[colon + 1..];
    let open = after_colon.find('[')?;
    let close = after_colon[open + 1..].find(']')?;
    let inner = after_colon[open + 1..open + 1 + close].trim();
    let first = inner.split(',').next()?.trim();
    first.parse::<i64>().ok()
}

fn main() -> io::Result<()> {
    let mut request = String::new();
    io::stdin().read_to_string(&mut request)?;

    match (std::env::args().nth(1).as_deref(), parse_first_i64_arg(&request)) {
        (Some("verify_cert_hash"), Some(value)) => match fabric::verify_cert_hash(value) {
            Ok(digest) => println!(r#"{{"ok":true,"value":{digest}}}"#),
            Err(code) => println!(r#"{{"ok":false,"error":"{code}"}}"#),
        },
        _ => println!(r#"{{"ok":false,"error":"INVALID_REQUEST"}}"#),
    }
    Ok(())
}
