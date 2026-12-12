"""M6g-B thin slice: clay_to_ir + differential vs primary y0_codegen (Num/Add/Sub)."""

from __future__ import annotations

from pathlib import Path

import pytest

from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor
from skylang.clay.bootstrap.ir_builder import (
    compile_expr_ctor_to_lxb,
    emit_words_via_y0c,
    run_clay_collect_stdout,
    run_lxb_collect_stdout,
    words_to_lxb,
)

_SLICE_PATH = Path(__file__).resolve().parent / "m6g_thin_slice.ly"

FIXTURES = [
    ("Num(42)", "let e = Num(42)"),
    ("Add(Num(20), Num(22))", "let e = Add(Num(20), Num(22))"),
    ("Sub(Num(50), Num(8))", "let e = Sub(Num(50), Num(8))"),
    ("Add(Add(Num(1), Num(2)), Num(3))", "let e = Add(Add(Num(1), Num(2)), Num(3))"),
]


def _slice_driver(build_let: str) -> str:
    core = _SLICE_PATH.read_text(encoding="utf-8")
    return core + f"""

fn main() {{
  {build_let}
  let _r = compile_prog(e)
  return 0
}}
"""


def test_m6g_thin_slice_clay_to_ir_shape():
    driver = _slice_driver("let e = Add(Num(20), Num(22))")
    ctor = clay_to_ir_ctor(driver)
    assert "Peek(" in ctor
    assert "If(" in ctor
    assert "HAdd(" in ctor or "Add(" in ctor


@pytest.mark.parametrize("ctor,build", FIXTURES)
def test_m6g_thin_slice_host_matches_primary(ctor, build):
    got = run_clay_collect_stdout(_slice_driver(build))
    expect = emit_words_via_y0c(ctor)
    assert got == expect


@pytest.mark.parametrize("ctor,build", FIXTURES)
def test_m6g_thin_slice_self_apply(ctor, build):
    driver = _slice_driver(build)
    ir = clay_to_ir_ctor(driver)
    subject = emit_words_via_y0c(ir)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect
