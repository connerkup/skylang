"""Wedge-shrink witnesses: native AOT exec of LXB without Python VirtualMachine.

Rung: Clay/self-host pipeline (or host) produces .lxb → AOT ELF → OS exec.
Python still stages compile/AOT; the *running* artifact does not use
``VirtualMachine``. See docs/TCB_AND_SELF_HOST_ALTITUDE.md.

CALL/RET: AArch64 uses VM-faithful x12 push/pop (nested-safe). Relocations
apply to CALL as well as JUMP/JEQ (missing CALL reloc was the prior hang).
STORE/LOAD reg-offset: both AArch64 and x86_64 (SIB) match VM spill semantics.
N1a: LXB ``static_data`` embedded in ELF; real bump ``SYS_ALLOC`` past code+static.
N1b: full 2MiB VM-linear window (BSS) + high linear ``vm_plants`` for pack/scratch-scale peeks.
N1c: opt-in ``sys_print_words`` AOT mode — full i64 SYS_PRINT capture vs Python ``vm.stdout``.
N1d: tiny module-pipeline slice — ``static_data`` peek + sealed fingerprint (word count + eval) vs Python VM; host-staged pipeline.
N2a: real module-pipeline insn words (``words_to_lxb``) AOT-exec with ``sys_print_words`` vs Python VM; not fingerprint.
N2b: thicker declared module subject (multi-fn + match + nested calls) via same pipeline; not full driver.
N2c: frozen module driver + subject attach — partial native smoke (stdout/fingerprint) vs Python VM; not full C1-on-native.
N3a: frozen driver + N2b-class subject — native stdout matches VM (AArch64 [r13±imm] spill fix); not full C1-on-native.
N3b: frozen driver + codegen/C1o-scale slice — native stdout matches VM; not full y0_codegen / not zero-Python.
N3c: frozen driver + full y0_codegen.ly closed-loop — native stdout matches VM; still host-staged AOT / not zero-Python.
N3d: multi-fixture C1s–C1x closed-loop suite — shared harness, frozen driver AOT vs Python VM; not zero-Python.
"""

from __future__ import annotations

import platform
import struct
import sys

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or platform.machine().lower() not in {"aarch64", "arm64"},
    reason="N1–N3 native wedge targets Linux aarch64 ABI",
)

from skylang.clay.backend.bytecode_compiler import Bytecode
from skylang.clay.bootstrap.ir_builder import (
    _C1O_WEDGE_PATH,
    _CODEGEN_PATH,
    _N1D_WEDGE_PATH,
    C1O_MODULE_ENTRY_FID,
    C1O_PIPELINE_WORD_COUNT,
    CODEGEN_MODULE_ENTRY_FID,
    CODEGEN_PIPELINE_WORD_COUNT,
    N2B_MODULE_ENTRY_FID,
    _N2B_WEDGE_PATH,
    build_n1d_module_pipeline_slice_lxb,
    build_n2a_module_pipeline_lxb,
    build_n2b_module_pipeline_lxb,
    build_n2c_frozen_driver_lxb,
    n3d_closed_loop_wedge_text,
    N3D_CLOSED_LOOP_FIXTURES,
    run_lxb_for_result,
    run_y0_self_host_module_pipeline_words,
    run_y0_self_host_pipeline_words,
    words_to_lxb,
)
from skylang.clay.vm.aot_compiler import (
    AOTCompiler,
    aot_elf_from_instructions,
    decode_native_print_words,
    emit_load_imm_wide,
    exec_elf_bytes,
    run_frozen_driver_native_print_words,
    run_lxb_native_print_byte,
    run_lxb_native_print_words,
    sealed_stdout_fingerprint,
    witness_frozen_driver_native_matches_vm,
    x86_load_store_reg_offset,
)
from skylang.clay.vm.interpreter import Instruction, Opcode, VirtualMachine
from skylang.clay.vm.isa import R0, R1, R6, R8, SyscallCode


def _native_matches_vm(instructions: list[Instruction]) -> None:
    vm = VirtualMachine()
    vm.load_program(instructions)
    vm.run(max_steps=100_000)
    assert vm.stdout, "fixture must SYS_PRINT at least once"
    expected = [int(x) & 0xFF for x in vm.stdout]
    proc = exec_elf_bytes(aot_elf_from_instructions(instructions), timeout=5.0)
    assert proc.returncode == 0
    assert list(proc.stdout) == expected


