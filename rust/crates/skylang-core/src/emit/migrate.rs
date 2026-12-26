//! Zero-dependency `skylang.lock.json` builder and schema-diff additive migration engine.
//!
//! Port of `src/skylang/project.py` (`LOCKFILE_SCHEMA = "skylang.lock.v0.2"`,
//! `write_lockfile`, and `diff_against_lock` lines 671-927). Wasm-safe: no
//! filesystem or process access.

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::json::JsonValue;
use skylang_e3::sha256::sha256_hex;

use crate::ast::{Entity, Field, Refinement, System};

use super::sql::{
    emit_sql, entity_enum_values, fk_clause, rendered_invariant, sql_expr, sql_type,
    strip_outer_parens,
};
use super::{snake_col, split_type_head_and_args, table_name, unwrap_optional};

pub const LOCKFILE_SCHEMA: &str = "skylang.lock.v0.2";

/// Build a canonical `skylang.lock.json` document matching Python `project.py`.
pub fn build_lockfile_json(
    canonical_lx: &str,
    source_files: &[String],
    revision: u64,
    applied_migrations: &[String],
    fabric_digests: &BTreeMap<String, JsonValue>,
) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("schema".to_string(), JsonValue::Str(LOCKFILE_SCHEMA.to_string()));
    m.insert("revision".to_string(), JsonValue::Int(revision as i128));
    m.insert(
        "canonical_sha256".to_string(),
        JsonValue::Str(sha256_hex(canonical_lx.as_bytes())),
    );
    m.insert(
        "canonical_lx".to_string(),
        JsonValue::Str(canonical_lx.to_string()),
    );
    m.insert(
        "source_files".to_string(),
        JsonValue::Array(
            source_files
                .iter()
                .map(|s| JsonValue::Str(s.clone()))
                .collect(),
        ),
    );
    m.insert(
        "applied_migrations".to_string(),
        JsonValue::Array(
            applied_migrations
                .iter()
                .map(|s| JsonValue::Str(s.clone()))
                .collect(),
        ),
    );
    m.insert(
        "fabric_digests".to_string(),
        JsonValue::Object(fabric_digests.clone()),
    );
    JsonValue::Object(m)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MigrationDiag {
    pub stage: String,
    pub code: String,
    pub entity: Option<String>,
    pub message: String,
    pub counterexample: BTreeMap<String, String>,
}

impl MigrationDiag {
    fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("stage".to_string(), JsonValue::Str(self.stage.clone()));
        m.insert("code".to_string(), JsonValue::Str(self.code.clone()));
        if let Some(ref e) = self.entity {
            m.insert("entity".to_string(), JsonValue::Str(e.clone()));
        }
        m.insert("message".to_string(), JsonValue::Str(self.message.clone()));
        let cex: BTreeMap<String, JsonValue> = self
            .counterexample
            .iter()
            .map(|(k, v)| (k.clone(), JsonValue::Str(v.clone())))
            .collect();
        m.insert("counterexample".to_string(), JsonValue::Object(cex));
        JsonValue::Object(m)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct SchemaDiffReport {
    pub lock_revision: u64,
    pub entity_diffs: Vec<JsonValue>,
    pub migration_safe: bool,
    pub migration_name: String,
    pub migration_sql: String,
    pub migration_diagnostics: Vec<MigrationDiag>,
}

impl SchemaDiffReport {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert(
            "lock_revision".to_string(),
            JsonValue::Int(self.lock_revision as i128),
        );
        m.insert(
            "entity_diffs".to_string(),
            JsonValue::Array(self.entity_diffs.clone()),
        );
        m.insert(
            "migration_safe".to_string(),
            JsonValue::Bool(self.migration_safe),
        );
        m.insert(
            "migration_name".to_string(),
            JsonValue::Str(self.migration_name.clone()),
        );
        m.insert(
            "migration_sql".to_string(),
            JsonValue::Str(self.migration_sql.clone()),
        );
        m.insert(
            "migration_diagnostics".to_string(),
            JsonValue::Array(
                self.migration_diagnostics
                    .iter()
                    .map(MigrationDiag::to_json)
                    .collect(),
            ),
        );
        JsonValue::Object(m)
    }
}

