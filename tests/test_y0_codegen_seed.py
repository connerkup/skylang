"""Frozen y0_codegen seed + plant-IR witnesses (no re-clay_to_ir of codegen)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from skylang.clay.bootstrap.ir_builder import (
    CALL3_WITNESS_CTOR,
    call3_corridor_fixed_point_words,
    emit_words_via_y0c,
    load_codegen_seed_lxb,
    plant_prog_ctor,
    run_codegen_call3_seed,
    run_codegen_plant_seed_call3,
    run_y0_self_host_module_pipeline_words,
    run_y0_self_host_pipeline_words,
)
from skylang.clay.vm import VirtualMachine

_ROOT = Path(__file__).resolve().parents[1]
_ART = _ROOT / "bootstrap" / "y0" / "artifacts"
_CODEGEN = _ROOT / "bootstrap" / "y0" / "y0_codegen.ly"

# parse→compile join fixtures: ASCII → primary Expr ctor (thin M7d surface).
# Note: bare Call0/Call1/Call2 under P(body) use body-as-fake-Ctx; CALL targets are not
# stable across heap layouts — use module joins below for Call0/Call1/Call2 honesty.
_PARSE_COMPILE_JOIN = [
    ("20+22", "Add(Num(20), Num(22))"),
    ("50-8", "Sub(Num(50), Num(8))"),
    ("(1+2)+3", "Add(Add(Num(1), Num(2)), Num(3))"),
    ("1+2+3", "Add(Add(Num(1), Num(2)), Num(3))"),
    ("100-50-8", "Sub(Sub(Num(100), Num(50)), Num(8))"),
    ("(50-8)", "Sub(Num(50), Num(8))"),
    ("42", "Num(42)"),
    ("return 42", "Num(42)"),
    ("a0", "Arg(0)"),
    ("a1", "Arg(1)"),
    ("a0+a1", "Add(Arg(0), Arg(1))"),
    ("a0+22", "Add(Arg(0), Num(22))"),
    ("v0", "Var(0)"),
    ("v0+v1", "Add(Var(0), Var(1))"),
    ("f0(10, 20, 12)", "Call3(0, Num(10), Num(20), Num(12))"),
    ("let v0 = 20 42", "Let(0, Num(20), Num(42))"),
    ("let v0 = 20 return v0 + 22", "Let(0, Num(20), Add(Var(0), Num(22)))"),
    (
        "let v0 = 20 let v1 = 22 return v0 + v1",
        "Let(0, Num(20), Let(1, Num(22), Add(Var(0), Var(1))))",
    ),
    ("if 1 < 2 then 42 else 0", "If(Lt(Num(1), Num(2)), Num(42), Num(0))"),
    ("if 4 == 4 then 10 else 20", "If(Eq(Num(4), Num(4)), Num(10), Num(20))"),
    (
        "if 1 < 2 then 3+4 else 0",
        "If(Lt(Num(1), Num(2)), Add(Num(3), Num(4)), Num(0))",
    ),
    ("1 == 1", "Eq(Num(1), Num(1))"),
    ("1 < 2", "Lt(Num(1), Num(2))"),
    ("a0 == 0", "Eq(Arg(0), Num(0))"),
    ("a0 < 22", "Lt(Arg(0), Num(22))"),
    (
        "if 1 < 2 then if 3 == 3 then 7 else 8 else 9",
        "If(Lt(Num(1), Num(2)), If(Eq(Num(3), Num(3)), Num(7), Num(8)), Num(9))",
    ),
]

# Module parse→compile: Call0–Call3 with real Fns (stable CALL PCs).
_PARSE_COMPILE_MODULE_JOIN = [
    (
        "fn f0() { return f1(41) } fn f1(a0) { return a0 + 1 }",
        0,
        "M(0, Fcons(F(0, 0, Call1(1, Num(41))), "
        "Fcons(F(1, 1, Add(Arg(0), Num(1))), Fnil())))",
    ),
    (
        "fn f0() { return f1(20, 22) } fn f1(a0, a1) { return a0 + a1 }",
        0,
        "M(0, Fcons(F(0, 0, Call2(1, Num(20), Num(22))), "
        "Fcons(F(1, 2, Add(Arg(0), Arg(1))), Fnil())))",
    ),
    (
        "fn f0(a0) { return a0 + 1 } fn f1() { return f0(41) }",
        1,
        "M(1, Fcons(F(0, 1, Add(Arg(0), Num(1))), "
        "Fcons(F(1, 0, Call1(0, Num(41))), Fnil())))",
    ),
    (
        "fn f0() { return f1() } fn f1() { return 42 }",
        0,
        "M(0, Fcons(F(0, 0, Call0(1)), "
        "Fcons(F(1, 0, Num(42)), Fnil())))",
    ),
    (
        "fn f0() { return f1(10, 20, 12) } fn f1(a0, a1, a2) { return a0 + a1 + a2 }",
        0,
        "M(0, Fcons(F(0, 0, Call3(1, Num(10), Num(20), Num(12))), "
        "Fcons(F(1, 3, Add(Add(Arg(0), Arg(1)), Arg(2))), Fnil())))",
    ),
]


def test_codegen_call3_seed_artifact_exists():
    assert (_ART / "y0c_codegen_call3.lxb").is_file()
    assert (_ART / "y0c_codegen_plant.lxb").is_file()


def test_codegen_call3_seed_dump_matches_primary():
    """Run frozen Call3 seed — must not rebuild y0_codegen via clay_to_ir."""
    got = run_codegen_call3_seed()
    expect = emit_words_via_y0c(CALL3_WITNESS_CTOR, path=_CODEGEN)
    assert got == expect or got == expect + [0]
    assert len(got) == 68


def test_codegen_plant_seed_call3_dump_matches_primary():
    """Plant-IR: host plants Call3 Prog; frozen plant seed compile_prog."""
    got = run_codegen_plant_seed_call3()
    expect = emit_words_via_y0c(CALL3_WITNESS_CTOR, path=_CODEGEN)
    assert got == expect or got == expect + [0]
    assert len(got) == 68


def test_call3_corridor_s0_ir_s0_fixed_point():
    """Thin Call3 corridor: S0 primary == S1 call3-seed == S2 plant-seed (bit-for-bit).

    Witnessed S0(IR(S0)) on the dual-surface Call3 subject via host plant/baked
    IR. Host still builds seeds; not closed-loop .ly text / zero-Python.
    """
    s0, s1, s2 = call3_corridor_fixed_point_words()
    assert len(s0) == 68
    assert s1 == s0 or s1 == s0 + [0]
    assert s2 == s0 or s2 == s0 + [0]
    assert (s1 if s1 == s0 else s1[:-1]) == (s2 if s2 == s0 else s2[:-1]) == s0


def test_closed_loop_wedge_ly_bytes_match_clay_to_ir():
    """C1a: same-bytes host-clay wedge parsed in Y matches clay_to_ir→y0c words.

    Not full y0_codegen.ly closed-loop. See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge.ly").read_text(encoding="utf-8")
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 59


