//! Zero-dependency JSON-RPC 2.0 stdio LSP server backed by the Rust parser & constructive E3 prover.

use std::collections::BTreeMap;
use std::io::{self, BufRead, BufReader, BufWriter, Write};
use std::path::{Path, PathBuf};

use skylang_e3::json::{parse_json, to_canonical_json, JsonValue};

use crate::ast::{Program, Span};
use crate::constructive::{verify_program_constructive, NativeCheckReport};
use crate::parser::parse_source;
use crate::project::{canon_path, load_project_from_disk_with_overrides};

struct DocState {
    uri: String,
    text: String,
    entry_module: String,
    own_program: Option<Program>,
    program: Option<Program>,
    symbol_spans: BTreeMap<String, (String, Span)>,
    module_disk_paths: BTreeMap<String, PathBuf>,
    report: Option<NativeCheckReport>,
    diagnostics: Vec<JsonValue>,
}

fn uri_to_path(uri: &str) -> Option<PathBuf> {
    let rest = uri.strip_prefix("file://")?;
    let mut p = rest.replace("%3A", ":").replace("%3a", ":");
    if p.starts_with('/') && p.as_bytes().get(2) == Some(&b':') {
        p = p[1..].to_string();
    }
    if p.is_empty() {
        None
    } else {
        Some(PathBuf::from(p))
    }
}

fn path_to_uri(path: &Path) -> String {
    let abs = std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let mut s = abs.to_string_lossy().replace('\\', "/");
    // Strip Windows \\?\ UNC prefix if present
    if let Some(stripped) = s.strip_prefix("//?/") {
        s = stripped.to_string();
    }
    if !s.starts_with('/') {
        format!("file:///{s}")
    } else {
        format!("file://{s}")
    }
}

fn span_to_range(span: Span) -> JsonValue {
    let mut start = BTreeMap::new();
    start.insert("line".to_string(), JsonValue::Int(span.line.saturating_sub(1) as i128));
    start.insert("character".to_string(), JsonValue::Int(span.col.saturating_sub(1) as i128));
    let mut end = BTreeMap::new();
    end.insert("line".to_string(), JsonValue::Int(span.end_line.saturating_sub(1) as i128));
    end.insert(
        "character".to_string(),
        JsonValue::Int(span.end_col.max(span.col + 1).saturating_sub(1) as i128),
    );
    let mut r = BTreeMap::new();
    r.insert("start".to_string(), JsonValue::Object(start));
    r.insert("end".to_string(), JsonValue::Object(end));
    JsonValue::Object(r)
}

fn make_diag(code: String, message: String, span: Span) -> JsonValue {
    let mut d = BTreeMap::new();
    d.insert("range".to_string(), span_to_range(span));
    d.insert("severity".to_string(), JsonValue::Int(1));
    d.insert("code".to_string(), JsonValue::Str(code));
    d.insert(
        "source".to_string(),
        JsonValue::Str("skylang-native".to_string()),
    );
    d.insert("message".to_string(), JsonValue::Str(message));
    JsonValue::Object(d)
}

fn diags_from_report(rep: &NativeCheckReport) -> Vec<JsonValue> {
    rep.diagnostics
        .iter()
        .map(|diag| {
            make_diag(
                diag.code.clone(),
                diag.message.clone(),
                Span {
                    line: diag.line,
                    col: diag.col,
                    end_line: diag.line,
                    end_col: diag.col + 1,
                },
            )
        })
        .collect()
}

