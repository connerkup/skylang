"""Mouth B — Clay text on the path (TCB MVP).

B0: file attach peel. B1: sealed .ly parsed in Y → Mouth A elf_gen.
See docs/MOUTH_B_CLAY_TEXT.md.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from skylang.clay.bootstrap.ir_builder import (
    module_subject_static_data,
    module_subject_static_data_from_path,
    parse_module_subject_static_data,
    run_b1_sealed_ly_pipeline_insn_words_from_path,
    run_b1_sealed_ly_to_elf_via_elf_gen,
    run_lxb_for_result,
    words_to_lxb,
)
from skylang.loom.parser import parse_clay as host_parse_clay
from skylang.clay.vm.aot_compiler import can_exec_elf
import pytest

ROOT = Path(__file__).resolve().parents[1]
N1D = ROOT / "bootstrap" / "y0" / "native_wedge_n1d.ly"

_CACHED_B1_ELF: bytes | None = None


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


def _b1_elf() -> bytes:
    global _CACHED_B1_ELF
    if _CACHED_B1_ELF is None:
        _CACHED_B1_ELF = run_b1_sealed_ly_to_elf_via_elf_gen(N1D, 0)
    return _CACHED_B1_ELF


def test_b0_module_subject_static_data_from_path_matches_memory():
    """File-read attach bytes match in-memory attach (still host-staged)."""
    text = N1D.read_text(encoding="utf-8")
    mem = module_subject_static_data(text, 0)
    disk = module_subject_static_data_from_path(N1D, 0)
    assert disk == mem
    entry, got = parse_module_subject_static_data(disk)
    assert entry == 0
    assert got == text


def test_b1_sealed_ly_feeds_mouth_a_without_host_parse_clay():
    """Mouth B1: sealed n1d .ly from disk → Y module pipeline → elf_gen → exit 42.

    Product witness: subject never passes through host ``parse_clay``. Host
    ``parse_clay`` may still stage ``y0_elf_gen.ly`` driver (oracle path).
    """
    subject_text = N1D.read_text(encoding="utf-8")

    def guard_parse_clay(src: str):
        if src.strip() == subject_text.strip():
            raise AssertionError("host parse_clay called on sealed subject .ly")
        return host_parse_clay(src)

    with patch(
        "skylang.clay.bootstrap.ir_builder.parse_clay",
        side_effect=guard_parse_clay,
    ):
        pipeline_words = run_b1_sealed_ly_pipeline_insn_words_from_path(N1D, 0)
        elf = _b1_elf()

    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 42
    assert len(pipeline_words) == 14

    result = _exec_elf(elf)
    assert result.returncode == 42
    assert result.stdout == b"*"