def test_closed_loop_wedge_c1b_match_ly_bytes_match_clay_to_ir():
    """C1b: match 0/1 → If wedge same-bytes Y-parse == clay_to_ir→y0c words.

    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1b.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 54


def test_closed_loop_wedge_c1c_peek_ly_bytes_match_clay_to_ir():
    """C1c: peek(base, lit) → Peek wedge same-bytes Y-parse == clay_to_ir→y0c.

    Host-staged join is by constructor *name* (codegen dual Peek), not HPeek pad.
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1c.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 50


def test_closed_loop_wedge_c1d_poke_ly_bytes_match_clay_to_ir():
    """C1d: poke+peek wedge same-bytes Y-parse == clay_to_ir→y0c words."""
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1d.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 67


def test_closed_loop_wedge_c1e_adt_match_ly_bytes_match_clay_to_ir():
    """C1e: type-skip + Num/Add match → Peek chains; poke-planted heap cell.

    Avoids source ``Num(...)`` construction (Num@0 → HNum under clay_to_ir).
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1e.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 102


def test_closed_loop_wedge_c1f_binders_ly_bytes_match_clay_to_ir():
    """C1f: named binders pc/e/_p → Arg/Var/Let slots same as clay_to_ir.

    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1f.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 61


def test_closed_loop_wedge_c1g_print_enci_ly_bytes_match_clay_to_ir():
    """C1g: print(enc_i literal regs) → Print/EncI name-join same-bytes Y-parse == clay_to_ir.

    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1g.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 65


def test_closed_loop_wedge_c1h_enci_ladder_ly_bytes_match_clay_to_ir():
    """C1h: dynamic enc_i rd or rs → Eq/If ladder same-bytes Y-parse == clay_to_ir.

    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1h.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 285


