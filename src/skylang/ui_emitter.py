"""Rich reactive Vite + React + TypeScript UI generator for `skylang build` (`v0.8`)."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List


def _camel_case(name: str) -> str:
    return name[0].lower() + name[1:] if name else name


def _enum_choices(type_name: str) -> List[str]:
    if type_name.startswith("Enum(") and type_name.endswith(")"):
        return [x.strip() for x in type_name[5:-1].split(",") if x.strip()]
    return []


def _param_ui_spec(param: Any, adts_by_name: Dict[str, Any], refinements: Dict[str, Any]) -> Dict[str, Any]:
    tname = param.type_name
    while tname in refinements:
        tname = refinements[tname].base_type
    if tname.startswith("Optional<") and tname.endswith(">"):
        tname = tname[9:-1].strip()
    enums = _enum_choices(tname)
    if enums:
        return {"name": param.name, "kind": "enum", "options": enums}
    if tname in adts_by_name:
        adt = adts_by_name[tname]
        variants = [
            {
                "name": v.name,
                "fields": [
                    {
                        "name": f.name,
                        "kind": "number"
                        if f.type_name in {"Int", "Quantity", "Currency", "Timestamp"}
                        else ("bool" if f.type_name == "Bool" else "text"),
                    }
                    for f in v.fields
                ],
            }
            for v in adt.variants
        ]
        return {"name": param.name, "kind": "adt", "variants": variants}
    if tname == "Bool":
        return {"name": param.name, "kind": "bool"}
    if tname in {"Int", "Quantity", "Currency", "Timestamp"}:
        return {"name": param.name, "kind": "number"}
    if tname == "UUID":
        return {"name": param.name, "kind": "uuid"}
    return {"name": param.name, "kind": "text"}


def emit_reactive_ui_files(system: Any) -> Dict[str, str]:
    """Return `{rel_path: content}` for the generated `ui/` Vite + React app."""
    views = getattr(system, "views", [])
    if not views:
        return {}

    refinements = {r.name: r for r in getattr(system, "refinements", [])}
    adts_by_name = {a.name: a for a in getattr(system, "adts", [])}
    contracts_by_name = {c.name: c for c in system.contracts}

    view_specs: List[Dict[str, Any]] = []
    for v in views:
        c = contracts_by_name.get(v.binds)
        params = [_param_ui_spec(p, adts_by_name, refinements) for p in c.params] if c else []
        view_specs.append(
            {
                "name": v.name,
                "contract": v.binds,
                "method": _camel_case(v.binds),
                "fields": params,
                "outcomes": {
                    o.name: str(o.props.get("label", o.name))
                    for o in getattr(v, "outcomes", [])
                },
                "errors": {
                    e.code: str(e.props.get("message", e.code))
                    for e in getattr(v, "errors", [])
                },
            }
        )

    query_specs: List[Dict[str, Any]] = []
    for q in getattr(system, "queries", []):
        query_specs.append(
            {
                "name": q.name,
                "method": _camel_case(q.name),
                "fields": [_param_ui_spec(p, adts_by_name, refinements) for p in q.params],
            }
        )

    seam_specs: List[Dict[str, Any]] = []
    for s in getattr(system, "seams", []):
        if getattr(s, "binds", None):
            seam_specs.append(
                {
                    "name": s.name,
                    "slug": _camel_case(s.name),
                    "stitch": s.binds,
                    "sendMethod": f"send{s.name}",
                }
            )

    wf_specs: List[Dict[str, Any]] = []
    for wf in getattr(system, "workflows", []):
        wf_specs.append(
            {
                "name": wf.name,
                "runMethod": f"run{wf.name}",
                "fields": [_param_ui_spec(p, adts_by_name, refinements) for p in wf.params],
            }
        )

    pkg_json = (
        json.dumps(
            {
                "name": f"skylang-{re.sub(r'[^a-z0-9-]', '-', system.name.lower())}-ui",
                "private": True,
                "version": "0.8.0",
                "type": "module",
                "scripts": {"dev": "vite", "build": "vite build"},
                "dependencies": {"react": "^19.0.0", "react-dom": "^19.0.0"},
                "devDependencies": {"@vitejs/plugin-react": "^4.3.4", "vite": "^6.0.0"},
            },
            indent=2,
        )
        + "\n"
    )

    index_html = (
        f'<!doctype html><html><head><meta charset="utf-8" />'
        f'<meta name="viewport" content="width=device-width, initial-scale=1.0" />'
        f"<title>{system.name}</title></head><body>"
        f'<div id="root"></div><script type="module" src="/src/main.tsx"></script></body></html>\n'
    )

    vite_cfg = (
        'import { defineConfig } from "vite";\n'
        'import react from "@vitejs/plugin-react";\n'
        "export default defineConfig({ plugins: [react()] });\n"
    )

    main_tsx = (
        'import React from "react";\n'
        'import { createRoot } from "react-dom/client";\n'
        'import "./styles.css";\n'
        'import App from "./App";\n'
        'createRoot(document.getElementById("root")!).render(<App />);\n'
    )

    styles_css = """\
