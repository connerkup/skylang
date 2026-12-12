"""E3 v2 charter budgets (docs/MOUTH_E_Z3_TCB.md, approved 2026-12-05).

Hard caps on the trusted checker, a frozen cap on its zero-dependency support code, and soft
(warning-only) caps on the provers. Code lines = non-blank, non-comment lines, excluding a
trailing Rust `#[cfg(test)]` module. Replaces the retired combined `kernel_e3/*.py < 900` cap.
"""

from __future__ import annotations

import ast
import re
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_KERNEL = ROOT / "src" / "skylang" / "kernel_e3"
E3_SRC = ROOT / "rust" / "crates" / "skylang-e3" / "src"
CORE_SRC = ROOT / "rust" / "crates" / "skylang-core" / "src"


def code_lines(path: Path) -> int:
    lines = path.read_text(encoding="utf-8").splitlines()
    if path.suffix == ".rs":
        for i, line in enumerate(lines):
            if line.strip() == "#[cfg(test)]":
                lines = lines[:i]
                break
        comment = re.compile(r"^\s*//")
    else:
        comment = re.compile(r"^\s*#")
    return sum(1 for line in lines if line.strip() and not comment.match(line))


HARD = {
    # 900 / 1,600 per charter amendment 2 (2026-12-10: overflow + interval binding & A/B/C2).
    "python checker": ([PY_KERNEL / "certificate.py"], 900),
    "rust checker": ([E3_SRC / "certificate.rs"], 1600),
    "rust checker support (frozen)": ([E3_SRC / "json.rs", E3_SRC / "rat.rs", E3_SRC / "sha256.rs"], 600),
}
SOFT = {
    "python prover": ([PY_KERNEL / "constructive.py"], 1000),
    "rust prover (constructive.rs)": ([CORE_SRC / "constructive.rs"], 1500),
    "rust prover (constructive/domain.rs)": ([CORE_SRC / "constructive" / "domain.rs"], 1500),
    "rust prover (constructive/predicates.rs)": ([CORE_SRC / "constructive" / "predicates.rs"], 1500),
}


def test_checker_hard_budgets():
    over = {}
    for name, (files, cap) in HARD.items():
        n = sum(code_lines(f) for f in files)
        if n > cap:
            over[name] = f"{n} > {cap}"
    assert not over, f"E3 v2 checker budget exceeded (reopening needs a new charter): {over}"


def test_prover_soft_budgets():
    for name, (files, cap) in SOFT.items():
        n = sum(code_lines(f) for f in files)
        if n > cap:
            warnings.warn(f"E3 v2 soft budget: {name} has {n} code lines (> {cap}); consider splitting")


def test_checker_support_is_the_only_rust_checker_code():
    # New checker logic must land in certificate.rs, where the hard cap applies.
    allowed = {"lib.rs", "certificate.rs", "json.rs", "rat.rs", "sha256.rs"}
    assert {p.name for p in E3_SRC.glob("*.rs")} == allowed


def test_kernel_e3_never_imports_z3():
    for p in sorted(PY_KERNEL.glob("*.py")):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"), filename=str(p))):
            if isinstance(node, ast.Import):
                assert all(not a.name.startswith("z3") for a in node.names), p
            elif isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("z3"), p
