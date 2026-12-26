//! Zero-dependency UI membrane auditor (`skylang check-ui`).
//!
//! Port of `src/skylang/check_ui.py`. The core tokenizer/scanner is pure Rust
//! and 100% Wasm-safe; filesystem directory walking is gated behind
//! `#[cfg(not(target_arch = "wasm32"))]`.

use std::collections::BTreeMap;

use skylang_e3::json::JsonValue;

pub const MSG_LXU301: &str = "Rendering code imports the generated client directly.";
pub const MSG_LXU302: &str = "Rendering code makes a direct network call.";
pub const MSG_LXU303: &str = "Rendering code mutates browser history for a routed screen.";

pub const HINT_LXU301: &str =
    "Route API calls through the generated screen using `createScreen` or `useScreen` and `dispatch`.";
pub const HINT_LXU302: &str =
    "Use a Loom screen `send` handler or an allow-listed transport adapter bound to `createScreen`.";
pub const HINT_LXU303: &str =
    "Use `bindHistory(screen, window)` and dispatch stitch or navigate events.";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UiViolation {
    pub code: &'static str,
    pub file: String,
    pub line: usize,
    pub message: &'static str,
    pub hint: &'static str,
}

impl UiViolation {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("code".to_string(), JsonValue::Str(self.code.to_string()));
        m.insert("file".to_string(), JsonValue::Str(self.file.clone()));
        m.insert("line".to_string(), JsonValue::Int(self.line as i128));
        m.insert("message".to_string(), JsonValue::Str(self.message.to_string()));
        m.insert("hint".to_string(), JsonValue::Str(self.hint.to_string()));
        JsonValue::Object(m)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UiAuditReport {
    pub ok: bool,
    pub checked_files: Vec<String>,
    pub violations: Vec<UiViolation>,
}

impl UiAuditReport {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("ok".to_string(), JsonValue::Bool(self.ok));
        m.insert(
            "checked_files".to_string(),
            JsonValue::Array(self.checked_files.iter().cloned().map(JsonValue::Str).collect()),
        );
        m.insert(
            "violations".to_string(),
            JsonValue::Array(self.violations.iter().map(UiViolation::to_json).collect()),
        );
        JsonValue::Object(m)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum TokKind {
    Ident(String),
    Str(String),
    Punct(char),
    Eq,
    PlusEq,
}

#[derive(Debug, Clone)]
struct Tok {
    kind: TokKind,
    line: usize,
}

fn is_ident_start(b: u8) -> bool {
    b.is_ascii_alphabetic() || b == b'_' || b == b'$'
}

fn is_ident_cont(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_' || b == b'$'
}

fn tokenize_js_ts(src: &str) -> Vec<Tok> {
    let bytes = src.as_bytes();
    let mut i = 0;
    let mut line = 1usize;
    let mut toks = Vec::new();
    while i < bytes.len() {
        let b = bytes[i];
        if b == b'\n' {
            line += 1;
            i += 1;
            continue;
        }
        if b.is_ascii_whitespace() {
            i += 1;
            continue;
        }
        // Line comment
        if b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'/' {
            i += 2;
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
            continue;
        }
        // Block comment
        if b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'*' {
            i += 2;
            while i + 1 < bytes.len() && !(bytes[i] == b'*' && bytes[i + 1] == b'/') {
                if bytes[i] == b'\n' {
                    line += 1;
                }
                i += 1;
            }
            i = (i + 2).min(bytes.len());
            continue;
        }
        // String literal ('...' or "...")
        if b == b'\'' || b == b'"' {
            let quote = b;
            let start_line = line;
            i += 1;
            let mut s = String::new();
            while i < bytes.len() && bytes[i] != quote {
                if bytes[i] == b'\\' && i + 1 < bytes.len() {
                    let nxt = bytes[i + 1];
                    if nxt == b'\n' {
                        line += 1;
                    } else {
                        s.push(nxt as char);
                    }
                    i += 2;
                    continue;
                }
                if bytes[i] == b'\n' {
                    line += 1;
                }
                s.push(bytes[i] as char);
                i += 1;
            }
            if i < bytes.len() {
                i += 1;
            }
            toks.push(Tok {
                kind: TokKind::Str(s),
                line: start_line,
            });
            continue;
        }
        // Template literal (`...`) - static only when no `${` appears.
        if b == b'`' {
            let start_line = line;
            i += 1;
            let mut s = String::new();
            let mut dynamic = false;
            while i < bytes.len() && bytes[i] != b'`' {
                if bytes[i] == b'\\' && i + 1 < bytes.len() {
                    if bytes[i + 1] == b'\n' {
                        line += 1;
                    } else {
                        s.push(bytes[i + 1] as char);
                    }
                    i += 2;
                    continue;
                }
                if bytes[i] == b'$' && i + 1 < bytes.len() && bytes[i + 1] == b'{' {
                    dynamic = true;
                }
                if bytes[i] == b'\n' {
                    line += 1;
                }
                s.push(bytes[i] as char);
                i += 1;
            }
            if i < bytes.len() {
                i += 1;
            }
            if !dynamic {
                toks.push(Tok {
                    kind: TokKind::Str(s),
                    line: start_line,
                });
            }
            continue;
        }
        // Identifier
        if is_ident_start(b) {
            let start = i;
            let start_line = line;
            i += 1;
            while i < bytes.len() && is_ident_cont(bytes[i]) {
                i += 1;
            }
            let ident = String::from_utf8_lossy(&bytes[start..i]).into_owned();
            toks.push(Tok {
                kind: TokKind::Ident(ident),
                line: start_line,
            });
            continue;
        }
        // Operators
        if b == b'+' && i + 1 < bytes.len() && bytes[i + 1] == b'=' {
            toks.push(Tok {
                kind: TokKind::PlusEq,
                line,
            });
            i += 2;
            continue;
        }
        if b == b'=' {
            if i + 1 < bytes.len() && bytes[i + 1] == b'=' {
                i += 2;
                if i < bytes.len() && bytes[i] == b'=' {
                    i += 1;
                }
                continue;
            }
            if i + 1 < bytes.len() && bytes[i + 1] == b'>' {
                i += 2;
                continue;
            }
            toks.push(Tok {
                kind: TokKind::Eq,
                line,
            });
            i += 1;
            continue;
        }
        // Skip regex literals roughly when '/' starts in value position? Avoid false matches
        // with simple punctuation handling.
        if matches!(b, b'(' | b')' | b'[' | b']' | b'.' | b',' | b';' | b'{' | b'}') {
            toks.push(Tok {
                kind: TokKind::Punct(b as char),
                line,
            });
        }
        i += 1;
    }
    toks
}

fn is_client_specifier(spec: &str) -> bool {
    if spec == "react-dom/client" {
        return false;
    }
    let last = spec.rsplit('/').next().unwrap_or(spec);
    matches!(last, "client" | "client.ts" | "client.js")
}

fn make_violation(code: &'static str, file: &str, line: usize) -> UiViolation {
    let (message, hint) = match code {
        "LXU301" => (MSG_LXU301, HINT_LXU301),
        "LXU302" => (MSG_LXU302, HINT_LXU302),
        _ => (MSG_LXU303, HINT_LXU303),
    };
    UiViolation {
        code,
        file: file.to_string(),
        line,
        message,
        hint,
    }
}

/// Read an access path starting at `toks[idx]` (supports `a.b` and `a["b"]`).
/// Returns `(parts, next_idx)`.
fn read_access_path(toks: &[Tok], mut idx: usize) -> (Vec<String>, usize) {
    let mut parts = Vec::new();
    match toks.get(idx).map(|t| &t.kind) {
        Some(TokKind::Ident(s)) => {
            parts.push(s.clone());
            idx += 1;
        }
        _ => return (parts, idx),
    }
    loop {
        if matches!(toks.get(idx).map(|t| &t.kind), Some(TokKind::Punct('.'))) {
            if let Some(TokKind::Ident(prop)) = toks.get(idx + 1).map(|t| &t.kind) {
                parts.push(prop.clone());
                idx += 2;
                continue;
            }
            break;
        }
        if matches!(toks.get(idx).map(|t| &t.kind), Some(TokKind::Punct('[')))
            && matches!(toks.get(idx + 2).map(|t| &t.kind), Some(TokKind::Punct(']')))
        {
            if let Some(TokKind::Str(prop)) = toks.get(idx + 1).map(|t| &t.kind) {
                parts.push(prop.clone());
                idx += 3;
                continue;
            }
            break;
        }
        break;
    }
    (parts, idx)
}

fn strip_browser_root<'a>(parts: &'a [String]) -> &'a [String] {
    if let Some(first) = parts.first() {
        if first == "window" || first == "globalThis" {
            return &parts[1..];
        }
    }
    parts
}

