"""Y0 bootstrap differentials through M6g-A (ADT-match desugar + heap self-apply)."""

from __future__ import annotations

from pathlib import Path

import pytest

from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor
from skylang.clay.bootstrap.ir_builder import (
    _HEAP_FULL_PATH,
    _HEAP_PATH,
    _MINI_PATH,
    compile_clay_via_y0c,
    compile_expr_ctor_to_lxb,
    emit_words_via_y0c,
    host_eval,
    host_eval_clay,
    run_clay_collect_stdout,
    run_lxb_collect_stdout,
    run_lxb_for_result,
    seed_self_apply_lxb,
    words_to_lxb,
)


FIXTURES = [
    ("Num(42)", "42"),
    ("Add(Num(20), Num(22))", "20 + 22"),
    ("Sub(Num(50), Num(8))", "50 - 8"),
    ("Add(Add(Num(1), Num(2)), Num(3))", "1 + 2 + 3"),
]


@pytest.mark.parametrize("ctor,host_expr", FIXTURES)
def test_y0_codegen_matches_host(ctor: str, host_expr: str):
    expected = host_eval(host_expr)
    assert run_lxb_for_result(compile_expr_ctor_to_lxb(ctor)) == expected


def test_let_var_ir():
    ctor = "Let(0, Num(20), Let(1, Num(22), Add(Var(0), Var(1))))"
    assert run_lxb_for_result(compile_expr_ctor_to_lxb(ctor)) == 42


def test_eq_lt_if_ir():
    # max(3, 7) via If(Lt(a,b), b, a)
    ctor = (
        "Let(0, Num(3), Let(1, Num(7), "
        "If(Lt(Var(0), Var(1)), Var(1), Var(0))))"
    )
    assert run_lxb_for_result(compile_expr_ctor_to_lxb(ctor)) == 7

    ctor2 = (
        "Let(0, Num(9), Let(1, Num(2), "
        "If(Lt(Var(0), Var(1)), Var(1), Var(0))))"
    )
    assert run_lxb_for_result(compile_expr_ctor_to_lxb(ctor2)) == 9

    # Eq branch
    ctor3 = "If(Eq(Num(4), Num(4)), Num(1), Num(0))"
    assert run_lxb_for_result(compile_expr_ctor_to_lxb(ctor3)) == 1
    ctor4 = "If(Eq(Num(4), Num(5)), Num(1), Num(0))"
    assert run_lxb_for_result(compile_expr_ctor_to_lxb(ctor4)) == 0


def test_clay_to_ir_comparisons_and_match():
    ctor = clay_to_ir_ctor(
        """
fn main() {
  let a = 3
  let b = 7
  return match a < b {
    1 => b,
    0 => a
  }
}
"""
    )
    assert "Lt(" in ctor and "If(" in ctor
    assert run_lxb_for_result(compile_expr_ctor_to_lxb(ctor)) == 7


def test_clay_via_y0c_if_matches_host():
    clay = """
fn main() {
  let a = 10
  let b = 32
  return match a < b {
    1 => b,
    0 => a
  }
}
"""
    host = host_eval_clay(
        """
fn main() {
  let a = 10
  let b = 32
  let v = match a < b {
    1 => b,
    0 => a
  }
  let _p = print(v)
  return v
}
"""
    )
    assert run_lxb_for_result(compile_clay_via_y0c(clay)) == host == 32


def test_y0_mini_fixed_point():
    for ctor, _ in FIXTURES:
        assert emit_words_via_y0c(ctor) == emit_words_via_y0c(ctor, path=_MINI_PATH)


def test_seed_self_apply_artifact(tmp_path: Path):
    lxb = seed_self_apply_lxb("Add(Num(20), Num(22))")
    (tmp_path / "y0c_self.lxb").write_bytes(lxb)
    assert run_lxb_for_result(lxb) == 42


def test_m6c_self_apply_via_clay_to_ir(tmp_path: Path):
    """M6c: clay with If/Lt → IR → y0c_host → LXB matches host."""
    clay = """
fn main() {
  let x = 5
  let y = 5
  return match x == y {
    1 => 42,
    0 => 0
  }
}
"""
    lxb = compile_clay_via_y0c(clay)
    (tmp_path / "y0c_self_if.lxb").write_bytes(lxb)
    assert run_lxb_for_result(lxb) == 42


