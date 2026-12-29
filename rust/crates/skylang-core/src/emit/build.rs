//! Zero-dependency native Rust full-stack application builder (`R2-C2`).
//!
//! Port of `src/skylang/build.py` (`server.ts`, `client.ts`, static runtime
//! templates, `package.json`, `tsconfig.json`, `Dockerfile`, `docker-compose.yml`,
//! `build_manifest.json`). Wasm-safe: no filesystem or process access.

use std::collections::{BTreeMap, BTreeSet};

use skylang_e3::json::JsonValue;

use crate::ast::{DofSpec, Entity, Expr, Principal, Program, Refinement, Stmt, System};
use crate::ergonomics::desugar_ergonomics;

use super::openapi::{collect_reject_codes, emit_openapi_program, has_aggregate_stmt, query_included_fields};
use super::screens::{emit_screen_files, emit_ui_ir_json};
use super::sql::emit_sql;
use super::typescript::{
    emit_adt_decl, emit_contract_result_construct, emit_principal_decl, emit_record_decl,
    emit_stitch_decl, emit_typescript_program, field_enum_args, json_quote, router_name, ts_type,
};
use super::{
    inline_defs_in_program, snake_col, split_type_head_and_args, unwrap_list, unwrap_optional,
    unwrap_page,
};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BuildError {
    pub code: String,
    pub message: String,
}

impl BuildError {
    fn new(code: impl Into<String>, message: impl Into<String>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct ExternalBuildAssets {
    pub wasm_modules: BTreeMap<String, Vec<u8>>,
    pub fabric_files: BTreeMap<String, Vec<u8>>,
    pub fabric_manifest: Vec<JsonValue>,
    pub ts_fabric_sources: Vec<String>,
    pub ts_manifest_dirs: Vec<String>,
    pub has_py_manifest: bool,
}

#[derive(Debug, Clone)]
pub struct BuildBundle {
    pub system: String,
    pub files: BTreeMap<String, String>,
    pub binary_files: BTreeMap<String, Vec<u8>>,
}

fn camel_case(name: &str) -> String {
    let mut chars = name.chars();
    match chars.next() {
        Some(c) => {
            let mut out = String::new();
            for lc in c.to_lowercase() {
                out.push(lc);
            }
            out.push_str(chars.as_str());
            out
        }
        None => String::new(),
    }
}

fn principal_field_specs_json(
    p_decl: Option<&Principal>,
    refinements: &BTreeMap<String, Refinement>,
) -> String {
    let Some(p) = p_decl else {
        return "[]".to_string();
    };
    let mut items = Vec::new();
    for fld in &p.fields {
        let mut tname = fld.type_name.as_str();
        let mut targs = field_enum_args(fld);
        let mut seen = BTreeSet::new();
        while let Some(rf) = refinements.get(tname) {
            if !seen.insert(tname) {
                break;
            }
            tname = rf.base_type.as_str();
            let (_, rargs) = split_type_head_and_args(&rf.base_type);
            targs = rargs.into_iter().map(str::to_string).collect();
        }
        let (head, _) = split_type_head_and_args(tname);
        let mut entry = format!(
            "{{\"name\": {}, \"type\": {}",
            json_quote(&fld.name),
            json_quote(head)
        );
        if head == "Enum" && !targs.is_empty() {
            let vals: Vec<String> = targs.iter().map(|v| json_quote(v)).collect();
            entry.push_str(&format!(", \"enumValues\": [{}]", vals.join(", ")));
        }
        entry.push('}');
        items.push(entry);
    }
    format!("[{}]", items.join(", "))
}

fn format_json_str_array(items: &[String]) -> String {
    let inner: Vec<String> = items.iter().map(|s| json_quote(s)).collect();
    format!("[{}]", inner.join(", "))
}

fn cron_arg_json(expr: &Expr) -> String {
    match expr {
        Expr::BoolLit(b) => if *b { "true" } else { "false" }.to_string(),
        Expr::NullLit => "null".to_string(),
        Expr::IntLit(i) => i.to_string(),
        Expr::DecimalLit(d) => d.clone(),
        Expr::StrLit(s) => json_quote(s),
        Expr::Name(n) => json_quote(n),
        other => json_quote(&other.to_source()),
    }
}

fn query_page_binding(stmts: &[Stmt], return_type: &str) -> Option<String> {
    if unwrap_page(return_type).is_none() {
        return None;
    }
    let mut wheres = BTreeSet::new();
    for st in stmts {
        if let Stmt::Where { binding, .. } = st {
            wheres.insert(binding.as_str());
        }
        if let Stmt::Return {
            value: Expr::Name(n), ..
        } = st
        {
            if wheres.contains(n.as_str()) {
                return Some(n.clone());
            }
        }
    }
    None
}

fn contract_reject_codes(system: &System, stmts: &[Stmt]) -> Vec<String> {
    let mut out = Vec::new();
    let mut seen = BTreeSet::new();
    collect_reject_codes(stmts, &mut out, &mut seen);
    // Check if any mutated entity has pairwise invariant or partial unique index
    let mut mutated: BTreeSet<&str> = BTreeSet::new();
    let mut bindings: BTreeMap<&str, &str> = BTreeMap::new();
    fn walk<'a>(stmts: &'a [Stmt], bindings: &mut BTreeMap<&'a str, &'a str>, mutated: &mut BTreeSet<&'a str>) {
        for st in stmts {
            match st {
                Stmt::Lookup { binding, entity, .. } | Stmt::Construct { binding, entity, .. } => {
                    bindings.insert(binding.as_str(), entity.as_str());
                }
                Stmt::Assign { target: Expr::Field(obj, _), .. } => {
                    if let Expr::Name(b) = obj.as_ref() {
                        mutated.insert(b.as_str());
                    }
                }
                Stmt::If { then_body, else_body, .. } => {
                    walk(then_body, bindings, mutated);
                    walk(else_body, bindings, mutated);
                }
                Stmt::For { body, .. } | Stmt::While { body, .. } => walk(body, bindings, mutated),
                _ => {}
            }
        }
    }
    walk(stmts, &mut bindings, &mut mutated);
    for b in mutated {
        if let Some(ent_name) = bindings.get(b) {
            if let Some(ent) = system.entities.iter().find(|e| e.name == *ent_name) {
                if ent.uniques.iter().any(|u| u.where_expr.is_some()) {
                    if seen.insert("DUPLICATE_RESOURCE".to_string()) {
                        out.push("DUPLICATE_RESOURCE".to_string());
                    }
                }
            }
        }
    }
    out
}

fn query_reject_codes_list(stmts: &[Stmt], return_type: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut seen = BTreeSet::new();
    collect_reject_codes(stmts, &mut out, &mut seen);
    if has_aggregate_stmt(stmts) && seen.insert("AGGREGATE_OVERFLOW".to_string()) {
        out.push("AGGREGATE_OVERFLOW".to_string());
    }
    if unwrap_page(return_type).is_some() && seen.insert("INVALID_CURSOR".to_string()) {
        out.push("INVALID_CURSOR".to_string());
    }
    out
}

pub fn emit_infrastructure_ts() -> &'static str {
    INFRASTRUCTURE_TS
}

pub fn emit_auth_ts() -> &'static str {
    AUTH_TS
}

pub fn emit_migrate_ts() -> &'static str {
    MIGRATE_TS
}

pub fn emit_outbox_worker_ts() -> &'static str {
    OUTBOX_WORKER_TS
}

pub fn emit_workflow_worker_ts() -> &'static str {
    WORKFLOW_WORKER_TS
}

pub fn emit_package_json(
    system_name: &str,
    has_ts_fabric: bool,
    ts_manifest_dirs: &[String],
) -> String {
    let pkg_name = format!("skylang-{}-service", system_name.to_lowercase());
    let build_cmd = if has_ts_fabric {
        "tsc && tsc -p tsconfig.fabrics.json"
    } else {
        "tsc"
    };
    let postinstall = if ts_manifest_dirs.is_empty() {
        String::new()
    } else {
        let joined: Vec<String> = ts_manifest_dirs
            .iter()
            .map(|d| format!("npm --prefix {d} install"))
            .collect();
        format!(",\n    \"postinstall\": {}", json_quote(&joined.join(" && ")))
    };
    format!(
        "{{\n  \"name\": {},\n  \"version\": \"0.1.0\",\n  \"private\": true,\n  \"scripts\": {{\n    \"build\": \"{build_cmd}\",\n    \"migrate\": \"node dist/migrate.js\",\n    \"start\": \"node dist/server.js\"{postinstall}\n  }},\n  \"dependencies\": {{\n    \"express\": \"^5.2.1\",\n    \"knex\": \"^3.3.0\",\n    \"pg\": \"^8.22.0\"\n  }},\n  \"devDependencies\": {{\n    \"@types/express\": \"^5.0.6\",\n    \"@types/node\": \"^26.1.1\",\n    \"@types/pg\": \"^8.15.6\",\n    \"typescript\": \"^5.9.3\"\n  }}\n}}\n",
        json_quote(&pkg_name)
    )
}

