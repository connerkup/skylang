"""Forge-in-Y thin ladder (Z0/Z1/Z1b/Z2/Z3/Z4/Z5) — planted Z IR + host differentials.

Z0: declared subset fixture + sealed host lower_z_to_y oracle.
Z1: z_lower.ly walks planted IR tags; sealed words match host body shape.
Z1b: region body kind → heap_ptr/heap_reset markers.
Z2: PatchEngine weave of Z0 fixture evals 42.
Z3: z_parse.ly parses planted Z0 ASCII; sealed IR tags vs frozen dump (no host Lark).
Z4: Y parse_z_ir → z_lower join on planted ASCII; sealed lower words vs frozen dump
    (no host plant_z_ir_words / parse_z_source on witness path).
Z5: z_parse.ly parses planted z_subset_region.z ASCII; sealed IR tags vs frozen dump
    (no host Lark on witness path).

Honesty: Z3/Z4/Z5 witness paths avoid host Lark / host IR plant; host still stages ASCII/drivers.
Not full Forge / not zero-Python.
"""

from __future__ import annotations

import json
from pathlib import Path

from skylang.clay.bootstrap.ir_builder import (
    Y0_PARSE_SCRATCH,
    compile_to_bytecode,
    load_z4_in_y_words,
    load_z_in_y_words,
    parse_clay,
    run_y0_self_host_module_pipeline_eval,
)
from skylang.loom.lowering.patch_engine import PatchEngine
from skylang.forge.lowering.z_to_y import lower_z_to_y
from skylang.forge.parser import parse_z_source
from skylang.clay.vm import VirtualMachine

ROOT = Path(__file__).resolve().parents[1]
Z_ADD = ROOT / "bootstrap" / "y0" / "z_subset_add.z"
Z_REGION = ROOT / "bootstrap" / "y0" / "z_subset_region.z"
Z_LOWER = ROOT / "bootstrap" / "y0" / "z_lower.ly"
Z0_ORACLE = ROOT / "bootstrap" / "y0" / "z0_host_oracle.json"
Z3_SEALED_IR = ROOT / "bootstrap" / "y0" / "z3_sealed_ir_words.json"
Z4_SEALED_LOWER = ROOT / "bootstrap" / "y0" / "z4_sealed_lower_words.json"
Z5_SEALED_IR = ROOT / "bootstrap" / "y0" / "z5_sealed_ir_words.json"

# Planted Z IR lives at scratch()+7000 (see z_lower.ly); scratch == Y0_PARSE_SCRATCH.
Z_IR_OFF = 7000


def plant_z_ir_words(vm: VirtualMachine, words: list[int]) -> None:
    base = Y0_PARSE_SCRATCH + Z_IR_OFF
    for i, w in enumerate(words):
        vm.write_i64(base + i * 8, int(w))


def host_lower_add_oracle() -> dict:
    z_src = Z_ADD.read_text(encoding="utf-8")
    ly = lower_z_to_y(parse_z_source(z_src))
    return {
        "fixture": "z_subset_add.z",
        "declared_subset": "module + pub fn 2-param return a+b (no region/MMIO/asm)",
        "lowered_y": ly.strip() + "\n",
        "expects": {
            "fn_header": "fn f1(a0, a1)",
            "body": "(a0 + a1)",
        },
    }


def z_ir_for_add() -> list[int]:
    # magic, n_fns, kind=1, n_params=2, body_kind=1
    return [12001, 1, 1, 2, 1]


def z_ir_for_region() -> list[int]:
    # magic, n_fns, kind=1, n_params=0, body_kind=2
    return [12001, 1, 1, 0, 2]


def expected_z1_add_words() -> list[int]:
    return [12002, 1, 1, 2, 1]


def expected_z1b_region_words() -> list[int]:
    return [12002, 1, 1, 0, 2, 42, 43]


def run_z_parse(z_text: str) -> list[int]:
    return load_z_in_y_words(z_text, "parse_z_ir()")


def run_z4_parse_then_lower(z_text: str) -> list[int]:
    return load_z4_in_y_words(z_text, "parse_z_then_lower()")


def _load_z3_frozen_sealed_ir() -> list[int]:
    data = json.loads(Z3_SEALED_IR.read_text(encoding="utf-8"))
    words = data["sealed_ir_words"]
    assert isinstance(words, list)
    return [int(w) for w in words]


