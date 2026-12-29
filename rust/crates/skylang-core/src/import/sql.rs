//! Zero-dependency Wasm-safe PostgreSQL DDL importer (`skylang import sql`).

use std::collections::BTreeMap;

use super::{
    finalize_import, is_tenant_or_owner_field, normalize_enum_variant, sanitize_field_name,
    singularize, to_pascal_case, ImportResult, ImportedEntity, ImportedField, LiftTask,
};

fn match_dollar_tag(chars: &[char], idx: usize) -> Option<String> {
    if chars.get(idx) != Some(&'$') {
        return None;
    }
    let mut j = idx + 1;
    if j < chars.len() && chars[j] == '$' {
        return Some("$$".to_string());
    }
    if j >= chars.len() || !(chars[j].is_ascii_alphabetic() || chars[j] == '_') {
        return None;
    }
    j += 1;
    while j < chars.len() && (chars[j].is_ascii_alphanumeric() || chars[j] == '_') {
        j += 1;
    }
    if j < chars.len() && chars[j] == '$' {
        Some(chars[idx..=j].iter().collect())
    } else {
        None
    }
}

fn strip_sql_comments(input: &str) -> String {
    let chars: Vec<char> = input.chars().collect();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    let mut in_str = false;
    let mut dollar_tag: Option<String> = None;
    while i < chars.len() {
        if let Some(ref tag) = dollar_tag {
            let tlen = tag.len();
            if i + tlen <= chars.len() && chars[i..i + tlen].iter().collect::<String>() == *tag {
                out.push_str(tag);
                i += tlen;
                dollar_tag = None;
                continue;
            }
            out.push(chars[i]);
            i += 1;
            continue;
        }
        let c = chars[i];
        if in_str {
            out.push(c);
            if c == '\'' {
                if i + 1 < chars.len() && chars[i + 1] == '\'' {
                    out.push('\'');
                    i += 2;
                    continue;
                }
                in_str = false;
            }
            i += 1;
            continue;
        }
        if c == '\'' {
            in_str = true;
            out.push(c);
            i += 1;
            continue;
        }
        if let Some(tag) = match_dollar_tag(&chars, i) {
            out.push_str(&tag);
            i += tag.len();
            dollar_tag = Some(tag);
            continue;
        }
        if c == '-' && i + 1 < chars.len() && chars[i + 1] == '-' {
            while i < chars.len() && chars[i] != '\n' {
                i += 1;
            }
            continue;
        }
        if c == '/' && i + 1 < chars.len() && chars[i + 1] == '*' {
            i += 2;
            while i + 1 < chars.len() && !(chars[i] == '*' && chars[i + 1] == '/') {
                i += 1;
            }
            i = (i + 2).min(chars.len());
            out.push(' ');
            continue;
        }
        out.push(c);
        i += 1;
    }
    out
}

fn split_sql_statements(src: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut in_str = false;
    let mut dollar_tag: Option<String> = None;
    let chars: Vec<char> = src.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        if let Some(ref tag) = dollar_tag {
            let tlen = tag.len();
            if i + tlen <= chars.len() && chars[i..i + tlen].iter().collect::<String>() == *tag {
                cur.push_str(tag);
                i += tlen;
                dollar_tag = None;
                continue;
            }
            cur.push(chars[i]);
            i += 1;
            continue;
        }
        let c = chars[i];
        if in_str {
            cur.push(c);
            if c == '\'' {
                if i + 1 < chars.len() && chars[i + 1] == '\'' {
                    cur.push('\'');
                    i += 2;
                    continue;
                }
                in_str = false;
            }
            i += 1;
            continue;
        }
        if c == '\'' {
            in_str = true;
            cur.push(c);
            i += 1;
            continue;
        }
        if let Some(tag) = match_dollar_tag(&chars, i) {
            cur.push_str(&tag);
            i += tag.len();
            dollar_tag = Some(tag);
            continue;
        }
        if c == ';' {
            let trimmed = cur.trim().to_string();
            if !trimmed.is_empty() {
                out.push(trimmed);
            }
            cur.clear();
            i += 1;
            continue;
        }
        cur.push(c);
        i += 1;
    }
    let tail = cur.trim().to_string();
    if !tail.is_empty() {
        out.push(tail);
    }
    out
}

fn split_top_level_commas(body: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut depth = 0usize;
    let mut in_str = false;
    let chars: Vec<char> = body.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        if in_str {
            cur.push(c);
            if c == '\'' {
                if i + 1 < chars.len() && chars[i + 1] == '\'' {
                    cur.push('\'');
                    i += 2;
                    continue;
                }
                in_str = false;
            }
            i += 1;
            continue;
        }
        match c {
            '\'' => {
                in_str = true;
                cur.push(c);
            }
            '(' => {
                depth += 1;
                cur.push(c);
            }
            ')' => {
                depth = depth.saturating_sub(1);
                cur.push(c);
            }
            ',' if depth == 0 => {
                let t = cur.trim().to_string();
                if !t.is_empty() {
                    out.push(t);
                }
                cur.clear();
            }
            _ => cur.push(c),
        }
        i += 1;
    }
    let tail = cur.trim().to_string();
    if !tail.is_empty() {
        out.push(tail);
    }
    out
}

