"""Modal CPU: build frozen y0_codegen seed LXB artifacts (Call3 + plant-IR).

Heavy emit — do not run on a low-memory local host.
Writes under bootstrap/y0/artifacts/ on the local machine via returned bytes.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import modal

app = modal.App("skylang-codegen-seed")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("lark[interegular]", "z3-solver")
    .add_local_dir(str(Path(__file__).resolve().parents[1]), remote_path="/root/skylang")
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


@app.function(image=image, cpu=16.0, memory=32768, timeout=1800)
def build_seeds() -> dict:
    import sys
    import time
    from pathlib import Path as P

    sys.path.insert(0, "/root/skylang/src")
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor
    from skylang.clay.bootstrap.ir_builder import (
        emit_words_via_y0c,
        run_lxb_collect_stdout,
        words_to_lxb,
    )

    root = P("/root/skylang")
    core = (root / "bootstrap/y0/y0_codegen.ly").read_text(encoding="utf-8")
    codegen = root / "bootstrap/y0/y0_codegen.ly"
    out: dict = {}

    def build_one(name: str, main_src: str, *, run_check: bool) -> dict:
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
        }
        if len(subject) >= 32768:
            info["ok"] = False
            info["error"] = "CALL-PC overflow"
            return info
        lxb = words_to_lxb(subject)
        info["lxb_b64"] = base64.b64encode(lxb).decode("ascii")
        info["sha256"] = hashlib.sha256(lxb).hexdigest()
        info["lxb_bytes"] = len(lxb)
        if run_check:
            t0 = time.time()
            got = run_lxb_collect_stdout(lxb, max_steps=50_000_000)
            expect = emit_words_via_y0c(CALL3_WITNESS, path=codegen)
            info["secs_run"] = round(time.time() - t0, 2)
            info["match"] = got == expect or got == expect + [0]
            info["got_n"] = len(got)
            info["expect_n"] = len(expect)
            info["ok"] = bool(info["match"])
            if not info["match"]:
                info["got"] = got
                info["expect"] = expect
        else:
            info["ok"] = True
        return info

    out["call3"] = build_one("y0c_codegen_call3", _CALL3_MAIN, run_check=True)
    out["plant"] = build_one("y0c_codegen_plant", _PLANT_MAIN, run_check=False)
    out["ok"] = bool(out["call3"].get("ok") and out["plant"].get("ok"))
    return out


@app.local_entrypoint()
def main() -> None:
    print("Spawning Modal codegen seed build (Call3 + plant)...")
    result = build_seeds.remote()
    root = Path(__file__).resolve().parents[1]
    art = root / "bootstrap" / "y0" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    meta = {"ok": result.get("ok")}
    for key, fname in (("call3", "y0c_codegen_call3.lxb"), ("plant", "y0c_codegen_plant.lxb")):
        info = result[key]
        meta[key] = {k: v for k, v in info.items() if k != "lxb_b64"}
        if not info.get("ok"):
            print(info)
            raise SystemExit(1)
        raw = base64.b64decode(info["lxb_b64"])
        path = art / fname
        path.write_bytes(raw)
        side = art / (fname + ".json")
        side.write_text(json.dumps(meta[key], indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {path} ({len(raw)} bytes, sha256={info['sha256'][:16]}…)")
    (art / "README.md").write_text(
        "# Frozen y0_codegen seeds\n\n"
        "- `y0c_codegen_call3.lxb` — dual-surface Call3 witness baked in `main`.\n"
        "- `y0c_codegen_plant.lxb` — `compile_planted()`; host plants Prog at `plant_slot()`.\n\n"
        "Build (Modal): `modal run tooling/modal_build_codegen_seed.py`\n"
        "Host still **builds** these; pytest **runs** them without re-`clay_to_ir` of codegen.\n",
        encoding="utf-8",
    )
    (art / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    if not result.get("ok"):
        raise SystemExit(1)
    print("OK: codegen seeds written")
