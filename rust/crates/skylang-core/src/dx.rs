//! Native zero-Python developer DX helpers (`skylang init` and `skylang doctor`).
//!
//! Matches `src/skylang/cli_dx.py` templates without requiring Python.

use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::Path;
use std::process::Command;

use skylang_e3::json::JsonValue;

use crate::smt::native::find_z3_binary;

/// Sanitize a directory or display name into a valid PascalCase Loom system name.
pub fn derive_system_name(raw: &str) -> String {
    let mut joined = String::new();
    for tok in raw.split(|c: char| !c.is_ascii_alphanumeric()) {
        if tok.is_empty() {
            continue;
        }
        let mut chars = tok.chars();
        if let Some(first) = chars.next() {
            for up in first.to_uppercase() {
                joined.push(up);
            }
            joined.extend(chars);
        }
    }
    let clean: String = joined
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '_')
        .collect();
    if clean.is_empty() {
        "StarterSystem".to_string()
    } else if clean.as_bytes()[0].is_ascii_digit() {
        format!("App{clean}")
    } else {
        clean
    }
}

fn e3_starter_files(sys_name: &str) -> Vec<(&'static str, String)> {
    let main_lx = format!(
        r#"system {sys_name}:
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  entity Account:
    id: UUID
    orgId: UUID
    balance: Quantity
    status: Enum(Open, Frozen, Closed)

    transitions status:
      Open -> Frozen | Closed
      Frozen -> Open | Closed

    invariant nonneg_bal: balance >= 0

  store Db: Relational<Account>
  policy tenant_isolation on Account: actor.orgId == row.orgId || actor.role == Admin

  contract Deposit(actor: Operator, acct_id: UUID, amount: Quantity):
    guarantee: Atomic
    require amount >= 1 && amount <= 10000 else "BAD_AMOUNT"
    acct = Db.get(Account, acct_id) else "NO_ACCT"
    require actor.orgId == acct.orgId || actor.role == Admin else "FORBIDDEN"
    require acct.balance <= 1000000 else "BAL_CAP"
    acct.balance += amount
    Db.save(acct)

  contract FreezeAccount(actor: Operator, acct_id: UUID):
    guarantee: Atomic
    acct = Db.get(Account, acct_id) else "NO_ACCT"
    require actor.role == Admin else "ADMIN_ONLY"
    require acct.status == Open else "NOT_OPEN"
    acct.status = Frozen
    Db.save(acct)
"#
    );
    let readme = format!(
        r#"# {sys_name}

Zero-Z3 constructive E3 SkyLang starter project (`e3` template).

## Commands

```bash
skylang check --no-z3 .
skylang build . --out dist
skylang verify-cert dist/proof_cert.json --strict-no-oracle --source .
```
"#
    );
    let gitignore = "dist/\nout/\nnode_modules/\n.skylang_cache/\n".to_string();
    vec![
        ("main.lx", main_lx),
        (".gitignore", gitignore),
        ("README.md", readme),
    ]
}

fn loom_forge_files(sys_name: &str) -> Vec<(&'static str, String)> {
    let fee_z = r#"fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity
  requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
  ensures result >= 0 && result <= amount
{
  let fee: Quantity = (amount * bps) / 10000;
  return fee;
}
"#
    .to_string();
    let main_lx = format!(
        r#"system {sys_name}:
  principal Operator:
    id: UUID
    orgId: UUID
    role: Enum(Member, Admin)

  forge FeeMath from "./fee_math.z":
    fn settled_fee(amount: Quantity, bps: Quantity) -> Quantity
      requires amount >= 0 && amount <= 100000 && bps >= 0 && bps <= 500
      ensures result >= 0 && result <= amount

  entity Account:
    id: UUID
    orgId: UUID
    balance: Quantity
    reserved: Quantity
    status: Enum(Open, Frozen, Closed)

    transitions status:
      Open -> Frozen | Closed
      Frozen -> Open | Closed

    invariant nonneg_bal: balance >= 0
    invariant nonneg_res: reserved >= 0

  store Db: Relational<Account>
  policy tenant_isolation on Account: actor.orgId == row.orgId || actor.role == Admin

  contract SettleTransfer(actor: Operator, acct_id: UUID, amount: Quantity, bps: Quantity):
    guarantee: Atomic
    require amount >= 0 && amount <= 100000 else "BAD_AMOUNT"
    require bps >= 0 && bps <= 500 else "BAD_BPS"
    acct = Db.get(Account, acct_id) else "NO_ACCT"
    require actor.orgId == acct.orgId || actor.role == Admin else "FORBIDDEN"
    require acct.balance >= amount else "INSUFFICIENT_FUNDS"
    require acct.balance <= 1000000 else "BAL_CAP"
    require acct.reserved >= 0 && acct.reserved <= 1000000 else "RES_CAP"
    let fee: Quantity = FeeMath.settled_fee(amount, bps)
    acct.balance = acct.balance - amount
    acct.reserved = acct.reserved + fee
    Db.save(acct)

  contract FreezeAccount(actor: Operator, acct_id: UUID):
    guarantee: Atomic
    acct = Db.get(Account, acct_id) else "NO_ACCT"
    require actor.role == Admin else "ADMIN_ONLY"
    require acct.status == Open else "NOT_OPEN"
    acct.status = Frozen
    Db.save(acct)
"#
    );
    let readme = format!(
        r#"# {sys_name}

Verified SkyLang Loom + Forge starter project (`loom-forge` template).

## Commands

```bash
skylang doctor
skylang check .
skylang build . --out dist
skylang verify-cert dist/proof_cert.json --source .
```
"#
    );
    let gitignore = "dist/\nout/\nnode_modules/\n.skylang_cache/\n".to_string();
    vec![
        ("fee_math.z", fee_z),
        ("main.lx", main_lx),
        (".gitignore", gitignore),
        ("README.md", readme),
    ]
}

