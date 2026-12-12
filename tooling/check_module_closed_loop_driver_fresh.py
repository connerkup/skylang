#!/usr/bin/env python3
"""Fail-closed freshness gate for y0c_module_closed_loop.lxb (P2a).

Exit 0 when sealed meta matches live bootstrap sources + on-disk LXB.
Exit 1 with rebuild hint when drift is detected.

CI / flex one-liner (check only)::

  python tooling/check_module_closed_loop_driver_fresh.py

Rebuild after drift::

  python tooling/build_module_closed_loop_driver.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from skylang.clay.bootstrap.ir_builder import (  # noqa: E402
    module_closed_loop_driver_freshness_mismatches,
)

_REBUILD = "python tooling/build_module_closed_loop_driver.py"


def main() -> int:
    mismatches = module_closed_loop_driver_freshness_mismatches()
    if not mismatches:
        print("module closed-loop driver fresh")
        return 0
    print("module closed-loop driver STALE — rebuild required:", file=sys.stderr)
    print(f"  {_REBUILD}", file=sys.stderr)
    for line in mismatches:
        print(f"  {line}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
