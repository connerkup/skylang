//! Zero-dependency Wasm-safe Express route importer (`skylang import express`).

use std::collections::{BTreeMap, BTreeSet};

use super::{
    finalize_import, sanitize_field_name, singularize, to_pascal_case, ContractAction,
    ImportResult, ImportedContract, ImportedEntity, ImportedField, LiftTask,
};

fn is_auth_middleware(token: &str) -> bool {
    let lower = token.to_ascii_lowercase();
    [
        "auth",
        "jwt",
        "requireauth",
        "requireadmin",
        "requireuser",
        "authenticate",
        "protect",
        "guard",
        "verifytoken",
    ]
    .iter()
    .any(|kw| lower.contains(kw))
}

fn detect_external_io(body: &str) -> Vec<&'static str> {
    let lower = body.to_ascii_lowercase();
    let mut found = Vec::new();
    for (needle, label) in [
        ("fetch(", "fetch"),
        ("axios", "axios"),
        ("stripe", "stripe"),
        ("sendgrid", "sendgrid"),
        ("twilio", "twilio"),
        ("aws.", "aws"),
        ("s3.", "s3"),
    ] {
        if lower.contains(needle) {
            found.push(label);
        }
    }
    found
}

fn extract_request_fields(body: &str) -> Vec<String> {
    let mut fields = BTreeSet::new();
    for needle in ["req.body", "req.params", "req.query"] {
        let mut pos = 0;
        while let Some(rel) = body[pos..].find(needle) {
            let abs = pos + rel;
            let after = &body[abs + needle.len()..];
            if let Some(rest) = after.strip_prefix('.') {
                let ident: String = rest
                    .chars()
                    .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
                    .collect();
                if !ident.is_empty() && ident != "id" {
                    fields.insert(sanitize_field_name(&ident));
                }
            }
            if needle == "req.body" {
                let line_start = body[..abs].rfind('\n').map(|i| i + 1).unwrap_or(0);
                let prefix = &body[line_start..abs];
                if let (Some(ob), Some(cb)) = (prefix.rfind('{'), prefix.rfind('}')) {
                    if ob < cb {
                        for item in prefix[ob + 1..cb].split(',') {
                            let key = item
                                .split(':')
                                .next()
                                .unwrap_or("")
                                .split('=')
                                .next()
                                .unwrap_or("")
                                .trim();
                            if !key.is_empty()
                                && key.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
                            {
                                fields.insert(sanitize_field_name(key));
                            }
                        }
                    }
                }
            }
            pos = abs + needle.len();
        }
    }
    fields.into_iter().collect()
}

fn extract_controller_hint(rest_args: &str) -> Option<String> {
    let mut best: Option<String> = None;
    for part in rest_args.split(',') {
        let t = part.trim();
        if t.starts_with("async") || t.starts_with('(') || t.starts_with("function") {
            break;
        }
        let inner = if let Some(p) = t.find('(') {
            if let Some(end) = t.rfind(')') {
                t[p + 1..end].trim()
            } else {
                t
            }
        } else {
            t
        };
        if inner.contains('.')
            && !is_auth_middleware(inner)
            && inner
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '.')
        {
            best = Some(inner.to_string());
        }
    }
    best
}

fn extract_mount_prefixes(source: &str) -> Vec<String> {
    let mut prefixes = Vec::new();
    let mut pos = 0;
    while let Some(rel) = source[pos..].find(".use(") {
        let abs = pos + rel;
        let open_paren = abs + 4;
        if let Some((args, _)) = scan_balanced_call(source, open_paren) {
            if let Some((prefix, _)) = parse_route_string(&args) {
                if prefix.starts_with('/') && prefix != "/" && !prefixes.contains(&prefix) {
                    prefixes.push(prefix);
                }
            }
        }
        pos = abs + 5;
    }
    prefixes
}

