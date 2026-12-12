#!/usr/bin/env python3
"""Local plant-driver S0(IR(S0)) — plant seed compiles IR-of-itself.

Same logic as tooling/modal_codegen_fixed_point.py, without Modal.
Prefer skylang-flex sized up; do not run on a busy local host baseline.

Writes bootstrap/y0/artifacts/fixed_point_meta.json only from a real run.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor  # noqa: E402
from skylang.clay.bootstrap.ir_builder import (  # noqa: E402
    emit_words_via_y0c,
    plant_driver_source,
    run_codegen_plant_seed_on_ctor,
)


def plant_driver_fixed_point() -> dict:
    codegen = ROOT / "bootstrap/y0/y0_codegen.ly"
    meta_path = ROOT / "bootstrap/y0/artifacts/meta.json"
    seed_meta = {}
    if meta_path.is_file():
        seed_meta = json.loads(meta_path.read_text(encoding="utf-8"))

    print("clay_to_ir(plant_driver_source)...", flush=True)
    t0 = time.time()
    ctor = clay_to_ir_ctor(plant_driver_source())
    t_ir = time.time() - t0
    print(f"  ctor_chars={len(ctor)} secs_ir={t_ir:.2f}", flush=True)

    print("emit_words_via_y0c → S0...", flush=True)
    t0 = time.time()
    s0 = emit_words_via_y0c(ctor, path=codegen)
    t_s0 = time.time() - t0
    out: dict = {
        "fixed_point_plant_driver": False,
        "builder": "local",
        "ctor_chars": len(ctor),
        "s0_words": len(s0),
        "headroom_int16": 32768 - len(s0),
        "secs_ir": round(t_ir, 2),
        "secs_s0": round(t_s0, 2),
        "call3_headroom": (seed_meta.get("call3") or {}).get("headroom_int16"),
        "plant_headroom": (seed_meta.get("plant") or {}).get("headroom_int16"),
        "native_base": 500000,
    }
    print(
        f"  s0_words={out['s0_words']} headroom={out['headroom_int16']} "
        f"secs_s0={out['secs_s0']}",
        flush=True,
    )
    if len(s0) >= 32768:
        out["match"] = False
        out["ok"] = False
        out["error"] = "CALL-PC overflow on S0"
        return out

    print("run_codegen_plant_seed_on_ctor → S1...", flush=True)
    t0 = time.time()
    try:
        s1 = run_codegen_plant_seed_on_ctor(ctor, max_steps=400_000_000)
    except Exception as e:
        out["match"] = False
        out["ok"] = False
        out["error"] = f"{type(e).__name__}: {e}"
        out["secs_s1"] = round(time.time() - t0, 2)
        print(f"  S1 FAILED: {out['error']} secs={out['secs_s1']}", flush=True)
        return out
    t_s1 = time.time() - t0
    match = s1 == s0 or s1 == s0 + [0]
    out.update(
        {
            "match": match,
            "s1_words": len(s1),
            "secs_s1": round(t_s1, 2),
            "ok": match,
            "fixed_point_plant_driver": match,
        }
    )
    print(
        f"  s1_words={out['s1_words']} match={match} secs_s1={out['secs_s1']}",
        flush=True,
    )
    if not match:
        out["s0_head"] = s0[:8]
        out["s1_head"] = s1[:8]
    return out


def main() -> int:
    art = ROOT / "bootstrap" / "y0" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    result = plant_driver_fixed_point()
    meta_path = art / "fixed_point_meta.json"
    meta_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {meta_path}", flush=True)
    print(json.dumps(result, indent=2), flush=True)
    if not result.get("match"):
        return 1
    print("OK: plant-driver S1 == S0", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