fn analyze(uri: &str, text: &str, open_docs: &BTreeMap<String, DocState>) -> DocState {
    let own_prog = match parse_source(text) {
        Ok(p) => p,
        Err(perr) => {
            let d = make_diag(
                perr.code,
                perr.message,
                Span {
                    line: perr.line,
                    col: perr.col,
                    end_line: perr.line,
                    end_col: perr.col + 1,
                },
            );
            return DocState {
                uri: uri.to_string(),
                text: text.to_string(),
                entry_module: String::new(),
                own_program: None,
                program: None,
                symbol_spans: BTreeMap::new(),
                module_disk_paths: BTreeMap::new(),
                report: None,
                diagnostics: vec![d],
            };
        }
    };

    if !own_prog.imports.is_empty() {
        if let Some(doc_path) = uri_to_path(uri) {
            let mut overrides = BTreeMap::new();
            for (other_uri, doc) in open_docs {
                if other_uri != uri {
                    if let Some(p) = uri_to_path(other_uri) {
                        overrides.insert(canon_path(&p), doc.text.clone());
                    }
                }
            }
            overrides.insert(canon_path(&doc_path), text.to_string());
            let entry_name = doc_path
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_default();
            match load_project_from_disk_with_overrides(&doc_path, &overrides) {
                Ok(loaded) => {
                    let rep = verify_program_constructive(&loaded.program);
                    let diags = diags_from_report(&rep);
                    return DocState {
                        uri: uri.to_string(),
                        text: text.to_string(),
                        entry_module: loaded.entry,
                        own_program: Some(own_prog),
                        program: Some(loaded.program),
                        symbol_spans: loaded.symbol_spans,
                        module_disk_paths: loaded.module_disk_paths,
                        report: Some(rep),
                        diagnostics: diags,
                    };
                }
                Err(perr) => {
                    let in_entry = perr.file.as_deref() == Some(entry_name.as_str());
                    let span = if in_entry {
                        Span {
                            line: perr.line,
                            col: perr.col,
                            end_line: perr.line,
                            end_col: perr.col + 1,
                        }
                    } else {
                        own_prog
                            .imports
                            .first()
                            .map(|(_, s)| *s)
                            .unwrap_or_else(Span::zero)
                    };
                    let msg = match &perr.file {
                        Some(f) if !in_entry => {
                            format!("[{f}:{}:{}] {}", perr.line, perr.col, perr.message)
                        }
                        _ => perr.message,
                    };
                    return DocState {
                        uri: uri.to_string(),
                        text: text.to_string(),
                        entry_module: entry_name,
                        own_program: Some(own_prog),
                        program: None,
                        symbol_spans: BTreeMap::new(),
                        module_disk_paths: BTreeMap::new(),
                        report: None,
                        diagnostics: vec![make_diag(perr.code, msg, span)],
                    };
                }
            }
        }
    }

    let rep = verify_program_constructive(&own_prog);
    let diags = diags_from_report(&rep);
    DocState {
        uri: uri.to_string(),
        text: text.to_string(),
        entry_module: String::new(),
        own_program: Some(own_prog.clone()),
        program: Some(own_prog),
        symbol_spans: BTreeMap::new(),
        module_disk_paths: BTreeMap::new(),
        report: Some(rep),
        diagnostics: diags,
    }
}

fn token_at(text: &str, line: usize, character: usize) -> Option<String> {
    let row = text.lines().nth(line)?;
    let bytes = row.as_bytes();
    if bytes.is_empty() {
        return None;
    }
    let mut idx = character.min(bytes.len() - 1);
    let is_id = |b: u8| b.is_ascii_alphanumeric() || b == b'_';
    if !is_id(bytes[idx]) && idx > 0 && is_id(bytes[idx - 1]) {
        idx -= 1;
    }
    if !is_id(bytes[idx]) {
        return None;
    }
    let mut start = idx;
    while start > 0 && is_id(bytes[start - 1]) {
        start -= 1;
    }
    let mut end = idx + 1;
    while end < bytes.len() && is_id(bytes[end]) {
        end += 1;
    }
    Some(row[start..end].to_string())
}

fn origin_suffix(doc: &DocState, kind: &str, name: &str) -> String {
    let key = format!("{kind}:{name}");
    if let Some((mod_key, _)) = doc.symbol_spans.get(&key) {
        if !doc.entry_module.is_empty() && mod_key != &doc.entry_module {
            return format!("\n- defined in: `{mod_key}`");
        }
    }
    String::new()
}