fn infer_entity_and_contract(method: &str, route_path: &str) -> (String, String, ContractAction) {
    let segs: Vec<&str> = route_path
        .split('/')
        .filter(|s| !s.is_empty() && !s.eq_ignore_ascii_case("api") && !s.starts_with('v') || (s.starts_with('v') && !s[1..].chars().all(|c| c.is_ascii_digit())))
        .filter(|s| !s.is_empty())
        .collect();
    let static_segs: Vec<&str> = segs.iter().copied().filter(|s| !s.starts_with(':')).collect();
    let entity_raw = static_segs.first().copied().unwrap_or("resource");
    let entity = to_pascal_case(&singularize(entity_raw));
    let trailing_action = if static_segs.len() >= 2 {
        Some(to_pascal_case(static_segs.last().unwrap()))
    } else {
        None
    };

    let (contract, action) = match (method, trailing_action) {
        ("POST", Some(act)) => (format!("{act}{entity}"), ContractAction::Transition),
        ("POST", None) => (format!("Create{entity}"), ContractAction::Create),
        ("PUT", Some(act)) | ("PATCH", Some(act)) => {
            (format!("{act}{entity}"), ContractAction::Transition)
        }
        ("PUT", None) | ("PATCH", None) => (format!("Update{entity}"), ContractAction::Update),
        ("DELETE", _) => (format!("Delete{entity}"), ContractAction::Transition),
        _ => (format!("Get{entity}"), ContractAction::Touch),
    };
    (entity, contract, action)
}

fn scan_balanced_call(src: &str, open_paren: usize) -> Option<(String, usize)> {
    let chars: Vec<char> = src.chars().collect();
    if open_paren >= chars.len() || chars[open_paren] != '(' {
        return None;
    }
    let mut depth = 0usize;
    let mut quote: Option<char> = None;
    let mut i = open_paren;
    while i < chars.len() {
        let c = chars[i];
        if let Some(q) = quote {
            if c == '\\' {
                i += 2;
                continue;
            }
            if c == q {
                quote = None;
            }
            i += 1;
            continue;
        }
        if matches!(c, '\'' | '"' | '`') {
            quote = Some(c);
        } else if c == '(' {
            depth += 1;
        } else if c == ')' {
            depth -= 1;
            if depth == 0 {
                let inner: String = chars[open_paren + 1..i].iter().collect();
                return Some((inner, i));
            }
        }
        i += 1;
    }
    None
}

fn parse_route_string(args: &str) -> Option<(String, usize)> {
    let trimmed_start = args.len() - args.trim_start().len();
    let bytes = args.as_bytes();
    if trimmed_start >= bytes.len() {
        return None;
    }
    let q = bytes[trimmed_start] as char;
    if !matches!(q, '\'' | '"' | '`') {
        return None;
    }
    let rest = &args[trimmed_start + 1..];
    let end = rest.find(q)?;
    Some((rest[..end].to_string(), trimmed_start + 1 + end + 1))
}

