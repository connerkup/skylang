"""B3-lite — named mvp_compile_seed.elf; no fresh AOT / parse_clay / VM on witness.

See docs/TCB_MVP.md · docs/MOUTH_B_CLAY_TEXT.md.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from skylang.clay.bootstrap.ir_builder import (
    load_mvp_compile_seed_bytes,
    run_h2_mvp_to_elf_via_native_seed,
    run_w_compile_mvp_via_native,
    sealed_g2_words_sha256,
)
from skylang.clay.vm import aot_compiler
from skylang.clay.vm.interpreter import VirtualMachine
import pytest

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "bootstrap" / "y0" / "artifacts" / "mvp_compile_seed.elf"
META = ROOT / "bootstrap" / "y0" / "artifacts" / "mvp_compile_seed_meta.json"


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


def test_b3_lite_named_seed_exists_and_meta_matches_sealed_words():
    assert SEED.is_file()
    assert META.is_file()
    meta = json.loads(META.read_text(encoding="utf-8"))
    assert meta["words_sha256"] == sealed_g2_words_sha256()
    assert meta["eval"] == 42
    assert meta["s1_eq_s0"] is False


def test_b3_lite_load_seed_fail_closed_on_hash_drift():
    with patch(
        "skylang.clay.bootstrap.ir_builder.sealed_g2_words_sha256",
        return_value="0" * 64,
    ):
        try:
            load_mvp_compile_seed_bytes()
            raise AssertionError("expected drift fail-closed")
        except AssertionError as exc:
            assert "drifted" in str(exc)


def test_b3_lite_h2_product_elf_no_parse_clay_no_aot_no_vm():
    with patch(
        "skylang.clay.bootstrap.ir_builder.parse_clay",
        side_effect=AssertionError("B3-lite: no parse_clay"),
    ):
        with patch.object(
            aot_compiler,
            "aot_elf_from_instructions",
            side_effect=AssertionError("B3-lite: no aot_compiler"),
        ):
            with patch.object(
                VirtualMachine, "run", side_effect=AssertionError("B3-lite: no LXBVM")
            ):
                elf = run_h2_mvp_to_elf_via_native_seed()
    result = _exec_elf(elf)
    assert result.returncode == 42
    assert result.stdout == b"*"


def test_b3_lite_w_compile_via_named_seed_no_host_staging():
    with patch(
        "skylang.clay.bootstrap.ir_builder.parse_clay",
        side_effect=AssertionError("B3-lite W: no parse_clay"),
    ):
        with patch.object(
            aot_compiler,
            "aot_elf_from_instructions",
            side_effect=AssertionError("B3-lite W: no aot"),
        ):
            with patch.object(
                VirtualMachine, "run", side_effect=AssertionError("B3-lite W: no VM")
            ):
                product = run_w_compile_mvp_via_native()
    assert product[:4] == b"\x7fELF"
    assert _exec_elf(product).returncode == 42