def test_m6d_call_arg_module():
    ctor = (
        "M(1, Fcons(F(0, 2, Add(Arg(0), Arg(1))), "
        "Fcons(F(1, 0, Call2(0, Num(20), Num(22))), Fnil())))"
    )
    assert run_lxb_for_result(compile_expr_ctor_to_lxb(ctor)) == 42


def test_m6d_clay_call_and_recursion():
    clay_add = """
fn add(x: Int, y: Int) {
  return x + y
}
fn main() {
  return add(20, 22)
}
"""
    assert "M(" in clay_to_ir_ctor(clay_add)
    assert run_lxb_for_result(compile_clay_via_y0c(clay_add)) == 42

    clay_rec = """
fn sumto(n: Int) {
  return match n == 0 {
    1 => 0,
    0 => n + sumto(n - 1)
  }
}
fn main() {
  return sumto(5)
}
"""
    host = host_eval_clay(
        """
fn sumto(n: Int) {
  return match n == 0 {
    1 => 0,
    0 => n + sumto(n - 1)
  }
}
fn main() {
  let v = sumto(5)
  let _p = print(v)
  return v
}
"""
    )
    assert run_lxb_for_result(compile_clay_via_y0c(clay_rec)) == host == 15


def test_ir_md_and_codegen_exist():
    root = Path(__file__).resolve().parents[1] / "bootstrap" / "y0"
    assert (root / "ir.md").is_file()
    assert (root / "y0_codegen.ly").is_file()
    assert (root / "y0_mini.ly").is_file()
    assert (root / "y0_mini_heap.ly").is_file()


def test_m6e_mini_heap_host_matches_mini():
    """Host-run y0_mini_heap.ly prints same words as y0_mini for Add(20,22)."""
    heap_src = _HEAP_PATH.read_text(encoding="utf-8")
    got = run_clay_collect_stdout(heap_src)
    expect = emit_words_via_y0c("Add(Num(20), Num(22))", path=_MINI_PATH)
    assert got == expect


def test_m6e_clay_to_ir_contains_peek_enc():
    heap_src = _HEAP_PATH.read_text(encoding="utf-8")
    ctor = clay_to_ir_ctor(heap_src)
    assert ctor.startswith("M(")
    assert "Peek(" in ctor and "EncI(" in ctor


def test_m6e_self_apply_mini_heap_via_y0c():
    """clay_to_ir(mini_heap) → y0c emits mini binary → run dumps Add(20,22) words."""
    heap_src = _HEAP_PATH.read_text(encoding="utf-8")
    ctor = clay_to_ir_ctor(heap_src)
    subject_words = emit_words_via_y0c(ctor)
    assert len(subject_words) > 8  # full mini_heap image, not the fixture dump
    got = run_lxb_collect_stdout(words_to_lxb(subject_words))
    expect = emit_words_via_y0c("Add(Num(20), Num(22))", path=_MINI_PATH)
    assert got == expect


HEAP_EXPR_FIXTURES = [
    ("Num(42)", "let e = Num(42)"),
    ("Add(Num(20), Num(22))", "let e = Add(Num(20), Num(22))"),
    ("Sub(Num(50), Num(8))", "let e = Sub(Num(50), Num(8))"),
    (
        "Let(0, Num(20), Let(1, Num(22), Add(Var(0), Var(1))))",
        "let e = Let(0, Num(20), Let(1, Num(22), Add(Var(0), Var(1))))",
    ),
    (
        "If(Eq(Num(4), Num(4)), Num(1), Num(0))",
        "let e = If(Eq(Num(4), Num(4)), Num(1), Num(0))",
    ),
    (
        "Let(0, Num(3), Let(1, Num(7), If(Lt(Var(0), Var(1)), Var(1), Var(0))))",
        "let e = Let(0, Num(3), Let(1, Num(7), If(Lt(Var(0), Var(1)), Var(1), Var(0))))",
    ),
    (
        "Call2(0, Num(20), Num(22))",
        "let e = Call2(0, Num(20), Num(22))",
    ),
    (
        "Call3(0, Num(1), Num(2), Num(3))",
        "let e = Call3(0, Num(1), Num(2), Num(3))",
    ),
    (
        "Peek(Num(42), 8)",
        "let e = Peek(Num(42), 8)",
    ),
    (
        "Print(Num(7))",
        "let e = Print(Num(7))",
    ),
]


