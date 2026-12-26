//! Declaration-level structural summary (`skylang.frontend_summary.v1`) for the v1.3
//! frontend parity harness. Must stay in lockstep with `python_summary` in
//! `tooling/frontend_parity.py`: same keys, same normalisation.
//!
//! Keys for constructs this parser does not model yet are emitted as empty lists or
//! `null`, so the harness reports them as mismatches instead of hiding them.

use std::collections::BTreeMap;

use skylang_e3::json::JsonValue;

use crate::ast::{Program, System};

pub const SCHEMA: &str = "skylang.frontend_summary.v1";

fn s(v: &str) -> JsonValue {
    JsonValue::Str(v.to_string())
}

fn arr(v: Vec<JsonValue>) -> JsonValue {
    JsonValue::Array(v)
}

/// Type names compare with all whitespace removed (`List<T, 20>` == `List<T,20>`).
fn ty(name: &str) -> JsonValue {
    JsonValue::Str(name.chars().filter(|c| !c.is_whitespace()).collect())
}

fn sorted_names<'a>(items: impl Iterator<Item = &'a String>) -> JsonValue {
    let mut v: Vec<String> = items.cloned().collect();
    v.sort();
    arr(v.into_iter().map(JsonValue::Str).collect())
}

fn system_summary(sys: &System) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("name".into(), s(&sys.name));
    m.insert(
        "refines".into(),
        sys.refines.as_deref().map_or(JsonValue::Null, s),
    );
    m.insert(
        "dof".into(),
        sys.dof.map_or(JsonValue::Null, |d| JsonValue::Int(d as i128)),
    );
    let entities = sys
        .entities
        .iter()
        .map(|e| {
            let mut em = BTreeMap::new();
            em.insert("name".into(), s(&e.name));
            em.insert(
                "fields".into(),
                arr(e.fields.iter().map(|f| arr(vec![s(&f.name), ty(&f.type_name)])).collect()),
            );
            em.insert(
                "invariants".into(),
                arr(e.invariants.iter().map(|i| s(&i.name)).collect()),
            );
            let lists = |v: &Vec<Vec<String>>| arr(v.iter().map(|l| arr(l.iter().map(|x| s(x)).collect())).collect());
            em.insert("uniques".into(), lists(&e.uniques));
            em.insert("indexes".into(), lists(&e.indexes));
            em.insert(
                "transitions".into(),
                arr(e.transitions.iter().map(|t| s(&t.field)).collect()),
            );
            JsonValue::Object(em)
        })
        .collect();
    m.insert("entities".into(), arr(entities));
    let records = sys
        .records
        .iter()
        .map(|r| {
            let mut rm = BTreeMap::new();
            rm.insert("name".into(), s(&r.name));
            rm.insert(
                "fields".into(),
                arr(r.fields.iter().map(|f| arr(vec![s(&f.name), ty(&f.type_name)])).collect()),
            );
            JsonValue::Object(rm)
        })
        .collect();
    m.insert("records".into(), arr(records));
    m.insert("adts".into(), arr(sys.adts.iter().map(|a| s(&a.name)).collect()));
    m.insert(
        "refinements".into(),
        arr(sys.refinements.iter().map(|r| s(&r.name)).collect()),
    );
    let stores = sys
        .stores
        .iter()
        .map(|st| {
            let ents = st
                .entity
                .split(',')
                .map(str::trim)
                .filter(|e| !e.is_empty())
                .map(s)
                .collect();
            arr(vec![s(&st.name), s(&st.kind), arr(ents)])
        })
        .collect();
    m.insert("stores".into(), arr(stores));
    m.insert(
        "principals".into(),
        arr(sys.principals.iter().map(|p| s(&p.name)).collect()),
    );
    m.insert(
        "policies".into(),
        arr(sys.policies.iter().map(|p| s(&p.name)).collect()),
    );
    m.insert(
        "relations".into(),
        arr(sys.relations.iter().map(|r| s(&r.name)).collect()),
    );
    m.insert("defs".into(), arr(sys.defs.iter().map(|d| s(&d.name)).collect()));
    m.insert(
        "queries".into(),
        arr(sys.queries.iter().map(|q| s(q)).collect()),
    );
    let contracts = sys
        .contracts
        .iter()
        .map(|c| {
            let mut cm = BTreeMap::new();
            cm.insert("name".into(), s(&c.name));
            cm.insert(
                "params".into(),
                arr(c.params.iter().map(|p| arr(vec![s(&p.name), ty(&p.type_name)])).collect()),
            );
            cm.insert(
                "guarantees".into(),
                arr(c.guarantees.iter().map(|g| s(g)).collect()),
            );
            JsonValue::Object(cm)
        })
        .collect();
    m.insert("contracts".into(), arr(contracts));
    m.insert(
        "abstract_contracts".into(),
        arr(sys.abstract_contracts.iter().map(|a| s(a)).collect()),
    );
    m.insert(
        "workflows".into(),
        arr(sys.workflows.iter().map(|w| s(w)).collect()),
    );
    m.insert("views".into(), sorted_names(sys.views.iter()));
    m.insert("fabrics".into(), sorted_names(sys.fabrics.iter().map(|f| &f.0)));
    m.insert("forges".into(), sorted_names(sys.forges.iter().map(|f| &f.0)));
    JsonValue::Object(m)
}

pub fn frontend_summary(prog: &Program) -> JsonValue {
    let mut m = BTreeMap::new();
    m.insert("schema".into(), s(SCHEMA));
    m.insert(
        "imports".into(),
        arr(prog.imports.iter().map(|(p, _)| s(p)).collect()),
    );
    m.insert(
        "transitions".into(),
        arr(prog.transitions.iter().map(|t| s(t)).collect()),
    );
    m.insert(
        "systems".into(),
        arr(prog.systems.iter().map(system_summary).collect()),
    );
    JsonValue::Object(m)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parser::parse_source;
    use skylang_e3::json::to_canonical_json;

    #[test]
    fn summary_normalises_types_and_store_entities() {
        let src = "system S {\n  entity A {\n    id: UUID\n    xs: List<Int, 4>\n  }\n  entity B {\n    id: UUID\n  }\n  store Db: Relational<A, B>\n}\n";
        let prog = parse_source(src).expect("parse");
        let out = to_canonical_json(&frontend_summary(&prog));
        assert!(out.contains(r#"["xs","List<Int,4>"]"#), "{out}");
        assert!(out.contains(r#"["Db","Relational",["A","B"]]"#), "{out}");
        assert!(out.contains(SCHEMA));
    }
}
