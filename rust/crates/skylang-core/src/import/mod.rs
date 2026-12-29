//! Zero-dependency Wasm-safe brownfield importers (`skylang import sql|prisma|express`).
//!
//! Converts existing PostgreSQL DDL, Prisma schemas, and Express route files into
//! constructive-E3-verifiable starter `.lx` specifications plus a deterministic
//! `skylang.lift_plan.v1` JSON plan for human or agent follow-up.

pub mod express;
pub mod prisma;
pub mod sql;

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::json::JsonValue;

use crate::constructive::verify_program_constructive;
use crate::parser::parse_source;

pub const LIFT_PLAN_SCHEMA: &str = "skylang.lift_plan.v1";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ImportedField {
    pub name: String,
    pub source_name: Option<String>,
    pub loom_type: String,
    pub original_type: String,
    pub nullable: bool,
    pub is_primary_key: bool,
    pub is_unique: bool,
    pub fk_target: Option<String>,
    pub enum_values: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SchemaMapping {
    pub entity: String,
    pub table: String,
    pub columns: BTreeMap<String, String>,
}

impl SchemaMapping {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("entity".to_string(), JsonValue::Str(self.entity.clone()));
        m.insert("table".to_string(), JsonValue::Str(self.table.clone()));
        let mut cols = BTreeMap::new();
        for (k, v) in &self.columns {
            cols.insert(k.clone(), JsonValue::Str(v.clone()));
        }
        m.insert("columns".to_string(), JsonValue::Object(cols));
        JsonValue::Object(m)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ImportedEntity {
    pub name: String,
    pub source_name: String,
    pub fields: Vec<ImportedField>,
    pub invariants: Vec<(String, String)>,
    pub uniques: Vec<Vec<String>>,
    pub indexes: Vec<Vec<String>>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ContractAction {
    Create,
    Update,
    Transition,
    Touch,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ImportedContract {
    pub name: String,
    pub entity: String,
    pub method: String,
    pub path: String,
    pub params: Vec<(String, String)>,
    pub action: ContractAction,
    pub requires_auth: bool,
    pub has_external_io: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LiftTask {
    pub id: String,
    pub category: String,
    pub priority: String,
    pub target: String,
    pub reason: String,
    pub suggested_lx: String,
}

impl LiftTask {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("id".to_string(), JsonValue::Str(self.id.clone()));
        m.insert("category".to_string(), JsonValue::Str(self.category.clone()));
        m.insert("priority".to_string(), JsonValue::Str(self.priority.clone()));
        m.insert("target".to_string(), JsonValue::Str(self.target.clone()));
        m.insert("reason".to_string(), JsonValue::Str(self.reason.clone()));
        m.insert(
            "suggested_lx".to_string(),
            JsonValue::Str(self.suggested_lx.clone()),
        );
        JsonValue::Object(m)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ImportResult {
    pub schema: String,
    pub kind: String,
    pub system_name: String,
    pub entities_imported: usize,
    pub contracts_imported: usize,
    pub invariants_inferred: Vec<(String, String, String)>,
    pub lift_plan: Vec<LiftTask>,
    pub schema_mappings: Vec<SchemaMapping>,
    pub warnings: Vec<String>,
    pub source_lx: String,
    pub verified_e3: bool,
    pub check_obligations: usize,
    pub check_diagnostics: Vec<String>,
}

impl ImportResult {
    pub fn lift_plan_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("schema".to_string(), JsonValue::Str(self.schema.clone()));
        m.insert("kind".to_string(), JsonValue::Str(self.kind.clone()));
        m.insert(
            "system_name".to_string(),
            JsonValue::Str(self.system_name.clone()),
        );
        m.insert(
            "verified_e3".to_string(),
            JsonValue::Bool(self.verified_e3),
        );
        let invs = self
            .invariants_inferred
            .iter()
            .map(|(ent, name, expr)| {
                let mut im = BTreeMap::new();
                im.insert("entity".to_string(), JsonValue::Str(ent.clone()));
                im.insert("name".to_string(), JsonValue::Str(name.clone()));
                im.insert("expr".to_string(), JsonValue::Str(expr.clone()));
                JsonValue::Object(im)
            })
            .collect();
        m.insert("invariants_inferred".to_string(), JsonValue::Array(invs));
        m.insert(
            "lift_plan".to_string(),
            JsonValue::Array(self.lift_plan.iter().map(LiftTask::to_json).collect()),
        );
        if !self.schema_mappings.is_empty() {
            m.insert(
                "schema_mappings".to_string(),
                JsonValue::Array(
                    self.schema_mappings
                        .iter()
                        .map(SchemaMapping::to_json)
                        .collect(),
                ),
            );
        }
        m.insert(
            "warnings".to_string(),
            JsonValue::Array(self.warnings.iter().cloned().map(JsonValue::Str).collect()),
        );
        JsonValue::Object(m)
    }

    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("schema".to_string(), JsonValue::Str(self.schema.clone()));
        m.insert("kind".to_string(), JsonValue::Str(self.kind.clone()));
        m.insert(
            "system_name".to_string(),
            JsonValue::Str(self.system_name.clone()),
        );
        m.insert(
            "entities_imported".to_string(),
            JsonValue::Int(self.entities_imported as i128),
        );
        m.insert(
            "contracts_imported".to_string(),
            JsonValue::Int(self.contracts_imported as i128),
        );
        let invs = self
            .invariants_inferred
            .iter()
            .map(|(ent, name, expr)| {
                let mut im = BTreeMap::new();
                im.insert("entity".to_string(), JsonValue::Str(ent.clone()));
                im.insert("name".to_string(), JsonValue::Str(name.clone()));
                im.insert("expr".to_string(), JsonValue::Str(expr.clone()));
                JsonValue::Object(im)
            })
            .collect();
        m.insert("invariants_inferred".to_string(), JsonValue::Array(invs));
        m.insert(
            "lift_plan".to_string(),
            JsonValue::Array(self.lift_plan.iter().map(LiftTask::to_json).collect()),
        );
        if !self.schema_mappings.is_empty() {
            m.insert(
                "schema_mappings".to_string(),
                JsonValue::Array(
                    self.schema_mappings
                        .iter()
                        .map(SchemaMapping::to_json)
                        .collect(),
                ),
            );
        }
        m.insert(
            "warnings".to_string(),
            JsonValue::Array(self.warnings.iter().cloned().map(JsonValue::Str).collect()),
        );
        m.insert(
            "source_lx".to_string(),
            JsonValue::Str(self.source_lx.clone()),
        );
        m.insert(
            "verified_e3".to_string(),
            JsonValue::Bool(self.verified_e3),
        );
        m.insert(
            "check_obligations".to_string(),
            JsonValue::Int(self.check_obligations as i128),
        );
        m.insert(
            "check_diagnostics".to_string(),
            JsonValue::Array(
                self.check_diagnostics
                    .iter()
                    .cloned()
                    .map(JsonValue::Str)
                    .collect(),
            ),
        );
        JsonValue::Object(m)
    }

    pub fn format_summary(&self) -> String {
        let mut lines = vec![format!(
            "imported {} -> system {} (entities={}, contracts={}, invariants={}, lift_tasks={}, verified_e3={}, obligations={})",
            self.kind,
            self.system_name,
            self.entities_imported,
            self.contracts_imported,
            self.invariants_inferred.len(),
            self.lift_plan.len(),
            self.verified_e3,
            self.check_obligations
        )];
        for w in &self.warnings {
            lines.push(format!("  warning: {w}"));
        }
        for t in &self.lift_plan {
            lines.push(format!(
                "  [{}] ({}/{}) {}: {}",
                t.id, t.priority, t.category, t.target, t.reason
            ));
        }
        lines.join("\n")
    }
}

pub(crate) fn split_ident_words(raw: &str) -> Vec<String> {
    let mut words = Vec::new();
    let mut cur = String::new();
    let chars: Vec<char> = raw.chars().collect();
    for i in 0..chars.len() {
        let c = chars[i];
        if !c.is_ascii_alphanumeric() {
            if !cur.is_empty() {
                words.push(cur.clone());
                cur.clear();
            }
            continue;
        }
        if !cur.is_empty() && c.is_ascii_uppercase() {
            let prev = chars[i - 1];
            let next_lower = i + 1 < chars.len() && chars[i + 1].is_ascii_lowercase();
            if prev.is_ascii_lowercase() || prev.is_ascii_digit() || (prev.is_ascii_uppercase() && next_lower) {
                words.push(cur.clone());
                cur.clear();
            }
        }
        cur.push(c);
    }
    if !cur.is_empty() {
        words.push(cur);
    }
    words
}

pub fn to_pascal_case(raw: &str) -> String {
    let words = split_ident_words(raw);
    if words.is_empty() {
        return "ImportedItem".to_string();
    }
    let mut out = String::new();
    for w in words {
        let mut chs = w.chars();
        if let Some(first) = chs.next() {
            out.push(first.to_ascii_uppercase());
            for c in chs {
                out.push(c.to_ascii_lowercase());
            }
        }
    }
    if out.starts_with(|c: char| c.is_ascii_digit()) {
        format!("N{out}")
    } else {
        out
    }
}

pub fn to_camel_case(raw: &str) -> String {
    let words = split_ident_words(raw);
    if words.is_empty() {
        return "fieldVal".to_string();
    }
    let mut out = String::new();
    for (idx, w) in words.into_iter().enumerate() {
        let mut chs = w.chars();
        if let Some(first) = chs.next() {
            if idx == 0 {
                out.push(first.to_ascii_lowercase());
            } else {
                out.push(first.to_ascii_uppercase());
            }
            for c in chs {
                out.push(c.to_ascii_lowercase());
            }
        }
    }
    if out.starts_with(|c: char| c.is_ascii_digit()) {
        format!("f{out}")
    } else {
        out
    }
}

pub fn singularize(raw: &str) -> String {
    let lower = raw.to_ascii_lowercase();
    if lower.len() <= 2 {
        return raw.to_string();
    }
    for keep in ["status", "address", "class", "bus", "alias", "plus", "canvas"] {
        if lower.ends_with(keep) {
            return raw.to_string();
        }
    }
    if lower.ends_with("ies") && raw.len() > 3 {
        let mut s = raw[..raw.len() - 3].to_string();
        s.push('y');
        return s;
    }
    if lower.ends_with("statuses") {
        return raw[..raw.len() - 2].to_string();
    }
    if (lower.ends_with("boxes")
        || lower.ends_with("batches")
        || lower.ends_with("addresses")
        || lower.ends_with("classes")
        || lower.ends_with("dishes")
        || lower.ends_with("matches"))
        && raw.len() > 2
    {
        return raw[..raw.len() - 2].to_string();
    }
    if lower.ends_with('s') && !lower.ends_with("ss") && !lower.ends_with("us") && !lower.ends_with("is") {
        return raw[..raw.len() - 1].to_string();
    }
    raw.to_string()
}

pub fn sanitize_field_name(raw: &str) -> String {
    let name = to_camel_case(raw);
    const RESERVED: &[&str] = &[
        "type", "entity", "contract", "system", "store", "stream", "policy", "query",
        "let", "return", "ensure", "require", "if", "else", "while", "match", "in",
        "from", "true", "false", "none", "some", "record", "principal", "screen",
        "stitch", "seam", "fabric", "forge", "workflow", "cron", "error", "guard",
        "invariant", "unique", "index", "transitions", "outcome", "outcomes", "set",
        "refines", "dof", "abstract", "on", "via", "reject", "accept", "emit", "save",
        "delete", "actor", "row", "caller", "default", "uses", "and", "or", "not",
    ];
    if RESERVED.contains(&name.as_str()) {
        format!("{name}Val")
    } else {
        name
    }
}

pub fn normalize_enum_variant(raw: &str) -> String {
    let trimmed = raw.trim().trim_matches('\'').trim_matches('"');
    let pascal = to_pascal_case(trimmed);
    if pascal.is_empty() {
        "Unknown".to_string()
    } else {
        pascal
    }
}

pub(crate) fn unwrap_optional_type(t: &str) -> Option<&str> {
    t.strip_prefix("Optional<").and_then(|s| s.strip_suffix('>'))
}

pub(crate) fn is_numeric_loom_type(t: &str) -> bool {
    let base = unwrap_optional_type(t).unwrap_or(t);
    matches!(base, "Int" | "Quantity") || base.starts_with("Currency(")
}

pub(crate) fn is_tenant_or_owner_field(name: &str) -> bool {
    matches!(
        name,
        "orgId" | "organizationId" | "tenantId" | "ownerId" | "userId" | "accountOwnerId"
    )
}

pub(crate) fn is_domain_numeric_field(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    [
        "balance", "amount", "price", "qty", "quantity", "stock", "total", "credit",
        "limit", "fee", "count", "reserved", "cost", "subtotal", "tax", "budget",
    ]
    .iter()
    .any(|kw| lower.contains(kw))
}

fn ensure_entity_ids(entities: &mut [ImportedEntity], warnings: &mut Vec<String>) {
    for ent in entities {
        if let Some(pos) = ent.fields.iter().position(|f| f.name == "id") {
            let mut id_field = ent.fields.remove(pos);
            if id_field.loom_type != "UUID" {
                warnings.push(format!(
                    "{}.id had type '{}' and was normalized to UUID for relational key consistency",
                    ent.name, id_field.original_type
                ));
                id_field.loom_type = "UUID".to_string();
                id_field.nullable = false;
            }
            id_field.is_primary_key = true;
            ent.fields.insert(0, id_field);
        } else {
            warnings.push(format!(
                "synthesized missing id: UUID primary key on entity {}",
                ent.name
            ));
            ent.fields.insert(
                0,
                ImportedField {
                    name: "id".to_string(),
                    source_name: None,
                    loom_type: "UUID".to_string(),
                    original_type: "synthesized".to_string(),
                    nullable: false,
                    is_primary_key: true,
                    is_unique: true,
                    fk_target: None,
                    enum_values: Vec::new(),
                },
            );
        }
    }
}

fn field_param_type(f: &ImportedField) -> Option<String> {
    if f.name == "id" || f.nullable {
        return None;
    }
    if f.loom_type.starts_with("Enum(") {
        return None;
    }
    if f.loom_type.starts_with("Ref<") {
        return Some(f.loom_type.clone());
    }
    Some(f.loom_type.clone())
}

fn rewrite_inv_for_params(expr: &str, allowed_fields: &BTreeSet<String>) -> Option<String> {
    let mut out = String::new();
    let chars: Vec<char> = expr.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        if c == '"' {
            out.push(c);
            i += 1;
            while i < chars.len() {
                out.push(chars[i]);
                if chars[i] == '"' {
                    i += 1;
                    break;
                }
                i += 1;
            }
            continue;
        }
        if c.is_ascii_alphabetic() || c == '_' {
            let start = i;
            i += 1;
            while i < chars.len() && (chars[i].is_ascii_alphanumeric() || chars[i] == '_') {
                i += 1;
            }
            let ident: String = chars[start..i].iter().collect();
            if ident == "true" || ident == "false" || ident == "none" {
                out.push_str(&ident);
            } else if allowed_fields.contains(&ident) {
                out.push_str(&ident);
            } else {
                // References a defaulted/optional/enum field not in params.
                return None;
            }
        } else {
            out.push(c);
            i += 1;
        }
    }
    Some(out)
}

fn render_loom_system(
    system_name: &str,
    entities: &[ImportedEntity],
    contracts: &[ImportedContract],
    include_principal: bool,
    kind: &str,
) -> String {
    let mut lines = Vec::new();
    lines.push(format!("// Generated by `skylang import {kind}`. Review lift_plan items before production use."));
    lines.push(format!("system {system_name} {{"));

    if include_principal {
        lines.push("  principal Operator {".to_string());
        lines.push("    id: UUID".to_string());
        lines.push("    orgId: UUID".to_string());
        lines.push("    role: Enum(Member, Admin)".to_string());
        lines.push("  }".to_string());
        lines.push(String::new());
    }

    for ent in entities {
        if ent.source_name != ent.name {
            lines.push(format!("  // @map table={}", ent.source_name));
        }
        lines.push(format!("  entity {} {{", ent.name));
        for f in &ent.fields {
            lines.push(format!("    {}: {}", f.name, f.loom_type));
        }
        if !ent.invariants.is_empty() || !ent.uniques.is_empty() || !ent.indexes.is_empty() {
            lines.push(String::new());
        }
        for (iname, iexpr) in &ent.invariants {
            lines.push(format!("    invariant {iname}: {iexpr}"));
        }
        for uq in &ent.uniques {
            lines.push(format!("    unique({})", uq.join(", ")));
        }
        for idx in &ent.indexes {
            lines.push(format!("    index({})", idx.join(", ")));
        }
        lines.push("  }".to_string());
        lines.push(String::new());
    }

    let ent_names: Vec<&str> = entities.iter().map(|e| e.name.as_str()).collect();
    lines.push(format!("  store Db: Relational<{}>", ent_names.join(", ")));
    lines.push(String::new());

    let ent_map: BTreeMap<&str, &ImportedEntity> =
        entities.iter().map(|e| (e.name.as_str(), e)).collect();

    if contracts.is_empty() {
        for ent in entities {
            let mut params = vec!["id: UUID".to_string()];
            let mut param_names = BTreeSet::new();
            param_names.insert("id".to_string());
            let mut ctor_args = vec!["id: id".to_string()];
            for f in &ent.fields {
                if f.name == "id" {
                    continue;
                }
                if f.nullable {
                    ctor_args.push(format!("{}: none", f.name));
                } else if f.loom_type.starts_with("Enum(") {
                    let first = f
                        .enum_values
                        .first()
                        .map(|s| s.as_str())
                        .unwrap_or("Pending");
                    ctor_args.push(format!("{}: {first}", f.name));
                } else if let Some(pt) = field_param_type(f) {
                    params.push(format!("{}: {pt}", f.name));
                    param_names.insert(f.name.clone());
                    ctor_args.push(format!("{}: {}", f.name, f.name));
                }
            }
            lines.push(format!("  contract Create{}({}) {{", ent.name, params.join(", ")));
            lines.push("    guarantee: Atomic".to_string());
            lines.push("    onExecute {".to_string());
            for (iname, iexpr) in &ent.invariants {
                if let Some(guard_expr) = rewrite_inv_for_params(iexpr, &param_names) {
                    let code = format!("INVALID_{}", to_pascal_case(iname).to_ascii_uppercase());
                    lines.push(format!("      ensure {guard_expr} else reject(\"{code}\")"));
                }
            }
            lines.push(format!("      row = {}({})", ent.name, ctor_args.join(", ")));
            lines.push("      Db.save(row)".to_string());
            lines.push("    }".to_string());
            lines.push("  }".to_string());
            lines.push(String::new());
        }
    } else {
        for con in contracts {
            let Some(ent) = ent_map.get(con.entity.as_str()) else {
                continue;
            };
            let mut params = Vec::new();
            if con.requires_auth && include_principal {
                params.push("actor: Operator".to_string());
            }
            match con.action {
                ContractAction::Create => {
                    params.push("id: UUID".to_string());
                    let mut ctor_args = vec!["id: id".to_string()];
                    let mut param_names = BTreeSet::new();
                    param_names.insert("id".to_string());
                    for f in &ent.fields {
                        if f.name == "id" {
                            continue;
                        }
                        if f.nullable {
                            ctor_args.push(format!("{}: none", f.name));
                        } else if f.loom_type.starts_with("Enum(") {
                            let first = f
                                .enum_values
                                .first()
                                .map(|s| s.as_str())
                                .unwrap_or("Active");
                            ctor_args.push(format!("{}: {first}", f.name));
                        } else if let Some(pt) = field_param_type(f) {
                            params.push(format!("{}: {pt}", f.name));
                            param_names.insert(f.name.clone());
                            ctor_args.push(format!("{}: {}", f.name, f.name));
                        }
                    }
                    lines.push(format!("  contract {}({}) {{", con.name, params.join(", ")));
                    lines.push("    guarantee: Atomic".to_string());
                    lines.push("    onExecute {".to_string());
                    for (iname, iexpr) in &ent.invariants {
                        if let Some(guard_expr) = rewrite_inv_for_params(iexpr, &param_names) {
                            let code = format!("INVALID_{}", to_pascal_case(iname).to_ascii_uppercase());
                            lines.push(format!("      ensure {guard_expr} else reject(\"{code}\")"));
                        }
                    }
                    lines.push(format!("      row = {}({})", ent.name, ctor_args.join(", ")));
                    lines.push("      Db.save(row)".to_string());
                    lines.push("    }".to_string());
                    lines.push("  }".to_string());
                }
                ContractAction::Update | ContractAction::Transition | ContractAction::Touch => {
                    params.push("recordId: UUID".to_string());
                    lines.push(format!("  contract {}({}) {{", con.name, params.join(", ")));
                    lines.push("    guarantee: Atomic".to_string());
                    lines.push("    onExecute {".to_string());
                    lines.push(format!(
                        "      row = Db.get({}, recordId) else reject(\"NOT_FOUND\")",
                        ent.name
                    ));
                    // Perform a minimal valid state update if an enum exists so contracts mutate cleanly.
                    if let Some(enum_f) = ent
                        .fields
                        .iter()
                        .find(|f| f.loom_type.starts_with("Enum(") && !f.nullable)
                    {
                        let target_v = enum_f
                            .enum_values
                            .last()
                            .or_else(|| enum_f.enum_values.first())
                            .map(|s| s.as_str())
                            .unwrap_or("Active");
                        lines.push(format!("      row.{} = {target_v}", enum_f.name));
                    }
                    lines.push("      Db.save(row)".to_string());
                    lines.push("    }".to_string());
                    lines.push("  }".to_string());
                }
            }
            lines.push(String::new());
        }
    }

    lines.push("}".to_string());
    lines.join("\n") + "\n"
}

fn collect_default_lift_tasks(
    entities: &[ImportedEntity],
    mut raw_tasks: Vec<LiftTask>,
) -> Vec<LiftTask> {
    for ent in entities {
        let inv_joined = ent
            .invariants
            .iter()
            .map(|(_, e)| e.as_str())
            .collect::<Vec<_>>()
            .join(" ");
        let mut has_tenant = false;
        for f in &ent.fields {
            if f.loom_type.starts_with("Enum(") && f.enum_values.len() >= 2 {
                let first = &f.enum_values[0];
                let rest = f.enum_values[1..].join(" | ");
                raw_tasks.push(LiftTask {
                    id: String::new(),
                    category: "transition".to_string(),
                    priority: "medium".to_string(),
                    target: format!("{}.{}", ent.name, f.name),
                    reason: format!(
                        "Enum field {} has {} variants; confirm legal lifecycle transitions.",
                        f.name,
                        f.enum_values.len()
                    ),
                    suggested_lx: format!("transitions {} {{ {} -> {} }}", f.name, first, rest),
                });
            }
            if is_numeric_loom_type(&f.loom_type)
                && is_domain_numeric_field(&f.name)
                && !inv_joined.contains(&f.name)
            {
                let base = unwrap_optional_type(&f.loom_type).unwrap_or(&f.loom_type);
                let cmp = if f.nullable {
                    format!("{} == none || {} >= 0", f.name, f.name)
                } else {
                    format!("{} >= 0", f.name)
                };
                raw_tasks.push(LiftTask {
                    id: String::new(),
                    category: "invariant".to_string(),
                    priority: "high".to_string(),
                    target: format!("{}.{}", ent.name, f.name),
                    reason: format!(
                        "Numeric domain field {} ({}) has no inferred bound invariant.",
                        f.name, base
                    ),
                    suggested_lx: format!("invariant nonneg{}: {}", to_pascal_case(&f.name), cmp),
                });
            }
            if is_tenant_or_owner_field(&f.name) && !has_tenant {
                has_tenant = true;
                raw_tasks.push(LiftTask {
                    id: String::new(),
                    category: "policy".to_string(),
                    priority: "high".to_string(),
                    target: format!("{}.{}", ent.name, f.name),
                    reason: format!(
                        "Column {} looks like a tenant or owner key; add an authorization policy.",
                        f.name
                    ),
                    suggested_lx: format!(
                        "policy tenantIsolation on {}: actor.orgId == row.{} || actor.role == Admin",
                        ent.name, f.name
                    ),
                });
            }
        }
    }
    raw_tasks.sort_by(|a, b| {
        a.category
            .cmp(&b.category)
            .then_with(|| a.target.cmp(&b.target))
            .then_with(|| a.reason.cmp(&b.reason))
    });
    for (idx, task) in raw_tasks.iter_mut().enumerate() {
        task.id = format!("LIFT-{:03}", idx + 1);
    }
    raw_tasks
}

pub(crate) fn finalize_import(
    kind: &str,
    system_name: String,
    mut entities: Vec<ImportedEntity>,
    contracts: Vec<ImportedContract>,
    include_principal: bool,
    mut extra_tasks: Vec<LiftTask>,
    mut warnings: Vec<String>,
) -> ImportResult {
    ensure_entity_ids(&mut entities, &mut warnings);

    let mut source_lx =
        render_loom_system(&system_name, &entities, &contracts, include_principal, kind);
    let mut verified_e3 = false;
    let mut check_obligations = 0usize;
    let mut check_diagnostics = Vec::new();

    // Self-verify and demote any inferred invariant that trips constructive E3.
    for _attempt in 0..4 {
        match parse_source(&source_lx) {
            Ok(prog) => {
                let rep = verify_program_constructive(&prog);
                verified_e3 = rep.passed && !rep.halted;
                check_obligations = rep.obligations_count;
                check_diagnostics = rep
                    .diagnostics
                    .iter()
                    .map(|d| format!("{}: {}", d.code, d.message))
                    .collect();
                if verified_e3 {
                    break;
                }
                let mut demoted = false;
                for ent in &mut entities {
                    let before = ent.invariants.len();
                    let mut kept = Vec::new();
                    for (iname, iexpr) in ent.invariants.drain(..) {
                        let mentioned = rep
                            .diagnostics
                            .iter()
                            .any(|d| d.message.contains(&iname) || d.message.contains(&ent.name));
                        if mentioned && !demoted {
                            extra_tasks.push(LiftTask {
                                id: String::new(),
                                category: "invariant".to_string(),
                                priority: "high".to_string(),
                                target: format!("{}.{}", ent.name, iname),
                                reason: format!(
                                    "Inferred constraint `{iexpr}` could not be auto-verified by constructive E3; confirm or verify with --z3."
                                ),
                                suggested_lx: format!("invariant {iname}: {iexpr}"),
                            });
                            warnings.push(format!(
                                "demoted {}.{} to lift_plan because constructive E3 did not verify it",
                                ent.name, iname
                            ));
                            demoted = true;
                        } else {
                            kept.push((iname, iexpr));
                        }
                    }
                    if kept.len() != before {
                        ent.invariants = kept;
                        break;
                    }
                    ent.invariants = kept;
                }
                if !demoted {
                    break;
                }
                source_lx = render_loom_system(
                    &system_name,
                    &entities,
                    &contracts,
                    include_principal,
                    kind,
                );
            }
            Err(e) => {
                verified_e3 = false;
                check_diagnostics = vec![format!("{}: {}", e.code, e.message)];
                break;
            }
        }
    }

    let mut invariants_inferred = Vec::new();
    for ent in &entities {
        for (iname, iexpr) in &ent.invariants {
            invariants_inferred.push((ent.name.clone(), iname.clone(), iexpr.clone()));
        }
    }

    let lift_plan = collect_default_lift_tasks(&entities, extra_tasks);
    let contracts_imported = if contracts.is_empty() {
        entities.len()
    } else {
        contracts.len()
    };

    let mut schema_mappings = Vec::new();
    for ent in &entities {
        let mut columns = BTreeMap::new();
        for f in &ent.fields {
            if let Some(ref sn) = f.source_name {
                if sn != &f.name {
                    columns.insert(f.name.clone(), sn.clone());
                }
            }
        }
        if ent.source_name != ent.name || !columns.is_empty() {
            schema_mappings.push(SchemaMapping {
                entity: ent.name.clone(),
                table: ent.source_name.clone(),
                columns,
            });
        }
    }

    ImportResult {
        schema: LIFT_PLAN_SCHEMA.to_string(),
        kind: kind.to_string(),
        system_name,
        entities_imported: entities.len(),
        contracts_imported,
        invariants_inferred,
        lift_plan,
        schema_mappings,
        warnings,
        source_lx,
        verified_e3,
        check_obligations,
        check_diagnostics,
    }
}

/// Combined brownfield project importer (Wasm-safe).
///
/// Prefers Prisma entities when available (falling back to SQL DDL) and binds
/// Express route contracts directly onto real imported schema entities.
pub fn import_project(
    sql_source: Option<&str>,
    prisma_source: Option<&str>,
    express_source: Option<&str>,
    system_name: Option<&str>,
) -> Result<ImportResult, String> {
    let mut entities: Vec<ImportedEntity> = Vec::new();
    let mut include_principal = false;
    let mut extra_tasks: Vec<LiftTask> = Vec::new();
    let mut warnings: Vec<String> = Vec::new();

    if let Some(psrc) = prisma_source {
        if let Ok((ents, inc_p, tasks, warns)) = prisma::extract_prisma_entities(psrc) {
            entities = ents;
            include_principal = inc_p;
            extra_tasks.extend(tasks);
            warnings.extend(warns);
        }
    }
    if entities.is_empty() {
        if let Some(ssrc) = sql_source {
            if let Ok((ents, inc_p, tasks, warns)) = sql::extract_sql_entities(ssrc) {
                entities = ents;
                include_principal = inc_p;
                extra_tasks.extend(tasks);
                warnings.extend(warns);
            }
        }
    }

    let mut contracts: Vec<ImportedContract> = Vec::new();
    if let Some(esrc) = express_source {
        let (exp_ents, mut exp_cons, exp_auth, exp_tasks, exp_warns, _route_count) =
            express::extract_express_routes(esrc);
        include_principal = include_principal || exp_auth;
        extra_tasks.extend(exp_tasks);
        warnings.extend(exp_warns);

        if entities.is_empty() {
            entities = exp_ents;
            contracts = exp_cons;
        } else {
            let known_names: BTreeMap<String, String> = entities
                .iter()
                .map(|e| (e.name.to_ascii_lowercase(), e.name.clone()))
                .collect();
            let fallback = entities[0].name.clone();
            for c in &mut exp_cons {
                let key = c.entity.to_ascii_lowercase();
                if let Some(real) = known_names.get(&key) {
                    c.entity = real.clone();
                } else if let Some(real) = known_names
                    .iter()
                    .find(|(k, _)| k.contains(&key) || key.contains(k.as_str()))
                    .map(|(_, v)| v.clone())
                {
                    c.entity = real;
                } else {
                    warnings.push(format!(
                        "bound Express contract {} ({}) to fallback entity {}",
                        c.name, c.entity, fallback
                    ));
                    c.entity = fallback.clone();
                }
            }
            contracts = exp_cons;
        }
    }

    if entities.is_empty() {
        return Err("no SQL tables, Prisma models, or Express routes found in project".to_string());
    }

    let sys_name = system_name
        .map(to_pascal_case)
        .unwrap_or_else(|| "ImportedProject".to_string());

    Ok(finalize_import(
        "project",
        sys_name,
        entities,
        contracts,
        include_principal,
        extra_tasks,
        warnings,
    ))
}
