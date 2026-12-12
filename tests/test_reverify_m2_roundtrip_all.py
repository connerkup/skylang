"""Empirical round-trip verification test suite for bit 31 IS_IMM refactoring.

Verifies decode_instruction(encode_instruction(instr)) == instr across all 9 opcodes,
imms (0, 4096, -1, boundary values), is_imm (True/False), and all 16 registers.
"""

import pytest
from skylang.clay.vm import (
    Instruction, Opcode, encode_instruction, decode_instruction
)

OPCODES = [
    Opcode.LOAD,
    Opcode.STORE,
    Opcode.ADD,
    Opcode.SUB,
    Opcode.JUMP,
    Opcode.JEQ,
    Opcode.CALL,
    Opcode.RET,
    Opcode.SYSCALL,
]

IMMS = [0, 4096, -1, 32767, -32768]
PC_IMMS = [0, 4096, 32767, 65535]
PC_OPCODES = {Opcode.JUMP, Opcode.JEQ, Opcode.CALL}
IS_IMMS = [True, False]
REGS = list(range(16))


def is_canonical(opcode: Opcode, is_imm: bool, imm: int, rd: int, rs: int, rt: int) -> bool:
    """Check if parameters specify a canonical instruction format.
    
    Binary instruction word format constraints:
    - JEQ opcode format stores rs, rt, and imm16; rd is unused (0).
    - Immediate format (is_imm=True, non-JEQ) stores rd, rs, and imm16; rt is unused (0).
    - Register format (is_imm=False, non-JEQ) stores rd, rs, and rt; imm is unused (0).
    """
    if opcode == Opcode.JEQ:
        return rd == 0
    if is_imm:
        return rt == 0
    else:
        return imm == 0


def test_canonical_instruction_roundtrip_fidelity():
    """Verify 100% round-trip fidelity across all canonical instructions."""
    failures = []
    total_tested = 0

    for opcode in OPCODES:
        imms = PC_IMMS if opcode in PC_OPCODES else IMMS
        for imm in imms:
            for is_imm in IS_IMMS:
                for rd in REGS:
                    for rs in REGS:
                        for rt in REGS:
                            if not is_canonical(opcode, is_imm, imm, rd, rs, rt):
                                continue

                            total_tested += 1
                            instr = Instruction(opcode=opcode, rd=rd, rs=rs, rt=rt, imm=imm, is_imm=is_imm)
                            encoded = encode_instruction(instr)
                            decoded = decode_instruction(encoded)

                            if decoded != instr:
                                failures.append((instr, decoded))

    assert len(failures) == 0, f"Canonical roundtrip failed for {len(failures)} / {total_tested} test cases"
    assert total_tested > 0


def test_bit31_is_imm_unambiguous_discrimination():
    """Verify bit 31 explicitly discriminates is_imm mode across all opcodes."""
    for opcode in OPCODES:
        for is_imm in [True, False]:
            imm_val = 4096 if is_imm else 0
            rt_val = 0 if is_imm else 3
            if opcode == Opcode.JEQ:
                rd_val = 0
                rt_val = 3
                imm_val = 4096
            else:
                rd_val = 1

            instr = Instruction(opcode=opcode, rd=rd_val, rs=2, rt=rt_val, imm=imm_val, is_imm=is_imm)
            encoded = encode_instruction(instr)
            word = int.from_bytes(encoded, byteorder="big")

            # Check bit 31 in raw binary word
            has_bit31 = bool(word & 0x80000000)
            assert has_bit31 == is_imm, f"Bit 31 mismatch for {opcode}, expected {is_imm}, got {has_bit31}"

            # Check decoded instruction is_imm field
            decoded = decode_instruction(encoded)
            assert decoded.is_imm == is_imm, f"Decoded is_imm mismatch for {opcode}"
            assert decoded == instr, f"Decoded instruction mismatch for {opcode}: {decoded} != {instr}"
