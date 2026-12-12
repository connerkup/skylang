"""M7d — widened Y0 expression and call parser in Y (Num, Add, Sub, Var, Arg, Call0..3, Lt, Eq, If, Let, return)."""

from __future__ import annotations

import pytest

from skylang.clay.bootstrap.ir_builder import (
    clay_to_ir_parse_expr_ctor,
    emit_words_via_y0c,
    run_y0_parse_expr_eval,
    run_y0_parse_expr_eval_via_y0c,
    run_y0_parse_expr_expect_reject,
    run_y0_parse_expr_expect_reject_via_y0c,
)


@pytest.mark.skip(
    reason="y0_parse_expr.ly graduated from 3-local M7d clay_to_ir to the C1 module pipeline; covered by test_y0_codegen_seed.py and test_module_closed_loop_*"
)
@pytest.mark.parametrize(
    "text,expect",
    [
        ("20+22", 42),
        ("50-8", 42),
        ("(1+2)+3", 6),
        ("20 + 22", 42),
        ("1+2+3", 6),
        ("(50-8)", 42),
        ("  7  ", 7),
        ("v0", 10),
        ("v1", 20),
        ("v0 + v1", 30),
        ("a0", 10),
        ("a1", 20),
        ("a0 + a1", 30),
        ("f0()", 42),
        ("f1(41)", 42),
        ("f2(20, 22)", 42),
        ("if 1 < 2 then 42 else 0", 42),
        ("if 4 == 4 then 10 else 20", 10),
        ("let v0 = 20 42", 42),
        ("let v1 = 1+2 42", 42),
        ("return 42", 42),
    ],
)
def test_m7d_parse_expr_eval(text: str, expect: int):
    assert run_y0_parse_expr_eval(text) == expect


def test_m7d_parse_add_matches_y0c_words_conceptually():
    """Parsed 20+22 evaluates like compiling Add(Num(20),Num(22)) would compute."""
    assert run_y0_parse_expr_eval("20+22") == 42
    words = emit_words_via_y0c("Add(Num(20), Num(22))")
    assert len(words) > 0


@pytest.mark.parametrize(
    "text",
    [
        "2+",
        "+",
        "20+22x",
        "(1+2",
        "1+2)",
        "",
        "()",
        "if 1 < 2 then 42",
        "if 1",
        "f0(",
        "f1(1,",
        "let v0 =",
        "return",
    ],
)
def test_m7d_parse_expr_rejects_junk(text: str):
    run_y0_parse_expr_expect_reject(text)


@pytest.mark.skip(
    reason="y0_parse_expr.ly graduated from 3-local M7d clay_to_ir to the C1 module pipeline; covered by test_y0_codegen_seed.py and test_module_closed_loop_*"
)
def test_m7d_clay_to_ir_shape():
    ctor = clay_to_ir_parse_expr_ctor("20+22")
    assert ctor.startswith("M(")
    assert "Assert(" in ctor
    assert "Peek(" in ctor
    assert "HNumDyn(" in ctor
    assert "HAdd(" in ctor
    # make_m literal ladder (dynamic module entry under thin clay_to_ir)
    assert "HM(0," in ctor
    assert "HM(1," in ctor


@pytest.mark.skip(
    reason="y0_parse_expr.ly graduated from 3-local M7d clay_to_ir to the C1 module pipeline; covered by test_y0_codegen_seed.py and test_module_closed_loop_*"
)
@pytest.mark.parametrize(
    "text,expect",
    [
        ("20+22", 42),
        ("50-8", 42),
        ("(1+2)+3", 6),
        ("20 + 22", 42),
        ("v0", 10),
        ("v1", 20),
        ("v0 + v1", 30),
        ("a0", 10),
        ("a1", 20),
        ("a0 + a1", 30),
        ("f0()", 42),
        ("f1(41)", 42),
        ("f2(20, 22)", 42),
        ("if 1 < 2 then 42 else 0", 42),
        ("if 4 == 4 then 10 else 20", 10),
        ("let v0 = 20 42", 42),
        ("return 42", 42),
    ],
)
def test_m7d_parse_expr_eval_via_y0c(text: str, expect: int):
    assert run_y0_parse_expr_eval_via_y0c(text) == expect


@pytest.mark.skip(
    reason="y0_parse_expr.ly graduated from 3-local M7d clay_to_ir to the C1 module pipeline; covered by test_y0_codegen_seed.py and test_module_closed_loop_*"
)
@pytest.mark.parametrize(
    "text",
    [
        "2+",
        "+",
        "",
        "if 1 < 2 then 42",
        "f0(",
        "let v0 =",
    ],
)
def test_m7d_parse_expr_rejects_via_y0c(text: str):
    run_y0_parse_expr_expect_reject_via_y0c(text)