fn extract_balanced_parens(s: &str, open_idx: usize) -> Option<(String, usize)> {
    let chars: Vec<char> = s.chars().collect();
    if open_idx >= chars.len() || chars[open_idx] != '(' {
        return None;
    }
    let mut depth = 0usize;
    let mut in_str = false;
    let mut i = open_idx;
    while i < chars.len() {
        let c = chars[i];
        if in_str {
            if c == '\'' {
                if i + 1 < chars.len() && chars[i + 1] == '\'' {
                    i += 2;
                    continue;
                }
                in_str = false;
            }
            i += 1;
            continue;
        }
        if c == '\'' {
            in_str = true;
        } else if c == '(' {
            depth += 1;
        } else if c == ')' {
            depth -= 1;
            if depth == 0 {
                let inner: String = chars[open_idx + 1..i].iter().collect();
                return Some((inner, i));
            }
        }
        i += 1;
    }
    None
}

fn unquote_ident(raw: &str) -> String {
    let last = raw.trim().rsplit('.').next().unwrap_or(raw).trim();
    last.trim_matches('"').trim_matches('`').to_string()
}

fn extract_quoted_literals(s: &str) -> Vec<String> {
    let mut vals = Vec::new();
    let chars: Vec<char> = s.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        if chars[i] == '\'' {
            i += 1;
            let mut cur = String::new();
            while i < chars.len() {
                if chars[i] == '\'' {
                    if i + 1 < chars.len() && chars[i + 1] == '\'' {
                        cur.push('\'');
                        i += 2;
                        continue;
                    }
                    i += 1;
                    break;
                }
                cur.push(chars[i]);
                i += 1;
            }
            vals.push(cur);
        } else {
            i += 1;
        }
    }
    vals
}

fn parse_create_type_enum(stmt: &str) -> Option<(String, Vec<String>)> {
    let upper = stmt.to_ascii_uppercase();
    if !upper.starts_with("CREATE TYPE ") {
        return None;
    }
    let enum_pos = upper.find(" AS ENUM")?;
    let raw_name = stmt["CREATE TYPE ".len()..enum_pos].trim();
    let name = unquote_ident(raw_name).to_ascii_lowercase();
    let rest = &stmt[enum_pos..];
    let open = rest.find('(')?;
    let (inner, _) = extract_balanced_parens(rest, open)?;
    let variants: Vec<String> = extract_quoted_literals(&inner)
        .into_iter()
        .map(|v| normalize_enum_variant(&v))
        .collect();
    if name.is_empty() || variants.is_empty() {
        return None;
    }
    Some((name, variants))
}

fn map_sql_type(
    raw_type: &str,
    enums: &BTreeMap<String, Vec<String>>,
) -> (String, Vec<String>, bool) {
    let clean = raw_type.trim();
    let lower = clean.to_ascii_lowercase();
    let base = lower
        .split('(')
        .next()
        .unwrap_or(&lower)
        .trim()
        .to_string();
    let schema_stripped = base.rsplit('.').next().unwrap_or(&base).trim().to_string();

    if let Some(vars) = enums.get(&schema_stripped) {
        return (format!("Enum({})", vars.join(", ")), vars.clone(), false);
    }
    match schema_stripped.as_str() {
        "uuid" => ("UUID".to_string(), Vec::new(), false),
        "int" | "int2" | "int4" | "integer" | "smallint" | "serial" | "smallserial" => {
            ("Int".to_string(), Vec::new(), false)
        }
        "bigint" | "int8" | "bigserial" => ("Quantity".to_string(), Vec::new(), false),
        "numeric" | "decimal" | "money" => ("Currency(USD)".to_string(), Vec::new(), false),
        "real" | "float" | "float4" | "float8" | "double" | "double precision" => {
            ("Quantity".to_string(), Vec::new(), true)
        }
        "bool" | "boolean" => ("Bool".to_string(), Vec::new(), false),
        "text" => ("Text".to_string(), Vec::new(), false),
        "varchar" | "char" | "character" | "character varying" | "citext" => {
            ("String".to_string(), Vec::new(), false)
        }
        "timestamp" | "timestamptz" | "date" => ("Timestamp".to_string(), Vec::new(), false),
        "json" | "jsonb" | "bytea" => ("Text".to_string(), Vec::new(), true),
        _ => ("String".to_string(), Vec::new(), true),
    }
}

