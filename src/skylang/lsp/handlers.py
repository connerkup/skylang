"""Deterministic LSP document analysis, diagnostics, hover, definition, symbols, and completions."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse

from skylang.loom.ast.nodes import Program, SourceSpan, System
from skylang.loom.compile import CompileResult, compile_source
from skylang.loom.parser import parse_source

# LSP SymbolKind constants (subset used for SkyLang AST).
_SK_MODULE = 2
_SK_CLASS = 5
_SK_METHOD = 6
_SK_PROPERTY = 7
_SK_ENUM = 10
_SK_INTERFACE = 11
_SK_FUNCTION = 12
_SK_VARIABLE = 13
_SK_STRUCT = 23

# LSP CompletionItemKind constants.
_CK_METHOD = 2
_CK_CLASS = 7
_CK_INTERFACE = 8
_CK_VARIABLE = 6
_CK_KEYWORD = 14

_LOOM_KEYWORDS = (
    "system",
    "dof",
    "entity",
    "invariant",
    "unique",
    "index",
    "store",
    "enum",
    "adt",
    "contract",
    "guarantee",
    "require",
    "workflow",
    "surface",
    "fabric",
    "forge",
    "import",
    "stitch",
    "seam",
    "refines",
    "on",
    "emit",
    "step",
    "compensate",
    "Atomic",
    "Idempotent",
    "ReadOnly",
    "Relational",
    "UUID",
    "String",
    "Quantity",
    "Money",
    "Boolean",
    "Timestamp",
    "JSON",
)

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_IMPORT_PATH_RE = re.compile(r'^\s*(?:import|forge|fabric)\b.*?"([^"]+)"')


@dataclass
class SymbolLocation:
    name: str
    kind: str
    uri: str
    range: dict[str, Any]
    detail: str = ""


@dataclass
class DocumentAnalysis:
    uri: str
    text: str
    source_path: Optional[Path]
    program: Optional[Program]
    compile_result: Optional[CompileResult]
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    symbols_index: dict[str, list[SymbolLocation]] = field(default_factory=dict)


def uri_to_path(uri: str) -> Optional[Path]:
    """Convert a file:// URI (Windows or POSIX) to a local Path, or None."""
    if not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    raw_path = unquote(parsed.path or "")
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        # UNC or drive-like netloc
        raw_path = f"//{parsed.netloc}{raw_path}"
    # On Windows file:///C:/foo -> parsed.path == '/C:/foo'
    if re.match(r"^/[A-Za-z]:", raw_path):
        raw_path = raw_path[1:]
    if not raw_path:
        return None
    return Path(raw_path)


def path_to_uri(path: Path) -> str:
    return path.resolve().as_uri()


def _span_to_range(span: Optional[SourceSpan], default_line: int = 0) -> dict[str, Any]:
    if span is None:
        return {
            "start": {"line": default_line, "character": 0},
            "end": {"line": default_line, "character": 1},
        }
    start_line = max(0, int(span.line) - 1)
    start_col = max(0, int(span.column) - 1)
    end_line = max(start_line, int(span.end_line) - 1)
    end_col = max(0, int(span.end_column) - 1)
    if end_line == start_line and end_col <= start_col:
        end_col = start_col + 1
    return {
        "start": {"line": start_line, "character": start_col},
        "end": {"line": end_line, "character": end_col},
    }


def _find_decl_range(text: str, keyword: str, name: str) -> dict[str, Any]:
    pat = re.compile(rf"^\s*{re.escape(keyword)}\s+{re.escape(name)}\b")
    for idx, line in enumerate(text.splitlines()):
        m = pat.search(line)
        if m:
            col = line.find(name, m.start())
            if col < 0:
                col = 0
            return {
                "start": {"line": idx, "character": col},
                "end": {"line": idx, "character": col + len(name)},
            }
    return {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}