def _n1a_static_alloc_program() -> tuple[list[Instruction], bytes]:
    """Hand LXB: peek one static word, two SYS_ALLOCs, store/load round-trip, print."""
    static_value = 17
    static_data = struct.pack("<q", static_value)
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=2, imm=0),  # patched below
        Instruction(Opcode.LOAD, rd=5, rs=2, imm=0, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=8, is_imm=True),
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ALLOC, is_imm=True),
        Instruction(Opcode.STORE, rd=0, rs=5, imm=0, is_imm=True),
        Instruction(Opcode.SUB_IMM, rd=2, rs=0, imm=0, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=8, is_imm=True),
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ALLOC, is_imm=True),
        Instruction(Opcode.LOAD, rd=0, rs=2, imm=0, is_imm=True),
        Instruction(Opcode.ADD, rd=1, rs=0, rt=5),
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0, is_imm=True),
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True),
    ]
    static_addr = len(instructions) * 4
    instructions[0] = Instruction(Opcode.LOAD_IMM, rd=2, imm=static_addr, is_imm=True)
    return instructions, static_data


def test_n1a_static_data_and_bump_alloc_native_matches_vm():
    """N1a: embedded static_data peek + bump SYS_ALLOC store/load vs Python VM."""
    instructions, static_data = _n1a_static_alloc_program()
    lxb = Bytecode(instructions=instructions, static_data=static_data).to_bytes()

    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=100_000)
    assert vm.stdout == [34]

    proc = exec_elf_bytes(
        aot_elf_from_instructions(instructions, static_data=static_data),
        timeout=5.0,
    )
    assert proc.returncode == 0
    assert list(proc.stdout) == [34]


# pack_base scale from module_closed_loop_meta.json; scratch region ~1.5MiB VM-linear.
N1B_PACK_BASE = 150476
N1B_SCRATCH_LINEAR = 1572864


def _n1b_high_linear_program() -> tuple[list[Instruction], dict[int, bytes]]:
    """Hand LXB: peek planted words at pack_base + scratch-scale linear addrs, print sum."""
    plants = {
        N1B_PACK_BASE: struct.pack("<q", 42),
        N1B_SCRATCH_LINEAR: struct.pack("<q", 17),
    }
    instructions: list[Instruction] = []
    instructions.extend(emit_load_imm_wide(2, N1B_PACK_BASE))
    instructions.append(Instruction(Opcode.LOAD, rd=5, rs=2, imm=0, is_imm=True))
    instructions.extend(emit_load_imm_wide(2, N1B_SCRATCH_LINEAR))
    instructions.append(Instruction(Opcode.LOAD, rd=6, rs=2, imm=0, is_imm=True))
    instructions.extend(
        [
            Instruction(Opcode.ADD, rd=1, rs=5, rt=6),
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True),
            Instruction(Opcode.LOAD_IMM, rd=1, imm=0, is_imm=True),
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True),
        ]
    )
    return instructions, plants


def test_n1b_high_linear_addr_native_matches_vm():
    """N1b: pack_base + scratch-scale linear peeks vs Python VM (2MiB window)."""
    instructions, plants = _n1b_high_linear_program()
    lxb = Bytecode(instructions=instructions).to_bytes()

    vm = VirtualMachine()
    vm.load_program(lxb)
    for addr, blob in plants.items():
        vm.write_memory(addr, blob)
    vm.run(max_steps=100_000)
    assert vm.stdout == [59]

    proc = exec_elf_bytes(
        aot_elf_from_instructions(instructions, vm_plants=plants),
        timeout=5.0,
    )
    assert proc.returncode == 0
    assert list(proc.stdout) == [59]


# Words deliberately >255; exercises word-width native capture (N1c).
N1C_PRINT_WORDS = [300, 1000, 65536, 150476]


def _n1c_word_print_program() -> list[Instruction]:
    """Hand LXB: several SYS_PRINT words all >255."""
    instructions: list[Instruction] = []
    for word in N1C_PRINT_WORDS:
        instructions.extend(emit_load_imm_wide(1, word))
        instructions.append(
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True)
        )
    instructions.extend(
        [
            Instruction(Opcode.LOAD_IMM, rd=1, imm=0, is_imm=True),
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True),
        ]
    )
    return instructions


