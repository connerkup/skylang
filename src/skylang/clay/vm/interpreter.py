"""16-Register Virtual Machine Interpreter.

Provides the VirtualMachine class managing execution state:
- 16 64-bit general-purpose/specialized registers (r0..r15)
- Linear bytearray memory (default 2MB for large Y0 bootstrap images)
- Call stack pointer (SP / r12), frame pointer (FP / r13), link register (LR / r14), program counter (PC / r15)
- Step-by-step and full program execution loop handling all 9 opcodes.
- Host syscall handling (SYS_PRINT, SYS_READ, SYS_ASSERT, SYS_ALLOC, SYS_EXIT).
"""

from __future__ import annotations

import os
import struct
from typing import List, Dict, Callable, Optional, Union, Any
from skylang.clay.vm.isa import (
    Opcode, SyscallCode, Instruction,
    R0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R11, R12, R13, R14, R15,
    encode_instruction, decode_instruction
)


class VMError(Exception):
    """Exception raised during Virtual Machine execution errors."""
    pass


def to_signed_64(val: int) -> int:
    """Wrap integer into 64-bit signed representation (-2^63 to 2^63 - 1)."""
    val = val & 0xFFFFFFFFFFFFFFFF
    if val & 0x8000000000000000:
        return val - 0x10000000000000000
    return val


def to_unsigned_64(val: int) -> int:
    """Wrap integer into 64-bit unsigned representation (0 to 2^64 - 1)."""
    return val & 0xFFFFFFFFFFFFFFFF