def _diag_range_from_dict(diag: dict[str, Any], text: str) -> dict[str, Any]:
    span = diag.get("span")
    if isinstance(span, dict) and "line" in span:
        sline = max(0, int(span.get("line", 1)) - 1)
        scol = max(0, int(span.get("column", 1)) - 1)
        eline = max(sline, int(span.get("end_line", sline + 1)) - 1)
        ecol = max(0, int(span.get("end_column", scol + 1)) - 1)
        if eline == sline and ecol <= scol:
            ecol = scol + 1
        return {
            "start": {"line": sline, "character": scol},
            "end": {"line": eline, "character": ecol},
        }
    line_num = diag.get("line")
    if isinstance(line_num, int) and line_num > 0:
        l0 = line_num - 1
        col0 = max(0, int(diag.get("column", 1)) - 1)
        return {
            "start": {"line": l0, "character": col0},
            "end": {"line": l0, "character": col0 + 1},
        }
    for key in ("contract", "entity", "module", "system", "symbol"):
        sym = diag.get(key)
        if isinstance(sym, str) and sym:
            for idx, ln in enumerate(text.splitlines()):
                pos = ln.find(sym)
                if pos >= 0:
                    return {
                        "start": {"line": idx, "character": pos},
                        "end": {"line": idx, "character": pos + len(sym)},
                    }
    return {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}