fn hover_at(doc: &DocState, line: usize, ch: usize) -> JsonValue {
    let Some(token) = token_at(&doc.text, line, ch) else {
        return JsonValue::Null;
    };
    let Some(ref prog) = doc.program else {
        return JsonValue::Null;
    };
    let passed = doc.report.as_ref().is_some_and(|r| r.passed);
    for sys in &prog.systems {
        if sys.name == token {
            let md = format!(
                "**system `{}`**\n- entities: {}, contracts: {}\n- E3 native: `{}`",
                sys.name,
                sys.entities.len(),
                sys.contracts.len(),
                if passed { "passed" } else { "failed" }
            );
            return markdown_hover(md);
        }
        for pr in &sys.principals {
            if pr.name == token {
                let fields: Vec<String> = pr
                    .fields
                    .iter()
                    .map(|f| format!("`{}: {}`", f.name, f.type_name))
                    .collect();
                let md = format!(
                    "**principal `{}`**\n- fields: {}{}",
                    pr.name,
                    if fields.is_empty() { "none".to_string() } else { fields.join(", ") },
                    origin_suffix(doc, "principal", &pr.name)
                );
                return markdown_hover(md);
            }
        }
        for rf in &sys.refinements {
            if rf.name == token {
                let md = format!(
                    "**refine `{}: {}`**\n- where `{}`{}",
                    rf.name,
                    rf.base_type,
                    rf.predicate.to_source(),
                    origin_suffix(doc, "refinement", &rf.name)
                );
                return markdown_hover(md);
            }
        }
        for pol in &sys.policies {
            if pol.name == token {
                let target = match &pol.field {
                    Some(f) => format!("{}.{f}", pol.entity),
                    None => pol.entity.clone(),
                };
                let md = format!(
                    "**policy `{}` on `{target}`**\n- rule: `{}`{}",
                    pol.name,
                    pol.expr.to_source(),
                    origin_suffix(doc, "policy", &pol.name)
                );
                return markdown_hover(md);
            }
        }
        for ent in &sys.entities {
            if ent.name == token {
                let fields: Vec<String> = ent
                    .fields
                    .iter()
                    .map(|f| format!("`{}: {}`", f.name, f.type_name))
                    .collect();
                let invs: Vec<String> = ent.invariants.iter().map(|i| format!("`{}`", i.name)).collect();
                let md = format!(
                    "**entity `{}`**\n- fields: {}\n- invariants: {}{}",
                    ent.name,
                    if fields.is_empty() { "none".to_string() } else { fields.join(", ") },
                    if invs.is_empty() { "none".to_string() } else { invs.join(", ") },
                    origin_suffix(doc, "entity", &ent.name)
                );
                return markdown_hover(md);
            }
        }
        for st in &sys.stores {
            if st.name == token {
                let md = format!(
                    "**store `{}`**: `{}<{}>`{}",
                    st.name,
                    st.kind,
                    st.entity,
                    origin_suffix(doc, "store", &st.name)
                );
                return markdown_hover(md);
            }
        }
        for sm in &sys.streams {
            if sm.name == token {
                let md = format!(
                    "**stream `{}`**: `{}<{}>`{}",
                    sm.name,
                    sm.kind,
                    sm.payload,
                    origin_suffix(doc, "stream", &sm.name)
                );
                return markdown_hover(md);
            }
        }
        for sx in &sys.stitches {
            if sx.name == token {
                let items: Vec<String> = sx.items.iter().map(|(n, _)| format!("`{n}`")).collect();
                let md = format!(
                    "**stitch `{}`**\n- events: {}{}",
                    sx.name,
                    if items.is_empty() { "none".to_string() } else { items.join(", ") },
                    origin_suffix(doc, "stitch", &sx.name)
                );
                return markdown_hover(md);
            }
        }
        for se in &sys.seams {
            if se.name == token {
                let md = format!(
                    "**seam `{}`**{}{}",
                    se.name,
                    se.binds.as_deref().map(|b| format!(" binds `{b}`")).unwrap_or_default(),
                    origin_suffix(doc, "seam", &se.name)
                );
                return markdown_hover(md);
            }
        }
        for con in &sys.contracts {
            if con.name == token {
                let ps: Vec<String> = con
                    .params
                    .iter()
                    .map(|p| format!("{}: {}", p.name, p.type_name))
                    .collect();
                let md = format!(
                    "**contract `{}({})`**\n- guarantees: `{}`\n- E3 native: `{}`{}",
                    con.name,
                    ps.join(", "),
                    if con.guarantees.is_empty() { "none".to_string() } else { con.guarantees.join(", ") },
                    if passed { "proved_by_construction" } else { "unverified" },
                    origin_suffix(doc, "contract", &con.name)
                );
                return markdown_hover(md);
            }
        }
    }
    JsonValue::Null
}

