"""16-Register Virtual Machine Instruction Set Architecture (ISA).

Defines the 16 VM registers, Opcode enum, Syscall codes, Instruction structure,
and 32-bit binary instruction encoding/decoding helper functions.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import struct
from typing import Union, Dict, List, Tuple


class Opcode(IntEnum):
    """Virtual Machine Opcode Enumeration (9 mandatory opcodes + immediate variants)."""
    LOAD = 0x01
    LOAD_IMM = 0x02
    STORE = 0x03
    ADD = 0x10
    ADD_IMM = 0x11
    SUB = 0x12
    SUB_IMM = 0x13
    JUMP = 0x20
    JEQ = 0x21
    CALL = 0x30
    RET = 0x31
    SYSCALL = 0x7F


class SyscallCode(IntEnum):
    """System Call Operation Codes."""
    SYS_PRINT = 0x01
    SYS_READ = 0x02
    SYS_ASSERT = 0x03
    SYS_ALLOC = 0x04
    SYS_EXIT = 0x05
    SYS_ISNEG = 0x06  # R0 = 1 if R1 < 0 else 0
    SYS_ENC = 0x07  # Encode insn: R1=op, R2=rd, R3=rs, R4=rt_or_imm, R5=is_imm(0/1) -> R0=word
    SYS_FORK = 0x08
    SYS_EXECVE = 0x09
    SYS_WAITPID = 0x0A


# Register indices (0 to 15)
R0 = 0   # Accumulator / Return value (r0)
R1 = 1   # Argument 0 (r1)
R2 = 2   # Argument 1 (r2)
R3 = 3   # Argument 2 (r3)
R4 = 4   # Argument 3 (r4)
R5 = 5   # Temp 0 (r5)
R6 = 6   # Temp 1 (r6)
R7 = 7   # Temp 2 (r7)
R8 = 8   # Temp 3 (r8)
R9 = 9   # Temp 4 (r9)
R10 = 10 # Temp 5 (r10)
R11 = 11 # Syscall ID (r11)
R12 = 12 # Stack Pointer (r12 / sp)
R13 = 13 # Frame Pointer (r13 / fp)
R14 = 14 # Link Register (r14 / lr)
R15 = 15 # Program Counter (r15 / pc)

REGISTER_NAMES: List[str] = [f"r{i}" for i in range(16)]

REGISTER_MAP: Dict[str, int] = {
    "r0": R0, "ret0": R0, "acc": R0,
    "r1": R1, "arg0": R1,
    "r2": R2, "arg1": R2,
    "r3": R3, "arg2": R3,
    "r4": R4, "arg3": R4,
    "r5": R5, "tmp0": R5,
    "r6": R6, "tmp1": R6,
    "r7": R7, "tmp2": R7,
    "r8": R8, "tmp3": R8,
    "r9": R9, "tmp4": R9,
    "r10": R10, "tmp5": R10,
    "r11": R11, "sys": R11,
    "r12": R12, "sp": R12,
    "r13": R13, "fp": R13,
    "r14": R14, "lr": R14,
    "r15": R15, "pc": R15,
}


def parse_register(reg: Union[str, int]) -> int:
    """Parse register name or integer index into register index (0..15)."""
    if isinstance(reg, int):
        if 0 <= reg <= 15:
            return reg
        raise ValueError(f"Invalid register index: {reg}. Must be in range 0..15.")
    if isinstance(reg, str):
        cleaned = reg.lower().strip()
        if cleaned in REGISTER_MAP:
            return REGISTER_MAP[cleaned]
    raise ValueError(f"Invalid register specification: {reg}")


def sign_extend_16(val: int) -> int:
    """Sign-extend a 16-bit unsigned integer (0..65535) to a Python signed int (-32768..32767)."""
    val = val & 0xFFFF
    if val & 0x8000:
        return val - 0x10000
    return val


@dataclass
class Instruction:
    """Dataclass representing a 16-register VM instruction."""
    opcode: Opcode
    rd: int = 0
    rs: int = 0
    rt: int = 0
    imm: int = 0
    is_imm: bool = False

    def __post_init__(self):
        if isinstance(self.opcode, int) and not isinstance(self.opcode, Opcode):
            try:
                self.opcode = Opcode(self.opcode)
            except ValueError:
                pass
        self.rd = parse_register(self.rd)
        self.rs = parse_register(self.rs)
        self.rt = parse_register(self.rt)
        if self.opcode in (Opcode.LOAD_IMM, Opcode.ADD_IMM, Opcode.SUB_IMM):
            self.is_imm = True
        elif self.imm != 0 and self.rt == 0 and self.opcode not in (Opcode.ADD, Opcode.SUB):
            self.is_imm = True


def encode_instruction(instr: Instruction) -> bytes:
    """Encode an Instruction object into a 4-byte (32-bit big-endian) binary instruction word."""
    imm_flag = 0x80000000 if instr.is_imm else 0
    op_val = (int(instr.opcode) & 0x7F) << 24

    if instr.opcode == Opcode.JEQ:
        rs_field = (instr.rs & 0x0F) << 20
        rt_field = (instr.rt & 0x0F) << 16
        imm16 = instr.imm & 0xFFFF
        word = imm_flag | op_val | rs_field | rt_field | imm16
    elif instr.is_imm:
        rd_field = (instr.rd & 0x0F) << 20
        rs_field = (instr.rs & 0x0F) << 16
        imm16 = instr.imm & 0xFFFF
        word = imm_flag | op_val | rd_field | rs_field | imm16
    else:
        rd_field = (instr.rd & 0x0F) << 20
        rs_field = (instr.rs & 0x0F) << 16
        rt_field = (instr.rt & 0x0F) << 12
        word = imm_flag | op_val | rd_field | rs_field | rt_field

    return struct.pack(">I", word)


def decode_instruction(data: Union[bytes, bytearray, int]) -> Instruction:
    """Decode a 4-byte binary instruction word into an Instruction dataclass."""
    if isinstance(data, (bytes, bytearray)):
        if len(data) < 4:
            raise ValueError(f"Binary instruction payload must be at least 4 bytes, got {len(data)}")
        word = struct.unpack(">I", data[:4])[0]
    else:
        word = int(data)

    is_imm = bool(word & 0x80000000)
    op_val = (word >> 24) & 0x7F
    try:
        opcode = Opcode(op_val)
    except ValueError:
        raise ValueError(f"Invalid instruction opcode byte: 0x{op_val:02X}")

    if opcode == Opcode.JEQ:
        rs = (word >> 20) & 0x0F
        rt = (word >> 16) & 0x0F
        raw_imm = word & 0xFFFF
        imm = raw_imm  # PC targets are unsigned 16-bit indices
        return Instruction(opcode=opcode, rd=0, rs=rs, rt=rt, imm=imm, is_imm=is_imm)

    rd = (word >> 20) & 0x0F
    rs = (word >> 16) & 0x0F

    if is_imm:
        raw_imm = word & 0xFFFF
        if opcode in (Opcode.CALL, Opcode.JUMP):
            imm = raw_imm  # PC targets are unsigned 16-bit indices
        else:
            imm = sign_extend_16(raw_imm)
        rt = 0
    else:
        rt = (word >> 12) & 0x0F
        imm = 0

    return Instruction(opcode=opcode, rd=rd, rs=rs, rt=rt, imm=imm, is_imm=is_imm)


