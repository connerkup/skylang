"""Medusa G4 — Plane A W-class seal of ReserveStock available joint.

Sealed Call2 Sub(stocked, reserved); named compile seed → ELF 42.
Does not put golden.lx on the machine path. See docs/GOLDEN_KERNEL_MEDUSA.md.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))

from golden_medusa_g4 import (  # noqa: E402
    CLAY_PATH,
    G4_ENTRY_FID,
    G4_EVAL,
    GOLDEN_LX,
    HINGE_PATH,
    PLANE_A,
    SEAL_PATH,
    SEED_ELF,
    load_g4_sealed_clay,
    load_g4_sealed_insn_words,
    run_g4_to_elf_via_native_seed,
    sealed_g4_words_sha256,
)
from skylang.clay.bootstrap.ir_builder import (  # noqa: E402
    run_lxb_for_result,
    run_y0_self_host_module_pipeline_words,
    words_to_lxb,
)
from skylang.clay.vm.interpreter import VirtualMachine  # noqa: E402
from skylang.clay.vm.isa import Opcode, decode_instruction  # noqa: E402
from skylang.clay.vm.aot_compiler import can_exec_elf  # noqa: E402
import pytest  # noqa: E402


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


def test_g4_seal_manifest_and_correspondence():
    seal = json.loads(SEAL_PATH.read_text(encoding="utf-8"))
    assert seal["rung"] == "G4"
    assert seal["critical_command"] == "ReserveStock"
    assert seal["sealed_joint"] == "available"
    assert HINGE_PATH.is_file()
    assert SEED_ELF.is_file()
    golden = GOLDEN_LX.read_text(encoding="utf-8")
    assert "(level.stockedQuantity - level.reservedQuantity)" in golden
    hinge = HINGE_PATH.read_text(encoding="utf-8")
    assert "ReserveAvailable" in hinge
    assert "contract Available" in hinge


def test_g4_sealed_clay_is_call2_sub_not_canned_n1d():
    clay = load_g4_sealed_clay()
    assert "fn available(a0, a1)" in clay
    assert "return (a0 - a1)" in clay
    assert "return available(50, 8)" in clay
    assert "50 - 8" not in clay
    assert "20 + 22" not in clay
    assert clay.strip() == CLAY_PATH.read_text(encoding="utf-8").strip()


def test_g4_sealed_words_match_live_pipeline_and_eval42():
    clay = load_g4_sealed_clay()
    sealed = load_g4_sealed_insn_words()
    live = run_y0_self_host_module_pipeline_words(clay, G4_ENTRY_FID)
    assert live == sealed
    assert run_lxb_for_result(words_to_lxb(sealed)) == G4_EVAL
    ops = [decode_instruction(int(w)).opcode for w in sealed]
    assert Opcode.CALL in ops
    assert Opcode.RET in ops
    assert Opcode.SUB in ops


def test_g4_native_seed_elf_eval42_no_vm_no_parse_clay_no_fresh_aot():
    with patch.object(VirtualMachine, "run", side_effect=AssertionError("G4: no LXBVM")):
        with patch(
            "skylang.clay.bootstrap.ir_builder.parse_clay",
            side_effect=AssertionError("G4: no parse_clay"),
        ):
            with patch(
                "skylang.clay.vm.aot_compiler.aot_elf_from_instructions",
                side_effect=AssertionError("G4: no fresh AOT"),
            ):
                elf = run_g4_to_elf_via_native_seed()
    result = _exec_elf(elf)
    assert result.returncode == G4_EVAL
    assert result.stdout == b"*"


def test_g4_does_not_claim_golden_lx_on_machine_path():
    seal = json.loads(SEAL_PATH.read_text(encoding="utf-8"))
    claims = " ".join(seal["does_not_claim"]).lower()
    assert "golden.lx" in claims
    assert "parity" in claims
    # hinge is F11-shaped totality stub — not a substitute for golden.lx emit
    assert "fabrics" not in HINGE_PATH.read_text(encoding="utf-8")
    assert "ReserveStock" not in HINGE_PATH.read_text(encoding="utf-8")


def test_g4_words_sha_matches_meta():
    meta = json.loads((PLANE_A / "g4_available_compile_seed_meta.json").read_text())
    assert meta["words_sha256"] == sealed_g4_words_sha256()
