"""Ahead-of-Time (AOT) compiler translating LXBVM bytecode instructions

into native ELF binaries. Supports both x86_64 and AArch64 (ARM64) architectures.
"""

import platform
import struct
import subprocess
from typing import Dict, List
from skylang.clay.vm.interpreter import Instruction, Opcode
from skylang.clay.vm.isa import SyscallCode, encode_instruction

# ELF load window (must match build_elf_binary / AOTCompiler.compile).
ELF_BASE = 0x400000
ELF_HEADERS_SIZE = 120
ELF_MEMSZ = 0x300000
ELF_STACK_TOP = ELF_BASE + ELF_MEMSZ - 16
ELF_BUMP_SLOT = ELF_STACK_TOP - 8
VM_STACK_REG = 12
VM_FP_REG = 13  # frame pointer — same direct stack window as R12 in module driver
VM_IMAGE_ALIGN = 8
# Match VirtualMachine.DEFAULT_MEMORY_SIZE — VM-linear peek/poke window in AOT ELF.
VM_LINEAR_SIZE = 2 * 1024 * 1024

# x86_64 Register Map
X86_REGISTER_MAP = {
    0: 0,   # R0  -> RAX (Return Value)
    1: 7,   # R1  -> RDI (First Argument / Syscall Arg 1)
    2: 6,   # R2  -> RSI (Second Argument / Syscall Arg 2)
    3: 2,   # R3  -> RDX (Third Argument / Syscall Arg 3)
    4: 1,   # R4  -> RCX (Fourth Argument / Syscall Arg 4)
    5: 8,   # R5  -> R8  (Fifth Argument / Syscall Arg 5)
    6: 9,   # R6  -> R9  (Sixth Argument / Syscall Arg 6)
    7: 3,   # R7  -> RBX
    8: 10,  # R8  -> R10
    9: 11,  # R9  -> R11
    10: 13, # R10 -> R13
    11: 14, # R11 -> R14
    12: 4,  # R12 -> RSP (Stack Pointer)
    13: 5,  # R13 -> RBP (Base Pointer)
    14: 12, # R14 -> R12 (Link Register / LR)
    15: 15, # R15 -> RIP (Instruction Pointer)
}

# x86_64 REX Prefix and ModRM helpers
def x86_encode_rex(w: bool = True, r: int = 0, x: int = 0, b: int = 0) -> bytes:
    rex = 0x40
    if w:
        rex |= 0x08
    if r >= 8:
        rex |= 0x04
    if x >= 8:
        rex |= 0x02
    if b >= 8:
        rex |= 0x01
    return bytes([rex]) if rex != 0x40 or w else b""

def x86_modrm_byte(mod: int, reg: int, rm: int) -> int:
    return ((mod & 3) << 6) | ((reg & 7) << 3) | (rm & 7)


def x86_sib_byte(scale: int, index: int, base: int) -> int:
    return ((scale & 3) << 6) | ((index & 7) << 3) | (base & 7)


def x86_load_store_reg_offset(*, is_load: bool, reg: int, base: int, index: int) -> bytes:
    """Encode ``mov reg, [base+index]`` or ``mov [base+index], reg`` (64-bit).

    Matches VM LOAD/STORE when the offset comes from a register (not imm).
    SIB scale is 1. RSP (index low-3 == 4) cannot be an index in SIB form.
    """
    if (index & 7) == 4:
        raise ValueError(
            "x86 AOT: LOAD/STORE reg-offset cannot use RSP/R12 as index "
            f"(index_reg_low3={index & 7})"
        )
    # REX: R=reg, X=index, B=base
    rex = x86_encode_rex(w=True, r=reg, x=index, b=base)
    opcode = 0x8B if is_load else 0x89
    # base RBP/R13 (low 3 == 5) cannot use mod=0 without a displacement.
    if (base & 7) == 5:
        modrm = x86_modrm_byte(1, reg, 4)
        sib = x86_sib_byte(0, index, base)
        return rex + bytes([opcode, modrm, sib, 0x00])
    modrm = x86_modrm_byte(0, reg, 4)
    sib = x86_sib_byte(0, index, base)
    return rex + bytes([opcode, modrm, sib])


def _align_up(n: int, align: int) -> int:
    return (n + align - 1) // align * align


def compute_vm_linear_base(machine_code_size: int) -> int:
    """VA where VM-linear byte 0 (inst mirror) is mapped in the ELF window."""
    return ELF_BASE + ELF_HEADERS_SIZE + _align_up(machine_code_size, VM_IMAGE_ALIGN)


def compute_heap_start_vm(inst_bytes_len: int, static_data_len: int = 0) -> int:
    """VM-linear heap bump start (past inst bytes + static_data), 8-byte aligned."""
    return _align_up(inst_bytes_len + static_data_len, VM_IMAGE_ALIGN)


def emit_load_imm_wide(rd: int, value: int, *, chunk: int = 25000) -> List[Instruction]:
    """Emit LOAD_IMM/ADD_IMM chain loading a u64 when ``value`` exceeds signed i16.

    Matches the fixed-shape ``k25000`` idiom used for C1x ``baked_pack_base`` (Y
    ``LOAD_IMM`` is signed 16-bit). Reversible thin helper for pack/scratch-scale
    linear addresses in native wedges.
    """
    if -32768 <= value <= 32767:
        return [Instruction(Opcode.LOAD_IMM, rd=rd, imm=value, is_imm=True)]
    if value < 0:
        raise ValueError(f"emit_load_imm_wide: negative value {value} not supported")
    insts = [Instruction(Opcode.LOAD_IMM, rd=rd, imm=0, is_imm=True)]
    remaining = value
    while remaining > 32767:
        insts.append(Instruction(Opcode.ADD_IMM, rd=rd, rs=rd, imm=chunk, is_imm=True))
        remaining -= chunk
    if remaining:
        insts.append(Instruction(Opcode.ADD_IMM, rd=rd, rs=rd, imm=remaining, is_imm=True))
    return insts


def build_vm_linear_image(
    inst_bytes: bytes,
    static_data: bytes = b"",
    *,
    plants: dict[int, bytes] | None = None,
) -> tuple[bytes, int]:
    """Build VM-linear bytes for ELF PT_LOAD filesz + heap bump seed.

    Inst bytes live at VM-linear 0; LXB ``static_data`` immediately follows.
    ``plants`` place additional blobs at high linear offsets (e.g. pack_base-scale
    static headers). PT_LOAD ``memsz`` in ``build_elf_binary`` covers
    ``VM_LINEAR_SIZE`` via BSS so scratch-scale addresses are mapped.
    """
    inst_len = len(inst_bytes)
    content_len = inst_len + len(static_data)
    heap_start_vm = compute_heap_start_vm(inst_len, len(static_data))
    high = heap_start_vm
    if plants:
        for addr, blob in plants.items():
            high = max(high, addr + len(blob))
    buf = bytearray(high)
    buf[:inst_len] = inst_bytes
    if static_data:
        buf[inst_len:content_len] = static_data
    if plants:
        for addr, blob in plants.items():
            buf[addr : addr + len(blob)] = blob
    return bytes(buf), heap_start_vm


