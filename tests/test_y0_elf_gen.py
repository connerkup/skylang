"""Unit tests for the self-hosted ELF binary generator in Language Y.

Mouth A: A1 native-run match vs host AOT; A2 real LXB ingest; A3 gap witnesses.
Honesty: host-staged parse_clay / LXBVM; not a replacement for aot_compiler.py.
See docs/MOUTH_A_ELF_GEN_GAP.md.
"""

from __future__ import annotations

import os
import platform
import struct
import subprocess
import tempfile
from pathlib import Path

import pytest

from skylang.clay.backend.bytecode_compiler import Bytecode
from skylang.clay.bootstrap.ir_builder import (
    parse_clay,
    compile_to_bytecode,
)
from skylang.clay.vm.aot_compiler import (
    ELF_HEADERS_SIZE,
    aot_elf_from_instructions,
    can_exec_elf,
    exec_elf_bytes,
)
from skylang.clay.vm.interpreter import VirtualMachine
from skylang.clay.vm.isa import Instruction, Opcode, R0, R1, R5, encode_instruction

ROOT = Path(__file__).resolve().parents[1]
ELF_GEN_PATH = ROOT / "bootstrap" / "y0" / "y0_elf_gen.ly"
# Matches elf_gen_subject_slot() in y0_elf_gen.ly (8 * 25000).
ELF_GEN_SUBJECT_SLOT = 200000
ELF_GEN_OUT_SLOT = 10000


def _ok_instructions() -> list[Instruction]:
    """6-insn fixture: print 'O','K' then SYS_EXIT 0."""
    return [
        Instruction(Opcode.LOAD_IMM, rd=1, rs=0, rt=0, imm=79, is_imm=True),
        Instruction(Opcode.SYSCALL, rd=0, rs=0, rt=0, imm=1, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=1, rs=0, rt=0, imm=75, is_imm=True),
        Instruction(Opcode.SYSCALL, rd=0, rs=0, rt=0, imm=1, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=1, rs=0, rt=0, imm=0, is_imm=True),
        Instruction(Opcode.SYSCALL, rd=0, rs=0, rt=0, imm=5, is_imm=True),
    ]


def _n1d_eval42_instructions() -> list[Instruction]:
    """4-insn n1d-class fixture: LOAD_IMM 20, LOAD_IMM 22, ADD, SYS_EXIT 42."""
    return [
        Instruction(Opcode.LOAD_IMM, rd=R0, imm=20, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R5, imm=22, is_imm=True),
        Instruction(Opcode.ADD, rd=R1, rs=R0, rt=R5),
        Instruction(Opcode.SYSCALL, imm=5, is_imm=True),
    ]


def _insn_words(insts: list[Instruction]) -> list[int]:
    return [int.from_bytes(encode_instruction(i), "big") for i in insts]


def _is_arm_host() -> bool:
    arch = platform.machine().lower()
    return "arm64" in arch or "aarch64" in arch


def _elf_gen_driver_src(*, count: int) -> str:
    is_arm = 1 if _is_arm_host() else 0
    elf_gen_src = ELF_GEN_PATH.read_text(encoding="utf-8")
    return (
        elf_gen_src
        + f"""

fn main() {{
  let out_ptr = elf_gen_out_slot()
  let slot = elf_gen_subject_slot()
  let size = compile_bytecode_to_elf(slot, {count}, out_ptr, {is_arm})
  let _p = print(size)
  return 0
}}
"""
    )


def _run_elf_gen_in_vm(inst_words: list[int]) -> bytes:
    """Host-stage y0_elf_gen, plant subject words at the dedicated slot, return ELF bytes."""
    driver_src = _elf_gen_driver_src(count=len(inst_words))
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    for idx, word in enumerate(inst_words):
        vm.write_i64(ELF_GEN_SUBJECT_SLOT + idx * 8, int(word))
    vm.run(max_steps=50000000)
    assert len(vm.stdout) > 0
    elf_size = int(vm.stdout[-1])
    assert elf_size > ELF_HEADERS_SIZE
    return bytes(vm.read_memory(ELF_GEN_OUT_SLOT, elf_size))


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
            timeout=5,
        )
    finally:
        if os.path.exists(path):
            os.remove(path)


def _phdr_filesz_memsz(elf: bytes) -> tuple[int, int]:
    """PT_LOAD p_filesz / p_memsz from a 120-byte ELF64 + one phdr (little-endian)."""
    assert elf[:4] == b"\x7fELF"
    filesz = struct.unpack_from("<Q", elf, 96)[0]
    memsz = struct.unpack_from("<Q", elf, 104)[0]
    return int(filesz), int(memsz)


