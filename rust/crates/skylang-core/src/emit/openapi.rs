//! Zero-dependency OpenAPI 3.0.3 emitter for Loom contracts and queries.
//!
//! Port of `src/skylang/loom/emitters/openapi.py`. Uses pure `skylang_e3::json::JsonValue`
//! with a deterministic 2-space pretty-printer so output matches Python's `json.dumps(..., indent=2)`.

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::json::JsonValue;

use crate::ast::{Entity, Expr, Refinement, Stmt, System};

use super::{
    snake_col, split_type_head_and_args, unwrap_list, unwrap_map, unwrap_optional, unwrap_page,
    unwrap_ref,
};

fn jstr(v: &str) -> JsonValue {
    JsonValue::Str(v.to_string())
}

fn jobj(pairs: Vec<(&str, JsonValue)>) -> JsonValue {
    let mut m = BTreeMap::new();
    for (k, v) in pairs {
        m.insert(k.to_string(), v);
    }
    JsonValue::Object(m)
}

fn insert_str(m: &mut BTreeMap<String, JsonValue>, k: &str, v: &str) {
    m.insert(k.to_string(), JsonValue::Str(v.to_string()));
}

fn openapi_type(
    type_name: &str,
    record_names: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    adt_names: &BTreeSet<String>,
) -> JsonValue {
    let (head, _) = split_type_head_and_args(type_name);
    if let Some(rf) = refinements.get(head) {
        let mut base = match openapi_type(&rf.base_type, record_names, refinements, adt_names) {
            JsonValue::Object(m) => m,
            _ => BTreeMap::new(),
        };
        insert_str(&mut base, "x-refinement", head);
        return JsonValue::Object(base);
    }
    if let Some(opt_inner) = unwrap_optional(type_name) {
        let mut base = match openapi_type(opt_inner, record_names, refinements, adt_names) {
            JsonValue::Object(m) => m,
            _ => BTreeMap::new(),
        };
        base.insert("nullable".to_string(), JsonValue::Bool(true));
        return JsonValue::Object(base);
    }
    if let Some((elem_t, bound)) = unwrap_list(type_name) {
        return jobj(vec![
            ("type", jstr("array")),
            ("maxItems", JsonValue::Int(bound as i128)),
            (
                "items",
                openapi_type(elem_t, record_names, refinements, adt_names),
            ),
        ]);
    }
    if let Some((_, vt, bound)) = unwrap_map(type_name) {
        return jobj(vec![
            ("type", jstr("object")),
            ("maxProperties", JsonValue::Int(bound as i128)),
            (
                "additionalProperties",
                openapi_type(vt, record_names, refinements, adt_names),
            ),
        ]);
    }
    if adt_names.contains(head) {
        return jobj(vec![("type", jstr("object")), ("x-adt", jstr(head))]);
    }
    if record_names.contains(head) {
        return jobj(vec![("$ref", jstr(&format!("#/components/schemas/{head}")))]);
    }
    if let Some(target) = unwrap_ref(type_name) {
        return jobj(vec![
            ("type", jstr("string")),
            ("format", jstr("uuid")),
            ("x-ref", jstr(target)),
        ]);
    }
    match head {
        "Int" => jobj(vec![("type", jstr("integer"))]),
        "Quantity" | "Timestamp" => jobj(vec![("type", jstr("integer")), ("format", jstr("int64"))]),
        "Bool" => jobj(vec![("type", jstr("boolean"))]),
        "Currency" => jobj(vec![("type", jstr("number"))]),
        "UUID" => jobj(vec![("type", jstr("string")), ("format", jstr("uuid"))]),
        "Email" => jobj(vec![("type", jstr("string")), ("format", jstr("email"))]),
        _ => jobj(vec![("type", jstr("string"))]),
    }
}