class AOTCompiler:
    def __init__(
        self,
        instructions: List[Instruction],
        target_arch: str = None,
        *,
        sys_print_words: bool = False,
    ):
        self.instructions = instructions
        self.sys_print_words = sys_print_words
        self.vm_linear_base = 0
        if target_arch is None:
            # Auto-detect target architecture
            arch = platform.machine().lower()
            if "arm64" in arch or "aarch64" in arch:
                self.target_arch = "aarch64"
            else:
                self.target_arch = "x86_64"
        else:
            self.target_arch = target_arch.lower()

        self.byte_offsets: Dict[int, int] = {}
        self.jump_relocations: List[tuple] = [] # (bytecode_idx, byte_offset_of_placeholder)

    def compile(
        self, base_address: int = ELF_BASE, *, vm_linear_base: int | None = None
    ) -> bytes:
        """Compile instructions into raw native machine code."""
        if vm_linear_base is not None:
            self.vm_linear_base = vm_linear_base
        code = bytearray()

        # ELF wraps code at base_address + 120; BSS window matches build_elf_binary.
        headers_size = ELF_HEADERS_SIZE
        code_start_addr = base_address + headers_size
        # Seed VM stack (R12) in VM-linear VA space when vm_image is mapped so
        # stack [x12/rsp] hits the same window as translated peek/poke (N2c driver).
        stack_top = (
            self.vm_linear_base + VM_LINEAR_SIZE - 16
            if self.vm_linear_base
            else ELF_STACK_TOP
        )

        # AArch64: R12 is x12 (not hardware SP). Seed x12 so CALL/RET stack matches VM.
        if self.target_arch == "aarch64":
            code.extend(self._aarch64_mov_imm_bytes(12, stack_top))
            # R13 (FP) matches VM load_program init; frozen driver spills via [r13±imm].
            code.extend(self._aarch64_mov_imm_bytes(13, stack_top))
        elif self.target_arch == "x86_64":
            # R12 → RSP; match VM stack_top for CALL/RET + spill programs on x86.
            code.extend(self._x86_emit_movabs(4, stack_top))
            # R13 → RBP frame pointer (same seed as VM).
            code.extend(self._x86_emit_movabs(5, stack_top))

        # Pass 1: Translate instructions and record offsets
        for idx, inst in enumerate(self.instructions):
            self.byte_offsets[idx] = len(code)
            code.extend(self._translate_instruction(idx, inst))

        # Pass 2: Relocate jumps / calls using resolved byte offsets
        for inst_idx, offset_of_imm in self.jump_relocations:
            inst = self.instructions[inst_idx]
            target_inst_idx = inst.imm
            if target_inst_idx not in self.byte_offsets:
                raise ValueError(f"Jump target out of bounds: instruction {target_inst_idx}")

            target_offset = self.byte_offsets[target_inst_idx]

            if self.target_arch == "x86_64":
                if inst.opcode in (Opcode.JUMP, Opcode.CALL):
                    target_addr = code_start_addr + target_offset
                    struct.pack_into("<Q", code, offset_of_imm, target_addr)
                elif inst.opcode == Opcode.JEQ:
                    next_inst_offset = offset_of_imm + 4
                    rel_offset = target_offset - next_inst_offset
                    struct.pack_into("<i", code, offset_of_imm, rel_offset)

            elif self.target_arch == "aarch64":
                # AArch64 uses PC-relative jumps. Jumps are 4-byte aligned instructions.
                # rel_words is the offset in instructions (words) from the branch instruction itself.
                branch_inst_offset = offset_of_imm
                rel_bytes = target_offset - branch_inst_offset
                rel_words = rel_bytes // 4

                inst_word = struct.unpack_from("<I", code, offset_of_imm)[0]

                if inst.opcode in (Opcode.JUMP, Opcode.CALL):
                    # B / BL imm26: bits 0-25 are the offset
                    inst_word = (inst_word & 0xFC000000) | (rel_words & 0x03FFFFFF)
                elif inst.opcode == Opcode.JEQ:
                    # B.cond instruction: bits 5-23 are the offset
                    inst_word = (inst_word & 0xFF00001F) | ((rel_words & 0x0007FFFF) << 5)

                struct.pack_into("<I", code, offset_of_imm, inst_word)

        return bytes(code)

    @staticmethod
    def _aarch64_mov_imm_bytes(rd: int, imm: int) -> bytes:
        """Encode movz/movk sequence loading a 64-bit immediate into x(rd)."""
        imm = imm & 0xFFFFFFFFFFFFFFFF
        words = []
        low = imm & 0xFFFF
        h1 = (imm >> 16) & 0xFFFF
        h2 = (imm >> 32) & 0xFFFF
        h3 = (imm >> 48) & 0xFFFF
        words.append(0xD2800000 | (low << 5) | rd)  # movz
        if h1 or h2 or h3:
            words.append(0xF2A00000 | (h1 << 5) | rd)  # movk LSL 16
        if h2 or h3:
            words.append(0xF2C00000 | (h2 << 5) | rd)  # movk LSL 32
        if h3:
            words.append(0xF2E00000 | (h3 << 5) | rd)  # movk LSL 48
        res = bytearray()
        for w in words:
            res.extend(struct.pack("<I", w))
        return bytes(res)

    def _vm_stack_regs(self) -> frozenset[int]:
        return frozenset((VM_STACK_REG, VM_FP_REG))

    def _is_vm_stack_base(self, base_vm: int) -> bool:
        return base_vm in self._vm_stack_regs()

    def _x86_sys_alloc_bump(self) -> bytes:
        """Bump allocator: R1=size → R0=VM-linear ptr; state at ELF_BUMP_SLOT."""
        slot = ELF_BUMP_SLOT
        return (
            b"\x48\xA1" + struct.pack("<Q", slot)  # mov rax, [slot]
            + b"\x48\x89\xC1"  # mov rcx, rax
            + b"\x48\x01\xF8"  # add rax, rdi
            + b"\x48\xA3" + struct.pack("<Q", slot)  # mov [slot], rax
            + b"\x48\x89\xC8"  # mov rax, rcx
        )

    def _x86_emit_movabs(self, reg: int, imm: int) -> bytes:
        rex = x86_encode_rex(w=True, b=reg)
        return rex + bytes([0xB8 + (reg & 7)]) + struct.pack("<Q", imm)

    def _x86_vm_translate_r11(self) -> bytes:
        """Add vm_linear_base to effective address in r11 (VM-linear → native)."""
        if not self.vm_linear_base:
            return b""
        return self._x86_emit_movabs(10, self.vm_linear_base) + b"\x4D\x01\xD3"  # add r11, r10

    def _x86_mem_ea_r11(
        self, *, base_vm: int, index_vm: int | None = None, imm: int = 0
    ) -> bytes:
        """Compute effective address into r11; translate unless base is stack (R12/R13)."""
        if self._is_vm_stack_base(base_vm):
            raise ValueError("stack/fp base must not use _x86_mem_ea_r11")

        base = X86_REGISTER_MAP[base_vm]
        parts = bytearray()
        if index_vm is not None:
            idx = X86_REGISTER_MAP[index_vm]
            rex = x86_encode_rex(w=True, r=11, x=idx, b=base)
            if (base & 7) == 5:
                parts.extend(rex + bytes([0x8D, x86_modrm_byte(1, 11, 4), x86_sib_byte(0, idx, base), 0x00]))
            else:
                parts.extend(rex + bytes([0x8D, x86_modrm_byte(0, 11, 4), x86_sib_byte(0, idx, base)]))
        elif imm:
            rex = x86_encode_rex(w=True, r=11, b=base)
            modrm = x86_modrm_byte(2, 11, base if (base & 7) != 4 else 4)
            if (base & 7) == 4:
                parts.extend(rex + bytes([0x8D, modrm, 0x24]) + struct.pack("<i", imm))
            else:
                parts.extend(rex + bytes([0x8D, modrm]) + struct.pack("<i", imm))
        else:
            rex = x86_encode_rex(w=True, r=11, b=base)
            if (base & 7) == 5:
                parts.extend(rex + bytes([0x8D, x86_modrm_byte(1, 11, base), 0x00]))
            elif (base & 7) == 4:
                parts.extend(rex + bytes([0x8D, x86_modrm_byte(0, 11, 4), 0x24]))
            else:
                parts.extend(rex + bytes([0x8D, x86_modrm_byte(0, 11, base)]))
        parts.extend(self._x86_vm_translate_r11())
        return bytes(parts)

    def _x86_mem_load(self, rd: int, *, base_vm: int, index_vm: int | None = None, imm: int = 0) -> bytes:
        if self._is_vm_stack_base(base_vm) and index_vm is None and imm == 0:
            rs = X86_REGISTER_MAP[base_vm]
            rex = x86_encode_rex(w=True, r=rd, b=rs)
            modrm = x86_modrm_byte(0, rd, rs if (rs & 7) != 4 else 4)
            if (rs & 7) == 4:
                return rex + bytes([0x8B, modrm, 0x24])
            if (rs & 7) == 5:
                return rex + bytes([0x8B, x86_modrm_byte(1, rd, rs), 0x00])
            return rex + bytes([0x8B, modrm])
        if self._is_vm_stack_base(base_vm) and index_vm is None and imm != 0:
            rs = X86_REGISTER_MAP[base_vm]
            rex = x86_encode_rex(w=True, r=rd, b=rs)
            modrm = x86_modrm_byte(2, rd, rs if (rs & 7) != 4 else 4)
            imm_bytes = struct.pack("<i", imm)
            if (rs & 7) == 4:
                return rex + bytes([0x8B, modrm, 0x24]) + imm_bytes
            return rex + bytes([0x8B, modrm]) + imm_bytes
        if self._is_vm_stack_base(base_vm) and index_vm is not None:
            return x86_load_store_reg_offset(
                is_load=True,
                reg=X86_REGISTER_MAP[rd],
                base=X86_REGISTER_MAP[base_vm],
                index=X86_REGISTER_MAP[index_vm],
            )
        ea = self._x86_mem_ea_r11(base_vm=base_vm, index_vm=index_vm, imm=imm)
        rex_rd = x86_encode_rex(w=True, r=rd, b=11)
        modrm = x86_modrm_byte(0, rd, 3)  # [r11]
        return ea + rex_rd + bytes([0x8B, modrm])

    def _x86_mem_store(
        self, rs_val: int, *, base_vm: int, index_vm: int | None = None, imm: int = 0
    ) -> bytes:
        rs = X86_REGISTER_MAP[rs_val]
        if self._is_vm_stack_base(base_vm) and index_vm is None and imm == 0:
            rd = X86_REGISTER_MAP[base_vm]
            rex = x86_encode_rex(w=True, r=rs, b=rd)
            modrm = x86_modrm_byte(0, rs, rd if (rd & 7) != 4 else 4)
            if (rd & 7) == 4:
                return rex + bytes([0x89, modrm, 0x24])
            if (rd & 7) == 5:
                return rex + bytes([0x89, x86_modrm_byte(1, rs, rd), 0x00])
            return rex + bytes([0x89, modrm])
        if self._is_vm_stack_base(base_vm) and index_vm is None and imm != 0:
            rd = X86_REGISTER_MAP[base_vm]
            rex = x86_encode_rex(w=True, r=rs, b=rd)
            modrm = x86_modrm_byte(2, rs, rd if (rd & 7) != 4 else 4)
            imm_bytes = struct.pack("<i", imm)
            if (rd & 7) == 4:
                return rex + bytes([0x89, modrm, 0x24]) + imm_bytes
            return rex + bytes([0x89, modrm]) + imm_bytes
        if self._is_vm_stack_base(base_vm) and index_vm is not None:
            return x86_load_store_reg_offset(
                is_load=False,
                reg=X86_REGISTER_MAP[rs_val],
                base=X86_REGISTER_MAP[base_vm],
                index=X86_REGISTER_MAP[index_vm],
            )
        ea = self._x86_mem_ea_r11(base_vm=base_vm, index_vm=index_vm, imm=imm)
        rex = x86_encode_rex(w=True, r=rs, b=11)
        modrm = x86_modrm_byte(0, rs, 3)  # [r11]
        return ea + rex + bytes([0x89, modrm])

    def _aarch64_emit_mov_imm64(self, rd: int, imm: int) -> bytes:
        return self._aarch64_mov_imm_bytes(rd, imm)

    def _aarch64_sys_alloc_bump(self) -> bytes:
        """Bump allocator: x1=size → x0=VM-linear ptr; state at ELF_BUMP_SLOT."""
        slot = ELF_BUMP_SLOT
        res = bytearray(self._aarch64_mov_imm_bytes(16, slot))
        for w in (
            0xF9400200,  # ldr x0, [x16]
            0xAA0003F1,  # mov x17, x0
            0x8B010000,  # add x0, x0, x1
            0xF9000200,  # str x0, [x16]
            0xAA1103E0,  # mov x0, x17
        ):
            res.extend(struct.pack("<I", w))
        return bytes(res)

    def _aarch64_vm_translate_x17(self) -> bytes:
        """Add vm_linear_base to effective address in x17 (VM-linear → native)."""
        if not self.vm_linear_base:
            return b""
        return self._aarch64_emit_mov_imm64(16, self.vm_linear_base) + struct.pack(
            "<I", 0x8B100231
        )  # add x17, x17, x16

    def _aarch64_mem_ea_x17(
        self, *, base_vm: int, index_vm: int | None = None, imm: int = 0
    ) -> bytes:
        words = []
        if self._is_vm_stack_base(base_vm):
            if index_vm is not None:
                words.append(0x8B000000 | (index_vm << 16) | (base_vm << 5) | 17)  # add x17, base, idx
            elif imm:
                if not (-4095 <= imm <= 4095):
                    raise ValueError(f"aarch64 AOT: stack imm offset {imm} out of range")
                offset_scaled = (imm >> 3) & 0xFFF
                words.append(0x91000000 | (offset_scaled << 10) | (base_vm << 5) | 17)
            else:
                words.append(0xAA0003E0 | (base_vm << 16) | 17)  # mov x17, base
            return b"".join(struct.pack("<I", w) for w in words)
        if index_vm is not None:
            words.append(0x8B000000 | (index_vm << 16) | (base_vm << 5) | 17)
        elif imm:
            words.extend(self._aarch64_add_reg_imm_words(17, base_vm, imm))
        else:
            words.append(0xAA0003E0 | (base_vm << 16) | 17)
        res = bytearray()
        for w in words:
            res.extend(struct.pack("<I", w))
        res.extend(self._aarch64_vm_translate_x17())
        return bytes(res)

    def _aarch64_ldst_stack_imm(
        self, *, is_load: bool, reg: int, base_vm: int, imm: int
    ) -> bytes:
        """Load/store for VM stack/fp ``[x(base_vm), #imm]`` (N3a driver spills).

        Unsigned ``ldr/str`` only cover 0..32760 (positive, 8-aligned).  Negative
        frame slots use LDUR/STUR (-256..255).  Wider offsets widen via x17.
        """
        if imm > 0 and imm % 8 == 0 and imm <= 32760:
            offset_scaled = imm >> 3
            opc = 0xF9400000 if is_load else 0xF9000000
            w = opc | (offset_scaled << 10) | (base_vm << 5) | reg
            return struct.pack("<I", w)
        if -256 <= imm <= 255:
            simm9 = imm & 0x1FF
            opc = 0xF8400000 if is_load else 0xF8000000
            w = opc | (simm9 << 12) | (base_vm << 5) | reg
            return struct.pack("<I", w)
        words = self._aarch64_add_reg_imm_words(17, base_vm, imm)
        opc = (0xF9400000 if is_load else 0xF9000000) | (17 << 5) | reg
        res = bytearray()
        for w in words:
            res.extend(struct.pack("<I", w))
        res.extend(struct.pack("<I", opc))
        return bytes(res)

    def _aarch64_mem_load(
        self, rd: int, *, base_vm: int, index_vm: int | None = None, imm: int = 0
    ) -> bytes:
        if self._is_vm_stack_base(base_vm) and index_vm is None and imm == 0:
            w = 0xF9400000 | (base_vm << 5) | rd
            return struct.pack("<I", w)
        if self._is_vm_stack_base(base_vm) and index_vm is None and imm != 0:
            return self._aarch64_ldst_stack_imm(
                is_load=True, reg=rd, base_vm=base_vm, imm=imm
            )
        if self._is_vm_stack_base(base_vm) and index_vm is not None:
            w = 0xF8606800 | (index_vm << 16) | (base_vm << 5) | rd
            return struct.pack("<I", w)
        ea = self._aarch64_mem_ea_x17(base_vm=base_vm, index_vm=index_vm, imm=imm)
        w = 0xF9400000 | (17 << 5) | rd  # ldr x(rd), [x17]
        return ea + struct.pack("<I", w)

    def _aarch64_mem_store(
        self, rs_val: int, *, base_vm: int, index_vm: int | None = None, imm: int = 0
    ) -> bytes:
        if self._is_vm_stack_base(base_vm) and index_vm is None and imm == 0:
            w = 0xF9000000 | (base_vm << 5) | rs_val
            return struct.pack("<I", w)
        if self._is_vm_stack_base(base_vm) and index_vm is None and imm != 0:
            return self._aarch64_ldst_stack_imm(
                is_load=False, reg=rs_val, base_vm=base_vm, imm=imm
            )
        if self._is_vm_stack_base(base_vm) and index_vm is not None:
            w = 0xF8206800 | (index_vm << 16) | (base_vm << 5) | rs_val
            return struct.pack("<I", w)
        ea = self._aarch64_mem_ea_x17(base_vm=base_vm, index_vm=index_vm, imm=imm)
        w = 0xF9000000 | (17 << 5) | rs_val  # str x(rs), [x17]
        return ea + struct.pack("<I", w)

    def _x86_sys_print(self) -> bytes:
        """Emit x86_64 sys_write for R1 (RDI): 1 stdout byte or 8-byte i64 word."""
        count = 8 if self.sys_print_words else 1
        return bytes([
            0x57,                         # push rdi
            0x48, 0x89, 0xE6,             # mov rsi, rsp
            0xBF, 0x01, 0x00, 0x00, 0x00, # mov edi, 1
            0xBA, count, 0x00, 0x00, 0x00, # mov edx, count
            0xB8, 0x01, 0x00, 0x00, 0x00, # mov eax, 1
            0x0F, 0x05,                   # syscall
            0x5F,                         # pop rdi
        ])

    def _aarch64_sys_print_words(self) -> list[int]:
        """Emit AArch64 sys_write for R1 (X1): 1 stdout byte or 8-byte i64 word."""
        count_imm = 0xD2800102 if self.sys_print_words else 0xD2800022  # mov x2, #8 / #1
        return [
            0xF81F0FE1,  # str x1, [sp, #-16]!
            0xD2800020,  # mov x0, #1 (stdout)
            0x910003E1,  # mov x1, sp
            count_imm,
            0xD2800808,  # mov x8, #64 (sys_write)
            0xD4000001,  # svc #0
            0xF84107E1,  # ldr x1, [sp], #16
        ]

    def _translate_instruction(self, idx: int, inst: Instruction) -> bytes:
        if self.target_arch == "x86_64":
            return self._translate_x86(idx, inst)
        elif self.target_arch == "aarch64":
            return self._translate_aarch64(idx, inst)
        else:
            raise NotImplementedError(f"Target architecture {self.target_arch} not supported.")

    def _translate_x86(self, idx: int, inst: Instruction) -> bytes:
        """Translate a single VM instruction to x86_64 machine bytes."""
        opcode = inst.opcode
        rd = X86_REGISTER_MAP[inst.rd]
        rs = X86_REGISTER_MAP[inst.rs]
        rt = X86_REGISTER_MAP[inst.rt]
        imm = inst.imm

        if opcode == Opcode.LOAD_IMM:
            rex = x86_encode_rex(w=True, b=rd)
            op = 0xB8 + (rd & 7)
            imm_bytes = struct.pack("<q", imm)
            return rex + bytes([op]) + imm_bytes

        elif opcode in (Opcode.ADD, Opcode.ADD_IMM):
            if inst.is_imm or opcode == Opcode.ADD_IMM:
                rex = x86_encode_rex(w=True, b=rd)
                modrm = x86_modrm_byte(3, 0, rd)
                imm_bytes = struct.pack("<i", imm)
                return rex + bytes([0x81, modrm]) + imm_bytes
            else:
                rex = x86_encode_rex(w=True, r=rt, b=rd)
                modrm = x86_modrm_byte(3, rt, rd)
                return rex + bytes([0x01, modrm])

        elif opcode in (Opcode.SUB, Opcode.SUB_IMM):
            if inst.is_imm or opcode == Opcode.SUB_IMM:
                rex = x86_encode_rex(w=True, b=rd)
                modrm = x86_modrm_byte(3, 5, rd)
                imm_bytes = struct.pack("<i", imm)
                return rex + bytes([0x81, modrm]) + imm_bytes
            else:
                rex = x86_encode_rex(w=True, r=rt, b=rd)
                modrm = x86_modrm_byte(3, rt, rd)
                return rex + bytes([0x29, modrm])

        elif opcode == Opcode.LOAD:
            if inst.is_imm or imm != 0:
                return self._x86_mem_load(inst.rd, base_vm=inst.rs, imm=imm)
            return self._x86_mem_load(inst.rd, base_vm=inst.rs, index_vm=inst.rt)

        elif opcode == Opcode.STORE:
            if inst.is_imm or imm != 0:
                return self._x86_mem_store(inst.rs, base_vm=inst.rd, imm=imm)
            return self._x86_mem_store(inst.rs, base_vm=inst.rd, index_vm=inst.rt)

        elif opcode == Opcode.JUMP:
            if inst.is_imm or imm != 0:
                rex = x86_encode_rex(w=True, b=11)
                op = 0xB8 + (11 & 7)
                self.jump_relocations.append((idx, self.byte_offsets[idx] + 2))
                mov_bytes = rex + bytes([op]) + b"\x00\x00\x00\x00\x00\x00\x00\x00"
                jmp_bytes = bytes([0x41, 0xFF, 0xE3])
                return mov_bytes + jmp_bytes
            else:
                rex = x86_encode_rex(w=False, b=rs)
                return rex + bytes([0xFF, x86_modrm_byte(3, 4, rs)])

        elif opcode == Opcode.JEQ:
            cmp_rex = x86_encode_rex(w=True, r=rt, b=rs)
            cmp_modrm = x86_modrm_byte(3, rt, rs)
            cmp_bytes = cmp_rex + bytes([0x39, cmp_modrm])
            je_bytes = bytearray([0x0F, 0x84, 0x00, 0x00, 0x00, 0x00])
            self.jump_relocations.append((idx, self.byte_offsets[idx] + len(cmp_bytes) + 2))
            return cmp_bytes + bytes(je_bytes)

        elif opcode == Opcode.CALL:
            rex = x86_encode_rex(w=True, b=11)
            op = 0xB8 + (11 & 7)
            self.jump_relocations.append((idx, self.byte_offsets[idx] + 2))
            mov_bytes = rex + bytes([op]) + b"\x00\x00\x00\x00\x00\x00\x00\x00"
            call_bytes = bytes([0x41, 0xFF, 0xD3])
            return mov_bytes + call_bytes

        elif opcode == Opcode.RET:
            return bytes([0xC3])

        elif opcode == Opcode.SYSCALL:
            sys_code = imm
            if sys_code == 1: # SYS_PRINT
                return self._x86_sys_print()
            elif sys_code == 2: # SYS_READ
                return bytes([
                    0x48, 0xC7, 0xC0, 0x00, 0x00, 0x00, 0x00, # mov rax, 0
                    0x0F, 0x05                                # syscall
                ])
            elif sys_code == 7: # SYS_ENC
                return bytes([
                    0x49, 0x83, 0xF8, 0x01, 0x75, 0x3A, 0x48, 0x83, 0xE7, 0x7F, 0x48, 0xC1, 0xE7, 0x18,
                    0x48, 0x83, 0xE6, 0x0F, 0x48, 0xC1, 0xE6, 0x14, 0x48, 0x83, 0xE2, 0x0F, 0x48, 0xC1,
                    0xE2, 0x10, 0x48, 0x81, 0xE1, 0xFF, 0xFF, 0x00, 0x00, 0x48, 0x89, 0xF8, 0x48, 0x09,
                    0xF0, 0x48, 0x09, 0xD0, 0x48, 0x09, 0xC8, 0x49, 0xBB, 0x00, 0x00, 0x00, 0x80, 0x00,
                    0x00, 0x00, 0x00, 0x4C, 0x09, 0xD8, 0xEB, 0x2C, 0x48, 0x83, 0xE7, 0x7F, 0x48, 0xC1,
                    0xE7, 0x18, 0x48, 0x83, 0xE6, 0x0F, 0x48, 0xC1, 0xE6, 0x14, 0x48, 0x83, 0xE2, 0x0F,
                    0x48, 0xC1, 0xE2, 0x10, 0x48, 0x83, 0xE1, 0x0F, 0x48, 0xC1, 0xE1, 0x0C, 0x48, 0x89,
                    0xF8, 0x48, 0x09, 0xF0, 0x48, 0x09, 0xD0, 0x48, 0x09, 0xC8
                ])
            elif sys_code == 5: # SYS_EXIT
                return bytes([
                    0xB8, 0x3C, 0x00, 0x00, 0x00, # mov eax, 60
                    0x0F, 0x05                    # syscall
                ])
            elif sys_code == 3: # SYS_ASSERT
                return bytes([
                    0x48, 0x83, 0xFF, 0x00,       # cmp rdi, 0
                    0x75, 0x0C,                   # jne +12
                    0x48, 0x89, 0xF7,             # mov rdi, rsi
                    0xB8, 0x3C, 0x00, 0x00, 0x00, # mov eax, 60
                    0x0F, 0x05                    # syscall
                ])
            elif sys_code == 4: # SYS_ALLOC
                return self._x86_sys_alloc_bump()
            elif sys_code == 6: # SYS_ISNEG
                return bytes([
                    0x31, 0xC0,                   # xor eax, eax
                    0x48, 0x83, 0xFF, 0x00,       # cmp rdi, 0
                    0x79, 0x07,                   # jge +7
                    0x48, 0xC7, 0xC0, 0x01, 0x00, 0x00, 0x00
                ])
            elif sys_code == 8: # SYS_FORK
                return bytes([
                    0xB8, 0x39, 0x00, 0x00, 0x00, # mov eax, 57
                    0x0F, 0x05                    # syscall
                ])
            elif sys_code == 9: # SYS_EXECVE
                return bytes([
                    0xB8, 0x3B, 0x00, 0x00, 0x00, # mov eax, 59
                    0x0F, 0x05                    # syscall
                ])
            elif sys_code == 10: # SYS_WAITPID
                return bytes([
                    0x48, 0x83, 0xEC, 0x08,       # sub rsp, 8
                    0x48, 0x89, 0xE6,             # mov rsi, rsp
                    0x31, 0xD2,                   # xor edx, edx
                    0x45, 0x31, 0xD2,             # xor r10d, r10d
                    0x48, 0xC7, 0xC0, 0x3D, 0x00, 0x00, 0x00, # mov rax, 61
                    0x0F, 0x05,                   # syscall
                    0x48, 0x85, 0xC0,             # test rax, rax
                    0x78, 0x12,                   # js error
                    0x8B, 0x34, 0x24,             # mov esi, [rsp]
                    0x40, 0xF6, 0xC6, 0x7F,       # test sil, 0x7f
                    0x75, 0x08,                   # jnz error
                    0xC1, 0xEE, 0x08,             # shr esi, 8
                    0x48, 0x89, 0xF0,             # mov rax, rsi
                    0xEB, 0x07,                   # jmp finish
                    # error:
                    0x48, 0xC7, 0xC0, 0xFF, 0xFF, 0xFF, 0xFF, # mov rax, -1
                    # finish:
                    0x48, 0x83, 0xC4, 0x08        # add rsp, 8
                ])
            else:
                return bytes([
                    0x48, 0x83, 0xFC, 0x01,       # cmp r12, 1
                    0x75, 0x14,                   # jne +20
                    0x57, 0x48, 0x89, 0xE6, 0xBF, 0x01, 0x00, 0x00, 0x00, 0xBA, 0x01, 0x00, 0x00, 0x00, 0xB8, 0x01, 0x00, 0x00, 0x00, 0x0F, 0x05, 0x5F,
                    0xEB, 0x1D,                   # jmp +29
                    0x48, 0x83, 0xFC, 0x05,       # cmp r12, 5
                    0x75, 0x07,                   # jne +7
                    0xB8, 0x3C, 0x00, 0x00, 0x00, 0x0F, 0x05,
                    0xEB, 0x0E,                   # jmp +14
                    0x48, 0x83, 0xFC, 0x04,       # cmp r12, 4
                    0x75, 0x07,                   # jne +7
                    0x48, 0xC7, 0xC0, 0x00, 0x00, 0x60, 0x00,
                    0xEB, 0x02,
                    0x0F, 0x05
                ])

    def _aarch64_add_reg_imm_words(self, rd: int, rs: int, imm: int) -> List[int]:
        """``add x(rd), x(rs), #imm`` / ``sub`` for negative; widen via x16 when needed."""
        if 0 <= imm <= 4095:
            return [0x91000000 | ((imm & 0xFFF) << 10) | (rs << 5) | rd]
        if imm < 0:
            neg = -imm
            if neg <= 4095:
                return [0xD1000000 | ((neg & 0xFFF) << 10) | (rs << 5) | rd]
        words = []
        mov_bytes = self._aarch64_mov_imm_bytes(16, imm & 0xFFFFFFFFFFFFFFFF)
        for i in range(0, len(mov_bytes), 4):
            words.append(struct.unpack_from("<I", mov_bytes, i)[0])
        words.append(0x8B100000 | (16 << 16) | (rs << 5) | rd)  # add x(rd), x(rs), x16
        return words

    def _translate_aarch64(self, idx: int, inst: Instruction) -> bytes:
        """Translate a single VM instruction to AArch64 (ARM64) machine words (4 bytes each)."""
        opcode = inst.opcode
        rd = inst.rd
        rs = inst.rs
        rt = inst.rt
        imm = inst.imm

        words = []

        if opcode == Opcode.LOAD_IMM:
            # movz x(rd), #imm16
            # Opcode format: 0xD2800000 | (imm16 << 5) | rd
            # For simplicity, we assume immediate fits in 16-bit unsigned (0-65535).
            # If not, we can load it using movz + movk.
            if 0 <= imm <= 65535:
                w = 0xD2800000 | (imm << 5) | rd
                words.append(w)
            else:
                low = imm & 0xFFFF
                h1 = (imm >> 16) & 0xFFFF
                h2 = (imm >> 32) & 0xFFFF
                h3 = (imm >> 48) & 0xFFFF
                words.append(0xD2800000 | (low << 5) | rd) # movz
                if h1:
                    words.append(0xF2A00000 | (h1 << 5) | rd) # movk LSL 16
                if h2:
                    words.append(0xF2C00000 | (h2 << 5) | rd) # movk LSL 32
                if h3:
                    words.append(0xF2E00000 | (h3 << 5) | rd) # movk LSL 48

        elif opcode in (Opcode.ADD, Opcode.ADD_IMM):
            if inst.is_imm or opcode == Opcode.ADD_IMM:
                words.extend(self._aarch64_add_reg_imm_words(rd, rs, imm))
            else:
                # add x(rd), x(rs), x(rt)
                w = 0x8B000000 | (rt << 16) | (rs << 5) | rd
                words.append(w)

        elif opcode in (Opcode.SUB, Opcode.SUB_IMM):
            if inst.is_imm or opcode == Opcode.SUB_IMM:
                # sub x(rd), x(rs), #imm12
                w = 0xD1000000 | ((imm & 0xFFF) << 10) | (rs << 5) | rd
                words.append(w)
            else:
                # sub x(rd), x(rs), x(rt)
                w = 0xCB000000 | (rt << 16) | (rs << 5) | rd
                words.append(w)

        elif opcode == Opcode.LOAD:
            chunk = (
                self._aarch64_mem_load(rd, base_vm=rs, imm=imm)
                if (inst.is_imm or imm != 0)
                else self._aarch64_mem_load(rd, base_vm=rs, index_vm=rt)
            )
            for i in range(0, len(chunk), 4):
                words.append(struct.unpack("<I", chunk[i : i + 4])[0])

        elif opcode == Opcode.STORE:
            chunk = (
                self._aarch64_mem_store(rs, base_vm=rd, imm=imm)
                if (inst.is_imm or imm != 0)
                else self._aarch64_mem_store(rs, base_vm=rd, index_vm=rt)
            )
            for i in range(0, len(chunk), 4):
                words.append(struct.unpack("<I", chunk[i : i + 4])[0])

        elif opcode == Opcode.JUMP:
            if inst.is_imm or imm != 0:
                # B target
                # We place a placeholder B instruction (0x14000000) and relocate offset later
                self.jump_relocations.append((idx, self.byte_offsets[idx] + len(words) * 4))
                words.append(0x14000000)
            else:
                # br x(rs)
                words.append(0xD61F0000 | (rs << 5))

        elif opcode == Opcode.JEQ:
            # cmp x(rs), x(rt) -> subs xzr, x(rs), x(rt)
            # Opcode format: 0xEB000000 | (shift << 22) | (Rm << 16) | (Rn << 5) | Rd
            # For subs xzr, x(rs), x(rt): sf=1, op=1, S=1 -> 0xEB000000 | (rt << 16) | (rs << 5) | 31 (XZR)
            cmp_inst = 0xEB000000 | (rt << 16) | (rs << 5) | 31 # XZR = 31
            words.append(cmp_inst)
            
            self.jump_relocations.append((idx, self.byte_offsets[idx] + len(words) * 4))
            words.append(0x54000000) # B.EQ placeholder

        elif opcode == Opcode.CALL:
            # Match VirtualMachine: push return address on R12 (x12), then branch.
            # Hardware BL alone overwrites x30 and breaks nested CALL without saves.
            # Sequence: adr x14, next; str x14, [x12, #-8]!; b/br target; next:
            # adr x14, #+12 (fixed: str + branch = 8 bytes after adr → next at +12)
            words.append(0x1000006E)
            words.append(0xF81F8D8E)  # str x14, [x12, #-8]!
            if inst.is_imm or imm != 0:
                self.jump_relocations.append(
                    (idx, self.byte_offsets[idx] + len(words) * 4)
                )
                words.append(0x14000000)  # B placeholder (relocated like JUMP)
            else:
                # br x(rs) — return already stacked; do not use blr/x30
                words.append(0xD61F0000 | (rs << 5))

        elif opcode == Opcode.RET:
            # Pop return address from x12 stack and branch (matches VM RET)
            words.append(0xF840858E)  # ldr x14, [x12], #8
            words.append(0xD61F01C0)  # br x14

        elif opcode == Opcode.SYSCALL:
            sys_code = imm
            if sys_code == 1: # SYS_PRINT
                words.extend(self._aarch64_sys_print_words())
            elif sys_code == 2: # SYS_READ
                # Linux ARM64 sys_read: X8 = 63, X0 = fd (in R1->X1), X1 = buf (in R2->X2), X2 = count (in R3->X3).
                # mov x0, x1
                # mov x1, x2
                # mov x2, x3
                # mov x8, #63
                # svc #0
                words.extend([
                    0xAA0103E0,
                    0xAA0203E1,
                    0xAA0303E2,
                    0xD28007E8,
                    0xD4000001
                ])
            elif sys_code == 7: # SYS_ENC
                # Pack instruction word inside X0 using conditional branching
                words.extend([
                    0xf10004bf, # cmp x5, #1
                    0x540001c1, # b.ne else_label (+14 words)
                    0x92401821, # and x1, x1, #0x7f
                    0xd3689c21, # lsl x1, x1, #24
                    0x92400c42, # and x2, x2, #0xf
                    0xd36cac42, # lsl x2, x2, #20
                    0x92400c63, # and x3, x3, #0xf
                    0xd370bc63, # lsl x3, x3, #16
                    0x92403c84, # and x4, x4, #0xffff
                    0xaa020020, # orr x0, x1, x2
                    0xaa030000, # orr x0, x0, x3
                    0xaa040000, # orr x0, x0, x4
                    0xd2b00005, # mov x5, #0x80000000
                    0xaa050000, # orr x0, x0, x5
                    0x1400000c, # b end_label (+12 words)
                    # else_label (R5 == 0)
                    0x92401821, # and x1, x1, #0x7f
                    0xd3689c21, # lsl x1, x1, #24
                    0x92400c42, # and x2, x2, #0xf
                    0xd36cac42, # lsl x2, x2, #20
                    0x92400c63, # and x3, x3, #0xf
                    0xd370bc63, # lsl x3, x3, #16
                    0x92400c84, # and x4, x4, #0xf
                    0xd374cc84, # lsl x4, x4, #12
                    0xaa020020, # orr x0, x1, x2
                    0xaa030000, # orr x0, x0, x3
                    0xaa040000, # orr x0, x0, x4
                    # end_label
                ])
            elif sys_code == 5: # SYS_EXIT
                # Linux ARM64 sys_exit: X8 = 93, X0 = exit code (in R1 -> X1).
                # mov x0, x1          -> 0xAA0103E0
                # mov x8, #93         -> 0xD2800BA8
                # svc #0              -> 0xD4000001
                words.extend([
                    0xAA0103E0,
                    0xD2800BA8,
                    0xD4000001
                ])
            elif sys_code == 3: # SYS_ASSERT
                # cmp x1, #0 (R1 assert condition) -> subs xzr, x1, #0 -> 0xF100003F
                # b.ne +16 (skip exit)             -> 0x54000081 (NE = 1, offset 4 instructions = 16 bytes)
                # mov x0, x2 (R2 reject code)      -> 0xAA0203E0
                # mov x8, #93 (sys_exit)           -> 0xD2800BA8
                # svc #0                           -> 0xD4000001
                words.extend([
                    0xF100003F,
                    0x54000081,
                    0xAA0203E0,
                    0xD2800BA8,
                    0xD4000001
                ])
            elif sys_code == 4: # SYS_ALLOC
                bump = self._aarch64_sys_alloc_bump()
                for i in range(0, len(bump), 4):
                    words.append(struct.unpack("<I", bump[i : i + 4])[0])
            elif sys_code == 6: # SYS_ISNEG
                # cmp x1, #0               -> 0xF100003F
                # cset x0, lt (lt = 11)    -> 0x9A9F57E0
                words.extend([
                    0xF100003F,
                    0x9A9F57E0
                ])
            elif sys_code == 8: # SYS_FORK
                words.extend([
                    0xD2800220, # mov x0, #17 (flags)
                    0xD2800001, # mov x1, #0
                    0xD2800002, # mov x2, #0
                    0xD2800003, # mov x3, #0
                    0xD2800004, # mov x4, #0
                    0xD2801B88, # mov x8, #220 (sys_clone)
                    0xD4000001  # svc #0
                ])
            elif sys_code == 9: # SYS_EXECVE
                words.extend([
                    0xAA0103E0, # mov x0, x1 (filename)
                    0xAA0203E1, # mov x1, x2 (argv)
                    0xAA0303E2, # mov x2, x3 (envp)
                    0xD2801BA8, # mov x8, #221 (sys_execve)
                    0xD4000001  # svc #0
                ])
            elif sys_code == 10: # SYS_WAITPID
                words.extend([
                    0xD10043FF, # sub sp, sp, #16
                    0xF90003FF, # str xzr, [sp]
                    0xAA0103E0, # mov x0, x1
                    0x910003E1, # mov x1, sp
                    0xAA1F03E2, # mov x2, xzr
                    0xAA1F03E3, # mov x3, xzr
                    0xD2802088, # mov x8, #260 (sys_wait4)
                    0xD4000001, # svc #0
                    0xF100001F, # cmp x0, #0
                    0x540000EB, # b.lt error_label (7 instructions offset)
                    0xB94003E4, # ldr w4, [sp]
                    0x53001885, # ubfx w5, w4, #0, #7
                    0x710000BF, # cmp w5, #0
                    0x54000061, # b.ne error_label (3 instructions offset)
                    0x53083C80, # ubfx w0, w4, #8, #8
                    0x14000002, # b finish_label (2 instructions offset)
                    0x92800000, # error_label: mov x0, #-1
                    0x910043FF  # finish_label: add sp, sp, #16
                ])
            else:
                # Dynamic dispatch using X11 (R11) -> REGISTER_MAP[11]
                # Default exit 255 for now
                words.extend([
                    0xD2801FE0,
                    0xD2800BA8,
                    0xD4000001
                ])

        # Pack instruction words to little-endian bytes
        res = bytearray()
        for w in words:
            res.extend(struct.pack("<I", w))
        return bytes(res)


