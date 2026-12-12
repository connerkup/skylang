"""Modal CPU escape hatch: plant-driver S0(IR(S0)).

Prefer flex local: ``python tooling/build_codegen_fixed_point_local.py``.
Day-to-day corridor: ``test_call3_corridor_s0_ir_s0_fixed_point``.
Seal artifact: ``bootstrap/y0/artifacts/fixed_point_meta.json``.
"""
from __future__ import annotations

from pathlib import Path

import modal

app = modal.App("skylang-codegen-fixed-point")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("lark[interegular]", "z3-solver")
    .add_local_dir(str(Path(__file__).resolve().parents[1]), remote_path="/root/skylang")
)


@app.function(image=image, cpu=16.0, memory=32768, timeout=1800)
def plant_driver_fixed_point() -> dict:
    import sys
    import time
    from pathlib import Path

    sys.path.insert(0, "/root/skylang/src")
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor
    from skylang.clay.bootstrap.ir_builder import (
        emit_words_via_y0c,
        plant_driver_source,
        run_codegen_plant_seed_on_ctor,
    )

    root = Path("/root/skylang")
    codegen = root / "bootstrap/y0/y0_codegen.ly"
    t0 = time.time()
    ctor = clay_to_ir_ctor(plant_driver_source())
    t_ir = time.time() - t0
    t0 = time.time()
    s0 = emit_words_via_y0c(ctor, path=codegen)
    t_s0 = time.time() - t0
    out = {
        "ctor_chars": len(ctor),
        "s0_words": len(s0),
        "headroom_int16": 32768 - len(s0),
        "secs_ir": round(t_ir, 2),
        "secs_s0": round(t_s0, 2),
    }
    if len(s0) >= 32768:
        out["match"] = False
        out["error"] = "CALL-PC overflow on S0"
        return out
    t0 = time.time()
    try:
        s1 = run_codegen_plant_seed_on_ctor(ctor, max_steps=400_000_000)
    except Exception as e:
        out["match"] = False
        out["error"] = f"{type(e).__name__}: {e}"
        out["secs_s1"] = round(time.time() - t0, 2)
        return out
    t_s1 = time.time() - t0
    match = s1 == s0 or s1 == s0 + [0]
    out.update(
        {
            "match": match,
            "s1_words": len(s1),
            "secs_s1": round(t_s1, 2),
            "ok": match,
        }
    )
    if not match:
        out["s0_head"] = s0[:8]
        out["s1_head"] = s1[:8]
    return out


@app.local_entrypoint()
def main() -> None:
    print("Spawning Modal plant-driver S0(IR(S0)) fixed-point...")
    result = plant_driver_fixed_point.remote()
    print(result)
    if not result.get("match"):
        raise SystemExit(1)
    print("OK: plant-driver S1 == S0")
