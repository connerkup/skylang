"""Modal CPU: full y0_codegen clay_to_ir → host y0c meta-emit → run subject vs primary.

Heavy: ~100k+ host bytecode insns, tens of millions of VM steps. Do not run on a
low-memory local host.
"""
from __future__ import annotations

from pathlib import Path

import modal

app = modal.App("skylang-codegen-self-apply")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("lark[interegular]", "z3-solver")
    .add_local_dir(str(Path(__file__).resolve().parents[1]), remote_path="/root/skylang")
)

# Module: entry Call3(add3, 10, 20, 12) where add3 = (Arg0+Arg1)+Arg2.
_WITNESS = (
    "M(1, Fcons(F(0, 3, Add(Add(Arg(0), Arg(1)), Arg(2))), "
    "Fcons(F(1, 0, Call3(0, Num(10), Num(20), Num(12))), Fnil())))"
)


@app.function(image=image, cpu=16.0, memory=32768, timeout=1800)
def codegen_self_apply_add() -> dict:
    import sys
    import time
    from pathlib import Path

    sys.path.insert(0, "/root/skylang/src")
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor
    from skylang.clay.bootstrap.ir_builder import (
        emit_words_via_y0c,
        run_lxb_collect_stdout,
        words_to_lxb,
    )

    root = Path("/root/skylang")
    src = (root / "bootstrap/y0/y0_codegen.ly").read_text(encoding="utf-8")
    src += f"""
fn main() {{
  let _i = native_init()
  let p = {_WITNESS}
  let _r = compile_prog(p)
  return 0
}}
"""
    t0 = time.time()
    ctor = clay_to_ir_ctor(src)
    t_ir = time.time() - t0
    t0 = time.time()
    subject = emit_words_via_y0c(ctor, path=root / "bootstrap/y0/y0_codegen.ly")
    t_emit = time.time() - t0
    out = {
        "ctor_chars": len(ctor),
        "subject_words": len(subject),
        "headroom_int16": 32768 - len(subject),
        "secs_ir": round(t_ir, 2),
        "secs_emit": round(t_emit, 2),
    }
    if len(subject) >= 32768:
        out["match"] = False
        out["error"] = "CALL-PC overflow: subject words >= 32768"
        return out
    t0 = time.time()
    try:
        got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    except Exception as e:
        out["match"] = False
        out["error"] = f"{type(e).__name__}: {e}"
        out["secs_run"] = round(time.time() - t0, 2)
        return out
    t_run = time.time() - t0
    expect = emit_words_via_y0c(
        _WITNESS, path=root / "bootstrap/y0/y0_codegen.ly"
    )
    match = got == expect or got == expect + [0]
    out.update(
        {
            "match": match,
            "got_n": len(got),
            "expect_n": len(expect),
            "secs_run": round(t_run, 2),
        }
    )
    if not match:
        out["got"] = got
        out["expect"] = expect
    return out


@app.local_entrypoint()
def main() -> None:
    print("Spawning Modal codegen self-apply (Call3 module)...")
    result = codegen_self_apply_add.remote()
    print(result)
    if not result.get("match"):
        raise SystemExit(1)
    print("OK: codegen self-apply matches primary Call3 module dump")