def build_elf_binary(
    machine_code: bytes,
    target_arch: str = None,
    *,
    vm_image: bytes = b"",
    vm_linear_size: int = VM_LINEAR_SIZE,
    heap_start_vm: int | None = None,
) -> bytes:
    """Build a complete, executable 64-bit ELF binary wrapping the machine code.

    When ``vm_image`` is non-empty (encoded inst bytes + LXB static_data, optional
    high linear ``plants``), it is embedded after the native code at
    ``vm_linear_base`` so VM-linear peek/poke addresses match the Python
    ``VirtualMachine`` layout.  PT_LOAD ``memsz`` covers ``vm_linear_size`` bytes
    of VM-linear space (tail zero-filled BSS) so pack_base / scratch-scale addrs
    map without expanding on-disk filesz.  The bump allocator counter lives at
    ``ELF_BUMP_SLOT`` and is seeded to ``heap_start_vm``.
    """
    if target_arch is None:
        arch = platform.machine().lower()
        if "arm64" in arch or "aarch64" in arch:
            target_arch = "aarch64"
        else:
            target_arch = "x86_64"
    else:
        target_arch = target_arch.lower()

    headers_size = ELF_HEADERS_SIZE
    code_start_addr = ELF_BASE + headers_size
    padded_code = machine_code + b"\x00" * (
        (_align_up(len(machine_code), VM_IMAGE_ALIGN) - len(machine_code))
        % VM_IMAGE_ALIGN
    )
    if heap_start_vm is None:
        heap_start_vm = _align_up(len(vm_image), VM_IMAGE_ALIGN) if vm_image else 0

    machine_code_type = 62 if target_arch == "x86_64" else 183
    align = 0x10000

    payload = padded_code + vm_image
    bump_payload_off = ELF_BUMP_SLOT - ELF_BASE - headers_size
    min_image = bump_payload_off + 8
    if len(payload) < min_image:
        payload += b"\x00" * (min_image - len(payload))
    payload_arr = bytearray(payload)
    struct.pack_into("<Q", payload_arr, bump_payload_off, heap_start_vm)

    filesz = len(payload_arr)
    min_memsz = headers_size + len(padded_code) + vm_linear_size
    memsz = max(filesz, ELF_MEMSZ, min_memsz)
    if len(payload_arr) < memsz:
        payload_arr.extend(b"\x00" * (memsz - len(payload_arr)))

    elf_header = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00",
        2,
        machine_code_type,
        1,
        code_start_addr,
        64,
        0,
        0,
        64,
        56,
        1,
        0,
        0,
        0,
    )

    program_header = struct.pack(
        "<IIQQQQQQ",
        1,
        7,
        0,
        ELF_BASE,
        ELF_BASE,
        filesz,
        memsz,
        align,
    )

    return elf_header + program_header + bytes(payload_arr)


