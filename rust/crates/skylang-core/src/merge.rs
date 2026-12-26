//! Zero-dependency semantic 3-way merge (`skylang merge` and `git-merge-driver`).
//!
//! Uses optional external Z3 via `smt.rs` to adjudicate entity invariant
//! compatibility across `(base, ours, theirs)`. Never falls back to blind
//! textual merging when invariants conflict or Z3 is unavailable.

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::json::JsonValue;

use crate::ast::{Entity, Field, Invariant, System};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EntityMergeOutcome {
    pub entity: String,
    pub verdict: String, // "clean" | "refined" | "exclusive" | "non_adjudicable"
    pub relation_ours: String,
    pub relation_theirs: String,
    pub reason: Option<String>,
}

impl EntityMergeOutcome {
    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("entity".to_string(), JsonValue::Str(self.entity.clone()));
        m.insert("verdict".to_string(), JsonValue::Str(self.verdict.clone()));
        m.insert("relation_ours".to_string(), JsonValue::Str(self.relation_ours.clone()));
        m.insert("relation_theirs".to_string(), JsonValue::Str(self.relation_theirs.clone()));
        if let Some(ref r) = self.reason {
            m.insert("reason".to_string(), JsonValue::Str(r.clone()));
        }
        JsonValue::Object(m)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProgramMergeReport {
    pub system: String,
    pub verdict: String, // "clean" | "refined" | "exclusive" | "non_adjudicable"
    pub entities: Vec<EntityMergeOutcome>,
    pub merged_lx: Option<String>,
}

impl ProgramMergeReport {
    pub fn is_ok(&self) -> bool {
        self.verdict == "clean" || self.verdict == "refined"
    }

