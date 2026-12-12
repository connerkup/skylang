#!/usr/bin/env python3
"""Build frozen module closed-loop driver LXB (C1w/C1x).

Host-compiles parse_module_core + y0_codegen + C1x baked_pack_base main once.
Runtime attaches static_data = entry_fid || char-words || NUL (no scratch plants).

Prefer skylang-flex if local host is busy; compile itself is host CPU (not GPU).
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from skylang.clay.bootstrap.ir_builder import (  # noqa: E402
    _MODULE_DRIVER_LXB,
    _MODULE_DRIVER_META,
    compile_module_closed_loop_driver,
    module_closed_loop_driver_source_hashes,
)


def main() -> int:
    t0 = time.time()
    bc = compile_module_closed_loop_driver()
    raw = bc.to_bytes()
    pack_base = len(bc.instructions) * 4
    _MODULE_DRIVER_LXB.parent.mkdir(parents=True, exist_ok=True)
    _MODULE_DRIVER_LXB.write_bytes(raw)
    meta = {
        "module_closed_loop_driver": True,
        "c1x_baked_pack_base": True,
        "c1x_static_header": "entry_fid@0; chars@8",
        "n_insts": len(bc.instructions),
        "lxb_bytes": len(raw),
        "pack_base": pack_base,
        "sha256_lxb": hashlib.sha256(raw).hexdigest(),
        **module_closed_loop_driver_source_hashes(),
        "secs": round(time.time() - t0, 3),
    }
    _MODULE_DRIVER_META.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, indent=2))
    print(f"wrote {_MODULE_DRIVER_LXB}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