/// Extract Express entities, contracts, auth presence, and lift tasks (Wasm-safe).
pub(crate) fn extract_express_routes(
    source: &str,
) -> (
    Vec<ImportedEntity>,
    Vec<ImportedContract>,
    bool,
    Vec<LiftTask>,
    Vec<String>,
    usize,
) {
    let mut entities_map: BTreeMap<String, ImportedEntity> = BTreeMap::new();
    let mut contracts: Vec<ImportedContract> = Vec::new();
    let mut used_contract_names: BTreeSet<String> = BTreeSet::new();
    let mut extra_tasks: Vec<LiftTask> = Vec::new();
    let mut warnings: Vec<String> = Vec::new();
    let mut any_auth = false;
    let mut route_count = 0usize;

    let mount_prefixes = extract_mount_prefixes(source);
    if !mount_prefixes.is_empty() {
        warnings.push(format!(
            "detected router mount prefix(es): {}",
            mount_prefixes.join(", ")
        ));
    }

    let methods = [
        (".get(", "GET"),
        (".post(", "POST"),
        (".put(", "PUT"),
        (".patch(", "PATCH"),
        (".delete(", "DELETE"),
    ];

    // Collect direct `.get('/path', ...)` calls plus chained `.route('/path').get(...).post(...)`.
    let mut raw_routes: Vec<(usize, &'static str, String, String)> = Vec::new();
    for (pat, verb) in methods {
        let mut search_from = 0;
        while let Some(rel) = source[search_from..].find(pat) {
            let abs = search_from + rel;
            let open_paren = abs + pat.len() - 1;
            if let Some((call_args, _end)) = scan_balanced_call(source, open_paren) {
                if let Some((route_path, after_path)) = parse_route_string(&call_args) {
                    if route_path.starts_with('/') {
                        raw_routes.push((abs, verb, route_path, call_args[after_path..].to_string()));
                    }
                }
            }
            search_from = abs + pat.len();
        }
    }

    let mut rsearch = 0;
    while let Some(rel) = source[rsearch..].find(".route(") {
        let abs = rsearch + rel;
        let open_paren = abs + 6;
        if let Some((route_args, end_paren)) = scan_balanced_call(source, open_paren) {
            if let Some((route_path, _)) = parse_route_string(&route_args) {
                if route_path.starts_with('/') {
                    let mut chain_pos = end_paren + 1;
                    while chain_pos < source.len() {
                        let tail = source[chain_pos..].trim_start();
                        let ws = source[chain_pos..].len() - tail.len();
                        let mut matched_verb: Option<(&str, &'static str)> = None;
                        for (pat, verb) in methods {
                            if tail.starts_with(pat) {
                                matched_verb = Some((pat, verb));
                                break;
                            }
                        }
                        let Some((pat, verb)) = matched_verb else {
                            break;
                        };
                        let m_open = chain_pos + ws + pat.len() - 1;
                        let Some((m_args, m_end)) = scan_balanced_call(source, m_open) else {
                            break;
                        };
                        raw_routes.push((m_open, verb, route_path.clone(), m_args));
                        chain_pos = m_end + 1;
                    }
                }
            }
        }
        rsearch = abs + 7;
    }

    raw_routes.sort_by_key(|r| r.0);

    for (_pos, verb, route_path, after_path_raw) in raw_routes {
        route_count += 1;
        let rest_args = after_path_raw.trim_start();
        let rest_args = rest_args.strip_prefix(',').unwrap_or(rest_args);
        let handler_start = rest_args
            .find("async")
            .or_else(|| rest_args.find('('))
            .or_else(|| rest_args.find("function"))
            .unwrap_or(rest_args.len());
        let middleware_slice = &rest_args[..handler_start];
        let body_slice = &rest_args[handler_start..];
        let controller_hint = extract_controller_hint(rest_args);
        let has_auth = middleware_slice
            .split(|c: char| !c.is_ascii_alphanumeric() && c != '_')
            .any(|tok| !tok.is_empty() && is_auth_middleware(tok));
        if has_auth {
            any_auth = true;
        }
        let body_fields = extract_request_fields(body_slice);
        let ext_io = detect_external_io(body_slice);
        let (entity_name, base_contract, action) = infer_entity_and_contract(verb, &route_path);

        let ent = entities_map
            .entry(entity_name.clone())
            .or_insert_with(|| ImportedEntity {
                name: entity_name.clone(),
                source_name: route_path.clone(),
                fields: vec![
                    ImportedField {
                        name: "id".to_string(),
                        source_name: None,
                        loom_type: "UUID".to_string(),
                        original_type: "route-id".to_string(),
                        nullable: false,
                        is_primary_key: true,
                        is_unique: true,
                        fk_target: None,
                        enum_values: Vec::new(),
                    },
                    ImportedField {
                        name: "status".to_string(),
                        source_name: None,
                        loom_type: "Enum(Active, Archived)".to_string(),
                        original_type: "inferred".to_string(),
                        nullable: false,
                        is_primary_key: false,
                        is_unique: false,
                        fk_target: None,
                        enum_values: vec!["Active".to_string(), "Archived".to_string()],
                    },
                ],
                invariants: Vec::new(),
                uniques: Vec::new(),
                indexes: Vec::new(),
            });

        for bf in &body_fields {
            if bf == "id" || ent.fields.iter().any(|f| f.name == *bf) {
                continue;
            }
            let lower = bf.to_ascii_lowercase();
            let loom_ty = if lower.contains("amount") || lower.contains("price") || lower.contains("total") {
                "Currency(USD)"
            } else if lower.contains("qty") || lower.contains("count") || lower.contains("balance") {
                "Quantity"
            } else if lower.ends_with("id") {
                "UUID"
            } else {
                "String"
            };
            ent.fields.push(ImportedField {
                name: bf.clone(),
                source_name: None,
                loom_type: loom_ty.to_string(),
                original_type: "req".to_string(),
                nullable: false,
                is_primary_key: false,
                is_unique: false,
                fk_target: None,
                enum_values: Vec::new(),
            });
        }

        if has_auth {
            extra_tasks.push(LiftTask {
                id: String::new(),
                category: "policy".to_string(),
                priority: "high".to_string(),
                target: format!("{verb} {route_path}"),
                reason: "Auth middleware detected on route; confirm entity read/write policy and actor role guard.".to_string(),
                suggested_lx: format!(
                    "policy tenantIsolation on {entity_name}: actor.orgId == row.orgId || actor.role == Admin"
                ),
            });
        }
        if !ext_io.is_empty() {
            extra_tasks.push(LiftTask {
                id: String::new(),
                category: "fabric_boundary".to_string(),
                priority: "high".to_string(),
                target: format!("{verb} {route_path}"),
                reason: format!(
                    "External side-effect call(s) detected ({}); isolate behind an effect fabric and durable workflow.",
                    ext_io.join(", ")
                ),
                suggested_lx: format!(
                    "fabric {}Adapter (typescript) from \"./{}_adapter.ts\" {{ effect fn execute(payload: String) -> String }}",
                    to_pascal_case(ext_io[0]),
                    ext_io[0]
                ),
            });
        }

        if verb == "GET" {
            let reason = match controller_hint {
                Some(ref h) => format!("Read route handled by `{h}`; mapped to lift_plan because constructive E3 defers verified queries to Z3."),
                None => "Read route mapped to lift_plan because constructive E3 defers verified queries to Z3.".to_string(),
            };
            extra_tasks.push(LiftTask {
                id: String::new(),
                category: "query".to_string(),
                priority: "medium".to_string(),
                target: format!("GET {route_path}"),
                reason,
                suggested_lx: format!(
                    "query List{entity_name}s() -> Page<{entity_name}, 20> {{ from Db.{entity_name} }}"
                ),
            });
            continue;
        }

        let mut cname = base_contract.clone();
        let mut suffix = 2usize;
        while used_contract_names.contains(&cname) {
            cname = format!("{base_contract}{suffix}");
            suffix += 1;
        }
        used_contract_names.insert(cname.clone());

        let reason = match controller_hint {
            Some(ref h) => format!("Starter contract preserves route shape for handler `{h}`; port validation guards and state transitions."),
            None => "Starter contract preserves route shape only; port validation guards and state transitions from handler body.".to_string(),
        };
        extra_tasks.push(LiftTask {
            id: String::new(),
            category: "contract_logic".to_string(),
            priority: "high".to_string(),
            target: format!("{cname} ({verb} {route_path})"),
            reason,
            suggested_lx: format!("contract {cname}(...) {{ guarantee: Atomic; onExecute {{ ... }} }}"),
        });

        contracts.push(ImportedContract {
            name: cname,
            entity: entity_name,
            method: verb.to_string(),
            path: route_path,
            params: Vec::new(),
            action,
            requires_auth: has_auth,
            has_external_io: !ext_io.is_empty(),
        });
    }

    (
        entities_map.into_values().collect(),
        contracts,
        any_auth,
        extra_tasks,
        warnings,
        route_count,
    )
}

/// Import Express/TypeScript route registrations into a verified starter `.lx` spec and lift plan.
pub fn import_express(source: &str, system_name: Option<&str>) -> Result<ImportResult, String> {
    let (mut entities, contracts, any_auth, extra_tasks, mut warnings, route_count) =
        extract_express_routes(source);
    if route_count == 0 {
        return Err("no Express route registrations (.get/.post/.put/.patch/.delete) found".to_string());
    }
    if entities.is_empty() {
        warnings.push("no entity inferred from routes; synthesized Resource placeholder".to_string());
        entities.push(ImportedEntity {
            name: "Resource".to_string(),
            source_name: "synthesized".to_string(),
            fields: vec![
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
                ImportedField {
                    name: "status".to_string(),
                    source_name: None,
                    loom_type: "Enum(Active, Archived)".to_string(),
                    original_type: "synthesized".to_string(),
                    nullable: false,
                    is_primary_key: false,
                    is_unique: false,
                    fk_target: None,
                    enum_values: vec!["Active".to_string(), "Archived".to_string()],
                },
            ],
            invariants: Vec::new(),
            uniques: Vec::new(),
            indexes: Vec::new(),
        });
    }

    let sys_name = system_name
        .map(to_pascal_case)
        .unwrap_or_else(|| "ImportedExpressSystem".to_string());

    Ok(finalize_import(
        "express",
        sys_name,
        entities,
        contracts,
        any_auth,
        extra_tasks,
        warnings,
    ))
}