class VirtualMachine:
    """Virtual Machine Execution Engine with 16 registers and linear memory."""

    DEFAULT_MEMORY_SIZE = 2 * 1024 * 1024  # 2MB — M6f y0_heap IR images exceed 64KB
    DEFAULT_STACK_TOP = DEFAULT_MEMORY_SIZE - 16
    DEFAULT_HEAP_START = 32768               # 0x8000 (32KB); raised past code on load if needed

    def __init__(self, memory_size: int = DEFAULT_MEMORY_SIZE):
        self.memory_size = memory_size
        self.stack_top = memory_size - 16
        self.memory = bytearray(memory_size)
        self.registers = [0] * 16
        self.instructions: List[Instruction] = []
        self.halted: bool = False
        self.exit_code: int = 0
        self.stdout: List[Union[str, int]] = []
        self.stdin: List[str] = []
        self.heap_pointer: int = self.DEFAULT_HEAP_START

        # Stack pointer (SP = r12), Frame pointer (FP = r13)
        self.registers[R12] = self.stack_top
        self.registers[R13] = self.stack_top

        # Custom syscall handlers map: code -> callable(vm, instruction)
        self.syscall_handlers: Dict[int, Callable[[VirtualMachine, Instruction], None]] = {}

        # Internal call stack for subroutine verification/tracing
        self.call_stack: List[int] = []
        self.is_child_process: bool = False

    def reset(self):
        """Reset the Virtual Machine state."""
        self.memory = bytearray(self.memory_size)
        self.registers = [0] * 16
        self.instructions = []
        self.halted = False
        self.exit_code = 0
        self.stdout = []
        self.stdin = []
        self.heap_pointer = self.DEFAULT_HEAP_START
        self.registers[R12] = self.stack_top
        self.registers[R13] = self.stack_top
        self.is_child_process = False
        self.call_stack = []

    def load_program(self, program: Union[List[Instruction], bytes, bytearray]):
        """Load program into the VM as either a list of Instruction objects, raw binary bytes, or .lxb file payload."""
        self.reset()
        if isinstance(program, (bytes, bytearray)):
            data = bytes(program)
            if len(data) >= 20 and data[:4] == b"LXB\x01":
                magic, ver, flags, num_insts, entry_pc, data_size = struct.unpack(">4sHHIII", data[:20])
                inst_payload = data[20 : 20 + num_insts * 4]
                static_data = data[20 + num_insts * 4 : 20 + num_insts * 4 + data_size]
                insts = [
                    decode_instruction(inst_payload[i : i + 4])
                    for i in range(0, len(inst_payload), 4)
                ]
                self.instructions = insts
                self.write_memory(0, inst_payload)
                code_end = len(inst_payload)
                if static_data:
                    self.write_memory(code_end, static_data)
                    code_end += len(static_data)
                self._place_heap_after_code(code_end)
                self.registers[R12] = self.stack_top
                self.registers[R13] = self.stack_top
                self.registers[R15] = entry_pc
                return

            # Load raw bytecode in 4-byte chunks
            if len(program) % 4 != 0:
                raise VMError(f"Bytecode payload length ({len(program)}) must be a multiple of 4 bytes.")
            insts = []
            for offset in range(0, len(program), 4):
                chunk = program[offset:offset+4]
                insts.append(decode_instruction(chunk))
                # Also write bytecode into memory starting at offset 0
                self.memory[offset:offset+4] = chunk
            self.instructions = insts
            self._place_heap_after_code(len(program))
        elif isinstance(program, list):
            self.instructions = list(program)
            # Write encoded instructions into memory at offset 0
            for i, inst in enumerate(self.instructions):
                offset = i * 4
                if offset + 4 <= len(self.memory):
                    self.memory[offset:offset+4] = encode_instruction(inst)
            self._place_heap_after_code(len(self.instructions) * 4)
        else:
            raise VMError(f"Unsupported program format: {type(program)}")

        self.registers[R12] = self.stack_top
        self.registers[R13] = self.stack_top
        self.registers[R15] = 0  # PC = 0

    def _place_heap_after_code(self, code_end: int) -> None:
        """Ensure SYS_ALLOC starts past loaded code/static data."""
        aligned = (code_end + 7) & ~7
        if aligned > self.heap_pointer:
            self.heap_pointer = aligned

    def read_memory(self, addr: int, size: int) -> bytes:
        """Read size bytes from linear memory at addr."""
        if addr < 0 or addr + size > self.memory_size:
            raise VMError(f"Memory access out of bounds: read {size} bytes at 0x{addr:04X}")
        return bytes(self.memory[addr:addr+size])

    def write_memory(self, addr: int, data: bytes):
        """Write bytes to linear memory at addr."""
        size = len(data)
        if addr < 0 or addr + size > self.memory_size:
            raise VMError(f"Memory access out of bounds: write {size} bytes at 0x{addr:04X}")
        self.memory[addr:addr+size] = data

    def read_i64(self, addr: int) -> int:
        """Read 64-bit signed integer from linear memory at addr (little-endian)."""
        data = self.read_memory(addr, 8)
        return struct.unpack("<q", data)[0]

    def write_i64(self, addr: int, val: int):
        """Write 64-bit signed integer to linear memory at addr (little-endian)."""
        val_64 = to_signed_64(val)
        data = struct.pack("<q", val_64)
        self.write_memory(addr, data)

    def register_syscall(self, code: int, handler: Callable[[VirtualMachine, Instruction], None]):
        """Register a custom system call handler."""
        self.syscall_handlers[code] = handler

    def step(self) -> bool:
        """Execute a single instruction step. Returns True if execution should continue, False if halted."""
        if self.halted:
            return False

        pc = self.registers[R15]
        if pc < 0 or pc >= len(self.instructions):
            self.halted = True
            return False

        inst = self.instructions[pc]

        # Advance PC to next instruction index by default
        next_pc = pc + 1
        self.registers[R15] = next_pc

        opcode = inst.opcode
        rd = inst.rd
        rs = inst.rs
        rt = inst.rt
        imm = inst.imm

        if opcode == Opcode.LOAD_IMM:
            self.registers[rd] = to_signed_64(imm)

        elif opcode == Opcode.LOAD:
            base_addr = self.registers[rs]
            offset = imm if (inst.is_imm or imm != 0) else self.registers[rt]
            addr = base_addr + offset
            self.registers[rd] = self.read_i64(addr)

        elif opcode == Opcode.STORE:
            base_addr = self.registers[rd]
            offset = imm if (inst.is_imm or imm != 0) else self.registers[rt]
            addr = base_addr + offset
            val = self.registers[rs]
            self.write_i64(addr, val)

        elif opcode in (Opcode.ADD, Opcode.ADD_IMM):
            val_a = self.registers[rs]
            val_b = imm if (inst.is_imm or opcode == Opcode.ADD_IMM) else self.registers[rt]
            self.registers[rd] = to_signed_64(val_a + val_b)

        elif opcode in (Opcode.SUB, Opcode.SUB_IMM):
            val_a = self.registers[rs]
            val_b = imm if (inst.is_imm or opcode == Opcode.SUB_IMM) else self.registers[rt]
            self.registers[rd] = to_signed_64(val_a - val_b)

        elif opcode == Opcode.JUMP:
            target = imm if (inst.is_imm or imm != 0) else self.registers[rs]
            if target < 0 or target > len(self.instructions):
                raise VMError(f"JUMP target out of bounds: {target}")
            self.registers[R15] = target

        elif opcode == Opcode.JEQ:
            val_a = self.registers[rs]
            val_b = self.registers[rt]
            if val_a == val_b:
                target = imm
                if target < 0 or target > len(self.instructions):
                    raise VMError(f"JEQ target out of bounds: {target}")
                self.registers[R15] = target

        elif opcode == Opcode.CALL:
            target = imm if (inst.is_imm or imm != 0) else self.registers[rs]
            if target < 0 or target > len(self.instructions):
                raise VMError(f"CALL target out of bounds: {target}")

            # Return address is next_pc (the instruction following CALL)
            ret_addr = next_pc
            self.registers[R14] = ret_addr  # LR

            # Push return address onto stack memory
            sp = self.registers[R12] - 8
            if sp < 0:
                raise VMError("Stack overflow during CALL")
            self.write_i64(sp, ret_addr)
            self.registers[R12] = sp
            self.call_stack.append(ret_addr)

            # Jump to target
            self.registers[R15] = target

        elif opcode == Opcode.RET:
            # Pop return address from stack memory
            sp = self.registers[R12]
            if sp + 8 > self.memory_size:
                raise VMError("Stack underflow during RET")
            ret_addr = self.read_i64(sp)
            self.registers[R12] = sp + 8
            if self.call_stack:
                self.call_stack.pop()

            if ret_addr < 0 or ret_addr > len(self.instructions):
                raise VMError(f"RET return address out of bounds: {ret_addr}")
            self.registers[R15] = ret_addr

        elif opcode == Opcode.SYSCALL:
            sys_code = imm if (inst.is_imm or imm != 0) else self.registers[R11]
            if sys_code in self.syscall_handlers:
                self.syscall_handlers[sys_code](self, inst)
            else:
                self._handle_default_syscall(sys_code, inst)

        else:
            raise VMError(f"Unhandled opcode: {opcode}")

        return not self.halted

    def _read_string(self, ptr: int) -> str:
        chars = []
        while True:
            if ptr >= self.memory_size:
                raise VMError("Memory address out of bounds in string read")
            ch = self.read_memory(ptr, 1)[0]
            if ch == 0:
                break
            chars.append(chr(ch))
            ptr += 1
        return "".join(chars)

    def _read_string_array(self, ptr: int) -> List[str]:
        arr = []
        while True:
            if ptr + 8 > self.memory_size:
                raise VMError("Memory address out of bounds in string array read")
            str_ptr = self.read_i64(ptr)
            if str_ptr == 0:
                break
            arr.append(self._read_string(str_ptr))
            ptr += 8
        return arr

    def _handle_default_syscall(self, sys_code: int, inst: Instruction):
        """Default VM system call handler."""
        if sys_code == SyscallCode.SYS_PRINT or sys_code == 1:
            val = self.registers[R1]
            self.stdout.append(val)
            self.registers[R0] = 0

        elif sys_code == SyscallCode.SYS_READ or sys_code == 2:
            if self.stdin:
                val = self.stdin.pop(0)
                try:
                    self.registers[R0] = int(val)
                except ValueError:
                    self.registers[R0] = 0
            else:
                self.registers[R0] = 0

        elif sys_code == SyscallCode.SYS_ASSERT or sys_code == 3:
            cond = self.registers[R1]
            reject_code = self.registers[R2]
            if cond == 0:
                raise VMError(f"SYS_ASSERT failed with reject code {reject_code}")
            self.registers[R0] = 1

        elif sys_code == SyscallCode.SYS_ALLOC or sys_code == 4:
            size = self.registers[R1]
            if size < 0:
                raise VMError(f"SYS_ALLOC invalid size: {size}")
            ptr = self.heap_pointer
            if ptr + size > self.stack_top:
                raise VMError("Out of heap memory during SYS_ALLOC")
            self.heap_pointer += size
            self.registers[R0] = ptr

        elif sys_code == SyscallCode.SYS_EXIT or sys_code == 5:
            self.exit_code = self.registers[R1]
            self.halted = True
            self.registers[R0] = self.exit_code

        elif sys_code == SyscallCode.SYS_ISNEG or sys_code == 6:
            self.registers[R0] = 1 if self.registers[R1] < 0 else 0

        elif sys_code == SyscallCode.SYS_ENC or sys_code == 7:
            op = self.registers[R1] & 0xFF
            a = self.registers[R2] & 0x0F
            b = self.registers[R3] & 0x0F
            rt_or_imm = self.registers[R4]
            is_imm = bool(self.registers[R5])
            try:
                opcode = Opcode(op)
            except ValueError as exc:
                raise VMError(f"SYS_ENC invalid opcode: {op}") from exc
            # JEQ packing is (rs, rt, imm); enc_i(JEQ, rs, rt, imm) passes rs in R2, rt in R3.
            if opcode == Opcode.JEQ:
                inst = Instruction(
                    opcode=opcode, rs=a, rt=b, imm=rt_or_imm, is_imm=True
                )
            elif is_imm:
                inst = Instruction(
                    opcode=opcode, rd=a, rs=b, imm=rt_or_imm, is_imm=True
                )
            else:
                inst = Instruction(
                    opcode=opcode, rd=a, rs=b, rt=rt_or_imm & 0x0F, is_imm=False
                )
            word = int.from_bytes(encode_instruction(inst), "big")
            self.registers[R0] = word

        elif sys_code == SyscallCode.SYS_FORK or sys_code == 8:
            pid = os.fork()
            if pid == 0:
                self.is_child_process = True
                self.registers[R0] = 0
            else:
                self.registers[R0] = pid

        elif sys_code == SyscallCode.SYS_EXECVE or sys_code == 9:
            path_ptr = self.registers[R1]
            argv_ptr = self.registers[R2]
            envp_ptr = self.registers[R3]
            try:
                path = self._read_string(path_ptr)
                argv = self._read_string_array(argv_ptr)
                envp = self._read_string_array(envp_ptr)
                env_dict = {}
                for item in envp:
                    if "=" in item:
                        k, v = item.split("=", 1)
                        env_dict[k] = v
                os.execve(path, argv, env_dict)
            except Exception:
                self.registers[R0] = -1

        elif sys_code == SyscallCode.SYS_WAITPID or sys_code == 10:
            pid = self.registers[R1]
            try:
                _, status = os.waitpid(pid, 0)
                if os.WIFEXITED(status):
                    self.registers[R0] = os.WEXITSTATUS(status)
                elif os.WIFSIGNALED(status):
                    self.registers[R0] = -os.WTERMSIG(status)
                else:
                    self.registers[R0] = status
            except OSError:
                self.registers[R0] = -1

        else:
            raise VMError(f"Unknown syscall code: {sys_code}")

    def run(self, max_steps: int = 10000) -> int:
        """Run instructions until halted or max steps reached. Returns executed step count."""
        steps = 0
        while not self.halted and steps < max_steps:
            if self.registers[R15] >= len(self.instructions):
                self.halted = True
                break
            cont = self.step()
            steps += 1
            if not cont:
                break

        if steps >= max_steps and not self.halted:
            raise VMError(f"Execution exceeded maximum step limit ({max_steps})")

        if self.halted and self.is_child_process:
            os._exit(self.exit_code)

        return steps