fn strip_matching_outer_parens(s: &str) -> &str {
    let mut cur = s.trim();
    loop {
        if !(cur.starts_with('(') && cur.ends_with(')')) {
            break;
        }
        let bytes = cur.as_bytes();
        let mut depth = 0usize;
        let mut in_str = false;
        let mut matches_outer = true;
        let mut i = 0usize;
        while i < bytes.len() {
            let b = bytes[i];
            if in_str {
                if b == b'\'' {
                    if i + 1 < bytes.len() && bytes[i + 1] == b'\'' {
                        i += 2;
                        continue;
                    }
                    in_str = false;
                }
                i += 1;
                continue;
            }
            if b == b'\'' {
                in_str = true;
            } else if b == b'(' {
                depth += 1;
            } else if b == b')' {
                depth = depth.saturating_sub(1);
                if depth == 0 && i + 1 < bytes.len() {
                    matches_outer = false;
                    break;
                }
            }
            i += 1;
        }
        if matches_outer && depth == 0 {
            cur = cur[1..cur.len() - 1].trim();
        } else {
            break;
        }
    }
    cur
}

fn try_parse_in_enum_check(check_body: &str) -> Option<(String, Vec<String>)> {
    let trimmed = strip_matching_outer_parens(check_body);
    let upper = trimmed.to_ascii_uppercase();
    let in_pos = upper.find(" IN ")?;
    let col = unquote_ident(&trimmed[..in_pos]);
    if col.is_empty() || col.contains(' ') {
        return None;
    }
    let after = trimmed[in_pos + 4..].trim();
    let open = after.find('(')?;
    let (inner, _) = extract_balanced_parens(after, open)?;
    let vals: Vec<String> = extract_quoted_literals(&inner)
        .into_iter()
        .map(|v| normalize_enum_variant(&v))
        .collect();
    if vals.is_empty() {
        return None;
    }
    Some((sanitize_field_name(&col), vals))
}

fn try_lift_simple_check(
    check_body: &str,
    col_map: &BTreeMap<String, String>,
) -> Option<String> {
    let trimmed = check_body.trim();
    let upper = trimmed.to_ascii_uppercase();
    // Handle `col BETWEEN lo AND hi` -> `col >= lo && col <= hi`.
    if let Some(bpos) = upper.find(" BETWEEN ") {
        let lhs_raw = unquote_ident(trimmed[..bpos].trim().trim_matches(|c| c == '(' || c == ')'));
        if let Some(field) = col_map.get(&lhs_raw.to_ascii_lowercase()) {
            let rhs = trimmed[bpos + " BETWEEN ".len()..].trim().trim_end_matches(')').trim();
            let rup = rhs.to_ascii_uppercase();
            if let Some(apos) = rup.find(" AND ") {
                let lo = rhs[..apos].trim();
                let hi = rhs[apos + " AND ".len()..].trim();
                if lo.parse::<i64>().is_ok() && hi.parse::<i64>().is_ok() {
                    return Some(format!("{field} >= {lo} && {field} <= {hi}"));
                }
            }
        }
        return None;
    }
    // Reject function calls, subqueries, regexes, casts, IS NULL, LIKE, IN.
    for banned in [
        "SELECT ", "EXISTS", "LENGTH(", "CHAR_LENGTH(", "LOWER(", "UPPER(", "COALESCE(",
        "REGEX", "~", "::", "LIKE ", "ILIKE ", "BETWEEN ", " IN ", "CASE ", "WHEN ",
    ] {
        if upper.contains(banned) {
            return None;
        }
    }
    if trimmed.contains('\'') {
        return None;
    }
    // Tokenize into simple words, numbers, and operators.
    let chars: Vec<char> = trimmed.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    let mut saw_col = false;
    while i < chars.len() {
        let c = chars[i];
        if c.is_whitespace() {
            i += 1;
            continue;
        }
        if c == '(' || c == ')' {
            out.push(c.to_string());
            i += 1;
            continue;
        }
        if i + 1 < chars.len() {
            let two: String = chars[i..i + 2].iter().collect();
            match two.as_str() {
                ">=" | "<=" | "!=" => {
                    out.push(two);
                    i += 2;
                    continue;
                }
                "<>" => {
                    out.push("!=".to_string());
                    i += 2;
                    continue;
                }
                _ => {}
            }
        }
        if matches!(c, '>' | '<' | '+' | '-' | '*' | '/') {
            out.push(c.to_string());
            i += 1;
            continue;
        }
        if c == '=' {
            out.push("==".to_string());
            i += 1;
            continue;
        }
        if c.is_ascii_digit() {
            let start = i;
            i += 1;
            while i < chars.len() && (chars[i].is_ascii_digit() || chars[i] == '.') {
                i += 1;
            }
            out.push(chars[start..i].iter().collect());
            continue;
        }
        if c.is_ascii_alphabetic() || c == '_' || c == '"' {
            let quoted = c == '"';
            let start = if quoted { i + 1 } else { i };
            i = start;
            while i < chars.len()
                && (if quoted {
                    chars[i] != '"'
                } else {
                    chars[i].is_ascii_alphanumeric() || chars[i] == '_'
                })
            {
                i += 1;
            }
            let word: String = chars[start..i].iter().collect();
            if quoted && i < chars.len() {
                i += 1;
            }
            let wup = word.to_ascii_uppercase();
            if wup == "AND" {
                out.push("&&".to_string());
            } else if wup == "OR" {
                out.push("||".to_string());
            } else if let Some(field_name) = col_map.get(&word.to_ascii_lowercase()) {
                saw_col = true;
                out.push(field_name.clone());
            } else {
                return None;
            }
            continue;
        }
        return None;
    }
    if !saw_col || out.is_empty() {
        return None;
    }
    let rendered = out.join(" ");
    // Clean redundant outer parens.
    Some(rendered.replace("( ", "(").replace(" )", ")"))
}

