use std::io::{self, Read};

mod fabric {
    pub fn verify_cert_hash(value: i64) -> i64 {
        value
    }
}

fn main() -> io::Result<()> {
    let mut request = String::new();
    io::stdin().read_to_string(&mut request)?;

    // The SkyLang adapter passes the function on argv and writes compact JSON
    // with the single integer argument in the final "args" field.
    let value = request.trim().rsplit_once(r#","args":["#)
        .and_then(|(_, args)| args.strip_suffix("]}"))
        .and_then(|arg| arg.parse::<i64>().ok());

    match (std::env::args().nth(1).as_deref(), value) {
        (Some("verify_cert_hash"), Some(value)) => {
            println!(r#"{{"ok":true,"value":{}}}"#, fabric::verify_cert_hash(value));
        }
        _ => println!(r#"{{"ok":false,"error":"INVALID_REQUEST"}}"#),
    }
    Ok(())
}
