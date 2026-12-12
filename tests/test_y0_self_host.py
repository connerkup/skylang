"""Tests for Language Y unified self-hosting pipeline (y0_parse_expr + y0_codegen in LXBVM)."""

import pytest
from skylang.clay.bootstrap.ir_builder import (
    run_y0_self_host_module_pipeline_eval,
    run_y0_self_host_pipeline_eval,
    run_y0_self_host_pipeline_words,
)

EVAL_FIXTURES = [
    ("20+22", 42),
    ("50-8", 42),
    (" (1 + 2) + 3 ", 6),
    ("if 1 < 2 then 42 else 0", 42),
    ("if 4 == 4 then 10 else 20", 10),
    ("let v0 = 20 let v1 = 22 return v0 + v1", 42),
    ("let v0 = 50 let v1 = 8 return v0 - v1", 42),
    ("return 42", 42),
    ("let v0 = 10 return if v0 == 10 then 42 else 0", 42),
]


@pytest.mark.parametrize("text,expected", EVAL_FIXTURES)
def test_self_host_pipeline_eval(text, expected):
    """Self-hosted pipeline: parse text -> build AST -> codegen LXB words -> run in VM -> result."""
    assert run_y0_self_host_pipeline_eval(text) == expected


MODULE_FIXTURES = [
    ("fn f0() { return f1(41) } fn f1(a0) { return a0 + 1 }", 0, 42),
    ("fn f0() { return f1(20, 22) } fn f1(a0, a1) { return a0 + a1 }", 0, 42),
    ("fn f0(a0) { return a0 + 1 } fn f1() { return f0(41) }", 1, 42),
]


@pytest.mark.parametrize("text,entry_fid,expected", MODULE_FIXTURES)
def test_self_host_module_pipeline_eval(text, entry_fid, expected):
    """Self-hosted module pipeline: parse multi-fn Clay module -> compile -> run in VM."""
    assert run_y0_self_host_module_pipeline_eval(text, entry_fid) == expected


def test_self_host_pipeline_emits_valid_lxb_header():
    """Self-hosted pipeline instruction words start with valid instruction word."""
    words = run_y0_self_host_pipeline_words("42")
    assert len(words) >= 4
    assert words[0] != 0