pub fn emit_tsconfig_json(has_ts_fabric: bool, fabric_sources: Option<&[String]>) -> String {
    let module = if has_ts_fabric { "NodeNext" } else { "commonjs" };
    let resolution = if has_ts_fabric { "NodeNext" } else { "node" };
    if let Some(files) = fabric_sources {
        let f_arr: Vec<String> = files.iter().map(|s| json_quote(s)).collect();
        return format!(
            "{{\n  \"compilerOptions\": {{\n    \"target\": \"ES2022\",\n    \"module\": \"{module}\",\n    \"moduleResolution\": \"{resolution}\",\n    \"strict\": false,\n    \"esModuleInterop\": true,\n    \"skipLibCheck\": true,\n    \"types\": [\n      \"node\"\n    ]\n  }},\n  \"files\": [\n    {}\n  ]\n}}\n",
            f_arr.join(",\n    ")
        );
    }
    format!(
        "{{\n  \"compilerOptions\": {{\n    \"target\": \"ES2022\",\n    \"module\": \"{module}\",\n    \"moduleResolution\": \"{resolution}\",\n    \"strict\": false,\n    \"esModuleInterop\": true,\n    \"skipLibCheck\": true,\n    \"types\": [\n      \"node\"\n    ],\n    \"outDir\": \"dist\"\n  }},\n  \"include\": [\n    \"*.ts\"\n  ]\n}}\n"
    )
}

pub fn emit_dockerfile(
    has_ui: bool,
    has_py_manifest: bool,
    ts_manifest_dirs: &[String],
) -> String {
    let py_stage = if has_py_manifest {
        "RUN pip install --no-cache-dir -r fabrics/*/requirements.txt 2>/dev/null || true\n"
    } else {
        ""
    };
    let ui_copy = if has_ui {
        "COPY --from=build /app/ui ./ui\n"
    } else {
        ""
    };
    let ts_manifests: String = ts_manifest_dirs
        .iter()
        .map(|d| format!("COPY {d}/package.json ./{d}/\n"))
        .collect();
    format!(
        "FROM node:20-alpine AS build\nWORKDIR /app\nCOPY package.json tsconfig.json ./\n{ts_manifests}RUN npm install\nCOPY . .\nRUN npm run build\n\nFROM node:20-alpine\nWORKDIR /app\nENV NODE_ENV=production\nCOPY --from=build /app/package.json ./\nCOPY --from=build /app/node_modules ./node_modules\nCOPY --from=build /app/dist ./dist\nCOPY --from=build /app/migrations ./migrations\nCOPY --from=build /app/wasm ./wasm\nCOPY --from=build /app/fabrics ./fabrics\n{ui_copy}{py_stage}EXPOSE 3000\nCMD [\"node\", \"dist/server.js\"]\n"
    )
}

pub fn emit_docker_compose(has_workflows: bool) -> String {
    let wf_svc = if has_workflows {
        "\n  workflow_worker:\n    build: .\n    command: [\"node\", \"dist/workflow_worker.js\"]\n    environment:\n      DATABASE_URL: postgresql://lx:lx@postgres:5432/lx\n    depends_on:\n      postgres:\n        condition: service_healthy\n"
    } else {
        ""
    };
    format!(
        "services:\n  postgres:\n    image: postgres:16-alpine\n    environment:\n      POSTGRES_USER: lx\n      POSTGRES_PASSWORD: lx\n      POSTGRES_DB: lx\n    healthcheck:\n      test: [\"CMD-SHELL\", \"pg_isready -U lx -d lx\"]\n      interval: 5s\n      timeout: 3s\n      retries: 10\n  api:\n    build: .\n    ports:\n      - \"3000:3000\"\n    environment:\n      DATABASE_URL: postgresql://lx:lx@postgres:5432/lx\n    depends_on:\n      postgres:\n        condition: service_healthy\n  outbox_worker:\n    build: .\n    command: [\"node\", \"dist/outbox_worker.js\"]\n    environment:\n      DATABASE_URL: postgresql://lx:lx@postgres:5432/lx\n    depends_on:\n      postgres:\n        condition: service_healthy{wf_svc}"
    )
}

