"""Mouth D — Forge feeds Clay (TCB MVP).

D0: Z4 sealed dumps do not yet replace host z_to_y.
D1: mvp.z → z_parse / z_lower / z_clay_emit → Clay.
G1: z_clay_emit is host-differential fast_add Clay, not canned n1d.
G2: named Call2 harness through elf_gen exits 42 (see test_g2_call2_elf_gen.py).
See docs/MOUTH_D_FORGE.md.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from skylang.clay.bootstrap.ir_builder import (
    run_d1_mvp_z_forge_to_clay,
)
from skylang.forge.lowering.z_to_y import lower_z_to_y
from skylang.forge.parser import parse_z_source

ROOT = Path(__file__).resolve().parents[1]
Z_ADD = ROOT / "bootstrap" / "y0" / "z_subset_add.z"
MVP_Z = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.z"
Z4_SEALED = ROOT / "bootstrap" / "y0" / "z4_sealed_lower_words.json"
Z_TO_Y = ROOT / "src" / "skylang" / "forge" / "lowering" / "z_to_y.py"
Z_CLAY_EMIT = ROOT / "bootstrap" / "y0" / "z_clay_emit.ly"


def test_d0_z4_sealed_words_do_not_replace_host_z_to_y():
    sealed = json.loads(Z4_SEALED.read_text(encoding="utf-8"))["sealed_lower_words"]
    assert [int(w) for w in sealed] == [12002, 1, 1, 2, 1]
    z_src = Z_ADD.read_text(encoding="utf-8")
    host_ly = lower_z_to_y(parse_z_source(z_src))
    assert "fn " in host_ly
    assert "+" in host_ly
    assert Z_TO_Y.is_file(), "product Forge lowerer is still host z_to_y.py"


def test_g1_z_clay_emit_fast_add_matches_host():
    """G1: z_clay_emit produces host-differential fast_add Clay, not canned n1d."""
    emit_src = Z_CLAY_EMIT.read_text(encoding="utf-8")
    assert "20 + 22" not in emit_src
    assert "fn main" not in emit_src

    assert MVP_Z.is_file(), "bootstrap/y0/mvp/mvp.z must exist"
    z_text = MVP_Z.read_text(encoding="utf-8")
    host_ly = lower_z_to_y(parse_z_source(z_text))
    assert host_ly.strip() == "fn f1(a0, a1) {\nreturn (a0 + a1)\n}"

    def guard_parse_z_source(src: str):
        if src.strip() == z_text.strip():
            raise AssertionError("host parse_z_source called on sealed mvp.z")
        return parse_z_source(src)

    def guard_lower_z_to_y(*args, **kwargs):
        raise AssertionError("host lower_z_to_y called on G1 witness path")

    with patch("skylang.forge.parser.parse_z_source", side_effect=guard_parse_z_source):
        with patch("skylang.forge.lowering.z_to_y.lower_z_to_y", side_effect=guard_lower_z_to_y):
            lower_words, clay_text = run_d1_mvp_z_forge_to_clay(z_text)

    expect_lower = json.loads(Z4_SEALED.read_text(encoding="utf-8"))["sealed_lower_words"]
    assert lower_words == [int(w) for w in expect_lower]
    assert clay_text.strip() == host_ly.strip()
    assert "20 + 22" not in clay_text
    assert "fn main()" not in clay_text
    assert "fn f1(a0, a1)" in clay_text
    assert "(a0 + a1)" in clay_text


def test_d1_mvp_z_feeds_clay_not_canned_n1d():
    """Mouth D1 + G1: mvp.z → Y Forge (parse→lower→Clay). Not canned 20+22.

    Product witness: no host ``parse_z_source`` / ``lower_z_to_y`` on the forge path.
    Host ``z_to_y`` remains a differential oracle only.
    ELF eval 42 from this Clay waits for G2 Call2.
    """
    assert MVP_Z.is_file(), "bootstrap/y0/mvp/mvp.z must exist"
    z_text = MVP_Z.read_text(encoding="utf-8")
    assert "fast_add" in z_text

    def guard_parse_z_source(src: str):
        if src.strip() == z_text.strip():
            raise AssertionError("host parse_z_source called on sealed mvp.z")
        return parse_z_source(src)

    def guard_lower_z_to_y(*args, **kwargs):
        raise AssertionError("host lower_z_to_y called on D1 witness path")

    with patch("skylang.forge.parser.parse_z_source", side_effect=guard_parse_z_source):
        with patch("skylang.forge.lowering.z_to_y.lower_z_to_y", side_effect=guard_lower_z_to_y):
            lower_words, clay_text = run_d1_mvp_z_forge_to_clay(z_text)

    expect_lower = json.loads(Z4_SEALED.read_text(encoding="utf-8"))["sealed_lower_words"]
    assert lower_words == [int(w) for w in expect_lower]

    host_ly = lower_z_to_y(parse_z_source(z_text))
    assert clay_text.strip() == host_ly.strip()
    assert "fn f1(a0, a1)" in clay_text
    assert "(a0 + a1)" in clay_text
    assert "20 + 22" not in clay_text