fn markdown_hover(value: String) -> JsonValue {
    let mut c = BTreeMap::new();
    c.insert("kind".to_string(), JsonValue::Str("markdown".to_string()));
    c.insert("value".to_string(), JsonValue::Str(value));
    let mut h = BTreeMap::new();
    h.insert("contents".to_string(), JsonValue::Object(c));
    JsonValue::Object(h)
}

fn definition_at(doc: &DocState, line: usize, ch: usize) -> JsonValue {
    if let Some(row) = doc.text.lines().nth(line) {
        let trimmed = row.trim_start();
        if trimmed.starts_with("import") || trimmed.starts_with("forge") || trimmed.starts_with("fabric") {
            if let Some(q1) = trimmed.find('"') {
                if let Some(q2) = trimmed[q1 + 1..].find('"') {
                    let rel = &trimmed[q1 + 1..q1 + 1 + q2];
                    if let Some(base) = uri_to_path(&doc.uri).and_then(|p| p.parent().map(Path::to_path_buf)) {
                        let target = base.join(rel);
                        if target.exists() {
                            let mut loc = BTreeMap::new();
                            loc.insert("uri".to_string(), JsonValue::Str(path_to_uri(&target)));
                            loc.insert("range".to_string(), span_to_range(Span::zero()));
                            return JsonValue::Array(vec![JsonValue::Object(loc)]);
                        }
                    }
                }
            }
        }
    }
    let Some(token) = token_at(&doc.text, line, ch) else {
        return JsonValue::Array(Vec::new());
    };
    if !doc.symbol_spans.is_empty() {
        let mut locs = Vec::new();
        for kind in [
            "entity",
            "principal",
            "refinement",
            "policy",
            "store",
            "stream",
            "stitch",
            "seam",
            "contract",
            "record",
            "adt",
            "def",
            "relation",
            "system",
        ] {
            let key = format!("{kind}:{token}");
            if let Some((mod_key, span)) = doc.symbol_spans.get(&key) {
                let target_uri = doc
                    .module_disk_paths
                    .get(mod_key)
                    .map(|p| path_to_uri(p))
                    .unwrap_or_else(|| doc.uri.clone());
                locs.push(location(&target_uri, *span));
            }
        }
        if !locs.is_empty() {
            return JsonValue::Array(locs);
        }
    }
    let Some(ref prog) = doc.program else {
        return JsonValue::Array(Vec::new());
    };
    let mut locs = Vec::new();
    for sys in &prog.systems {
        if sys.name == token {
            locs.push(location(&doc.uri, sys.span));
        }
        for pr in &sys.principals {
            if pr.name == token {
                locs.push(location(&doc.uri, pr.span));
            }
        }
        for rf in &sys.refinements {
            if rf.name == token {
                locs.push(location(&doc.uri, rf.span));
            }
        }
        for ent in &sys.entities {
            if ent.name == token {
                locs.push(location(&doc.uri, ent.span));
            }
        }
        for st in &sys.stores {
            if st.name == token {
                locs.push(location(&doc.uri, st.span));
            }
        }
        for sm in &sys.streams {
            if sm.name == token {
                locs.push(location(&doc.uri, sm.span));
            }
        }
        for sx in &sys.stitches {
            if sx.name == token {
                locs.push(location(&doc.uri, sx.span));
            }
        }
        for se in &sys.seams {
            if se.name == token {
                locs.push(location(&doc.uri, se.span));
            }
        }
        for con in &sys.contracts {
            if con.name == token {
                locs.push(location(&doc.uri, con.span));
            }
        }
    }
    JsonValue::Array(locs)
}

fn location(uri: &str, span: Span) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("uri".to_string(), JsonValue::Str(uri.to_string()));
    m.insert("range".to_string(), span_to_range(span));
    JsonValue::Object(m)
}