/// Scaffold a verified SkyLang starter project in `target_dir`.
pub fn init_project(
    target_dir: &Path,
    name: Option<&str>,
    template: &str,
    force: bool,
) -> Result<JsonValue, String> {
    if template != "e3" && template != "loom-forge" {
        return Err(format!(
            "unknown template '{template}'; expected one of e3, loom-forge"
        ));
    }
    let dir_name = target_dir
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "StarterSystem".to_string());
    let sys_name = derive_system_name(name.unwrap_or(&dir_name));
    let files = if template == "loom-forge" {
        loom_forge_files(&sys_name)
    } else {
        e3_starter_files(&sys_name)
    };

    if !force {
        for (rel, _) in &files {
            let cand = target_dir.join(rel);
            if cand.exists() {
                return Err(format!(
                    "refusing to overwrite existing file {} (pass --force to overwrite)",
                    cand.display()
                ));
            }
        }
    }

    fs::create_dir_all(target_dir)
        .map_err(|e| format!("failed to create {}: {e}", target_dir.display()))?;
    let mut written = Vec::new();
    for (rel, content) in files {
        let dest = target_dir.join(rel);
        if let Some(parent) = dest.parent() {
            fs::create_dir_all(parent)
                .map_err(|e| format!("failed to create {}: {e}", parent.display()))?;
        }
        fs::write(&dest, content)
            .map_err(|e| format!("failed to write {}: {e}", dest.display()))?;
        written.push(JsonValue::Str(rel.to_string()));
    }

    let abs = fs::canonicalize(target_dir).unwrap_or_else(|_| target_dir.to_path_buf());
    let mut out = BTreeMap::new();
    out.insert("dir".to_string(), JsonValue::Str(abs.display().to_string()));
    out.insert("system".to_string(), JsonValue::Str(sys_name));
    out.insert("template".to_string(), JsonValue::Str(template.to_string()));
    out.insert("files".to_string(), JsonValue::Array(written));
    Ok(JsonValue::Object(out))
}

fn probe_first_line(program: &str, args: &[&str]) -> Option<String> {
    let out = Command::new(program).args(args).output().ok()?;
    if !out.status.success() {
        return None;
    }
    let text = String::from_utf8_lossy(&out.stdout);
    let fallback = String::from_utf8_lossy(&out.stderr);
    let first = text
        .lines()
        .chain(fallback.lines())
        .map(str::trim)
        .find(|l| !l.is_empty())?;
    Some(first.to_string())
}

fn parse_major(ver: &str) -> Option<u64> {
    let mut digits = String::new();
    let mut started = false;
    for ch in ver.chars() {
        if ch.is_ascii_digit() {
            started = true;
            digits.push(ch);
        } else if started {
            break;
        }
    }
    digits.parse().ok()
}

fn make_check(
    name: &str,
    category: &str,
    status: &str,
    version: Option<String>,
    path: Option<String>,
    detail: String,
    hint: &str,
) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("name".to_string(), JsonValue::Str(name.to_string()));
    m.insert("category".to_string(), JsonValue::Str(category.to_string()));
    m.insert("status".to_string(), JsonValue::Str(status.to_string()));
    m.insert(
        "version".to_string(),
        version.map(JsonValue::Str).unwrap_or(JsonValue::Null),
    );
    m.insert(
        "path".to_string(),
        path.map(JsonValue::Str).unwrap_or(JsonValue::Null),
    );
    m.insert("detail".to_string(), JsonValue::Str(detail));
    m.insert("hint".to_string(), JsonValue::Str(hint.to_string()));
    JsonValue::Object(m)
}