def _vm_image_from_instructions(
    instructions: List[Instruction],
    static_data: bytes = b"",
    *,
    plants: dict[int, bytes] | None = None,
) -> tuple[bytes, int]:
    inst_bytes = b"".join(encode_instruction(inst) for inst in instructions)
    return build_vm_linear_image(inst_bytes, static_data, plants=plants)


def instructions_from_lxb(lxb: bytes) -> List[Instruction]:
    """Decode an LXB\\x01 image into Instruction objects for AOT."""
    from skylang.clay.backend.bytecode_compiler import Bytecode

    return list(Bytecode.from_bytes(lxb).instructions)


def aot_elf_from_instructions(
    instructions: List[Instruction],
    *,
    static_data: bytes = b"",
    vm_plants: dict[int, bytes] | None = None,
    target_arch: str | None = None,
    sys_print_words: bool = False,
) -> bytes:
    """AOT-compile VM instructions to a runnable ELF binary."""
    inst_list = list(instructions)
    vm_image, heap_start_vm = _vm_image_from_instructions(
        inst_list, static_data, plants=vm_plants
    )
    vm_linear_base = 0
    machine_code = b""
    for _ in range(8):
        compiler = AOTCompiler(
            inst_list, target_arch=target_arch, sys_print_words=sys_print_words
        )
        machine_code = compiler.compile(vm_linear_base=vm_linear_base)
        new_base = compute_vm_linear_base(len(machine_code))
        if new_base == vm_linear_base:
            break
        vm_linear_base = new_base
    return build_elf_binary(
        machine_code,
        target_arch=target_arch,
        vm_image=vm_image,
        heap_start_vm=heap_start_vm,
    )


