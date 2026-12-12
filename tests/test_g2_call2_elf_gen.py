"""G2 — elf_gen native Call2 ``main { return f1(20, 22) }`` exit 42.

Forge ``z_clay_emit`` supplies host-differential ``f1``; a named harness calls it.
Not canned n1d ``return 20 + 22``. Not N3 LXB parity. Not TCB MVP witnessed.
See docs/TCB_MVP.md.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from skylang.clay.bootstrap.ir_builder import (
    G2_MODULE_ENTRY_FID,
    g2_call2_clay_from_forge,
    run_g2_fast_add_call2_to_elf_via_elf_gen,
    run_lxb_for_result,
    words_to_lxb,
)
from skylang.loom.parser import parse_clay as host_parse_clay
from skylang.forge.parser import parse_z_source
from skylang.clay.vm.aot_compiler import can_exec_elf
from skylang.clay.vm.isa import Opcode, decode_instruction
import pytest

ROOT = Path(__file__).resolve().parents[1]
MVP_Z = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.z"
G2_LY = ROOT / "bootstrap" / "y0" / "mvp" / "g2_call2.ly"

_CACHED_G2: tuple[str, list[int], bytes] | None = None


def _exec_elf(elf: bytes) -> subprocess.CompletedProcess:
    ok, reason = can_exec_elf(elf)
    if not ok:
        pytest.skip(reason)
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp.write(elf)
        path = tmp.name
    try:
        os.chmod(path, 0o700)
        return subprocess.run([path], capture_output=True, timeout=5)
    finally:
        if os.path.exists(path):
            os.remove(path)


def _g2() -> tuple[str, list[int], bytes]:
    global _CACHED_G2
    if _CACHED_G2 is None:
        z_text = MVP_Z.read_text(encoding="utf-8")
        _CACHED_G2 = run_g2_fast_add_call2_to_elf_via_elf_gen(
            z_text, max_steps=200_000_000
        )
    return _CACHED_G2


def test_g2_fast_add_call2_elf_eval42():
    """G2: Forge f1 + main Call2 → Y pipeline → elf_gen → OS-exec exit 42."""
    z_text = MVP_Z.read_text(encoding="utf-8")
    sealed = G2_LY.read_text(encoding="utf-8")
    assert "fn f1(a0, a1)" in sealed
    assert "return f1(20, 22)" in sealed
    assert "20 + 22" not in sealed
    assert "fast_add" in z_text

    def guard_parse_z_source(src: str):
        if src.strip() == z_text.strip():
            raise AssertionError("host parse_z_source called on sealed mvp.z")
        return parse_z_source(src)

    def guard_parse_clay(src: str):
        if "fn f1(a0, a1)" in src and "return f1(20, 22)" in src and "elf_gen" not in src:
            raise AssertionError("host parse_clay called on G2 subject Clay")
        return host_parse_clay(src)

    with patch("skylang.forge.parser.parse_z_source", side_effect=guard_parse_z_source):
        with patch(
            "skylang.clay.bootstrap.ir_builder.parse_clay",
            side_effect=guard_parse_clay,
        ):
            composed = g2_call2_clay_from_forge(z_text)
            clay_text, pipeline_words, elf = _g2()

    assert G2_MODULE_ENTRY_FID == 2
    assert composed.strip() == sealed.strip()
    assert clay_text.strip() == sealed.strip()
    assert "fn f1(a0, a1)" in clay_text
    assert "(a0 + a1)" in clay_text
    assert "return f1(20, 22)" in clay_text
    assert "20 + 22" not in clay_text

    ops = [decode_instruction(int(w)).opcode for w in pipeline_words]
    assert Opcode.CALL in ops
    assert Opcode.RET in ops
    assert len(pipeline_words) > 14
    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 42

    result = _exec_elf(elf)
    assert result.returncode == 42
    assert result.stdout == b"*"
