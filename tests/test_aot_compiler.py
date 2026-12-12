"""Unit tests for the Ahead-of-Time (AOT) x86_64 ELF binary compiler."""

import os
import platform
import subprocess
import sys
import tempfile

import pytest

from skylang.clay.vm.interpreter import Instruction, Opcode
from skylang.clay.vm.aot_compiler import AOTCompiler, build_elf_binary

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or platform.machine().lower() not in {"x86_64", "amd64"},
    reason="x86_64 Linux ELF execution test",
)


def test_aot_compiler_generates_runnable_native_binary():
    """Verify that the AOT compiler generates a valid ELF binary that executes natively and prints 'OK'."""
    # Build a simple bytecode instruction array:
    # 1. LOAD_IMM R1, 79 (ASCII 'O')
    # 2. SYSCALL 1 (SYS_PRINT)
    # 3. LOAD_IMM R1, 75 (ASCII 'K')
    # 4. SYSCALL 1 (SYS_PRINT)
    # 5. LOAD_IMM R1, 0 (Exit status 0)
    # 6. SYSCALL 5 (SYS_EXIT)
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=1, rs=0, rt=0, imm=79),
        Instruction(Opcode.SYSCALL, rd=0, rs=0, rt=0, imm=1),
        Instruction(Opcode.LOAD_IMM, rd=1, rs=0, rt=0, imm=75),
        Instruction(Opcode.SYSCALL, rd=0, rs=0, rt=0, imm=1),
        Instruction(Opcode.LOAD_IMM, rd=1, rs=0, rt=0, imm=0),
        Instruction(Opcode.SYSCALL, rd=0, rs=0, rt=0, imm=5),
    ]

    # Compile bytecode to x86_64 machine code
    compiler = AOTCompiler(instructions)
    machine_code = compiler.compile()

    # Wrap the machine code in a standard ELF executable format
    elf_data = build_elf_binary(machine_code)

    # Write ELF to a temporary file
    with tempfile.NamedTemporaryFile(delete=False) as temp_elf:
        temp_elf.write(elf_data)
        temp_file_name = temp_elf.name

    try:
        # Mark the file as executable (chmod +x)
        os.chmod(temp_file_name, 0o700)

        # Execute the binary natively on the host Linux OS
        result = subprocess.run(
            [temp_file_name],
            capture_output=True,
            text=True,
            timeout=5,
        )

        # Assert correct execution behavior
        assert result.returncode == 0
        assert result.stdout == "OK"

    finally:
        # Clean up temporary file
        if os.path.exists(temp_file_name):
            os.remove(temp_file_name)