def aot_elf_from_lxb(lxb: bytes, *, target_arch: str | None = None) -> bytes:
    """AOT-compile an LXB\\x01 image (instructions + static_data) to ELF."""
    from skylang.clay.backend.bytecode_compiler import Bytecode

    bc = Bytecode.from_bytes(lxb)
    return aot_elf_from_instructions(
        bc.instructions, static_data=bc.static_data, target_arch=target_arch
    )


def can_exec_elf(elf: bytes) -> tuple[bool, str]:
    """Return (True, '') iff the current host OS and CPU can natively execve this ELF."""
    import sys

    if sys.platform != "linux":
        return False, f"native ELF execution requires Linux (host={sys.platform})"
    if len(elf) < 20 or elf[:4] != b"\x7fELF":
        return False, "payload is not an ELF binary"
    e_machine = struct.unpack("<H", elf[18:20])[0]
    arch = platform.machine().lower()
    if e_machine == 183 and arch not in {"aarch64", "arm64"}:
        return False, f"AArch64 ELF (e_machine=183) cannot execute on host arch {arch}"
    if e_machine == 62 and arch not in {"x86_64", "amd64"}:
        return False, f"x86_64 ELF (e_machine=62) cannot execute on host arch {arch}"
    return True, ""


def exec_elf_bytes(elf: bytes, *, timeout: float = 5.0) -> subprocess.CompletedProcess:
    """Write ELF to a temp file, chmod 0o700, exec, return CompletedProcess."""
    import os
    import sys
    import tempfile

    ok, reason = can_exec_elf(elf)
    if not ok:
        if "pytest" in sys.modules:
            import pytest

            pytest.skip(reason)
        raise OSError(reason)

    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp.write(elf)
        path = tmp.name
    try:
        os.chmod(path, 0o700)
        return subprocess.run(
            [path],
            capture_output=True,
            timeout=timeout,
        )
    finally:
        if os.path.exists(path):
            os.remove(path)