pub fn emit_server_ts(
    system: &System,
    openapi_json_str: &str,
    wasm_names: &[String],
) -> String {
    let principals: BTreeMap<&str, &Principal> =
        system.principals.iter().map(|p| (p.name.as_str(), p)).collect();
    let refinements: BTreeMap<String, Refinement> = system
        .refinements
        .iter()
        .map(|r| (r.name.clone(), r.clone()))
        .collect();

    let mut router_imports: Vec<String> = Vec::new();
    let mut middleware_mounts: Vec<String> = Vec::new();
    let mut router_mounts: Vec<String> = Vec::new();
    let mut contract_names: Vec<String> = Vec::new();
    let mut query_names: Vec<String> = Vec::new();

    for c in &system.contracts {
        let rname = router_name(&c.name);
        router_imports.push(rname.clone());
        contract_names.push(c.name.clone());
        if let Some(pp) = c.params.iter().find(|p| principals.contains_key(p.type_name.as_str())) {
            let p_decl = principals.get(pp.type_name.as_str()).copied();
            let req_json = principal_field_specs_json(p_decl, &refinements);
            middleware_mounts.push(format!(
                "  app.post(\"/{}\", requirePrincipalMiddleware({}, {req_json}, getSecret, false));",
                c.name.to_lowercase(),
                json_quote(&pp.name)
            ));
        }
        router_mounts.push(format!("  app.use({rname});"));
    }

    for q in &system.queries {
        let rname = router_name(&q.name);
        router_imports.push(rname.clone());
        query_names.push(q.name.clone());
        if let Some(pp) = q.params.iter().find(|p| principals.contains_key(p.type_name.as_str())) {
            let p_decl = principals.get(pp.type_name.as_str()).copied();
            let req_json = principal_field_specs_json(p_decl, &refinements);
            middleware_mounts.push(format!(
                "  app.get(\"/{}\", requirePrincipalMiddleware({}, {req_json}, getSecret, true));",
                q.name.to_lowercase(),
                json_quote(&pp.name)
            ));
        }
        router_mounts.push(format!("  app.use({rname});"));
    }

    let mut seam_names: Vec<String> = Vec::new();
    let mut seam_routes: Vec<String> = Vec::new();
    for s in &system.seams {
        if s.binds.is_none() {
            continue;
        }
        let runner_cls = format!("{}Runner", s.name);
        router_imports.push(runner_cls.clone());
        seam_names.push(s.name.clone());
        let slug = camel_case(&s.name);
        let ctor_args: Vec<String> = s
            .params
            .iter()
            .map(|p| {
                if matches!(p.type_name.as_str(), "Int" | "Quantity" | "Currency" | "Timestamp") {
                    format!("(params.{} ?? 0)", p.name)
                } else {
                    format!("(params.{} ?? '')", p.name)
                }
            })
            .collect();
        let sname_q = json_quote(&s.name);
        seam_routes.push(format!(
            "  const _sse_{} = new Set<express.Response>();\n  app.get(\"/api/seams/{slug}/events\", (_req, res) => {{\n    res.setHeader(\"content-type\", \"text/event-stream\");\n    res.setHeader(\"cache-control\", \"no-cache\");\n    res.setHeader(\"connection\", \"keep-alive\");\n    res.write(\": connected\\n\\n\");\n    _sse_{}.add(res);\n    _req.on(\"close\", () => {{ _sse_{}.delete(res); }});\n  }});\n  app.post(\"/api/seams/{slug}\", async (req, res) => {{\n    try {{\n      const body = (req.body || {{}}) as Record<string, any>;\n      const event = body.event ?? body;\n      const params = (body.params || {{}}) as Record<string, any>;\n      if (!event || typeof event.type !== \"string\") {{\n        return res.status(400).json({{ ok: false, error: \"INVALID_STITCH_EVENT\" }});\n      }}\n      const runner = new {runner_cls}({});\n      await runner.send(event);\n      const frame = `event: stitch\\ndata: ${{JSON.stringify({{ seam: {sname_q}, event, ok: true }})}}\\n\\n`;\n      for (const clientRes of _sse_{}) {{\n        try {{ clientRes.write(frame); }} catch {{ _sse_{}.delete(clientRes); }}\n      }}\n      return res.json({{ ok: true, seam: {sname_q}, eventType: event.type }});\n    }} catch (err: any) {{\n      const status = typeof err?.status === \"number\" ? err.status : 500;\n      return res.status(status).json({{ ok: false, error: err?.code || err?.message || \"SEAM_FAILED\" }});\n    }}\n  }});",
            s.name, s.name, s.name, ctor_args.join(", "), s.name, s.name
        ));
    }

    let mut seam_block = if seam_routes.is_empty() {
        String::new()
    } else {
        format!("\n{}", seam_routes.join("\n"))
    };

    let mut workflow_names: Vec<String> = Vec::new();
    let mut workflow_routes: Vec<String> = Vec::new();
    for wf in &system.workflows {
        let fn_name = format!("run{}Workflow", wf.name);
        router_imports.push(fn_name.clone());
        workflow_names.push(wf.name.clone());
        let slug = camel_case(&wf.name);
        let principal_override = if let Some(pp) = wf.params.iter().find(|p| principals.contains_key(p.type_name.as_str())) {
            let p_decl = principals.get(pp.type_name.as_str()).copied();
            let req_json = principal_field_specs_json(p_decl, &refinements);
            middleware_mounts.push(format!(
                "  app.post(\"/api/workflows/{slug}\", requirePrincipalMiddleware({}, {req_json}, getSecret, false));",
                json_quote(&pp.name)
            ));
            format!(
                "\n      wfInput[{}] = (res.locals as Record<string, unknown>)[SKYLANG_PRINCIPAL_LOCAL];",
                json_quote(&pp.name)
            )
        } else {
            String::new()
        };
        workflow_routes.push(format!(
            "  app.post(\"/api/workflows/{slug}\", async (req, res) => {{\n    try {{\n      const rawBody = (req.body || {{}}) as Record<string, any>;\n      const {{ runId, crashAfterStep, ...wfInput }} = rawBody;{principal_override}\n      const out = await {fn_name}(wfInput as any, {{ runId, crashAfterStep }});\n      return res.json(out);\n    }} catch (err: any) {{\n      const status = typeof err?.status === \"number\" ? err.status : 500;\n      return res.status(status).json({{ ok: false, error: err?.code || err?.message || \"WORKFLOW_FAILED\" }});\n    }}\n  }});"
        ));
    }
    if !workflow_routes.is_empty() {
        router_imports.push("resumePendingWorkflows".to_string());
        workflow_routes.push(WORKFLOW_RESUME_ROUTES.to_string());
        seam_block.push('\n');
        seam_block.push_str(&workflow_routes.join("\n"));
    }

    let mut mw_block = middleware_mounts.join("\n");
    if !mw_block.is_empty() {
        mw_block.push('\n');
    }
    let fabric_metrics = if system.fabrics.iter().any(|f| f.lang != "forge") {
        router_imports.push("getFabricMetrics".to_string());
        " + getFabricMetrics()"
    } else {
        ""
    };

    let mut cron_entries_ts = Vec::new();
    for cr in &system.crons {
        let args_js: Vec<String> = cr
            .args
            .iter()
            .map(|(k, v)| format!("{k}: {}", cron_arg_json(v)))
            .collect();
        let run_js = if cr.action_kind == "invoke" {
            let exec_name = format!("{}Execute", router_name(&cr.target));
            if !router_imports.contains(&exec_name) {
                router_imports.push(exec_name.clone());
            }
            format!("async () => {{ await {exec_name}({{ {} }}); }}", args_js.join(", "))
        } else {
            let fn_name = format!("run{}Workflow", cr.target);
            if !router_imports.contains(&fn_name) {
                router_imports.push(fn_name.clone());
            }
            format!("async () => {{ await {fn_name}({{ {} }} as any, {{}}); }}", args_js.join(", "))
        };
        cron_entries_ts.push(format!(
            "  {{ name: {}, schedule: {}, target: {}, run: {run_js} }},",
            json_quote(&cr.name),
            json_quote(&cr.schedule),
            json_quote(&cr.target)
        ));
    }
    let (crypto_imports, cron_block, cron_route_block, cron_cond, cron_start) = if cron_entries_ts.is_empty() {
        ("randomBytes", String::new(), String::new(), "false", "")
    } else {
        (
            "randomBytes, timingSafeEqual",
            format!("\nexport const CRON_JOBS = [\n{}\n];\n\n{CRON_HELPERS}", cron_entries_ts.join("\n")),
            CRON_ROUTE.to_string(),
            "opts?.enableCron || process.env.SKYLANG_ENABLE_CRON === '1'",
            "startCronScheduler();",
        )
    };

    let imports_csv = router_imports.join(", ");
    let mounts_block = router_mounts.join("\n");
    let sys_q = json_quote(&system.name);
    let oa_trimmed = openapi_json_str.trim_end();

    format!(
        "/**\n * Production Express server generated by `skylang build`.\n */\n\nimport express from \"express\";\nimport {{ {crypto_imports} }} from \"node:crypto\";\nimport {{ db }} from \"./infrastructure\";\nimport {{\n  SKYLANG_PRINCIPAL_LOCAL,\n  requirePrincipalMiddleware,\n  signJwtHs256,\n  verifyJwtHs256,\n}} from \"./auth\";\nimport {{ {imports_csv} }} from \"./routers\";\n\nexport {{ signJwtHs256, verifyJwtHs256 }};\n\nexport const OPENAPI_SPEC = {oa_trimmed};\n{cron_block}\nexport interface CreateAppOptions {{\n  jwtSecret?: string;\n  cronSecret?: string;\n  enableCron?: boolean;\n  beforeJson?: (app: express.Express) => void;\n  registerRoutes?: (app: express.Express, ctx: {{ db: typeof db; jwtSecret: () => string }}) => void;\n}}\n\nexport function createApp(opts?: CreateAppOptions): express.Express {{\n  const app = express();\n  opts?.beforeJson?.(app);\n  app.use(express.json());\n\n  const getSecret = () =>\n    opts?.jwtSecret || process.env.JWT_SECRET || \"skylang-dev-secret\";\n\n  const metrics = {{\n    httpRequests: 0,\n    durationMsSum: 0,\n    durationMsCount: 0,\n    invariantRejects: 0,\n    workflowRuns: 0,\n  }};\n\n  app.use((req, res, next) => {{\n    const t0 = Date.now();\n    const rawTp = String(req.headers[\"traceparent\"] || \"\").trim();\n    const traceparent = rawTp || `00-${{randomBytes(16).toString(\"hex\")}}-${{randomBytes(8).toString(\"hex\")}}-01`;\n    res.setHeader(\"traceparent\", traceparent);\n    res.on(\"finish\", () => {{\n      const dur = Date.now() - t0;\n      metrics.httpRequests += 1;\n      metrics.durationMsSum += dur;\n      metrics.durationMsCount += 1;\n      if (res.statusCode >= 400 && res.statusCode < 500) metrics.invariantRejects += 1;\n      if (req.path.startsWith(\"/api/workflows/\") && req.method === \"POST\") metrics.workflowRuns += 1;\n      if (process.env.SKYLANG_JSON_LOGS === \"1\") {{\n        console.log(JSON.stringify({{ ts: new Date().toISOString(), level: \"info\", traceparent, method: req.method, path: req.path, status: res.statusCode, duration_ms: dur }}));\n      }}\n    }});\n    next();\n  }});\n\n  app.get(\"/livez\", (_req, res) => res.json({{ ok: true, live: true, system: {sys_q} }}));\n\n  app.get(\"/readyz\", async (_req, res) => {{\n    try {{\n      if (typeof (db as any).raw === \"function\") {{\n        await (db as any).raw(\"SELECT 1\");\n      }}\n      return res.json({{ ok: true, ready: true, system: {sys_q} }});\n    }} catch {{\n      return res.status(503).json({{ ok: false, ready: false, error: \"DB_UNAVAILABLE\" }});\n    }}\n  }});\n\n  app.get(\"/metrics\", (_req, res) => {{\n    res.setHeader(\"Content-Type\", \"text/plain; version=0.0.4; charset=utf-8\");\n    return res.send(\n      `# TYPE skylang_http_requests_total counter\n` +\n      `skylang_http_requests_total ${{metrics.httpRequests}}\n` +\n      `# TYPE skylang_contract_duration_ms_sum counter\n` +\n      `skylang_contract_duration_ms_sum ${{metrics.durationMsSum}}\n` +\n      `# TYPE skylang_contract_duration_ms_count counter\n` +\n      `skylang_contract_duration_ms_count ${{metrics.durationMsCount}}\n` +\n      `# TYPE skylang_invariant_rejects_total counter\n` +\n      `skylang_invariant_rejects_total ${{metrics.invariantRejects}}\n` +\n      `# TYPE skylang_workflow_runs_total counter\n` +\n      `skylang_workflow_runs_total ${{metrics.workflowRuns}}\n`{fabric_metrics}\n    );\n  }});\n\n  app.get(\"/api/health\", async (_req, res) => {{\n    try {{\n      if (typeof (db as any).raw === \"function\") {{\n        await (db as any).raw(\"SELECT 1\");\n      }}\n      return res.json({{\n        ok: true,\n        system: {sys_q},\n        contracts: {},\n        queries: {},\n        seams: {},\n        workflows: {},\n        wasmModules: {},\n      }});\n    }} catch {{\n      return res.status(503).json({{ ok: false, error: \"DB_UNAVAILABLE\" }});\n    }}\n  }});\n\n  app.get(\"/api/openapi.json\", (_req, res) => {{\n    return res.json(OPENAPI_SPEC);\n  }});\n\n{mw_block}{mounts_block}{seam_block}{cron_route_block}\n  opts?.registerRoutes?.(app, {{ db, jwtSecret: getSecret }});\n  if ({cron_cond}) {{\n    {cron_start}\n  }}\n\n  return app;\n}}\n\nif (require.main === module) {{\n  const port = Number(process.env.PORT || 3000);\n  (async () => {{\n    if (process.env.SKYLANG_SKIP_MIGRATE !== \"1\") {{\n      const migrateMod = \"./\" + \"migrate\";\n      const {{ runMigrations }} = require(migrateMod) as {{ runMigrations: () => Promise<string[]> }};\n      await runMigrations();\n    }}\n    const app = createApp();\n    const srv = app.listen(port, () => {{\n      console.log(`SkyLang {} listening on :${{port}}`);\n    }});\n    const shutdown = () => srv.close(() => process.exit(0));\n    process.on(\"SIGTERM\", shutdown);\n    process.on(\"SIGINT\", shutdown);\n  }})().catch((err) => {{\n    console.error(err);\n    process.exit(1);\n  }});\n}}\n",
        format_json_str_array(&contract_names),
        format_json_str_array(&query_names),
        format_json_str_array(&seam_names),
        format_json_str_array(&workflow_names),
        format_json_str_array(wasm_names),
        system.name
    )
}