fn field_enum_args(f: &Field) -> Vec<String> {
    if !f.type_args.is_empty() {
        return f.type_args.clone();
    }
    let base = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
    let (_, args) = split_type_head_and_args(base);
    args.into_iter().map(str::to_string).collect()
}

fn field_base_head(f: &Field) -> &str {
    let inner = unwrap_optional(&f.type_name).unwrap_or(&f.type_name);
    let (head, _) = split_type_head_and_args(inner);
    head
}

/// Diff two Loom systems for schema evolution, synthesizing additive PG16 SQL
/// or failing closed with `LXM001` on non-trivial / narrowing changes.
/// Pure Rust / Wasm default fails closed when unscoped invariants change.
pub fn diff_systems_for_migration(
    old_sys: &System,
    new_sys: &System,
    rev: u64,
) -> Result<SchemaDiffReport, String> {
    let mut fail_closed = |_old: &Entity, _new: &Entity| {
        let mut cex = BTreeMap::new();
        cex.insert(
            "reason".to_string(),
            "invariant entailment requires Z3".to_string(),
        );
        (false, cex)
    };
    diff_systems_for_migration_with_entailment(old_sys, new_sys, rev, &mut fail_closed)
}

/// Diff two Loom systems using a caller-supplied invariant entailment checker
/// (e.g., `skylang_core::smt::native::check_entity_entailment_z3`).
pub fn diff_systems_for_migration_with_entailment(
    old_sys: &System,
    new_sys: &System,
    rev: u64,
    entail_fn: &mut dyn FnMut(&Entity, &Entity) -> (bool, BTreeMap<String, String>),
) -> Result<SchemaDiffReport, String> {
    let old_ents: BTreeMap<&str, &Entity> =
        old_sys.entities.iter().map(|e| (e.name.as_str(), e)).collect();
    let new_ents: BTreeMap<&str, &Entity> =
        new_sys.entities.iter().map(|e| (e.name.as_str(), e)).collect();

    let mut entity_diffs: Vec<JsonValue> = Vec::new();
    let mut diff_records: Vec<(&str, bool, Vec<(String, bool, Vec<String>)>, Vec<String>)> =
        Vec::new(); // (entity_name, is_added, widened_enums(field, opt, values), widened_texts)
    let mut needs_verified_transition = false;
    let mut migration_diags: Vec<MigrationDiag> = Vec::new();

    for e_new in &new_sys.entities {
        let e_name = e_new.name.as_str();
        let Some(e_old) = old_ents.get(e_name) else {
            let mut dm = BTreeMap::new();
            dm.insert("entity".to_string(), JsonValue::Str(e_name.to_string()));
            dm.insert("change".to_string(), JsonValue::Str("added".to_string()));
            dm.insert("trivial".to_string(), JsonValue::Bool(true));
            entity_diffs.push(JsonValue::Object(dm));
            diff_records.push((e_name, true, Vec::new(), Vec::new()));
            continue;
        };

        let old_field_objs: BTreeMap<&str, &Field> =
            e_old.fields.iter().map(|f| (f.name.as_str(), f)).collect();
        let added_fields: Vec<&Field> = e_new
            .fields
            .iter()
            .filter(|f| !old_field_objs.contains_key(f.name.as_str()))
            .collect();
        let added_non_null: Vec<&Field> = added_fields
            .iter()
            .copied()
            .filter(|f| unwrap_optional(&f.type_name).is_none())
            .collect();

        let old_invs: BTreeMap<&str, String> = e_old
            .invariants
            .iter()
            .filter(|i| i.scope.is_none())
            .map(|i| (i.name.as_str(), i.expr.to_source()))
            .collect();
        let new_invs: BTreeMap<&str, String> = e_new
            .invariants
            .iter()
            .filter(|i| i.scope.is_none())
            .map(|i| (i.name.as_str(), i.expr.to_source()))
            .collect();
        let inv_changed = old_invs != new_invs;

        let old_indexes: BTreeSet<&[String]> =
            e_old.indexes.iter().map(|v| v.as_slice()).collect();
        let added_indexes: Vec<&[String]> = e_new
            .indexes
            .iter()
            .map(|v| v.as_slice())
            .filter(|s| !old_indexes.contains(s))
            .collect();

        let old_uniques: BTreeSet<(Vec<String>, Option<String>)> = e_old
            .uniques
            .iter()
            .map(|uq| (uq.fields.clone(), uq.where_expr.as_ref().map(|e| e.to_source())))
            .collect();
        let added_uniques: Vec<_> = e_new
            .uniques
            .iter()
            .filter(|uq| {
                let key = (uq.fields.clone(), uq.where_expr.as_ref().map(|e| e.to_source()));
                !old_uniques.contains(&key)
            })
            .collect();

        let mut widened_enums_json = Vec::new();
        let mut widened_enums_meta: Vec<(String, bool, Vec<String>)> = Vec::new();
        let mut narrowed_enums: Vec<(String, Vec<String>)> = Vec::new();
        let mut widened_texts: Vec<String> = Vec::new();
        let mut narrowed_texts: Vec<String> = Vec::new();

        for fld in &e_new.fields {
            let Some(old_f) = old_field_objs.get(fld.name.as_str()) else {
                continue;
            };
            let old_base = field_base_head(old_f);
            let new_base = field_base_head(fld);
            if old_base == "Enum" && new_base == "Enum" {
                let old_args = field_enum_args(old_f);
                let new_args = field_enum_args(fld);
                let old_set: BTreeSet<&str> = old_args.iter().map(String::as_str).collect();
                let new_set: BTreeSet<&str> = new_args.iter().map(String::as_str).collect();
                if old_set.is_subset(&new_set) && old_set != new_set {
                    let added: Vec<String> = new_set
                        .difference(&old_set)
                        .map(|s| (*s).to_string())
                        .collect();
                    let is_opt = unwrap_optional(&fld.type_name).is_some();
                    let mut em = BTreeMap::new();
                    em.insert("field".to_string(), JsonValue::Str(fld.name.clone()));
                    em.insert("optional".to_string(), JsonValue::Bool(is_opt));
                    em.insert(
                        "values".to_string(),
                        JsonValue::Array(new_args.iter().map(|v| JsonValue::Str(v.clone())).collect()),
                    );
                    em.insert(
                        "added".to_string(),
                        JsonValue::Array(added.iter().map(|v| JsonValue::Str(v.clone())).collect()),
                    );
                    widened_enums_json.push(JsonValue::Object(em));
                    widened_enums_meta.push((fld.name.clone(), is_opt, new_args));
                } else if !old_set.is_subset(&new_set) {
                    let removed: Vec<String> = old_set
                        .difference(&new_set)
                        .map(|s| (*s).to_string())
                        .collect();
                    narrowed_enums.push((fld.name.clone(), removed));
                }
            } else if old_base == "String" && new_base == "Text" {
                widened_texts.push(fld.name.clone());
            } else if old_base == "Text" && new_base == "String" {
                narrowed_texts.push(fld.name.clone());
            }
        }

        let has_enum_changes = !widened_enums_meta.is_empty()
            || !narrowed_enums.is_empty()
            || !widened_texts.is_empty()
            || !narrowed_texts.is_empty();
        if added_fields.is_empty()
            && !inv_changed
            && added_indexes.is_empty()
            && added_uniques.is_empty()
            && !has_enum_changes
        {
            continue;
        }

        let mut entailed = true;
        let mut cex: BTreeMap<String, String> = BTreeMap::new();
        if inv_changed {
            let (ok, inv_cex) = entail_fn(e_old, e_new);
            entailed = ok;
            cex = inv_cex;
        }
        for (fname, removed) in &narrowed_enums {
            cex.entry(fname.clone())
                .or_insert_with(|| removed[0].clone());
        }
        for fname in &narrowed_texts {
            cex.entry(fname.clone()).or_insert_with(|| "x".repeat(256));
        }

        let trivial = added_non_null.is_empty()
            && entailed
            && narrowed_enums.is_empty()
            && narrowed_texts.is_empty();

        let mut dm = BTreeMap::new();
        dm.insert("entity".to_string(), JsonValue::Str(e_name.to_string()));
        dm.insert("change".to_string(), JsonValue::Str("modified".to_string()));
        dm.insert(
            "added_fields".to_string(),
            JsonValue::Array(
                added_fields
                    .iter()
                    .map(|f| JsonValue::Str(f.name.clone()))
                    .collect(),
            ),
        );
        dm.insert(
            "added_non_null".to_string(),
            JsonValue::Array(
                added_non_null
                    .iter()
                    .map(|f| JsonValue::Str(f.name.clone()))
                    .collect(),
            ),
        );
        dm.insert(
            "added_indexes".to_string(),
            JsonValue::Array(
                added_indexes
                    .iter()
                    .map(|idx| {
                        JsonValue::Array(idx.iter().map(|c| JsonValue::Str(c.clone())).collect())
                    })
                    .collect(),
            ),
        );
        dm.insert(
            "added_uniques".to_string(),
            JsonValue::Array(
                added_uniques
                    .iter()
                    .map(|uq| {
                        let mut um = BTreeMap::new();
                        um.insert(
                            "fields".to_string(),
                            JsonValue::Array(
                                uq.fields
                                    .iter()
                                    .map(|c| JsonValue::Str(c.clone()))
                                    .collect(),
                            ),
                        );
                        um.insert(
                            "where".to_string(),
                            match &uq.where_expr {
                                Some(w) => JsonValue::Str(w.to_source()),
                                None => JsonValue::Null,
                            },
                        );
                        JsonValue::Object(um)
                    })
                    .collect(),
            ),
        );
        dm.insert(
            "widened_enums".to_string(),
            JsonValue::Array(widened_enums_json),
        );
        dm.insert(
            "narrowed_enums".to_string(),
            JsonValue::Array(
                narrowed_enums
                    .iter()
                    .map(|(f, rem)| {
                        let mut nm = BTreeMap::new();
                        nm.insert("field".to_string(), JsonValue::Str(f.clone()));
                        nm.insert(
                            "removed".to_string(),
                            JsonValue::Array(rem.iter().map(|v| JsonValue::Str(v.clone())).collect()),
                        );
                        JsonValue::Object(nm)
                    })
                    .collect(),
            ),
        );
        dm.insert(
            "widened_texts".to_string(),
            JsonValue::Array(
                widened_texts
                    .iter()
                    .map(|f| {
                        let mut tm = BTreeMap::new();
                        tm.insert("field".to_string(), JsonValue::Str(f.clone()));
                        JsonValue::Object(tm)
                    })
                    .collect(),
            ),
        );
        dm.insert(
            "narrowed_texts".to_string(),
            JsonValue::Array(
                narrowed_texts
                    .iter()
                    .map(|f| {
                        let mut tm = BTreeMap::new();
                        tm.insert("field".to_string(), JsonValue::Str(f.clone()));
                        JsonValue::Object(tm)
                    })
                    .collect(),
            ),
        );
        dm.insert("invariants_entailed".to_string(), JsonValue::Bool(entailed));
        dm.insert("trivial".to_string(), JsonValue::Bool(trivial));
        dm.insert(
            "counterexample".to_string(),
            JsonValue::Object(
                cex.iter()
                    .map(|(k, v)| (k.clone(), JsonValue::Str(v.clone())))
                    .collect(),
            ),
        );
        entity_diffs.push(JsonValue::Object(dm));
        diff_records.push((e_name, false, widened_enums_meta, widened_texts.clone()));

        if !trivial {
            needs_verified_transition = true;
            if !narrowed_enums.is_empty() {
                let removed_desc = narrowed_enums
                    .iter()
                    .map(|(f, rem)| {
                        let items = rem
                            .iter()
                            .map(|v| format!("'{v}'"))
                            .collect::<Vec<_>>()
                            .join(", ");
                        format!("{f} removed [{items}]")
                    })
                    .collect::<Vec<_>>()
                    .join(", ");
                migration_diags.push(MigrationDiag {
                    stage: "migration".to_string(),
                    code: "LXM001".to_string(),
                    entity: Some(e_name.to_string()),
                    message: format!(
                        "Enum narrowing on {e_name} ({removed_desc}) requires a verified transition backfill"
                    ),
                    counterexample: cex,
                });
            } else if !narrowed_texts.is_empty() {
                let fields_desc = narrowed_texts.join(", ");
                migration_diags.push(MigrationDiag {
                    stage: "migration".to_string(),
                    code: "LXM001".to_string(),
                    entity: Some(e_name.to_string()),
                    message: format!(
                        "Narrowing Text to String on {e_name} ({fields_desc}) requires a verified transition backfill"
                    ),
                    counterexample: cex,
                });
            } else if !cex.is_empty() {
                migration_diags.push(MigrationDiag {
                    stage: "migration".to_string(),
                    code: "LXM001".to_string(),
                    entity: Some(e_name.to_string()),
                    message: format!(
                        "Schema tightening on {e_name} requires a verified transition backfill"
                    ),
                    counterexample: cex,
                });
            }
        }
    }

    let mut migration_sql = String::new();
    let mut migration_name = String::new();
    let mut migration_safe = true;

    if !entity_diffs.is_empty() {
        if !needs_verified_transition {
            let mut stmts = vec!["BEGIN;".to_string()];
            let record_names: BTreeSet<String> =
                new_sys.records.iter().map(|r| r.name.clone()).collect();
            let empty_refs: BTreeMap<String, Refinement> = BTreeMap::new();
            let empty_adts: BTreeSet<String> = BTreeSet::new();

            for (en, is_added, widened_enums, widened_texts) in &diff_records {
                let ent = new_ents[en];
                if *is_added {
                    let tmp_sys = System {
                        name: new_sys.name.clone(),
                        refines: None,
                        dof: None,
                        dof_open: false,
                        entities: vec![ent.clone()],
                        records: new_sys.records.clone(),
                        adts: Vec::new(),
                        refinements: Vec::new(),
                        policies: Vec::new(),
                        relations: Vec::new(),
                        defs: Vec::new(),
                        queries: Vec::new(),
                        stores: Vec::new(),
                        streams: Vec::new(),
                        stitches: Vec::new(),
                        seams: Vec::new(),
                        principals: Vec::new(),
                        contracts: Vec::new(),
                        workflows: Vec::new(),
                        screens: Vec::new(),
                        views: Vec::new(),
                        surfaces: Vec::new(),
                        fabrics: Vec::new(),
                        forges: Vec::new(),
                        functions: Vec::new(),
                        errors: Vec::new(),
                        guards: Vec::new(),
                        caller_principal: None,
                        retry_policies: Vec::new(),
                        crons: Vec::new(),
                        abstract_contracts: Vec::new(),
                        import_patches: Vec::new(),
                        collapses: Vec::new(),
                        span: ent.span,
                    };
                    let ddl = emit_sql(&tmp_sys)?;
                    stmts.push(ddl.trim().to_string());
                } else {
                    let tbl = table_name(en);
                    let e_old = old_ents[en];
                    let old_fnames: BTreeSet<&str> =
                        e_old.fields.iter().map(|f| f.name.as_str()).collect();
                    for fld in &ent.fields {
                        if old_fnames.contains(fld.name.as_str()) {
                            continue;
                        }
                        let col = snake_col(&fld.name);
                        let sqlt = sql_type(&fld.type_name, &record_names, &empty_refs, &empty_adts);
                        let fk = fk_clause(&fld.type_name);
                        stmts.push(format!(
                            "ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS {col} {sqlt}{fk};"
                        ));
                        let opt_inner = unwrap_optional(&fld.type_name);
                        let e_args = field_enum_args(fld);
                        if opt_inner == Some("Enum") && !e_args.is_empty() {
                            let vals = e_args
                                .iter()
                                .map(|v| format!("'{v}'"))
                                .collect::<Vec<_>>()
                                .join(", ");
                            stmts.push(format!(
                                "ALTER TABLE {tbl} ADD CONSTRAINT {col}_enum_check CHECK ({col} IS NULL OR {col} IN ({vals}));"
                            ));
                        }
                    }
                    for wf in widened_texts {
                        let col = snake_col(wf);
                        stmts.push(format!("ALTER TABLE {tbl} ALTER COLUMN {col} TYPE TEXT;"));
                    }
                    for (wf, is_opt, vals_list) in widened_enums {
                        let col = snake_col(wf);
                        let vals = vals_list
                            .iter()
                            .map(|v| format!("'{v}'"))
                            .collect::<Vec<_>>()
                            .join(", ");
                        let null_prefix = if *is_opt {
                            format!("{col} IS NULL OR ")
                        } else {
                            String::new()
                        };
                        stmts.push(format!(
                            "ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {tbl}_{col}_check;"
                        ));
                        stmts.push(format!(
                            "ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {col}_enum_check;"
                        ));
                        stmts.push(format!(
                            "ALTER TABLE {tbl} ADD CONSTRAINT {col}_enum_check CHECK ({null_prefix}{col} IN ({vals}));"
                        ));
                    }
                    let mut all_ent_enums = entity_enum_values(ent);
                    all_ent_enums.extend(entity_enum_values(e_old));
                    let mut old_invs_map: BTreeMap<&str, String> = BTreeMap::new();
                    for inv in &e_old.invariants {
                        if inv.scope.is_none() {
                            old_invs_map.insert(
                                inv.name.as_str(),
                                rendered_invariant(inv, &all_ent_enums)?,
                            );
                        }
                    }
                    for inv in &ent.invariants {
                        if inv.scope.is_some() {
                            continue;
                        }
                        let rendered = rendered_invariant(inv, &all_ent_enums)?;
                        if old_invs_map.get(inv.name.as_str()) != Some(&rendered) {
                            let c = snake_col(&inv.name);
                            stmts.push(format!("ALTER TABLE {tbl} DROP CONSTRAINT IF EXISTS {c};"));
                            stmts.push(format!(
                                "ALTER TABLE {tbl} ADD CONSTRAINT {c} CHECK ({rendered});"
                            ));
                        }
                    }
                    let old_idx_set: BTreeSet<&[String]> =
                        e_old.indexes.iter().map(|v| v.as_slice()).collect();
                    for idx_c in &ent.indexes {
                        if !old_idx_set.contains(idx_c.as_slice()) {
                            let cols: Vec<String> = idx_c.iter().map(|f| snake_col(f)).collect();
                            let idx_suffix = cols.join("_");
                            stmts.push(format!(
                                "CREATE INDEX IF NOT EXISTS idx_{tbl}_{idx_suffix} ON {tbl} ({});",
                                cols.join(", ")
                            ));
                        }
                    }
                    let old_uq_set: BTreeSet<(Vec<String>, Option<String>)> = e_old
                        .uniques
                        .iter()
                        .map(|uq| {
                            (
                                uq.fields.clone(),
                                uq.where_expr.as_ref().map(|e| e.to_source()),
                            )
                        })
                        .collect();
                    for uq in &ent.uniques {
                        let key = (
                            uq.fields.clone(),
                            uq.where_expr.as_ref().map(|e| e.to_source()),
                        );
                        if old_uq_set.contains(&key) {
                            continue;
                        }
                        let cols: Vec<String> = uq.fields.iter().map(|f| snake_col(f)).collect();
                        let uq_suffix = cols.join("_");
                        if let Some(ref w) = uq.where_expr {
                            let where_sql = sql_expr(w, &all_ent_enums, true)?;
                            stmts.push(format!(
                                "CREATE UNIQUE INDEX IF NOT EXISTS uq_{tbl}_{uq_suffix}_partial ON {tbl} ({}) WHERE ({});",
                                cols.join(", "),
                                strip_outer_parens(&where_sql)
                            ));
                        } else {
                            stmts.push(format!(
                                "CREATE UNIQUE INDEX IF NOT EXISTS uq_{tbl}_{uq_suffix} ON {tbl} ({});",
                                cols.join(", ")
                            ));
                        }
                    }
                }
            }
            stmts.push("COMMIT;".to_string());
            migration_name = format!("{:04}_schema_evolution.sql", rev + 1);
            migration_sql = format!("{}\n", stmts.join("\n"));
        } else {
            migration_safe = false;
            if migration_diags.is_empty() {
                migration_diags.push(MigrationDiag {
                    stage: "migration".to_string(),
                    code: "LXM001".to_string(),
                    entity: None,
                    message: "Non-trivial schema/invariant change has no verified transition block"
                        .to_string(),
                    counterexample: BTreeMap::new(),
                });
            }
        }
    }

    Ok(SchemaDiffReport {
        lock_revision: rev,
        entity_diffs,
        migration_safe,
        migration_name,
        migration_sql,
        migration_diagnostics: migration_diags,
    })
}
