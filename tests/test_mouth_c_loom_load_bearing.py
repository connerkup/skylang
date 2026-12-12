"""Mouth C — Loom drives the triad (TCB MVP).

C0: F11j TS stitch (magic 11014) is not load-bearing compile.
C1 / G3: Y-parsed mvp.lx F11i hinge + Forge f1 + Loom Call2 harness → ELF 42.
See docs/MOUTH_C_LOOM.md and docs/TCB_MVP.md.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from skylang.clay.bootstrap.ir_builder import (
    F11I_CLAY_IR_MAGIC,
    G2_MODULE_ENTRY_FID,
    run_c1_mvp_lx_forge_to_clay,
    run_c1_mvp_lx_to_elf_via_elf_gen,
    run_d1_mvp_z_forge_to_clay,
    run_lxb_for_result,
    run_y0_self_host_module_pipeline_words,
    words_to_lxb,
)
from skylang.forge.lowering.z_to_y import lower_z_to_y
from skylang.loom.parser import parse_source
from skylang.forge.parser import parse_z_source
from skylang.clay.vm.aot_compiler import can_exec_elf
from skylang.clay.vm.isa import Opcode, decode_instruction
import pytest

ROOT = Path(__file__).resolve().parents[1]
F11J = ROOT / "bootstrap" / "y0" / "f11j_ts_stitch_words.json"
MVP_LX = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.lx"
MVP_Z = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.z"
Z4_SEALED = ROOT / "bootstrap" / "y0" / "z4_sealed_lower_words.json"
G2_LY = ROOT / "bootstrap" / "y0" / "mvp" / "g2_call2.ly"
LX_CLAY_EMIT = ROOT / "bootstrap" / "y0" / "lx_clay_emit.ly"

_CACHED_C1_ELF: bytes | None = None


def _host_lx_clay_ir_words(lx_text: str) -> list[int]:
    """Host Lark oracle for F11i clay IR (differential only)."""
    spec = importlib.util.spec_from_file_location(
        "test_lx_in_y_self_host",
        ROOT / "tests" / "test_lx_in_y_self_host.py",
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.host_lx_clay_ir_words(lx_text)


def _exec_elf(elf: bytes) -> subprocess.CompletedProcess:
    ok, reason = can_exec_elf(elf)
    if not ok:
        pytest.skip(reason)
    with tempfile.NamedTemporaryFile(delete=False) as temp_elf:
        temp_elf.write(elf)
        path = temp_elf.name
    try:
        os.chmod(path, 0o700)
        return subprocess.run(
            [path],
            capture_output=True,
            timeout=120,
        )
    finally:
        if os.path.exists(path):
            os.remove(path)


def _c1_elf(lx_text: str, z_text: str) -> bytes:
    global _CACHED_C1_ELF
    if _CACHED_C1_ELF is None:
        _CACHED_C1_ELF = run_c1_mvp_lx_to_elf_via_elf_gen(lx_text, z_text)
    return _CACHED_C1_ELF


def test_c0_f11j_ts_stitch_is_not_elf_or_load_bearing_compile():
    words = json.loads(F11J.read_text(encoding="utf-8"))["ts_stitch_words"]
    assert words[0] == 11014
    assert words[0] != 0x7F, "F11j must not look like ELF magic"
    assert len(words) < 32


def test_c1_mvp_lx_drives_triad_elf_eval42():
    """Mouth C1 / G3: mvp.lx + mvp.z → Call2 Clay → elf_gen → exit 42.

    Product witness: no host ``parse_source`` on the Loom path; no host
    ``parse_z_source`` / ``lower_z_to_y`` on the Forge path. Host Lark and
    ``z_to_y`` remain differential oracles only. F11j (11014) is not the emit.
    G3: product Clay is Forge ``f1`` + Loom harness naming ``f1`` — not canned n1d.
    """
    assert MVP_LX.is_file(), "bootstrap/y0/mvp/mvp.lx must exist"
    assert MVP_Z.is_file(), "bootstrap/y0/mvp/mvp.z must exist"
    lx_text = MVP_LX.read_text(encoding="utf-8")
    z_text = MVP_Z.read_text(encoding="utf-8")
    assert "ensure true" in lx_text
    assert "invariant" not in lx_text
    assert "view" not in lx_text
    assert "fast_add" in z_text
    emit_src = LX_CLAY_EMIT.read_text(encoding="utf-8")
    assert "20 + 22" not in emit_src
    assert "f1" in emit_src or "102" in emit_src  # harness names f1 (char print)

    def guard_parse_source(src: str):
        if src.strip() == lx_text.strip():
            raise AssertionError("host parse_source called on sealed mvp.lx")
        return parse_source(src)

    def guard_parse_z_source(src: str):
        if src.strip() == z_text.strip():
            raise AssertionError("host parse_z_source called on sealed mvp.z")
        return parse_z_source(src)

    def guard_lower_z_to_y(*args, **kwargs):
        raise AssertionError("host lower_z_to_y called on C1 witness path")

    with patch("skylang.loom.parser.parse_source", side_effect=guard_parse_source):
        with patch("skylang.forge.parser.parse_z_source", side_effect=guard_parse_z_source):
            with patch(
                "skylang.forge.lowering.z_to_y.lower_z_to_y",
                side_effect=guard_lower_z_to_y,
            ):
                hinge_words, clay_text, lower_words = run_c1_mvp_lx_forge_to_clay(
                    lx_text, z_text
                )
                pipeline_words = run_y0_self_host_module_pipeline_words(
                    clay_text, G2_MODULE_ENTRY_FID
                )
                elf = _c1_elf(lx_text, z_text)

    assert hinge_words[0] == F11I_CLAY_IR_MAGIC
    assert hinge_words[0] != 11014, "F11j TS stitch must not be the MVP hinge"
    assert hinge_words == _host_lx_clay_ir_words(lx_text)

    host_ly = lower_z_to_y(parse_z_source(z_text))
    assert "fn f1(a0, a1)" in host_ly
    assert clay_text.strip() == G2_LY.read_text(encoding="utf-8").strip()
    assert "fn f1(a0, a1)" in clay_text
    assert "return f1(20, 22)" in clay_text
    assert "20 + 22" not in clay_text

    _, d1_clay = run_d1_mvp_z_forge_to_clay(z_text)
    assert clay_text.strip().startswith(d1_clay.strip())

    expect_lower = json.loads(Z4_SEALED.read_text(encoding="utf-8"))["sealed_lower_words"]
    assert lower_words == [int(w) for w in expect_lower]

    ops = [decode_instruction(int(w)).opcode for w in pipeline_words]
    assert Opcode.CALL in ops
    assert Opcode.RET in ops
    assert len(pipeline_words) > 14
    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 42

    result = _exec_elf(elf)
    assert result.returncode == 42
    assert result.stdout == b"*"