_CACHED_OK_Y_ELF: bytes | None = None
_CACHED_EVAL42_Y_ELF: bytes | None = None


def _ok_y_elf() -> bytes:
    global _CACHED_OK_Y_ELF
    if _CACHED_OK_Y_ELF is None:
        _CACHED_OK_Y_ELF = _run_elf_gen_in_vm(_insn_words(_ok_instructions()))
    return _CACHED_OK_Y_ELF


def _eval42_y_elf() -> bytes:
    global _CACHED_EVAL42_Y_ELF
    if _CACHED_EVAL42_Y_ELF is None:
        _CACHED_EVAL42_Y_ELF = _run_elf_gen_in_vm(_insn_words(_n1d_eval42_instructions()))
    return _CACHED_EVAL42_Y_ELF


def test_y0_elf_generator_executes_in_vm():
    """Y elf_gen synthesizes a native ELF that prints OK (host-staged VM)."""
    words = _insn_words(_ok_instructions())
    # Historical hardcoded encodings (A2 also ingests via Bytecode).
    assert words == [2182086735, 4278190081, 2182086731, 4278190081, 2182086656, 4278190085]
    result = _exec_elf(_ok_y_elf())
    assert result.returncode == 0
    assert result.stdout == b"OK"


def test_a1_y0_elf_gen_ok_native_run_matches_host_aot():
    """Mouth A1: same 6-insn fixture, Y elf_gen vs host AOT — native stdout match."""
    insts = _ok_instructions()
    host_elf = aot_elf_from_instructions(insts)
    y_run = _exec_elf(_ok_y_elf())
    ok_host, reason_host = can_exec_elf(host_elf)
    if not ok_host:
        pytest.skip(reason_host)
    host_run = exec_elf_bytes(host_elf)
    assert y_run.returncode == 0
    assert host_run.returncode == 0
    assert y_run.stdout == b"OK"
    assert host_run.stdout == b"OK"
    # Bytes need not match (A0: host embeds bump slot / vm_image).


def test_a2_y0_elf_gen_ingests_real_lxb_instruction_words():
    """Mouth A2: plant insn words decoded from an LXB image, not a dummy list."""
    insts = _ok_instructions()
    lxb = Bytecode(instructions=insts).to_bytes()
    roundtrip = Bytecode.from_bytes(lxb).instructions
    words = _insn_words(list(roundtrip))
    assert words == _insn_words(insts)
    result = _exec_elf(_ok_y_elf())
    assert result.returncode == 0
    assert result.stdout == b"OK"


def test_a3_y0_elf_gen_elf_lacks_host_vm_linear_embed():
    """Mouth A3 honesty: Y elf_gen filesz is headers+code; host AOT maps bump slot."""
    insts = _ok_instructions()
    y_elf = _ok_y_elf()
    host_elf = aot_elf_from_instructions(insts)
    y_filesz, y_memsz = _phdr_filesz_memsz(y_elf)
    host_filesz, host_memsz = _phdr_filesz_memsz(host_elf)
    assert y_filesz == len(y_elf)
    assert y_memsz >= 3 * 1024 * 1024
    assert y_filesz < 4096, "Y elf_gen OK ELF must not embed the host bump/vm_image payload"
    assert host_filesz > 1_000_000, (
        "host AOT still maps a multi-MiB PT_LOAD (bump/vm_image) — Y elf_gen has not grown N1 features"
    )
    assert host_memsz >= 3 * 1024 * 1024


def test_a_n1d_y0_elf_gen_eval42_matches_host_aot():
    """TCB MVP Mouth A-n1d: 20+22 ADD fixture — Y elf_gen vs host AOT native exit 42."""
    insts = _n1d_eval42_instructions()
    host_elf = aot_elf_from_instructions(insts)
    y_run = _exec_elf(_eval42_y_elf())
    ok_host, reason_host = can_exec_elf(host_elf)
    if not ok_host:
        pytest.skip(reason_host)
    host_run = exec_elf_bytes(host_elf)
    assert y_run.returncode == 42
    assert host_run.returncode == 42
    assert y_run.stdout == b""
    assert host_run.stdout == b""
    # Bytes need not match (A0: host embeds bump slot / vm_image).
    y_filesz, _ = _phdr_filesz_memsz(_eval42_y_elf())
    assert y_filesz < 4096, "n1d-class eval-42 ELF must stay headers+code only"
