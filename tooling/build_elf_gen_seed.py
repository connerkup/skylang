#!/usr/bin/env python3
"""Mouth A-seed — named native image of y0_elf_gen.ly (host AOT oracle once).

  python tooling/build_elf_gen_seed.py

Honesty: host parse_clay + compile_to_bytecode + aot_compiler.py still build
this seed. The seed compiles the A-n1d subject at elf_gen_subject_slot() and
streams the eval-42 ELF to stdout. Not A5 / not S1==S0 / not TCB MVP.
"""

from __future__ import annotations

import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
ART = ROOT / "bootstrap" / "y0" / "artifacts"
ELF_GEN = ROOT / "bootstrap" / "y0" / "y0_elf_gen.ly"
SEED_ELF = ART / "elf_gen_seed.elf"
SEED_META = ART / "elf_gen_seed_meta.json"

# Matches elf_gen_subject_slot() in y0_elf_gen.ly (8 * 25000).
ELF_GEN_SUBJECT_SLOT = 200_000
N1D_SUBJECT_COUNT = 4


def _is_arm_host() -> bool:
    arch = platform.machine().lower()
    return "arm64" in arch or "aarch64" in arch


def _n1d_subject_blob() -> bytes:
    from skylang.clay.vm.isa import Instruction, Opcode, R0, R1, R5, encode_instruction

    insts = [
        Instruction(Opcode.LOAD_IMM, rd=R0, imm=20, is_imm=True),
        Instruction(Opcode.LOAD_IMM, rd=R5, imm=22, is_imm=True),
        Instruction(Opcode.ADD, rd=R1, rs=R0, rt=R5),
        Instruction(Opcode.SYSCALL, imm=5, is_imm=True),
    ]
    words = [int.from_bytes(encode_instruction(i), "big") for i in insts]
    return b"".join(int(w).to_bytes(8, "little", signed=True) for w in words)


def _driver_src() -> str:
    is_arm = 1 if _is_arm_host() else 0
    return (
        ELF_GEN.read_text(encoding="utf-8")
        + f"""

fn main() {{
  let out_ptr = elf_gen_native_out_slot()
  let slot = elf_gen_subject_slot()
  let size = compile_bytecode_to_elf(slot, {N1D_SUBJECT_COUNT}, out_ptr, {is_arm})
  let out_emit = elf_gen_native_out_slot()
  let _out = emit_stdout_bytes(out_emit, size)
  return 0
}}
"""
    )


def build_elf_gen_seed() -> bytes:
    from skylang.clay.bootstrap.ir_builder import compile_to_bytecode, parse_clay
    from skylang.clay.vm.aot_compiler import aot_elf_from_instructions

    clay = parse_clay(_driver_src())
    bc = compile_to_bytecode(clay)
    return aot_elf_from_instructions(
        bc.instructions,
        static_data=bc.static_data,
        vm_plants={ELF_GEN_SUBJECT_SLOT: _n1d_subject_blob()},
    )


def main() -> None:
    ART.mkdir(parents=True, exist_ok=True)
    elf = build_elf_gen_seed()
    SEED_ELF.write_bytes(elf)
    SEED_ELF.chmod(0o755)
    meta = {
        "kind": "mouth-a-seed-elf-gen",
        "source": "bootstrap/y0/y0_elf_gen.ly",
        "host_arch": platform.machine(),
        "bytes": len(elf),
        "subject_slot": ELF_GEN_SUBJECT_SLOT,
        "subject_insn_count": N1D_SUBJECT_COUNT,
        "s1_eq_s0": False,
        "compiles_lxb_without_host": False,
        "honesty": (
            "Host parse_clay + compile_to_bytecode + aot_compiler.py built this "
            "ELF. Native main runs compile_bytecode_to_elf on the A-n1d subject "
            "planted at elf_gen_subject_slot() and streams the eval-42 ELF to "
            "stdout. Not H-ret3 true / not AOT-image fixed point / not TCB MVP."
        ),
    }
    SEED_META.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {SEED_ELF} ({len(elf)} bytes)")


if __name__ == "__main__":
    main()
