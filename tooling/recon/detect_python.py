#!/usr/bin/env python3
"""Detect transaction-scoped mutators in Python source via stdlib ast.

A candidate is a function that contains at least one durable write inside an
explicit transaction boundary (decorator or with-statement). Records are
shape-only: no source text is emitted.
"""

from __future__ import annotations

import ast
import hashlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Set


DURABLE_WRITE_METHODS = frozenset(
    {
        "save",
        "create",
        "update",
        "delete",
        "add",
        "remove",
        "bulk_create",
        "bulk_update",
        "bulk_delete",
        "update_or_create",
        "get_or_create",
        "set",
        "clear",
        "insert",
        "execute",
        "executemany",
        "commit",
        "merge",
        "flush",
        "add_all",
        "delete_all",
        "update_many",
        "create_many",
    }
)

TXN_DECORATOR_NAMES = frozenset({"atomic", "transactional"})
TXN_CONTEXT_ATTRS = frozenset({"atomic", "begin", "begin_nested", "transaction"})


@dataclass
class PyCandidate:
    language: str
    repo: str
    framework: str
    domain: str
    path: str
    qualname: str
    lineno: int
    end_lineno: int
    txn_kind: str  # decorator | with | both
    write_count: int
    write_methods: List[str]
    shape: dict
    candidate_id: str = ""

    def finalize(self) -> "PyCandidate":
        digest = hashlib.sha1(
            f"{self.repo}:{self.path}:{self.qualname}:{self.lineno}".encode()
        ).hexdigest()[:16]
        self.candidate_id = digest
        return self


def _call_name(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return type(node).__name__


def _is_txn_decorator(dec: ast.AST) -> bool:
    # @transaction.atomic / @atomic / @traced_atomic_transaction() / ...
    target = dec
    if isinstance(dec, ast.Call):
        target = dec.func
    name = _call_name(target)
    if name in TXN_DECORATOR_NAMES:
        return True
    if name and "atomic" in name.lower():
        return True
    if isinstance(target, ast.Attribute) and target.attr in TXN_DECORATOR_NAMES:
        return True
    if isinstance(target, ast.Attribute) and "atomic" in target.attr.lower():
        return True
    dotted = _dotted(target).lower()
    return "transaction.atomic" in dotted or "atomic" in dotted.split(".")[-1]


def _is_txn_context(item: ast.withitem) -> bool:
    ctx = item.context_expr
    if isinstance(ctx, ast.Call):
        ctx = ctx.func
    name = _call_name(ctx)
    if name in TXN_CONTEXT_ATTRS:
        return True
    if name and "atomic" in name.lower():
        return True
    if isinstance(ctx, ast.Attribute) and ctx.attr in TXN_CONTEXT_ATTRS:
        return True
    if isinstance(ctx, ast.Attribute) and "atomic" in ctx.attr.lower():
        return True
    dotted = _dotted(ctx).lower()
    return any(
        token in dotted
        for token in (
            "transaction.atomic",
            ".begin",
            ".begin_nested",
            ".atomic",
            "session.begin",
            "engine.begin",
            "db.atomic",
            "atomic_transaction",
        )
    )


def _walk_writes(nodes: Iterable[ast.AST]) -> List[str]:
    found: List[str] = []
    for node in nodes:
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                name = _call_name(child.func)
                if name in DURABLE_WRITE_METHODS:
                    found.append(name)
                # session.execute(insert(...)) / text("INSERT ...")
                if name == "execute":
                    for arg in child.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            upper = arg.value.strip().upper()
                            if upper.startswith(("INSERT", "UPDATE", "DELETE")):
                                found.append("raw_dml")
                        if isinstance(arg, ast.Call):
                            inner = _call_name(arg.func)
                            if inner in {"insert", "update", "delete", "text"}:
                                found.append(inner or "execute")
    return found


def _shape_of(fn: ast.AST, body: List[ast.stmt]) -> dict:
    """AST-shape summary — no source text."""
    counts = {
        "if": 0,
        "for": 0,
        "while": 0,
        "try": 0,
        "raise": 0,
        "await": 0,
        "with": 0,
        "return": 0,
        "assign": 0,
        "call": 0,
        "comprehension": 0,
        "boolop": 0,
        "compare": 0,
        "attribute_gets": 0,
        "filter_calls": 0,
        "select_for_update": 0,
        "bulk_calls": 0,
        "raw_sql_hints": 0,
        "http_hints": 0,
        "time_hints": 0,
        "optional_hints": 0,
        "string_format": 0,
        "emit_hints": 0,
    }
    call_attrs: Set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.If):
            counts["if"] += 1
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            counts["for"] += 1
        elif isinstance(node, ast.While):
            counts["while"] += 1
        elif isinstance(node, ast.Try):
            counts["try"] += 1
        elif isinstance(node, ast.Raise):
            counts["raise"] += 1
        elif isinstance(node, ast.Await):
            counts["await"] += 1
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            counts["with"] += 1
        elif isinstance(node, ast.Return):
            counts["return"] += 1
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            counts["assign"] += 1
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            counts["comprehension"] += 1
        elif isinstance(node, ast.BoolOp):
            counts["boolop"] += 1
        elif isinstance(node, ast.Compare):
            counts["compare"] += 1
        elif isinstance(node, ast.JoinedStr) or (
            isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod)
        ):
            counts["string_format"] += 1
        elif isinstance(node, ast.Call):
            counts["call"] += 1
            attr = _call_name(node.func)
            if attr:
                call_attrs.add(attr)
            dotted = _dotted(node.func)
            lower = dotted.lower()
            if attr in {
                "filter",
                "filter_by",
                "where",
                "all",
                "exclude",
                "values",
                "values_list",
                "select",
                "query",
            }:
                counts["filter_calls"] += 1
            if attr in {"select_for_update", "with_for_update", "for_update"}:
                counts["select_for_update"] += 1
            if attr and attr.startswith("bulk_"):
                counts["bulk_calls"] += 1
            if attr in {"execute", "executemany", "text", "raw"} or "raw(" in lower:
                counts["raw_sql_hints"] += 1
            if any(
                tok in lower
                for tok in (
                    "requests.",
                    "httpx.",
                    "urllib",
                    "aiohttp",
                    "send_mail",
                    "email",
                    "boto3",
                    "s3.",
                    "publish",
                    "celery",
                    "delay",
                    "apply_async",
                )
            ):
                counts["http_hints"] += 1
            if attr in {"now", "utcnow", "today", "timezone"} or "datetime" in lower:
                counts["time_hints"] += 1
            if attr in {"get", "first", "one_or_none", "scalar_one_or_none"}:
                counts["optional_hints"] += 1
            if attr in {"emit", "publish", "send", "dispatch", "trigger"}:
                counts["emit_hints"] += 1
        elif isinstance(node, ast.Attribute) and node.attr == "get":
            counts["attribute_gets"] += 1
        elif isinstance(node, ast.IfExp):
            counts["optional_hints"] += 1
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            counts["optional_hints"] += 1

    return {
        "stmt_counts": counts,
        "call_attrs": sorted(call_attrs)[:40],
        "body_stmt_kinds": [type(s).__name__ for s in body[:30]],
        "n_body_stmts": len(body),
    }