    pub fn to_json(&self) -> JsonValue {
        let mut m = BTreeMap::new();
        m.insert("system".to_string(), JsonValue::Str(self.system.clone()));
        m.insert("verdict".to_string(), JsonValue::Str(self.verdict.clone()));
        m.insert("ok".to_string(), JsonValue::Bool(self.is_ok()));
        m.insert(
            "entities".to_string(),
            JsonValue::Array(self.entities.iter().map(EntityMergeOutcome::to_json).collect()),
        );
        m.insert(
            "merged_lx".to_string(),
            match &self.merged_lx {
                Some(s) => JsonValue::Str(s.clone()),
                None => JsonValue::Null,
            },
        );
        JsonValue::Object(m)
    }
}

fn render_entity_lx(
    name: &str,
    fields: &[Field],
    invariants: &[Invariant],
    out: &mut String,
) {
    out.push_str(&format!("  entity {name} {{\n"));
    for f in fields {
        out.push_str(&format!("    {}: {}\n", f.name, f.type_name));
    }
    for inv in invariants {
        let src = if inv.source.is_empty() {
            inv.expr.to_source()
        } else {
            inv.source.clone()
        };
        out.push_str(&format!("    invariant {}: {src}\n", inv.name));
    }
    out.push_str("  }\n");
}

fn merge_fields(
    base: Option<&Entity>,
    ours: Option<&Entity>,
    theirs: Option<&Entity>,
) -> Result<Vec<Field>, String> {
    let mut order = Vec::new();
    let mut seen = BTreeSet::new();
    let b_map: BTreeMap<&str, &Field> = base
        .map(|e| e.fields.iter().map(|f| (f.name.as_str(), f)).collect())
        .unwrap_or_default();
    let o_map: BTreeMap<&str, &Field> = ours
        .map(|e| e.fields.iter().map(|f| (f.name.as_str(), f)).collect())
        .unwrap_or_default();
    let t_map: BTreeMap<&str, &Field> = theirs
        .map(|e| e.fields.iter().map(|f| (f.name.as_str(), f)).collect())
        .unwrap_or_default();

    for e in [ours, theirs, base].into_iter().flatten() {
        for f in &e.fields {
            if seen.insert(f.name.clone()) {
                order.push(f.name.clone());
            }
        }
    }

    let mut out = Vec::new();
    for name in order {
        let bf = b_map.get(name.as_str()).copied();
        let of = o_map.get(name.as_str()).copied();
        let tf = t_map.get(name.as_str()).copied();
        match (bf, of, tf) {
            (Some(_), None, None) => {}
            (Some(b), Some(o), None) => {
                if o.type_name != b.type_name {
                    return Err(format!("field '{name}' modified in ours and removed in theirs"));
                }
            }
            (Some(b), None, Some(t)) => {
                if t.type_name != b.type_name {
                    return Err(format!("field '{name}' removed in ours and modified in theirs"));
                }
            }
            (None, Some(o), Some(t)) => {
                if o.type_name != t.type_name {
                    return Err(format!("field '{name}' added with conflicting types"));
                }
                out.push(o.clone());
            }
            (Some(b), Some(o), Some(t)) => {
                if o.type_name == t.type_name {
                    out.push(o.clone());
                } else if o.type_name == b.type_name {
                    out.push(t.clone());
                } else if t.type_name == b.type_name {
                    out.push(o.clone());
                } else {
                    return Err(format!("field '{name}' modified incompatibly on both sides"));
                }
            }
            (None, Some(o), None) => out.push(o.clone()),
            (None, None, Some(t)) => out.push(t.clone()),
            (None, None, None) => {}
        }
    }
    Ok(out)
}

fn merge_invariants(
    ours: Option<&Entity>,
    theirs: Option<&Entity>,
) -> Result<Vec<Invariant>, String> {
    let mut out = Vec::new();
    let mut seen: BTreeMap<String, String> = BTreeMap::new();
    for e in [ours, theirs].into_iter().flatten() {
        for inv in &e.invariants {
            let src = if inv.source.is_empty() {
                inv.expr.to_source()
            } else {
                inv.source.clone()
            };
            if let Some(prev) = seen.get(&inv.name) {
                if prev != &src {
                    return Err(format!(
                        "invariant '{}' redefined differently: '{prev}' vs '{src}'",
                        inv.name
                    ));
                }
            } else {
                seen.insert(inv.name.clone(), src);
                out.push(inv.clone());
            }
        }
    }
    Ok(out)
}

/// Render a merged `.lx` system combining compatible fields and invariants from `ours` and `theirs`.
pub fn render_merged_system_lx(
    base: &System,
    ours: &System,
    theirs: &System,
) -> Result<String, String> {
    let mut names = Vec::new();
    let mut seen = BTreeSet::new();
    for s in [ours, theirs, base] {
        for e in &s.entities {
            if seen.insert(e.name.clone()) {
                names.push(e.name.clone());
            }
        }
    }
    let b_map: BTreeMap<&str, &Entity> = base.entities.iter().map(|e| (e.name.as_str(), e)).collect();
    let o_map: BTreeMap<&str, &Entity> = ours.entities.iter().map(|e| (e.name.as_str(), e)).collect();
    let t_map: BTreeMap<&str, &Entity> = theirs.entities.iter().map(|e| (e.name.as_str(), e)).collect();

    let mut out = format!("system {} {{\n", ours.name);
    for name in names {
        let be = b_map.get(name.as_str()).copied();
        let oe = o_map.get(name.as_str()).copied();
        let te = t_map.get(name.as_str()).copied();
        if oe.is_none() && te.is_none() {
            continue;
        }
        let fields = merge_fields(be, oe, te)?;
        let invs = merge_invariants(oe, te)?;
        render_entity_lx(&name, &fields, &invs, &mut out);
    }

    let mut store_seen = BTreeSet::new();
    for st in ours.stores.iter().chain(theirs.stores.iter()) {
        if store_seen.insert(st.name.clone()) {
            out.push_str(&format!("  store {}: {}<{}>\n", st.name, st.kind, st.entity));
        }
    }
    out.push_str("}\n");
    Ok(out)
}

#[cfg(not(target_arch = "wasm32"))]
pub mod native {
    use std::collections::{BTreeMap, BTreeSet};