fn doc_symbols(doc: &DocState) -> JsonValue {
    let Some(prog) = doc.own_program.as_ref().or(doc.program.as_ref()) else {
        return JsonValue::Array(Vec::new());
    };
    let mut out = Vec::new();
    for sys in &prog.systems {
        let mut children = Vec::new();
        for ent in &sys.entities {
            children.push(symbol_item(&ent.name, "entity", 5, ent.span, Vec::new()));
        }
        for st in &sys.stores {
            children.push(symbol_item(&st.name, "store", 13, st.span, Vec::new()));
        }
        for sm in &sys.streams {
            children.push(symbol_item(&sm.name, "stream", 13, sm.span, Vec::new()));
        }
        for sx in &sys.stitches {
            children.push(symbol_item(&sx.name, "stitch", 10, sx.span, Vec::new()));
        }
        for se in &sys.seams {
            children.push(symbol_item(&se.name, "seam", 12, se.span, Vec::new()));
        }
        for con in &sys.contracts {
            children.push(symbol_item(&con.name, "contract", 6, con.span, Vec::new()));
        }
        out.push(symbol_item(&sys.name, "system", 2, sys.span, children));
    }
    JsonValue::Array(out)
}

fn symbol_item(name: &str, detail: &str, kind: i128, span: Span, children: Vec<JsonValue>) -> JsonValue {
    let r = span_to_range(span);
    let mut m = BTreeMap::new();
    m.insert("name".to_string(), JsonValue::Str(name.to_string()));
    m.insert("detail".to_string(), JsonValue::Str(detail.to_string()));
    m.insert("kind".to_string(), JsonValue::Int(kind));
    m.insert("range".to_string(), r.clone());
    m.insert("selectionRange".to_string(), r);
    if !children.is_empty() {
        m.insert("children".to_string(), JsonValue::Array(children));
    }
    JsonValue::Object(m)
}

fn completions(doc: &DocState) -> JsonValue {
    let keywords = [
        "system", "dof", "entity", "invariant", "store", "contract", "guarantee",
        "require", "ensure", "workflow", "surface", "view", "fabric", "forge",
        "import", "Atomic", "Idempotent", "ReadOnly", "Relational", "UUID",
        "Quantity", "Int", "String", "Text", "error", "guard", "uses",
        "default", "retry_policy", "cron", "screen", "when",
    ];
    let mut items = Vec::new();
    for kw in keywords {
        let mut m = BTreeMap::new();
        m.insert("label".to_string(), JsonValue::Str(kw.to_string()));
        m.insert("kind".to_string(), JsonValue::Int(14));
        m.insert("detail".to_string(), JsonValue::Str("Loom keyword".to_string()));
        items.push(JsonValue::Object(m));
    }
    if let Some(ref prog) = doc.program {
        for sys in &prog.systems {
            for ent in &sys.entities {
                let mut m = BTreeMap::new();
                m.insert("label".to_string(), JsonValue::Str(ent.name.clone()));
                m.insert("kind".to_string(), JsonValue::Int(7));
                items.push(JsonValue::Object(m));
            }
            for con in &sys.contracts {
                let mut m = BTreeMap::new();
                m.insert("label".to_string(), JsonValue::Str(con.name.clone()));
                m.insert("kind".to_string(), JsonValue::Int(2));
                items.push(JsonValue::Object(m));
            }
        }
    }
    JsonValue::Array(items)
}

fn read_lsp_message<R: BufRead>(reader: &mut R) -> io::Result<Option<JsonValue>> {
    let mut content_length: Option<usize> = None;
    loop {
        let mut line = String::new();
        let n = reader.read_line(&mut line)?;
        if n == 0 {
            return Ok(None);
        }
        let trimmed = line.trim();
        if trimmed.is_empty() {
            break;
        }
        if let Some((k, v)) = trimmed.split_once(':') {
            if k.trim().eq_ignore_ascii_case("content-length") {
                content_length = v.trim().parse().ok();
            }
        }
    }
    let len = match content_length {
        Some(l) => l,
        None => return Ok(None),
    };
    let mut buf = vec![0u8; len];
    reader.read_exact(&mut buf)?;
    let s = String::from_utf8(buf).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
    let val = parse_json(&s).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))?;
    Ok(Some(val))
}

fn write_lsp_message<W: Write>(writer: &mut W, payload: &JsonValue) -> io::Result<()> {
    let body = to_canonical_json(payload);
    write!(writer, "Content-Length: {}\r\n\r\n{}", body.len(), body)?;
    writer.flush()
}