def test_n1c_word_print_native_matches_vm():
    """N1c: i64 SYS_PRINT words (>255) vs Python vm.stdout ints."""
    instructions = _n1c_word_print_program()
    lxb = Bytecode(instructions=instructions).to_bytes()

    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=100_000)
    assert vm.stdout == N1C_PRINT_WORDS

    proc = exec_elf_bytes(
        aot_elf_from_instructions(instructions, sys_print_words=True),
        timeout=5.0,
    )
    assert proc.returncode == 0
    assert decode_native_print_words(proc.stdout) == N1C_PRINT_WORDS
    assert run_lxb_native_print_words(lxb) == N1C_PRINT_WORDS


def test_n2c_frozen_driver_partial_native_smoke():
    """N2c: frozen driver + subject attach — native partial smoke vs Python VM.

    Host stages ``y0c_module_closed_loop.lxb`` with ``native_wedge_n1d.ly``
    ``static_data``; native AOT captures driver stdout (pipeline insn words),
    first-print prefix, and sealed fingerprint vs Python ``VirtualMachine``.
    Not full C1 eval-on-native / not zero-Python / not 37k-word end-to-end claim.
    """
    wedge = _N1D_WEDGE_PATH.read_text(encoding="utf-8")
    lxb = build_n2c_frozen_driver_lxb(wedge, 0)

    pipeline_words = run_y0_self_host_module_pipeline_words(wedge, 0)
    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 42

    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=50_000_000)
    expected = [int(x) for x in vm.stdout]
    assert len(expected) == len(pipeline_words)

    native = run_frozen_driver_native_print_words(lxb)
    assert native == expected
    assert native[:3] == expected[:3]
    assert sealed_stdout_fingerprint(native) == sealed_stdout_fingerprint(expected)


def test_n3c_frozen_driver_full_codegen_native():
    """N3c: frozen driver + full y0_codegen.ly closed-loop — native stdout matches Python VM.

    Host stages ``y0c_module_closed_loop.lxb`` with full
    ``y0_codegen.ly`` subject (**30938** pipeline words; entry fid **235**).
    Native AOT ``sys_print_words`` captures full driver stdout vs Python
    ``VirtualMachine``. Sealed fingerprint witness. Phase 1 exit lamp.
    Still host-staged AOT — not zero-Python / not host retirement.
    """
    wedge = _CODEGEN_PATH.read_text(encoding="utf-8")
    entry_fid = CODEGEN_MODULE_ENTRY_FID
    lxb = build_n2c_frozen_driver_lxb(wedge, entry_fid)

    pipeline_words = run_y0_self_host_module_pipeline_words(
        wedge, entry_fid, max_steps=400_000_000
    )
    assert len(pipeline_words) == CODEGEN_PIPELINE_WORD_COUNT

    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=400_000_000)
    expected = [int(x) for x in vm.stdout]
    assert len(expected) == CODEGEN_PIPELINE_WORD_COUNT

    native = run_frozen_driver_native_print_words(lxb, timeout=600.0)
    assert native == expected
    assert native[:3] == expected[:3]
    assert sealed_stdout_fingerprint(native) == sealed_stdout_fingerprint(expected)


@pytest.mark.parametrize(
    "wedge_file,entry_fid,word_count",
    [
        pytest.param(*fixture, id=fixture[0].replace("closed_loop_wedge_", "").replace(".ly", ""))
        for fixture in N3D_CLOSED_LOOP_FIXTURES
    ],
)
def test_n3d_native_closed_loop_multi_fixture(
    wedge_file: str, entry_fid: int, word_count: int
) -> None:
    """N3d: multi-fixture C1s–C1x closed-loop suite — frozen driver AOT vs Python VM.

    Host stages ``y0c_module_closed_loop.lxb`` with each declared closed-loop
    wedge (fn-reg / ctor / src_end / LXB ASCII / baked header peels). Native
    AOT ``sys_print_words`` stdout matches Python ``VirtualMachine`` via shared
    ``witness_frozen_driver_native_matches_vm``. Primary declared fixture:
    ``closed_loop_wedge_c1x.ly``. Not zero-Python / not host retirement / not
    arbitrary-subject C1 claim beyond this fixture set.
    """
    wedge = n3d_closed_loop_wedge_text(wedge_file)
    lxb = build_n2c_frozen_driver_lxb(wedge, entry_fid)

    pipeline_words = run_y0_self_host_module_pipeline_words(wedge, entry_fid)
    assert len(pipeline_words) == word_count

    expected, native = witness_frozen_driver_native_matches_vm(lxb, timeout=120.0)
    assert len(expected) == word_count
    assert native == expected


