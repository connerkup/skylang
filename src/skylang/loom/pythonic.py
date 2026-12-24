"""Python-esque indentation-based frontend for SkyLang Loom (`.lx`).

Detects Pythonic Loom files (where `system <Name>:` ends with `:`) and
desugars them deterministically into canonical Core Loom syntax, keeping
100% of parsing, resolution, Z3 verification, and code generation shared.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple


_PYTHONIC_HEADER_RE = re.compile(r"^\s*system\s+[A-Za-z_][A-Za-z0-9_]*(?:\s+refines\s+[A-Za-z_][A-Za-z0-9_]*)?\s*:\s*(?:#.*)?$")
_SUM_COMP_RE = re.compile(
    r"^(?:(linear)\s+)?let\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?::\s*([^=]+?))?\s*=\s*sum\(\s*(.+?)\s+for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\s+(.+?)(?:\s+if\s+(.+?))?\s*\)\s*$"
)
_COUNT_COMP_RE = re.compile(
    r"^(?:(linear)\s+)?let\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?::\s*([^=]+?))?\s*=\s*count\(\s*(?:[A-Za-z_][A-Za-z0-9_]*)\s+for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\s+(.+?)(?:\s+if\s+(.+?))?\s*\)\s*$"
)
_REQUIRE_RE = re.compile(r"^(?:require|ensure)\s+(.+?)\s+else\s+(\"[^\"]*\")\s*$")
_LOOKUP_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_]*)\.get\(")
_CONSTRUCT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Z][A-Za-z0-9_]*)\(")
_MUTATE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\.[A-Za-z_][A-Za-z0-9_]*\s*(?:\+=|-=|=)")
_SAVE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\.save\(([^)]*)\)")


def is_pythonic_loom(source: str) -> bool:
    """Return True if the first `system` declaration uses `:` instead of `{`."""
    for raw in source.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue
        if stripped.startswith(("fabrics ", "import ")):
            continue
        return bool(_PYTHONIC_HEADER_RE.match(raw))
    return False


def _transform_outside_strings(line: str) -> str:
    """Convert `#` comments, `and`/`or`/`not`, `True`/`False`/`None` outside quotes."""
    out: List[str] = []
    i = 0
    n = len(line)
    in_str = False
    while i < n:
        ch = line[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(line[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "#":
            out.append("//" + line[i + 1 :])
            break
        # Read identifier token
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (line[j].isalnum() or line[j] == "_"):
                j += 1
            tok = line[i:j]
            if tok == "and":
                out.append("&&")
            elif tok == "or":
                out.append("||")
            elif tok == "not":
                out.append("!")
            elif tok == "True":
                out.append("true")
            elif tok == "False":
                out.append("false")
            elif tok == "None":
                out.append("null")
            else:
                out.append(tok)
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_comment(line: str) -> str:
    in_str = False
    i = 0
    while i < len(line):
        ch = line[i]
        if in_str:
            if ch == "\\" and i + 1 < len(line):
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
        elif line.startswith("//", i):
            return line[:i].rstrip()
        i += 1
    return line.rstrip()


def _desugar_statement_line(text: str, indent: str) -> List[str]:
    m_req = _REQUIRE_RE.match(text)
    if m_req:
        cond, code = m_req.group(1), m_req.group(2)
        return [f"{indent}ensure {cond} else reject({code})"]
    if text.startswith("require "):
        text = "ensure " + text[len("require "):]
    text = re.sub(r"\belse\s+(\"[^\"]*\")\s*$", r"else reject(\1)", text)

    m_sum = _SUM_COMP_RE.match(text)
    if m_sum:
        lin, var, typ, expr, loop_v, iterable, cond = m_sum.groups()
        lin_pfx = "linear " if lin else ""
        type_ann = f": {typ.strip()}" if typ else ""
        if cond:
            return [
                f"{indent}{lin_pfx}let {var}{type_ann} = 0",
                f"{indent}for {loop_v} in {iterable} {{",
                f"{indent}  if {cond.strip()} {{",
                f"{indent}    set {var} += {expr}",
                f"{indent}  }}",
                f"{indent}}}",
            ]
        return [
            f"{indent}{lin_pfx}let {var}{type_ann} = 0",
            f"{indent}for {loop_v} in {iterable} {{",
            f"{indent}  set {var} += {expr}",
            f"{indent}}}",
        ]
    m_cnt = _COUNT_COMP_RE.match(text)
    if m_cnt:
        lin, var, typ, loop_v, iterable, cond = m_cnt.groups()
        lin_pfx = "linear " if lin else ""
        type_ann = f": {typ.strip()}" if typ else ""
        if cond:
            return [
                f"{indent}{lin_pfx}let {var}{type_ann} = 0",
                f"{indent}for {loop_v} in {iterable} {{",
                f"{indent}  if {cond.strip()} {{",
                f"{indent}    set {var} += 1",
                f"{indent}  }}",
                f"{indent}}}",
            ]
        return [
            f"{indent}{lin_pfx}let {var}{type_ann} = 0",
            f"{indent}for {loop_v} in {iterable} {{",
            f"{indent}  set {var} += 1",
            f"{indent}}}",
        ]
    return [f"{indent}{text}"]


def desugar_pythonic_loom(source: str) -> str:
    """Desugar an indentation-based Pythonic Loom program into Core Loom."""
    raw_lines = source.splitlines()
    # Normalize comments/operators and compute indentation
    tokens: List[Tuple[int, str]] = []
    for raw in raw_lines:
        expanded = raw.replace("\t", "    ")
        transformed = _transform_outside_strings(expanded)
        code_only = _strip_comment(transformed)
        if not code_only.strip():
            continue
        indent = len(code_only) - len(code_only.lstrip(" "))
        tokens.append((indent, code_only.strip()))

    out: List[str] = []
    # Stack entries: (indent_level, kind, meta)
    # kind: "block" | "contract_meta" | "contract_body" | "def"
    stack: List[Tuple[int, str, Dict[str, object]]] = []
    inferred_stores: List[str] = []

    def _emit_contract_auto_save(meta: Dict[str, object], pad: str) -> None:
        if meta.get("explicit_save"):
            return
        dirty: List[str] = list(meta.get("dirty", []))  # type: ignore[arg-type]
        if not dirty:
            return
        store = str(meta.get("store") or (inferred_stores[0] if inferred_stores else "Db"))
        out.append(f"{pad}{store}.save({', '.join(dirty)})")

    def _close_to(target_indent: int) -> None:
        while stack and stack[-1][0] >= target_indent:
            _ind, kind, meta = stack.pop()
            pad = " " * _ind
            if kind == "contract_body":
                _emit_contract_auto_save(meta, pad + "    ")
                out.append(f"{pad}  }}")
                out.append(f"{pad}}}")
            elif kind == "contract_meta":
                out.append(f"{pad}  onExecute {{")
                _emit_contract_auto_save(meta, pad + "    ")
                out.append(f"{pad}  }}")
                out.append(f"{pad}}}")
            elif kind == "query_meta":
                out.append(f"{pad}{{}}")
            elif kind == "while_meta":
                out.append(f"{pad}  {{")
                out.append(f"{pad}}}")
            elif kind == "def":
                body_expr = str(meta.get("expr") or "0")
                out.append(f"{pad}  {body_expr}")
                out.append(f"{pad}}}")
            else:
                extra = int(meta.get("extra_close", 0))
                for _ in range(extra + 1):
                    out.append(f"{pad}}}")

    for idx, (indent, text) in enumerate(tokens):
        # Handle `else:` or `elif ...:` continuing an `if` at the same indent
        is_else = text == "else:"
        is_elif = text.startswith("elif ") and text.endswith(":")
        if is_else or is_elif:
            _close_to(indent + 1)
            if stack and stack[-1][0] == indent and stack[-1][1] == "block":
                extra = int(stack[-1][2].get("extra_close", 0))
                stack.pop()
                # Append, never overwrite: `_close_to(indent + 1)` leaves this `if` block
                # open, so out[-1] is the then-branch's last statement (or a nested
                # block's closer), not this block's `}`.
                if is_else:
                    out.append((" " * indent) + "} else {")
                    stack.append((indent, "block", {"extra_close": extra}))
                else:
                    cond_txt = text[5:-1].strip()
                    out.append((" " * indent) + f"}} else {{ if {cond_txt} {{")
                    stack.append((indent, "block", {"extra_close": extra + 1}))
                continue

        _close_to(indent)

        # If inside a `while_meta` header, capture `invariant` / `decreases` clauses before opening `{`
        if stack and stack[-1][1] == "while_meta":
            if text.startswith(("invariant ", "decreases ")):
                out.append((" " * indent) + text)
                continue
            _w_ind, _k, meta = stack.pop()
            out.append((" " * _w_ind) + "{")
            stack.append((_w_ind, "block", {}))

        # If currently inside a `def` block, capture its expression
        if stack and stack[-1][1] == "def":
            expr_text = text[7:].strip() if text.startswith("return ") else text
            stack[-1][2]["expr"] = expr_text
            continue

        # If currently inside `query_meta`, capture `ensures` clauses before opening `{`
        if stack and stack[-1][1] == "query_meta":
            if text.startswith("ensures "):
                out.append((" " * indent) + text)
                continue
            _q_ind, _k, _meta = stack.pop()
            out.append((" " * _q_ind) + "{")
            stack.append((_q_ind, "block", {}))

        # If currently inside `contract_meta`, check if this line is metadata or first body stmt
        if stack and stack[-1][1] == "contract_meta":
            if text.startswith(("guarantee:", "idempotency:", "dof:", "outcomes:", "ensures ")):
                out.append((" " * indent) + text)
                continue
            if text == "onExecute:":
                _c_ind, _k, meta = stack.pop()
                out.append((" " * indent) + "onExecute {")
                stack.append((_c_ind, "contract_body", meta))
                continue
            # First executable statement -> open onExecute { implicitly
            _c_ind, _k, meta = stack.pop()
            out.append((" " * (_c_ind + 2)) + "onExecute {")
            stack.append((_c_ind, "contract_body", meta))

        # Track store decls for auto-save fallback
        if text.startswith("store ") and ":" in text:
            sname = text[6:].split(":", 1)[0].strip()
            if sname not in inferred_stores:
                inferred_stores.append(sname)

        # Track dirty/constructed rows in contract_body for auto-save
        # Innermost enclosing contract body, so mutations inside `if`/`else`/loops also
        # count toward the auto-save (previously only top-level statements did).
        body_meta = next((m for _i, k, m in reversed(stack) if k == "contract_body"), None)
        if body_meta is not None:
            c_meta = body_meta
            m_lk = _LOOKUP_RE.match(text)
            if m_lk:
                c_meta["store"] = m_lk.group(2)
            m_con = _CONSTRUCT_RE.match(text)
            if m_con:
                bname = m_con.group(1)
                dirty: List[str] = c_meta.setdefault("dirty", [])  # type: ignore[assignment]
                if bname not in dirty:
                    dirty.append(bname)
            m_mut = _MUTATE_RE.match(text)
            if m_mut:
                bname = m_mut.group(1)
                dirty = c_meta.setdefault("dirty", [])  # type: ignore[assignment]
                if bname not in dirty:
                    dirty.append(bname)
            m_sv = _SAVE_RE.match(text)
            if m_sv:
                c_meta["explicit_save"] = True

        pad = " " * indent
        if text.endswith(":"):
            hdr = text[:-1].strip()
            if hdr.startswith("def "):
                out.append(f"{pad}{hdr} {{")
                stack.append((indent, "def", {"expr": "0"}))
            elif hdr.startswith("contract "):
                out.append(f"{pad}{hdr} {{")
                stack.append((indent, "contract_meta", {"dirty": [], "explicit_save": False, "store": None}))
            elif hdr.startswith("query "):
                out.append(f"{pad}{hdr}")
                stack.append((indent, "query_meta", {}))
            elif hdr.startswith("on stitch"):
                out.append(f"{pad}{hdr} {{")
                stack.append((indent, "block", {}))
            elif hdr.endswith("=>"):
                out.append(f"{pad}{hdr} {{")
                stack.append((indent, "block", {}))
            elif hdr.startswith("while "):
                out.append(f"{pad}{hdr}")
                stack.append((indent, "while_meta", {}))
            elif hdr.startswith("match "):
                out.append(f"{pad}{hdr} {{")
                stack.append((indent, "block", {"is_match": True}))
            elif stack and stack[-1][2].get("is_match") and hdr not in {"onRun"} and "(" in hdr and ")" in hdr and not hdr.startswith(("if ", "while ", "seam ", "workflow ", "abstract contract ", "query ")):
                # Seam/ADT match arm without `=>`: allow `Arm(x):` inside match -> `Arm(x) => {`
                out.append(f"{pad}{hdr} => {{")
                stack.append((indent, "block", {}))
            else:
                out.append(f"{pad}{hdr} {{")
                stack.append((indent, "block", {}))
            continue

        out.extend(_desugar_statement_line(text, pad))

    _close_to(0)
    return "\n".join(out) + "\n"
