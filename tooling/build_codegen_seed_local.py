#!/usr/bin/env python3
"""Build frozen y0_codegen seed LXB artifacts locally (Call3 + plant-IR).

Same logic as tooling/modal_build_codegen_seed.py, without Modal.
Prefer skylang-flex sized up; do not run on a busy local host baseline.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor  # noqa: E402
from skylang.clay.bootstrap.ir_builder import (  # noqa: E402
    emit_words_via_y0c,
    run_lxb_collect_stdout,
    words_to_lxb,
)

CALL3_WITNESS = (
    "M(1, Fcons(F(0, 3, Add(Add(Arg(0), Arg(1)), Arg(2))), "
    "Fcons(F(1, 0, Call3(0, Num(10), Num(20), Num(12))), Fnil())))"
)

_CALL3_MAIN = f"""
fn main() {{
  let _i = native_init()
  let p = {CALL3_WITNESS}
  let _r = compile_prog(p)
  return 0
}}
"""

_PLANT_MAIN = """
fn main() {
  let _r = compile_planted()
  return 0
}
"""


def build_one(name: str, main_src: str, *, run_check: bool) -> dict:
    codegen = ROOT / "bootstrap/y0/y0_codegen.ly"
    core = codegen.read_text(encoding="utf-8")
    src = core + "\n" + main_src
    t0 = time.time()
    ctor = clay_to_ir_ctor(src)
    t_ir = time.time() - t0
    t0 = time.time()
    subject = emit_words_via_y0c(ctor, path=codegen)
    t_emit = time.time() - t0
    info = {
        "name": name,
        "ctor_chars": len(ctor),
        "subject_words": len(subject),
        "headroom_int16": 32768 - len(subject),
        "secs_ir": round(t_ir, 2),
        "secs_emit": round(t_emit, 2),
        "builder": "local",
    }
    print(
        f"{name}: words={info['subject_words']} "
        f"headroom={info['headroom_int16']} "
        f"ir={info['secs_ir']}s emit={info['secs_emit']}s",
        flush=True,
    )
    if len(subject) >= 32768:
        info["ok"] = False
        info["error"] = "CALL-PC overflow"
        return info
    lxb = words_to_lxb(subject)
    info["sha256"] = hashlib.sha256(lxb).hexdigest()
    info["lxb_bytes"] = len(lxb)
    info["lxb"] = lxb
    if run_check:
        t0 = time.time()
        got = run_lxb_collect_stdout(lxb, max_steps=50_000_000)
        expect = emit_words_via_y0c(CALL3_WITNESS, path=codegen)
        info["secs_run"] = round(time.time() - t0, 2)
        info["match"] = got == expect or got == expect + [0]
        info["got_n"] = len(got)
        info["expect_n"] = len(expect)
        info["ok"] = bool(info["match"])
        print(f"{name}: run_check match={info['match']} secs={info['secs_run']}", flush=True)
        if not info["match"]:
            info["got"] = got
            info["expect"] = expect
    else:
        info["ok"] = True
    return info


def main() -> int:
    art = ROOT / "bootstrap" / "y0" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    call3 = build_one("y0c_codegen_call3", _CALL3_MAIN, run_check=True)
    plant = build_one("y0c_codegen_plant", _PLANT_MAIN, run_check=False)
    ok = bool(call3.get("ok") and plant.get("ok"))
    meta = {"ok": ok, "builder": "local"}
    for key, info, fname in (
        ("call3", call3, "y0c_codegen_call3.lxb"),
        ("plant", plant, "y0c_codegen_plant.lxb"),
    ):
        (art / fname).write_bytes(info["lxb"])
        side = {k: v for k, v in info.items() if k != "lxb"}
        meta[key] = side
        (art / (fname + ".json")).write_text(json.dumps(side, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {art / fname} ({info['lxb_bytes']} bytes)", flush=True)
    (art / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    readme = art / "README.md"
    c, p = meta["call3"], meta["plant"]
    readme.write_text(
        "# Frozen y0_codegen seeds\n\n"
        "- `y0c_codegen_call3.lxb` — dual-surface Call3 witness baked in `main`.\n"
        "- `y0c_codegen_plant.lxb` — `compile_planted()`; host plants Prog at `plant_slot()`.\n"
        "- `meta.json` — build stats (subject words / int16 headroom / sha256).\n\n"
        "Build (local / flex): `python tooling/build_codegen_seed_local.py`\n"
        "Build (Modal): `modal run tooling/modal_build_codegen_seed.py`\n"
        "Host still **builds** these; pytest **runs** them without re-`clay_to_ir` of codegen.\n\n"
        f"**{time.strftime('%Y-%m-%d')} frozen seeds (`meta.json`, local builder):** "
        f"Call3 **{c['subject_words']}** (+{c['headroom_int16']} headroom); "
        f"plant **{p['subject_words']}** (+{p['headroom_int16']}).\n"
        "Corridor S0(IR(S0)): `test_call3_corridor_s0_ir_s0_fixed_point`.\n",
        encoding="utf-8",
    )
    print(json.dumps({k: meta[k] for k in ("ok", "builder", "call3", "plant")}, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