def _collect_diagnostics(result: CompileResult, text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()

    for diag in result.diagnostics:
        code = str(diag.get("code") or "LX000")
        msg = str(diag.get("message") or diag.get("detail") or code)
        sev_raw = str(diag.get("severity") or ("error" if result.halted else "warning")).lower()
        severity = 2 if sev_raw in {"warning", "warn", "info"} else 1
        rng = _diag_range_from_dict(diag, text)
        key = (code, msg, rng["start"]["line"])
        if key not in seen:
            seen.add(key)
            out.append(
                {
                    "range": rng,
                    "severity": severity,
                    "code": code,
                    "source": "skylang",
                    "message": msg,
                }
            )

    for ob in getattr(result.verify, "obligations", []):
        if getattr(ob, "status", "") == "failed":
            code = "LXV001"
            cex = getattr(ob, "counterexample", None)
            msg = f"Invariant/proof obligation failed in {ob.contract} ({ob.entity}.{ob.invariant})"
            if cex:
                msg += f" (counterexample: {cex})"
            rng = _find_decl_range(text, "contract", str(ob.contract))
            if rng["start"]["line"] == 0:
                rng = _find_decl_range(text, "invariant", str(ob.invariant))
            key = (code, msg, rng["start"]["line"])
            if key not in seen:
                seen.add(key)
                out.append(
                    {
                        "range": rng,
                        "severity": 1,
                        "code": code,
                        "source": "skylang",
                        "message": msg,
                    }
                )
    return out


def _index_symbols(program: Optional[Program], uri: str, text: str) -> dict[str, list[SymbolLocation]]:
    index: dict[str, list[SymbolLocation]] = {}
    if program is None:
        return index

    def add(name: str, kind: str, span: Optional[SourceSpan], kw: str, detail: str = "") -> None:
        rng = _span_to_range(span) if span is not None else _find_decl_range(text, kw, name)
        index.setdefault(name, []).append(
            SymbolLocation(name=name, kind=kind, uri=uri, range=rng, detail=detail)
        )

    for sys in program.systems:
        dof_val = getattr(sys, "dof", getattr(sys, "dof_limit", None))
        add(sys.name, "system", sys.span, "system", f"system {sys.name} (dof={dof_val})")
        for ent in sys.entities:
            add(ent.name, "entity", ent.span, "entity", f"entity {ent.name}")
        for st in sys.stores:
            add(st.name, "store", st.span, "store", f"store {st.name}: {st.kind}")
        for en in getattr(sys, "enums", []):
            add(en.name, "enum", en.span, "enum", f"enum {en.name}")
        for adt in getattr(sys, "adts", []):
            add(adt.name, "adt", adt.span, "adt", f"adt {adt.name}")
        for con in sys.contracts:
            add(con.name, "contract", con.span, "contract", f"contract {con.name}")
        for wf in getattr(sys, "workflows", []):
            add(wf.name, "workflow", wf.span, "workflow", f"workflow {wf.name}")
        for surf in getattr(sys, "surfaces", []):
            add(surf.name, "surface", surf.span, "surface", f"surface {surf.name}")
        for fab in getattr(sys, "fabric_decls", []):
            add(fab.name, "fabric", fab.span, "fabric", f"fabric {fab.name}")
        for fj in getattr(sys, "forge_joints", []):
            add(fj.name, "forge", fj.span, "forge", f"forge {fj.name}")
        for st in getattr(sys, "stitches", []):
            add(st.name, "stitch", st.span, "stitch", f"stitch {st.name}")
        for sm in getattr(sys, "seams", []):
            add(sm.name, "seam", sm.span, "seam", f"seam {sm.name}")
    return index


def analyze_document(uri: str, text: str, *, use_z3: bool = True) -> DocumentAnalysis:
    """Parse and compile a Loom document deterministically for LSP features."""
    src_path = uri_to_path(uri)
    src_dir = src_path.parent if src_path is not None and src_path.parent.exists() else None

    program: Optional[Program] = None
    try:
        program = parse_source(text)
    except Exception:
        program = None

    compile_result: Optional[CompileResult] = None
    diagnostics: list[dict[str, Any]] = []
    try:
        compile_result = compile_source(
            text,
            source_dir=src_dir,
            run_surfaces=False,
            use_cache=True,
            no_z3=not use_z3,
        )
        diagnostics = _collect_diagnostics(compile_result, text)
    except Exception as exc:  # noqa: BLE001
        diagnostics = [
            {
                "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}},
                "severity": 1,
                "code": "LX000",
                "source": "skylang",
                "message": str(exc),
            }
        ]

    symbols_index = _index_symbols(program, uri, text)
    return DocumentAnalysis(
        uri=uri,
        text=text,
        source_path=src_path,
        program=program,
        compile_result=compile_result,
        diagnostics=diagnostics,
        symbols_index=symbols_index,
    )


def document_symbols(analysis: DocumentAnalysis) -> list[dict[str, Any]]:
    """Return hierarchical LSP DocumentSymbol[] for the analyzed document."""
    if analysis.program is None:
        return []
    result: list[dict[str, Any]] = []
    text = analysis.text
    for sys in analysis.program.systems:
        sys_range = (
            _span_to_range(sys.span)
            if sys.span is not None
            else _find_decl_range(text, "system", sys.name)
        )
        children: list[dict[str, Any]] = []

        for ent in sys.entities:
            ent_range = _span_to_range(ent.span) if ent.span else _find_decl_range(text, "entity", ent.name)
            ent_children: list[dict[str, Any]] = []
            for f in ent.fields:
                ent_children.append(
                    {
                        "name": f.name,
                        "detail": f.type_name,
                        "kind": _SK_PROPERTY,
                        "range": _span_to_range(f.span, ent_range["start"]["line"]),
                        "selectionRange": _span_to_range(f.span, ent_range["start"]["line"]),
                    }
                )
            for inv in ent.invariants:
                ent_children.append(
                    {
                        "name": f"invariant {inv.name}",
                        "kind": _SK_INTERFACE,
                        "range": _span_to_range(inv.span, ent_range["start"]["line"]),
                        "selectionRange": _span_to_range(inv.span, ent_range["start"]["line"]),
                    }
                )
            children.append(
                {
                    "name": ent.name,
                    "detail": "entity",
                    "kind": _SK_CLASS,
                    "range": ent_range,
                    "selectionRange": ent_range,
                    "children": ent_children,
                }
            )

        for st in sys.stores:
            rng = _span_to_range(st.span) if st.span else _find_decl_range(text, "store", st.name)
            children.append({"name": st.name, "detail": f"store:{st.kind}", "kind": _SK_VARIABLE, "range": rng, "selectionRange": rng})
        for en in getattr(sys, "enums", []):
            rng = _span_to_range(en.span) if en.span else _find_decl_range(text, "enum", en.name)
            children.append({"name": en.name, "detail": "enum", "kind": _SK_ENUM, "range": rng, "selectionRange": rng})
        for adt in getattr(sys, "adts", []):
            rng = _span_to_range(adt.span) if adt.span else _find_decl_range(text, "adt", adt.name)
            children.append({"name": adt.name, "detail": "adt", "kind": _SK_STRUCT, "range": rng, "selectionRange": rng})
        for con in sys.contracts:
            rng = _span_to_range(con.span) if con.span else _find_decl_range(text, "contract", con.name)
            children.append(
                {
                    "name": con.name,
                    "detail": f"contract ({len(con.params)} params)",
                    "kind": _SK_METHOD,
                    "range": rng,
                    "selectionRange": rng,
                }
            )
        for wf in getattr(sys, "workflows", []):
            rng = _span_to_range(wf.span) if wf.span else _find_decl_range(text, "workflow", wf.name)
            children.append({"name": wf.name, "detail": "workflow", "kind": _SK_FUNCTION, "range": rng, "selectionRange": rng})
        for surf in getattr(sys, "surfaces", []):
            rng = _span_to_range(surf.span) if surf.span else _find_decl_range(text, "surface", surf.name)
            children.append({"name": surf.name, "detail": "surface", "kind": _SK_INTERFACE, "range": rng, "selectionRange": rng})
        for fab in getattr(sys, "fabric_decls", []):
            rng = _span_to_range(fab.span) if fab.span else _find_decl_range(text, "fabric", fab.name)
            children.append({"name": fab.name, "detail": f"fabric:{fab.lang}", "kind": _SK_MODULE, "range": rng, "selectionRange": rng})
        for fj in getattr(sys, "forge_joints", []):
            rng = _span_to_range(fj.span) if fj.span else _find_decl_range(text, "forge", fj.name)
            children.append({"name": fj.name, "detail": "forge", "kind": _SK_MODULE, "range": rng, "selectionRange": rng})

        dof_val = getattr(sys, "dof", getattr(sys, "dof_limit", None))
        result.append(
            {
                "name": sys.name,
                "detail": f"dof={dof_val}" if dof_val is not None else "system",
                "kind": _SK_MODULE,
                "range": sys_range,
                "selectionRange": sys_range,
                "children": children,
            }
        )
    return result


def _token_at(text: str, line: int, character: int) -> Optional[str]:
    lines = text.splitlines()
    if line < 0 or line >= len(lines):
        return None
    row = lines[line]
    if not row:
        return None
    idx = min(max(0, character), len(row) - 1)
    if not (row[idx].isalnum() or row[idx] == "_") and idx > 0 and (row[idx - 1].isalnum() or row[idx - 1] == "_"):
        idx -= 1
    for m in _IDENT_RE.finditer(row):
        if m.start() <= idx < m.end():
            return m.group(0)
    return None


def _proof_tier_for_scope(analysis: DocumentAnalysis, scope_name: str) -> str:
    res = analysis.compile_result
    if res is None:
        return "unverified"
    tiers = []
    for ob in getattr(res.verify, "obligations", []):
        if scope_name == getattr(ob, "contract", "") or scope_name in str(getattr(ob, "contract", "")):
            tiers.append(f"{ob.entity}.{ob.invariant}: {ob.status} ({ob.proof_tier})")
    if not tiers:
        return "verified" if res.verify.passed else "unverified"
    return "; ".join(tiers[:5])


def hover_at(analysis: DocumentAnalysis, line: int, character: int) -> Optional[dict[str, Any]]:
    """Return LSP Hover markdown for the symbol under (line, character)."""
    token = _token_at(analysis.text, line, character)
    if not token or analysis.program is None:
        return None

    for sys in analysis.program.systems:
        if sys.name == token:
            dof_val = getattr(sys, "dof", getattr(sys, "dof_limit", None))
            md = [
                f"**system `{sys.name}`**",
                f"- `dof`: `{dof_val}`" if dof_val is not None else "- `dof`: unspecified",
                f"- entities: {len(sys.entities)}, contracts: {len(sys.contracts)}, workflows: {len(getattr(sys, 'workflows', []))}, surfaces: {len(getattr(sys, 'surfaces', []))}",
            ]
            if analysis.compile_result is not None:
                md.append(f"- verification: `{'passed' if analysis.compile_result.verify.passed else 'failed'}` (halted={analysis.compile_result.halted})")
            return {"contents": {"kind": "markdown", "value": "\n".join(md)}}

        for ent in sys.entities:
            if ent.name == token:
                fields_str = ", ".join(f"`{f.name}: {f.type_name}`" for f in ent.fields) or "none"
                invs = ", ".join(f"`{i.name}`" for i in ent.invariants) or "none"
                stores = [s.name for s in sys.stores if ent.name in (getattr(s, "type_args", None) or []) or getattr(s, "entity", None) == ent.name]
                md = [
                    f"**entity `{ent.name}`**",
                    f"- fields: {fields_str}",
                    f"- invariants: {invs}",
                    f"- stores: {', '.join(stores) if stores else 'none'}",
                ]
                return {"contents": {"kind": "markdown", "value": "\n".join(md)}}

        for con in sys.contracts:
            if con.name == token:
                params_str = ", ".join(f"{p.name}: {p.type_name}" for p in con.params)
                guars = ", ".join(getattr(g, "kind", str(g)) for g in getattr(con, "guarantees", [])) or "none"
                outs = ", ".join(getattr(con, "outcomes", []) or []) or "none"
                tier = _proof_tier_for_scope(analysis, con.name)
                md = [
                    f"**contract `{con.name}({params_str})`**",
                    f"- guarantees: `{guars}`",
                    f"- outcomes: `{outs}`",
                    f"- proof status: `{tier}`",
                ]
                return {"contents": {"kind": "markdown", "value": "\n".join(md)}}

        for fab in getattr(sys, "fabric_decls", []):
            if fab.name == token:
                md = [
                    f"**fabric `{fab.name}`** (`{fab.lang}`)",
                    f"- path: `{fab.path}`",
                    f"- pool_size: `{getattr(fab, 'pool_size', 1)}`, memory_mb: `{getattr(fab, 'memory_mb', None)}`",
                ]
                return {"contents": {"kind": "markdown", "value": "\n".join(md)}}

        for fj in getattr(sys, "forge_joints", []):
            if fj.name == token:
                md = [f"**forge `{fj.name}`**", f"- path: `{fj.path}`"]
                return {"contents": {"kind": "markdown", "value": "\n".join(md)}}

    return None


def definition_at(analysis: DocumentAnalysis, line: int, character: int) -> list[dict[str, Any]]:
    """Resolve go-to-definition Locations for symbols or import/forge/fabric paths."""
    lines = analysis.text.splitlines()
    if 0 <= line < len(lines):
        m_path = _IMPORT_PATH_RE.match(lines[line])
        if m_path and analysis.source_path is not None:
            target = (analysis.source_path.parent / m_path.group(1)).resolve()
            if target.exists():
                return [
                    {
                        "uri": path_to_uri(target),
                        "range": {
                            "start": {"line": 0, "character": 0},
                            "end": {"line": 0, "character": 0},
                        },
                    }
                ]

    token = _token_at(analysis.text, line, character)
    if not token:
        return []
    locs = analysis.symbols_index.get(token, [])
    return [{"uri": loc.uri, "range": loc.range} for loc in locs]


def completions_at(analysis: DocumentAnalysis, line: int, character: int) -> list[dict[str, Any]]:
    """Return deterministic CompletionItem[] for Loom keywords and declared symbols."""
    items: list[dict[str, Any]] = [
        {"label": kw, "kind": _CK_KEYWORD, "detail": "Loom keyword"}
        for kw in _LOOM_KEYWORDS
    ]
    seen = set(_LOOM_KEYWORDS)
    for name, locs in sorted(analysis.symbols_index.items()):
        if name in seen:
            continue
        seen.add(name)
        kind_str = locs[0].kind if locs else "symbol"
        ckind = _CK_CLASS if kind_str == "entity" else _CK_METHOD if kind_str == "contract" else _CK_VARIABLE
        items.append({"label": name, "kind": ckind, "detail": locs[0].detail or kind_str})
    return items