def run_lxb_native_print_byte(lxb: bytes, *, timeout: float = 5.0) -> int:
    """AOT-exec an LXB image and return the first SYS_PRINT byte as int.

    Native AOT SYS_PRINT writes R1 as a single stdout byte (not a decimal
    string). Python LXBVM SYS_PRINT appends the integer to ``vm.stdout``.
    For values in 0..255 the native byte equals the VM integer — use that
    as the wedge-shrink witness.

    **Honesty:** compilation/AOT still use the Python host. Execution of the
    resulting ELF does **not** use ``VirtualMachine``.
    """
    instructions = instructions_from_lxb(lxb)
    from skylang.clay.backend.bytecode_compiler import Bytecode

    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(instructions, static_data=bc.static_data)
    result = exec_elf_bytes(elf, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(
            f"native LXB ELF exited {result.returncode}; stderr={result.stderr!r}"
        )
    if not result.stdout:
        raise RuntimeError("native LXB ELF printed no SYS_PRINT byte")
    return result.stdout[0]


def decode_native_print_words(stdout: bytes) -> list[int]:
    """Decode stdout from native AOT ``sys_print_words`` mode (LE i64 per SYS_PRINT)."""
    if len(stdout) % 8:
        raise ValueError(
            f"native print-word stdout length {len(stdout)} is not a multiple of 8"
        )
    return [struct.unpack("<q", stdout[i : i + 8])[0] for i in range(0, len(stdout), 8)]


def build_n1d_tiny_module_slice_instructions(
    *,
    pack_base: int,
    pipeline_word_count: int,
    pipeline_eval: int,
) -> List[Instruction]:
    """Hand LXB for N1d: peek ``static_data`` entry_fid + sealed pipeline fingerprint.

    Host supplies word count and eval from the Python module pipeline (full driver).
    Native replays header peek + fingerprint prints — not y0_codegen / not full word dump.
    """
    insts: List[Instruction] = []
    insts.extend(emit_load_imm_wide(2, pack_base))
    insts.append(Instruction(Opcode.LOAD, rd=1, rs=2, imm=0, is_imm=True))  # entry_fid
    insts.append(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True))
    insts.extend(emit_load_imm_wide(1, pipeline_word_count))
    insts.append(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True))
    insts.extend(emit_load_imm_wide(1, pipeline_eval))
    insts.append(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True))
    insts.extend(emit_load_imm_wide(1, 0))
    insts.append(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True))
    return insts


