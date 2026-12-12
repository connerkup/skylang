"""16-Register Virtual Machine Package for Language X."""

from skylang.clay.vm.isa import (
    Opcode,
    SyscallCode,
    Instruction,
    parse_register,
    encode_instruction,
    decode_instruction,
    REGISTER_NAMES,
    REGISTER_MAP,
    R0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R11, R12, R13, R14, R15,
)
from skylang.clay.vm.interpreter import (
    VirtualMachine,
    VMError,
    to_signed_64,
    to_unsigned_64,
)

__all__ = [
    "VirtualMachine",
    "VMError",
    "Instruction",
    "Opcode",
    "SyscallCode",
    "parse_register",
    "encode_instruction",
    "decode_instruction",
    "to_signed_64",
    "to_unsigned_64",
    "REGISTER_NAMES",
    "REGISTER_MAP",
    "R0", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10", "R11", "R12", "R13", "R14", "R15",
]