pub(crate) fn collect_reject_codes(stmts: &[Stmt], out: &mut Vec<String>, seen: &mut BTreeSet<String>) {
    for stmt in stmts {
        match stmt {
            Stmt::Lookup {
                reject: Some(code), ..
            }
            | Stmt::Ensure {
                reject: Some(code), ..
            } => {
                if seen.insert(code.clone()) {
                    out.push(code.clone());
                }
            }
            Stmt::If {
                then_body,
                else_body,
                ..
            } => {
                collect_reject_codes(then_body, out, seen);
                collect_reject_codes(else_body, out, seen);
            }
            Stmt::For { body, .. } | Stmt::While { body, .. } => {
                collect_reject_codes(body, out, seen);
            }
            _ => {}
        }
    }
}

pub(crate) fn has_aggregate_stmt(stmts: &[Stmt]) -> bool {
    stmts.iter().any(|stmt| match stmt {
        Stmt::Aggregate { .. } => true,
        Stmt::If {
            then_body,
            else_body,
            ..
        } => has_aggregate_stmt(then_body) || has_aggregate_stmt(else_body),
        Stmt::For { body, .. } | Stmt::While { body, .. } => has_aggregate_stmt(body),
        _ => false,
    })
}

fn collect_return_names(stmts: &[Stmt], out: &mut BTreeSet<String>, all_simple: &mut bool) {
    for stmt in stmts {
        match stmt {
            Stmt::Return { value, .. } => {
                if let Expr::Name(n) = value {
                    out.insert(n.clone());
                } else {
                    *all_simple = false;
                }
            }
            Stmt::If {
                then_body,
                else_body,
                ..
            } => {
                collect_return_names(then_body, out, all_simple);
                collect_return_names(else_body, out, all_simple);
            }
            Stmt::For { body, .. } | Stmt::While { body, .. } => {
                collect_return_names(body, out, all_simple);
            }
            _ => {}
        }
    }
}

fn nullable_schema(schema: JsonValue) -> JsonValue {
    if let JsonValue::Object(mut m) = schema {
        if m.contains_key("type") {
            m.insert("nullable".to_string(), JsonValue::Bool(true));
            return JsonValue::Object(m);
        }
        return jobj(vec![(
            "anyOf",
            JsonValue::Array(vec![
                JsonValue::Object(m),
                jobj(vec![
                    ("type", jstr("object")),
                    ("nullable", JsonValue::Bool(true)),
                    ("enum", JsonValue::Array(vec![JsonValue::Null])),
                ]),
            ]),
        )]);
    }
    schema
}

pub(crate) fn query_included_fields(
    stmts: &[Stmt],
    page_entity: Option<&str>,
    entities: &BTreeMap<&str, &Entity>,
) -> BTreeMap<String, BTreeMap<String, String>> {
    let mut reads: BTreeMap<String, String> = BTreeMap::new();
    let mut includes_by_binding: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut page_binding: Option<String> = None;

    for stmt in stmts {
        if let Stmt::Where {
            binding,
            entity,
            includes,
            ..
        } = stmt
        {
            reads.insert(binding.clone(), entity.clone());
            if !includes.is_empty() {
                includes_by_binding.insert(binding.clone(), includes.clone());
            }
            if page_entity == Some(entity.as_str()) {
                page_binding = Some(binding.clone());
            }
        }
    }
    if includes_by_binding.is_empty() {
        return BTreeMap::new();
    }

    let returned_reads: BTreeSet<String> = if let Some(pb) = page_binding {
        let mut s = BTreeSet::new();
        s.insert(pb);
        s
    } else {
        let mut returned = BTreeSet::new();
        let mut all_simple = true;
        collect_return_names(stmts, &mut returned, &mut all_simple);
        if all_simple && returned.iter().all(|b| reads.contains_key(b)) {
            returned
        } else {
            reads.keys().cloned().collect()
        }
    };

    let mut out: BTreeMap<String, BTreeMap<String, String>> = BTreeMap::new();
    for (binding, inc_fields) in includes_by_binding {
        if !returned_reads.contains(&binding) {
            continue;
        }
        let Some(ent_name) = reads.get(&binding) else {
            continue;
        };
        let Some(ent) = entities.get(ent_name.as_str()) else {
            continue;
        };
        let entry = out.entry(ent_name.clone()).or_default();
        for inc_f in inc_fields {
            if let Some(fld) = ent.fields.iter().find(|f| f.name == inc_f) {
                let inner = unwrap_optional(&fld.type_name).unwrap_or(&fld.type_name);
                if let Some(target) = unwrap_ref(inner) {
                    entry.insert(inc_f, target.to_string());
                }
            }
        }
    }
    out
}

