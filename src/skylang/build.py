"""Full-stack application builder for verified SkyLang systems (`skylang build`).

Compiles a `.lx` program or multi-file project (halting fail-closed on any Z3,
guarantees, Forge, or resolution failure) and emits a self-contained Node/Express +
PostgreSQL 16 service (`server.ts`, `routers.ts`, `auth.ts`, `migrate.ts`,
`outbox_worker.ts`, `infrastructure.ts`, `migrations/`, `wasm/*.wasm`,
`Dockerfile`) plus a zero-dependency typed TypeScript + browser-Wasm SDK
(`client.ts`).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List

from skylang.clay.backend.wasm_compiler import compile_forge_module
from skylang.loom.emitters.openapi import _query_included_fields, _query_reject_codes, _reject_codes
from skylang.loom.emitters.sql import _col
from skylang.loom.emitters.typescript import (
    _contract_result_construct,
    _emit_adt_decl,
    _emit_principal_decl,
    _emit_record_decl,
    _emit_stitch_decl,
    _router_name,
    _ts_expr,
    _ts_type,
)
from skylang.loom.ir.transition import _unwrap_list, _unwrap_optional, _unwrap_page, lower_system
from skylang.project import compile_project


@dataclass
class BuildResult:
    halted: bool
    out_dir: str
    system: str = ""
    files: List[str] = field(default_factory=list)
    diagnostics: List[Dict[str, Any]] = field(default_factory=list)
    manifest: Dict[str, Any] = field(default_factory=dict)
    repair: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "halted": self.halted,
            "out_dir": self.out_dir,
            "system": self.system,
            "files": list(self.files),
            "diagnostics": list(self.diagnostics),
            "manifest": dict(self.manifest),
        }
        if self.repair:
            payload["repair"] = dict(self.repair)
        return payload


def _camel_case(name: str) -> str:
    if not name:
        return name
    return name[:1].lower() + name[1:]


def _emit_infrastructure_ts() -> str:
    return '''/**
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
'''


def _emit_auth_ts() -> str:
    return '''/**
 * Zero-dependency HS256 JWT authentication and Principal binding middleware.
 */

import { createHmac, timingSafeEqual } from "node:crypto";
import type { RequestHandler } from "express";

function b64UrlEncode(buf: Buffer | string): string {
  const b = typeof buf === "string" ? Buffer.from(buf, "utf8") : buf;
  return b.toString("base64").replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/g, "");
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
const EMAIL_RE = /^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$/;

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
'''


def _emit_migrate_ts() -> str:
    return '''/**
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
'''


def _emit_outbox_worker_ts() -> str:
    return '''/**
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
'''


def _principal_field_specs(p_decl: Any, refinements: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not p_decl:
        return []
    specs: List[Dict[str, Any]] = []
    for fld in p_decl.fields:
        tname = fld.type_name
        targs = list(getattr(fld, "type_args", []) or [])
        while tname in refinements:
            ref = refinements[tname]
            tname = ref.base_type
            targs = list(getattr(ref, "base_args", []) or [])
        entry: Dict[str, Any] = {"name": fld.name, "type": tname}
        if tname == "Enum" and targs:
            entry["enumValues"] = targs
        specs.append(entry)
    return specs


def _emit_server_ts(
    system: Any,
    transitions_prog: Any,
    openapi_obj: Dict[str, Any],
    wasm_names: List[str],
) -> str:
    principals = {p.name: p for p in getattr(system, "principals", [])}
    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    sys_transitions = [
        t for t in getattr(transitions_prog, "transitions", []) if t.system == system.name
    ]
    sys_queries = [
        q for q in getattr(transitions_prog, "queries", []) if q.system == system.name
    ]

    router_imports: List[str] = []
    middleware_mounts: List[str] = []
    router_mounts: List[str] = []
    contract_names: List[str] = []
    query_names: List[str] = []

    for c in system.contracts:
        rname = _router_name(c.name)
        router_imports.append(rname)
        contract_names.append(c.name)
        tr = next((t for t in sys_transitions if t.contract == c.name), None)
        if tr is not None and tr.principal_param is not None:
            p_param, p_type = tr.principal_param
            p_decl = principals.get(p_type)
            req_specs = _principal_field_specs(p_decl, refinements)
            req_json = json.dumps(req_specs)
            middleware_mounts.append(
                f'  app.post("/{c.name.lower()}", requirePrincipalMiddleware({json.dumps(p_param)}, {req_json}, getSecret, false));'
            )
        router_mounts.append(f"  app.use({rname});")

    for q in getattr(system, "queries", []):
        rname = _router_name(q.name)
        router_imports.append(rname)
        query_names.append(q.name)
        qt = next((t for t in sys_queries if t.contract == q.name), None)
        if qt is not None and qt.principal_param is not None:
            p_param, p_type = qt.principal_param
            p_decl = principals.get(p_type)
            req_specs = _principal_field_specs(p_decl, refinements)
            req_json = json.dumps(req_specs)
            middleware_mounts.append(
                f'  app.get("/{q.name.lower()}", requirePrincipalMiddleware({json.dumps(p_param)}, {req_json}, getSecret, true));'
            )
        router_mounts.append(f"  app.use({rname});")

    seam_names: List[str] = []
    seam_routes: List[str] = []
    live_seams = [s for s in getattr(system, "seams", []) if getattr(s, "binds", None)]
    for s in live_seams:
        runner_cls = f"{s.name}Runner"
        router_imports.append(runner_cls)
        seam_names.append(s.name)
        slug = _camel_case(s.name)
        ctor_args = ", ".join(
            f"(params.{p.name} ?? 0)" if p.type_name in {"Int", "Quantity", "Currency", "Timestamp"} else f"(params.{p.name} ?? '')"
            for p in s.params
        )
        seam_routes.append(
            f'''  const _sse_{s.name} = new Set<express.Response>();
  app.get("/api/seams/{slug}/events", (_req, res) => {{
    res.setHeader("content-type", "text/event-stream");
    res.setHeader("cache-control", "no-cache");
    res.setHeader("connection", "keep-alive");
    res.write(": connected\\n\\n");
    _sse_{s.name}.add(res);
    _req.on("close", () => {{ _sse_{s.name}.delete(res); }});
  }});
  app.post("/api/seams/{slug}", async (req, res) => {{
    try {{
      const body = (req.body || {{}}) as Record<string, any>;
      const event = body.event ?? body;
      const params = (body.params || {{}}) as Record<string, any>;
      if (!event || typeof event.type !== "string") {{
        return res.status(400).json({{ ok: false, error: "INVALID_STITCH_EVENT" }});
      }}
      const runner = new {runner_cls}({ctor_args});
      await runner.send(event);
      const frame = `event: stitch\\ndata: ${{JSON.stringify({{ seam: {json.dumps(s.name)}, event, ok: true }})}}\\n\\n`;
      for (const clientRes of _sse_{s.name}) {{
        try {{ clientRes.write(frame); }} catch {{ _sse_{s.name}.delete(clientRes); }}
      }}
      return res.json({{ ok: true, seam: {json.dumps(s.name)}, eventType: event.type }});
    }} catch (err: any) {{
      const status = typeof err?.status === "number" ? err.status : 500;
      return res.status(status).json({{ ok: false, error: err?.code || err?.message || "SEAM_FAILED" }});
    }}
  }});'''
        )

    openapi_literal = json.dumps(openapi_obj, indent=2)
    mounts_block = "\n".join(router_mounts)
    if seam_routes:
        seam_block = "\n" + "\n".join(seam_routes)
    else:
        seam_block = ""

    workflow_names: List[str] = []
    workflow_routes: List[str] = []
    for wf in getattr(system, "workflows", []):
        fn_name = f"run{wf.name}Workflow"
        router_imports.append(fn_name)
        workflow_names.append(wf.name)
        slug = _camel_case(wf.name)
        wf_principal = next((p for p in wf.params if p.type_name in principals), None)
        if wf_principal is not None:
            p_param, p_type = wf_principal.name, wf_principal.type_name
            req_specs = _principal_field_specs(principals[p_type], refinements)
            req_json = json.dumps(req_specs)
            middleware_mounts.append(
                f'  app.post("/api/workflows/{slug}", requirePrincipalMiddleware({json.dumps(p_param)}, {req_json}, getSecret, false));'
            )
            principal_override = (
                f"\n      wfInput[{json.dumps(p_param)}] = "
                "(res.locals as Record<string, unknown>)[SKYLANG_PRINCIPAL_LOCAL];"
            )
        else:
            principal_override = ""
        workflow_routes.append(
            f'''  app.post("/api/workflows/{slug}", async (req, res) => {{
    try {{
      const rawBody = (req.body || {{}}) as Record<string, any>;
      const {{ runId, crashAfterStep, ...wfInput }} = rawBody;{principal_override}
      const out = await {fn_name}(wfInput as any, {{ runId, crashAfterStep }});
      return res.json(out);
    }} catch (err: any) {{
      const status = typeof err?.status === "number" ? err.status : 500;
      return res.status(status).json({{ ok: false, error: err?.code || err?.message || "WORKFLOW_FAILED" }});
    }}
  }});'''
        )
    if workflow_routes:
        router_imports.append("resumePendingWorkflows")
        workflow_routes.append(
            '''  app.post("/api/workflows/resume", async (_req, res) => {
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
  });'''
        )
        seam_block += "\n" + "\n".join(workflow_routes)
    mw_block = "\n".join(middleware_mounts)
    if mw_block:
        mw_block += "\n"
    fabric_metrics = ""
    if any(fd.lang != "forge" for fd in getattr(system, "fabric_decls", [])):
        router_imports.append("getFabricMetrics")
        fabric_metrics = " + getFabricMetrics()"
    cron_jobs = list(getattr(system, "crons", []))
    cron_entries_ts: List[str] = []
    for cr in cron_jobs:
        if cr.action_kind == "invoke":
            rname = _router_name(cr.target)
            exec_name = f"{rname}Execute"
            if exec_name not in router_imports:
                router_imports.append(exec_name)
            args_js = ", ".join(
                f"{k}: {json.dumps(v.value if hasattr(v, 'value') else (v.name if hasattr(v, 'name') else str(v)))}"
                for k, v in cr.args.items()
            )
            run_js = f"async () => {{ await {exec_name}({{ {args_js} }}); }}"
        else:
            fn_name = f"run{cr.target}Workflow"
            if fn_name not in router_imports:
                router_imports.append(fn_name)
            args_js = ", ".join(
                f"{k}: {json.dumps(v.value if hasattr(v, 'value') else (v.name if hasattr(v, 'name') else str(v)))}"
                for k, v in cr.args.items()
            )
            run_js = f"async () => {{ await {fn_name}({{ {args_js} }} as any, {{}}); }}"
        cron_entries_ts.append(
            f"  {{ name: {json.dumps(cr.name)}, schedule: {json.dumps(cr.schedule)}, target: {json.dumps(cr.target)}, run: {run_js} }},"
        )
    cron_block = ""
    cron_route_block = ""
    if cron_entries_ts:
        cron_block = (
            "\nexport const CRON_JOBS = [\n"
            + "\n".join(cron_entries_ts)
            + "\n];\n\n"
            """function _cronFieldMatches(field: string, value: number): boolean {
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
  const parts = schedule.trim().split(/\\s+/);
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
"""
        )
        cron_route_block = """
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
"""
    imports_csv = ", ".join(router_imports)

    return f'''/**
 * Production Express server generated by `skylang build`.
 */

import express from "express";
import {{ {"randomBytes, timingSafeEqual" if cron_entries_ts else "randomBytes"} }} from "node:crypto";
import {{ db }} from "./infrastructure";
import {{
  SKYLANG_PRINCIPAL_LOCAL,
  requirePrincipalMiddleware,
  signJwtHs256,
  verifyJwtHs256,
}} from "./auth";
import {{ {imports_csv} }} from "./routers";

export {{ signJwtHs256, verifyJwtHs256 }};

export const OPENAPI_SPEC = {openapi_literal};
{cron_block}
export interface CreateAppOptions {{
  jwtSecret?: string;
  cronSecret?: string;
  enableCron?: boolean;
  beforeJson?: (app: express.Express) => void;
  registerRoutes?: (app: express.Express, ctx: {{ db: typeof db; jwtSecret: () => string }}) => void;
}}

export function createApp(opts?: CreateAppOptions): express.Express {{
  const app = express();
  opts?.beforeJson?.(app);
  app.use(express.json());

  const getSecret = () =>
    opts?.jwtSecret || process.env.JWT_SECRET || "skylang-dev-secret";

  const metrics = {{
    httpRequests: 0,
    durationMsSum: 0,
    durationMsCount: 0,
    invariantRejects: 0,
    workflowRuns: 0,
  }};

  app.use((req, res, next) => {{
    const t0 = Date.now();
    const rawTp = String(req.headers["traceparent"] || "").trim();
    const traceparent = rawTp || `00-${{randomBytes(16).toString("hex")}}-${{randomBytes(8).toString("hex")}}-01`;
    res.setHeader("traceparent", traceparent);
    res.on("finish", () => {{
      const dur = Date.now() - t0;
      metrics.httpRequests += 1;
      metrics.durationMsSum += dur;
      metrics.durationMsCount += 1;
      if (res.statusCode >= 400 && res.statusCode < 500) metrics.invariantRejects += 1;
      if (req.path.startsWith("/api/workflows/") && req.method === "POST") metrics.workflowRuns += 1;
      if (process.env.SKYLANG_JSON_LOGS === "1") {{
        console.log(JSON.stringify({{ ts: new Date().toISOString(), level: "info", traceparent, method: req.method, path: req.path, status: res.statusCode, duration_ms: dur }}));
      }}
    }});
    next();
  }});

  app.get("/livez", (_req, res) => res.json({{ ok: true, live: true, system: {json.dumps(system.name)} }}));

  app.get("/readyz", async (_req, res) => {{
    try {{
      if (typeof (db as any).raw === "function") {{
        await (db as any).raw("SELECT 1");
      }}
      return res.json({{ ok: true, ready: true, system: {json.dumps(system.name)} }});
    }} catch {{
      return res.status(503).json({{ ok: false, ready: false, error: "DB_UNAVAILABLE" }});
    }}
  }});

  app.get("/metrics", (_req, res) => {{
    res.setHeader("Content-Type", "text/plain; version=0.0.4; charset=utf-8");
    return res.send(
      `# TYPE skylang_http_requests_total counter\n` +
      `skylang_http_requests_total ${{metrics.httpRequests}}\n` +
      `# TYPE skylang_contract_duration_ms_sum counter\n` +
      `skylang_contract_duration_ms_sum ${{metrics.durationMsSum}}\n` +
      `# TYPE skylang_contract_duration_ms_count counter\n` +
      `skylang_contract_duration_ms_count ${{metrics.durationMsCount}}\n` +
      `# TYPE skylang_invariant_rejects_total counter\n` +
      `skylang_invariant_rejects_total ${{metrics.invariantRejects}}\n` +
      `# TYPE skylang_workflow_runs_total counter\n` +
      `skylang_workflow_runs_total ${{metrics.workflowRuns}}\n`{fabric_metrics}
    );
  }});

  app.get("/api/health", async (_req, res) => {{
    try {{
      if (typeof (db as any).raw === "function") {{
        await (db as any).raw("SELECT 1");
      }}
      return res.json({{
        ok: true,
        system: {json.dumps(system.name)},
        contracts: {json.dumps(contract_names)},
        queries: {json.dumps(query_names)},
        seams: {json.dumps(seam_names)},
        workflows: {json.dumps(workflow_names)},
        wasmModules: {json.dumps(wasm_names)},
      }});
    }} catch {{
      return res.status(503).json({{ ok: false, error: "DB_UNAVAILABLE" }});
    }}
  }});

  app.get("/api/openapi.json", (_req, res) => {{
    return res.json(OPENAPI_SPEC);
  }});

{mw_block}{mounts_block}{seam_block}{cron_route_block}
  opts?.registerRoutes?.(app, {{ db, jwtSecret: getSecret }});
  if ({"opts?.enableCron || process.env.SKYLANG_ENABLE_CRON === '1'" if cron_entries_ts else "false"}) {{
    {"startCronScheduler();" if cron_entries_ts else ""}
  }}

  return app;
}}

if (require.main === module) {{
  const port = Number(process.env.PORT || 3000);
  (async () => {{
    if (process.env.SKYLANG_SKIP_MIGRATE !== "1") {{
      const migrateMod = "./" + "migrate";
      const {{ runMigrations }} = require(migrateMod) as {{ runMigrations: () => Promise<string[]> }};
      await runMigrations();
    }}
    const app = createApp();
    const srv = app.listen(port, () => {{
      console.log(`SkyLang {system.name} listening on :${{port}}`);
    }});
    const shutdown = () => srv.close(() => process.exit(0));
    process.on("SIGTERM", shutdown);
    process.on("SIGINT", shutdown);
  }})().catch((err) => {{
    console.error(err);
    process.exit(1);
  }});
}}
'''


def _emit_client_wasm_joint(joint: Any, records: Dict[str, Any]) -> str:
    z_mod = getattr(joint, "resolved_z_module", None)
    if z_mod is None:
        return ""
    wasm_bytes = compile_forge_module(z_mod)
    b64 = base64.b64encode(wasm_bytes).decode("ascii")
    methods: List[str] = []

    for sig in joint.functions:
        params_ts = ", ".join(f"{p.name}: {_ts_type(p.type_name)}" for p in sig.params)
        ret_ts = _ts_type(sig.return_type)
        has_composite_arg = any(
            p.type_name in records or _unwrap_list(p.type_name) is not None
            for p in sig.params
        )
        marshal_lines: List[str] = []
        if has_composite_arg:
            marshal_lines.append("      exports.reset_heap();")
        wasm_args: List[str] = []
        for p in sig.params:
            if p.type_name in records:
                rec = records[p.type_name]
                ptr_var = f"_ptr_{p.name}"
                view_var = f"_view_{p.name}"
                base_var = f"_base_{p.name}"
                n_fields = len(rec.fields)
                marshal_lines.append(
                    f"      const {ptr_var} = exports.alloc(BigInt({n_fields * 8}));"
                )
                marshal_lines.append(
                    f"      const {view_var} = new BigInt64Array(memory.buffer);"
                )
                marshal_lines.append(
                    f"      const {base_var} = Number({ptr_var} >> 3n);"
                )
                for idx, fld in enumerate(rec.fields):
                    marshal_lines.append(
                        f"      {view_var}[{base_var} + {idx}] = _toI64({p.name}.{fld.name});"
                    )
                wasm_args.append(ptr_var)
            else:
                list_info = _unwrap_list(p.type_name)
                if list_info is not None:
                    elem_t, _bound = list_info
                    ptr_var = f"_ptr_{p.name}"
                    len_var = f"_len_{p.name}"
                    view_var = f"_view_{p.name}"
                    marshal_lines.append(
                        f"      const {len_var} = BigInt({p.name}.length);"
                    )
                    if elem_t in records:
                        rec = records[elem_t]
                        stride = len(rec.fields)
                        marshal_lines.append(
                            f"      const {ptr_var} = {p.name}.length > 0 ? exports.alloc(BigInt({p.name}.length * {stride} * 8)) : 0n;"
                        )
                        marshal_lines.append(
                            f"      const {view_var} = new BigInt64Array(memory.buffer);"
                        )
                        marshal_lines.append(
                            f"      for (let _i = 0; _i < {p.name}.length; _i++) {{"
                        )
                        marshal_lines.append(
                            f"        const _base = Number({ptr_var} >> 3n) + _i * {stride};"
                        )
                        for idx, fld in enumerate(rec.fields):
                            marshal_lines.append(
                                f"        {view_var}[_base + {idx}] = _toI64({p.name}[_i].{fld.name});"
                            )
                        marshal_lines.append("      }")
                    else:
                        marshal_lines.append(
                            f"      const {ptr_var} = {p.name}.length > 0 ? exports.alloc(BigInt({p.name}.length * 8)) : 0n;"
                        )
                        marshal_lines.append(
                            f"      const {view_var} = new BigInt64Array(memory.buffer);"
                        )
                        marshal_lines.append(
                            f"      for (let _i = 0; _i < {p.name}.length; _i++) {{"
                        )
                        marshal_lines.append(
                            f"        {view_var}[Number({ptr_var} >> 3n) + _i] = _toI64({p.name}[_i]);"
                        )
                        marshal_lines.append("      }")
                    wasm_args.extend([ptr_var, len_var])
                else:
                    wasm_args.append(f"_toI64({p.name})")

        args_bi = ", ".join(wasm_args)
        unmarshal_lines: List[str] = []
        if sig.return_type in records:
            rec = records[sig.return_type]
            unmarshal_lines.append(
                "      const _retView = new BigInt64Array(memory.buffer);"
            )
            unmarshal_lines.append("      const _retBase = Number(raw >> 3n);")
            field_inits = []
            for idx, fld in enumerate(rec.fields):
                conv = (
                    f"_retView[_retBase + {idx}] !== 0n"
                    if fld.type_name == "Bool"
                    else f"_fromI64(_retView[_retBase + {idx}])"
                )
                field_inits.append(f"{fld.name}: {conv}")
            unmarshal_lines.append(
                f"      const result: {ret_ts} = {{ {', '.join(field_inits)} }};"
            )
        elif sig.return_type == "Bool":
            unmarshal_lines.append("      const result = raw !== 0n;")
        else:
            unmarshal_lines.append("      const result = _fromI64(raw);")

        marshal_body = "\n".join(marshal_lines)
        if marshal_body:
            marshal_body += "\n"
        unmarshal_body = "\n".join(unmarshal_lines)

        post_checks = ""
        if getattr(sig, "is_unbounded", False) and sig.ensures:
            env_names = {p.name for p in sig.params} | {"result"}
            checks = [
                f'      if (!({_ts_expr(ens, env_names, set())})) throw new SkyLangApiError(500, "FORGE_POSTCONDITION_FAILED");'
                for ens in sig.ensures
            ]
            post_checks = "\n" + "\n".join(checks)

        methods.append(
            f"    {sig.name}({params_ts}): {ret_ts} {{\n"
            f"{marshal_body}"
            f"      let raw: bigint;\n"
            f"      try {{\n"
            f"        raw = exports.{sig.name}({args_bi});\n"
            f"      }} catch {{\n"
            f'        throw new SkyLangApiError(500, "FORGE_FUEL_EXHAUSTED");\n'
            f"      }}\n"
            f"{unmarshal_body}{post_checks}\n"
            f"      return result;\n"
            f"    }}"
        )

    methods_body = ",\n".join(methods)
    return f'''const _{joint.name}_WASM_B64 = "{b64}";

export function create{joint.name}Wasm(wasmBytes?: Uint8Array) {{
  const bytes = wasmBytes ?? _decodeBase64(_{joint.name}_WASM_B64);
  const mod = new WebAssembly.Module(bytes as unknown as BufferSource);
  const inst = new WebAssembly.Instance(mod);
  const exports = inst.exports as unknown as Record<string, (...args: bigint[]) => bigint>;
  const memory = inst.exports.memory as WebAssembly.Memory;
  return {{
{methods_body}
  }};
}}'''


def _emit_client_ts(system: Any, transitions_prog: Any) -> str:
    records = {r.name: r for r in getattr(system, "records", [])}
    sys_queries = {q.contract: q for q in transitions_prog.queries if q.system == system.name}

    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    type_defs: List[str] = (
        [_emit_record_decl(rec, refinements) for rec in getattr(system, "records", [])]
        + [_emit_principal_decl(p, refinements) for p in getattr(system, "principals", [])]
        + [_emit_adt_decl(a, refinements) for a in getattr(system, "adts", [])]
        + [_emit_stitch_decl(st, refinements) for st in getattr(system, "stitches", [])]
    )
    for entity in system.entities:
        fields = "\n".join(
            f"  {_col(fld.name)}: {_ts_type(fld.type_name, refinements)};"
            for fld in entity.fields
        )
        type_defs.append(f"export interface {entity.name} {{\n{fields}\n}}")

    client_methods: List[str] = []

    def _emit_reject_types(name: str, codes: list[str]) -> None:
        reject_type = f"{name}RejectCode"
        if codes:
            code_list = f"_{name}RejectCodes"
            type_defs.append(f"""const {code_list} = {json.dumps(codes)} as const;
export type {reject_type} = (typeof {code_list})[number];
export function is{name}Reject(error: unknown): error is SkyLangApiError<{reject_type}> {{
  return error instanceof SkyLangApiError && {code_list}.some((code) => code === error.code);
}}""")
        else:
            type_defs.append(f"export type {reject_type} = never;")

    def _emit_iface_and_method(op: Any, tr: Any, is_query: bool) -> None:
        iface_name = f"{op.name}Input"
        client_iface = f"{op.name}ClientInput"
        p_param = tr.principal_param[0] if tr and tr.principal_param else None
        fields_lines: List[str] = []
        for param in op.params:
            opt_inner = _unwrap_optional(param.type_name)
            if opt_inner is not None:
                fields_lines.append(f"  {param.name}?: {_ts_type(opt_inner, refinements)} | null;")
            else:
                fields_lines.append(f"  {param.name}: {_ts_type(param.type_name, refinements)};")
        if is_query and tr.query_page_binding:
            fields_lines.extend(["  cursor?: string;", "  limit?: number;"])
        iface_body = "\n".join(fields_lines)
        type_defs.append(f"export interface {iface_name} {{\n{iface_body}\n}}")
        if p_param:
            type_defs.append(
                f'export type {client_iface} = Omit<{iface_name}, "{p_param}">;'
            )
            arg_type = client_iface
        else:
            arg_type = iface_name

        method_name = _camel_case(op.name)
        if is_query:
            included_types = _query_included_fields(tr)

            def response_type(type_name: str) -> str:
                if page := _unwrap_page(type_name):
                    return f"{{ items: Array<{response_type(page[0])}>; next_cursor: string | null }}"
                if inner := _unwrap_optional(type_name):
                    return f"{response_type(inner)} | null"
                if list_info := _unwrap_list(type_name):
                    return f"Array<{response_type(list_info[0])}>"
                if fields := included_types.get(type_name):
                    props = "; ".join(f"{name}?: {target} | null" for name, target in fields.items())
                    return f"{type_name} & {{ included?: {{ {props} }} }}"
                return _ts_type(type_name, refinements)

            return_type = response_type(op.return_type)
            _emit_reject_types(op.name, _query_reject_codes(tr))
            client_methods.append(
                f"""    async {method_name}(input: {arg_type}, options?: SkyLangRequestOptions): Promise<{return_type}> {{
      const params = new URLSearchParams();
      for (const [k, v] of Object.entries(input ?? {{}})) {{
        if (v !== undefined && v !== null) params.set(k, String(v));
      }}
      const qs = params.toString();
      return request("GET", "/{op.name.lower()}" + (qs ? "?" + qs : ""), undefined, options);
    }}"""
            )
        else:
            return_type = f"{op.name}Result"
            construct = _contract_result_construct(tr.operations)
            payload_type = construct.entity if construct is not None else "null"
            if op.outcomes:
                outcomes = " | ".join(json.dumps(outcome) for outcome in op.outcomes)
                type_defs.append(f"""export interface {return_type} {{
  ok: true;
  outcome: {outcomes};
  result: {payload_type};
}}""")
            elif construct is not None:
                type_defs.append(f"export interface {return_type} extends {payload_type} {{}}")
            else:
                type_defs.append(f"export type {return_type} = null;")

            _emit_reject_types(op.name, _reject_codes(system, op.name, transitions_prog))

            client_methods.append(
                f"""    async {method_name}(input: {arg_type}, options?: SkyLangRequestOptions): Promise<{return_type}> {{
      return request("POST", "/{op.name.lower()}", input, options);
    }}"""
            )

    for c in system.contracts:
        tr = transitions_prog.for_contract(c.name, system=system.name)
        _emit_iface_and_method(c, tr, is_query=False)
    for q in getattr(system, "queries", []):
        _emit_iface_and_method(q, sys_queries[q.name], is_query=True)
    for s in getattr(system, "seams", []):
        if getattr(s, "binds", None):
            slug = _camel_case(s.name)
            client_methods.append(
                f"""    async send{s.name}(event: {s.binds}, params?: Record<string, unknown>): Promise<{{ ok: true; seam: {json.dumps(s.name)}; eventType: {s.binds}["type"] }}> {{
      return request("POST", "/api/seams/{slug}", {{ event, params: params ?? {{}} }});
    }}"""
            )
    principal_names = {p.name for p in getattr(system, "principals", [])}
    workflows = getattr(system, "workflows", [])
    for wf in workflows:
        slug = _camel_case(wf.name)
        wf_fields = "; ".join(f"{p.name}: {_ts_type(p.type_name, refinements)}" for p in wf.params)
        type_defs.append(f"export interface {wf.name}WorkflowInput {{ {wf_fields}; }}")
        wf_principal = next((p.name for p in wf.params if p.type_name in principal_names), None)
        if wf_principal is not None:
            client_iface = f"{wf.name}WorkflowClientInput"
            type_defs.append(f'export type {client_iface} = Omit<{wf.name}WorkflowInput, "{wf_principal}">;')
            wf_arg_type = client_iface
        else:
            wf_arg_type = f"{wf.name}WorkflowInput"
        client_methods.append(
            f"""    async run{wf.name}(input: {wf_arg_type} & {{ runId?: string; crashAfterStep?: string }}): Promise<WorkflowRunResult> {{
      return request("POST", "/api/workflows/{slug}", input);
    }}"""
        )
    if workflows:
        type_defs.append("""export interface WorkflowRunResult {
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
}""")
        client_methods.append(
            """    async getWorkflowRun(runId: string): Promise<{ ok: true; run: WorkflowRunStatus; steps: WorkflowStepStatus[] }> {
      return request("GET", `/api/workflows/${encodeURIComponent(runId)}`);
    }"""
        )
        client_methods.append(
            """    async resumeWorkflows(): Promise<{ ok: true; resumed: number; completed: number; compensated: number }> {
      return request("POST", "/api/workflows/resume", {});
    }"""
        )

    wasm_blocks = [
        _emit_client_wasm_joint(j, records)
        for j in getattr(system, "forge_joints", [])
        if getattr(j, "resolved_z_module", None) is not None
    ]
    wasm_section = "\n\n".join(b for b in wasm_blocks if b)
    if wasm_section:
        wasm_section = "\n\n" + wasm_section

    types_block = "\n\n".join(type_defs)
    methods_block = ",\n".join(client_methods)

    return f'''/**
 * Zero-drift typed client SDK & browser-callable Wasm bindings generated by `skylang build`.
 */

{types_block}

export class SkyLangApiError<Code extends string = string> extends Error {{
  readonly status: number;
  readonly code: Code;
  constructor(status: number, code: Code) {{
    super(`HTTP ${{status}}: ${{code}}`);
    this.status = status;
    this.code = code;
  }}
}}

function _decodeBase64(b64: string): Uint8Array {{
  const {{ Buffer }} = globalThis as {{ Buffer?: {{ from(value: string, encoding: "base64"): Uint8Array }} }};
  if (Buffer !== undefined) {{
    return new Uint8Array(Buffer.from(b64, "base64"));
  }}
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}}

function _toI64(v: number | boolean): bigint {{
  return typeof v === "boolean" ? (v ? 1n : 0n) : BigInt(Math.trunc(v));
}}

function _fromI64(v: bigint): number {{
  const n = Number(v);
  if (!Number.isSafeInteger(n)) {{
    throw new SkyLangApiError(400, "ARITHMETIC_OVERFLOW");
  }}
  return n;
}}

void [_decodeBase64, _toI64, _fromI64];

export interface SkyLangClientOptions {{
  baseUrl: string;
  getToken?: () => string | null | Promise<string | null>;
  fetchImpl?: typeof fetch;
}}

export interface SkyLangRequestOptions {{
  idempotencyKey?: string;
}}

export interface SkyLangHealth {{
  ok: true;
  system: string;
  contracts: string[];
  queries: string[];
  seams: string[];
  workflows: string[];
  wasmModules: string[];
}}

export interface SkyLangOpenApiDocument {{
  openapi: string;
  info: {{ title: string; version: string; description: string }};
  paths: Record<string, unknown>;
  components?: {{ schemas: Record<string, unknown> }};
}}

export function createClient(opts: SkyLangClientOptions) {{
  const baseUrl = opts.baseUrl.replace(/\\/+$/g, "");
  const fetchFn = opts.fetchImpl ?? fetch;

  async function request<T>(method: string, path: string, body?: unknown, options?: SkyLangRequestOptions): Promise<T> {{
    const headers: Record<string, string> = {{}};
    if (opts.getToken) {{
      const tok = await opts.getToken();
      if (tok) headers["authorization"] = `Bearer ${{tok}}`;
    }}
    if (body !== undefined) {{
      headers["content-type"] = "application/json";
    }}
    if (options?.idempotencyKey !== undefined) {{
      headers["Idempotency-Key"] = options.idempotencyKey;
    }}
    const res = await fetchFn(`${{baseUrl}}${{path}}`, {{
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    }});
    if (!res.ok) {{
      const payload: unknown = await res.json().catch(() => null);
      const code = typeof payload === "object" && payload !== null && "error" in payload
        && typeof payload.error === "string" && payload.error;
      throw new SkyLangApiError(res.status, code || "REQUEST_FAILED");
    }}
    return (await res.json()) as T;
  }}

  return {{
    async health(): Promise<SkyLangHealth> {{
      return request("GET", "/api/health");
    }},
    async openapi(): Promise<SkyLangOpenApiDocument> {{
      return request("GET", "/api/openapi.json");
    }},
{methods_block}
  }};
}}{wasm_section}
'''


def _emit_package_json(
    system_name: str,
    *,
    has_ts_fabric: bool,
    ts_manifest_dirs: List[str],
) -> str:
    pkg_name = f"skylang-{system_name.lower()}-service"
    scripts = {
        "build": "tsc && tsc -p tsconfig.fabrics.json" if has_ts_fabric else "tsc",
        "migrate": "node dist/migrate.js",
        "start": "node dist/server.js",
    }
    if ts_manifest_dirs:
        scripts["postinstall"] = " && ".join(
            f"npm --prefix {directory} install" for directory in ts_manifest_dirs
        )
    return json.dumps(
        {
            "name": pkg_name,
            "version": "0.1.0",
            "private": True,
            "scripts": scripts,
            "dependencies": {
                "express": "^5.2.1",
                "knex": "^3.3.0",
                "pg": "^8.22.0",
            },
            "devDependencies": {
                "@types/express": "^5.0.6",
                "@types/node": "^26.1.1",
                "@types/pg": "^8.15.6",
                "typescript": "^5.9.3",
            },
        },
        indent=2,
    ) + "\n"


def _emit_tsconfig_json(
    *,
    has_ts_fabric: bool,
    fabric_sources: List[str] | None = None,
) -> str:
    options = {
        "target": "ES2022",
        "module": "NodeNext" if has_ts_fabric else "commonjs",
        "moduleResolution": "NodeNext" if has_ts_fabric else "node",
        "strict": False,
        "esModuleInterop": True,
        "skipLibCheck": True,
        "types": ["node"],
    }
    if fabric_sources is not None:
        # Emit modules beside their copied sources so Node can resolve their package.json and dependencies.
        return json.dumps({"compilerOptions": options, "files": fabric_sources}, indent=2) + "\n"
    options["outDir"] = "dist"
    return json.dumps(
        {
            "compilerOptions": options,
            "include": ["*.ts"],
        },
        indent=2,
    ) + "\n"


def _emit_dockerfile(
    *,
    has_ui: bool = False,
    has_py_manifest: bool = False,
    ts_manifest_dirs: List[str],
) -> str:
    py_stage = "RUN pip install --no-cache-dir -r fabrics/*/requirements.txt 2>/dev/null || true\n" if has_py_manifest else ""
    ui_copy = "COPY --from=build /app/ui ./ui\n" if has_ui else ""
    ts_manifests = "".join(
        f"COPY {directory}/package.json ./{directory}/\n" for directory in ts_manifest_dirs
    )
    return f"""FROM node:20-alpine AS build
WORKDIR /app
COPY package.json tsconfig.json ./
{ts_manifests}RUN npm install
COPY . .
RUN npm run build

FROM node:20-alpine
WORKDIR /app
ENV NODE_ENV=production
COPY --from=build /app/package.json ./
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
COPY --from=build /app/migrations ./migrations
COPY --from=build /app/wasm ./wasm
COPY --from=build /app/fabrics ./fabrics
{ui_copy}{py_stage}EXPOSE 3000
CMD ["node", "dist/server.js"]
"""


def _emit_docker_compose(has_workflows: bool) -> str:
    wf_svc = """
  workflow_worker:
    build: .
    command: ["node", "dist/workflow_worker.js"]
    environment:
      DATABASE_URL: postgresql://lx:lx@postgres:5432/lx
    depends_on:
      postgres:
        condition: service_healthy
""" if has_workflows else ""
    return f"""services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: lx
      POSTGRES_PASSWORD: lx
      POSTGRES_DB: lx
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U lx -d lx"]
      interval: 5s
      timeout: 3s
      retries: 10
  api:
    build: .
    ports:
      - "3000:3000"
    environment:
      DATABASE_URL: postgresql://lx:lx@postgres:5432/lx
    depends_on:
      postgres:
        condition: service_healthy
  outbox_worker:
    build: .
    command: ["node", "dist/outbox_worker.js"]
    environment:
      DATABASE_URL: postgresql://lx:lx@postgres:5432/lx
    depends_on:
      postgres:
        condition: service_healthy{wf_svc}"""


def build_project(
    target: Path | str,
    out_dir: Path | str,
    *,
    use_cache: bool = True,
) -> BuildResult:
    """Compile a verified SkyLang project and emit a deployable Node/PG16 service + SDK."""
    out = Path(out_dir).resolve()
    from skylang.repair import build_build_repair, build_check_repair

    res, loaded = compile_project(target, run_surfaces=False, use_cache=use_cache)
    if res.halted or loaded is None:
        br = BuildResult(
            halted=True,
            out_dir=str(out),
            diagnostics=list(res.diagnostics),
        )
        br.repair = build_build_repair(
            br, compile_result=res, loaded=loaded, target=Path(target)
        )
        return br

    system = loaded.program.systems[0]
    lxd_diags: List[Dict[str, Any]] = []
    for sys_item in loaded.program.systems:
        if getattr(sys_item, "abstract_contracts", []):
            names = ", ".join(c.name for c in sys_item.abstract_contracts)
            lxd_diags.append(
                {
                    "stage": "dof",
                    "code": "LXD002",
                    "message": f"system {sys_item.name} retains unrealized abstract contract(s): {names}",
                }
            )
        if getattr(sys_item, "dof_spec", None) == "open":
            lxd_diags.append(
                {
                    "stage": "dof",
                    "code": "LXD002",
                    "message": f"system {sys_item.name} declares dof: open and cannot build until collapsed to a finite envelope",
                }
            )
        for c in sys_item.contracts:
            if getattr(c, "dof_spec", None) == "open":
                lxd_diags.append(
                    {
                        "stage": "dof",
                        "code": "LXD002",
                        "message": f"contract {sys_item.name}/{c.name} declares dof: open and cannot build until collapsed",
                    }
                )
    for scope_key, info in getattr(res.verify, "semantic_dof", {}).items():
        if info.get("status") == "empty":
            lxd_diags.append(
                {
                    "stage": "dof",
                    "code": "LXD002",
                    "message": f"{scope_key} has empty logical world set (DoF = 0)",
                }
            )
    if lxd_diags:
        br = BuildResult(
            halted=True,
            out_dir=str(out),
            system=system.name,
            diagnostics=lxd_diags,
        )
        br.repair = build_check_repair(br, loaded=loaded, target=Path(target))
        return br

    transitions_prog = lower_system(system)
    # Build TransitionProgram wrapper for query + transition lookup
    from skylang.loom.ir.transition import lower_program

    prog_ir = lower_program(loaded.program)

    out.mkdir(parents=True, exist_ok=True)
    mig_dir = out / "migrations"
    mig_dir.mkdir(parents=True, exist_ok=True)
    wasm_dir = out / "wasm"
    wasm_dir.mkdir(parents=True, exist_ok=True)

    written: List[str] = []

    def _write(rel: str, text: str, *, newline: str | None = None) -> None:
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline=newline)
        written.append(rel)

    sql_text = res.emissions.get("sql", "")
    _write("schema.sql", sql_text)

    src_mig_dir = loaded.project_dir / "migrations"
    src_migs = sorted(src_mig_dir.glob("*.sql")) if src_mig_dir.is_dir() else []
    if src_migs:
        for mf in src_migs:
            _write(f"migrations/{mf.name}", mf.read_text(encoding="utf-8"))
    else:
        _write("migrations/0001_initial.sql", sql_text)
    if getattr(system, "workflows", []):
        _write(
            "migrations/skylang_workflow_step_results.sql",
            "ALTER TABLE IF EXISTS lx_workflow_runs ADD COLUMN IF NOT EXISTS "
            "step_results JSONB NOT NULL DEFAULT '{}'::jsonb;\n",
        )

    openapi_raw = res.emissions.get("openapi", "{}")
    openapi_obj = json.loads(openapi_raw) if isinstance(openapi_raw, str) else openapi_raw
    _write("openapi.json", json.dumps(openapi_obj, indent=2) + "\n")

    wasm_digests: Dict[str, str] = {}
    for jname, raw_wasm in res.emissions.get("forge_wasm", {}).items():
        wbytes = bytes(raw_wasm) if isinstance(raw_wasm, (bytes, bytearray)) else base64.b64decode(raw_wasm)
        wrel = f"wasm/{jname}.wasm"
        (out / wrel).write_bytes(wbytes)
        written.append(wrel)
        wasm_digests[jname] = "sha256:" + hashlib.sha256(wbytes).hexdigest()

    fabric_manifest: List[Dict[str, Any]] = []
    ts_fabric_sources: List[str] = []
    ts_manifest_dirs: List[str] = []
    for fd in getattr(system, "fabric_decls", []):
        if fd.lang == "forge":
            continue
        meta = getattr(fd, "resolved_meta", None)
        is_typescript = getattr(meta, "lang", None) == "typescript"
        fabric_dir = f"fabrics/{fd.name}"
        if meta is not None and Path(meta.source_path).is_file():
            frel = f"{fabric_dir}/{Path(meta.source_path).name}"
            ftarget = out / frel
            ftarget.parent.mkdir(parents=True, exist_ok=True)
            ftarget.write_bytes(Path(meta.source_path).read_bytes())
            written.append(frel)
            if is_typescript:
                ts_fabric_sources.append(frel)
        m_path_str = str(getattr(meta, "extra", {}).get("manifest_path", "")) if meta else ""
        if m_path_str and Path(m_path_str).is_file():
            mname = "package.json" if is_typescript else Path(m_path_str).name
            mrel = f"{fabric_dir}/{mname}"
            mtarget = out / mrel
            mtarget.parent.mkdir(parents=True, exist_ok=True)
            mtarget.write_bytes(Path(m_path_str).read_bytes())
            written.append(mrel)
            if is_typescript:
                ts_manifest_dirs.append(fabric_dir)
        fabric_manifest.append(
            {
                "name": fd.name,
                "lang": fd.lang,
                "timeout_ms": fd.timeout_ms,
                "pool_size": getattr(fd, "pool_size", 1),
                "memory_mb": getattr(fd, "memory_mb", 256),
                "persistent": bool(getattr(meta, "extra", {}).get("persistent", False)) if meta else False,
                "sha256": getattr(meta, "source_sha256", ""),
                "manifest_sha256": str(getattr(meta, "extra", {}).get("manifest_sha256", "")) if meta else "",
                "functions": [fn.name for fn in fd.functions],
            }
        )

    _write("infrastructure.ts", _emit_infrastructure_ts())
    _write("routers.ts", res.emissions.get("typescript", ""))
    _write("auth.ts", _emit_auth_ts())
    _write("migrate.ts", _emit_migrate_ts())
    _write("outbox_worker.ts", _emit_outbox_worker_ts())
    if getattr(system, "workflows", []):
        _write(
            "workflow_worker.ts",
            '''import { resumePendingWorkflows } from "./routers";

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
''',
        )
    _write(
        "server.ts",
        _emit_server_ts(system, prog_ir, openapi_obj, sorted(wasm_digests.keys())),
    )
    _write("client.ts", _emit_client_ts(system, prog_ir))
    if system.screens:
        from skylang.screen_emitter import emit_screen_files

        assert res.resolved is not None
        for screen_rel, screen_content in emit_screen_files(res.resolved.system(system.name), prog_ir).items():
            _write(screen_rel, screen_content)
    has_ts_fabric = bool(ts_fabric_sources)
    _write("package.json", _emit_package_json(
        system.name, has_ts_fabric=has_ts_fabric, ts_manifest_dirs=ts_manifest_dirs,
    ))
    _write("tsconfig.json", _emit_tsconfig_json(has_ts_fabric=has_ts_fabric))
    if has_ts_fabric:
        _write("tsconfig.fabrics.json", _emit_tsconfig_json(
            has_ts_fabric=True, fabric_sources=ts_fabric_sources,
        ))
    views = getattr(system, "views", [])
    has_py_manifest = any(f.get("lang") == "python" and f.get("manifest_sha256") for f in fabric_manifest)
    _write("Dockerfile", _emit_dockerfile(
        has_ui=bool(views), has_py_manifest=has_py_manifest, ts_manifest_dirs=ts_manifest_dirs,
    ))
    _write("docker-compose.yml", _emit_docker_compose(bool(getattr(system, "workflows", []))))
    if views:
        from skylang.ui_emitter import emit_reactive_ui_files

        for ui_rel, ui_content in emit_reactive_ui_files(system).items():
            _write(ui_rel, ui_content)

    if getattr(res.verify, "proof_certificate", None) is not None:
        _write("proof_cert.json", json.dumps(res.verify.proof_certificate, indent=2) + "\n")

    if res.ui_ir is not None:
        from skylang.loom.ir.ui_ir import ui_ir_json

        _write("ui_ir.json", ui_ir_json(res.ui_ir), newline="\n")

    sys_dof = getattr(system, "dof_spec", None)
    manifest = {
        "system": system.name,
        "refines": getattr(system, "refines", None),
        "dof_spec": sys_dof if sys_dof is not None else 1,
        "semantic_dof": dict(getattr(res.verify, "semantic_dof", {})),
        "proof_tiers_summary": dict((getattr(res.verify, "proof_certificate", None) or {}).get("summary", {})),
        "waivers": list(getattr(res.verify, "waivers", [])),
        "contracts": [c.name for c in system.contracts],
        "queries": [q.name for q in getattr(system, "queries", [])],
        "seams": [s.name for s in getattr(system, "seams", []) if getattr(s, "binds", None)],
        "workflows": [wf.name for wf in getattr(system, "workflows", [])],
        "collapses": [
            {"spec": col.spec_name, "target": col.target_name}
            for col in getattr(system, "collapses", [])
        ],
        "outcomes": {
            c.name: list(getattr(c, "outcomes", []))
            for c in system.contracts
            if getattr(c, "outcomes", [])
        },
        "ui": [v.name for v in views],
        "fabrics": fabric_manifest,
        "wasm": wasm_digests,
        "files": sorted(written + ["build_manifest.json"]),
    }
    _write("build_manifest.json", json.dumps(manifest, indent=2) + "\n")

    br = BuildResult(
        halted=False,
        out_dir=str(out),
        system=system.name,
        files=sorted(written),
        manifest=manifest,
    )
    br.repair = build_build_repair(br, loaded=loaded, target=Path(target))
    return br