def build_n1d_module_slice_lxb(
    *,
    static_data: bytes,
    pipeline_word_count: int,
    pipeline_eval: int,
) -> bytes:
    """Pack N1d slice instructions + ``static_data``; fixed-point ``pack_base`` bake."""
    from skylang.clay.backend.bytecode_compiler import Bytecode

    pack_guess = 0
    insts: List[Instruction] = []
    for _ in range(6):
        insts = build_n1d_tiny_module_slice_instructions(
            pack_base=pack_guess,
            pipeline_word_count=pipeline_word_count,
            pipeline_eval=pipeline_eval,
        )
        pack = len(insts) * 4
        if pack == pack_guess:
            break
        pack_guess = pack
    return Bytecode(instructions=insts, static_data=static_data).to_bytes()


def sealed_stdout_fingerprint(words: list[int]) -> int:
    """Deterministic sealed hash for partial native smoke (N2c).

    Host-computed from Python ``vm.stdout``; native replay should match when the
    frozen driver smoke succeeds. Not a cryptographic claim — wedge witness only.
    """
    h = len(words) & 0xFFFFFFFFFFFFFFFF
    for w in words:
        h = ((h * 1_315_423_911) + (int(w) & 0xFFFFFFFFFFFFFFFF)) & 0xFFFFFFFFFFFFFFFF
    return h