fn find_keyword_paren(s: &str, keyword: &str) -> Option<(String, usize)> {
    let upper = s.to_ascii_uppercase();
    let kw_upper = keyword.to_ascii_uppercase();
    let ub = upper.as_bytes();
    let mut start = 0usize;
    while let Some(rel) = upper[start..].find(&kw_upper) {
        let pos = start + rel;
        let end = pos + kw_upper.len();
        let before_ok = pos == 0
            || !(ub[pos - 1].is_ascii_alphanumeric() || ub[pos - 1] == b'_');
        let after_ok = end == ub.len()
            || !(ub[end].is_ascii_alphanumeric() || ub[end] == b'_');
        if before_ok && after_ok {
            let rest = &s[end..];
            let ws = rest.len() - rest.trim_start().len();
            let open = end + ws;
            if open < s.len() && s.as_bytes()[open] == b'(' {
                return extract_balanced_parens(s, open);
            }
        }
        start = pos + 1;
    }
    None
}

fn find_references_table(s: &str) -> Option<String> {
    let upper = s.to_ascii_uppercase();
    let pos = upper.find("REFERENCES ")?;
    let after = s[pos + "REFERENCES ".len()..].trim_start();
    let end = after
        .find(|c: char| c.is_whitespace() || c == '(' || c == ',')
        .unwrap_or(after.len());
    let tbl = unquote_ident(&after[..end]);
    if tbl.is_empty() {
        None
    } else {
        Some(to_pascal_case(&singularize(&tbl)))
    }
}

fn parse_column_type_phrase(tokens: &[&str]) -> (String, usize) {
    if tokens.is_empty() {
        return (String::new(), 0);
    }
    let first_up = tokens[0].to_ascii_uppercase();
    if first_up == "CHARACTER" && tokens.len() > 1 && tokens[1].eq_ignore_ascii_case("VARYING") {
        return (format!("{} {}", tokens[0], tokens[1]), 2);
    }
    if first_up == "DOUBLE" && tokens.len() > 1 && tokens[1].eq_ignore_ascii_case("PRECISION") {
        return (format!("{} {}", tokens[0], tokens[1]), 2);
    }
    if first_up == "TIMESTAMP"
        && tokens.len() > 2
        && tokens[1].eq_ignore_ascii_case("WITH")
        && tokens[2].eq_ignore_ascii_case("TIME")
    {
        return ("timestamptz".to_string(), 4.min(tokens.len()));
    }
    (tokens[0].to_string(), 1)
}

fn parse_index_target_and_cols(stmt: &str, upper: &str) -> Option<(String, Vec<String>)> {
    let on_pos = upper.find(" ON ")?;
    let mut after_on = stmt[on_pos + 4..].trim_start();
    let aup = after_on.to_ascii_uppercase();
    if aup.starts_with("ONLY ") {
        after_on = after_on[5..].trim_start();
    }
    let paren_pos = after_on.find('(')?;
    let before_paren = after_on[..paren_pos].trim();
    // Strip optional `USING <method>` before column list.
    let tbl_part = if let Some(upos) = before_paren.to_ascii_uppercase().find(" USING ") {
        before_paren[..upos].trim()
    } else {
        before_paren
    };
    let tbl = unquote_ident(tbl_part).to_ascii_lowercase();
    let (cols_raw, _) = extract_balanced_parens(after_on, paren_pos)?;
    // Skip functional/expression indexes like `(lower(email))`.
    if cols_raw.contains('(') || cols_raw.contains(')') {
        return None;
    }
    let cols: Vec<String> = cols_raw
        .split(',')
        .map(|c| {
            let first = c.trim().split_whitespace().next().unwrap_or("");
            sanitize_field_name(&unquote_ident(first))
        })
        .filter(|c| !c.is_empty())
        .collect();
    if tbl.is_empty() || cols.is_empty() {
        None
    } else {
        Some((tbl, cols))
    }
}

fn parse_table_fk(item: &str) -> Option<(String, String)> {
    let upper = item.to_ascii_uppercase();
    let fk_pos = upper.find("FOREIGN KEY")?;
    let (fk_cols, _) = find_keyword_paren(&item[fk_pos..], "FOREIGN KEY")?;
    let first_col = fk_cols.split(',').next()?.trim();
    let col_name = sanitize_field_name(&unquote_ident(first_col));
    let target = find_references_table(&item[fk_pos..])?;
    if col_name.is_empty() {
        None
    } else {
        Some((col_name, target))
    }
}