def _heap_driver(build_let: str) -> str:
    """Wrap y0_heap core with a main that builds `e` and compile_prog(e)."""
    core = _HEAP_FULL_PATH.read_text(encoding="utf-8")
    return core + f"""

fn main() {{
  {build_let}
  let _r = compile_prog(e)
  return 0
}}
"""


@pytest.mark.parametrize("ctor,build", HEAP_EXPR_FIXTURES)
def test_m6f_heap_host_matches_codegen(ctor, build):
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6f_heap_clay_to_ir_shape():
    src = _HEAP_FULL_PATH.read_text(encoding="utf-8")
    # heap file may lack main — clay_to_ir needs a main. Use driver with Num fixture.
    ctor = clay_to_ir_ctor(_heap_driver("let e = Add(Num(20), Num(22))"))
    assert ctor.startswith("M(") or ctor.startswith("P(")
    assert "Peek(" in ctor


def test_m6f_self_apply_heap_add():
    """clay_to_ir(heap+main Add) → y0c → run LXB → words == primary Add dump."""
    driver = _heap_driver("let e = Add(Num(20), Num(22))")
    ctor = clay_to_ir_ctor(driver)
    subject = emit_words_via_y0c(ctor)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c("Add(Num(20), Num(22))")
    assert got == expect


def test_m6f_self_apply_heap_let_if():
    build = "let e = Let(0, Num(3), Let(1, Num(7), If(Lt(Var(0), Var(1)), Var(1), Var(0))))"
    ctor_ir = "Let(0, Num(3), Let(1, Num(7), If(Lt(Var(0), Var(1)), Var(1), Var(0))))"
    driver = _heap_driver(build)
    ctor = clay_to_ir_ctor(driver)
    subject = emit_words_via_y0c(ctor)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor_ir)
    assert got == expect


@pytest.mark.parametrize("ctor,build", HEAP_EXPR_FIXTURES)
def test_m6f_self_apply_heap_multi_fixture(ctor, build):
    """Phase B: IR(y0_heap) meta-compile matches primary on the full fixture set."""
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    subject = emit_words_via_y0c(ir)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g: ADT-match → peek desugar ---

_M6G_ADT_SIZE = """
type Expr =
  | Num(v: Int)
  | Add(l: Expr, r: Expr)
  | Sub(l: Expr, r: Expr)

fn size_expr(e: Expr) {
  return match e {
    Num(v) => 1,
    Add(l, r) => size_expr(l) + 1 + size_expr(r) + 1,
    Sub(l, r) => size_expr(l) + 1 + size_expr(r) + 1
  }
}

fn main() {
  let e = Add(Num(20), Num(22))
  return size_expr(e)
}
"""


def test_m6g_adt_match_desugars_to_peek_if():
    ctor = clay_to_ir_ctor(_M6G_ADT_SIZE)
    assert "Peek(" in ctor
    assert "If(" in ctor
    assert "Eq(Peek(" in ctor
    # Subject heap ctors for the fixture tree
    assert "HAdd(" in ctor and "HNum(" in ctor
    # Should not leave ADT match as opaque
    assert "Num(v)" not in ctor


def test_m6g_adt_match_self_apply_size():
    """clay_to_ir(ADT-match size) → y0c → LXB returns size(Add(Num,Num))=4."""
    lxb = compile_clay_via_y0c(_M6G_ADT_SIZE)
    assert run_lxb_for_result(lxb) == 4


def test_m6g_adt_match_matches_host_clay():
    host_src = _M6G_ADT_SIZE.replace(
        "return size_expr(e)",
        "let v = size_expr(e)\n  let _p = print(v)\n  return v",
    )
    host = host_eval_clay(host_src)
    assert host == 4
    assert run_lxb_for_result(compile_clay_via_y0c(_M6G_ADT_SIZE)) == host


ENC_EXPR_FIXTURES = [
    ("EncI(2, 5, 0, Num(42))", "let e = EncI(2, 5, 0, Num(42))"),
    ("EncR(16, 5, 7, 5)", "let e = EncR(16, 5, 7, 5)"),
]