def test_closed_loop_wedge_c1ij_annots_dual_ctors_ly_bytes_match_clay_to_ir():
    """C1i+C1j: param annots :Expr/:Ctx/:Prog/:Fns + dual Num/Add ctors same-bytes.

    Explicit Num/Add source calls join codegen dual tags (not Num@0→HNum).
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1ij.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 2)
    assert got == expect or got == expect + [0]
    assert len(got) == 88


def test_closed_loop_wedge_c1k_adt_match_ly_bytes_match_clay_to_ir():
    """C1k: type Fns registry + Fnil/Fcons match → Peek chains same-bytes Y-parse == clay_to_ir.

    Poke-planted Fnil heap cell; wildcard ``_`` supported in parser but not required here.
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1k.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 89


def test_closed_loop_wedge_c1l_dual_expr_match_ly_bytes_match_clay_to_ir():
    """C1l: dual Expr match subset (Num…Call3/Peek/Poke/Print/EncI/EncR) same-bytes Y-parse == clay_to_ir.

    Hardwired dual Expr tags 0..17; wildcard ``_`` for multi-field arms under thin lock.
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1l.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 160


def test_closed_loop_wedge_c1m2_hh_match_ly_bytes_match_clay_to_ir():
    """C1m2: HH* match subset (HHNum…HHCall3/HHPeek/HHPoke/HHPrint/HHEnc*) same-bytes Y-parse == clay_to_ir.

    Hardwired wedge-local HH* tags 0..17 (HHNum..HHCall3 then HHPeek..HHPoke); poke-planted subject.
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1m2.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 180


def test_closed_loop_wedge_c1m1_hstar_match_ly_bytes_match_clay_to_ir():
    """C1m1: H* match subset (HNum…HCall3/HPeek/HPoke/HPrint/HEncI/HEncR) same-bytes Y-parse == clay_to_ir.

    Hardwired wedge-local H* tags 0..17 (HNum..HCall3 then HPeek..HPoke); poke-planted subject.
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1m1.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 180


def test_closed_loop_wedge_c1n_named_fns_ly_bytes_match_clay_to_ir():
    """C1n: named fn decl-order fids + z-prefix zero() call same-bytes Y-parse == clay_to_ir.

    Multi-fn module with real names (not fN decls); zone/ztriple declared for arity;
    only zero() call wired at CALL-PC headroom. See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1n.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 3)
    assert got == expect or got == expect + [0]
    assert len(got) == 65