pub fn emit_client_ts(system: &System) -> String {
    let refinements: BTreeMap<String, Refinement> = system
        .refinements
        .iter()
        .map(|r| (r.name.clone(), r.clone()))
        .collect();
    let entities: BTreeMap<&str, &Entity> =
        system.entities.iter().map(|e| (e.name.as_str(), e)).collect();
    let principal_names: BTreeSet<&str> =
        system.principals.iter().map(|p| p.name.as_str()).collect();

    let mut type_defs: Vec<String> = Vec::new();
    for rec in &system.records {
        type_defs.push(emit_record_decl(rec, &refinements));
    }
    for pr in &system.principals {
        type_defs.push(emit_principal_decl(pr, &refinements));
    }
    for adt in &system.adts {
        type_defs.push(emit_adt_decl(adt, &refinements));
    }
    for st in &system.stitches {
        type_defs.push(emit_stitch_decl(st, Some(&refinements)));
    }
    for ent in &system.entities {
        let fields: Vec<String> = ent
            .fields
            .iter()
            .map(|f| format!("  {}: {};", snake_col(&f.name), ts_type(&f.type_name, Some(&refinements))))
            .collect();
        type_defs.push(format!("export interface {} {{\n{}\n}}", ent.name, fields.join("\n")));
    }

    let mut client_methods: Vec<String> = Vec::new();

    let emit_reject_types = |name: &str, codes: &[String], type_defs: &mut Vec<String>| {
        let reject_type = format!("{name}RejectCode");
        if codes.is_empty() {
            type_defs.push(format!("export type {reject_type} = never;"));
        } else {
            let code_list = format!("_{name}RejectCodes");
            type_defs.push(format!(
                "const {code_list} = {} as const;\nexport type {reject_type} = (typeof {code_list})[number];\nexport function is{name}Reject(error: unknown): error is SkyLangApiError<{reject_type}> {{\n  return error instanceof SkyLangApiError && {code_list}.some((code) => code === error.code);\n}}",
                format_json_str_array(codes)
            ));
        }
    };

    for c in &system.contracts {
        let iface_name = format!("{}Input", c.name);
        let client_iface = format!("{}ClientInput", c.name);
        let p_param = c.params.iter().find(|p| principal_names.contains(p.type_name.as_str())).map(|p| p.name.as_str());
        let mut fields_lines = Vec::new();
        for param in &c.params {
            if let Some(inner) = unwrap_optional(&param.type_name) {
                fields_lines.push(format!("  {}?: {} | null;", param.name, ts_type(inner, Some(&refinements))));
            } else {
                fields_lines.push(format!("  {}: {};", param.name, ts_type(&param.type_name, Some(&refinements))));
            }
        }
        type_defs.push(format!("export interface {iface_name} {{\n{}\n}}", fields_lines.join("\n")));
        let arg_type = if let Some(pp) = p_param {
            type_defs.push(format!("export type {client_iface} = Omit<{iface_name}, \"{pp}\">;"));
            client_iface.as_str()
        } else {
            iface_name.as_str()
        };
        let return_type = format!("{}Result", c.name);
        let construct_ent = emit_contract_result_construct(&c.body).and_then(|b| {
            c.body.iter().find_map(|st| match st {
                Stmt::Construct { binding, entity, .. } if binding == b => Some(entity.as_str()),
                _ => None,
            })
        });
        let payload_type = construct_ent.unwrap_or("null");
        if !c.outcomes.is_empty() {
            let outs: Vec<String> = c.outcomes.iter().map(|o| json_quote(o)).collect();
            type_defs.push(format!(
                "export interface {return_type} {{\n  ok: true;\n  outcome: {};\n  result: {payload_type};\n}}",
                outs.join(" | ")
            ));
        } else if construct_ent.is_some() {
            type_defs.push(format!("export interface {return_type} extends {payload_type} {{}}"));
        } else {
            type_defs.push(format!("export type {return_type} = null;"));
        }
        let rcodes = contract_reject_codes(system, &c.body);
        emit_reject_types(&c.name, &rcodes, &mut type_defs);
        let method = camel_case(&c.name);
        client_methods.push(format!(
            "    async {method}(input: {arg_type}, options?: SkyLangRequestOptions): Promise<{return_type}> {{\n      return request(\"POST\", \"/{}\", input, options);\n    }}",
            c.name.to_lowercase()
        ));
    }

    for q in &system.queries {
        let iface_name = format!("{}Input", q.name);
        let client_iface = format!("{}ClientInput", q.name);
        let p_param = q.params.iter().find(|p| principal_names.contains(p.type_name.as_str())).map(|p| p.name.as_str());
        let mut fields_lines = Vec::new();
        for param in &q.params {
            if let Some(inner) = unwrap_optional(&param.type_name) {
                fields_lines.push(format!("  {}?: {} | null;", param.name, ts_type(inner, Some(&refinements))));
            } else {
                fields_lines.push(format!("  {}: {};", param.name, ts_type(&param.type_name, Some(&refinements))));
            }
        }
        if query_page_binding(&q.body, &q.return_type).is_some() {
            fields_lines.push("  cursor?: string;".to_string());
            fields_lines.push("  limit?: number;".to_string());
        }
        type_defs.push(format!("export interface {iface_name} {{\n{}\n}}", fields_lines.join("\n")));
        let arg_type = if let Some(pp) = p_param {
            type_defs.push(format!("export type {client_iface} = Omit<{iface_name}, \"{pp}\">;"));
            client_iface.as_str()
        } else {
            iface_name.as_str()
        };
        let page_ent = unwrap_page(&q.return_type).map(|(e, _)| e);
        let included = query_included_fields(&q.body, page_ent, &entities);
        fn resp_type(
            tn: &str,
            included: &BTreeMap<String, BTreeMap<String, String>>,
            refinements: &BTreeMap<String, Refinement>,
        ) -> String {
            if let Some((e, _)) = unwrap_page(tn) {
                return format!("{{ items: Array<{}>; next_cursor: string | null }}", resp_type(e, included, refinements));
            }
            if let Some(inner) = unwrap_optional(tn) {
                return format!("{} | null", resp_type(inner, included, refinements));
            }
            if let Some((elem, _)) = unwrap_list(tn) {
                return format!("Array<{}>", resp_type(elem, included, refinements));
            }
            if let Some(flds) = included.get(tn) {
                if !flds.is_empty() {
                    let props: Vec<String> = flds.iter().map(|(k, v)| format!("{k}?: {v} | null")).collect();
                    return format!("{tn} & {{ included?: {{ {} }} }}", props.join("; "));
                }
            }
            ts_type(tn, Some(refinements))
        }
        let return_type = resp_type(&q.return_type, &included, &refinements);
        let rcodes = query_reject_codes_list(&q.body, &q.return_type);
        emit_reject_types(&q.name, &rcodes, &mut type_defs);
        let method = camel_case(&q.name);
        client_methods.push(format!(
            "    async {method}(input: {arg_type}, options?: SkyLangRequestOptions): Promise<{return_type}> {{\n      const params = new URLSearchParams();\n      for (const [k, v] of Object.entries(input ?? {{}})) {{\n        if (v !== undefined && v !== null) params.set(k, String(v));\n      }}\n      const qs = params.toString();\n      return request(\"GET\", \"/{}\" + (qs ? \"?\" + qs : \"\"), undefined, options);\n    }}",
            q.name.to_lowercase()
        ));
    }

    for s in &system.seams {
        if let Some(ref binds) = s.binds {
            let slug = camel_case(&s.name);
            client_methods.push(format!(
                "    async send{}(event: {binds}, params?: Record<string, unknown>): Promise<{{ ok: true; seam: {}; eventType: {binds}[\"type\"] }}> {{\n      return request(\"POST\", \"/api/seams/{slug}\", {{ event, params: params ?? {{}} }});\n    }}",
                s.name,
                json_quote(&s.name)
            ));
        }
    }

    for wf in &system.workflows {
        let slug = camel_case(&wf.name);
        let wf_fields: Vec<String> = wf
            .params
            .iter()
            .map(|p| format!("{}: {}", p.name, ts_type(&p.type_name, Some(&refinements))))
            .collect();
        type_defs.push(format!("export interface {}WorkflowInput {{ {}; }}", wf.name, wf_fields.join("; ")));
        let wf_arg_type = if let Some(pp) = wf.params.iter().find(|p| principal_names.contains(p.type_name.as_str())) {
            let cif = format!("{}WorkflowClientInput", wf.name);
            type_defs.push(format!(
                "export type {cif} = Omit<{}WorkflowInput, \"{}\">;",
                wf.name, pp.name
            ));
            cif
        } else {
            format!("{}WorkflowInput", wf.name)
        };
        client_methods.push(format!(
            "    async run{}(input: {wf_arg_type} & {{ runId?: string; crashAfterStep?: string }}): Promise<WorkflowRunResult> {{\n      return request(\"POST\", \"/api/workflows/{slug}\", input);\n    }}",
            wf.name
        ));
    }
    if !system.workflows.is_empty() {
        type_defs.push(WORKFLOW_CLIENT_TYPES.to_string());
        client_methods.push(
            "    async getWorkflowRun(runId: string): Promise<{ ok: true; run: WorkflowRunStatus; steps: WorkflowStepStatus[] }> {\n      return request(\"GET\", `/api/workflows/${encodeURIComponent(runId)}`);\n    }".to_string(),
        );
        client_methods.push(
            "    async resumeWorkflows(): Promise<{ ok: true; resumed: number; completed: number; compensated: number }> {\n      return request(\"POST\", \"/api/workflows/resume\", {});\n    }".to_string(),
        );
    }

    let types_block = type_defs.join("\n\n");
    let methods_block = client_methods.join(",\n");
    format!(
        "/**\n * Zero-drift typed client SDK & browser-callable Wasm bindings generated by `skylang build`.\n */\n\n{types_block}\n\n{CLIENT_RUNTIME_HELPERS}\n{methods_block}\n  }};\n}}\n"
    )
}