@pytest.mark.parametrize("ctor,build", ENC_EXPR_FIXTURES)
def test_m6g_thin_enc_host_matches_codegen(ctor, build):
    """EncI/EncR host differential vs primary y0_codegen."""
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


@pytest.mark.parametrize("ctor,build", ENC_EXPR_FIXTURES)
def test_m6g_thin_enc_self_apply(ctor, build):
    """EncI/EncR self-apply: inline enc_i/print must not clobber arg regs mid-chain."""
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    subject = emit_words_via_y0c(ir)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


HSTAR_EXPR_FIXTURES = [
    ("HNum(42)", "let e = HNum(42)"),
    ("HAdd(HNum(20), HNum(22))", "let e = HAdd(HNum(20), HNum(22))"),
    ("HSub(HNum(50), HNum(8))", "let e = HSub(HNum(50), HNum(8))"),
    ("HVar(0)", "let e = HVar(0)"),
    ("HVar(2)", "let e = HVar(2)"),
    ("HArg(1)", "let e = HArg(1)"),
    ("HCall0(3)", "let e = HCall0(3)"),
    ("HEq(HNum(1), HNum(1))", "let e = HEq(HNum(1), HNum(1))"),
    ("HLt(HNum(1), HNum(2))", "let e = HLt(HNum(1), HNum(2))"),
    (
        "HLet(0, HNum(3), HVar(0))",
        "let e = HLet(0, HNum(3), HVar(0))",
    ),
    (
        "HIf(HNum(1), HNum(10), HNum(20))",
        "let e = HIf(HNum(1), HNum(10), HNum(20))",
    ),
    ("HCall1(3, HNum(42))", "let e = HCall1(3, HNum(42))"),
    (
        "HCall2(3, HNum(1), HNum(2))",
        "let e = HCall2(3, HNum(1), HNum(2))",
    ),
    (
        "HCall3(3, HNum(1), HNum(2), HNum(3))",
        "let e = HCall3(3, HNum(1), HNum(2), HNum(3))",
    ),
    ("HPeek(HNum(0), 8)", "let e = HPeek(HNum(0), 8)"),
    ("HPrint(HNum(7))", "let e = HPrint(HNum(7))"),
    (
        "HEncI(2, 5, 0, HNum(42))",
        "let e = HEncI(2, 5, 0, HNum(42))",
    ),
    ("HEncR(16, 5, 7, 5)", "let e = HEncR(16, 5, 7, 5)"),
]


@pytest.mark.parametrize("ctor,build", HSTAR_EXPR_FIXTURES)
def test_m6g_thin_hstar_host_matches_codegen(ctor, build):
    """H* surface on y0_heap matches primary y0_codegen (host differential)."""
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# Full HH* surface: every H* fixture self-applies via HH* meta-ctors.
HHSTAR_EXPR_FIXTURES = HSTAR_EXPR_FIXTURES


@pytest.mark.parametrize("ctor,build", HHSTAR_EXPR_FIXTURES)
def test_m6g_thin_hhstar_self_apply(ctor, build):
    """H* self-apply via HH* meta-ctors: clay_to_ir → y0c → LXB words match primary."""
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HH" in ir
    subject = emit_words_via_y0c(ir)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


MODULE_FIXTURES = [
    (
        "M(0, Fcons(F(0, 0, Num(42)), Fnil()))",
        "let fns = Fcons(F(0, 0, Num(42)), Fnil())",
        0,
        42,
    ),
    (
        "M(1, Fcons(F(0, 2, Add(Arg(0), Arg(1))), "
        "Fcons(F(1, 0, Call2(0, Num(20), Num(22))), Fnil())))",
        "let fns = Fcons(F(0, 2, Add(Arg(0), Arg(1))), "
        "Fcons(F(1, 0, Call2(0, Num(20), Num(22))), Fnil()))",
        1,
        42,
    ),
    (
        "M(1, Fcons(F(0, 1, Add(Arg(0), Num(1))), "
        "Fcons(F(1, 0, Call1(0, Num(41))), Fnil())))",
        "let fns = Fcons(F(0, 1, Add(Arg(0), Num(1))), "
        "Fcons(F(1, 0, Call1(0, Num(41))), Fnil()))",
        1,
        42,
    ),
    (
        "M(0, Fcons(F(0, 0, Call0(1)), Fcons(F(1, 0, Num(7)), Fnil())))",
        "let fns = Fcons(F(0, 0, Call0(1)), Fcons(F(1, 0, Num(7)), Fnil()))",
        0,
        7,
    ),
]


