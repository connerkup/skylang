//! Zero-dependency Wasm-safe Prisma schema importer (`skylang import prisma`).

use std::collections::{BTreeMap, BTreeSet};

use super::{
    finalize_import, is_tenant_or_owner_field, normalize_enum_variant, sanitize_field_name,
    to_pascal_case, ImportResult, ImportedEntity, ImportedField, LiftTask,
};

fn strip_prisma_comments(input: &str) -> String {
    let chars: Vec<char> = input.chars().collect();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    let mut in_str = false;
    while i < chars.len() {
        let c = chars[i];
        if in_str {
            out.push(c);
            if c == '\\' && i + 1 < chars.len() {
                out.push(chars[i + 1]);
                i += 2;
                continue;
            }
            if c == '"' {
                in_str = false;
            }
            i += 1;
            continue;
        }
        if c == '"' {
            in_str = true;
            out.push(c);
            i += 1;
            continue;
        }
        if c == '/' && i + 1 < chars.len() && chars[i + 1] == '/' {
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
            continue;
        }
        out.push(c);
        i += 1;
    }
    out
}

fn parse_bracket_ident_list(raw: &str) -> Vec<String> {
    let Some(start) = raw.find('[') else {
        return Vec::new();
    };
    let Some(end) = raw[start + 1..].find(']') else {
        return Vec::new();
    };
    raw[start + 1..start + 1 + end]
        .split(',')
        .map(|s| sanitize_field_name(s.trim()))
        .filter(|s| !s.is_empty())
        .collect()
}

fn parse_relation_fk(line: &str) -> Option<String> {
    let pos = line.find("@relation")?;
    let after = &line[pos..];
    let fpos = after.find("fields:")?;
    let list = parse_bracket_ident_list(&after[fpos..]);
    list.into_iter().next()
}

fn parse_prisma_map_attr(line: &str, attr: &str) -> Option<String> {
    let bytes = line.as_bytes();
    let mut search_from = 0;
    while let Some(rel) = line[search_from..].find(attr) {
        let pos = search_from + rel;
        if attr == "@map" && pos > 0 && bytes[pos - 1] == b'@' {
            search_from = pos + attr.len();
            continue;
        }
        let after = line[pos + attr.len()..].trim_start();
        if let Some(inner) = after.strip_prefix('(') {
            if let Some(end) = inner.find(')') {
                let mut arg = inner[..end].trim();
                if let Some(rest) = arg.strip_prefix("name:") {
                    arg = rest.trim();
                }
                let unquoted = arg.trim_matches('"').trim();
                if !unquoted.is_empty() {
                    return Some(unquoted.to_string());
                }
            }
        }
        search_from = pos + attr.len();
    }
    None
}

