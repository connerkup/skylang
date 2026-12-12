"""Detailed round-trip analysis for canonical and non-canonical instruction formats."""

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

IMMS = [0, 4096, -1]
PC_IMMS = [0, 4096, 65535]
PC_OPCODES = {Opcode.JUMP, Opcode.JEQ, Opcode.CALL}
REGS = list(range(16))

def test_canonical_roundtrip():
    """Verify round-trip fidelity for canonical instructions.
    
    Canonical rules:
    - If is_imm=True (except JEQ): rt must be 0.
    - If is_imm=False (except JEQ): imm must be 0.
    - If opcode == JEQ: rd must be 0.
    """
    canonical_failures = []
    total_canonical = 0

    for opcode in OPCODES:
        imms = PC_IMMS if opcode in PC_OPCODES else IMMS
        for imm in imms:
            for is_imm in [True, False]:
                for rd in REGS:
                    for rs in REGS:
                        for rt in REGS:
                            # Skip non-canonical combinations
                            if opcode == Opcode.JEQ and rd != 0:
                                continue
                            if is_imm and opcode != Opcode.JEQ and rt != 0:
                                continue
                            if not is_imm and opcode != Opcode.JEQ and imm != 0:
                                continue
                            
                            total_canonical += 1
                            instr = Instruction(opcode=opcode, rd=rd, rs=rs, rt=rt, imm=imm, is_imm=is_imm)
                            encoded = encode_instruction(instr)
                            decoded = decode_instruction(encoded)
                            
                            if decoded != instr:
                                canonical_failures.append((instr, decoded))

    print(f"\n[CANONICAL TEST] Total canonical instructions tested: {total_canonical}")
    print(f"[CANONICAL TEST] Total failures: {len(canonical_failures)}")
    if canonical_failures:
        print("First 10 canonical failures:")
        for orig, dec in canonical_failures[:10]:
            print(f"  ORIG: {orig}")
            print(f"  DEC:  {dec}")

    assert len(canonical_failures) == 0, f"Canonical roundtrip failed for {len(canonical_failures)} cases"

def test_non_canonical_behavior_reporting():
    """Report behavior of non-canonical combinations."""
    non_canonical_failures = []
    total_non_canonical = 0

    for opcode in OPCODES:
        for imm in IMMS:
            for is_imm in [True, False]:
                for rd in REGS:
                    for rs in REGS:
                        for rt in REGS:
                            # Filter ONLY non-canonical
                            is_canonical = True
                            if opcode == Opcode.JEQ and rd != 0:
                                is_canonical = False
                            if is_imm and opcode != Opcode.JEQ and rt != 0:
                                is_canonical = False
                            if not is_imm and opcode != Opcode.JEQ and imm != 0:
                                is_canonical = False

                            if is_canonical:
                                continue
                                
                            total_non_canonical += 1
                            instr = Instruction(opcode=opcode, rd=rd, rs=rs, rt=rt, imm=imm, is_imm=is_imm)
                            encoded = encode_instruction(instr)
                            decoded = decode_instruction(encoded)
                            
                            if decoded != instr:
                                non_canonical_failures.append((instr, decoded))

    print(f"\n[NON-CANONICAL TEST] Total non-canonical instructions: {total_non_canonical}")
    print(f"[NON-CANONICAL TEST] Discrepancies (expected lost unencoded fields): {len(non_canonical_failures)}")