fn ensure_entity_schema(
    name: &str,
    entities: &BTreeMap<&str, &Entity>,
    schemas: &mut BTreeMap<String, JsonValue>,
    record_names: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    adt_names: &BTreeSet<String>,
) -> JsonValue {
    if !schemas.contains_key(name) {
        if let Some(ent) = entities.get(name) {
            let mut props = BTreeMap::new();
            let mut req = Vec::new();
            for f in &ent.fields {
                let col = snake_col(&f.name);
                props.insert(
                    col.clone(),
                    openapi_type(&f.type_name, record_names, refinements, adt_names),
                );
                req.push(JsonValue::Str(col));
            }
            schemas.insert(
                name.to_string(),
                jobj(vec![
                    ("type", jstr("object")),
                    ("required", JsonValue::Array(req)),
                    ("properties", JsonValue::Object(props)),
                ]),
            );
        }
    }
    jobj(vec![("$ref", jstr(&format!("#/components/schemas/{name}")))])
}

fn response_schema(
    type_name: &str,
    includes: &BTreeMap<String, BTreeMap<String, String>>,
    entities: &BTreeMap<&str, &Entity>,
    schemas: &mut BTreeMap<String, JsonValue>,
    record_names: &BTreeSet<String>,
    refinements: &BTreeMap<String, Refinement>,
    adt_names: &BTreeSet<String>,
) -> JsonValue {
    if let Some((entity, bound)) = unwrap_page(type_name) {
        return jobj(vec![
            ("type", jstr("object")),
            (
                "required",
                JsonValue::Array(vec![jstr("items"), jstr("next_cursor")]),
            ),
            (
                "properties",
                jobj(vec![
                    (
                        "items",
                        jobj(vec![
                            ("type", jstr("array")),
                            ("maxItems", JsonValue::Int(bound as i128)),
                            (
                                "items",
                                response_schema(
                                    entity,
                                    includes,
                                    entities,
                                    schemas,
                                    record_names,
                                    refinements,
                                    adt_names,
                                ),
                            ),
                        ]),
                    ),
                    (
                        "next_cursor",
                        jobj(vec![
                            ("type", jstr("string")),
                            ("nullable", JsonValue::Bool(true)),
                        ]),
                    ),
                ]),
            ),
        ]);
    }
    if let Some(inner) = unwrap_optional(type_name) {
        return nullable_schema(response_schema(
            inner,
            includes,
            entities,
            schemas,
            record_names,
            refinements,
            adt_names,
        ));
    }
    if let Some((elem, bound)) = unwrap_list(type_name) {
        return jobj(vec![
            ("type", jstr("array")),
            ("maxItems", JsonValue::Int(bound as i128)),
            (
                "items",
                response_schema(
                    elem,
                    includes,
                    entities,
                    schemas,
                    record_names,
                    refinements,
                    adt_names,
                ),
            ),
        ]);
    }
    if entities.contains_key(type_name) {
        let row = ensure_entity_schema(
            type_name,
            entities,
            schemas,
            record_names,
            refinements,
            adt_names,
        );
        if let Some(fields) = includes.get(type_name) {
            if !fields.is_empty() {
                let mut inc_props = BTreeMap::new();
                for (fname, target) in fields {
                    let t_ref = ensure_entity_schema(
                        target,
                        entities,
                        schemas,
                        record_names,
                        refinements,
                        adt_names,
                    );
                    inc_props.insert(fname.clone(), nullable_schema(t_ref));
                }
                let included = jobj(vec![
                    ("type", jstr("object")),
                    ("properties", JsonValue::Object(inc_props)),
                    ("additionalProperties", JsonValue::Bool(false)),
                ]);
                return jobj(vec![(
                    "allOf",
                    JsonValue::Array(vec![
                        row,
                        jobj(vec![
                            ("type", jstr("object")),
                            ("properties", jobj(vec![("included", included)])),
                        ]),
                    ]),
                )]);
            }
        }
        return row;
    }
    openapi_type(type_name, record_names, refinements, adt_names)
}

