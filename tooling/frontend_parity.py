#!/usr/bin/env python3
"""v1.3-1 frontend parity harness: Python Loom frontend vs zero-dep Rust `skylang-native`.

Both frontends reduce a `.lx` file to the same declaration-level structural summary
(`skylang.frontend_summary.v1`). The Rust side is `skylang-native parse <file> --json`
(`rust/crates/skylang-core/src/summary.rs`); the Python side is `python_summary` below.
Keep the two in lockstep: any key added here must be added there.

Usage:
    python tooling/frontend_parity.py            # table over examples/**/*.lx
    python tooling/frontend_parity.py --json     # machine-readable statuses
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SCHEMA = "skylang.frontend_summary.v1"
EXT = ".exe" if sys.platform == "win32" else ""
NATIVE_BIN = ROOT / "rust" / "target" / "release" / f"skylang-native{EXT}"
NATIVE_TIMEOUT_S = 30  # a parser hang must fail the harness, not stall CI

STATUS_MATCH = "match"
STATUS_MISMATCH = "mismatch"
STATUS_RUST_PARSE_ERROR = "rust_parse_error"
STATUS_PYTHON_PARSE_ERROR = "python_parse_error"


def _ty(name: str) -> str:
    return "".join(name.split())


def _field_ty(f: Any) -> str:
    """`Currency(USD)` / `Enum(A, B)` keep their arguments in `type_args`; generics such as
    `List<T, 20>` already carry them inline. Render both the way the Rust parser spells them."""
    if f.type_args and "<" not in f.type_name:
        return _ty(f"{f.type_name}({','.join(f.type_args)})")
    return _ty(f.type_name)


def _names(items: Any) -> List[str]:
    return [x.name for x in items]


def _params(params: Any) -> List[List[str]]:
    return [[p.name, _field_ty(p)] for p in params]


def python_summary(source: str) -> Dict[str, Any]:
    from skylang.loom.parser import parse_source

    prog = parse_source(source)
    systems = []
    for s in prog.systems:
        systems.append(
            {
                "name": s.name,
                "refines": s.refines,
                "dof": s.dof_spec if isinstance(s.dof_spec, int) else None,
                "entities": [
                    {
                        "name": e.name,
                        "fields": [[f.name, _field_ty(f)] for f in e.fields],
                        "invariants": _names(e.invariants),
                        "uniques": [list(u.fields) for u in e.uniques],
                        "indexes": [list(i.fields) for i in e.indexes],
                        "transitions": [t.field_name for t in e.transitions],
                    }
                    for e in s.entities
                ],
                "records": [{"name": r.name, "fields": [[f.name, _field_ty(f)] for f in r.fields]} for r in s.records],
                "adts": _names(s.adts),
                "refinements": _names(s.refinements),
                "stores": [[st.name, st.kind, list(st.entities)] for st in s.stores],
                "principals": _names(s.principals),
                "policies": _names(s.policies),
                "relations": _names(s.relations),
                "defs": _names(s.defs),
                "queries": _names(s.queries),
                "contracts": [
                    {"name": c.name, "params": _params(c.params), "guarantees": list(c.guarantees)}
                    for c in s.contracts
                ],
                "abstract_contracts": _names(s.abstract_contracts),
                "workflows": _names(s.workflows),
                "views": sorted(_names(s.views) + _names(s.surfaces)),
                "fabrics": sorted(_names(s.fabric_decls)),
                "forges": sorted(_names(s.forge_joints)),
            }
        )
    return {
        "schema": SCHEMA,
        "imports": list(prog.imports),
        "transitions": _names(prog.transitions),
        "systems": systems,
    }


def rust_summary(path: Path, native_bin: Path = NATIVE_BIN) -> Tuple[Optional[Dict[str, Any]], str]:
    try:
        proc = subprocess.run(
            [str(native_bin), "parse", str(path), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=NATIVE_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return None, f"TIMEOUT native parser did not finish in {NATIVE_TIMEOUT_S}s"
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None, (proc.stderr or proc.stdout).strip()
    if "error" in data:
        err = data["error"]
        return None, f"{err.get('code')} {err.get('line')}:{err.get('col')} {err.get('message')}"
    return data, ""


def diff_paths(a: Any, b: Any, path: str = "$") -> List[str]:
    """First-level-useful structural diff: JSON paths where the two summaries disagree."""
    if isinstance(a, dict) and isinstance(b, dict):
        out: List[str] = []
        for k in sorted(set(a) | set(b)):
            out += diff_paths(a.get(k), b.get(k), f"{path}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b) and all(isinstance(x, dict) for x in a + b):
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += diff_paths(x, y, f"{path}[{i}]")
        return out
    return [] if a == b else [path]


def compare_file(path: Path, native_bin: Path = NATIVE_BIN) -> Dict[str, Any]:
    source = path.read_text(encoding="utf-8")
    try:
        py = python_summary(source)
    except Exception as exc:  # noqa: BLE001 - report, do not crash the sweep
        return {"status": STATUS_PYTHON_PARSE_ERROR, "detail": f"{type(exc).__name__}: {exc}"}
    rs, err = rust_summary(path, native_bin)
    if rs is None:
        return {"status": STATUS_RUST_PARSE_ERROR, "detail": err}
    diffs = diff_paths(py, rs)
    if diffs:
        return {"status": STATUS_MISMATCH, "detail": ", ".join(diffs)}
    return {"status": STATUS_MATCH, "detail": ""}


def example_files() -> List[Path]:
    return sorted((ROOT / "examples").rglob("*.lx"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--bin", type=Path, default=NATIVE_BIN)
    args = ap.parse_args()
    rows = {p.relative_to(ROOT).as_posix(): compare_file(p, args.bin) for p in example_files()}
    if args.json:
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0
    counts: Dict[str, int] = {}
    for rel, r in rows.items():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        print(f"{r['status']:<20} {rel}  {r['detail'][:140]}")
    print("\n" + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