/// Audit a single TS/TSX/JS/JSX source string for UI membrane violations.
pub fn audit_ui_source(file_rel: &str, src: &str, routed: bool) -> Vec<UiViolation> {
    let toks = tokenize_js_ts(src);
    let mut violations = Vec::new();
    let mut i = 0;

    while i < toks.len() {
        match &toks[i].kind {
            // `import ... from "client"` / `export ... from "client"`
            TokKind::Ident(kw) if kw == "import" || kw == "export" => {
                let line = toks[i].line;
                // Dynamic `import("...")`
                if kw == "import"
                    && matches!(toks.get(i + 1).map(|t| &t.kind), Some(TokKind::Punct('(')))
                {
                    if let Some(TokKind::Str(spec)) = toks.get(i + 2).map(|t| &t.kind) {
                        if is_client_specifier(spec) {
                            violations.push(make_violation("LXU301", file_rel, line));
                        }
                    }
                    i += 1;
                    continue;
                }
                // `import x = require("...")` or `import ... from "..."`
                let mut j = i + 1;
                while j < toks.len() {
                    if matches!(toks[j].kind, TokKind::Punct(';') | TokKind::Punct('}')) {
                        if matches!(toks[j].kind, TokKind::Punct(';')) {
                            break;
                        }
                    }
                    if let TokKind::Ident(inner) = &toks[j].kind {
                        if inner == "from" {
                            if let Some(TokKind::Str(spec)) = toks.get(j + 1).map(|t| &t.kind) {
                                if is_client_specifier(spec) {
                                    violations.push(make_violation("LXU301", file_rel, line));
                                }
                            }
                            break;
                        }
                        if inner == "import" || inner == "export" {
                            break;
                        }
                        if inner == "require"
                            && matches!(toks.get(j + 1).map(|t| &t.kind), Some(TokKind::Punct('(')))
                        {
                            if let Some(TokKind::Str(spec)) = toks.get(j + 2).map(|t| &t.kind) {
                                if is_client_specifier(spec) {
                                    violations.push(make_violation("LXU301", file_rel, line));
                                }
                            }
                            break;
                        }
                    }
                    if matches!(toks[j].kind, TokKind::Punct(';')) {
                        break;
                    }
                    j += 1;
                }
                i += 1;
                continue;
            }
            // `new XMLHttpRequest()`
            TokKind::Ident(kw) if kw == "new" => {
                let line = toks[i].line;
                let (parts, next_idx) = read_access_path(&toks, i + 1);
                let bp = strip_browser_root(&parts);
                if bp.len() == 1 && bp[0] == "XMLHttpRequest" {
                    violations.push(make_violation("LXU302", file_rel, line));
                    i = next_idx;
                    continue;
                }
                i += 1;
                continue;
            }
            // Access paths: `require("...")`, `fetch(...)`, `axios(...)`, `axios.get(...)`,
            // `navigator.sendBeacon(...)`, `history.pushState(...)`, `location.hash = ...`
            TokKind::Ident(_) => {
                // Skip member-access property identifiers (already consumed with root).
                if i > 0 && matches!(toks[i - 1].kind, TokKind::Punct('.')) {
                    i += 1;
                    continue;
                }
                let line = toks[i].line;
                let (parts, next_idx) = read_access_path(&toks, i);
                if parts.is_empty() {
                    i += 1;
                    continue;
                }
                let is_call =
                    matches!(toks.get(next_idx).map(|t| &t.kind), Some(TokKind::Punct('(')));
                let is_assign = matches!(
                    toks.get(next_idx).map(|t| &t.kind),
                    Some(TokKind::Eq | TokKind::PlusEq)
                );

                if is_call && parts.len() == 1 && parts[0] == "require" {
                    if let Some(TokKind::Str(spec)) = toks.get(next_idx + 1).map(|t| &t.kind) {
                        if is_client_specifier(spec) {
                            violations.push(make_violation("LXU301", file_rel, line));
                        }
                    }
                    i = next_idx + 1;
                    continue;
                }

                let bp = strip_browser_root(&parts);
                if is_call {
                    if (bp.len() == 1 && bp[0] == "fetch")
                        || (bp.len() == 2 && bp[0] == "navigator" && bp[1] == "sendBeacon")
                        || (!bp.is_empty() && bp[0] == "axios")
                    {
                        violations.push(make_violation("LXU302", file_rel, line));
                        i = next_idx + 1;
                        continue;
                    }
                    if routed
                        && bp.len() == 2
                        && bp[0] == "history"
                        && (bp[1] == "pushState" || bp[1] == "replaceState")
                    {
                        violations.push(make_violation("LXU303", file_rel, line));
                        i = next_idx + 1;
                        continue;
                    }
                }
                if routed && is_assign && bp.len() == 2 && bp[0] == "location" && bp[1] == "hash" {
                    violations.push(make_violation("LXU303", file_rel, line));
                    i = next_idx + 1;
                    continue;
                }
                i = next_idx.max(i + 1);
                continue;
            }
            _ => i += 1,
        }
    }

    violations
}