/// Inspect native SkyLang binary, built-in E3 kernel, and optional Z3/Node/PostgreSQL tools.
/// Python is intentionally neither required nor probed.
pub fn run_doctor(strict: bool) -> JsonValue {
    let mut checks = Vec::new();
    let ver = env!("CARGO_PKG_VERSION").to_string();
    let exe_path = env::current_exe().ok().map(|p| p.display().to_string());
    checks.push(make_check(
        "skylang",
        "required",
        "ok",
        Some(ver.clone()),
        exe_path,
        format!("skylang {ver} (zero-dependency native binary)"),
        "",
    ));

    checks.push(make_check(
        "e3-kernel",
        "required",
        "ok",
        Some(ver),
        None,
        "built-in skylang-e3 zero-dependency verifier".to_string(),
        "",
    ));

    if let Some(z3_path) = find_z3_binary() {
        let z3_str = z3_path.display().to_string();
        let z3_ver = probe_first_line(&z3_str, &["--version"]);
        if let Some(zv) = z3_ver {
            checks.push(make_check(
                "z3",
                "optional",
                "ok",
                Some(zv.clone()),
                Some(z3_str),
                zv,
                "",
            ));
        } else {
            checks.push(make_check(
                "z3",
                "optional",
                "warn",
                None,
                Some(z3_str),
                "z3 binary found but --version failed".to_string(),
                "Verify SKYLANG_Z3_BIN points to an executable z3 binary",
            ));
        }
    } else {
        checks.push(make_check(
            "z3",
            "optional",
            "warn",
            None,
            None,
            "z3 not found (optional external SMT-LIB2 oracle)".to_string(),
            "Install z3 or set SKYLANG_Z3_BIN to prove obligations beyond constructive E3",
        ));
    }

    if let Some(node_ver) = probe_first_line("node", &["--version"]) {
        let ok = parse_major(&node_ver).map(|m| m >= 20).unwrap_or(false);
        checks.push(make_check(
            "node",
            "optional",
            if ok { "ok" } else { "warn" },
            Some(node_ver.trim_start_matches('v').to_string()),
            None,
            format!("node {node_ver}"),
            if ok {
                ""
            } else {
                "Upgrade to Node >= 20 LTS for generated TypeScript/Express runtimes"
            },
        ));
    } else {
        checks.push(make_check(
            "node",
            "optional",
            "warn",
            None,
            None,
            "node not found on PATH".to_string(),
            "Install Node >= 20 LTS to build/run emitted TypeScript services",
        ));
    }

    if let Some(psql_ver) = probe_first_line("psql", &["--version"]) {
        let ok = parse_major(&psql_ver).map(|m| m >= 16).unwrap_or(false);
        checks.push(make_check(
            "psql",
            "optional",
            if ok { "ok" } else { "warn" },
            Some(psql_ver.clone()),
            None,
            psql_ver,
            if ok {
                ""
            } else {
                "PostgreSQL >= 16 is recommended for emitted migrations and runtime"
            },
        ));
    } else {
        checks.push(make_check(
            "psql",
            "optional",
            "warn",
            None,
            None,
            "psql not found on PATH".to_string(),
            "Install PostgreSQL 16 (or run postgres:16-alpine) for live DB integration",
        ));
    }

    let ok = checks.iter().all(|c| {
        let status = c.get("status").and_then(JsonValue::as_str).unwrap_or("");
        let cat = c.get("category").and_then(JsonValue::as_str).unwrap_or("");
        status == "ok" || (!strict && cat != "required")
    });

    let mut out = BTreeMap::new();
    out.insert("ok".to_string(), JsonValue::Bool(ok));
    out.insert("strict".to_string(), JsonValue::Bool(strict));
    out.insert("checks".to_string(), JsonValue::Array(checks));
    JsonValue::Object(out)
}

/// Format `run_doctor` output for terminal display.
pub fn format_doctor_report(report: &JsonValue) -> String {
    let mut lines = Vec::new();
    let mut ok_count = 0usize;
    let mut total = 0usize;
    if let Some(checks) = report.get("checks").and_then(JsonValue::as_array) {
        total = checks.len();
        for c in checks {
            let status = c.get("status").and_then(JsonValue::as_str).unwrap_or("fail");
            if status == "ok" {
                ok_count += 1;
            }
            let badge = match status {
                "ok" => "OK  ",
                "warn" => "WARN",
                _ => "FAIL",
            };
            let name = c.get("name").and_then(JsonValue::as_str).unwrap_or("");
            let cat = c.get("category").and_then(JsonValue::as_str).unwrap_or("");
            let detail = c.get("detail").and_then(JsonValue::as_str).unwrap_or("");
            lines.push(format!("[{badge}] {name} ({cat}): {detail}"));
            if let Some(hint) = c.get("hint").and_then(JsonValue::as_str) {
                if !hint.is_empty() {
                    lines.push(format!("       hint: {hint}"));
                }
            }
        }
    }
    let ok = report.get("ok").and_then(JsonValue::as_bool).unwrap_or(false);
    let strict = report.get("strict").and_then(JsonValue::as_bool).unwrap_or(false);
    let summary = if ok {
        "ready"
    } else if strict {
        "strict checks failed"
    } else {
        "required checks failed"
    };
    lines.push(format!("Summary: {summary} ({ok_count}/{total} ok)"));
    lines.join("\n")
}