/// Deployment runtime target for `skylang build`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BuildTarget {
    Node,
    Rust,
    Go,
}

impl BuildTarget {
    pub fn parse(raw: &str) -> Result<Self, String> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "node" | "express" | "ts" | "typescript" => Ok(Self::Node),
            "rust" | "axum" => Ok(Self::Rust),
            "go" | "golang" | "pgx" => Ok(Self::Go),
            other => Err(format!("unknown build target '{other}' (expected node, rust, or go)")),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Node => "node",
            Self::Rust => "rust",
            Self::Go => "go",
        }
    }
}

/// Assemble the full deployable Node/Express + PG16 service bundle in memory.
pub fn emit_build_bundle(
    program: &Program,
    proof_cert_pretty: Option<&str>,
) -> Result<BuildBundle, BuildError> {
    emit_build_bundle_for_target(program, proof_cert_pretty, BuildTarget::Node)
}

/// Assemble a deployable PG16 service bundle for the requested target (`node`, `rust`, or `go`).
pub fn emit_build_bundle_for_target(
    program: &Program,
    proof_cert_pretty: Option<&str>,
    target: BuildTarget,
) -> Result<BuildBundle, BuildError> {
    emit_build_bundle_with_assets(
        program,
        proof_cert_pretty,
        target,
        &ExternalBuildAssets::default(),
    )
}

fn emit_node_fabric_shims(system: &System) -> String {
    let non_forge: Vec<_> = system.fabrics.iter().filter(|f| f.lang != "forge").collect();
    if non_forge.is_empty() {
        return String::new();
    }
    let mut out = String::from(
        "\nimport { spawn as _lxSpawn } from \"node:child_process\";\n\
import * as _lxPath from \"node:path\";\n\
import * as _lxFs from \"node:fs\";\n\
let _lxFabricCalls = 0;\n\
let _lxFabricErrors = 0;\n\
export function getFabricMetrics(): string {\n\
  return `# TYPE skylang_fabric_calls_total counter\\nskylang_fabric_calls_total ${_lxFabricCalls}\\n# TYPE skylang_fabric_errors_total counter\\nskylang_fabric_errors_total ${_lxFabricErrors}\\n`;\n\
}\n\
async function _invokeOneShotFabric(\n\
  fabricName: string,\n\
  lang: string,\n\
  relSrc: string,\n\
  fnName: string,\n\
  args: unknown[],\n\
  timeoutMs: number,\n\
  idempotencyKey?: string,\n\
): Promise<any> {\n\
  _lxFabricCalls += 1;\n\
  const envKey = `SKYLANG_FABRIC_${fabricName.toUpperCase()}_BIN`;\n\
  const binDir = _lxPath.join(__dirname, \"..\", \"fabrics\", fabricName);\n\
  const exeCand = process.platform === \"win32\" ? _lxPath.join(binDir, \"fabric.exe\") : _lxPath.join(binDir, \"fabric\");\n\
  let cmd = process.env[envKey] || \"\";\n\
  let cmdArgs: string[] = [fnName];\n\
  if (!cmd && _lxFs.existsSync(exeCand)) {\n\
    cmd = exeCand;\n\
  } else if (!cmd) {\n\
    const srcPath = _lxPath.join(binDir, _lxPath.basename(relSrc));\n\
    if (lang === \"python\") { cmd = process.platform === \"win32\" ? \"python\" : \"python3\"; cmdArgs = [srcPath, fnName]; }\n\
    else if (lang === \"typescript\" || lang === \"js\") { cmd = \"node\"; cmdArgs = [srcPath.replace(/\\.ts$/, \".js\"), fnName]; }\n\
    else { _lxFabricErrors += 1; throw new HttpError(502, \"FABRIC_BINARY_MISSING\"); }\n\
  }\n\
  return new Promise((resolve, reject) => {\n\
    const env = idempotencyKey ? { ...process.env, SKYLANG_IDEMPOTENCY_KEY: idempotencyKey } : process.env;\n\
    const child = _lxSpawn(cmd, cmdArgs, { stdio: [\"pipe\", \"pipe\", \"pipe\"], env });\n\
    let stdout = \"\";\n\
    let stderr = \"\";\n\
    let done = false;\n\
    const fail = (err: Error) => { if (!done) { done = true; clearTimeout(timer); _lxFabricErrors += 1; reject(err); } };\n\
    const timer = setTimeout(() => { try { child.kill(); } catch {} fail(new HttpError(504, \"FABRIC_TIMEOUT\")); }, timeoutMs);\n\
    child.stdout.on(\"data\", (c: Buffer) => { stdout += c.toString(\"utf8\"); });\n\
    child.stderr.on(\"data\", (c: Buffer) => { stderr += c.toString(\"utf8\"); });\n\
    child.on(\"error\", () => fail(new HttpError(502, \"FABRIC_RUNTIME_ERROR\")));\n\
    child.on(\"close\", (code: number | null) => {\n\
      if (done) return;\n\
      done = true;\n\
      clearTimeout(timer);\n\
      if (code !== 0) { _lxFabricErrors += 1; return reject(new HttpError(502, stderr.trim() || \"FABRIC_RUNTIME_ERROR\")); }\n\
      try {\n\
        const parsed = JSON.parse(stdout.trim() || \"{}\");\n\
        if (!parsed.ok) { _lxFabricErrors += 1; return reject(new HttpError(502, String(parsed.error || \"FABRIC_RUNTIME_ERROR\"))); }\n\
        return resolve(parsed.value);\n\
      } catch {\n\
        _lxFabricErrors += 1;\n\
        return reject(new HttpError(502, \"FABRIC_RUNTIME_ERROR\"));\n\
      }\n\
    });\n\
    child.stdin.end(JSON.stringify({ idempotency_key: idempotencyKey ?? null, fn: fnName, args }));\n\
  });\n\
}\n",
    );
    for f in non_forge {
        for sig in &f.functions {
            let short_fn = sig.name.rsplit('.').next().unwrap_or(&sig.name);
            let params: Vec<String> = sig
                .params
                .iter()
                .map(|p| format!("{}: any", p.name))
                .collect();
            let args: Vec<&str> = sig.params.iter().map(|p| p.name.as_str()).collect();
            let timeout = f.timeout_ms.unwrap_or(5000).max(100);
            out.push_str(&format!(
                "async function _fabric_{}_{short_fn}({}{}$fabricCall?: {{ timeoutMs?: number; idempotencyKey?: string }}): Promise<any> {{\n  return _invokeOneShotFabric({}, {}, {}, {}, [{}], $fabricCall?.timeoutMs ?? {timeout}, $fabricCall?.idempotencyKey);\n}}\n",
                f.name,
                params.join(", "),
                if params.is_empty() { "" } else { ", " },
                json_quote(&f.name),
                json_quote(&f.lang),
                json_quote(&f.path),
                json_quote(short_fn),
                args.join(", "),
            ));
        }
    }
    out
}