def test_closed_loop_wedge_c1o_slice_ly_bytes_match_clay_to_ir():
    """C1o: contiguous y0_codegen.ly slice (emit_num…emit_reg_move) same-bytes Y-parse == clay_to_ir.

    print_move_r5_from_rs→Call1(1) wired; main harness entry fid 3. See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1o_slice.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 3)
    assert got == expect or got == expect + [0]
    assert len(got) == 315


def test_closed_loop_wedge_c1p_let_v_ly_bytes_match_clay_to_ir():
    """C1p: named let binder ``v`` (not legacy v0) same-bytes Y-parse == clay_to_ir.

    ``let v = …`` must not take the v-digit legacy path. See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1p.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 57


def test_closed_loop_wedge_c1q_fn_ctx_prog_match_ly_bytes_match_clay_to_ir():
    """C1q: Fn/Ctx/Prog match (F/C/P/M) → Peek/tag If same-bytes Y-parse == clay_to_ir.

    Hardwired one-char arms even when y0cg_mode=0 (no Expr ctor table). See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1q.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 3)
    assert got == expect or got == expect + [0]
    assert len(got) == 213


def test_closed_loop_wedge_c1r_a_star_hfnil_ly_bytes_match_clay_to_ir():
    """C1r: a0 match binder + HFnil nf=0 + param a2@Arg1 same-bytes Y-parse == clay_to_ir.

    Legacy aN Arg(digit) must not win over binder env; nf==0 must not apply_binds4.
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1r.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 2)
    assert got == expect or got == expect + [0]
    assert len(got) == 265


def test_closed_loop_wedge_c1s_fn_reg_scan_ly_bytes_match_clay_to_ir():
    """C1s: Y-scanned fn registry (no host plant) + forward named call same-bytes.

    HNum+Num enables y0cg_mode via Y ctor scan; scan_fn_registry fills scratch@4600.
    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1s.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 2)
    assert got == expect or got == expect + [0]
    assert len(got) == 88


def test_closed_loop_wedge_c1t_ctor_table_scan_ly_bytes_match_clay_to_ir():
    """C1t: Y-scanned Expr ctor table + mode (no host plant) dual Num/HNum match.

    Dual-surface gate requires both `| HNum(` and `| Num(`. See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1t.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 82


def test_closed_loop_wedge_c1u_src_end_scan_ly_bytes_match_clay_to_ir():
    """C1u: Y NUL-scan discovers src_end (no host plant_parse_src_end).

    Subject is LXB static_data (C1v); end length is Y-discovered. See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1u.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 82


def test_closed_loop_wedge_c1v_ascii_lxb_static_ly_bytes_match_clay_to_ir():
    """C1v: subject in LXB static_data (no post-load plant_ascii_char_words).

    Host plants pack_base at scratch+24 only. See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1v.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 82


