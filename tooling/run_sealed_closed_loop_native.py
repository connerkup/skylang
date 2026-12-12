#!/usr/bin/env python3
"""P3a: sealed native path — AOT once, OS-exec ELF (no VirtualMachine at run).

Usage:
  python tooling/run_sealed_closed_loop_native.py [--elf PATH]
  python tooling/run_sealed_closed_loop_native.py --write-elf PATH

Default sealed subject is a tiny word-print LXB (N1c-class), so this path works
without ``y0c_module_closed_loop.lxb``. Optional ``--frozen-driver`` attaches a
subject to the frozen module driver when that seed exists.

Honesty: Python may still *build* the ELF; run step uses OS exec only.
Not H-ret2 non-Python install.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Sealed tiny print words (N1c-class) — H-ret1 / P3a default.
SEALED_PRINT_WORDS = [300, 1000, 65536, 42]


def build_sealed_tiny_lxb() -> bytes:
    from skylang.clay.backend.bytecode_compiler import Bytecode
    from skylang.clay.vm.aot_compiler import emit_load_imm_wide
    from skylang.clay.vm.interpreter import Instruction, Opcode
    from skylang.clay.vm.isa import SyscallCode

    instructions: list = []
    for word in SEALED_PRINT_WORDS:
        instructions.extend(emit_load_imm_wide(1, word))
        instructions.append(
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT, is_imm=True)
        )
    instructions.append(Instruction(Opcode.LOAD_IMM, rd=1, imm=0, is_imm=True))
    instructions.append(
        Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True)
    )
    return Bytecode(instructions=instructions).to_bytes()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--elf", type=Path, help="Prebuilt ELF to exec (skip AOT)")
    parser.add_argument(
        "--frozen-driver",
        action="store_true",
        help="Use frozen module driver + --subject (requires seed LXB)",
    )
    parser.add_argument(
        "--subject",
        type=Path,
        default=ROOT / "bootstrap" / "y0" / "native_wedge_n1d.ly",
        help="Subject .ly for frozen-driver attach when --frozen-driver",
    )
    parser.add_argument("--entry-fid", type=int, default=0)
    parser.add_argument("--write-elf", type=Path, help="Write built ELF here")
    args = parser.parse_args(argv)

    from skylang.clay.vm.aot_compiler import (
        aot_elf_from_lxb,
        decode_native_print_words,
        exec_elf_bytes,
    )

    if args.elf is not None:
        elf = args.elf.read_bytes()
        result = exec_elf_bytes(elf, timeout=600.0)
        if result.returncode != 0:
            print(f"elf exit {result.returncode}", file=sys.stderr)
            return result.returncode or 1
        # Tiny seal uses 1-byte SYS_PRINT by default unless AOT used sys_print_words.
        # Prefer word decode when length divisible by 8; else byte list.
        if len(result.stdout) % 8 == 0 and result.stdout:
            words = decode_native_print_words(result.stdout)
            print(" ".join(str(w) for w in words))
        else:
            print(" ".join(str(b) for b in result.stdout))
        return 0

    if args.frozen_driver:
        from skylang.clay.bootstrap.ir_builder import build_n2c_frozen_driver_lxb
        from skylang.clay.vm.aot_compiler import run_frozen_driver_native_print_words

        subject = args.subject.read_text(encoding="utf-8")
        lxb = build_n2c_frozen_driver_lxb(subject, args.entry_fid)
        if args.write_elf is not None:
            elf = aot_elf_from_lxb(lxb)
            args.write_elf.write_bytes(elf)
            result = exec_elf_bytes(elf, timeout=600.0)
            if result.returncode != 0:
                print(f"elf exit {result.returncode}", file=sys.stderr)
                return result.returncode or 1
            words = decode_native_print_words(result.stdout)
        else:
            words = run_frozen_driver_native_print_words(lxb, timeout=600.0)
        print(" ".join(str(w) for w in words))
        return 0

    # Default: tiny sealed LXB → AOT → OS exec (sys_print_words for stable word capture).
    from skylang.clay.vm.aot_compiler import aot_elf_from_instructions, instructions_from_lxb
    from skylang.clay.backend.bytecode_compiler import Bytecode

    lxb = build_sealed_tiny_lxb()
    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(
        bc.instructions, static_data=bc.static_data, sys_print_words=True
    )
    if args.write_elf is not None:
        args.write_elf.write_bytes(elf)
    result = exec_elf_bytes(elf, timeout=30.0)
    if result.returncode != 0:
        print(f"elf exit {result.returncode}", file=sys.stderr)
        return result.returncode or 1
    words = decode_native_print_words(result.stdout)
    print(" ".join(str(w) for w in words))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
