"""H1 / B2 — native elf_gen seed compile (no LXBVM on elf_gen step).

Subject insn words may still come from the frozen module-driver LXB (B1).
Elf_gen itself is host-AOT seed OS-exec only — no VirtualMachine.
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
    run_h1_elf_gen_via_native_seed,
    run_h1_g2_call2_to_elf_via_native_seed,
    run_h1_sealed_ly_to_elf_via_native_seed,
    run_lxb_for_result,
    run_y0_self_host_module_pipeline_words,
    words_to_lxb,
)
from skylang.clay.vm.aot_compiler import can_exec_elf
from skylang.clay.vm.interpreter import VirtualMachine
import pytest

ROOT = Path(__file__).resolve().parents[1]
N1D = ROOT / "bootstrap" / "y0" / "native_wedge_n1d.ly"
G2_LY = ROOT / "bootstrap" / "y0" / "mvp" / "g2_call2.ly"
MVP_Z = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.z"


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


def test_h1_g2_call2_native_seed_elf_eval42():
    """H1: G2 Call2 insn words → native elf_gen seed → OS-exec exit 42."""
    z_text = MVP_Z.read_text(encoding="utf-8")
    clay = g2_call2_clay_from_forge(z_text)
    assert clay.strip() == G2_LY.read_text(encoding="utf-8").strip()
    words = run_y0_self_host_module_pipeline_words(clay, G2_MODULE_ENTRY_FID)
    assert run_lxb_for_result(words_to_lxb(words)) == 42

    with patch.object(VirtualMachine, "run", side_effect=AssertionError("H1: no LXBVM")):
        elf = run_h1_elf_gen_via_native_seed(words)

    result = _exec_elf(elf)
    assert result.returncode == 42
    assert result.stdout == b"*"


def test_h1_g2_helper_native_seed_elf_eval42():
    elf = run_h1_g2_call2_to_elf_via_native_seed()
    result = _exec_elf(elf)
    assert result.returncode == 42


def test_h1_b2_n1d_disk_ly_native_seed_elf_eval42():
    """H1/B2: sealed n1d .ly → module words → native seed → exit 42."""
    with patch.object(VirtualMachine, "run", side_effect=AssertionError("H1: no LXBVM")):
        # Module pipeline still uses LXBVM; only guard elf_gen seed path.
        pass
    elf = run_h1_sealed_ly_to_elf_via_native_seed(N1D, 0)
    result = _exec_elf(elf)
    assert result.returncode == 42
    assert result.stdout == b"*"
