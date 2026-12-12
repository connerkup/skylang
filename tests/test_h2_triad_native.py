"""H2 — triad peel: sealed MVP → product ELF without triad parse_clay / LXBVM.

Sealed ``g2_call2.ly`` + ``g2_call2_insn_words.json`` + native elf_gen seed.
See docs/TCB_MVP.md.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from skylang.clay.bootstrap.ir_builder import (
    load_h2_sealed_g2_insn_words,
    run_c1_mvp_lx_forge_to_clay,
    run_h2_mvp_lx_z_to_product_clay,
    run_h2_mvp_to_elf_via_native_seed,
    run_lxb_for_result,
    words_to_lxb,
)
from skylang.loom.parser import parse_clay
from skylang.clay.vm.aot_compiler import can_exec_elf
from skylang.clay.vm.interpreter import VirtualMachine
import pytest

ROOT = Path(__file__).resolve().parents[1]
MVP_LX = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.lx"
MVP_Z = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.z"
G2_LY = ROOT / "bootstrap" / "y0" / "mvp" / "g2_call2.ly"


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


def test_h2_sealed_product_clay_matches_live_c1():
    lx = MVP_LX.read_text(encoding="utf-8")
    z = MVP_Z.read_text(encoding="utf-8")
    with patch(
        "skylang.clay.bootstrap.ir_builder.parse_clay",
        side_effect=AssertionError("H2 product clay must not parse_clay triad drivers"),
    ):
        product = run_h2_mvp_lx_z_to_product_clay(lx, z)
    _, live, _ = run_c1_mvp_lx_forge_to_clay(lx, z)
    assert product.strip() == live.strip()
    assert product.strip() == G2_LY.read_text(encoding="utf-8").strip()


def test_h2_mvp_native_seed_elf_eval42_no_vm_no_parse_clay():
    words = load_h2_sealed_g2_insn_words()
    assert run_lxb_for_result(words_to_lxb(words)) == 42

    with patch.object(VirtualMachine, "run", side_effect=AssertionError("H2: no LXBVM")):
        with patch(
            "skylang.clay.bootstrap.ir_builder.parse_clay",
            side_effect=AssertionError("H2: no parse_clay"),
        ):
            elf = run_h2_mvp_to_elf_via_native_seed()
    result = _exec_elf(elf)
    assert result.returncode == 42
    assert result.stdout == b"*"
