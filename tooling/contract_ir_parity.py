#!/usr/bin/env python3
"""E3 v2 source binding: the Python and Rust front ends must emit byte-identical contract IR.

    python tooling/contract_ir_parity.py      # one line per example, first difference shown
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, NATIVE_TIMEOUT_S, example_files  # noqa: E402


def python_ir(path: Path) -> str:
    from skylang.loom.ir.contract_ir import canonical_json, contract_ir
    from skylang.loom.parser import parse_source
    from skylang.loom.semantics.ergonomics import desugar_ergonomics

    prog = parse_source(path.read_text(encoding="utf-8"))
    desugar_ergonomics(prog)
    ir = contract_ir(prog)
    return "null" if ir is None else canonical_json(ir)


def rust_ir(path: Path, native_bin: Path = NATIVE_BIN) -> str:
    proc = subprocess.run(
        [str(native_bin), "parse", str(path), "--json", "--ir"],
        capture_output=True, text=True, encoding="utf-8", timeout=NATIVE_TIMEOUT_S,
    )
    return proc.stdout.strip()


def python_project_ir(path: Path) -> str:
    from skylang.loom.ir.contract_ir import canonical_json, contract_ir
    from skylang.loom.semantics.ergonomics import desugar_ergonomics
    from skylang.project import load_project

    lp = load_project(path)
    desugar_ergonomics(lp.program)
    ir = contract_ir(lp.program)
    return "null" if ir is None else canonical_json(ir)


def rust_project_ir(path: Path, native_bin: Path = NATIVE_BIN) -> str:
    proc = subprocess.run(
        [str(native_bin), "parse", str(path), "--project", "--json", "--ir"],
        capture_output=True, text=True, encoding="utf-8", timeout=NATIVE_TIMEOUT_S,
    )
    return proc.stdout.strip()


def first_diff(a: Any, b: Any, path: str = "$") -> Tuple[str, Any, Any]:
    if type(a) is not type(b):
        return path, a, b
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                return first_diff(a.get(k), b.get(k), f"{path}.{k}")
    if isinstance(a, list):
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return first_diff(x, y, f"{path}[{i}]")
        if len(a) != len(b):
            return f"{path}(len)", len(a), len(b)
    return path, a, b


def compare_ir_pair(py: str, rs: str) -> Dict[str, Any]:
    if py == rs:
        return {"status": "identical"}
    try:
        where, a, b = first_diff(json.loads(py), json.loads(rs))
    except json.JSONDecodeError:
        where, a, b = "$", py[:120], rs[:120]
    return {"status": "differ", "path": where, "python": a, "rust": b}


def compare_file(path: Path, native_bin: Path = NATIVE_BIN) -> Dict[str, Any]:
    return compare_ir_pair(python_ir(path), rust_ir(path, native_bin))


def compare_project(path: Path, native_bin: Path = NATIVE_BIN) -> Dict[str, Any]:
    return compare_ir_pair(python_project_ir(path), rust_project_ir(path, native_bin))


def main() -> int:
    same = 0
    for p in example_files():
        r = compare_file(p)
        rel = p.relative_to(ROOT).as_posix()
        if r["status"] == "identical":
            same += 1
            print(f"identical  {rel}")
        else:
            print(f"differ     {rel}  at {r['path']}\n    py: {json.dumps(r['python'])[:200]}\n    rs: {json.dumps(r['rust'])[:200]}")
    print(f"\n{same} identical")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