/// Build an OpenAPI 3.0.3 document for one system's contracts and queries.
pub fn emit_openapi_system(system: &System) -> JsonValue {
    let refinements: BTreeMap<String, Refinement> = system
        .refinements
        .iter()
        .map(|r| (r.name.clone(), r.clone()))
        .collect();
    let adt_names: BTreeSet<String> = system.adts.iter().map(|a| a.name.clone()).collect();
    let principal_names: BTreeSet<String> =
        system.principals.iter().map(|p| p.name.clone()).collect();
    let mut record_names: BTreeSet<String> =
        system.records.iter().map(|r| r.name.clone()).collect();
    record_names.extend(principal_names.iter().cloned());

    let mut paths: BTreeMap<String, JsonValue> = BTreeMap::new();
    for contract in &system.contracts {
        let path = format!("/{}", contract.name.to_lowercase());
        let mut props = BTreeMap::new();
        let mut required = Vec::new();
        for p in &contract.params {
            props.insert(
                p.name.clone(),
                openapi_type(&p.type_name, &record_names, &refinements, &adt_names),
            );
            required.push(JsonValue::Str(p.name.clone()));
        }

        let mut error_enum = Vec::new();
        let mut seen_codes = BTreeSet::new();
        collect_reject_codes(&contract.body, &mut error_enum, &mut seen_codes);
        for extra in [
            "IDEMPOTENCY_KEY_REUSED",
            "IDEMPOTENCY_CLAIM_LOST",
            "TRANSACTION_FAILURE",
        ] {
            error_enum.push(extra.to_string());
        }
        let error_schema = jobj(vec![
            ("type", jstr("object")),
            ("required", JsonValue::Array(vec![jstr("error")])),
            (
                "properties",
                jobj(vec![(
                    "error",
                    jobj(vec![
                        ("type", jstr("string")),
                        (
                            "enum",
                            JsonValue::Array(error_enum.into_iter().map(JsonValue::Str).collect()),
                        ),
                    ]),
                )]),
            ),
        ]);

        let responses = jobj(vec![
            (
                "200",
                jobj(vec![
                    ("description", jstr(&format!("{} succeeded", contract.name))),
                    (
                        "content",
                        jobj(vec![(
                            "application/json",
                            jobj(vec![(
                                "schema",
                                jobj(vec![("description", jstr("Contract result body"))]),
                            )]),
                        )]),
                    ),
                ]),
            ),
            (
                "400",
                jobj(vec![
                    ("description", jstr("Guard / validation rejection")),
                    (
                        "content",
                        jobj(vec![(
                            "application/json",
                            jobj(vec![("schema", error_schema.clone())]),
                        )]),
                    ),
                ]),
            ),
            (
                "404",
                jobj(vec![
                    ("description", jstr("Lookup miss")),
                    (
                        "content",
                        jobj(vec![(
                            "application/json",
                            jobj(vec![("schema", error_schema.clone())]),
                        )]),
                    ),
                ]),
            ),
            (
                "409",
                jobj(vec![
                    ("description", jstr("Idempotency conflict (ExactlyOnce)")),
                    (
                        "content",
                        jobj(vec![(
                            "application/json",
                            jobj(vec![("schema", error_schema.clone())]),
                        )]),
                    ),
                ]),
            ),
            (
                "500",
                jobj(vec![
                    ("description", jstr("Transaction failure")),
                    (
                        "content",
                        jobj(vec![("application/json", jobj(vec![("schema", error_schema)]))]),
                    ),
                ]),
            ),
        ]);

        let mut desc_parts = vec![format!("Loom contract `{}.{}`.", system.name, contract.name)];
        if !contract.guarantees.is_empty() {
            desc_parts.push(format!(
                "Execution capabilities: {}.",
                contract.guarantees.join(", ")
            ));
        }
        if let Some(ref idem) = contract.idempotency {
            desc_parts.push(format!("Idempotency key parameter: `{idem}`."));
        }
        desc_parts.push(
            "Honesty: execution capabilities are not Z3 serializability theorems.".to_string(),
        );

        paths.insert(
            path,
            jobj(vec![(
                "post",
                jobj(vec![
                    ("operationId", jstr(&contract.name)),
                    ("summary", jstr(&contract.name)),
                    ("description", jstr(&desc_parts.join(" "))),
                    ("tags", JsonValue::Array(vec![jstr(&system.name)])),
                    (
                        "requestBody",
                        jobj(vec![
                            ("required", JsonValue::Bool(true)),
                            (
                                "content",
                                jobj(vec![(
                                    "application/json",
                                    jobj(vec![(
                                        "schema",
                                        jobj(vec![
                                            ("type", jstr("object")),
                                            ("required", JsonValue::Array(required)),
                                            ("properties", JsonValue::Object(props)),
                                        ]),
                                    )]),
                                )]),
                            ),
                        ]),
                    ),
                    ("responses", responses),
                    ("x-lx-system", jstr(&system.name)),
                    ("x-lx-contract", jstr(&contract.name)),
                    (
                        "x-lx-guarantees",
                        JsonValue::Array(
                            contract
                                .guarantees
                                .iter()
                                .map(|g| jstr(g))
                                .collect(),
                        ),
                    ),
                    (
                        "x-lx-idempotency",
                        contract
                            .idempotency
                            .as_deref()
                            .map_or(JsonValue::Null, jstr),
                    ),
                ]),
            )]),
        );
    }

    let mut schemas: BTreeMap<String, JsonValue> = BTreeMap::new();
    for r in &system.records {
        let mut props = BTreeMap::new();
        let mut req = Vec::new();
        for f in &r.fields {
            props.insert(
                f.name.clone(),
                openapi_type(&f.type_name, &record_names, &refinements, &adt_names),
            );
            req.push(JsonValue::Str(f.name.clone()));
        }
        schemas.insert(
            r.name.clone(),
            jobj(vec![
                ("type", jstr("object")),
                ("required", JsonValue::Array(req)),
                ("properties", JsonValue::Object(props)),
            ]),
        );
    }
    for p in &system.principals {
        let mut props = BTreeMap::new();
        let mut req = Vec::new();
        for f in &p.fields {
            props.insert(
                f.name.clone(),
                openapi_type(&f.type_name, &record_names, &refinements, &adt_names),
            );
            req.push(JsonValue::Str(f.name.clone()));
        }
        schemas.insert(
            p.name.clone(),
            jobj(vec![
                ("type", jstr("object")),
                ("required", JsonValue::Array(req)),
                ("properties", JsonValue::Object(props)),
            ]),
        );
    }

    let entities: BTreeMap<&str, &Entity> = system
        .entities
        .iter()
        .map(|e| (e.name.as_str(), e))
        .collect();

    for query in &system.queries {
        let path = format!("/{}", query.name.to_lowercase());
        let mut props = BTreeMap::new();
        for p in &query.params {
            props.insert(
                p.name.clone(),
                openapi_type(&p.type_name, &record_names, &refinements, &adt_names),
            );
        }
        let principal_param = query
            .params
            .iter()
            .find(|p| principal_names.contains(&p.type_name))
            .map(|p| p.name.as_str());
        let mut parameters = Vec::new();
        for p in &query.params {
            if principal_param == Some(p.name.as_str()) {
                continue;
            }
            parameters.push(jobj(vec![
                ("name", jstr(&p.name)),
                ("in", jstr("query")),
                (
                    "required",
                    JsonValue::Bool(unwrap_optional(&p.type_name).is_none()),
                ),
                (
                    "schema",
                    props.get(&p.name).cloned().unwrap_or(JsonValue::Null),
                ),
            ]));
        }
        let page_info = unwrap_page(&query.return_type);
        if let Some((_, bound)) = page_info {
            parameters.push(jobj(vec![
                ("name", jstr("cursor")),
                ("in", jstr("query")),
                ("required", JsonValue::Bool(false)),
                ("schema", jobj(vec![("type", jstr("string"))])),
            ]));
            parameters.push(jobj(vec![
                ("name", jstr("limit")),
                ("in", jstr("query")),
                ("required", JsonValue::Bool(false)),
                ("schema", jobj(vec![("type", jstr("integer"))])),
                (
                    "description",
                    jstr(&format!("Requested page size, clamped to 1 through {bound}")),
                ),
            ]));
        }

        let includes = query_included_fields(
            &query.body,
            page_info.map(|(e, _)| e),
            &entities,
        );
        let schema_name = format!("{}.Response", query.name);
        let resp_schema = response_schema(
            &query.return_type,
            &includes,
            &entities,
            &mut schemas,
            &record_names,
            &refinements,
            &adt_names,
        );
        schemas.insert(schema_name.clone(), resp_schema);

        let mut reject_codes = Vec::new();
        if page_info.is_some() {
            reject_codes.push("INVALID_CURSOR");
        }
        if has_aggregate_stmt(&query.body) {
            reject_codes.push("AGGREGATE_OVERFLOW");
        }
        let reject = if reject_codes.is_empty() {
            jobj(vec![("description", jstr("Validation or authorization error"))])
        } else {
            let mut examples = BTreeMap::new();
            for code in reject_codes {
                examples.insert(
                    code.to_string(),
                    jobj(vec![("value", jobj(vec![("error", jstr(code))]))]),
                );
            }
            jobj(vec![
                ("description", jstr("Validation or authorization error")),
                (
                    "content",
                    jobj(vec![(
                        "application/json",
                        jobj(vec![
                            (
                                "schema",
                                jobj(vec![
                                    ("type", jstr("object")),
                                    ("required", JsonValue::Array(vec![jstr("error")])),
                                    (
                                        "properties",
                                        jobj(vec![("error", jobj(vec![("type", jstr("string"))]))]),
                                    ),
                                ]),
                            ),
                            ("examples", JsonValue::Object(examples)),
                        ]),
                    )]),
                ),
            ])
        };

        paths.insert(
            path,
            jobj(vec![(
                "get",
                jobj(vec![
                    ("operationId", jstr(&query.name)),
                    ("summary", jstr(&query.name)),
                    ("tags", JsonValue::Array(vec![jstr(&system.name)])),
                    ("x-lx-system", jstr(&system.name)),
                    ("x-lx-query", jstr(&query.name)),
                    ("x-lx-params", JsonValue::Object(props)),
                    ("parameters", JsonValue::Array(parameters)),
                    (
                        "responses",
                        jobj(vec![
                            (
                                "200",
                                jobj(vec![
                                    ("description", jstr("ReadOnly query response")),
                                    (
                                        "content",
                                        jobj(vec![(
                                            "application/json",
                                            jobj(vec![(
                                                "schema",
                                                jobj(vec![(
                                                    "$ref",
                                                    jstr(&format!("#/components/schemas/{schema_name}")),
                                                )]),
                                            )]),
                                        )]),
                                    ),
                                ]),
                            ),
                            ("400", reject),
                        ]),
                    ),
                ]),
            )]),
        );
    }

    let mut doc = BTreeMap::new();
    insert_str(&mut doc, "openapi", "3.0.3");
    doc.insert(
        "info".to_string(),
        jobj(vec![
            ("title", jstr(&format!("{} API", system.name))),
            ("version", jstr("0.1.0")),
            (
                "description",
                jstr(
                    "Generated from Language X contracts (proof-potent emit V2). Paths align with TypeScript Express routers. Not a proved UI surface; not sealed-mvp TCB.",
                ),
            ),
        ]),
    );
    doc.insert("paths".to_string(), JsonValue::Object(paths));
    if !schemas.is_empty() {
        doc.insert(
            "components".to_string(),
            jobj(vec![("schemas", JsonValue::Object(schemas))]),
        );
    }
    JsonValue::Object(doc)
}