class _TxnVisitor(ast.NodeVisitor):
    def __init__(self, *, repo: str, framework: str, domain: str, relpath: str):
        self.repo = repo
        self.framework = framework
        self.domain = domain
        self.relpath = relpath
        self.candidates: List[PyCandidate] = []
        self._class_stack: List[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_fn(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_fn(node)

    def _visit_fn(self, node: ast.AST) -> None:
        assert isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        deco_txn = any(_is_txn_decorator(d) for d in node.decorator_list)
        with_txn = False
        # Direct with-transaction wrapping the whole body, or nested.
        for child in ast.walk(node):
            if isinstance(child, (ast.With, ast.AsyncWith)):
                if any(_is_txn_context(item) for item in child.items):
                    with_txn = True
                    break
        if not (deco_txn or with_txn):
            self.generic_visit(node)
            return

        writes = _walk_writes(node.body)
        if not writes:
            self.generic_visit(node)
            return

        qual = ".".join([*self._class_stack, node.name])
        kind = "both" if deco_txn and with_txn else ("decorator" if deco_txn else "with")
        cand = PyCandidate(
            language="python",
            repo=self.repo,
            framework=self.framework,
            domain=self.domain,
            path=self.relpath,
            qualname=qual,
            lineno=node.lineno,
            end_lineno=getattr(node, "end_lineno", node.lineno) or node.lineno,
            txn_kind=kind,
            write_count=len(writes),
            write_methods=sorted(set(writes)),
            shape=_shape_of(node, list(node.body)),
        ).finalize()
        self.candidates.append(cand)
        # Still walk nested functions.
        self.generic_visit(node)


def detect_file(
    path: Path,
    *,
    repo: str,
    framework: str,
    domain: str,
    root: Path,
) -> tuple[List[dict], Optional[str]]:
    """Return (candidates, error). error is set on parse failure."""
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return [], f"syntax:{exc.lineno}"
    except OSError as exc:
        return [], f"io:{exc}"
    rel = str(path.relative_to(root))
    visitor = _TxnVisitor(repo=repo, framework=framework, domain=domain, relpath=rel)
    visitor.visit(tree)
    return [asdict(c) for c in visitor.candidates], None


def iter_python_files(root: Path) -> Iterable[Path]:
    skip_dirs = {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "dist",
        "build",
        "__pycache__",
        ".tox",
        ".mypy_cache",
        "migrations",  # schema ops, not domain mutators
        "site-packages",
        "{{cookiecutter.project_slug}}",
        "hooks",
    }
    for path in root.rglob("*.py"):
        if any(part in skip_dirs for part in path.parts):
            continue
        # Cookiecutter / Jinja templates are not valid Python.
        if "{{" in path.name or "{{" in str(path):
            continue
        yield path


def detect_repo(
    root: Path, *, repo: str, framework: str, domain: str
) -> dict:
    candidates: List[dict] = []
    parse_failures = 0
    files_scanned = 0
    for path in iter_python_files(root):
        files_scanned += 1
        found, err = detect_file(
            path, repo=repo, framework=framework, domain=domain, root=root
        )
        if err:
            parse_failures += 1
            continue
        candidates.extend(found)
    return {
        "repo": repo,
        "language": "python",
        "files_scanned": files_scanned,
        "parse_failures": parse_failures,
        "candidates": candidates,
    }


if __name__ == "__main__":
    import json
    import sys

    root = Path(sys.argv[1])
    result = detect_repo(
        root,
        repo=sys.argv[2] if len(sys.argv) > 2 else root.name,
        framework=sys.argv[3] if len(sys.argv) > 3 else "unknown",
        domain=sys.argv[4] if len(sys.argv) > 4 else "unknown",
    )
    print(json.dumps({"n": len(result["candidates"]), **{k: result[k] for k in ("files_scanned", "parse_failures")}}))