def test_n3b_frozen_driver_c1o_slice_native():
    """N3b: frozen driver + codegen/C1o-scale slice — native stdout matches Python VM.

    Host stages ``y0c_module_closed_loop.lxb`` with
    ``closed_loop_wedge_c1o_slice.ly`` (emit_num…emit_reg_move + main harness,
    **315** pipeline words). Native AOT ``sys_print_words`` captures full driver
    stdout vs Python ``VirtualMachine``. Sealed fingerprint witness when stdout
    is insn-word dump (not single eval). Not full y0_codegen / not zero-Python.
    """
    wedge = _C1O_WEDGE_PATH.read_text(encoding="utf-8")
    entry_fid = C1O_MODULE_ENTRY_FID
    lxb = build_n2c_frozen_driver_lxb(wedge, entry_fid)

    pipeline_words = run_y0_self_host_module_pipeline_words(wedge, entry_fid)
    assert len(pipeline_words) == C1O_PIPELINE_WORD_COUNT

    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=50_000_000)
    expected = [int(x) for x in vm.stdout]
    assert len(expected) == C1O_PIPELINE_WORD_COUNT

    native = run_frozen_driver_native_print_words(lxb)
    assert native == expected
    assert native[:3] == expected[:3]
    assert sealed_stdout_fingerprint(native) == sealed_stdout_fingerprint(expected)


def test_n3a_frozen_driver_n2b_subject_native_matches_vm():
    """N3a: frozen driver + N2b-class subject — native stdout matches Python VM.

    Host stages ``y0c_module_closed_loop.lxb`` with ``native_wedge_n2b.ly``
    (multi-fn + match + nested Call2, ~137 pipeline words). Native AOT
    ``sys_print_words`` captures full driver stdout vs Python ``VirtualMachine``.
    Not full C1 eval-on-native / not zero-Python / not 37k end-to-end claim.
    """
    wedge = _N2B_WEDGE_PATH.read_text(encoding="utf-8")
    entry_fid = N2B_MODULE_ENTRY_FID
    lxb = build_n2c_frozen_driver_lxb(wedge, entry_fid)

    pipeline_words = run_y0_self_host_module_pipeline_words(wedge, entry_fid)
    assert len(pipeline_words) > 50, "N2b must be thicker than N2a (~14 words)"
    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 30

    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=50_000_000)
    expected = [int(x) for x in vm.stdout]
    assert len(expected) == len(pipeline_words)

    native = run_frozen_driver_native_print_words(lxb)
    assert native == expected
    assert native[:3] == expected[:3]
    assert sealed_stdout_fingerprint(native) == sealed_stdout_fingerprint(expected)


def test_n2b_thicker_slice_native_matches_vm():
    """N2b: thicker declared module subject AOT-exec vs Python VM (not N2a one-liner).

    Host stages driver + subject static_data; real pipeline insn words include
    match desugar and nested Call2 (``add2(pick(1), pick(0))`` → 30).
    """
    wedge = _N2B_WEDGE_PATH.read_text(encoding="utf-8")
    entry_fid = N2B_MODULE_ENTRY_FID
    pipeline_words = run_y0_self_host_module_pipeline_words(wedge, entry_fid)
    assert len(pipeline_words) > 50, "N2b must be thicker than N2a (~14 words)"
    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 30

    lxb = build_n2b_module_pipeline_lxb(wedge, entry_fid)
    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=100_000)
    expected = [int(x) for x in vm.stdout]

    assert expected == [30]
    assert run_lxb_native_print_words(lxb) == expected


def test_n2a_tiny_pipeline_lxb_native_matches_vm():
    """N2a: actual module-pipeline LXB AOT-exec vs Python VM (not N1d fingerprint).

    Host stages driver + subject static_data to emit insn words; the resulting
    LXB is the real compiled program (CALL/RET harness + main), not a hand slice.
    """
    wedge = _N1D_WEDGE_PATH.read_text(encoding="utf-8")
    pipeline_words = run_y0_self_host_module_pipeline_words(wedge, 0)
    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 42

    lxb = build_n2a_module_pipeline_lxb(wedge, 0)
    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=100_000)
    expected = [int(x) for x in vm.stdout]

    assert expected == [42]
    assert run_lxb_native_print_words(lxb) == expected