def test_closed_loop_wedge_c1w_frozen_driver_ly_bytes_match_clay_to_ir():
    """C1w: frozen module driver LXB (no per-run parse_clay/compile_to_bytecode).

    Artifact: bootstrap/y0/artifacts/y0c_module_closed_loop.lxb. See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    art = _ART / "y0c_module_closed_loop.lxb"
    assert art.is_file(), "missing frozen driver; run tooling/build_module_closed_loop_driver.py"
    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1w.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 82


def test_closed_loop_wedge_c1x_baked_header_ly_bytes_match_clay_to_ir():
    """C1x: baked pack_base + entry_fid in static_data (no scratch plants).

    See docs/CLOSED_LOOP_C1.md.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    wedge = (_ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1x.ly").read_text(
        encoding="utf-8"
    )
    expect = emit_words_via_y0c(clay_to_ir_ctor(wedge), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(wedge, 1)
    assert got == expect or got == expect + [0]
    assert len(got) == 82


def test_module_closed_loop_driver_meta_sealed():
    """C1w/C1x frozen driver seal artifact (rebuild: tooling/build_module_closed_loop_driver.py)."""
    import json

    path = _ART / "module_closed_loop_meta.json"
    assert path.is_file(), "missing module_closed_loop_meta.json; rebuild driver"
    meta = json.loads(path.read_text(encoding="utf-8"))
    assert meta.get("module_closed_loop_driver") is True
    assert meta.get("c1x_baked_pack_base") is True
    assert (_ART / "y0c_module_closed_loop.lxb").is_file()
    assert int(meta["n_insts"]) > 0
    assert int(meta["pack_base"]) == int(meta["n_insts"]) * 4


@pytest.mark.skipif(
    os.environ.get("SKYLANG_SLOW_VM") != "1",
    reason="400M-step pure-Python VM self-compile; set SKYLANG_SLOW_VM=1 to run (sealed driver hash verified by test_p2a)",
)
def test_closed_loop_y0_codegen_ly_bytes_match_clay_to_ir():
    """C1: full y0_codegen.ly → Y parse → compile == clay_to_ir→y0c.

    Frozen driver (C1w); C1x baked pack_base + entry header; subject chars in
    static_data; src_end/ctor/fn-reg Y-scanned. Not zero-Python.
    """
    from skylang.clay.bootstrap.clay_to_ir import clay_to_ir_ctor

    src = _CODEGEN.read_text(encoding="utf-8")
    expect = emit_words_via_y0c(clay_to_ir_ctor(src, entry=235), path=_CODEGEN)
    got = run_y0_self_host_module_pipeline_words(src, 235, max_steps=400_000_000)
    assert got == expect or got == expect + [0]
    assert len(got) == 30938


def test_plant_driver_fixed_point_meta_sealed():
    """Compiler-image plant-driver S1==S0 sealed by flex local run.

    Heavy recompute: ``python tooling/build_codegen_fixed_point_local.py``.
    This test only checks the committed seal artifact — not closed-loop .ly /
    zero-Python.
    """
    path = _ART / "fixed_point_meta.json"
    assert path.is_file(), "missing fixed_point_meta.json; rebuild on flex"
    meta = json.loads(path.read_text(encoding="utf-8"))
    assert meta.get("fixed_point_plant_driver") is True
    assert meta.get("ok") is True
    assert meta.get("match") is True
    assert meta.get("s0_words") == meta.get("s1_words")
    assert int(meta["s0_words"]) == 30976
    assert int(meta["headroom_int16"]) == 1792
    assert meta.get("builder") == "local"


def test_plant_prog_ctor_call3_matches_hand_plant():
    """Generic ctor planter agrees with hand-planted Call3 witness dump."""
    expect = run_codegen_plant_seed_call3()
    lxb = load_codegen_seed_lxb("plant")
    vm = VirtualMachine()
    vm.load_program(lxb)
    plant_prog_ctor(vm, CALL3_WITNESS_CTOR)
    vm.run(max_steps=50_000_000)
    got = [int(x) for x in vm.stdout]
    assert got == expect or got == expect + [0]


def test_parse_compile_join_add_words_match_primary():
    """parse→compile join: ASCII 20+22 words match host Add dump."""
    got = run_y0_self_host_pipeline_words("20+22")
    expect = emit_words_via_y0c("Add(Num(20), Num(22))", path=_CODEGEN)
    assert got == expect or got == expect + [0]


def test_parse_compile_join_words_match_primary_suite():
    """Widen parse→compile honesty: Num/Add/Sub/Arg/Var/Let/Call*/If/Eq/Lt."""
    for text, ctor in _PARSE_COMPILE_JOIN:
        got = run_y0_self_host_pipeline_words(text)
        expect = emit_words_via_y0c(ctor, path=_CODEGEN)
        assert got == expect or got == expect + [0], text


def test_parse_compile_module_join_words_match_primary():
    """Module parse→compile: Call0–Call3 + Arg word-match primary M(...) dumps."""
    for text, entry, ctor in _PARSE_COMPILE_MODULE_JOIN:
        got = run_y0_self_host_module_pipeline_words(text, entry)
        expect = emit_words_via_y0c(ctor, path=_CODEGEN)
        assert got == expect or got == expect + [0], text