/// Assemble a deployable PG16 service bundle including external Forge Wasm and fabric assets.
pub fn emit_build_bundle_with_assets(
    program: &Program,
    proof_cert_pretty: Option<&str>,
    target: BuildTarget,
    assets: &ExternalBuildAssets,
) -> Result<BuildBundle, BuildError> {
    let mut prog = program.clone();
    desugar_ergonomics(&mut prog).map_err(|e| BuildError::new(e.code, e.message))?;
    inline_defs_in_program(&mut prog);

    let Some(system) = prog.systems.first() else {
        return Err(BuildError::new("LXB001", "program contains no system declarations"));
    };

    for sys_item in &prog.systems {
        if !sys_item.abstract_contracts.is_empty() {
            let names: Vec<&str> = sys_item.abstract_contracts.iter().map(|c| c.name.as_str()).collect();
            return Err(BuildError::new(
                "LXD002",
                format!(
                    "system {} retains unrealized abstract contract(s): {}",
                    sys_item.name,
                    names.join(", ")
                ),
            ));
        }
        if sys_item.dof_open {
            return Err(BuildError::new(
                "LXD002",
                format!(
                    "system {} declares dof: open and cannot build until collapsed to a finite envelope",
                    sys_item.name
                ),
            ));
        }
        for c in &sys_item.contracts {
            if matches!(c.dof_spec, Some(DofSpec::Open)) {
                return Err(BuildError::new(
                    "LXD002",
                    format!(
                        "contract {}/{} declares dof: open and cannot build until collapsed",
                        sys_item.name, c.name
                    ),
                ));
            }
        }
    }

    let mut files: BTreeMap<String, String> = BTreeMap::new();
    let mut binary_files: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    let sql_text = emit_sql(system).map_err(|e| BuildError::new("LXE401", e))?;
    files.insert("schema.sql".to_string(), sql_text.clone());
    files.insert("migrations/0001_initial.sql".to_string(), sql_text);
    if !system.workflows.is_empty() {
        files.insert(
            "migrations/skylang_workflow_step_results.sql".to_string(),
            "ALTER TABLE IF EXISTS lx_workflow_runs ADD COLUMN IF NOT EXISTS step_results JSONB NOT NULL DEFAULT '{}'::jsonb;\n".to_string(),
        );
    }

    let openapi_str = emit_openapi_program(&prog.systems).map_err(|e| BuildError::new("LXE401", e))?;
    files.insert("openapi.json".to_string(), openapi_str.clone());
    files.insert("client.ts".to_string(), emit_client_ts(system));

    if !system.screens.is_empty() {
        let screen_files = emit_screen_files(system)
            .map_err(|e| BuildError::new(e.code, e.message))?;
        files.extend(screen_files);
        if let Some(ui_ir) = emit_ui_ir_json(&prog) {
            files.insert("ui_ir.json".to_string(), ui_ir);
        }
    }

    let mut wasm_names: Vec<String> = Vec::new();
    let mut wasm_manifest = BTreeMap::new();
    for (jname, wbytes) in &assets.wasm_modules {
        let rel = format!("wasm/{jname}.wasm");
        let digest = format!("sha256:{}", skylang_e3::sha256::sha256_hex(wbytes));
        binary_files.insert(rel, wbytes.clone());
        wasm_manifest.insert(jname.clone(), JsonValue::Str(digest));
        wasm_names.push(jname.clone());
    }
    wasm_names.sort();

    for (rel, bytes) in &assets.fabric_files {
        binary_files.insert(rel.clone(), bytes.clone());
    }

    let has_ts_fabric = !assets.ts_fabric_sources.is_empty();
    match target {
        BuildTarget::Node => {
            let mut routers_ts =
                emit_typescript_program(&prog.systems).map_err(|e| BuildError::new("LXE401", e))?;
            let shims = emit_node_fabric_shims(system);
            if !shims.is_empty() {
                routers_ts.push_str(&shims);
            }
            files.insert("infrastructure.ts".to_string(), INFRASTRUCTURE_TS.to_string());
            files.insert("routers.ts".to_string(), routers_ts);
            files.insert("auth.ts".to_string(), AUTH_TS.to_string());
            files.insert("migrate.ts".to_string(), MIGRATE_TS.to_string());
            files.insert("outbox_worker.ts".to_string(), OUTBOX_WORKER_TS.to_string());
            if !system.workflows.is_empty() {
                files.insert("workflow_worker.ts".to_string(), WORKFLOW_WORKER_TS.to_string());
            }
            files.insert(
                "server.ts".to_string(),
                emit_server_ts(system, &openapi_str, &wasm_names),
            );
            files.insert(
                "package.json".to_string(),
                emit_package_json(&system.name, has_ts_fabric, &assets.ts_manifest_dirs),
            );
            files.insert(
                "tsconfig.json".to_string(),
                emit_tsconfig_json(has_ts_fabric, None),
            );
            if has_ts_fabric {
                files.insert(
                    "tsconfig.fabrics.json".to_string(),
                    emit_tsconfig_json(true, Some(&assets.ts_fabric_sources)),
                );
            }
            files.insert(
                "Dockerfile".to_string(),
                emit_dockerfile(
                    !system.views.is_empty(),
                    assets.has_py_manifest,
                    &assets.ts_manifest_dirs,
                ),
            );
            files.insert(
                "docker-compose.yml".to_string(),
                emit_docker_compose(!system.workflows.is_empty()),
            );
        }
        BuildTarget::Rust => {
            let rust_files = super::rust_axum::emit_rust_axum_files(system, &openapi_str)
                .map_err(|e| BuildError::new("LXE401", e))?;
            files.extend(rust_files);
        }
        BuildTarget::Go => {
            let go_files = super::go_pgx::emit_go_pgx_files(system, &openapi_str)
                .map_err(|e| BuildError::new("LXE401", e))?;
            files.extend(go_files);
        }
    }

    if let Some(cert) = proof_cert_pretty {
        files.insert("proof_cert.json".to_string(), format!("{}\n", cert.trim_end()));
    }

    let mut all_files: Vec<String> = files
        .keys()
        .chain(binary_files.keys())
        .cloned()
        .collect();
    all_files.push("build_manifest.json".to_string());
    all_files.sort();
    all_files.dedup();

    let mut manifest = BTreeMap::new();
    manifest.insert("system".to_string(), JsonValue::Str(system.name.clone()));
    if target != BuildTarget::Node {
        manifest.insert("target".to_string(), JsonValue::Str(target.as_str().to_string()));
    }
    manifest.insert(
        "refines".to_string(),
        match &system.refines {
            Some(r) => JsonValue::Str(r.clone()),
            None => JsonValue::Null,
        },
    );
    manifest.insert("dof_spec".to_string(), JsonValue::Int(system.dof.unwrap_or(1) as i128));
    manifest.insert("semantic_dof".to_string(), JsonValue::Object(BTreeMap::new()));
    manifest.insert("proof_tiers_summary".to_string(), JsonValue::Object(BTreeMap::new()));
    manifest.insert("waivers".to_string(), JsonValue::Array(Vec::new()));
    manifest.insert(
        "contracts".to_string(),
        JsonValue::Array(system.contracts.iter().map(|c| JsonValue::Str(c.name.clone())).collect()),
    );
    manifest.insert(
        "queries".to_string(),
        JsonValue::Array(system.queries.iter().map(|q| JsonValue::Str(q.name.clone())).collect()),
    );
    manifest.insert(
        "seams".to_string(),
        JsonValue::Array(
            system
                .seams
                .iter()
                .filter(|s| s.binds.is_some())
                .map(|s| JsonValue::Str(s.name.clone()))
                .collect(),
        ),
    );
    manifest.insert(
        "workflows".to_string(),
        JsonValue::Array(system.workflows.iter().map(|w| JsonValue::Str(w.name.clone())).collect()),
    );
    manifest.insert(
        "collapses".to_string(),
        JsonValue::Array(
            system
                .collapses
                .iter()
                .map(|(spec, target, _)| {
                    let mut cm = BTreeMap::new();
                    cm.insert("spec".to_string(), JsonValue::Str(spec.clone()));
                    cm.insert("target".to_string(), JsonValue::Str(target.clone()));
                    JsonValue::Object(cm)
                })
                .collect(),
        ),
    );
    let mut outcomes_map = BTreeMap::new();
    for c in &system.contracts {
        if !c.outcomes.is_empty() {
            outcomes_map.insert(
                c.name.clone(),
                JsonValue::Array(c.outcomes.iter().map(|o| JsonValue::Str(o.clone())).collect()),
            );
        }
    }
    manifest.insert("outcomes".to_string(), JsonValue::Object(outcomes_map));
    manifest.insert(
        "ui".to_string(),
        JsonValue::Array(system.views.iter().map(|v| JsonValue::Str(v.name.clone())).collect()),
    );
    manifest.insert("fabrics".to_string(), JsonValue::Array(assets.fabric_manifest.clone()));
    manifest.insert("wasm".to_string(), JsonValue::Object(wasm_manifest));
    manifest.insert(
        "files".to_string(),
        JsonValue::Array(all_files.into_iter().map(JsonValue::Str).collect()),
    );
    files.insert(
        "build_manifest.json".to_string(),
        format!("{}\n", skylang_e3::json::to_canonical_json(&JsonValue::Object(manifest))),
    );

    Ok(BuildBundle {
        system: system.name.clone(),
        files,
        binary_files,
    })
}

// ---------- Exact static templates matching `src/skylang/build.py` ----------

const INFRASTRUCTURE_TS: &str = r#"/**
 * Runtime infrastructure wiring PostgreSQL (via knex) and the outbox broker.
 */

import knex from "knex";

export const db = knex({
  client: "pg",
  connection: process.env.DATABASE_URL || "postgresql://lx:lx@127.0.0.1:5432/lx",
  pool: { min: 0, max: 16 },
});

export const sentMessages: Array<Record<string, any>> = [];

export const eventQueue = {
  async send(message: Record<string, any>): Promise<void> {
    sentMessages.push(message);
    const webhookUrl = process.env.SKYLANG_WEBHOOK_URL;
    if (webhookUrl && typeof fetch === "function") {
      await fetch(webhookUrl, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(message),
      });
    }
  },
};

export async function closeDb(): Promise<void> {
  if (typeof (db as any).destroy === "function") {
    await (db as any).destroy();
  }
}
"#;