def _module_driver(build_let: str, entry: int) -> str:
    """Wrap y0_heap with main that builds fns and compile_module(entry, fns)."""
    core = _HEAP_FULL_PATH.read_text(encoding="utf-8")
    return core + f"""

fn main() {{
  {build_let}
  let _r = compile_module({entry}, fns)
  return 0
}}
"""


@pytest.mark.parametrize("ctor,build,entry,result", MODULE_FIXTURES)
def test_m6g_thin_module_host_matches_codegen(ctor, build, entry, result):
    """compile_module (no Ctx) word-matches y0c on thin module fixtures."""
    got = run_clay_collect_stdout(
        _module_driver(build, entry), max_steps=5_000_000
    )
    expect = emit_words_via_y0c(ctor)
    assert got == expect
    assert run_lxb_for_result(words_to_lxb(got)) == result


@pytest.mark.parametrize("ctor,build,entry,result", MODULE_FIXTURES)
def test_m6g_thin_module_self_apply(ctor, build, entry, result):
    """Module self-apply: clay_to_ir HF* → y0c → LXB words match primary M(...)."""
    driver = _module_driver(build, entry)
    ir = clay_to_ir_ctor(driver)
    subject = emit_words_via_y0c(ir)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect
    assert run_lxb_for_result(words_to_lxb(got)) == result


# Mini Prog/Ctx surface for HP/HM/HC honesty (expression-position P/M/C → meta-ctors).
_HMPC_PRELUDE = """
type Expr = Num(v: Int) | Add(l: Expr, r: Expr)
type Fn = F(id: Int, arity: Int, body: Expr)
type Fns = Fnil | Fcons(hd: Fn, tl: Fns)
type Ctx = C(fns: Fns, base: Int)
type Prog = P(body: Expr) | M(entry: Int, fns: Fns)
"""

HMPC_FIXTURES = [
    (
        "HP",
        "HP(HNum(42))",
        _HMPC_PRELUDE
        + """
fn main() {
  let p = P(Num(42))
  let _p = print(peek(p, 0))
  let _p = print(peek(peek(p, 8), 0))
  let _p = print(peek(peek(p, 8), 8))
  return 0
}
""",
        [0, 0, 42],
    ),
    (
        "HM",
        "HM(0, HFcons(HF(0, 0, HNum(7)), HFnil()))",
        _HMPC_PRELUDE
        + """
fn main() {
  let m = M(0, Fcons(F(0, 0, Num(7)), Fnil()))
  let _p = print(peek(m, 0))
  let _p = print(peek(m, 8))
  let _p = print(peek(peek(m, 16), 0))
  return 0
}
""",
        [1, 0, 1],
    ),
    (
        "HC",
        "HC(HFnil(), 8)",
        _HMPC_PRELUDE
        + """
fn main() {
  let c = C(Fnil(), 8)
  let _p = print(peek(c, 0))
  let _p = print(peek(c, 16))
  return 0
}
""",
        [0, 8],
    ),
]


@pytest.mark.parametrize("name,emit_ctor,clay,expect", HMPC_FIXTURES)
def test_m6g_thin_hmpc_clay_to_ir_shape(name, emit_ctor, clay, expect):
    """Expression-position P/M/C lower to HP/HM/HC (top-level Prog wrapper unchanged)."""
    ir = clay_to_ir_ctor(clay)
    assert f"{name}(" in ir
    # Host can emit the meta-ctor fragment.
    assert emit_words_via_y0c(emit_ctor)


@pytest.mark.parametrize("name,emit_ctor,clay,expect", HMPC_FIXTURES)
def test_m6g_thin_hmpc_host_peek(name, emit_ctor, clay, expect):
    """Host clay that builds P/M/C peeks the expected Prog/Ctx tags and fields."""
    assert run_clay_collect_stdout(clay, max_steps=500_000) == expect