def test_n1d_tiny_module_slice_native():
    """N1d: module static_data + sealed pipeline fingerprint vs Python VM (native AOT).

    Host runs full module pipeline for reference; native slice peeks entry_fid from
    static_data and prints word-count + eval fingerprint (not the 37k driver).
    """
    wedge = _N1D_WEDGE_PATH.read_text(encoding="utf-8")
    pipeline_words = run_y0_self_host_module_pipeline_words(wedge, 0)
    assert run_lxb_for_result(words_to_lxb(pipeline_words)) == 42

    lxb = build_n1d_module_pipeline_slice_lxb(wedge, 0)
    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=100_000)
    expected = [0, len(pipeline_words), 42]

    assert [int(x) for x in vm.stdout] == expected
    assert run_lxb_native_print_words(lxb) == expected


def test_flat_add_print_native_matches_vm():
    """Hand-flat LOAD/ADD/PRINT/EXIT: Python VM stdout int == native stdout byte."""
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=5, imm=20),
        Instruction(Opcode.LOAD_IMM, rd=6, imm=22),
        Instruction(Opcode.ADD, rd=1, rs=5, rt=6),
        Instruction(Opcode.SYSCALL, imm=1),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0),
        Instruction(Opcode.SYSCALL, imm=5),
    ]
    _native_matches_vm(instructions)


def test_call_ret_native_matches_vm():
    """Single-level CALL/RET without Python LXBVM at run time."""
    instructions = [
        Instruction(Opcode.CALL, imm=4, is_imm=True),
        Instruction(Opcode.SYSCALL, imm=1),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0),
        Instruction(Opcode.SYSCALL, imm=5),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=42),
        Instruction(Opcode.RET),
    ]
    _native_matches_vm(instructions)


def test_nested_call_ret_native_matches_vm():
    """Nested CALL/RET (callee calls another) — exercises stacked return addresses."""
    instructions = [
        Instruction(Opcode.CALL, imm=4, is_imm=True),  # 0 -> f
        Instruction(Opcode.SYSCALL, imm=1),  # 1
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0),  # 2
        Instruction(Opcode.SYSCALL, imm=5),  # 3
        Instruction(Opcode.CALL, imm=6, is_imm=True),  # 4 f -> g
        Instruction(Opcode.RET),  # 5
        Instruction(Opcode.LOAD_IMM, rd=1, imm=7),  # 6 g
        Instruction(Opcode.RET),  # 7
    ]
    _native_matches_vm(instructions)


def test_multi_sys_print_bytes_native_matches_vm():
    """Multiple SYS_PRINT ops → multi-byte native stdout (ASCII OK)."""
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=1, imm=79),  # 'O'
        Instruction(Opcode.SYSCALL, imm=1),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=75),  # 'K'
        Instruction(Opcode.SYSCALL, imm=1),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0),
        Instruction(Opcode.SYSCALL, imm=5),
    ]
    _native_matches_vm(instructions)


def test_store_load_reg_offset_spill_native_matches_vm():
    """Reg-offset STORE/LOAD spill round-trip (offsets 0 and 8) → print 42.

    Exercises the same addressing mode recursive fib needs, without recursion.
    AArch64: ``[xn, xm]``. x86_64: SIB ``[base+index]`` (R12→RSP).
    """
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=R6, imm=0, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R8, imm=8, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R0, imm=20, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=5, imm=22, is_imm=True),
        Instruction(Opcode.SUB_IMM, rd=12, rs=12, imm=16, is_imm=True),
        Instruction(Opcode.STORE, rd=12, rs=R0, rt=R6),  # [sp+0] = 20
        Instruction(Opcode.STORE, rd=12, rs=5, rt=R8),  # [sp+8] = 22
        Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=5, imm=0, is_imm=True),
        Instruction(Opcode.LOAD, rd=R0, rs=12, rt=R6),
        Instruction(Opcode.LOAD, rd=5, rs=12, rt=R8),
        Instruction(Opcode.ADD, rd=R1, rs=R0, rt=5),
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R1, imm=0, is_imm=True),
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True),
    ]
    _native_matches_vm(instructions)