fn json_escape_str(s: &str, out: &mut String) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                let code = c as u32;
                out.push_str(&format!("\\u{code:04x}"));
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// Deterministic 2-space pretty JSON printer matching `json.dumps(..., indent=2)`.
pub fn to_pretty_json(val: &JsonValue, indent: usize) -> String {
    let mut out = String::new();
    write_pretty(val, indent, &mut out);
    out
}

fn write_pretty(val: &JsonValue, indent: usize, out: &mut String) {
    match val {
        JsonValue::Null => out.push_str("null"),
        JsonValue::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        JsonValue::Int(i) => out.push_str(&i.to_string()),
        JsonValue::Float(f) => out.push_str(&f.to_string()),
        JsonValue::Str(s) => json_escape_str(s, out),
        JsonValue::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            for (i, item) in items.iter().enumerate() {
                for _ in 0..indent + 2 {
                    out.push(' ');
                }
                write_pretty(item, indent + 2, out);
                if i + 1 < items.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            for _ in 0..indent {
                out.push(' ');
            }
            out.push(']');
        }
        JsonValue::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            let len = map.len();
            for (i, (k, v)) in map.iter().enumerate() {
                for _ in 0..indent + 2 {
                    out.push(' ');
                }
                json_escape_str(k, out);
                out.push_str(": ");
                write_pretty(v, indent + 2, out);
                if i + 1 < len {
                    out.push(',');
                }
                out.push('\n');
            }
            for _ in 0..indent {
                out.push(' ');
            }
            out.push('}');
        }
    }
}