@pytest.mark.parametrize("name,emit_ctor,clay,expect", HMPC_FIXTURES)
def test_m6g_thin_hmpc_self_apply(name, emit_ctor, clay, expect):
    """HP/HM/HC self-apply: clay_to_ir → y0c → LXB peeks match host (+ finish print)."""
    ir = clay_to_ir_ctor(clay)
    assert f"{name}(" in ir
    subject = emit_words_via_y0c(ir)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    # P(...) epilogue finish() prints the return value (0).
    assert got == expect + [0]


# --- M6g-B-c: Print r1 honesty + heap Assert / HNumDyn ---

M6GBC_EXPR_FIXTURES = [
    ("Print(Num(7))", "let e = Print(Num(7))"),
    ("Assert(Num(1), 99)", "let e = Assert(Num(1), 99)"),
    (
        "HNumDyn(Add(Num(20), Num(22)))",
        "let e = HNumDyn(Add(Num(20), Num(22)))",
    ),
]


@pytest.mark.parametrize("ctor,build", M6GBC_EXPR_FIXTURES)
def test_m6gbc_host_matches_codegen(ctor, build):
    """Print/Assert/HNumDyn on y0_heap match primary y0_codegen (host differential)."""
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbc_arg_survives_print():
    """Emitted Print save/restores r1 so Arg(0) remains live after SYS_PRINT."""
    ctor = (
        "M(1, Fcons(F(0, 1, Let(0, Print(Arg(0)), Arg(0))), "
        "Fcons(F(1, 0, Call1(0, Num(42))), Fnil())))"
    )
    words = emit_words_via_y0c(ctor)
    out = run_lxb_collect_stdout(words_to_lxb(words), max_steps=2_000_000)
    assert out == [42, 42]


def test_m6gbc_arg_survives_assert():
    """Emitted Assert save/restores r1 so Arg(0) remains live after SYS_ASSERT."""
    ctor = (
        "M(1, Fcons(F(0, 1, Let(0, Assert(Num(1), 99), Arg(0))), "
        "Fcons(F(1, 0, Call1(0, Num(42))), Fnil())))"
    )
    words = emit_words_via_y0c(ctor)
    out = run_lxb_collect_stdout(words_to_lxb(words), max_steps=2_000_000)
    assert out == [42]


@pytest.mark.parametrize("ctor,build", M6GBC_EXPR_FIXTURES)
def test_m6gbc_thin_self_apply(ctor, build):
    """Assert/HNumDyn/Print heap self-apply: clay_to_ir → y0c → LXB words match."""
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    if "Assert" in ctor:
        assert "HAssert(" in ir
    if "HNumDyn" in ctor:
        assert "HHNumDyn(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-d: heap Poke parity ---

