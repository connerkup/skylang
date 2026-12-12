"""Local disk-synced SkyLang Studio backend (strictly outside the TCB).

Uses only Python standard library modules (ThreadingHTTPServer + SSE + 250ms mtime watcher).
Contains zero LLM API keys and zero embedded chat clients.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from skylang import __version__
from skylang.loom.ast.nodes import Program
from skylang.loom.ir.transition import expression_to_source, lower_program
from skylang.loom.parser import parse_source
from skylang.project import (
    compile_project,
    diff_against_lock,
    load_project,
    resolve_entry_path,
    write_lockfile,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
STUDIO_DIST_DIR = REPO_ROOT / "studio" / "dist"
TSCHECK_DIR = REPO_ROOT / "tooling" / "tscheck"


def _resolve_jailed(project_dir: Path, rel_path: str) -> Path:
    if not rel_path or rel_path.startswith("/") or rel_path.startswith("\\"):
        raise PermissionError("Absolute or empty paths are not allowed")
    if re.match(r"^[A-Za-z]:", rel_path):
        raise PermissionError("Drive-qualified paths are not allowed")
    root = project_dir.resolve()
    target = (root / rel_path).resolve()
    target.relative_to(root)
    return target


def _snapshot_workspace(project_dir: Path) -> Dict[str, str]:
    snap: Dict[str, str] = {}
    root = project_dir.resolve()
    patterns = ["*.lx", "*.z", "transitions/*.lx", "skylang.lock.json", "migrations/*.sql"]
    for pat in patterns:
        for path in sorted(root.glob(pat)):
            if path.is_file():
                snap[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return snap


def _file_mtimes(project_dir: Path) -> Dict[str, float]:
    out: Dict[str, float] = {}
    root = project_dir.resolve()
    for pat in ("*.lx", "*.z", "transitions/*.lx", "skylang.lock.json"):
        for path in sorted(root.glob(pat)):
            if path.is_file():
                out[path.relative_to(root).as_posix()] = path.stat().st_mtime
    return out


def _build_metadata(program: Optional[Program], emissions: Dict[str, Any], project_dir: Path) -> Dict[str, Any]:
    if program is None or not program.systems:
        return {
            "entities": [],
            "records": [],
            "principals": [],
            "policies": [],
            "relations": [],
            "contracts": [],
            "queries": [],
            "forge_joints": [],
        }
    sys0 = program.first_system()
    tp = lower_program(program)
    trans_by_name = {t.contract: t for t in tp.transitions}

    entities = [
        {
            "name": e.name,
            "fields": [{"name": f.name, "type": f.type_name, "args": list(f.type_args)} for f in e.fields],
            "uniques": [list(u.fields) for u in getattr(e, "uniques", [])],
            "indexes": [list(i.fields) for i in getattr(e, "indexes", [])],
            "transitions": [
                {
                    "field": t.field_name,
                    "rules": [{"from": r.from_state, "to": list(r.to_states)} for r in t.rules],
                }
                for t in getattr(e, "transitions", [])
            ],
            "invariants": [
                {"name": inv.name, "expr": expression_to_source(inv.expression)}
                for inv in e.invariants
            ],
        }
        for e in sys0.entities
    ]
    records = [
        {
            "name": r.name,
            "fields": [{"name": f.name, "type": f.type_name} for f in r.fields],
        }
        for r in getattr(sys0, "records", [])
    ]
    principals = [
        {
            "name": p.name,
            "fields": [{"name": f.name, "type": f.type_name, "args": list(f.type_args)} for f in p.fields],
        }
        for p in getattr(sys0, "principals", [])
    ]
    policies = [
        {
            "name": pol.name,
            "entity": pol.entity,
            "field": pol.field_name,
            "expr": expression_to_source(pol.expression),
        }
        for pol in getattr(sys0, "policies", [])
    ]
    relations = [
        {
            "name": rel.name,
            "entity": rel.entity,
            "bindings": [{"fk": b.fk_field, "target": b.target_entity} for b in rel.bindings],
            "expr": expression_to_source(rel.expression),
        }
        for rel in getattr(sys0, "relations", [])
    ]
    contracts = []
    for c in sys0.contracts:
        tr = trans_by_name.get(c.name)
        contracts.append(
            {
                "name": c.name,
                "guarantees": list(c.guarantees),
                "idempotency": c.idempotency,
                "outcomes": list(getattr(c, "outcomes", [])),
                "dof_spec": getattr(c, "dof_spec", None),
                "params": [{"name": p.name, "type": p.type_name, "args": list(p.type_args)} for p in c.params],
                "lock_order": list(tr.lock_order) if tr else [],
            }
        )
    queries = [
        {
            "name": q.name,
            "return_type": q.return_type,
            "params": [{"name": p.name, "type": p.type_name, "args": list(p.type_args)} for p in q.params],
        }
        for q in getattr(sys0, "queries", [])
    ]

    forge_clay = emissions.get("forge_clay") or {}
    forge_wasm = emissions.get("forge_wasm") or {}
    forge_joints = []
    for fj in getattr(sys0, "forge_joints", []):
        jp = Path(fj.path)
        if not jp.is_absolute():
            jp = (project_dir / jp).resolve()
        z_src = jp.read_text(encoding="utf-8") if jp.is_file() else ""
        clay_src = forge_clay.get(fj.name, "") if isinstance(forge_clay, dict) else ""
        wasm_raw = forge_wasm.get(fj.name, b"") if isinstance(forge_wasm, dict) else b""
        if isinstance(wasm_raw, str):
            wasm_bytes = base64.b64decode(wasm_raw) if wasm_raw else b""
        else:
            wasm_bytes = bytes(wasm_raw)
        forge_joints.append(
            {
                "name": fj.name,
                "path": fj.path,
                "z_source": z_src,
                "clay_source": clay_src,
                "wasm_bytes": len(wasm_bytes),
                "wasm_b64": base64.b64encode(wasm_bytes).decode("ascii") if wasm_bytes else "",
                "wasm_hex_preview": wasm_bytes[:32].hex(" "),
                "functions": [
                    {
                        "name": fn.name,
                        "params": [{"name": p.name, "type": p.type_name} for p in fn.params],
                        "return_type": fn.return_type,
                        "is_unbounded": bool(getattr(fn, "is_unbounded", False)),
                        "requires": [expression_to_source(r) for r in fn.requires],
                        "ensures": [expression_to_source(e) for e in fn.ensures],
                    }
                    for fn in fj.functions
                ],
            }
        )

    abstract_contracts = [
        {
            "name": ac.name,
            "params": [{"name": p.name, "type": p.type_name, "args": list(p.type_args)} for p in ac.params],
            "requires": [expression_to_source(r) for r in ac.requires],
            "ensures": [expression_to_source(e) for e in ac.ensures],
            "dof_spec": ac.dof_spec,
        }
        for ac in getattr(sys0, "abstract_contracts", [])
    ]
    refinements = [
        {
            "name": rf.name,
            "base_type": rf.base_type,
            "predicate": expression_to_source(rf.predicate) if rf.predicate is not None else "",
        }
        for rf in getattr(sys0, "refinements", [])
    ]

    fabrics = [
        {
            "name": fd.name,
            "lang": fd.lang,
            "path": fd.path,
            "timeout_ms": fd.timeout_ms,
            "persistent": bool(getattr(getattr(fd, "resolved_meta", None), "extra", {}).get("persistent", False)),
            "functions": [
                {
                    "name": fn.name,
                    "params": [{"name": p.name, "type": p.type_name} for p in fn.params],
                    "return_type": fn.return_type,
                }
                for fn in fd.functions
            ],
        }
        for fd in getattr(sys0, "fabric_decls", [])
    ]
    workflows = [
        {
            "name": wf.name,
            "steps": len(getattr(wf, "steps", [])),
            "compensations": sum(1 for st in getattr(wf, "steps", []) if getattr(st, "compensate", None)),
        }
        for wf in getattr(sys0, "workflows", [])
    ]
    views = [
        {"name": v.name, "entity": getattr(v, "entity", "")}
        for v in getattr(sys0, "views", [])
    ]

    return {
        "dof_spec": getattr(sys0, "dof_spec", None),
        "refines": getattr(sys0, "refines", None),
        "entities": entities,
        "records": records,
        "principals": principals,
        "policies": policies,
        "relations": relations,
        "refinements": refinements,
        "contracts": contracts,
        "abstract_contracts": abstract_contracts,
        "queries": queries,
        "forge_joints": forge_joints,
        "fabrics": fabrics,
        "workflows": workflows,
        "views": views,
    }


def _json_safe_emissions(emissions: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in emissions.items():
        if isinstance(v, bytes):
            out[k] = base64.b64encode(v).decode("ascii")
        elif isinstance(v, dict):
            nested: Dict[str, Any] = {}
            for nk, nv in v.items():
                if isinstance(nv, bytes):
                    nested[nk] = base64.b64encode(nv).decode("ascii")
                else:
                    nested[nk] = nv
            out[k] = nested
        else:
            out[k] = v
    return out


class StudioState:
    """Thread-safe controller owning project compilation, file watching, SSE, and runtime execution."""

    def __init__(self, project_dir: Path, db_url: Optional[str] = None) -> None:
        self.project_dir = project_dir.resolve()
        self.db_url = db_url
        self.db_mode = "postgres" if db_url else "memory"
        self.lock = threading.Lock()
        self.baseline_files = _snapshot_workspace(self.project_dir)
        self._runtime_tmp = Path(tempfile.mkdtemp(prefix="skylang_studio_"))
        self.state_file = self._runtime_tmp / "memory_state.json"
        self._sse_clients: List[queue.Queue[str]] = []
        self._last_mtimes = _file_mtimes(self.project_dir)
        self._stop_event = threading.Event()
        self._last_project_payload: Optional[Dict[str, Any]] = None
        self._watcher_thread: Optional[threading.Thread] = None

    def start_watcher(self) -> None:
        if self._watcher_thread is not None:
            return
        self._watcher_thread = threading.Thread(target=self._watch_loop, daemon=True)
        self._watcher_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._watcher_thread is not None:
            self._watcher_thread.join(timeout=2.0)
        shutil.rmtree(self._runtime_tmp, ignore_errors=True)

    def _watch_loop(self) -> None:
        while not self._stop_event.wait(0.25):
            try:
                cur = _file_mtimes(self.project_dir)
                if cur != self._last_mtimes:
                    self._last_mtimes = cur
                    payload = self.build_project_payload()
                    self.broadcast("state_update", payload)
            except Exception:
                continue

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=32)
        with self.lock:
            self._sse_clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self.lock:
            if q in self._sse_clients:
                self._sse_clients.remove(q)

    def broadcast(self, event: str, data: Dict[str, Any]) -> None:
        msg = f"event: {event}\ndata: {json.dumps(data)}\n\n"
        with self.lock:
            dead: List[queue.Queue[str]] = []
            for q in self._sse_clients:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self._sse_clients.remove(q)

    def _load_scenarios(self) -> List[Dict[str, Any]]:
        scen_dir = self.project_dir / "scenarios"
        if not scen_dir.is_dir():
            return []
        out = []
        for p in sorted(scen_dir.glob("*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                continue
        return out

    def build_project_payload(self) -> Dict[str, Any]:
        with self.lock:
            res, loaded = compile_project(self.project_dir, run_surfaces=False, use_cache=True)
            diff = diff_against_lock(self.project_dir)
            files = _snapshot_workspace(self.project_dir)
            program = loaded.program if loaded is not None else None
            if program is None:
                # Try parsing entry or baseline so metadata remains helpful on partial halt
                try:
                    program = load_project(self.project_dir).program
                except Exception:
                    program = None
            metadata = _build_metadata(program, res.emissions, self.project_dir)
            worlds_summary: Dict[str, Any] = {}
            if program is not None and not res.halted:
                try:
                    from skylang.loom.worlds.enumerate import enumerate_system_worlds

                    worlds_summary = enumerate_system_worlds(program, max_worlds=4).as_dict()
                except Exception:
                    worlds_summary = {}
            sys_name = program.first_system().name if program and program.systems else self.project_dir.name
            self._last_mtimes = _file_mtimes(self.project_dir)
            payload = {
                "project_dir": str(self.project_dir),
                "system": sys_name,
                "db_mode": self.db_mode,
                "files": files,
                "scenarios": self._load_scenarios(),
                "compile": {
                    "halted": res.halted,
                    "diagnostics": res.diagnostics,
                    "verify": res.verify.as_dict(),
                    "notes": getattr(res, "notes", ""),
                },
                "worlds_summary": worlds_summary,
                "lock_diff": diff.as_dict(),
                "metadata": metadata,
                "emissions": _json_safe_emissions(res.emissions),
            }
            self._last_project_payload = payload
            return payload

    def restore_baseline(self) -> None:
        current = _snapshot_workspace(self.project_dir)
        for rel in current:
            if rel not in self.baseline_files:
                tgt = _resolve_jailed(self.project_dir, rel)
                if tgt.is_file():
                    tgt.unlink()
        for rel, content in self.baseline_files.items():
            tgt = _resolve_jailed(self.project_dir, rel)
            tgt.parent.mkdir(parents=True, exist_ok=True)
            tgt.write_text(content, encoding="utf-8")

    def apply_scenario(self, scenario_id: str) -> Dict[str, Any]:
        scenarios = {s["id"]: s for s in self._load_scenarios()}
        if scenario_id not in scenarios:
            raise KeyError(f"Unknown scenario {scenario_id!r}")
        scen = scenarios[scenario_id]
        self.restore_baseline()
        for rel_del in scen.get("delete_files", []):
            tgt = _resolve_jailed(self.project_dir, rel_del)
            if tgt.is_file():
                tgt.unlink()
        for rel_path, content in scen.get("files", {}).items():
            tgt = _resolve_jailed(self.project_dir, rel_path)
            tgt.parent.mkdir(parents=True, exist_ok=True)
            tgt.write_text(content, encoding="utf-8")
        payload = self.build_project_payload()
        self.broadcast("state_update", payload)
        return payload

    def eval_wasm(self, joint: str, fn: str, args: List[int]) -> Dict[str, Any]:
        with self.lock:
            res, _loaded = compile_project(self.project_dir, run_surfaces=False, use_cache=True)
        forge_wasm = res.emissions.get("forge_wasm") or {}
        wasm_raw = forge_wasm.get(joint) if isinstance(forge_wasm, dict) else None
        if not wasm_raw:
            return {"ok": False, "error": f"No compiled .wasm available for joint {joint!r} (compile may be halted)"}
        wasm_bytes = base64.b64decode(wasm_raw) if isinstance(wasm_raw, str) else bytes(wasm_raw)
        b64 = base64.b64encode(wasm_bytes).decode("ascii")
        big_args = ", ".join(f"{int(a)}n" for a in args)
        node_bin = shutil.which("node") or "node"
        js = (
            f'const buf = Buffer.from("{b64}", "base64");'
            "const ex = new WebAssembly.Instance(new WebAssembly.Module(buf)).exports;"
            f'if (typeof ex["{fn}"] !== "function") throw new Error("Unknown wasm export: {fn}");'
            f'const out = ex["{fn}"]({big_args});'
            'console.log(JSON.stringify({ raw: String(out), value: Number(out) }));'
        )
        t0 = time.perf_counter()
        proc = subprocess.run([node_bin, "-e", js], capture_output=True, text=True, timeout=15)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stdout + proc.stderr).strip(), "elapsed_ms": elapsed_ms}
        parsed = json.loads(proc.stdout.strip())
        return {
            "ok": True,
            "result": parsed["value"],
            "raw": parsed["raw"],
            "wasm_bytes": len(wasm_bytes),
            "elapsed_ms": elapsed_ms,
        }

    def run_runtime(
        self,
        action: str,
        *,
        operation: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
        sql: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self.lock:
            res, _ = compile_project(self.project_dir, run_surfaces=False, use_cache=True)
        if res.halted:
            return {
                "ok": False,
                "status": 409,
                "code": "COMPILE_HALTED",
                "error": "Project compilation is halted; fix Z3/Forge diagnostics before running runtime.",
                "tables": {},
                "outbox": [],
                "mode": self.db_mode,
            }
        gen_dir = self._runtime_tmp / "gen"
        gen_dir.mkdir(parents=True, exist_ok=True)
        (gen_dir / "typescript.ts").write_text(res.emissions["typescript"], encoding="utf-8")
        (gen_dir / "schema.sql").write_text(res.emissions["sql"], encoding="utf-8")
        if self.db_mode == "postgres":
            shutil.copy(TSCHECK_DIR / "integration_infrastructure.ts", gen_dir / "infrastructure.ts")
        else:
            mem_ts = (TSCHECK_DIR / "memory_runtime.ts").resolve().as_posix()
            (gen_dir / "infrastructure.ts").write_text(
                f'export * from "{mem_ts}";\n'
                f'import * as mem from "{mem_ts}";\n'
                "export const db = mem.db;\n"
                "export const eventQueue = mem.eventQueue;\n",
                encoding="utf-8",
            )
        cmd_path = self._runtime_tmp / "cmd.json"
        cmd_path.write_text(
            json.dumps(
                {
                    "mode": self.db_mode,
                    "dbUrl": self.db_url,
                    "stateFile": str(self.state_file),
                    "genDir": str(gen_dir),
                    "action": action,
                    "operation": operation,
                    "payload": payload or {},
                    "sql": sql,
                }
            ),
            encoding="utf-8",
        )
        npx_bin = shutil.which("npx") or "npx"
        proc = subprocess.run(
            [npx_bin, "ts-node", "--transpile-only", "studio_runner.ts", str(cmd_path)],
            cwd=TSCHECK_DIR,
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "NODE_PATH": str(TSCHECK_DIR / "node_modules")},
        )
        if proc.returncode != 0:
            return {
                "ok": False,
                "status": 500,
                "code": "RUNNER_ERROR",
                "error": (proc.stdout + proc.stderr).strip(),
                "tables": {},
                "outbox": [],
                "mode": self.db_mode,
            }
        line = next(
            (ln for ln in proc.stdout.splitlines() if ln.startswith("STUDIO_RESULT ")),
            None,
        )
        if line is None:
            return {
                "ok": False,
                "status": 500,
                "code": "RUNNER_OUTPUT_ERROR",
                "error": proc.stdout + proc.stderr,
                "tables": {},
                "outbox": [],
                "mode": self.db_mode,
            }
        return json.loads(line[len("STUDIO_RESULT ") :])


def _make_handler(state: StudioState):
    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, data: Any) -> None:
            raw = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def _serve_static(self, req_path: str) -> None:
            rel = req_path.lstrip("/") or "index.html"
            if not STUDIO_DIST_DIR.is_dir():
                html = (
                    "<html><body style='background:#0B0F14;color:#E6EDF3;font-family:sans-serif;padding:24px'>"
                    "<h2>SkyLang Studio UI bundle not built</h2>"
                    "<p>Run <code>npm --prefix studio install && npm --prefix studio run build</code>.</p>"
                    "</body></html>"
                ).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            candidate = (STUDIO_DIST_DIR / rel).resolve()
            try:
                candidate.relative_to(STUDIO_DIST_DIR.resolve())
            except ValueError:
                self._send_json(403, {"error": "Forbidden"})
                return
            if not candidate.is_file():
                candidate = STUDIO_DIST_DIR / "index.html"
            mime, _ = mimetypes.guess_type(str(candidate))
            body = candidate.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "version": __version__,
                        "project_dir": str(state.project_dir),
                        "db_mode": state.db_mode,
                        "studio_dist_ready": (STUDIO_DIST_DIR / "index.html").is_file(),
                    },
                )
                return
            if path == "/api/project":
                self._send_json(200, state.build_project_payload())
                return
            if path == "/api/runtime/state":
                self._send_json(200, state.run_runtime("status"))
                return
            if path == "/api/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = state.subscribe()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while not state._stop_event.is_set():
                        try:
                            msg = q.get(timeout=5.0)
                            self.wfile.write(msg.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    state.unsubscribe(q)
                return

            self._serve_static(path)

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/file":
                self._send_json(404, {"error": "Not found"})
                return
            try:
                body = self._read_json()
                tgt = _resolve_jailed(state.project_dir, str(body.get("path", "")))
                tgt.parent.mkdir(parents=True, exist_ok=True)
                tgt.write_text(str(body.get("content", "")), encoding="utf-8")
                payload = state.build_project_payload()
                state.broadcast("state_update", payload)
                self._send_json(200, payload)
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/file":
                self._send_json(404, {"error": "Not found"})
                return
            try:
                body = self._read_json()
                tgt = _resolve_jailed(state.project_dir, str(body.get("path", "")))
                if tgt.is_file():
                    tgt.unlink()
                payload = state.build_project_payload()
                state.broadcast("state_update", payload)
                self._send_json(200, payload)
            except PermissionError as exc:
                self._send_json(403, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json()

            if path == "/api/scenario":
                try:
                    payload = state.apply_scenario(str(body.get("id", "")))
                    self._send_json(200, payload)
                except KeyError as exc:
                    self._send_json(404, {"error": str(exc)})
                return
            if path == "/api/reset":
                state.restore_baseline()
                state.run_runtime("reset")
                payload = state.build_project_payload()
                state.broadcast("state_update", payload)
                self._send_json(200, payload)
                return
            if path == "/api/collapse":
                try:
                    from skylang.loom.worlds.collapse import build_collapse_plan, collapse_program

                    prog = load_project(state.project_dir).program
                    mode = str(body.get("mode", "plan"))
                    if mode == "plan":
                        out = build_collapse_plan(prog).as_dict()
                        self._send_json(200, {"ok": not out["has_empty"], **out})
                    else:
                        res = collapse_program(
                            prog,
                            mode=mode,
                            choices=body.get("choices"),
                            impl_name=body.get("impl_name"),
                        )
                        self._send_json(200 if res.ok else 400, res.as_dict())
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return
            if path == "/api/wasm-eval":
                res = state.eval_wasm(
                    str(body.get("joint", "")),
                    str(body.get("fn", "")),
                    list(body.get("args", [])),
                )
                self._send_json(200 if res.get("ok") else 400, res)
                return
            if path == "/api/lock":
                try:
                    lp = write_lockfile(state.project_dir)
                    payload = state.build_project_payload()
                    state.broadcast("state_update", payload)
                    self._send_json(200, {"ok": True, "lockfile": str(lp), "project": payload})
                except Exception as exc:
                    self._send_json(409, {"ok": False, "error": str(exc)})
                return
            if path == "/api/migrate":
                rep = diff_against_lock(state.project_dir)
                if rep.compile_halted or not rep.migration_safe:
                    self._send_json(
                        409,
                        {
                            "ok": False,
                            "code": "LXM001",
                            "migration_diagnostics": rep.migration_diagnostics,
                            "diff": rep.as_dict(),
                        },
                    )
                    return
                if not rep.migration_sql:
                    self._send_json(200, {"ok": True, "migration_name": "", "migration_sql": "", "project": state.build_project_payload()})
                    return
                apply_it = bool(body.get("apply", True))
                if apply_it:
                    mig_dir = state.project_dir / "migrations"
                    mig_dir.mkdir(parents=True, exist_ok=True)
                    mig_path = mig_dir / rep.migration_name
                    mig_path.write_text(rep.migration_sql, encoding="utf-8")
                    if state.db_mode == "postgres":
                        state.run_runtime("apply_migration", sql=rep.migration_sql)
                    write_lockfile(state.project_dir, applied_migration=rep.migration_name)
                payload = state.build_project_payload()
                state.broadcast("state_update", payload)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "migration_name": rep.migration_name,
                        "migration_sql": rep.migration_sql,
                        "project": payload,
                    },
                )
                return
            if path == "/api/runtime/seed":
                self._send_json(200, state.run_runtime("seed"))
                return
            if path == "/api/runtime/execute":
                res = state.run_runtime(
                    "execute",
                    operation=str(body.get("operation", "")),
                    payload=body.get("payload") or {},
                )
                self._send_json(200, res)
                return

            self._send_json(404, {"error": "Not found"})

    return StudioHandler


def create_studio_server(
    project_or_file: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 4173,
    db_url: Optional[str] = None,
) -> Tuple[ThreadingHTTPServer, StudioState]:
    entry = resolve_entry_path(project_or_file)
    state = StudioState(entry.parent, db_url=db_url)
    state.start_watcher()
    server = ThreadingHTTPServer((host, port), _make_handler(state))
    return server, state


def serve_studio(
    project_or_file: Path | str,
    *,
    host: str = "127.0.0.1",
    port: int = 4173,
    db_url: Optional[str] = None,
    open_browser: bool = True,
) -> int:
    server, state = create_studio_server(project_or_file, host=host, port=port, db_url=db_url)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"SkyLang Studio running at {url} (project={state.project_dir}, db_mode={state.db_mode})", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        state.stop()
    return 0