/// Extract entities and lift tasks from Prisma schema text (Wasm-safe).
pub(crate) fn extract_prisma_entities(
    source: &str,
) -> Result<(Vec<ImportedEntity>, bool, Vec<LiftTask>, Vec<String>), String> {
    let clean = strip_prisma_comments(source);
    let mut enums: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut raw_models: Vec<(String, Vec<String>)> = Vec::new();

    // First pass: collect top-level `enum` and `model` blocks.
    let lines: Vec<&str> = clean.lines().collect();
    let mut i = 0;
    while i < lines.len() {
        let trimmed = lines[i].trim();
        let tokens: Vec<&str> = trimmed.split_whitespace().collect();
        if tokens.len() >= 2 && (tokens[0] == "enum" || tokens[0] == "model") && trimmed.contains('{')
        {
            let kw = tokens[0];
            let name = tokens[1].trim_end_matches('{').to_string();
            let mut body = Vec::new();
            let mut depth: isize = trimmed.matches('{').count() as isize
                - trimmed.matches('}').count() as isize;
            i += 1;
            while i < lines.len() && depth > 0 {
                let l = lines[i].trim();
                depth += l.matches('{').count() as isize - l.matches('}').count() as isize;
                if depth > 0 && !l.is_empty() {
                    body.push(l.to_string());
                } else if depth == 0 {
                    let before_close = l.trim_end_matches('}').trim();
                    if !before_close.is_empty() {
                        body.push(before_close.to_string());
                    }
                }
                i += 1;
            }
            if kw == "enum" {
                let vars: Vec<String> = body
                    .into_iter()
                    .filter(|l| !l.starts_with("@@"))
                    .map(|l| {
                        let first = l.split_whitespace().next().unwrap_or("");
                        normalize_enum_variant(first)
                    })
                    .filter(|v| !v.is_empty())
                    .collect();
                enums.insert(name, vars);
            } else {
                raw_models.push((name, body));
            }
            continue;
        }
        i += 1;
    }

    if raw_models.is_empty() {
        return Err("no model declarations found in Prisma schema".to_string());
    }

    let model_names: BTreeSet<String> = raw_models.iter().map(|(n, _)| to_pascal_case(n)).collect();
    let mut entities = Vec::new();
    let mut seen_models: BTreeSet<String> = BTreeSet::new();
    let mut extra_tasks = Vec::new();
    let mut warnings = Vec::new();

    for (raw_name, body) in raw_models {
        let ent_name = to_pascal_case(&raw_name);
        if !seen_models.insert(ent_name.clone()) {
            warnings.push(format!("skipped duplicate Prisma model {raw_name}"));
            continue;
        }
        let mut fields: Vec<ImportedField> = Vec::new();
        let mut seen_fields: BTreeSet<String> = BTreeSet::new();
        let mut uniques: Vec<Vec<String>> = Vec::new();
        let mut indexes: Vec<Vec<String>> = Vec::new();
        let mut fk_upgrades: BTreeMap<String, String> = BTreeMap::new();
        let mut mapped_table: Option<String> = None;

        for line in &body {
            if line.starts_with("@@map") {
                if let Some(tbl) = parse_prisma_map_attr(line, "@@map") {
                    mapped_table = Some(tbl);
                }
                continue;
            }
            if line.starts_with("@@id") {
                let cols = parse_bracket_ident_list(line);
                if !cols.is_empty() && !uniques.contains(&cols) {
                    uniques.push(cols);
                }
                continue;
            }
            if line.starts_with("@@unique") {
                let cols = parse_bracket_ident_list(line);
                if !cols.is_empty() && !uniques.contains(&cols) {
                    uniques.push(cols);
                }
                continue;
            }
            if line.starts_with("@@index") {
                let cols = parse_bracket_ident_list(line);
                if !cols.is_empty() && !indexes.contains(&cols) {
                    indexes.push(cols);
                }
                continue;
            }
            if line.starts_with("@@") {
                continue;
            }

            let tokens: Vec<&str> = line.split_whitespace().collect();
            if tokens.len() < 2 {
                continue;
            }
            let raw_field = tokens[0];
            let raw_ty = tokens[1];
            let is_list = raw_ty.ends_with("[]");
            let nullable = raw_ty.ends_with('?');
            let base_ty = raw_ty.trim_end_matches('?').trim_end_matches("[]");

            // Skip model relation list fields (e.g. `Order[]`).
            if is_list && model_names.contains(&to_pascal_case(base_ty)) {
                continue;
            }
            // Virtual relation fields point to another model name.
            if !is_list && model_names.contains(&to_pascal_case(base_ty)) {
                if let Some(fk_field) = parse_relation_fk(line) {
                    fk_upgrades.insert(fk_field, to_pascal_case(base_ty));
                }
                continue;
            }

            let field_name = sanitize_field_name(raw_field);
            if !seen_fields.insert(field_name.clone()) {
                continue;
            }
            let is_id = line.contains("@id");
            let is_unique = line.contains("@unique") && !is_id;
            let is_uuid_default = line.contains("uuid()") || line.contains("cuid()");

            let (mut loom_ty, enum_vals, needs_refinement) = if is_list {
                ("Text".to_string(), Vec::new(), true)
            } else if base_ty.starts_with("Unsupported(") {
                ("Text".to_string(), Vec::new(), true)
            } else if let Some(vars) = enums.get(base_ty) {
                (format!("Enum({})", vars.join(", ")), vars.clone(), false)
            } else {
                match base_ty {
                    "String" => {
                        if is_id || is_uuid_default || field_name == "id" {
                            ("UUID".to_string(), Vec::new(), false)
                        } else {
                            ("String".to_string(), Vec::new(), false)
                        }
                    }
                    "Int" => ("Int".to_string(), Vec::new(), false),
                    "BigInt" => ("Quantity".to_string(), Vec::new(), false),
                    "Decimal" => ("Currency(USD)".to_string(), Vec::new(), false),
                    "Float" => ("Quantity".to_string(), Vec::new(), true),
                    "Boolean" => ("Bool".to_string(), Vec::new(), false),
                    "DateTime" => ("Timestamp".to_string(), Vec::new(), false),
                    "Json" | "Bytes" => ("Text".to_string(), Vec::new(), true),
                    _ => ("String".to_string(), Vec::new(), true),
                }
            };

            if nullable {
                loom_ty = format!("Optional<{loom_ty}>");
            }
            if needs_refinement {
                extra_tasks.push(LiftTask {
                    id: String::new(),
                    category: "type_refinement".to_string(),
                    priority: "medium".to_string(),
                    target: format!("{ent_name}.{field_name}"),
                    reason: format!(
                        "Prisma type `{raw_ty}` mapped conservatively to `{loom_ty}`; refine domain precision or add a structured record."
                    ),
                    suggested_lx: format!("{field_name}: {loom_ty}"),
                });
            }
            if is_unique {
                uniques.push(vec![field_name.clone()]);
            }
            let mapped_col = parse_prisma_map_attr(line, "@map")
                .filter(|c| c != &field_name);
            fields.push(ImportedField {
                name: field_name,
                source_name: mapped_col,
                loom_type: loom_ty,
                original_type: raw_ty.to_string(),
                nullable,
                is_primary_key: is_id,
                is_unique,
                fk_target: None,
                enum_values: enum_vals,
            });
        }

        for (fk_field, target_model) in fk_upgrades {
            if let Some(f) = fields.iter_mut().find(|f| f.name == fk_field) {
                let base = format!("Ref<{target_model}>");
                f.loom_type = if f.nullable {
                    format!("Optional<{base}>")
                } else {
                    base
                };
                f.fk_target = Some(target_model);
                f.enum_values.clear();
            }
        }

        entities.push(ImportedEntity {
            name: ent_name,
            source_name: mapped_table.unwrap_or(raw_name),
            fields,
            invariants: Vec::new(),
            uniques,
            indexes,
        });
    }

    let include_principal = entities
        .iter()
        .any(|e| e.fields.iter().any(|f| is_tenant_or_owner_field(&f.name)));
    Ok((entities, include_principal, extra_tasks, warnings))
}