def test_m6gbd_poke_host_matches_codegen():
    """Poke on y0_heap matches primary y0_codegen (host differential)."""
    ctor = "Poke(Num(1000), 0, Num(42))"
    build = "let e = Poke(Num(1000), 0, Num(42))"
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbd_poke_thin_self_apply():
    """Poke heap self-apply: clay_to_ir → y0c → LXB words match primary."""
    ctor = "Poke(Num(1000), 0, Num(42))"
    build = "let e = Poke(Num(1000), 0, Num(42))"
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HPoke(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-e: heap HF / HFnil / HFcons parity ---

M6GBE_EXPR_FIXTURES = [
    ("HFnil()", "let e = HFnil()"),
    ("HF(0, 0, Num(42))", "let e = HF(0, 0, Num(42))"),
    (
        "HFcons(HF(0, 0, Num(42)), HFnil())",
        "let e = HFcons(HF(0, 0, Num(42)), HFnil())",
    ),
]


@pytest.mark.parametrize("ctor,build", M6GBE_EXPR_FIXTURES)
def test_m6gbe_host_matches_codegen(ctor, build):
    """HF* on y0_heap match primary y0_codegen (host differential)."""
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


@pytest.mark.parametrize("ctor,build", M6GBE_EXPR_FIXTURES)
def test_m6gbe_thin_self_apply(ctor, build):
    """HF* heap self-apply via HHF* meta: clay_to_ir → y0c → LXB words match."""
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHF" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-f: heap HAssert parity (+ HHAssert meta) ---

def test_m6gbf_hassert_host_matches_codegen():
    """HAssert on y0_heap matches primary y0_codegen (host differential)."""
    ctor = "HAssert(Num(1), 99)"
    build = "let e = HAssert(Num(1), 99)"
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbf_hassert_thin_self_apply():
    """HAssert heap self-apply via HHAssert: clay_to_ir → y0c → LXB words match."""
    ctor = "HAssert(Num(1), 99)"
    build = "let e = HAssert(Num(1), 99)"
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHAssert(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-g: heap HPoke + HHNumDyn parity ---

M6GBG_EXPR_FIXTURES = [
    ("HPoke(Num(1000), 0, Num(42))", "let e = HPoke(Num(1000), 0, Num(42))"),
    (
        "HHNumDyn(Add(Num(20), Num(22)))",
        "let e = HHNumDyn(Add(Num(20), Num(22)))",
    ),
]


@pytest.mark.parametrize("ctor,build", M6GBG_EXPR_FIXTURES)
def test_m6gbg_host_matches_codegen(ctor, build):
    """HPoke/HHNumDyn on y0_heap match primary y0_codegen (host differential)."""
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


@pytest.mark.parametrize("ctor,build", M6GBG_EXPR_FIXTURES)
def test_m6gbg_thin_self_apply(ctor, build):
    """HPoke/HHNumDyn self-apply via HHPoke/HHHNumDyn meta."""
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    if "HPoke" in ctor:
        assert "HHPoke(" in ir
    if "HHNumDyn" in ctor:
        assert "HHHNumDyn(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-h: heap HHAssert parity (+ HHHAssert meta) ---

def test_m6gbh_hhassert_host_matches_codegen():
    """HHAssert on y0_heap matches primary y0_codegen (host differential)."""
    ctor = "HHAssert(Num(1), 99)"
    build = "let e = HHAssert(Num(1), 99)"
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbh_hhassert_thin_self_apply():
    """HHAssert heap self-apply via HHHAssert meta."""
    ctor = "HHAssert(Num(1), 99)"
    build = "let e = HHAssert(Num(1), 99)"
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHHAssert(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-i: heap HHPoke parity (+ HHHPoke meta) ---

def test_m6gbi_hhpoke_host_matches_codegen():
    """HHPoke on y0_heap matches primary y0_codegen (host differential)."""
    ctor = "HHPoke(Num(1000), 0, Num(42))"
    build = "let e = HHPoke(Num(1000), 0, Num(42))"
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbi_hhpoke_thin_self_apply():
    """HHPoke heap self-apply via HHHPoke meta."""
    ctor = "HHPoke(Num(1000), 0, Num(42))"
    build = "let e = HHPoke(Num(1000), 0, Num(42))"
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHHPoke(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-j: heap HHHNumDyn parity (+ HHHHNumDyn meta) ---

def test_m6gbj_hhhnum_dyn_host_matches_codegen():
    """HHHNumDyn on y0_heap matches primary y0_codegen (host differential)."""
    ctor = "HHHNumDyn(Add(Num(20), Num(22)))"
    build = "let e = HHHNumDyn(Add(Num(20), Num(22)))"
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbj_hhhnum_dyn_thin_self_apply():
    """HHHNumDyn heap self-apply via HHHHNumDyn meta."""
    ctor = "HHHNumDyn(Add(Num(20), Num(22)))"
    build = "let e = HHHNumDyn(Add(Num(20), Num(22)))"
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHHHNumDyn(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-k: heap HHF* parity (+ HHHF* meta) ---

M6GBK_EXPR_FIXTURES = [
    ("HHFnil()", "let e = HHFnil()"),
    ("HHF(0, 0, Num(42))", "let e = HHF(0, 0, Num(42))"),
    (
        "HHFcons(HHF(0, 0, Num(42)), HHFnil())",
        "let e = HHFcons(HHF(0, 0, Num(42)), HHFnil())",
    ),
]


@pytest.mark.parametrize("ctor,build", M6GBK_EXPR_FIXTURES)
def test_m6gbk_hhf_host_matches_codegen(ctor, build):
    """HHF* on y0_heap match primary y0_codegen (host differential)."""
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


@pytest.mark.parametrize("ctor,build", M6GBK_EXPR_FIXTURES)
def test_m6gbk_hhf_thin_self_apply(ctor, build):
    """HHF* heap self-apply via HHHF* meta."""
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHHF" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-l: heap HHHAssert parity (+ HHHHAssert meta) ---

def test_m6gbl_hhhassert_host_matches_codegen():
    """HHHAssert on y0_heap matches primary y0_codegen (host differential)."""
    ctor = "HHHAssert(Num(1), 99)"
    build = "let e = HHHAssert(Num(1), 99)"
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbl_hhhassert_thin_self_apply():
    """HHHAssert heap self-apply via HHHHAssert meta."""
    ctor = "HHHAssert(Num(1), 99)"
    build = "let e = HHHAssert(Num(1), 99)"
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHHHAssert(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-m: heap HHHPoke parity (+ HHHHPoke meta) ---

def test_m6gbm_hhhpoke_host_matches_codegen():
    """HHHPoke on y0_heap matches primary y0_codegen (host differential)."""
    ctor = "HHHPoke(Num(1000), 0, Num(42))"
    build = "let e = HHHPoke(Num(1000), 0, Num(42))"
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbm_hhhpoke_thin_self_apply():
    """HHHPoke heap self-apply via HHHHPoke meta."""
    ctor = "HHHPoke(Num(1000), 0, Num(42))"
    build = "let e = HHHPoke(Num(1000), 0, Num(42))"
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHHHPoke(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


# --- M6g-B-n: heap HHHHNumDyn parity (+ HHHHHNumDyn meta) ---

def test_m6gbn_hhhhnum_dyn_host_matches_codegen():
    """HHHHNumDyn on y0_heap matches primary y0_codegen (host differential)."""
    ctor = "HHHHNumDyn(Add(Num(20), Num(22)))"
    build = "let e = HHHHNumDyn(Add(Num(20), Num(22)))"
    got = run_clay_collect_stdout(_heap_driver(build), max_steps=2_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_m6gbn_hhhhnum_dyn_thin_self_apply():
    """HHHHNumDyn heap self-apply via HHHHHNumDyn meta."""
    ctor = "HHHHNumDyn(Add(Num(20), Num(22)))"
    build = "let e = HHHHNumDyn(Add(Num(20), Num(22)))"
    driver = _heap_driver(build)
    ir = clay_to_ir_ctor(driver)
    assert "HHHHHNumDyn(" in ir
    subject = emit_words_via_y0c(ir, max_steps=400_000_000)
    assert len(subject) < 32768, f"CALL PC risk: {len(subject)} words"
    got = run_lxb_collect_stdout(words_to_lxb(subject), max_steps=50_000_000)
    expect = emit_words_via_y0c(ctor)
    assert got == expect


def test_clay_to_ir_enc_i_dynamic_rs_ladder():
    """Dynamic enc_i rs (push_reg / move) lowers via Eq/If → literal EncI arms."""
    src = """
fn move_from(rs: Int) {
  let w = enc_i(17, 5, rs, 0)
  let _p = print(w)
  return 0
}
fn main() {
  let _m = move_from(8)
  return 0
}
"""
    ir = clay_to_ir_ctor(src)
    assert "If(Eq(Arg(0), Num(0))" in ir
    assert "EncI(17, 5, 8, Num(0))" in ir


def test_clay_to_ir_enc_i_dynamic_rd_ladder():
    """Dynamic enc_i rd (pop_reg) lowers via Eq/If → literal EncI arms."""
    src = """
fn pop_one(r: Int) {
  let l = enc_i(1, r, 12, 0)
  let _p = print(l)
  return 0
}
fn main() {
  let _p = pop_one(5)
  return 0
}
"""
    ir = clay_to_ir_ctor(src)
    assert "If(Eq(Arg(0), Num(0))" in ir
    assert "EncI(1, 5, 12, Num(0))" in ir


def test_m6g_y0_codegen_thin_lock_clay_to_ir():
    """Full y0_codegen.ly lowers under thin lock (Call0–3 / ≤3 locals/params)."""
    src = Path("bootstrap/y0/y0_codegen.ly").read_text(encoding="utf-8")
    src += """
fn main() {
  let p = P(Num(42))
  let _r = compile_prog(p)
  return 0
}
"""
    ir = clay_to_ir_ctor(src)
    assert ir.startswith("M(")
    assert "Fcons(" in ir

