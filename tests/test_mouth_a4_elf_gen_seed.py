"""Mouth A4 / A-seed — seed native image of y0_elf_gen (host AOT of Clay).

Honesty: Python still parse_clay + aot_compiler to build the seed. The seed
compiles the A-n1d fixture and streams eval-42 ELF bytes to stdout.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from skylang.clay.vm.aot_compiler import can_exec_elf

ROOT = Path(__file__).resolve().parents[1]
SEED_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "elf_gen_seed.elf"


def _load_build_module():
    spec = importlib.util.spec_from_file_location(
        "build_elf_gen_seed",
        ROOT / "tooling" / "build_elf_gen_seed.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_CACHED_SEED_ELF: bytes | None = None


def _seed_elf() -> bytes:
    global _CACHED_SEED_ELF
    if _CACHED_SEED_ELF is None:
        if SEED_ELF.is_file():
            _CACHED_SEED_ELF = SEED_ELF.read_bytes()
        else:
            _CACHED_SEED_ELF = _load_build_module().build_elf_gen_seed()
    return _CACHED_SEED_ELF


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


def test_a4_elf_gen_seed_native_exec_returns_zero():
    result = _exec_elf(_seed_elf())
    assert result.returncode == 0


def test_a_seed_emits_n1d_eval42_elf():
    """TCB MVP A-seed: native seed streams A-n1d eval-42 ELF; OS-exec exit 42."""
    seed_run = _exec_elf(_seed_elf())
    assert seed_run.returncode == 0, seed_run.stderr.decode("utf-8", errors="replace")
    emitted = seed_run.stdout
    assert len(emitted) > 120
    assert emitted[:4] == b"\x7fELF"
    eval_run = _exec_elf(emitted)
    assert eval_run.returncode == 42
    assert eval_run.stdout == b""
