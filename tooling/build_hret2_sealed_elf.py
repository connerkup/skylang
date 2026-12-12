#!/usr/bin/env python3
"""Build H-ret2 sealed ELF artifacts (Python AOT staging).

  python tooling/build_hret2_sealed_elf.py
  python tooling/build_hret2_sealed_elf.py --tiny
  python tooling/build_hret2_sealed_elf.py --subject n1d,n2b,c1o,codegen,f11,zparse,z4

Run path is non-Python (kernel/hret2_run + tooling/skylang_hret2).
Python still AOT-rebuilds. Not CompCert.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import stat
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "bootstrap" / "y0" / "artifacts"

TINY_ELF = ART / "hret2_sealed.elf"
TINY_LXB = ART / "hret2_sealed.lxb"
TINY_META = ART / "hret2_meta.json"

SEALED_PRINT_WORDS = [300, 1000, 65536, 42]

# name -> (artifact stem, subject path, entry_fid, rung, eval_pipeline)
SUBJECTS = {
    "n1d": (
        "hret2_closed_loop",
        ROOT / "bootstrap" / "y0" / "native_wedge_n1d.ly",
        0,
        "H-ret2b",
        True,
    ),
    "n2b": (
        "hret2_n2b",
        ROOT / "bootstrap" / "y0" / "native_wedge_n2b.ly",
        2,
        "H-ret2c",
        True,
    ),
    "c1o": (
        "hret2_c1o",
        ROOT / "bootstrap" / "y0" / "closed_loop_wedge_c1o_slice.ly",
        3,
        "H-ret2d",
        False,
    ),
    "codegen": (
        "hret2_codegen",
        ROOT / "bootstrap" / "y0" / "y0_codegen.ly",
        235,
        "H-ret2e",
        False,
    ),
    "f11": (
        "hret2_f11",
        ROOT / "bootstrap" / "y0" / "closed_loop_wedge_f11h.ly",
        0,
        "H-ret2f",
        False,
    ),
    "zparse": (
        "hret2_zparse",
        ROOT / "bootstrap" / "y0" / "z_subset_add.z",
        0,
        "H-ret2g",
        False,
    ),
    "z4": (
        "hret2_z4",
        ROOT / "bootstrap" / "y0" / "z_subset_add.z",
        0,
        "H-ret2h",
        False,
    ),
}


def _chmod_exec(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def words_digest(words: list[int]) -> str:
    h = hashlib.sha256()
    for w in words:
        h.update(struct.pack("<q", int(w)))
    return h.hexdigest()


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


def _aot_sys_print_words(lxb: bytes) -> bytes:
    from skylang.clay.backend.bytecode_compiler import Bytecode
    from skylang.clay.vm.aot_compiler import aot_elf_from_instructions

    bc = Bytecode.from_bytes(lxb)
    return aot_elf_from_instructions(
        bc.instructions, static_data=bc.static_data, sys_print_words=True
    )


def write_tiny() -> None:
    ART.mkdir(parents=True, exist_ok=True)
    lxb = build_sealed_tiny_lxb()
    TINY_LXB.write_bytes(lxb)
    elf = _aot_sys_print_words(lxb)
    TINY_ELF.write_bytes(elf)
    _chmod_exec(TINY_ELF)
    meta = {
        "rung": "H-ret2",
        "kind": "tiny-word-print",
        "honesty": (
            "Python AOT-builds this ELF; collaborator run path is "
            "kernel/hret2_run + tooling/skylang_hret2 tiny (no CPython)."
        ),
        "arch": platform.machine(),
        "expected_words": SEALED_PRINT_WORDS,
        "sha256_elf": _sha256(elf),
        "sha256_lxb": _sha256(lxb),
        "elf_bytes": len(elf),
        "lxb_bytes": len(lxb),
    }
    TINY_META.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {TINY_ELF} ({len(elf)} bytes)")


def write_attached(
    *,
    name: str,
    path: Path,
    fid: int,
    stem: str,
    rung: str,
    do_eval: bool,
    timeout: float,
) -> None:
    from skylang.clay.bootstrap.ir_builder import (
        build_n2c_frozen_driver_lxb,
        run_lxb_for_result,
        words_to_lxb,
    )
    from skylang.clay.vm.aot_compiler import decode_native_print_words, exec_elf_bytes

    ART.mkdir(parents=True, exist_ok=True)
    wedge = path.read_text(encoding="utf-8")
    lxb = build_n2c_frozen_driver_lxb(wedge, fid)
    elf_path = ART / f"{stem}.elf"
    lxb_path = ART / f"{stem}.lxb"
    meta_path = ART / f"{stem}_meta.json"
    lxb_path.write_bytes(lxb)
    elf = _aot_sys_print_words(lxb)
    elf_path.write_bytes(elf)
    _chmod_exec(elf_path)
    proc = exec_elf_bytes(elf, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"{name} native ELF exit {proc.returncode}; stderr={proc.stderr!r}"
        )
    pipeline = decode_native_print_words(proc.stdout)
    eval_result = None
    if do_eval:
        eval_result = run_lxb_for_result(words_to_lxb(pipeline))
    try:
        subject = str(path.resolve().relative_to(ROOT))
    except ValueError:
        subject = str(path)
    meta = {
        "rung": rung,
        "kind": f"closed-loop-{name}",
        "honesty": (
            f"Frozen y0c_module_closed_loop.lxb + {path.name} AOT ELF. "
            "Run: tooling/skylang_hret2 <elf> (no CPython). "
            "Python still AOT-rebuilds (prefer skylang-flex; Modal is x86_64 escape hatch). "
            "Not CompCert."
        ),
        "subject": subject,
        "entry_fid": fid,
        "arch": platform.machine(),
        "pipeline_word_count": len(pipeline),
        "pipeline_eval": eval_result,
        "sha256_words": words_digest(pipeline),
        "first3": pipeline[:3],
        "last3": pipeline[-3:],
        "sha256_elf": _sha256(elf),
        "sha256_lxb": _sha256(lxb),
        "elf_bytes": len(elf),
        "lxb_bytes": len(lxb),
    }
    if len(pipeline) <= 400:
        meta["expected_words"] = pipeline
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {elf_path} ({len(elf)} bytes) "
        f"words={len(pipeline)} eval={eval_result}"
    )


def write_f11_lx_parser(
    *,
    name: str,
    path: Path,
    stem: str,
    rung: str,
    timeout: float = 60.0,
) -> None:
    from skylang.clay.backend.bytecode_compiler import Bytecode
    from skylang.clay.bootstrap.ir_builder import (
        Y0_PARSE_SRC_BASE,
        build_lx_in_y_lxb,
        load_lx_in_y_words,
        run_lx_in_y_native_print_words,
    )
    from skylang.clay.vm.aot_compiler import aot_elf_from_instructions

    ART.mkdir(parents=True, exist_ok=True)
    lx_text = path.read_text(encoding="utf-8")
    entry_call = "parse_lx_fingerprint()"
    host_words = load_lx_in_y_words(lx_text, entry_call, print_return=True)
    host_fingerprint = host_words[0]
    lxb, plants = build_lx_in_y_lxb(lx_text, entry_call, print_return=True)
    elf_path = ART / f"{stem}.elf"
    lxb_path = ART / f"{stem}.lxb"
    meta_path = ART / f"{stem}_meta.json"
    lxb_path.write_bytes(lxb)
    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(
        bc.instructions,
        static_data=bc.static_data,
        vm_plants=plants,
        sys_print_words=True,
    )
    elf_path.write_bytes(elf)
    _chmod_exec(elf_path)
    pipeline = run_lx_in_y_native_print_words(
        lx_text, entry_call, print_return=True, timeout=timeout
    )
    try:
        subject = str(path.resolve().relative_to(ROOT))
    except ValueError:
        subject = str(path)
    meta = {
        "rung": rung,
        "kind": f"lx-parser-{name}",
        "honesty": (
            f"Floor 11 lx_parser.ly driver + {path.name} ASCII plants @ "
            f"{Y0_PARSE_SRC_BASE} AOT ELF. Run: tooling/skylang_hret2 f11 "
            "(no CPython). Python still AOT-rebuilds (prefer skylang-flex; "
            "Modal is x86_64 escape hatch). Not full language_x.lark / not CompCert."
        ),
        "subject": subject,
        "entry_call": entry_call,
        "ascii_plant_base": Y0_PARSE_SRC_BASE,
        "arch": platform.machine(),
        "pipeline_word_count": len(pipeline),
        "host_fingerprint": host_fingerprint,
        "sha256_words": words_digest(pipeline),
        "sha256_elf": _sha256(elf),
        "sha256_lxb": _sha256(lxb),
        "elf_bytes": len(elf),
        "lxb_bytes": len(lxb),
        "expected_words": pipeline,
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {elf_path} ({len(elf)} bytes) words={len(pipeline)} fp={pipeline[0]}")


def write_z_parse(
    *,
    name: str,
    path: Path,
    stem: str,
    rung: str,
    timeout: float = 60.0,
) -> None:
    from skylang.clay.backend.bytecode_compiler import Bytecode
    from skylang.clay.bootstrap.ir_builder import (
        Y0_PARSE_SRC_BASE,
        build_z_in_y_lxb,
        load_z_in_y_words,
        run_z_in_y_native_print_words,
    )
    from skylang.clay.vm.aot_compiler import aot_elf_from_instructions

    ART.mkdir(parents=True, exist_ok=True)
    z_text = path.read_text(encoding="utf-8")
    entry_call = "parse_z_ir()"
    host_words = load_z_in_y_words(z_text, entry_call)
    lxb, plants = build_z_in_y_lxb(z_text, entry_call)
    elf_path = ART / f"{stem}.elf"
    lxb_path = ART / f"{stem}.lxb"
    meta_path = ART / f"{stem}_meta.json"
    lxb_path.write_bytes(lxb)
    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(
        bc.instructions,
        static_data=bc.static_data,
        vm_plants=plants,
        sys_print_words=True,
    )
    elf_path.write_bytes(elf)
    _chmod_exec(elf_path)
    pipeline = run_z_in_y_native_print_words(z_text, entry_call, timeout=timeout)
    try:
        subject = str(path.resolve().relative_to(ROOT))
    except ValueError:
        subject = str(path)
    meta = {
        "rung": rung,
        "kind": f"z-parse-{name}",
        "honesty": (
            f"Forge Z3 z_parse.ly driver + {path.name} ASCII plants @ "
            f"{Y0_PARSE_SRC_BASE} AOT ELF. Run: tooling/skylang_hret2 zparse "
            "(no CPython). Python still AOT-rebuilds (prefer skylang-flex; "
            "Modal is x86_64 escape hatch). Not full language_z.lark / not CompCert."
        ),
        "subject": subject,
        "entry_call": entry_call,
        "ascii_plant_base": Y0_PARSE_SRC_BASE,
        "arch": platform.machine(),
        "pipeline_word_count": len(pipeline),
        "host_sealed_ir_words": host_words,
        "sha256_words": words_digest(pipeline),
        "sha256_elf": _sha256(elf),
        "sha256_lxb": _sha256(lxb),
        "elf_bytes": len(elf),
        "lxb_bytes": len(lxb),
        "expected_words": pipeline,
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {elf_path} ({len(elf)} bytes) words={len(pipeline)} "
        f"tags={pipeline!r}"
    )


def write_z4(
    *,
    name: str,
    path: Path,
    stem: str,
    rung: str,
    timeout: float = 60.0,
) -> None:
    from skylang.clay.backend.bytecode_compiler import Bytecode
    from skylang.clay.bootstrap.ir_builder import (
        Y0_PARSE_SRC_BASE,
        build_z4_in_y_lxb,
        load_z4_in_y_words,
        run_z4_in_y_native_print_words,
    )
    from skylang.clay.vm.aot_compiler import aot_elf_from_instructions

    ART.mkdir(parents=True, exist_ok=True)
    z_text = path.read_text(encoding="utf-8")
    entry_call = "parse_z_then_lower()"
    host_words = load_z4_in_y_words(z_text, entry_call)
    lxb, plants = build_z4_in_y_lxb(z_text, entry_call)
    elf_path = ART / f"{stem}.elf"
    lxb_path = ART / f"{stem}.lxb"
    meta_path = ART / f"{stem}_meta.json"
    lxb_path.write_bytes(lxb)
    bc = Bytecode.from_bytes(lxb)
    elf = aot_elf_from_instructions(
        bc.instructions,
        static_data=bc.static_data,
        vm_plants=plants,
        sys_print_words=True,
    )
    elf_path.write_bytes(elf)
    _chmod_exec(elf_path)
    pipeline = run_z4_in_y_native_print_words(z_text, entry_call, timeout=timeout)
    try:
        subject = str(path.resolve().relative_to(ROOT))
    except ValueError:
        subject = str(path)
    meta = {
        "rung": rung,
        "kind": f"z4-parse-lower-{name}",
        "honesty": (
            f"Forge Z4 z_parse.ly + z_lower.ly driver + {path.name} ASCII plants @ "
            f"{Y0_PARSE_SRC_BASE} AOT ELF. Run: tooling/skylang_hret2 z4 "
            "(no CPython). Python still AOT-rebuilds (prefer skylang-flex; "
            "Modal is x86_64 escape hatch). Not full language_z.lark / not CompCert."
        ),
        "subject": subject,
        "entry_call": entry_call,
        "ascii_plant_base": Y0_PARSE_SRC_BASE,
        "arch": platform.machine(),
        "pipeline_word_count": len(pipeline),
        "host_sealed_lower_words": host_words,
        "sha256_words": words_digest(pipeline),
        "sha256_elf": _sha256(elf),
        "sha256_lxb": _sha256(lxb),
        "elf_bytes": len(elf),
        "lxb_bytes": len(lxb),
        "expected_words": pipeline,
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {elf_path} ({len(elf)} bytes) words={len(pipeline)} "
        f"lower={pipeline!r}"
    )


def write_subject(name: str) -> None:
    stem, path, fid, rung, do_eval = SUBJECTS[name]
    if name == "f11":
        write_f11_lx_parser(name=name, path=path, stem=stem, rung=rung)
        return
    if name == "zparse":
        write_z_parse(name=name, path=path, stem=stem, rung=rung)
        return
    if name == "z4":
        write_z4(name=name, path=path, stem=stem, rung=rung)
        return
    timeout = 180.0 if name == "codegen" else 30.0
    write_attached(
        name=name,
        path=path,
        fid=fid,
        stem=stem,
        rung=rung,
        do_eval=do_eval,
        timeout=timeout,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tiny", action="store_true")
    parser.add_argument("--closed-loop", action="store_true", help="n1d alias")
    parser.add_argument(
        "--subject",
        default="",
        help="comma list: n1d,n2b,c1o,codegen,f11,zparse,z4",
    )
    parser.add_argument(
        "--ly",
        type=Path,
        help="arbitrary unpublished Clay subject (frozen-driver attach + AOT)",
    )
    parser.add_argument("--entry-fid", type=int, default=0)
    parser.add_argument("--stem", default="", help="artifact stem for --ly (default hret2_<name>)")
    parser.add_argument(
        "--eval-pipeline",
        action="store_true",
        help="with --ly, also eval pipeline words as LXB (n1d/n2b-style)",
    )
    args = parser.parse_args()
    names: list[str] = []
    if args.subject:
        names.extend(s.strip() for s in args.subject.split(",") if s.strip())
    if args.closed_loop:
        names.append("n1d")
    do_tiny = args.tiny
    if not do_tiny and not names and args.ly is None:
        do_tiny = True
        names = ["n1d", "n2b", "c1o", "codegen", "f11", "zparse", "z4"]
    for n in names:
        if n not in SUBJECTS:
            raise SystemExit(f"unknown subject {n!r}; choose {sorted(SUBJECTS)}")
    if do_tiny:
        write_tiny()
    for n in dict.fromkeys(names):
        write_subject(n)
    if args.ly is not None:
        ly = args.ly if args.ly.is_absolute() else ROOT / args.ly
        if not ly.is_file():
            raise SystemExit(f"missing --ly {ly}")
        stem = args.stem or f"hret2_{ly.stem}"
        write_attached(
            name=ly.stem,
            path=ly,
            fid=args.entry_fid,
            stem=stem,
            rung="H-ret2-custom",
            do_eval=args.eval_pipeline,
            timeout=180.0,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