const AUTH_TS: &str = r#"/**
 * Zero-dependency HS256 JWT authentication and Principal binding middleware.
 */

import { createHmac, timingSafeEqual } from "node:crypto";
import type { RequestHandler } from "express";

function b64UrlEncode(buf: Buffer | string): string {
  const b = typeof buf === "string" ? Buffer.from(buf, "utf8") : buf;
  return b.toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function b64UrlDecode(seg: string): Buffer {
  let s = seg.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4 !== 0) s += "=";
  return Buffer.from(s, "base64");
}

export function signJwtHs256(
  payload: Record<string, unknown>,
  secret: string,
  expiresInSec = 3600
): string {
  const now = Math.floor(Date.now() / 1000);
  const fullPayload =
    typeof payload.exp === "number"
      ? { iat: now, ...payload }
      : { iat: now, exp: now + expiresInSec, ...payload };
  const hdr = b64UrlEncode(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const body = b64UrlEncode(JSON.stringify(fullPayload));
  const data = `${hdr}.${body}`;
  const sig = createHmac("sha256", secret).update(data).digest();
  return `${data}.${b64UrlEncode(sig)}`;
}

export const SKYLANG_PRINCIPAL_LOCAL = "__skylangPrincipal";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export interface PrincipalFieldSpec {
  name: string;
  type: string;
  enumValues?: string[];
}

function validatePrincipalField(val: unknown, spec: PrincipalFieldSpec): boolean {
  if (val === undefined || val === null) return false;
  if (spec.type === "UUID" || (spec.type.startsWith("Ref<") && spec.type.endsWith(">"))) {
    return typeof val === "string" && UUID_RE.test(val);
  }
  if (spec.type === "Email") {
    return typeof val === "string" && EMAIL_RE.test(val);
  }
  if (spec.type === "Enum") {
    return typeof val === "string" && (!spec.enumValues || spec.enumValues.includes(val));
  }
  if (spec.type === "String") {
    return typeof val === "string" && val.length > 0;
  }
  if (spec.type === "Bool") {
    return typeof val === "boolean";
  }
  if (spec.type === "Int") {
    return typeof val === "number" && Number.isInteger(val) && val >= -2147483648 && val <= 2147483647;
  }
  if (spec.type === "Quantity" || spec.type === "Currency") {
    return typeof val === "number" && Number.isSafeInteger(val);
  }
  if (spec.type === "Timestamp") {
    return typeof val === "number" && Number.isSafeInteger(val) && val >= 0 && val <= 253402300799999;
  }
  return true;
}

export function verifyJwtHs256(
  token: string,
  secret: string
): Record<string, unknown> {
  const parts = token.split(".");
  if (parts.length !== 3) throw new Error("UNAUTHORIZED");
  const [hdrB64, bodyB64, sigB64] = parts;
  let hdr: any;
  let claims: any;
  try {
    hdr = JSON.parse(b64UrlDecode(hdrB64).toString("utf8"));
    claims = JSON.parse(b64UrlDecode(bodyB64).toString("utf8"));
  } catch {
    throw new Error("UNAUTHORIZED");
  }
  if (
    !hdr ||
    typeof hdr !== "object" ||
    Array.isArray(hdr) ||
    hdr.alg !== "HS256" ||
    !claims ||
    typeof claims !== "object" ||
    Array.isArray(claims)
  ) {
    throw new Error("UNAUTHORIZED");
  }
  const data = `${hdrB64}.${bodyB64}`;
  const expected = createHmac("sha256", secret).update(data).digest();
  const actual = b64UrlDecode(sigB64);
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected)) {
    throw new Error("UNAUTHORIZED");
  }
  const nowSec = Math.floor(Date.now() / 1000);
  if (claims.exp !== undefined) {
    if (typeof claims.exp !== "number" || !Number.isFinite(claims.exp) || claims.exp < nowSec) {
      throw new Error("UNAUTHORIZED");
    }
  }
  if (claims.nbf !== undefined) {
    if (typeof claims.nbf !== "number" || !Number.isFinite(claims.nbf) || claims.nbf > nowSec) {
      throw new Error("UNAUTHORIZED");
    }
  }
  return claims as Record<string, unknown>;
}

export function requirePrincipalMiddleware(
  _paramName: string,
  requiredFields: Array<string | PrincipalFieldSpec>,
  getSecret: () => string,
  _isQuery = false
): RequestHandler {
  const specs: PrincipalFieldSpec[] = requiredFields.map((item) =>
    typeof item === "string" ? { name: item, type: "String" } : item
  );
  const hasExplicitSub = specs.some((s) => s.name === "sub");
  return (req, res, next) => {
    const authHdr = req.headers.authorization;
    if (typeof authHdr !== "string" || !authHdr.startsWith("Bearer ")) {
      return res.status(401).json({ error: "UNAUTHORIZED" });
    }
    const token = authHdr.slice("Bearer ".length).trim();
    if (!token) {
      return res.status(401).json({ error: "UNAUTHORIZED" });
    }
    let claims: Record<string, unknown>;
    try {
      claims = verifyJwtHs256(token, getSecret());
    } catch {
      return res.status(401).json({ error: "UNAUTHORIZED" });
    }
    const hasOwn = (obj: Record<string, unknown>, key: string): boolean =>
      Object.prototype.hasOwnProperty.call(obj, key);
    const sanitized: Record<string, unknown> = {};
    for (const spec of specs) {
      const hasClaim = hasOwn(claims, spec.name);
      const rawVal = hasClaim ? claims[spec.name] : undefined;
      const val =
        !hasClaim && spec.name === "id" && !hasExplicitSub && hasOwn(claims, "sub")
          ? claims.sub
          : rawVal;
      if (!validatePrincipalField(val, spec)) {
        return res.status(401).json({ error: "UNAUTHORIZED" });
      }
      const isUuidType =
        spec.type === "UUID" || (spec.type.startsWith("Ref<") && spec.type.endsWith(">"));
      sanitized[spec.name] = isUuidType && typeof val === "string" ? val.toLowerCase() : val;
    }
    (res.locals as Record<string, unknown>)[SKYLANG_PRINCIPAL_LOCAL] = sanitized;
    return next();
  };
}
"#;

const MIGRATE_TS: &str = r#"/**
 * Idempotent PostgreSQL 16 migration runner.
 */

import * as fs from "node:fs";
import * as path from "node:path";
import { Client } from "pg";

export async function runMigrations(
  databaseUrl = process.env.DATABASE_URL || "postgresql://lx:lx@127.0.0.1:5432/lx",
  migrationsDir = path.join(__dirname, "migrations")
): Promise<string[]> {
  const client = new Client({ connectionString: databaseUrl });
  await client.connect();
  const appliedNow: string[] = [];
  try {
    await client.query(`
      CREATE TABLE IF NOT EXISTS _skylang_migrations (
        name TEXT PRIMARY KEY,
        applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
      )
    `);
    const existing = await client.query<{ name: string }>(
      "SELECT name FROM _skylang_migrations"
    );
    const seen = new Set(existing.rows.map((r: { name: string }) => r.name));
    if (!fs.existsSync(migrationsDir)) return appliedNow;
    const files = fs
      .readdirSync(migrationsDir)
      .filter((f) => f.endsWith(".sql"))
      .sort();
    for (const file of files) {
      if (seen.has(file)) continue;
      const sql = fs.readFileSync(path.join(migrationsDir, file), "utf8");
      await client.query("BEGIN");
      try {
        await client.query(sql);
        await client.query(
          "INSERT INTO _skylang_migrations (name) VALUES ($1)",
          [file]
        );
        await client.query("COMMIT");
        appliedNow.push(file);
      } catch (err) {
        await client.query("ROLLBACK");
        throw err;
      }
    }
  } finally {
    await client.end();
  }
  return appliedNow;
}

if (require.main === module) {
  runMigrations()
    .then((applied) => {
      console.log(JSON.stringify({ applied }));
    })
    .catch((err) => {
      console.error(err);
      process.exit(1);
    });
}
"#;

const OUTBOX_WORKER_TS: &str = r#"/**
 * Transactional outbox drain worker backed by PostgreSQL `lx_outbox`.
 */

import { db, eventQueue } from "./infrastructure";

export async function drainOutboxOnce(
  knexDb: any = db,
  dispatch: (msg: Record<string, any>) => Promise<void> = (m) => eventQueue.send(m)
): Promise<number> {
  if (typeof knexDb?.raw !== "function") {
    return 0;
  }
  const check = await knexDb.raw("SELECT to_regclass('lx_outbox') AS tbl");
  const exists = check?.rows?.[0]?.tbl;
  if (!exists) return 0;

  let dispatched = 0;
  await knexDb.transaction(async (trx: any) => {
    const workerId = process.env.WORKER_ID || `outbox-${process.pid}`;
    const res = await trx.raw(
      `SELECT event_id, contract_name, idempotency_key, effect_name, payload, attempts
       FROM lx_outbox
       WHERE dispatched_at IS NULL AND (locked_until IS NULL OR locked_until < now())
       ORDER BY created_at ASC
       LIMIT 50
       FOR UPDATE SKIP LOCKED`
    );
    const rows = res?.rows ?? [];
    for (const row of rows) {
      await trx("lx_outbox")
        .where({ event_id: row.event_id })
        .update({ locked_by: workerId, locked_until: trx.raw("now() + interval '30 seconds'") });
      await dispatch({
        event_id: row.event_id,
        contract_name: row.contract_name,
        idempotency_key: row.idempotency_key,
        effect_name: row.effect_name,
        payload: row.payload,
      });
      await trx("lx_outbox")
        .where({ event_id: row.event_id })
        .update({
          dispatched_at: trx.fn.now(),
          locked_by: null,
          locked_until: null,
          attempts: Number(row.attempts ?? 0) + 1,
        });
      dispatched += 1;
    }
  });
  return dispatched;
}