def _load_z4_frozen_sealed_lower() -> list[int]:
    data = json.loads(Z4_SEALED_LOWER.read_text(encoding="utf-8"))
    words = data["sealed_lower_words"]
    assert isinstance(words, list)
    return [int(w) for w in words]


def _load_z5_frozen_sealed_ir() -> list[int]:
    data = json.loads(Z5_SEALED_IR.read_text(encoding="utf-8"))
    words = data["sealed_ir_words"]
    assert isinstance(words, list)
    return [int(w) for w in words]


def run_z_lower(planted: list[int]) -> list[int]:
    src = Z_LOWER.read_text(encoding="utf-8") + """

fn main() {
  let n = z_lower_planted()
  return n
}
"""
    clay = parse_clay(src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    plant_z_ir_words(vm, planted)
    vm.run(max_steps=5_000_000)
    return [int(x) for x in vm.stdout]


def test_z0_declared_subset_host_oracle():
    """Z0: seal declared subset + host lower_z_to_y oracle."""
    oracle = host_lower_add_oracle()
    ly = oracle["lowered_y"]
    assert "fn f1(a0, a1)" in ly
    assert "(a0 + a1)" in ly
    if Z0_ORACLE.is_file():
        frozen = json.loads(Z0_ORACLE.read_text(encoding="utf-8"))
        assert frozen["lowered_y"] == ly
    else:
        Z0_ORACLE.write_text(json.dumps(oracle, indent=2) + "\n", encoding="utf-8")


def test_z1_y_lowerer_matches_host():
    """Z1: Y lowerer over planted Z IR tags matches sealed add shape."""
    z_src = Z_ADD.read_text(encoding="utf-8")
    ly = lower_z_to_y(parse_z_source(z_src))
    assert "fn f1(a0, a1)" in ly
    assert "(a0 + a1)" in ly
    got = run_z_lower(z_ir_for_add())
    assert got == expected_z1_add_words(), f"Z1: Y {got!r} != {expected_z1_add_words()!r}"


def test_z1b_region_lowerer_matches_host():
    """Z1b: region body kind emits heap_ptr/heap_reset markers vs host."""
    z_src = Z_REGION.read_text(encoding="utf-8")
    ly = lower_z_to_y(parse_z_source(z_src))
    assert "heap_ptr()" in ly
    assert "heap_reset(_region_checkpoint_Frame)" in ly
    got = run_z_lower(z_ir_for_region())
    assert got == expected_z1b_region_words(), f"Z1b: Y {got!r} != {expected_z1b_region_words()!r}"


def test_z2_patch_weave_eval42():
    """Z2: PatchEngine weave of Z0 fixture into base_ly evals 42."""
    patch_engine = PatchEngine()
    patch_engine.add_patch("z", Z_ADD.read_text(encoding="utf-8"))
    base_ly = "fn f0() { return f1(20, 22) }"
    weaved = patch_engine.weave_into_code(base_ly, "z")
    assert "fn f1(a0, a1)" in weaved
    res = run_y0_self_host_module_pipeline_eval(weaved, entry_fid=0)
    assert res == 42


def test_z3_z_text_parse_in_y_matches_host_ir():
    """Z3: Y parse_z_ir vs frozen sealed word dump — no host Lark witness."""
    z_text = Z_ADD.read_text(encoding="utf-8")
    expect = _load_z3_frozen_sealed_ir()
    got = run_z_parse(z_text)
    assert got == expect, f"Z3 sealed IR: Y {got!r} != frozen {expect!r}"


def test_z4_parse_then_lower_matches_z1():
    """Z4: Y parse→lower join vs frozen dump — no host IR plant witness."""
    z_text = Z_ADD.read_text(encoding="utf-8")
    expect = _load_z4_frozen_sealed_lower()
    got = run_z4_parse_then_lower(z_text)
    assert got == expect, f"Z4 sealed lower: Y {got!r} != frozen {expect!r}"
    assert got == expected_z1_add_words()


def test_z5_region_text_parse_in_y_matches_host_ir():
    """Z5: Y parse_z_ir on region fixture vs frozen dump — no host Lark witness."""
    z_text = Z_REGION.read_text(encoding="utf-8")
    expect = _load_z5_frozen_sealed_ir()
    got = run_z_parse(z_text)
    assert got == expect, f"Z5 sealed IR: Y {got!r} != frozen {expect!r}"
    assert got == z_ir_for_region()