#[cfg(not(target_arch = "wasm32"))]
pub mod native {
    use std::collections::BTreeSet;
    use std::fs;
    use std::path::{Path, PathBuf};

    use skylang_e3::json::{parse_json, JsonValue};

    use super::{audit_ui_source, UiAuditReport};

    const SOURCE_EXTS: &[&str] = &["ts", "tsx", "js", "jsx", "mjs", "cjs"];
    const SKIP_DIRS: &[&str] = &["node_modules", "dist", "build", ".git"];

    fn is_generated_screens(path: &Path) -> bool {
        path.file_name().and_then(|n| n.to_str()) == Some("screens")
            && path
                .parent()
                .map(|p| p.join("ui_ir.json").is_file())
                .unwrap_or(false)
    }

    fn has_routed_screen(build_dir: Option<&Path>) -> Result<bool, String> {
        let Some(bd) = build_dir else {
            return Ok(false);
        };
        let path = bd.join("ui_ir.json");
        if !path.is_file() {
            return Ok(false);
        }
        let text = fs::read_to_string(&path)
            .map_err(|e| format!("failed to read {}: {e}", path.display()))?;
        let trimmed = text.trim_start_matches('\u{feff}');
        let ir = parse_json(trimmed).map_err(|e| format!("{}: {e}", path.display()))?;
        let Some(screens) = ir.get("screens").and_then(JsonValue::as_array) else {
            return Err(format!("{}: expected a list of screens", path.display()));
        };
        Ok(screens.iter().any(|s| {
            s.get("route")
                .map(|r| !matches!(r, JsonValue::Null))
                .unwrap_or(false)
        }))
    }