export function startOutboxLoop(intervalMs = 2000): { stop: () => void } {
  let stopped = false;
  const timer = setInterval(() => {
    if (!stopped) {
      drainOutboxOnce().catch((err) => {
        console.error("outbox drain error:", err);
      });
    }
  }, intervalMs);
  return {
    stop: () => {
      stopped = true;
      clearInterval(timer);
    },
  };
}
"#;

const WORKFLOW_WORKER_TS: &str = r#"import { resumePendingWorkflows } from "./routers";

async function main() {
  const once = process.argv.includes("--once");
  if (once) {
    const res = await resumePendingWorkflows();
    console.log(JSON.stringify(res));
    return;
  }
  while (true) {
    await new Promise((resolve) => setTimeout(resolve, 2000));
    await resumePendingWorkflows().catch((err) => console.error("workflow_worker:", err));
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
"#;

const WORKFLOW_RESUME_ROUTES: &str = r#"  app.post("/api/workflows/resume", async (_req, res) => {
    try {
      const summary = await resumePendingWorkflows();
      return res.json({ ok: true, ...summary });
    } catch (err: any) {
      return res.status(500).json({ ok: false, error: err?.code || err?.message || "RESUME_FAILED" });
    }
  });
  app.get("/api/workflows/:runId", async (req, res) => {
    try {
      const run = await db("lx_workflow_runs").where({ run_id: req.params.runId }).first();
      if (!run) return res.status(404).json({ ok: false, error: "WORKFLOW_RUN_NOT_FOUND" });
      const steps = await db("lx_workflow_steps").where({ run_id: req.params.runId }).orderBy("step_index", "asc");
      return res.json({ ok: true, run, steps });
    } catch (err: any) {
      return res.status(500).json({ ok: false, error: err?.message || "QUERY_FAILED" });
    }
  });"#;

const CRON_HELPERS: &str = r#"function _cronFieldMatches(field: string, value: number): boolean {
  for (const part of field.split(",")) {
    const [rangePart, stepStr] = part.split("/");
    const step = stepStr ? Number(stepStr) : 1;
    if (!Number.isFinite(step) || step <= 0) return false;
    if (rangePart === "*") {
      if (value % step === 0) return true;
      continue;
    }
    const bounds = rangePart.split("-");
    const lo = Number(bounds[0]);
    const hi = bounds.length > 1 ? Number(bounds[1]) : lo;
    if (value >= lo && value <= hi && (value - lo) % step === 0) return true;
  }
  return false;
}

export function _cronMatches(schedule: string, date: Date): boolean {
  const parts = schedule.trim().split(/\s+/);
  if (parts.length !== 5) return false;
  return (
    _cronFieldMatches(parts[0], date.getUTCMinutes()) &&
    _cronFieldMatches(parts[1], date.getUTCHours()) &&
    _cronFieldMatches(parts[2], date.getUTCDate()) &&
    _cronFieldMatches(parts[3], date.getUTCMonth() + 1) &&
    _cronFieldMatches(parts[4], date.getUTCDay())
  );
}

export async function runCronJob(name: string): Promise<{ ok: true; job: string; target: string }> {
  const job = CRON_JOBS.find((j) => j.name === name);
  if (!job) throw new Error(`CRON_JOB_NOT_FOUND:${name}`);
  await job.run();
  return { ok: true, job: job.name, target: job.target };
}

export function startCronScheduler(): NodeJS.Timeout {
  const timer = setInterval(() => {
    const now = new Date();
    for (const job of CRON_JOBS) {
      if (_cronMatches(job.schedule, now)) {
        void job.run().catch((err) => console.error(`cron ${job.name} failed:`, err));
      }
    }
  }, 60_000);
  if (typeof timer.unref === "function") timer.unref();
  return timer;
}
"#;

const CRON_ROUTE: &str = r#"
  app.post("/api/cron/:name", async (req, res) => {
    const expected = opts?.cronSecret || process.env.SKYLANG_CRON_SECRET || "";
    if (!expected) {
      return res.status(503).json({ ok: false, error: "CRON_SECRET_NOT_CONFIGURED" });
    }
    const authHeader = String(req.headers.authorization || "");
    const bearer = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
    const provided = bearer || String(req.headers["x-cron-secret"] || "");
    const expBuf = Buffer.from(expected);
    const provBuf = Buffer.from(provided);
    if (expBuf.length !== provBuf.length || !timingSafeEqual(expBuf, provBuf)) {
      return res.status(401).json({ ok: false, error: "UNAUTHORIZED" });
    }
    try {
      const out = await runCronJob(req.params.name);
      return res.json(out);
    } catch (err: any) {
      const msg = String(err?.message || "");
      if (msg.startsWith("CRON_JOB_NOT_FOUND:")) {
        return res.status(404).json({ ok: false, error: "CRON_JOB_NOT_FOUND" });
      }
      return res.status(500).json({ ok: false, error: err?.code || msg || "CRON_FAILED" });
    }
  });
"#;

const WORKFLOW_CLIENT_TYPES: &str = r#"export interface WorkflowRunResult {
  ok: true;
  runId: string;
  status: "completed";
  completedSteps: string[];
  outcomes: Record<string, string>;
}

export interface WorkflowRunStatus {
  run_id: string;
  workflow_name: string;
  input_json: Record<string, unknown>;
  status: "running" | "completed" | "compensating" | "compensated" | "failed";
  completed_steps: string[];
  outcomes: Record<string, string>;
  step_results: Record<string, unknown>;
  error_code: string | null;
  locked_by: string | null;
  locked_until: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkflowStepStatus {
  run_id: string;
  step_index: number;
  step_name: string;
  status: "completed" | "compensated";
  outcome: string | null;
  error_code: string | null;
  updated_at: string;
}"#;

const CLIENT_RUNTIME_HELPERS: &str = r#"export class SkyLangApiError<Code extends string = string> extends Error {
  readonly status: number;
  readonly code: Code;
  constructor(status: number, code: Code) {
    super(`HTTP ${status}: ${code}`);
    this.status = status;
    this.code = code;
  }
}

function _decodeBase64(b64: string): Uint8Array {
  const { Buffer } = globalThis as { Buffer?: { from(value: string, encoding: "base64"): Uint8Array } };
  if (Buffer !== undefined) {
    return new Uint8Array(Buffer.from(b64, "base64"));
  }
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function _toI64(v: number | boolean): bigint {
  return typeof v === "boolean" ? (v ? 1n : 0n) : BigInt(Math.trunc(v));
}

function _fromI64(v: bigint): number {
  const n = Number(v);
  if (!Number.isSafeInteger(n)) {
    throw new SkyLangApiError(400, "ARITHMETIC_OVERFLOW");
  }
  return n;
}

void [_decodeBase64, _toI64, _fromI64];

export interface SkyLangClientOptions {
  baseUrl: string;
  getToken?: () => string | null | Promise<string | null>;
  fetchImpl?: typeof fetch;
}

export interface SkyLangRequestOptions {
  idempotencyKey?: string;
}

export interface SkyLangHealth {
  ok: true;
  system: string;
  contracts: string[];
  queries: string[];
  seams: string[];
  workflows: string[];
  wasmModules: string[];
}

export interface SkyLangOpenApiDocument {
  openapi: string;
  info: { title: string; version: string; description: string };
  paths: Record<string, unknown>;
  components?: { schemas: Record<string, unknown> };
}

export function createClient(opts: SkyLangClientOptions) {
  const baseUrl = opts.baseUrl.replace(/\/+$/g, "");
  const fetchFn = opts.fetchImpl ?? fetch;

  async function request<T>(method: string, path: string, body?: unknown, options?: SkyLangRequestOptions): Promise<T> {
    const headers: Record<string, string> = {};
    if (opts.getToken) {
      const tok = await opts.getToken();
      if (tok) headers["authorization"] = `Bearer ${tok}`;
    }
    if (body !== undefined) {
      headers["content-type"] = "application/json";
    }
    if (options?.idempotencyKey !== undefined) {
      headers["Idempotency-Key"] = options.idempotencyKey;
    }
    const res = await fetchFn(`${baseUrl}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      const payload: unknown = await res.json().catch(() => null);
      const code = typeof payload === "object" && payload !== null && "error" in payload
        && typeof payload.error === "string" && payload.error;
      throw new SkyLangApiError(res.status, code || "REQUEST_FAILED");
    }
    return (await res.json()) as T;
  }

  return {
    async health(): Promise<SkyLangHealth> {
      return request("GET", "/api/health");
    },
    async openapi(): Promise<SkyLangOpenApiDocument> {
      return request("GET", "/api/openapi.json");
    },"#;