/// Import Prisma `schema.prisma` text into a verified starter Loom `.lx` spec and lift plan.
pub fn import_prisma(source: &str, system_name: Option<&str>) -> Result<ImportResult, String> {
    let (entities, include_principal, extra_tasks, warnings) = extract_prisma_entities(source)?;
    let sys_name = system_name
        .map(to_pascal_case)
        .unwrap_or_else(|| "ImportedPrismaSystem".to_string());

    Ok(finalize_import(
        "prisma",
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
    fn preserves_prisma_map_and_double_map_metadata() {
        let schema = r#"
model Website {
  id     String @id @map("website_id") @db.Uuid
  userId String @map("user_id") @db.Uuid
  name   String
  @@map("website")
}
"#;
        let res = import_prisma(schema, Some("MappedApp")).expect("import prisma");
        assert!(res.verified_e3);
        assert!(res.source_lx.contains("// @map table=website"));
        assert_eq!(res.schema_mappings.len(), 1);
        let m = &res.schema_mappings[0];
        assert_eq!(m.entity, "Website");
        assert_eq!(m.table, "website");
        assert_eq!(m.columns.get("id").map(String::as_str), Some("website_id"));
        assert_eq!(m.columns.get("userId").map(String::as_str), Some("user_id"));
        assert!(!m.columns.contains_key("name"));
    }
}