fn send_response<W: Write>(writer: &mut W, id: JsonValue, result: JsonValue) -> io::Result<()> {
    let mut m = BTreeMap::new();
    m.insert("jsonrpc".to_string(), JsonValue::Str("2.0".to_string()));
    m.insert("id".to_string(), id);
    m.insert("result".to_string(), result);
    write_lsp_message(writer, &JsonValue::Object(m))
}

fn send_diagnostics<W: Write>(writer: &mut W, uri: &str, diags: Vec<JsonValue>) -> io::Result<()> {
    let mut p = BTreeMap::new();
    p.insert("uri".to_string(), JsonValue::Str(uri.to_string()));
    p.insert("diagnostics".to_string(), JsonValue::Array(diags));
    let mut m = BTreeMap::new();
    m.insert("jsonrpc".to_string(), JsonValue::Str("2.0".to_string()));
    m.insert(
        "method".to_string(),
        JsonValue::Str("textDocument/publishDiagnostics".to_string()),
    );
    m.insert("params".to_string(), JsonValue::Object(p));
    write_lsp_message(writer, &JsonValue::Object(m))
}

fn refresh_importing_docs<W: Write>(
    changed_uri: &str,
    docs: &mut BTreeMap<String, DocState>,
    writer: &mut W,
) {
    let dependents: Vec<(String, String)> = docs
        .iter()
        .filter(|(u, d)| {
            u.as_str() != changed_uri
                && d.own_program
                    .as_ref()
                    .is_some_and(|p| !p.imports.is_empty())
        })
        .map(|(u, d)| (u.clone(), d.text.clone()))
        .collect();
    for (dep_uri, dep_text) in dependents {
        let st = analyze(&dep_uri, &dep_text, docs);
        let diags = st.diagnostics.clone();
        docs.insert(dep_uri.clone(), st);
        let _ = send_diagnostics(writer, &dep_uri, diags);
    }
}