def test_x86_reg_offset_load_store_emits_sib():
    """Cross-arch encoding witness: x86_64 AOT uses SIB for reg-offset memops."""
    # R12→RSP (base), R6→R9 (index 0), R8→R10 (index 8): fib spill shape.
    store = Instruction(Opcode.STORE, rd=12, rs=R1, rt=R6)
    load = Instruction(Opcode.LOAD, rd=R1, rs=12, rt=R8)
    compiler = AOTCompiler([store, load], target_arch="x86_64")
    code = compiler.compile()
    # Expect SIB forms (modrm rm=4) rather than bare [rsp] (which ignored index).
    store_bytes = x86_load_store_reg_offset(
        is_load=False, reg=7, base=4, index=9
    )  # R1→RDI, R12→RSP, R6→R9
    load_bytes = x86_load_store_reg_offset(
        is_load=True, reg=7, base=4, index=10
    )  # R1→RDI, R12→RSP, R8→R10
    assert store_bytes in code
    assert load_bytes in code


@pytest.mark.parametrize("n,expected", [(0, 0), (1, 1), (5, 5), (7, 13)])
def test_recursive_fib_call_ret_native(n, expected):
    """Recursive fib via CALL/RET + stack spills — no Python VM at exec."""
    # Layout adapted from tests/test_m2_challenge.py (fib @9 = classic @6 + 3).
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R6, imm=0, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R8, imm=8, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R1, imm=n, is_imm=True),
        Instruction(Opcode.CALL, imm=9, is_imm=True),
        Instruction(Opcode.ADD, rd=R1, rs=R0, imm=0, is_imm=True),
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R1, imm=0, is_imm=True),
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True),
        # fib_rec @9 (classic @6 + 3)
        Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),
        Instruction(Opcode.JEQ, rs=R1, rt=R0, imm=26, is_imm=True),
        Instruction(Opcode.SUB_IMM, rd=5, rs=R1, imm=1, is_imm=True),
        Instruction(Opcode.JEQ, rs=5, rt=R0, imm=28, is_imm=True),
        Instruction(Opcode.SUB_IMM, rd=12, rs=12, imm=8, is_imm=True),
        Instruction(Opcode.STORE, rd=12, rs=R1, rt=R6),
        Instruction(Opcode.SUB_IMM, rd=R1, rs=R1, imm=1, is_imm=True),
        Instruction(Opcode.CALL, imm=9, is_imm=True),
        Instruction(Opcode.SUB_IMM, rd=12, rs=12, imm=8, is_imm=True),
        Instruction(Opcode.STORE, rd=12, rs=R0, rt=R6),
        Instruction(Opcode.LOAD, rd=R1, rs=12, rt=R8),
        Instruction(Opcode.SUB_IMM, rd=R1, rs=R1, imm=2, is_imm=True),
        Instruction(Opcode.CALL, imm=9, is_imm=True),
        Instruction(Opcode.LOAD, rd=5, rs=12, rt=R6),
        Instruction(Opcode.ADD_IMM, rd=12, rs=12, imm=16, is_imm=True),
        Instruction(Opcode.ADD, rd=R0, rs=R0, rt=5),
        Instruction(Opcode.RET),
        Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),
        Instruction(Opcode.RET),
        Instruction(Opcode.LOAD_IMM, rd=R0, imm=1, is_imm=True),
        Instruction(Opcode.RET),
    ]
    vm = VirtualMachine()
    vm.load_program(instructions)
    vm.run(max_steps=100_000)
    assert vm.stdout == [expected]
    proc = exec_elf_bytes(aot_elf_from_instructions(instructions), timeout=5.0)
    assert proc.returncode == 0
    assert list(proc.stdout) == [expected]


@pytest.mark.parametrize("text,expected", [("20+22", 42), ("50-8", 42), ("42", 42)])
def test_self_host_pipeline_artifact_runs_native(text, expected):
    """Y self-host pipeline emits LXB; that artifact runs natively without LXBVM."""
    words = run_y0_self_host_pipeline_words(text)
    lxb = words_to_lxb(words)
    assert run_lxb_for_result(lxb) == expected
    assert run_lxb_native_print_byte(lxb) == expected
