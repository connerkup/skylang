#!/usr/bin/env python3
"""v1.3-4b proof parity harness: Python E3 kernel (`--no-z3`) vs native `skylang-native check`.

For every `examples/**/*.lx`, both provers report one outcome per obligation, keyed by
`(contract, entity, invariant)` with value `(status, proof_tier)`:

- status `unsat` = proved, `sat` = refuted, `needs_z3` = beyond the E3 kernel.
- Python: `compile_source(..., no_z3=True)` -> `CompileResult.verify.obligations`.
- Rust: `skylang-native check <file> --json` -> `obligations` (`constructive.rs`).

The interesting disagreements are, in order of severity:
1. `rust_only_proved`: native proves what Python does not (possible native unsoundness).
2. `python_only_proved`: Python proves what native does not (native precision gap).
3. key-set differences: obligations one side generates and the other does not.

Multi-file projects with `import` are resolved on both sides (`compile_project` on
Python, `skylang-native check` on Rust via `skylang_core::project`); cross-module
obligations now participate in per-obligation comparison (`v1.3-5`).

Usage:
    python tooling/proof_parity.py            # per-file table + totals
    python tooling/proof_parity.py --json     # machine-readable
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
sys.path.insert(0, str(ROOT / "tooling"))

from frontend_parity import NATIVE_BIN, NATIVE_TIMEOUT_S, example_files  # noqa: E402

Key = Tuple[str, str, str]
Outcome = Tuple[str, str]

PROVED = "unsat"


def python_obligations(path: Path) -> Tuple[Optional[Dict[Key, Outcome]], str]:
    from skylang.loom.compile import compile_source
    from skylang.project import compile_project

    has_imports = any(
        line.lstrip().startswith("import ")
        for line in path.read_text(encoding="utf-8").splitlines()
    )
    try:
        if has_imports:
            res, _ = compile_project(
                path,
                run_surfaces=False,
                use_cache=False,
                no_z3=True,
            )
        else:
            res = compile_source(
                path.read_text(encoding="utf-8"),
                source_dir=path.parent,
                run_surfaces=False,
                use_cache=False,
                no_z3=True,
            )
    except Exception as exc:  # noqa: BLE001 - a crash is a reportable outcome, not a harness failure
        return None, f"{type(exc).__name__}: {exc}"
    # `_halted_result` returns an empty VerifyReport when resolution/lowering halts, so an
    # empty obligation list there means "never verified", not "nothing to prove".
    if res.verify is None or "halted" in (res.verify.notes or ""):
        codes = sorted({str(d.get("code")) for d in res.diagnostics})
        return None, f"halted before verification ({', '.join(codes)})"
    return {(o.contract, o.entity, o.invariant): (o.status, o.proof_tier) for o in res.verify.obligations}, ""


def rust_obligations(path: Path, native_bin: Path = NATIVE_BIN) -> Tuple[Optional[Dict[Key, Outcome]], str]:
    try:
        proc = subprocess.run(
            [str(native_bin), "check", str(path), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=NATIVE_TIMEOUT_S,
        )
        data = json.loads(proc.stdout)
    except subprocess.TimeoutExpired:
        return None, "TIMEOUT"
    except json.JSONDecodeError:
        return None, (proc.stderr or proc.stdout).strip()[:200]
    if "obligations" not in data:
        codes = sorted({str(d.get("code")) for d in data.get("diagnostics", [])})
        return None, f"no obligations ({', '.join(codes)})"
    return {(o["contract"], o["entity"], o["invariant"]): (o["status"], o["proof_tier"]) for o in data["obligations"]}, ""


def compare(py: Dict[Key, Outcome], rs: Dict[Key, Outcome]) -> Dict[str, List[str]]:
    def fmt(k: Key) -> str:
        return "/".join(k)

    shared = sorted(set(py) & set(rs))
    out: Dict[str, List[str]] = {
        "agree": [fmt(k) for k in shared if py[k] == rs[k]],
        "rust_only_proved": [fmt(k) for k in shared if rs[k][0] == PROVED and py[k][0] != PROVED],
        "python_only_proved": [fmt(k) for k in shared if py[k][0] == PROVED and rs[k][0] != PROVED],
        "other_status_diff": [
            f"{fmt(k)} py={py[k][0]} rs={rs[k][0]}"
            for k in shared
            if py[k] != rs[k] and PROVED not in (py[k][0], rs[k][0])
        ],
        "python_only_keys": [fmt(k) for k in sorted(set(py) - set(rs))],
        "rust_only_keys": [fmt(k) for k in sorted(set(rs) - set(py))],
    }
    return out


def compare_file(path: Path, native_bin: Path = NATIVE_BIN) -> Dict[str, Any]:
    has_imports = any(line.lstrip().startswith("import ") for line in path.read_text(encoding="utf-8").splitlines())
    py, py_err = python_obligations(path)
    rs, rs_err = rust_obligations(path, native_bin)
    row: Dict[str, Any] = {"imports": has_imports, "python_error": py_err, "rust_error": rs_err}
    if py is None or rs is None:
        row["status"] = "incomparable"
        return row
    row.update(compare(py, rs))
    row["status"] = "agree" if all(not row[k] for k in row if k not in ("agree", "imports", "python_error", "rust_error", "status")) else "differ"
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--bin", type=Path, default=NATIVE_BIN)
    args = ap.parse_args()
    rows = {p.relative_to(ROOT).as_posix(): compare_file(p, args.bin) for p in example_files()}
    if args.json:
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0
    totals: Dict[str, int] = {}
    for rel, r in rows.items():
        tag = " [imports]" if r["imports"] else ""
        if r["status"] == "incomparable":
            print(f"incomparable  {rel}{tag}  py: {r['python_error'] or 'ok'} | rs: {r['rust_error'] or 'ok'}")
            totals["incomparable_files"] = totals.get("incomparable_files", 0) + 1
            continue
        counts = {k: len(r[k]) for k in ("agree", "rust_only_proved", "python_only_proved", "other_status_diff", "python_only_keys", "rust_only_keys")}
        for k, v in counts.items():
            totals[k] = totals.get(k, 0) + v
        print(f"{r['status']:<13} {rel}{tag}  " + " ".join(f"{k}={v}" for k, v in counts.items() if v))
        for k in ("rust_only_proved", "python_only_proved", "other_status_diff"):
            for item in r[k]:
                print(f"    {k}: {item}")
    print("\nTOTAL " + "  ".join(f"{k}={v}" for k, v in sorted(totals.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