:root {
  --bg: #0f172a;
  --panel: #1e293b;
  --border: #334155;
  --text: #f8fafc;
  --muted: #94a3b8;
  --accent: #38bdf8;
  --ok: #22c55e;
  --warn: #f59e0b;
  --err: #ef4444;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
  background: var(--bg);
  color: var(--text);
}
.shell { max-width: 1180px; margin: 0 auto; padding: 24px; }
.topbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; border-bottom: 1px solid var(--border); padding-bottom: 12px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px; }
.card { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }
.card h2 { margin: 0 0 12px; font-size: 16px; }
.field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; font-size: 13px; color: var(--muted); }
.field input, .field select, .field textarea {
  background: #0b1220; color: var(--text); border: 1px solid var(--border);
  border-radius: 6px; padding: 6px 8px; font-size: 13px;
}
.row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.btn {
  background: var(--accent); color: #082f49; border: none; border-radius: 6px;
  padding: 7px 12px; font-weight: 600; cursor: pointer; font-size: 13px;
}
.btn-sec { background: #334155; color: var(--text); }
.badge { display: inline-block; padding: 3px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }
.badge-ok { background: rgba(34, 197, 94, 0.18); color: var(--ok); }
.badge-err { background: rgba(239, 68, 68, 0.18); color: var(--err); }
.badge-warn { background: rgba(245, 158, 11, 0.18); color: var(--warn); }
.table { width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 10px; }
.table th, .table td { border: 1px solid var(--border); padding: 6px; text-align: left; }
.mono { font-family: ui-monospace, monospace; background: #0b1220; border: 1px solid var(--border); border-radius: 6px; padding: 10px; overflow-x: auto; font-size: 12px; }
"""

    app_tsx = f'''import React, {{ useEffect, useState }} from "react";
import {{ createClient }} from "../../client";

const client = createClient({{ baseUrl: "" }});
const VIEWS = {json.dumps(view_specs, indent=2)} as const;
const QUERIES = {json.dumps(query_specs, indent=2)} as const;
const SEAMS = {json.dumps(seam_specs, indent=2)} as const;
const WORKFLOWS = {json.dumps(wf_specs, indent=2)} as const;

type FieldSpec = {{
  name: string;
  kind: string;
  options?: readonly string[];
  variants?: readonly {{ name: string; fields: readonly {{ name: string; kind: string }}[] }}[];
}};

function coerceFieldValue(f: FieldSpec, raw: any): any {{
  if (f.kind === "number") return Number(raw ?? 0);
  if (f.kind === "bool") return Boolean(raw);
  if (f.kind === "enum") return raw || (f.options && f.options[0]) || "";
  if (f.kind === "adt") {{
    const variants = f.variants || [];
    const selTag = raw?.tag || (variants[0] ? variants[0].name : "");
    const vdef = variants.find((v) => v.name === selTag) || variants[0];
    const obj: Record<string, any> = {{ tag: selTag }};
    if (vdef) {{
      for (const sf of vdef.fields) {{
        obj[sf.name] = sf.kind === "number" ? Number(raw?.[sf.name] ?? 0) : (sf.kind === "bool" ? Boolean(raw?.[sf.name]) : String(raw?.[sf.name] ?? ""));
      }}
    }}
    return obj;
  }}
  return String(raw ?? "");
}}

function newUuid(): string {{
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return "11111111-1111-4111-8111-111111111111";
}}

export default function App() {{
  const [formState, setFormState] = useState<Record<string, Record<string, any>>>({{}});
  const [viewResults, setViewResults] = useState<Record<string, {{ ok: boolean; data?: any; error?: string }}>>({{}});
  const [queryRows, setQueryRows] = useState<Record<string, any[]>>({{}});
  const [seamEvents, setSeamEvents] = useState<Record<string, any[]>>({{}});
  const [seamPayloads, setSeamPayloads] = useState<Record<string, string>>({{}});
  const [wfRuns, setWfRuns] = useState<Record<string, any>>({{}});

  useEffect(() => {{
    const sources: EventSource[] = [];
    for (const s of SEAMS) {{
      if (typeof EventSource === "undefined") continue;
      const es = new EventSource(`/api/seams/${{s.slug}}/events`);
      es.addEventListener("stitch", (ev: MessageEvent) => {{
        try {{
          const parsed = JSON.parse(ev.data);
          setSeamEvents((prev) => ({{ ...prev, [s.name]: [parsed, ...(prev[s.name] || [])].slice(0, 20) }}));
        }} catch {{}}
      }});
      sources.push(es);
    }}
    return () => sources.forEach((es) => es.close());
  }}, []);

  function setVal(scope: string, key: string, val: any) {{
    setFormState((s) => ({{ ...s, [scope]: {{ ...(s[scope] || {{}}), [key]: val }} }}));
  }}

  function buildPayload(scope: string, fields: readonly FieldSpec[]): Record<string, any> {{
    const raw = formState[scope] || {{}};
    const out: Record<string, any> = {{}};
    for (const f of fields) out[f.name] = coerceFieldValue(f, raw[f.name]);
    return out;
  }}

  async function submitView(v: (typeof VIEWS)[number]) {{
    try {{
      const payload = buildPayload(`view:${{v.name}}`, v.fields as readonly FieldSpec[]);
      const res = await (client as any)[v.method](payload);
      setViewResults((prev) => ({{ ...prev, [v.name]: {{ ok: true, data: res }} }}));
    }} catch (err: any) {{
      setViewResults((prev) => ({{ ...prev, [v.name]: {{ ok: false, error: err?.code || err?.message || "ERROR" }} }}));
    }}
  }}

  async function runQuery(q: (typeof QUERIES)[number]) {{
    const payload = buildPayload(`query:${{q.name}}`, q.fields as readonly FieldSpec[]);
    const res = await (client as any)[q.method](payload);
    setQueryRows((prev) => ({{ ...prev, [q.name]: Array.isArray(res) ? res : (res?.rows || [res]) }}));
  }}

  async function triggerWorkflow(wf: (typeof WORKFLOWS)[number]) {{
    const payload = buildPayload(`wf:${{wf.name}}`, wf.fields as readonly FieldSpec[]);
    const res = await (client as any)[wf.runMethod](payload);
    if (res?.runId && typeof (client as any).getWorkflowRun === "function") {{
      const detail = await (client as any).getWorkflowRun(res.runId);
      setWfRuns((prev) => ({{ ...prev, [wf.name]: detail }}));
    }} else {{
      setWfRuns((prev) => ({{ ...prev, [wf.name]: {{ run: res, steps: [] }} }}));
    }}
  }}

  async function resumeAllWorkflows(wfName: string) {{
    const summary = await (client as any).resumeWorkflows();
    setWfRuns((prev) => ({{ ...prev, [wfName]: {{ ...(prev[wfName] || {{}}), resumeSummary: summary }} }}));
  }}

  async function sendSeam(s: (typeof SEAMS)[number]) {{
    const raw = seamPayloads[s.name] || '{{ "type": "Ping" }}';
    await (client as any)[s.sendMethod](JSON.parse(raw));
  }}

  function renderField(scope: string, f: FieldSpec) {{
    const cur = formState[scope]?.[f.name];
    if (f.kind === "bool") {{
      return (
        <label key={{f.name}} className="field">
          <span>{{f.name}}</span>
          <input type="checkbox" checked={{Boolean(cur)}} onChange={{(e) => setVal(scope, f.name, e.target.checked)}} />
        </label>
      );
    }}
    if (f.kind === "enum") {{
      return (
        <label key={{f.name}} className="field">
          <span>{{f.name}}</span>
          <select value={{cur || (f.options?.[0] ?? "")}} onChange={{(e) => setVal(scope, f.name, e.target.value)}}>
            {{(f.options || []).map((opt) => <option key={{opt}} value={{opt}}>{{opt}}</option>)}}
          </select>
        </label>
      );
    }}
    if (f.kind === "adt") {{
      const variants = f.variants || [];
      const curTag = cur?.tag || variants[0]?.name || "";
      const activeVar = variants.find((v) => v.name === curTag) || variants[0];
      return (
        <div key={{f.name}} className="field">
          <span>{{f.name}} (ADT)</span>
          <select value={{curTag}} onChange={{(e) => setVal(scope, f.name, {{ ...(cur || {{}}), tag: e.target.value }})}}>
            {{variants.map((v) => <option key={{v.name}} value={{v.name}}>{{v.name}}</option>)}}
          </select>
          {{activeVar?.fields.map((sf) => (
            <input
              key={{sf.name}}
              placeholder={{`${{activeVar.name}}.${{sf.name}}`}}
              type={{sf.kind === "number" ? "number" : "text"}}
              value={{cur?.[sf.name] ?? ""}}
              onChange={{(e) => setVal(scope, f.name, {{ ...(cur || {{ tag: curTag }}), [sf.name]: e.target.value }})}}
            />
          ))}}
        </div>
      );
    }}
    return (
      <label key={{f.name}} className="field">
        <span>{{f.name}}</span>
        <div className="row">
          <input
            style={{{{ flex: 1 }}}}
            type={{f.kind === "number" ? "number" : "text"}}
            value={{cur ?? ""}}
            onChange={{(e) => setVal(scope, f.name, e.target.value)}}
          />
          {{f.kind === "uuid" && (
            <button type="button" className="btn btn-sec" onClick={{() => setVal(scope, f.name, newUuid())}}>UUID</button>
          )}}
        </div>
      </label>
    );
  }}

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <h1 style={{{{ margin: 0, fontSize: 22 }}}}>{system.name}</h1>
          <span style={{{{ color: "var(--muted)", fontSize: 13 }}}}>SkyLang Reactive UI Workbench</span>
        </div>
        <span className="badge badge-ok">Verified Contract Runtime</span>
      </header>

      <section className="grid">
        {{VIEWS.map((v) => {{
          const r = viewResults[v.name];
          const outName = r?.data?.outcome ? String(r.data.outcome) : "";
          const outLabel = outName ? ((v.outcomes as Record<string, string>)[outName] || outName) : "";
          const errLabel = r?.error ? ((v.errors as Record<string, string>)[r.error] || r.error) : "";
          return (
            <div key={{v.name}} className="card">
              <h2>{{v.name}} <span style={{{{ color: "var(--muted)", fontWeight: 400 }}}}>({{v.contract}})</span></h2>
              {{(v.fields as readonly FieldSpec[]).map((f) => renderField(`view:${{v.name}}`, f))}}
              <button className="btn" onClick={{() => submitView(v)}}>Execute {{v.contract}}</button>
              {{r?.ok && (
                <div style={{{{ marginTop: 10 }}}}>
                  {{outLabel && <span className="badge badge-warn">Outcome: {{outLabel}}</span>}}
                  <pre className="mono">{{JSON.stringify(r.data, null, 2)}}</pre>
                </div>
              )}}
              {{r && !r.ok && <div style={{{{ marginTop: 10 }}}}><span className="badge badge-err">{{errLabel}}</span></div>}}
            </div>
          );
        }})}}

        {{QUERIES.map((q) => {{
          const rows = queryRows[q.name] || [];
          const cols = rows.length > 0 && typeof rows[0] === "object" && rows[0] ? Object.keys(rows[0]) : [];
          return (
            <div key={{q.name}} className="card">
              <h2>Query: {{q.name}}</h2>
              {{(q.fields as readonly FieldSpec[]).map((f) => renderField(`query:${{q.name}}`, f))}}
              <button className="btn" onClick={{() => runQuery(q)}}>Run Query</button>
              {{rows.length > 0 && (
                <table className="table">
                  <thead><tr>{{cols.map((c) => <th key={{c}}>{{c}}</th>)}}</tr></thead>
                  <tbody>
                    {{rows.map((row, idx) => (
                      <tr key={{idx}}>{{cols.map((c) => <td key={{c}}>{{String(row[c] ?? "")}}</td>)}}</tr>
                    ))}}
                  </tbody>
                </table>
              )}}
            </div>
          );
        }})}}

        {{WORKFLOWS.map((wf) => {{
          const info = wfRuns[wf.name];
          return (
            <div key={{wf.name}} className="card">
              <h2>Workflow: {{wf.name}}</h2>
              {{(wf.fields as readonly FieldSpec[]).map((f) => renderField(`wf:${{wf.name}}`, f))}}
              <div className="row">
                <button className="btn" onClick={{() => triggerWorkflow(wf)}}>Run Saga</button>
                <button className="btn btn-sec" onClick={{() => resumeAllWorkflows(wf.name)}}>Resume Pending</button>
              </div>
              {{info && <pre className="mono" style={{{{ marginTop: 10 }}}}>{{JSON.stringify(info, null, 2)}}</pre>}}
            </div>
          );
        }})}}

        {{SEAMS.map((s) => (
          <div key={{s.name}} className="card">
            <h2>Live Seam: {{s.name}} ({{s.stitch}})</h2>
            <label className="field">
              <span>Stitch JSON Payload</span>
              <textarea rows={{3}} value={{seamPayloads[s.name] ?? '{{ "type": "Ping" }}'}} onChange={{(e) => setSeamPayloads((p) => ({{ ...p, [s.name]: e.target.value }}))}} />
            </label>
            <button className="btn" onClick={{() => sendSeam(s)}}>Emit Stitch Event</button>
            <pre className="mono" style={{{{ marginTop: 10 }}}}>{{JSON.stringify(seamEvents[s.name] || [], null, 2)}}</pre>
          </div>
        ))}}
      </section>
    </main>
  );
}}
'''

    return {
        "ui/package.json": pkg_json,
        "ui/index.html": index_html,
        "ui/vite.config.ts": vite_cfg,
        "ui/src/main.tsx": main_tsx,
        "ui/src/styles.css": styles_css,
        "ui/src/App.tsx": app_tsx,
    }


def verify_ui_surface_bindings(system: Any, ui_dir: Any) -> List[Dict[str, Any]]:
    """Verify custom or emitted React/TS UI files handle all declared view outcomes and errors (`LXU001`)."""
    from pathlib import Path

    root = Path(ui_dir)
    if not root.is_dir():
        return [{"stage": "ui_surface", "code": "LXU001", "message": f"UI directory not found: {root}"}]
    chunks: List[str] = []
    for ext in ("*.tsx", "*.ts", "*.jsx", "*.js"):
        for fp in sorted(root.rglob(ext)):
            if "node_modules" in fp.parts:
                continue
            chunks.append(fp.read_text(encoding="utf-8", errors="replace"))
    corpus = "\n".join(chunks)

    contracts_by_name = {c.name: c for c in getattr(system, "contracts", [])}
    diagnostics: List[Dict[str, Any]] = []
    for view in getattr(system, "views", []):
        missing_outcomes: List[str] = []
        missing_errors: List[str] = []
        declared_outcomes = [o.name for o in getattr(view, "outcomes", [])]
        target_c = contracts_by_name.get(getattr(view, "binds", ""))
        if target_c is not None:
            for co in getattr(target_c, "outcomes", []):
                if co not in declared_outcomes:
                    declared_outcomes.append(co)
        for oc in declared_outcomes:
            if not re.search(rf"\b{re.escape(oc)}\b", corpus):
                missing_outcomes.append(oc)
        for err in getattr(view, "errors", []):
            if not re.search(rf"\b{re.escape(err.code)}\b", corpus):
                missing_errors.append(err.code)
        if missing_outcomes or missing_errors:
            diagnostics.append(
                {
                    "stage": "ui_surface",
                    "code": "LXU001",
                    "view": view.name,
                    "missing_outcomes": missing_outcomes,
                    "missing_errors": missing_errors,
                    "message": f"view {view.name} missing UI handlers for outcomes={missing_outcomes} errors={missing_errors}",
                }
            )
    return diagnostics
