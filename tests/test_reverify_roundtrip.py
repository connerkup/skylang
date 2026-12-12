"""Re-verification test for ISA binary instruction round-trip."""

import pytest
from skylang.clay.vm import (
    Instruction, Opcode, encode_instruction, decode_instruction,
    R0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R11, R12, R13, R14, R15
)

def test_load_store_immediate_roundtrip():
    test_imms = [0, 1, 16, 100, 4095, 4096, 8192, -1, -16, -100, -4096, -8192, 32767, -32768]
    failures = []
    for rd in [R0, R1, R5]:
        for rs in [R0, R2, R12]:
            for imm in test_imms:
                for op in [Opcode.LOAD, Opcode.STORE]:
                    instr = Instruction(op, rd=rd, rs=rs, imm=imm, is_imm=True)
                    decoded = decode_instruction(encode_instruction(instr))
                    if decoded != instr:
                        failures.append((instr, decoded))
    assert not failures, f"LOAD/STORE imm failures: {failures[:5]}"

def test_load_store_register_roundtrip():
    failures = []
    for rd in [R0, R1, R5]:
        for rs in [R0, R2, R12]:
            for rt in [R0, R1, R3, R4]:
                for op in [Opcode.LOAD, Opcode.STORE]:
                    instr = Instruction(op, rd=rd, rs=rs, rt=rt, is_imm=False)
                    decoded = decode_instruction(encode_instruction(instr))
                    if decoded != instr:
                        failures.append((instr, decoded))
    assert not failures, f"LOAD/STORE reg failures: {failures[:5]}"

def test_jeq_register_parameters_roundtrip():
    failures = []
    for rs in range(16):
        for rt in range(16):
            for imm in [0, 1, 10, 100, 32767, 65535]:
                instr = Instruction(Opcode.JEQ, rs=rs, rt=rt, imm=imm, is_imm=True)
                decoded = decode_instruction(encode_instruction(instr))
                if decoded != instr:
                    failures.append((instr, decoded))
    assert not failures, f"JEQ failures: {failures[:5]}"

def test_jump_call_immediate_roundtrip():
    failures = []
    for imm in [0, 1, 10, 100, 32767, 65535]:
        for op in [Opcode.JUMP, Opcode.CALL]:
            instr = Instruction(op, imm=imm, is_imm=True)
            decoded = decode_instruction(encode_instruction(instr))
            if decoded != instr:
                failures.append((instr, decoded))
            
            instr_rs = Instruction(op, rs=R5, imm=imm, is_imm=True)
            decoded_rs = decode_instruction(encode_instruction(instr_rs))
            if decoded_rs != instr_rs:
                failures.append((instr_rs, decoded_rs))
    assert not failures, f"JUMP/CALL imm failures: {failures[:5]}"

def test_jump_call_indirect_roundtrip():
    failures = []
    for rs in range(16):
        for op in [Opcode.JUMP, Opcode.CALL]:
            instr = Instruction(op, rs=rs, is_imm=False)
            decoded = decode_instruction(encode_instruction(instr))
            if decoded != instr:
                failures.append((instr, decoded))
    assert not failures, f"JUMP/CALL indirect failures: {failures[:5]}"