def witness_frozen_driver_native_matches_vm(
    lxb: bytes,
    *,
    timeout: float = 120.0,
    max_steps: int = 50_000_000,
) -> tuple[list[int], list[int]]:
    """N3d shared harness: frozen driver native stdout vs Python ``VirtualMachine``.

    Asserts full stdout equality, first-print prefix, and sealed fingerprint.
    Used by the C1s–C1x multi-fixture closed-loop suite. Still Python-staged
    AOT — not zero-Python / not host retirement.
    """
    from skylang.clay.vm.interpreter import VirtualMachine

    vm = VirtualMachine()
    vm.load_program(lxb)
    vm.run(max_steps=max_steps)
    expected = [int(x) for x in vm.stdout]
    if not expected:
        raise AssertionError("frozen driver fixture must SYS_PRINT pipeline words")
    native = run_frozen_driver_native_print_words(lxb, timeout=timeout)
    if native != expected:
        raise AssertionError(
            f"native stdout mismatch: len {len(native)} vs {len(expected)}"
        )
    if native[:3] != expected[:3]:
        raise AssertionError(
            f"native prefix mismatch: {native[:3]} vs {expected[:3]}"
        )
    if sealed_stdout_fingerprint(native) != sealed_stdout_fingerprint(expected):
        raise AssertionError("native sealed fingerprint mismatch")
    return expected, native


def run_frozen_driver_native_print_words(lxb: bytes, *, timeout: float = 600.0) -> list[int]:
    """AOT-exec frozen module driver LXB (37k insts) with ``sys_print_words``.

    Longer default timeout than ``run_lxb_native_print_words`` — driver AOT compile
    + exec is heavier than N2a/N2b pipeline artifacts. Still Python-staged AOT;
    witnesses driver stdout (pipeline insn words), not full C1-on-native eval.
    N3a: N2b-class subject under frozen driver (AArch64 negative FP spill fix).
    N3b: C1o-scale codegen slice (~315 pipeline words) under same driver path.
    N3c: full ``y0_codegen.ly`` closed-loop (**30938** pipeline words; ~5–6 min
    on aarch64 host). N3d: C1s–C1x multi-fixture suite via
    ``witness_frozen_driver_native_matches_vm`` (~82–88 words each).
    """
    return run_lxb_native_print_words(lxb, timeout=timeout)


def run_lxb_native_print_words(lxb: bytes, *, timeout: float = 5.0) -> list[int]:
    """AOT-exec an LXB image and return ``vm.stdout``-style ints from i64 SYS_PRINT.

    Opt-in ``sys_print_words`` AOT mode writes each R1 value as an 8-byte
    little-endian word on stdout (values may exceed 255). Default 1-byte
    ``run_lxb_native_print_byte`` remains unchanged for the existing wedge.

    **Honesty:** compilation/AOT still use the Python host. Execution of the
    resulting ELF does **not** use ``VirtualMachine``.

    Witnessed through **N3c** for the frozen module driver with full
    ``y0_codegen.ly`` closed-loop (**30938** pipeline words), **N3b** for C1o-scale
    codegen slice (``closed_loop_wedge_c1o_slice.ly``, **315** words), **N3a**
    for N2b-class subject (``native_wedge_n2b.ly``, ~137 words), and **N3d** for
    C1s–C1x multi-fixture closed-loop wedges (~82–88 words each) — native stdout
    matches Python ``vm.stdout``. **N2c** for tiny ``native_wedge_n1d.ly`` fixture.
    Still host-staged AOT / not zero-Python. Also **N2b** for thicker module-pipeline
    LXBs when stdout is non-empty, even if ``SYS_EXIT`` leaves a non-zero OS status
    (module harness may exit with the result in R1).
    """
    from skylang.clay.backend.bytecode_compiler import Bytecode

    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(
        bc.instructions, static_data=bc.static_data, sys_print_words=True
    )
    result = exec_elf_bytes(elf, timeout=timeout)
    if not result.stdout:
        if result.returncode != 0:
            raise RuntimeError(
                f"native LXB ELF exited {result.returncode}; stderr={result.stderr!r}"
            )
        raise RuntimeError("native LXB ELF printed no SYS_PRINT words")
    # Module-pipeline harness LXBs often SYS_EXIT with the result still in R1 (e.g. 42).
    return decode_native_print_words(result.stdout)