/// Extract entities, inferred checks, and lift tasks from PostgreSQL DDL (Wasm-safe).
pub(crate) fn extract_sql_entities(
    source: &str,
) -> Result<(Vec<ImportedEntity>, bool, Vec<LiftTask>, Vec<String>), String> {
    let stripped = strip_sql_comments(source);
    let stmts = split_sql_statements(&stripped);
    let mut enums: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut entities: Vec<ImportedEntity> = Vec::new();
    let mut entity_idx: BTreeMap<String, usize> = BTreeMap::new();
    let mut extra_tasks: Vec<LiftTask> = Vec::new();
    let mut warnings: Vec<String> = Vec::new();
    let mut pending_indexes: Vec<(String, bool, Vec<String>)> = Vec::new();
    let mut pending_checks: Vec<(usize, String, String)> = Vec::new();
    let mut pending_fks: Vec<(usize, String, String)> = Vec::new();

    for stmt in &stmts {
        let upper = stmt.to_ascii_uppercase();
        if let Some((ename, variants)) = parse_create_type_enum(stmt) {
            enums.insert(ename, variants);
            continue;
        }
        if upper.starts_with("CREATE INDEX ") || upper.starts_with("CREATE UNIQUE INDEX ") {
            let is_unique = upper.starts_with("CREATE UNIQUE INDEX ");
            if let Some((tbl, cols)) = parse_index_target_and_cols(stmt, &upper) {
                pending_indexes.push((tbl, is_unique, cols));
            }
            continue;
        }
        if upper.starts_with("ALTER TABLE ") {
            let mut rest = stmt["ALTER TABLE ".len()..].trim();
            if rest.to_ascii_uppercase().starts_with("IF EXISTS ") {
                rest = rest["IF EXISTS ".len()..].trim();
            }
            if rest.to_ascii_uppercase().starts_with("ONLY ") {
                rest = rest["ONLY ".len()..].trim();
            }
            let tbl_end = rest.find(char::is_whitespace).unwrap_or(rest.len());
            let tbl = unquote_ident(&rest[..tbl_end]).to_ascii_lowercase();
            let Some(&eidx) = entity_idx.get(&tbl) else {
                continue;
            };
            let actions_raw = rest[tbl_end..].trim();
            for action in split_top_level_commas(actions_raw) {
                let aup = action.to_ascii_uppercase();
                if aup.starts_with("ADD CONSTRAINT ") || aup.starts_with("ADD CHECK") || aup.starts_with("ADD UNIQUE") || aup.starts_with("ADD FOREIGN KEY") {
                    if let Some((col, target)) = parse_table_fk(&action) {
                        pending_fks.push((eidx, col, target));
                    } else if let Some((chk, _)) = find_keyword_paren(&action, "CHECK") {
                        let cname = if aup.starts_with("ADD CONSTRAINT ") {
                            action.split_whitespace().nth(2).map(unquote_ident).unwrap_or_else(|| "alterCheck".to_string())
                        } else {
                            "alterCheck".to_string()
                        };
                        pending_checks.push((eidx, cname, chk));
                    } else if let Some((uq_cols, _)) = find_keyword_paren(&action, "UNIQUE") {
                        let cols: Vec<String> = uq_cols
                            .split(',')
                            .map(|c| sanitize_field_name(&unquote_ident(c)))
                            .filter(|c| !c.is_empty())
                            .collect();
                        if !cols.is_empty() && !entities[eidx].uniques.contains(&cols) {
                            entities[eidx].uniques.push(cols);
                        }
                    }
                    continue;
                }
                if aup.starts_with("DROP COLUMN ") || aup.starts_with("DROP ") {
                    let mut drest = action.split_whitespace().skip(1).collect::<Vec<_>>();
                    if drest.first().map(|s| s.eq_ignore_ascii_case("COLUMN")).unwrap_or(false) {
                        drest.remove(0);
                    }
                    if drest.len() >= 2 && drest[0].eq_ignore_ascii_case("IF") && drest[1].eq_ignore_ascii_case("EXISTS") {
                        drest.drain(0..2);
                    }
                    if let Some(col_tok) = drest.first() {
                        let col_name = sanitize_field_name(&unquote_ident(col_tok));
                        if col_name != "id" {
                            entities[eidx].fields.retain(|f| f.name != col_name);
                        }
                    }
                    continue;
                }
                if aup.starts_with("ALTER COLUMN ") || aup.starts_with("ALTER ") {
                    let mut arest = action.split_whitespace().skip(1).collect::<Vec<_>>();
                    if arest.first().map(|s| s.eq_ignore_ascii_case("COLUMN")).unwrap_or(false) {
                        arest.remove(0);
                    }
                    if let Some(col_tok) = arest.first() {
                        let col_name = sanitize_field_name(&unquote_ident(col_tok));
                        if let Some(f) = entities[eidx].fields.iter_mut().find(|f| f.name == col_name) {
                            if aup.contains("SET NOT NULL") {
                                f.nullable = false;
                                if let Some(inner) = f.loom_type.strip_prefix("Optional<").and_then(|s| s.strip_suffix('>')) {
                                    f.loom_type = inner.to_string();
                                }
                            } else if aup.contains("DROP NOT NULL") {
                                f.nullable = true;
                                if !f.loom_type.starts_with("Optional<") {
                                    f.loom_type = format!("Optional<{}>", f.loom_type);
                                }
                            }
                        }
                    }
                    continue;
                }
                if aup.starts_with("ADD ") {
                    let mut tokens: Vec<&str> = action.split_whitespace().skip(1).collect();
                    if tokens.first().map(|s| s.eq_ignore_ascii_case("COLUMN")).unwrap_or(false) {
                        tokens.remove(0);
                    }
                    if tokens.len() >= 3
                        && tokens[0].eq_ignore_ascii_case("IF")
                        && tokens[1].eq_ignore_ascii_case("NOT")
                        && tokens[2].eq_ignore_ascii_case("EXISTS")
                    {
                        tokens.drain(0..3);
                    }
                    if tokens.len() < 2 {
                        continue;
                    }
                    let field_name = sanitize_field_name(&unquote_ident(tokens[0]));
                    if entities[eidx].fields.iter().any(|f| f.name == field_name) {
                        continue;
                    }
                    let (raw_ty, consumed) = parse_column_type_phrase(&tokens[1..]);
                    let col_rest = tokens[1 + consumed..].join(" ");
                    let col_rest_up = col_rest.to_ascii_uppercase();
                    let is_not_null = col_rest_up.contains("NOT NULL");
                    let fk_target = find_references_table(&col_rest);
                    let (mut loom_ty, mut enum_vals, _) = map_sql_type(&raw_ty, &enums);
                    if let Some(ref target) = fk_target {
                        loom_ty = format!("Ref<{target}>");
                        enum_vals.clear();
                    }
                    if !is_not_null {
                        loom_ty = format!("Optional<{loom_ty}>");
                    }
                    if let Some((chk, _)) = find_keyword_paren(&col_rest, "CHECK") {
                        pending_checks.push((eidx, format!("{field_name}Check"), chk));
                    }
                    entities[eidx].fields.push(ImportedField {
                        name: field_name,
                        source_name: None,
                        loom_type: loom_ty,
                        original_type: raw_ty,
                        nullable: !is_not_null,
                        is_primary_key: false,
                        is_unique: col_rest_up.contains("UNIQUE"),
                        fk_target,
                        enum_values: enum_vals,
                    });
                }
            }
            continue;
        }
        if !upper.starts_with("CREATE TABLE ") {
            continue;
        }
        let open = match stmt.find('(') {
            Some(p) => p,
            None => continue,
        };
        let header = stmt["CREATE TABLE ".len()..open].trim();
        let header_clean = if header.to_ascii_uppercase().starts_with("IF NOT EXISTS ") {
            header["IF NOT EXISTS ".len()..].trim()
        } else {
            header
        };
        let raw_table = unquote_ident(header_clean);
        let tbl_key = raw_table.to_ascii_lowercase();
        if entity_idx.contains_key(&tbl_key) {
            warnings.push(format!("skipped duplicate CREATE TABLE for {raw_table}"));
            continue;
        }
        let entity_name = to_pascal_case(&singularize(&raw_table));
        let Some((body, _)) = extract_balanced_parens(stmt, open) else {
            continue;
        };

        let mut fields: Vec<ImportedField> = Vec::new();
        let mut uniques: Vec<Vec<String>> = Vec::new();
        let mut table_checks: Vec<(String, String)> = Vec::new();
        let mut table_fks: Vec<(String, String)> = Vec::new();
        let mut col_map: BTreeMap<String, String> = BTreeMap::new();
        let mut enum_overrides: BTreeMap<String, Vec<String>> = BTreeMap::new();

        for item in split_top_level_commas(&body) {
            let iup = item.to_ascii_uppercase();
            if iup.starts_with("PRIMARY KEY") {
                continue;
            }
            if iup.starts_with("FOREIGN KEY") {
                if let Some((col, target)) = parse_table_fk(&item) {
                    table_fks.push((col, target));
                }
                continue;
            }
            if iup.starts_with("CONSTRAINT ") {
                if let Some((col, target)) = parse_table_fk(&item) {
                    table_fks.push((col, target));
                    continue;
                }
                if let Some((uq_cols, _)) = find_keyword_paren(&item, "UNIQUE") {
                    let cols: Vec<String> = uq_cols
                        .split(',')
                        .map(|c| sanitize_field_name(&unquote_ident(c)))
                        .collect();
                    if !cols.is_empty() {
                        uniques.push(cols);
                    }
                    continue;
                }
                if let Some((chk, _)) = find_keyword_paren(&item, "CHECK") {
                    let cname = item
                        .split_whitespace()
                        .nth(1)
                        .map(unquote_ident)
                        .unwrap_or_else(|| "checkRule".to_string());
                    table_checks.push((cname, chk));
                    continue;
                }
                continue;
            }
            if iup.starts_with("UNIQUE") {
                if let Some((uq_cols, _)) = find_keyword_paren(&item, "UNIQUE") {
                    let cols: Vec<String> = uq_cols
                        .split(',')
                        .map(|c| sanitize_field_name(&unquote_ident(c)))
                        .collect();
                    if !cols.is_empty() {
                        uniques.push(cols);
                    }
                }
                continue;
            }
            if iup.starts_with("CHECK") {
                if let Some((chk, _)) = find_keyword_paren(&item, "CHECK") {
                    table_checks.push(("checkRule".to_string(), chk));
                }
                continue;
            }

            let tokens: Vec<&str> = item.split_whitespace().collect();
            if tokens.len() < 2 {
                continue;
            }
            let raw_col = unquote_ident(tokens[0]);
            let field_name = sanitize_field_name(&raw_col);
            if fields.iter().any(|f| f.name == field_name) {
                continue;
            }
            let (raw_ty, consumed) = parse_column_type_phrase(&tokens[1..]);
            let rest = tokens[1 + consumed..].join(" ");
            let rest_up = rest.to_ascii_uppercase();

            let is_pk = rest_up.contains("PRIMARY KEY");
            let is_not_null = rest_up.contains("NOT NULL") || is_pk;
            let is_unique = rest_up.contains("UNIQUE") && !is_pk;
            let fk_target = find_references_table(&rest);
            let (mut loom_ty, mut enum_vals, needs_refinement) = map_sql_type(&raw_ty, &enums);

            if let Some(ref target) = fk_target {
                loom_ty = format!("Ref<{target}>");
                enum_vals.clear();
            }
            if let Some((chk, _)) = find_keyword_paren(&rest, "CHECK") {
                if let Some((chk_col, vals)) = try_parse_in_enum_check(&chk) {
                    if chk_col == field_name {
                        loom_ty = format!("Enum({})", vals.join(", "));
                        enum_vals = vals;
                    } else {
                        enum_overrides.insert(chk_col, vals);
                    }
                } else {
                    table_checks.push((format!("{}Check", field_name), chk));
                }
            }
            let nullable = !is_not_null;
            if nullable {
                loom_ty = format!("Optional<{loom_ty}>");
            }
            if needs_refinement && fk_target.is_none() {
                extra_tasks.push(LiftTask {
                    id: String::new(),
                    category: "type_refinement".to_string(),
                    priority: "medium".to_string(),
                    target: format!("{entity_name}.{field_name}"),
                    reason: format!(
                        "SQL type `{raw_ty}` mapped conservatively to `{loom_ty}`; consider a tighter refinement or type."
                    ),
                    suggested_lx: format!("{field_name}: {loom_ty}"),
                });
            }
            if is_unique {
                uniques.push(vec![field_name.clone()]);
            }
            col_map.insert(raw_col.to_ascii_lowercase(), field_name.clone());
            fields.push(ImportedField {
                name: field_name,
                source_name: None,
                loom_type: loom_ty,
                original_type: raw_ty,
                nullable,
                is_primary_key: is_pk,
                is_unique,
                fk_target,
                enum_values: enum_vals,
            });
        }

        for (ecol, vals) in enum_overrides {
            if let Some(f) = fields.iter_mut().find(|f| f.name == ecol) {
                let base = format!("Enum({})", vals.join(", "));
                f.loom_type = if f.nullable {
                    format!("Optional<{base}>")
                } else {
                    base
                };
                f.enum_values = vals;
            }
        }

        let idx = entities.len();
        entity_idx.insert(tbl_key, idx);
        for (col, target) in table_fks {
            pending_fks.push((idx, col, target));
        }
        for (cname, chk) in table_checks {
            if let Some((ecol, vals)) = try_parse_in_enum_check(&chk) {
                if let Some(f) = fields.iter_mut().find(|f| f.name == ecol) {
                    let base = format!("Enum({})", vals.join(", "));
                    f.loom_type = if f.nullable {
                        format!("Optional<{base}>")
                    } else {
                        base
                    };
                    f.enum_values = vals;
                }
            } else {
                pending_checks.push((idx, cname, chk));
            }
        }

        entities.push(ImportedEntity {
            name: entity_name,
            source_name: raw_table,
            fields,
            invariants: Vec::new(),
            uniques,
            indexes: Vec::new(),
        });
    }

    if entities.is_empty() {
        return Err("no CREATE TABLE statements found in SQL input".to_string());
    }

    let known_entities: std::collections::BTreeSet<String> =
        entities.iter().map(|e| e.name.clone()).collect();

    for (eidx, col, target) in pending_fks {
        let ent_name = entities[eidx].name.clone();
        if let Some(f) = entities[eidx].fields.iter_mut().find(|f| f.name == col) {
            if known_entities.contains(&target) {
                let base = format!("Ref<{target}>");
                f.loom_type = if f.nullable {
                    format!("Optional<{base}>")
                } else {
                    base
                };
                f.fk_target = Some(target);
                f.enum_values.clear();
            } else {
                f.loom_type = if f.nullable {
                    "Optional<UUID>".to_string()
                } else {
                    "UUID".to_string()
                };
                f.fk_target = None;
                warnings.push(format!(
                    "external FK target `{target}` on {ent_name}.{} not declared in SQL bundle; normalized to UUID",
                    f.name
                ));
            }
        }
    }

    // Normalize inline FKs pointing to external tables not present in this SQL bundle.
    for ent in &mut entities {
        for f in &mut ent.fields {
            if let Some(target) = f.fk_target.clone() {
                if !known_entities.contains(&target) {
                    f.loom_type = if f.nullable {
                        "Optional<UUID>".to_string()
                    } else {
                        "UUID".to_string()
                    };
                    f.fk_target = None;
                    warnings.push(format!(
                        "external FK target `{target}` on {}.{} not declared in SQL bundle; normalized to UUID",
                        ent.name, f.name
                    ));
                }
            }
        }
    }

    // Lift simple CHECK constraints and enum IN checks; emit complex ones into lift_plan.
    for (eidx, cname, chk) in pending_checks {
        let ent = &mut entities[eidx];
        if let Some((ecol, vals)) = try_parse_in_enum_check(&chk) {
            if let Some(f) = ent.fields.iter_mut().find(|f| f.name == ecol) {
                let base = format!("Enum({})", vals.join(", "));
                f.loom_type = if f.nullable {
                    format!("Optional<{base}>")
                } else {
                    base
                };
                f.enum_values = vals;
                continue;
            }
        }
        let mut col_map = BTreeMap::new();
        for f in &ent.fields {
            col_map.insert(f.name.to_ascii_lowercase(), f.name.clone());
            let snake = super::split_ident_words(&f.name)
                .into_iter()
                .map(|w| w.to_ascii_lowercase())
                .collect::<Vec<_>>()
                .join("_");
            col_map.insert(snake, f.name.clone());
        }
        if let Some(expr) = try_lift_simple_check(&chk, &col_map) {
            let inv_name = sanitize_field_name(&cname);
            if !ent.invariants.iter().any(|(n, _)| n == &inv_name) {
                ent.invariants.push((inv_name, expr));
            }
        } else {
            extra_tasks.push(LiftTask {
                id: String::new(),
                category: "invariant".to_string(),
                priority: "high".to_string(),
                target: format!("{}.{}", ent.name, sanitize_field_name(&cname)),
                reason: format!(
                    "SQL CHECK ({chk}) could not be translated automatically into a constructive E3 invariant."
                ),
                suggested_lx: format!("invariant {}: /* translate: {chk} */", sanitize_field_name(&cname)),
            });
        }
    }

    for (tbl, is_unique, cols) in pending_indexes {
        if let Some(&idx) = entity_idx.get(&tbl) {
            if is_unique {
                if !entities[idx].uniques.contains(&cols) {
                    entities[idx].uniques.push(cols);
                }
            } else if !entities[idx].indexes.contains(&cols) {
                entities[idx].indexes.push(cols);
            }
        }
    }

    let include_principal = entities
        .iter()
        .any(|e| e.fields.iter().any(|f| is_tenant_or_owner_field(&f.name)));
    Ok((entities, include_principal, extra_tasks, warnings))
}

