"""Zero-dependency stdlib Model Context Protocol (MCP) server over stdio.

Exposes deterministic, zero-LLM SkyLang guardrail tools (`skylang_check`,
`skylang_collapse`, `skylang_world_diff`, `skylang_merge`) returning
standardized `skylang.repair.v1` JSON repair payloads, plus `fabric_scaffold`
for creating fabric source files and Loom snippets.

Auto-detects both newline-delimited JSON (`ndjson`, standard MCP stdio) and
`Content-Length:` framed JSON-RPC 2.0 messages, echoing the client's framing.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, BinaryIO, Dict, List, Optional, Tuple

from skylang import __version__
from skylang.fabrics.scaffold import SCAFFOLD_LANGUAGES, scaffold_fabric
from skylang.loom.parser import parse_file
from skylang.loom.worlds import (
    compare_contract_worlds,
    compare_programs,
    merge_contract_worlds,
    merge_program_worlds,
    pairwise_document,
    profile_named,
    three_way_document,
    three_way_program_document,
)
from skylang.loom.worlds.collapse import build_collapse_plan, collapse_program
from skylang.loom.worlds.refinement import verify_refinement
from skylang.project import compile_project, diff_against_lock, load_project
from skylang.repair import (
    build_check_repair,
    build_collapse_plan_repair,
    build_collapse_result_repair,
    build_merge_repair,
)

_SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "fabric_scaffold",
        "description": "Create fabric source files and return their paths and pasteable Loom snippets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Loom fabric identifier."},
                "lang": {"type": "string", "enum": list(SCAFFOLD_LANGUAGES)},
                "effect": {"type": "boolean", "default": False},
                "fn": {"type": "string", "default": "run"},
                "dir": {"type": "string", "default": ".", "description": "Project directory."},
            },
            "required": ["name", "lang"],
        },
    },
    {
        "name": "skylang_check",
        "description": (
            "Verify a SkyLang .lx file or multi-file project (plus optional "
            "--refines spec) and return a structured skylang.repair.v1 payload "
            "with exact source spans, Z3 counterexamples, unsat_core lists, and hints."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Path to .lx file or project directory."},
                "refines": {"type": "string", "description": "Optional spec .lx file or project path to verify refinement against."},
                "no_z3": {"type": "boolean", "description": "Run E3 constructive kernel only without Z3."},
                "require_e3": {"type": "boolean", "description": "Fail closed if any obligation uses proved_by_z3_oracle."},
            },
            "required": ["target"],
        },
    },
    {
        "name": "skylang_collapse",
        "description": (
            "Inspect an open-DoF SkyLang spec (--plan) or deterministically collapse "
            "it into a verified concrete refinement with structured repair diagnostics."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Path to .lx spec file or project directory."},
                "plan_only": {"type": "boolean", "description": "When true, emit the open-DoF collapse plan without collapsing."},
                "choices": {"type": "object", "description": "Optional pin/abstract choices object."},
                "impl_name": {"type": "string", "description": "Optional realization system name."},
                "out_path": {"type": "string", "description": "Optional output path to write verified .lx source."},
                "max_worlds": {"type": "integer", "description": "Maximum witnesses per scope for plan enumeration."},
            },
            "required": ["target"],
        },
    },
    {
        "name": "skylang_world_diff",
        "description": (
            "Compare logical worlds between two .lx revisions (old_path/new_path) "
            "or against skylang.lock.json (lock_target)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "old_path": {"type": "string", "description": "Previous .lx revision path."},
                "new_path": {"type": "string", "description": "Revised .lx revision path."},
                "lock_target": {"type": "string", "description": "Project directory containing skylang.lock.json."},
                "system": {"type": "string", "description": "Optional system name."},
                "contract": {"type": "string", "description": "Optional single contract name."},
                "profile": {"type": "string", "description": "Observation profile name (default: contract_baseline)."},
            },
        },
    },
    {
        "name": "skylang_merge",
        "description": (
            "Perform three-way WorldDiff composition (base/ours/theirs) and return "
            "the worlddiff artifact plus standardized skylang.repair.v1 items."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_path": {"type": "string", "description": "Common ancestor .lx file path."},
                "ours_path": {"type": "string", "description": "Our revision .lx file path."},
                "theirs_path": {"type": "string", "description": "Their revision .lx file path."},
                "system": {"type": "string", "description": "Optional system name (default: sole system)."},
                "contract": {"type": "string", "description": "Optional contract name (default: sole contract)."},
                "profile": {"type": "string", "description": "Observation profile name (default: contract_baseline)."},
            },
            "required": ["base_path", "ours_path", "theirs_path"],
        },
    },
]


class _PathPolicyError(ValueError):
    pass


class McpServer:
    """Stateless deterministic MCP JSON-RPC 2.0 request handler."""

    def __init__(self, *, workspace_root: Optional[Path] = None, default_no_z3: bool = False):
        self.workspace_root = workspace_root.resolve() if workspace_root is not None else None
        self.default_no_z3 = bool(default_no_z3)

    def _resolve_path(self, raw: Any, *, must_exist: bool = True) -> Path:
        if not isinstance(raw, str) or not raw.strip():
            raise _PathPolicyError("path argument must be a non-empty string")
        if "\x00" in raw:
            raise _PathPolicyError("path contains NUL byte")
        candidate = Path(raw)
        if not candidate.is_absolute() and self.workspace_root is not None:
            resolved = (self.workspace_root / candidate).resolve()
        else:
            resolved = candidate.resolve()
        if self.workspace_root is not None:
            try:
                resolved.relative_to(self.workspace_root)
            except ValueError as exc:
                raise _PathPolicyError(
                    f"path {raw!r} escapes configured workspace root {self.workspace_root}"
                ) from exc
        if must_exist and not resolved.exists():
            raise _PathPolicyError(f"path not found: {resolved}")
        return resolved

    def _tool_ok(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
            "structuredContent": payload,
            "isError": False,
        }

    def _tool_error(self, message: str) -> Dict[str, Any]:
        return {
            "content": [{"type": "text", "text": message}],
            "isError": True,
        }

    def _call_check(self, args: Dict[str, Any]) -> Dict[str, Any]:
        target = self._resolve_path(args.get("target"), must_exist=True)
        no_z3 = bool(args.get("no_z3", self.default_no_z3))
        require_e3 = bool(args.get("require_e3", False))
        res, loaded = compile_project(
            target, run_surfaces=False, no_z3=no_z3, require_e3=require_e3
        )
        lock_rep = None
        if loaded is not None and not no_z3:
            lock_rep = diff_against_lock(target)
        ref_rep = None
        if args.get("refines") is not None and loaded is not None:
            ref_path = self._resolve_path(args["refines"], must_exist=True)
            try:
                spec_prog = load_project(ref_path).program
            except Exception:
                spec_prog = parse_file(ref_path)
            ref_rep = verify_refinement(spec_prog, loaded.program)

        payload = res.as_dict()
        if lock_rep is not None:
            payload["lock_diff"] = lock_rep.as_dict()
        if ref_rep is not None:
            payload["refinement"] = ref_rep.as_dict()
        payload["repair"] = build_check_repair(
            res,
            loaded=loaded,
            target=target,
            refinement=ref_rep,
            lock_diff=lock_rep,
        )
        return self._tool_ok(payload)

    def _call_fabric_scaffold(self, args: Dict[str, Any]) -> Dict[str, Any]:
        project_dir = self._resolve_path(args.get("dir", "."))
        return self._tool_ok(scaffold_fabric(
            project_dir,
            name=args.get("name"),
            lang=args.get("lang"),
            fn=args.get("fn", "run"),
            effect=args.get("effect", False),
        ))

    def _call_collapse(self, args: Dict[str, Any]) -> Dict[str, Any]:
        target = self._resolve_path(args.get("target"), must_exist=True)
        try:
            prog = load_project(target).program
        except Exception:
            prog = parse_file(target)

        if bool(args.get("plan_only", False)):
            max_worlds = int(args.get("max_worlds", 8))
            plan = build_collapse_plan(prog, max_worlds=max_worlds)
            payload = plan.as_dict()
            payload["repair"] = build_collapse_plan_repair(plan, target=target)
            return self._tool_ok(payload)

        choices = args.get("choices")
        if choices is not None and not isinstance(choices, dict):
            return self._tool_error("choices must be a JSON object")
        mode = "choices" if choices is not None else "defaults"
        impl_name = args.get("impl_name")
        res = collapse_program(prog, mode=mode, choices=choices, impl_name=impl_name)

        if args.get("out_path") is not None and res.ok:
            out_path = self._resolve_path(args["out_path"], must_exist=False)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(res.source_lx, encoding="utf-8")

        payload = res.as_dict()
        payload["repair"] = build_collapse_result_repair(res, target=target)
        return self._tool_ok(payload)

    def _call_world_diff(self, args: Dict[str, Any]) -> Dict[str, Any]:
        if args.get("lock_target") is not None:
            lock_dir = self._resolve_path(args["lock_target"], must_exist=True)
            rep = diff_against_lock(lock_dir)
            return self._tool_ok(rep.as_dict())
        if args.get("old_path") is None or args.get("new_path") is None:
            return self._tool_error("provide either old_path and new_path, or lock_target")
        old_p = self._resolve_path(args["old_path"], must_exist=True)
        new_p = self._resolve_path(args["new_path"], must_exist=True)
        old_prog = parse_file(old_p)
        new_prog = parse_file(new_p)
        profile = profile_named(str(args.get("profile") or "contract_baseline"))
        contract = args.get("contract")
        system = args.get("system")
        if contract:
            if system is None:
                if len(old_prog.systems) != 1:
                    return self._tool_error("system is required for multi-system programs")
                system = old_prog.systems[0].name
            results = {
                f"{system}/{contract}": compare_contract_worlds(
                    old_prog,
                    new_prog,
                    system=str(system),
                    contract=str(contract),
                    profile=profile,
                )
            }
        else:
            results = compare_programs(old_prog, new_prog, profile=profile)
        return self._tool_ok(pairwise_document(results).to_dict())

    def _call_merge(self, args: Dict[str, Any]) -> Dict[str, Any]:
        base_p = self._resolve_path(args.get("base_path"), must_exist=True)
        ours_p = self._resolve_path(args.get("ours_path"), must_exist=True)
        theirs_p = self._resolve_path(args.get("theirs_path"), must_exist=True)
        base_prog = parse_file(base_p)
        ours_prog = parse_file(ours_p)
        theirs_prog = parse_file(theirs_p)
        profile = profile_named(str(args.get("profile") or "contract_baseline"))
        system = args.get("system")
        if system is None:
            if len(base_prog.systems) != 1:
                return self._tool_error("system is required for multi-system programs")
            system = base_prog.systems[0].name
        contract = args.get("contract")
        if contract is None:
            base_contracts = sorted(
                {c.name for s in base_prog.systems if s.name == system for c in s.contracts}
            )
            ours_contracts = sorted(
                {c.name for s in ours_prog.systems if s.name == system for c in s.contracts}
            )
            theirs_contracts = sorted(
                {c.name for s in theirs_prog.systems if s.name == system for c in s.contracts}
            )
            if len(base_contracts) == 1 and base_contracts == ours_contracts == theirs_contracts:
                contract = base_contracts[0]
            else:
                prog_res = merge_program_worlds(
                    base_prog,
                    ours_prog,
                    theirs_prog,
                    system=str(system),
                    profile=profile,
                )
                payload = three_way_program_document(prog_res).to_dict()
                payload["repair"] = build_merge_repair(prog_res)
                return self._tool_ok(payload)
        res = merge_contract_worlds(
            base_prog,
            ours_prog,
            theirs_prog,
            system=str(system),
            contract=str(contract),
            profile=profile,
        )
        payload = three_way_document(res).to_dict()
        payload["repair"] = build_merge_repair(res)
        return self._tool_ok(payload)

    def handle_request(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        # Notifications have no "id" member and expect no response.
        if "id" not in msg:
            return None

        if method == "initialize":
            req_ver = str(params.get("protocolVersion") or "")
            ver = req_ver if req_ver in _SUPPORTED_PROTOCOL_VERSIONS else _SUPPORTED_PROTOCOL_VERSIONS[0]
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": ver,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "skylang-mcp", "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _TOOLS}}

        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": self._tool_error("tool arguments must be an object"),
                }
            try:
                if name == "skylang_check":
                    result = self._call_check(args)
                elif name == "fabric_scaffold":
                    result = self._call_fabric_scaffold(args)
                elif name == "skylang_collapse":
                    result = self._call_collapse(args)
                elif name == "skylang_world_diff":
                    result = self._call_world_diff(args)
                elif name == "skylang_merge":
                    result = self._call_merge(args)
                else:
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": f"unknown tool: {name!r}"},
                    }
            except _PathPolicyError as exc:
                result = self._tool_error(str(exc))
            except Exception as exc:  # noqa: BLE001 - keep MCP stdio loop alive
                result = self._tool_error(f"{type(exc).__name__}: {exc}")
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"method not found: {method!r}"},
        }


def _read_message(stream: BinaryIO) -> Tuple[Optional[Dict[str, Any]], str]:
    while True:
        first = stream.readline()
        if not first:
            return None, "ndjson"
        stripped = first.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            headers: Dict[str, str] = {}
            k, v = stripped.decode("ascii", errors="replace").split(":", 1)
            headers[k.strip().lower()] = v.strip()
            while True:
                line = stream.readline()
                if not line:
                    return None, "lsp"
                s = line.decode("ascii", errors="replace").strip()
                if not s:
                    break
                if ":" in s:
                    hk, hv = s.split(":", 1)
                    headers[hk.strip().lower()] = hv.strip()
            length = int(headers["content-length"])
            body = stream.read(length)
            if len(body) != length:
                return None, "lsp"
            return json.loads(body.decode("utf-8")), "lsp"
        return json.loads(stripped.decode("utf-8")), "ndjson"


def _write_message(stream: BinaryIO, payload: Dict[str, Any], framing: str) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if framing == "lsp":
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        stream.write(header + body)
    else:
        stream.write(body + b"\n")
    stream.flush()


def run_stdio_server(
    *,
    workspace_root: Optional[Path] = None,
    default_no_z3: bool = False,
) -> int:
    server = McpServer(workspace_root=workspace_root, default_no_z3=default_no_z3)
    in_stream = sys.stdin.buffer
    out_stream = sys.stdout.buffer
    while True:
        try:
            msg, framing = _read_message(in_stream)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"parse error: {exc}"},
            }
            _write_message(out_stream, err, "ndjson")
            continue
        if msg is None:
            return 0
        if not isinstance(msg, dict):
            continue
        resp = server.handle_request(msg)
        if resp is not None:
            _write_message(out_stream, resp, framing)