/// Merge systems into one OpenAPI 3.0.3 JSON document (pretty-printed + trailing newline).
pub fn emit_openapi_program(systems: &[System]) -> Result<String, String> {
    if systems.is_empty() {
        return Ok(String::new());
    }
    if systems.len() == 1 {
        return Ok(format!("{}\n", to_pretty_json(&emit_openapi_system(&systems[0]), 0)));
    }
    let mut merged = match emit_openapi_system(&systems[0]) {
        JsonValue::Object(m) => m,
        _ => unreachable!(),
    };
    for sys in &systems[1..] {
        let part = match emit_openapi_system(sys) {
            JsonValue::Object(m) => m,
            _ => unreachable!(),
        };
        if let (Some(JsonValue::Object(merged_paths)), Some(JsonValue::Object(part_paths))) =
            (merged.get_mut("paths"), part.get("paths"))
        {
            for (p, methods) in part_paths {
                if merged_paths.contains_key(p) {
                    return Err(format!("duplicate OpenAPI path {p}"));
                }
                merged_paths.insert(p.clone(), methods.clone());
            }
        }
        if let Some(JsonValue::Object(part_comp)) = part.get("components") {
            if let Some(JsonValue::Object(part_schemas)) = part_comp.get("schemas") {
                let comp = merged
                    .entry("components".to_string())
                    .or_insert_with(|| jobj(vec![("schemas", JsonValue::Object(BTreeMap::new()))]));
                if let JsonValue::Object(comp_map) = comp {
                    let schemas = comp_map
                        .entry("schemas".to_string())
                        .or_insert_with(|| JsonValue::Object(BTreeMap::new()));
                    if let JsonValue::Object(schema_map) = schemas {
                        for (k, v) in part_schemas {
                            schema_map.insert(k.clone(), v.clone());
                        }
                    }
                }
            }
        }
    }
    let titles: Vec<&str> = systems.iter().map(|s| s.name.as_str()).collect();
    if let Some(JsonValue::Object(info)) = merged.get_mut("info") {
        insert_str(info, "title", &format!("Language X API ({})", titles.join(", ")));
    }
    Ok(format!("{}\n", to_pretty_json(&JsonValue::Object(merged), 0)))
}