pub fn run_stdio_lsp() -> i32 {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut reader = BufReader::new(stdin.lock());
    let mut writer = BufWriter::new(stdout.lock());
    let mut docs: BTreeMap<String, DocState> = BTreeMap::new();
    let mut shutdown = false;

    while let Ok(Some(msg)) = read_lsp_message(&mut reader) {
        let method = msg.get("method").and_then(JsonValue::as_str).unwrap_or("");
        let req_id = msg.get("id").cloned();
        let params = msg.get("params");

        match method {
            "initialize" => {
                let mut trig = BTreeMap::new();
                trig.insert(
                    "triggerCharacters".to_string(),
                    JsonValue::Array(vec![JsonValue::Str(".".to_string()), JsonValue::Str(":".to_string())]),
                );
                let mut caps = BTreeMap::new();
                caps.insert("textDocumentSync".to_string(), JsonValue::Int(1));
                caps.insert("hoverProvider".to_string(), JsonValue::Bool(true));
                caps.insert("definitionProvider".to_string(), JsonValue::Bool(true));
                caps.insert("documentSymbolProvider".to_string(), JsonValue::Bool(true));
                caps.insert("completionProvider".to_string(), JsonValue::Object(trig));

                let mut info = BTreeMap::new();
                info.insert("name".to_string(), JsonValue::Str("skylang-native-lsp".to_string()));
                info.insert("version".to_string(), JsonValue::Str(env!("CARGO_PKG_VERSION").to_string()));

                let mut res = BTreeMap::new();
                res.insert("capabilities".to_string(), JsonValue::Object(caps));
                res.insert("serverInfo".to_string(), JsonValue::Object(info));
                if let Some(id) = req_id {
                    let _ = send_response(&mut writer, id, JsonValue::Object(res));
                }
            }
            "initialized" => {}
            "shutdown" => {
                shutdown = true;
                if let Some(id) = req_id {
                    let _ = send_response(&mut writer, id, JsonValue::Null);
                }
            }
            "exit" => {
                return if shutdown { 0 } else { 1 };
            }
            "textDocument/didOpen" => {
                if let Some(td) = params.and_then(|p| p.get("textDocument")) {
                    let uri = td.get("uri").and_then(JsonValue::as_str).unwrap_or("");
                    let text = td.get("text").and_then(JsonValue::as_str).unwrap_or("");
                    if !uri.is_empty() {
                        let st = analyze(uri, text, &docs);
                        let diags = st.diagnostics.clone();
                        docs.insert(uri.to_string(), st);
                        let _ = send_diagnostics(&mut writer, uri, diags);
                        refresh_importing_docs(uri, &mut docs, &mut writer);
                    }
                }
            }
            "textDocument/didChange" => {
                let uri = params
                    .and_then(|p| p.get("textDocument"))
                    .and_then(|td| td.get("uri"))
                    .and_then(JsonValue::as_str)
                    .unwrap_or("");
                let text = params
                    .and_then(|p| p.get("contentChanges"))
                    .and_then(JsonValue::as_array)
                    .and_then(|arr| arr.last())
                    .and_then(|c| c.get("text"))
                    .and_then(JsonValue::as_str);
                if !uri.is_empty() {
                    if let Some(t) = text {
                        let st = analyze(uri, t, &docs);
                        let diags = st.diagnostics.clone();
                        docs.insert(uri.to_string(), st);
                        let _ = send_diagnostics(&mut writer, uri, diags);
                        refresh_importing_docs(uri, &mut docs, &mut writer);
                    }
                }
            }
            "textDocument/didClose" => {
                if let Some(uri) = params
                    .and_then(|p| p.get("textDocument"))
                    .and_then(|td| td.get("uri"))
                    .and_then(JsonValue::as_str)
                {
                    docs.remove(uri);
                    let _ = send_diagnostics(&mut writer, uri, Vec::new());
                    refresh_importing_docs(uri, &mut docs, &mut writer);
                }
            }
            "textDocument/hover" => {
                let uri = params.and_then(|p| p.get("textDocument")).and_then(|t| t.get("uri")).and_then(JsonValue::as_str).unwrap_or("");
                let line = params.and_then(|p| p.get("position")).and_then(|p| p.get("line")).and_then(JsonValue::as_i128).unwrap_or(0) as usize;
                let ch = params.and_then(|p| p.get("position")).and_then(|p| p.get("character")).and_then(JsonValue::as_i128).unwrap_or(0) as usize;
                let res = docs.get(uri).map(|d| hover_at(d, line, ch)).unwrap_or(JsonValue::Null);
                if let Some(id) = req_id {
                    let _ = send_response(&mut writer, id, res);
                }
            }
            "textDocument/definition" => {
                let uri = params.and_then(|p| p.get("textDocument")).and_then(|t| t.get("uri")).and_then(JsonValue::as_str).unwrap_or("");
                let line = params.and_then(|p| p.get("position")).and_then(|p| p.get("line")).and_then(JsonValue::as_i128).unwrap_or(0) as usize;
                let ch = params.and_then(|p| p.get("position")).and_then(|p| p.get("character")).and_then(JsonValue::as_i128).unwrap_or(0) as usize;
                let res = docs.get(uri).map(|d| definition_at(d, line, ch)).unwrap_or_else(|| JsonValue::Array(Vec::new()));
                if let Some(id) = req_id {
                    let _ = send_response(&mut writer, id, res);
                }
            }
            "textDocument/documentSymbol" => {
                let uri = params.and_then(|p| p.get("textDocument")).and_then(|t| t.get("uri")).and_then(JsonValue::as_str).unwrap_or("");
                let res = docs.get(uri).map(doc_symbols).unwrap_or_else(|| JsonValue::Array(Vec::new()));
                if let Some(id) = req_id {
                    let _ = send_response(&mut writer, id, res);
                }
            }
            "textDocument/completion" => {
                let uri = params.and_then(|p| p.get("textDocument")).and_then(|t| t.get("uri")).and_then(JsonValue::as_str).unwrap_or("");
                let res = docs.get(uri).map(completions).unwrap_or_else(|| JsonValue::Array(Vec::new()));
                if let Some(id) = req_id {
                    let _ = send_response(&mut writer, id, res);
                }
            }
            _ => {
                if let Some(id) = req_id {
                    let _ = send_response(&mut writer, id, JsonValue::Null);
                }
            }
        }
    }
    0
}