    fn walk_sources(
        dir: &Path,
        build_dir: Option<&Path>,
        out: &mut Vec<PathBuf>,
    ) -> Result<(), String> {
        let entries =
            fs::read_dir(dir).map_err(|e| format!("failed to read dir {}: {e}", dir.display()))?;
        for entry in entries {
            let entry = entry.map_err(|e| format!("dir entry error: {e}"))?;
            let path = entry.path();
            if path.is_dir() {
                let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
                if SKIP_DIRS.contains(&name) {
                    continue;
                }
                if let Some(bd) = build_dir {
                    if let Ok(canon) = path.canonicalize() {
                        if canon == bd {
                            continue;
                        }
                    }
                }
                if is_generated_screens(&path) {
                    continue;
                }
                walk_sources(&path, build_dir, out)?;
            } else if path.is_file() {
                let ext = path
                    .extension()
                    .and_then(|e| e.to_str())
                    .map(|s| s.to_ascii_lowercase())
                    .unwrap_or_default();
                if SOURCE_EXTS.contains(&ext.as_str()) {
                    out.push(path);
                }
            }
        }
        Ok(())
    }

    /// Audit a UI file or directory against SkyLang membrane rules (`LXU301`-`LXU303`).
    pub fn check_ui(
        ui_path: &Path,
        build_dir: Option<&Path>,
        allow_files: &[PathBuf],
    ) -> Result<UiAuditReport, String> {
        let target = ui_path
            .canonicalize()
            .map_err(|_| format!("UI path is not a file or directory: {}", ui_path.display()))?;
        if !target.is_dir() && !target.is_file() {
            return Err(format!(
                "UI path is not a file or directory: {}",
                ui_path.display()
            ));
        }
        let root = if target.is_dir() {
            target.clone()
        } else {
            target.parent().unwrap_or(Path::new(".")).to_path_buf()
        };
        let bd_canon = match build_dir {
            Some(p) => Some(p.canonicalize().unwrap_or_else(|_| p.to_path_buf())),
            None => None,
        };
        let allowed: BTreeSet<PathBuf> = allow_files
            .iter()
            .filter_map(|p| root.join(p).canonicalize().ok())
            .collect();
        let routed = has_routed_screen(bd_canon.as_deref())?;

        let mut files = Vec::new();
        let skip_target = bd_canon
            .as_deref()
            .map(|bd| target.starts_with(bd))
            .unwrap_or(false)
            || target.ancestors().skip(1).any(is_generated_screens)
            || (target.is_dir() && is_generated_screens(&target));
        if !skip_target {
            if target.is_file() {
                files.push(target.clone());
            } else {
                walk_sources(&target, bd_canon.as_deref(), &mut files)?;
            }
        }

        let mut rel_files: Vec<(String, PathBuf)> = files
            .into_iter()
            .filter_map(|p| {
                let canon = p.canonicalize().unwrap_or_else(|_| p.clone());
                if allowed.contains(&canon) {
                    return None;
                }
                let rel = canon
                    .strip_prefix(&root)
                    .unwrap_or(&canon)
                    .to_string_lossy()
                    .replace('\\', "/");
                Some((rel, canon))
            })
            .collect();
        rel_files.sort_by(|a, b| a.0.cmp(&b.0));

        let mut checked_files = Vec::new();
        let mut violations = Vec::new();
        for (rel, path) in rel_files {
            checked_files.push(rel.clone());
            let raw = fs::read_to_string(&path)
                .map_err(|e| format!("failed to read {}: {e}", path.display()))?;
            let src = raw.trim_start_matches('\u{feff}');
            violations.extend(audit_ui_source(&rel, src, routed));
        }

        Ok(UiAuditReport {
            ok: violations.is_empty(),
            checked_files,
            violations,
        })
    }
}
