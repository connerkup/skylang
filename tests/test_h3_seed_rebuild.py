"""H3 / A5 — rebuild n1d eval-42 via native elf_gen seed (no aot_compiler).

Uses prebuilt ``elf_gen_seed.elf``. See docs/TCB_MVP.md.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from skylang.clay.bootstrap.ir_builder import run_h3_rebuild_n1d_via_seed
from skylang.clay.vm import aot_compiler
from skylang.clay.vm.interpreter import VirtualMachine

ROOT = Path(__file__).resolve().parents[1]
HRET3 = ROOT / "tooling" / "rebuild_hret3.sh"


def _exec_elf(elf: bytes) -> subprocess.CompletedProcess:
    ok, reason = aot_compiler.can_exec_elf(elf)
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


def test_h3_rebuild_n1d_via_seed_eval42_no_aot_no_vm():
    with patch.object(VirtualMachine, "run", side_effect=AssertionError("H3: no LXBVM")):
        with patch.object(
            aot_compiler,
            "aot_elf_from_instructions",
            side_effect=AssertionError("H3: no aot_compiler on rebuild"),
        ):
            elf = run_h3_rebuild_n1d_via_seed()
    result = _exec_elf(elf)
    assert result.returncode == 42


def test_h3_rebuild_hret3_script_uses_seed_not_fail_closed():
    text = HRET3.read_text(encoding="utf-8")
    assert "elf_gen_seed" in text
    assert "aot_compiler" in text
    if sys.platform != "linux" or platform.machine().lower() not in {"aarch64", "arm64"}:
        pytest.skip("rebuild_hret3.sh executes AArch64 Linux elf_gen_seed.elf")
    result = subprocess.run(
        ["bash", str(HRET3)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    out = ROOT / "bootstrap" / "y0" / "artifacts" / "hret3_n1d_eval42.elf"
    assert out.is_file()
    assert _exec_elf(out.read_bytes()).returncode == 42