def test_aot_compiler_process_spawning():
    """Verify that the AOT compiler compiles SYS_FORK, SYS_EXECVE, and SYS_WAITPID correctly."""
    instructions = [
        # Write path string '/bin/true\0' at 0x450000 using two 64-bit stores
        Instruction(Opcode.LOAD_IMM, rd=5, imm=0x450000),
        Instruction(Opcode.LOAD_IMM, rd=6, imm=8462954396847268399), # '/bin/tru'
        Instruction(Opcode.STORE, rd=5, rs=6, imm=0, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=6, imm=101), # 'e' + '\0'
        Instruction(Opcode.STORE, rd=5, rs=6, imm=8, is_imm=True),

        # Write argv array ['/bin/true', NULL] at 0x450100
        Instruction(Opcode.LOAD_IMM, rd=5, imm=0x450100),
        Instruction(Opcode.LOAD_IMM, rd=6, imm=0x450000),
        Instruction(Opcode.STORE, rd=5, rs=6, imm=0, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=6, imm=0),
        Instruction(Opcode.STORE, rd=5, rs=6, imm=8, is_imm=True),

        # Write envp array [NULL] at 0x450200
        Instruction(Opcode.LOAD_IMM, rd=5, imm=0x450200),
        Instruction(Opcode.LOAD_IMM, rd=6, imm=0),
        Instruction(Opcode.STORE, rd=5, rs=6, imm=0, is_imm=True),

        # 1. SYS_FORK (8)
        Instruction(Opcode.SYSCALL, imm=8),

        # 2. Check if child (R0 == 0)
        Instruction(Opcode.LOAD_IMM, rd=7, imm=0),
        # If R0 == 0, jump to child block at index 21
        Instruction(Opcode.JEQ, rs=0, rt=7, imm=21),

        # Parent block (index 16):
        Instruction(Opcode.LOAD_IMM, rd=6, imm=0),
        Instruction(Opcode.ADD, rd=1, rs=0, rt=6),
        # SYS_WAITPID (10)
        Instruction(Opcode.SYSCALL, imm=10),
        # Exit status
        Instruction(Opcode.ADD, rd=1, rs=0, rt=6),
        # SYS_EXIT (5)
        Instruction(Opcode.SYSCALL, imm=5),

        # Child block (index 21):
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0x450000),
        Instruction(Opcode.LOAD_IMM, rd=2, imm=0x450100),
        Instruction(Opcode.LOAD_IMM, rd=3, imm=0x450200),
        # SYS_EXECVE (9)
        Instruction(Opcode.SYSCALL, imm=9),
        # If execve fails, exit with status 127
        Instruction(Opcode.LOAD_IMM, rd=1, imm=127),
        Instruction(Opcode.SYSCALL, imm=5),
    ]

    compiler = AOTCompiler(instructions)
    machine_code = compiler.compile()
    elf_data = build_elf_binary(machine_code)

    with tempfile.NamedTemporaryFile(delete=False) as temp_elf:
        temp_elf.write(elf_data)
        temp_file_name = temp_elf.name

    try:
        os.chmod(temp_file_name, 0o700)
        result = subprocess.run(
            [temp_file_name],
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert result.returncode == 0
    finally:
        if os.path.exists(temp_file_name):
            os.remove(temp_file_name)


def test_aot_compiler_sys_enc():
    """Verify that SYS_ENC (7) successfully packs instructions in native mode."""
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=1, rs=0, rt=0, imm=16),  # ADD opcode
        Instruction(Opcode.LOAD_IMM, rd=2, rs=0, rt=0, imm=2),   # rd = r2
        Instruction(Opcode.LOAD_IMM, rd=3, rs=0, rt=0, imm=3),   # rs = r3
        Instruction(Opcode.LOAD_IMM, rd=4, rs=0, rt=0, imm=4),   # rt = r4
        Instruction(Opcode.LOAD_IMM, rd=5, rs=0, rt=0, imm=0),   # is_imm = 0
        Instruction(Opcode.SYSCALL, imm=7),                      # SYS_ENC (7) -> R0
        Instruction(Opcode.LOAD_IMM, rd=6, imm=270745600),       # expected: 0x10234000
        Instruction(Opcode.SUB, rd=0, rs=0, rt=6),
        Instruction(Opcode.LOAD_IMM, rd=7, imm=0),
        Instruction(Opcode.JEQ, rs=0, rt=7, imm=12),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=1),
        Instruction(Opcode.SYSCALL, imm=5),
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0),
        Instruction(Opcode.SYSCALL, imm=5),
    ]

    compiler = AOTCompiler(instructions)
    machine_code = compiler.compile()
    elf_data = build_elf_binary(machine_code)

    with tempfile.NamedTemporaryFile(delete=False) as temp_elf:
        temp_elf.write(elf_data)
        temp_file_name = temp_elf.name

    try:
        os.chmod(temp_file_name, 0o700)
        result = subprocess.run(
            [temp_file_name],
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert result.returncode == 0
    finally:
        if os.path.exists(temp_file_name):
            os.remove(temp_file_name)


def test_aot_compiler_sys_read():
    """Verify that SYS_READ (2) successfully reads data from stdin in native mode."""
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0),        # stdin fd
        Instruction(Opcode.LOAD_IMM, rd=2, imm=0x450000), # buffer address
        Instruction(Opcode.LOAD_IMM, rd=3, imm=1),        # read count
        Instruction(Opcode.SYSCALL, imm=2),               # SYS_READ (2) -> R0
        # Check bytes read (R0 == 1)
        Instruction(Opcode.LOAD_IMM, rd=5, imm=1),
        Instruction(Opcode.JEQ, rs=0, rt=5, imm=8),
        # Exit with status 99 on failure
        Instruction(Opcode.LOAD_IMM, rd=1, imm=99),
        Instruction(Opcode.SYSCALL, imm=5),
        # Read the byte from memory at 0x450000
        Instruction(Opcode.LOAD_IMM, rd=2, imm=0x450000),
        Instruction(Opcode.LOAD, rd=0, rs=2, imm=0, is_imm=True),
        # Check if loaded byte is ASCII 'A' (65)
        Instruction(Opcode.LOAD_IMM, rd=6, imm=65),
        Instruction(Opcode.JEQ, rs=0, rt=6, imm=14),
        # Exit with status 100 on failure
        Instruction(Opcode.LOAD_IMM, rd=1, imm=100),
        Instruction(Opcode.SYSCALL, imm=5),
        # Exit success (0)
        Instruction(Opcode.LOAD_IMM, rd=1, imm=0),
        Instruction(Opcode.SYSCALL, imm=5),
    ]

    compiler = AOTCompiler(instructions)
    machine_code = compiler.compile()
    elf_data = build_elf_binary(machine_code)

    with tempfile.NamedTemporaryFile(delete=False) as temp_elf:
        temp_elf.write(elf_data)
        temp_file_name = temp_elf.name

    try:
        os.chmod(temp_file_name, 0o700)
        result = subprocess.run(
            [temp_file_name],
            input="A",
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert result.returncode == 0
    finally:
        if os.path.exists(temp_file_name):
            os.remove(temp_file_name)