/// Import PostgreSQL DDL text into a verified starter Loom `.lx` spec and lift plan.
pub fn import_sql(source: &str, system_name: Option<&str>) -> Result<ImportResult, String> {
    let (entities, include_principal, extra_tasks, warnings) = extract_sql_entities(source)?;
    let sys_name = system_name
        .map(to_pascal_case)
        .unwrap_or_else(|| "ImportedSqlSystem".to_string());

    Ok(finalize_import(
        "sql",
        sys_name,
        entities,
        Vec::new(),
        include_principal,
        extra_tasks,
        warnings,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn import_sql_handles_lowercase_in_enums_alter_check_and_external_auth_fk() {
        let ddl = r#"
CREATE TABLE launch_blueprints (
    id UUID PRIMARY KEY,
    owner_id UUID NOT NULL REFERENCES auth.users(id),
    status TEXT NOT NULL CHECK (status IN ('draft', 'ready', 'archived')),
    current_step INT NOT NULL DEFAULT 1
);
ALTER TABLE launch_blueprints
    ADD CONSTRAINT launch_blueprints_current_step_check CHECK (current_step >= 1 AND current_step <= 5),
    ADD CONSTRAINT launch_blueprints_tier_check CHECK (tier IN ('free', 'pro'));
ALTER TABLE launch_blueprints ADD COLUMN tier TEXT NOT NULL DEFAULT 'free';
ALTER TABLE launch_blueprints ADD COLUMN mode TEXT CHECK (mode IN ('fast', 'thorough'));
"#;
        let res = import_sql(ddl, Some("LaunchFizzTest")).expect("import should succeed");
        assert!(res.source_lx.contains("ownerId: UUID"));
        assert!(!res.source_lx.contains("Ref<User>"));
        assert!(res.source_lx.contains("status: Enum(Draft, Ready, Archived)"));
        assert!(res.source_lx.contains("mode: Optional<Enum(Fast, Thorough)>"));
        assert!(res.source_lx.contains("currentStep >= 1 && currentStep <= 5"));
        assert!(res.warnings.iter().any(|w| w.contains("external FK target `User`")));
    }
}