    use crate::ast::{Entity, Program, Refinement};
    use crate::smt;

    use super::{render_merged_system_lx, EntityMergeOutcome, ProgramMergeReport};

    fn classify_pair(
        old_ent: &Entity,
        new_ent: &Entity,
        refs: &BTreeMap<String, Refinement>,
        timeout_ms: u64,
    ) -> Result<String, String> {
        let (o2n_s, n2o_s) = smt::encode_entity_world_diff_smt2(old_ent, new_ent, refs, timeout_ms)?;
        let o2n = smt::native::run_z3_smt2(&o2n_s, None);
        let n2o = smt::native::run_z3_smt2(&n2o_s, None);
        Ok(match (o2n, n2o) {
            (smt::SmtStatus::Unsat, smt::SmtStatus::Unsat) => "equivalent".to_string(),
            (smt::SmtStatus::Sat(_), smt::SmtStatus::Unsat) => "tightened".to_string(),
            (smt::SmtStatus::Unsat, smt::SmtStatus::Sat(_)) => "relaxed".to_string(),
            (smt::SmtStatus::Sat(_), smt::SmtStatus::Sat(_)) => "incomparable".to_string(),
            _ => "unknown".to_string(),
        })
    }

    /// Semantically compose `(base, ours, theirs)` using Z3 SMT-LIB2 checks.
    pub fn merge_programs_z3(
        base: &Program,
        ours: &Program,
        theirs: &Program,
        timeout_ms: u64,
    ) -> Result<ProgramMergeReport, String> {
        let (Some(bs), Some(os), Some(ts)) = (
            base.systems.first(),
            ours.systems.first(),
            theirs.systems.first(),
        ) else {
            return Err("all three merge inputs must contain a system declaration".to_string());
        };
        let mut refs: BTreeMap<String, Refinement> = BTreeMap::new();
        for r in bs
            .refinements
            .iter()
            .chain(os.refinements.iter())
            .chain(ts.refinements.iter())
        {
            refs.insert(r.name.clone(), r.clone());
        }
        let b_map: BTreeMap<&str, &Entity> = bs.entities.iter().map(|e| (e.name.as_str(), e)).collect();
        let o_map: BTreeMap<&str, &Entity> = os.entities.iter().map(|e| (e.name.as_str(), e)).collect();
        let t_map: BTreeMap<&str, &Entity> = ts.entities.iter().map(|e| (e.name.as_str(), e)).collect();

        let mut all_names = BTreeSet::new();
        for e in bs.entities.iter().chain(os.entities.iter()).chain(ts.entities.iter()) {
            all_names.insert(e.name.clone());
        }

        let mut overall = "clean";
        let mut outcomes = Vec::new();
        for name in all_names {
            let be = b_map.get(name.as_str()).copied();
            let oe = o_map.get(name.as_str()).copied();
            let te = t_map.get(name.as_str()).copied();
            let outcome = match (be, oe, te) {
                (Some(b), Some(o), Some(t)) => {
                    let ro = classify_pair(b, o, &refs, timeout_ms)?;
                    let rt = classify_pair(b, t, &refs, timeout_ms)?;
                    if ro == "unknown" || rt == "unknown" {
                        EntityMergeOutcome {
                            entity: name,
                            verdict: "non_adjudicable".to_string(),
                            relation_ours: ro,
                            relation_theirs: rt,
                            reason: Some("z3 unavailable or returned unknown".to_string()),
                        }
                    } else {
                        let joint_s = smt::encode_entity_joint_sat_smt2(o, t, &refs, timeout_ms)?;
                        match smt::native::run_z3_smt2(&joint_s, None) {
                            smt::SmtStatus::Unsat => EntityMergeOutcome {
                                entity: name,
                                verdict: "exclusive".to_string(),
                                relation_ours: ro,
                                relation_theirs: rt,
                                reason: Some("joint invariants are unsatisfiable".to_string()),
                            },
                            smt::SmtStatus::Sat(_) => {
                                let v = if ro == "equivalent" && rt == "equivalent" {
                                    "clean"
                                } else {
                                    "refined"
                                };
                                EntityMergeOutcome {
                                    entity: name,
                                    verdict: v.to_string(),
                                    relation_ours: ro,
                                    relation_theirs: rt,
                                    reason: None,
                                }
                            }
                            _ => EntityMergeOutcome {
                                entity: name,
                                verdict: "non_adjudicable".to_string(),
                                relation_ours: ro,
                                relation_theirs: rt,
                                reason: Some("joint satisfiability check failed".to_string()),
                            },
                        }
                    }
                }
                (None, Some(o), Some(t)) => {
                    let joint_s = smt::encode_entity_joint_sat_smt2(o, t, &refs, timeout_ms)?;
                    match smt::native::run_z3_smt2(&joint_s, None) {
                        smt::SmtStatus::Unsat => EntityMergeOutcome {
                            entity: name,
                            verdict: "exclusive".to_string(),
                            relation_ours: "added".to_string(),
                            relation_theirs: "added".to_string(),
                            reason: Some("added entities have conflicting invariants".to_string()),
                        },
                        smt::SmtStatus::Sat(_) => EntityMergeOutcome {
                            entity: name,
                            verdict: "refined".to_string(),
                            relation_ours: "added".to_string(),
                            relation_theirs: "added".to_string(),
                            reason: None,
                        },
                        _ => EntityMergeOutcome {
                            entity: name,
                            verdict: "non_adjudicable".to_string(),
                            relation_ours: "added".to_string(),
                            relation_theirs: "added".to_string(),
                            reason: Some("z3 unavailable or returned unknown".to_string()),
                        },
                    }
                }
                (None, Some(_), None) => EntityMergeOutcome {
                    entity: name,
                    verdict: "refined".to_string(),
                    relation_ours: "added".to_string(),
                    relation_theirs: "unchanged".to_string(),
                    reason: None,
                },
                (None, None, Some(_)) => EntityMergeOutcome {
                    entity: name,
                    verdict: "refined".to_string(),
                    relation_ours: "unchanged".to_string(),
                    relation_theirs: "added".to_string(),
                    reason: None,
                },
                _ => EntityMergeOutcome {
                    entity: name,
                    verdict: "clean".to_string(),
                    relation_ours: if oe.is_none() { "removed" } else { "unchanged" }.to_string(),
                    relation_theirs: if te.is_none() { "removed" } else { "unchanged" }.to_string(),
                    reason: None,
                },
            };

            overall = match (overall, outcome.verdict.as_str()) {
                ("exclusive", _) | (_, "exclusive") => "exclusive",
                ("non_adjudicable", _) | (_, "non_adjudicable") => "non_adjudicable",
                ("refined", _) | (_, "refined") => "refined",
                _ => "clean",
            };
            outcomes.push(outcome);
        }

        let merged_lx = if overall == "clean" || overall == "refined" {
            match render_merged_system_lx(bs, os, ts) {
                Ok(src) => Some(src),
                Err(reason) => {
                    overall = "exclusive";
                    outcomes.push(EntityMergeOutcome {
                        entity: os.name.clone(),
                        verdict: "exclusive".to_string(),
                        relation_ours: "conflict".to_string(),
                        relation_theirs: "conflict".to_string(),
                        reason: Some(reason),
                    });
                    None
                }
            }
        } else {
            None
        };

        Ok(ProgramMergeReport {
            system: os.name.clone(),
            verdict: overall.to_string(),
            entities: outcomes,
            merged_lx,
        })
    }
}
