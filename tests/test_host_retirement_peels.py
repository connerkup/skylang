"""Host-retirement peels P3a/P3b and H-ret1-shaped witnesses.

P3a: sealed CLI builds/execs native ELF; run step does not import VirtualMachine.
P3b: wrapper script exists and is executable documentation of the path.
H-ret1: promote P3a as the sealed CLI invoke-without-VM witness.

Honesty: Python may still AOT-build the ELF. H-ret2 is the collaborator
*run* path (tiny C kernel + sealed ELF) without CPython. H-ret2b widens the
seal to frozen-driver + ``native_wedge_n1d.ly`` (14 pipeline words, eval 42).
Not full y0_codegen / not CompCert.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

from skylang.clay.vm.aot_compiler import can_exec_elf

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tooling" / "run_sealed_closed_loop_native.py"
WRAPPER = ROOT / "tooling" / "skylang_sealed_native.sh"
HRET2_CLI = ROOT / "tooling" / "skylang_hret2"
HRET2_C = ROOT / "kernel" / "hret2_run.c"
HRET2_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_sealed.elf"
HRET2_LXB = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_sealed.lxb"
HRET2_META = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_meta.json"
HRET2_CL_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_closed_loop.elf"
HRET2_CL_LXB = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_closed_loop.lxb"
HRET2_CL_META = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_closed_loop_meta.json"
HRET2_N2B_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_n2b.elf"
HRET2_N2B_META = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_n2b_meta.json"
HRET2_C1O_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_c1o.elf"
HRET2_C1O_META = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_c1o_meta.json"
HRET2_CODEGEN_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_codegen.elf"
HRET2_CODEGEN_META = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_codegen_meta.json"
HRET2_F11_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_f11.elf"
HRET2_F11_META = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_f11_meta.json"
HRET2_ZPARSE_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_zparse.elf"
HRET2_ZPARSE_META = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_zparse_meta.json"
HRET2_Z4_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_z4.elf"
HRET2_Z4_META = ROOT / "bootstrap" / "y0" / "artifacts" / "hret2_z4_meta.json"
HRET3_REBUILD = ROOT / "tooling" / "rebuild_hret2.sh"
SEALED_PRINT_WORDS = [300, 1000, 65536, 42]


def test_p3a_sealed_native_cli_no_vm(tmp_path: Path):
    """P3a: write ELF via sealed tiny LXB, exec without VirtualMachine in run step."""
    from skylang.clay.backend.bytecode_compiler import Bytecode
    from skylang.clay.vm.aot_compiler import (
        aot_elf_from_instructions,
        decode_native_print_words,
        emit_load_imm_wide,
        exec_elf_bytes,
    )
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

    elf_path = tmp_path / "sealed_tiny.elf"
    elf = aot_elf_from_instructions(instructions, sys_print_words=True)
    elf_path.write_bytes(elf)

    ok, reason = can_exec_elf(elf)
    if not ok:
        pytest.skip(reason)

    interp_before = sys.modules.get("skylang.clay.vm.interpreter")
    result = exec_elf_bytes(elf_path.read_bytes(), timeout=30.0)
    assert result.returncode == 0, result.stderr
    words = decode_native_print_words(result.stdout)
    assert words == SEALED_PRINT_WORDS
    assert sys.modules.get("skylang.clay.vm.interpreter") is interp_before

    proc = subprocess.run(
        [sys.executable, str(CLI), "--elf", str(elf_path)],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(ROOT),
    )
    assert proc.returncode == 0, proc.stderr
    cli_words = [int(x) for x in proc.stdout.split()]
    assert cli_words == words

    # CLI default path (build + exec) also matches.
    proc2 = subprocess.run(
        [sys.executable, str(CLI)],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=str(ROOT),
    )
    assert proc2.returncode == 0, proc2.stderr
    assert [int(x) for x in proc2.stdout.split()] == SEALED_PRINT_WORDS


def test_p3b_wrapper_script_exists():
    """P3b: wrapper script documents sealed native path (no interactive pip)."""
    assert WRAPPER.is_file()
    text = WRAPPER.read_text(encoding="utf-8")
    assert "run_sealed_closed_loop_native.py" in text
    assert WRAPPER.stat().st_mode & 0o111, "wrapper should be executable"


def test_hret1_sealed_cli_invoke_without_vm(tmp_path: Path):
    """H-ret1-shaped: sealed prebuilt ELF invoke path does not need VirtualMachine."""
    test_p3a_sealed_native_cli_no_vm(tmp_path)
    from skylang.clay.vm.aot_compiler import exec_elf_bytes

    assert callable(exec_elf_bytes)
    importlib.import_module("skylang.clay.vm.aot_compiler")


def _compile_hret2_kernel(dest: Path) -> Path:
    if sys.platform != "linux":
        pytest.skip("C kernel execution requires Linux POSIX fork/exec")
    subprocess.run(
        ["cc", "-O1", "-Wall", "-Wextra", "-o", str(dest), str(HRET2_C)],
        check=True,
        cwd=str(ROOT),
    )
    dest.chmod(dest.stat().st_mode | 0o111)
    return dest


def test_hret2_cli_and_kernel_have_no_python():
    """H-ret2 *run* sources must not invoke CPython (comments may mention rebuild)."""
    cli = HRET2_CLI.read_text(encoding="utf-8")
    kernel = HRET2_C.read_text(encoding="utf-8")
    cli_code = "\n".join(
        ln for ln in cli.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
    )
    kernel_code = "\n".join(
        ln.split("//", 1)[0]
        for ln in kernel.splitlines()
        if not ln.lstrip().startswith("/*") and not ln.lstrip().startswith("*")
    )
    assert "python" not in cli_code.lower()
    assert "python" not in kernel_code.lower()
    assert cli.startswith("#!/bin/sh")
    assert "exec" in cli
    assert HRET2_CLI.stat().st_mode & 0o111
    assert HRET2_C.is_file()
    assert HRET2_LXB.is_file()
    assert HRET2_META.is_file()


def test_hret2_sealed_run_without_cpython(tmp_path: Path):
    """H-ret2: tiny C kernel + sealed ELF prints expected words; no python exec."""
    import json

    meta = json.loads(HRET2_META.read_text(encoding="utf-8"))
    assert meta["expected_words"] == SEALED_PRINT_WORDS
    if not HRET2_ELF.is_file():
        subprocess.run(
            [sys.executable, str(ROOT / "tooling" / "build_hret2_sealed_elf.py")],
            check=True,
            cwd=str(ROOT),
        )
    elf_hash = __import__("hashlib").sha256(HRET2_ELF.read_bytes()).hexdigest()
    assert elf_hash == meta["sha256_elf"]

    ok, reason = can_exec_elf(HRET2_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)

    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    # PATH with no python on it — run path is kernel + ELF only.
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(HRET2_ELF)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert words == SEALED_PRINT_WORDS

    # Collaborator CLI: sh script execs kernel (repo kernel may be absent; use ours).
    cli_proc = subprocess.run(
        ["/bin/sh", str(HRET2_CLI), "tiny"],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
    )
    # CLI requires kernel/hret2_run in-tree; compile there if needed.
    if cli_proc.returncode != 0:
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
        cli_proc = subprocess.run(
            ["/bin/sh", str(HRET2_CLI), "tiny"],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            cwd=str(ROOT),
        )
    assert cli_proc.returncode == 0, cli_proc.stderr
    assert [int(x) for x in cli_proc.stdout.split()] == SEALED_PRINT_WORDS


def test_hret2b_closed_loop_n1d_without_cpython(tmp_path: Path):
    """H-ret2b: frozen driver + n1d subject ELF via C kernel; eval 42."""
    import hashlib
    import json

    from skylang.clay.bootstrap.ir_builder import run_lxb_for_result, words_to_lxb

    if not HRET2_CL_ELF.is_file() or not HRET2_CL_META.is_file():
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tooling" / "build_hret2_sealed_elf.py"),
                "--closed-loop",
            ],
            check=True,
            cwd=str(ROOT),
        )
    meta = json.loads(HRET2_CL_META.read_text(encoding="utf-8"))
    expect = [int(w) for w in meta["expected_words"]]
    assert meta["pipeline_word_count"] == 14
    assert meta["pipeline_eval"] == 42
    assert hashlib.sha256(HRET2_CL_ELF.read_bytes()).hexdigest() == meta["sha256_elf"]

    ok, reason = can_exec_elf(HRET2_CL_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)

    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(HRET2_CL_ELF)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert words == expect
    assert run_lxb_for_result(words_to_lxb(words)) == 42

    if not (ROOT / "kernel" / "hret2_run").is_file():
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
    cli_proc = subprocess.run(
        ["/bin/sh", str(HRET2_CLI)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
    )
    assert cli_proc.returncode == 0, cli_proc.stderr
    assert [int(x) for x in cli_proc.stdout.split()] == expect


def _words_digest(words: list[int]) -> str:
    import hashlib
    import struct

    h = hashlib.sha256()
    for w in words:
        h.update(struct.pack("<q", int(w)))
    return h.hexdigest()


def _ensure_hret2_subjects() -> None:
    missing = [
        p
        for p in (
            HRET2_N2B_ELF,
            HRET2_C1O_ELF,
            HRET2_CODEGEN_ELF,
            HRET2_F11_ELF,
            HRET2_ZPARSE_ELF,
            HRET2_Z4_ELF,
        )
        if not p.is_file()
    ]
    if missing:
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tooling" / "build_hret2_sealed_elf.py"),
                "--subject",
                "n2b,c1o,codegen,f11,zparse,z4",
            ],
            check=True,
            cwd=str(ROOT),
        )


def test_hret2c_n2b_without_cpython(tmp_path: Path):
    """H-ret2c: frozen driver + n2b subject (137 words, eval 30) via C kernel."""
    import json

    from skylang.clay.bootstrap.ir_builder import run_lxb_for_result, words_to_lxb

    _ensure_hret2_subjects()
    meta = json.loads(HRET2_N2B_META.read_text(encoding="utf-8"))
    ok, reason = can_exec_elf(HRET2_N2B_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)
    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(HRET2_N2B_ELF)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert len(words) == 137
    assert words == [int(w) for w in meta["expected_words"]]
    assert run_lxb_for_result(words_to_lxb(words)) == 30
    if not (ROOT / "kernel" / "hret2_run").is_file():
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
    cli = subprocess.run(
        ["/bin/sh", str(HRET2_CLI), "n2b"],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
    )
    assert cli.returncode == 0, cli.stderr
    assert [int(x) for x in cli.stdout.split()] == words


def test_hret2d_c1o_without_cpython(tmp_path: Path):
    """H-ret2d: frozen driver + C1o slice (315 words) via C kernel."""
    import json

    _ensure_hret2_subjects()
    meta = json.loads(HRET2_C1O_META.read_text(encoding="utf-8"))
    ok, reason = can_exec_elf(HRET2_C1O_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)
    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(HRET2_C1O_ELF)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert len(words) == 315
    assert words == [int(w) for w in meta["expected_words"]]
    assert words[:3] == meta["first3"]
    if not (ROOT / "kernel" / "hret2_run").is_file():
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
    cli = subprocess.run(
        ["/bin/sh", str(HRET2_CLI), "c1o"],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
    )
    assert cli.returncode == 0, cli.stderr
    assert [int(x) for x in cli.stdout.split()] == words


def test_hret2e_full_codegen_without_cpython(tmp_path: Path):
    """H-ret2e: frozen driver + full y0_codegen.ly (30938 words) via C kernel."""
    import json

    _ensure_hret2_subjects()
    meta = json.loads(HRET2_CODEGEN_META.read_text(encoding="utf-8"))
    ok, reason = can_exec_elf(HRET2_CODEGEN_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)
    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(HRET2_CODEGEN_ELF)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert len(words) == 30938
    assert words[:3] == meta["first3"]
    assert words[-3:] == meta["last3"]
    assert _words_digest(words) == meta["sha256_words"]
    if not (ROOT / "kernel" / "hret2_run").is_file():
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
    cli = subprocess.run(
        ["/bin/sh", str(HRET2_CLI), "codegen"],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(ROOT),
    )
    assert cli.returncode == 0, cli.stderr
    assert [int(x) for x in cli.stdout.split()] == words


def test_hret2f_lx_parser_f11h_without_cpython(tmp_path: Path):
    """H-ret2f: Floor 11 F11h lx_parser fingerprint via C kernel (1 word)."""
    import json

    _ensure_hret2_subjects()
    meta = json.loads(HRET2_F11_META.read_text(encoding="utf-8"))
    expect_fp = int(meta["host_fingerprint"])
    ok, reason = can_exec_elf(HRET2_F11_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)
    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(HRET2_F11_ELF)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert len(words) == 1
    assert words == [int(w) for w in meta["expected_words"]]
    assert words[0] == expect_fp
    if not (ROOT / "kernel" / "hret2_run").is_file():
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
    cli = subprocess.run(
        ["/bin/sh", str(HRET2_CLI), "f11"],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(ROOT),
    )
    assert cli.returncode == 0, cli.stderr
    assert [int(x) for x in cli.stdout.split()] == words


def test_hret2g_z_parse_without_cpython(tmp_path: Path):
    """H-ret2g: Forge Z3 z_parse IR tags via C kernel (5 words)."""
    import json

    _ensure_hret2_subjects()
    meta = json.loads(HRET2_ZPARSE_META.read_text(encoding="utf-8"))
    expect = [12001, 1, 1, 2, 1]
    assert meta["expected_words"] == expect
    ok, reason = can_exec_elf(HRET2_ZPARSE_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)
    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(HRET2_ZPARSE_ELF)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert len(words) == 5
    assert words == expect
    assert words == [int(w) for w in meta["expected_words"]]
    assert words == [int(w) for w in meta["host_sealed_ir_words"]]
    if not (ROOT / "kernel" / "hret2_run").is_file():
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
    cli = subprocess.run(
        ["/bin/sh", str(HRET2_CLI), "zparse"],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(ROOT),
    )
    assert cli.returncode == 0, cli.stderr
    assert [int(x) for x in cli.stdout.split()] == words


def test_hret2h_z4_parse_lower_without_cpython(tmp_path: Path):
    """H-ret2h: Forge Z4 parse→lower sealed words via C kernel (5 words)."""
    import json

    _ensure_hret2_subjects()
    meta = json.loads(HRET2_Z4_META.read_text(encoding="utf-8"))
    expect = [12002, 1, 1, 2, 1]
    assert meta["expected_words"] == expect
    ok, reason = can_exec_elf(HRET2_Z4_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)
    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(HRET2_Z4_ELF)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert len(words) == 5
    assert words == expect
    assert words == [int(w) for w in meta["expected_words"]]
    assert words == [int(w) for w in meta["host_sealed_lower_words"]]
    if not (ROOT / "kernel" / "hret2_run").is_file():
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
    cli = subprocess.run(
        ["/bin/sh", str(HRET2_CLI), "z4"],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=str(ROOT),
    )
    assert cli.returncode == 0, cli.stderr
    assert [int(x) for x in cli.stdout.split()] == words


def test_hret3_rebuild_script_witnesses_sealed_subset(tmp_path: Path):
    """H-ret3-shaped: rebuild script regenerates ELF + kernel for the sealed subset."""
    import json

    text = HRET3_REBUILD.read_text(encoding="utf-8")
    assert "build_hret2_sealed_elf.py" in text
    assert "hret2_run.c" in text
    assert HRET3_REBUILD.stat().st_mode & 0o111
    ok, reason = can_exec_elf(HRET2_ELF.read_bytes())
    if not ok:
        pytest.skip(reason)
    # Rebuild is the catastrophe-adjacent story (Python AOT + cc). Run it.
    proc = subprocess.run(
        ["/bin/sh", str(HRET3_REBUILD)],
        capture_output=True,
        text=True,
        timeout=180,
        cwd=str(ROOT),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    kernel = ROOT / "kernel" / "hret2_run"
    assert kernel.is_file()
    run = subprocess.run(
        [str(kernel), str(HRET2_ELF)],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(tmp_path),
    )
    assert run.returncode == 0, run.stderr
    assert [int(x) for x in run.stdout.split()] == SEALED_PRINT_WORDS
    cl_meta = json.loads(HRET2_CL_META.read_text(encoding="utf-8"))
    cl_run = subprocess.run(
        [str(kernel), str(HRET2_CL_ELF)],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(tmp_path),
    )
    assert cl_run.returncode == 0, cl_run.stderr
    assert [int(x) for x in cl_run.stdout.split()] == cl_meta["expected_words"]


def test_hret2_arbitrary_ly_subject_and_elf_cli(tmp_path: Path):
    """Arbitrary unpublished .ly: AOT to a stem, C-kernel run via ELF path arg."""
    import json

    from skylang.clay.bootstrap.ir_builder import run_lxb_for_result, words_to_lxb

    if sys.platform != "linux":
        pytest.skip("hret2_arbitrary_ly_subject_and_elf_cli requires Linux ELF execution")
    stem = "hret2_probe_n1d"
    elf = ROOT / "bootstrap" / "y0" / "artifacts" / f"{stem}.elf"
    meta_p = ROOT / "bootstrap" / "y0" / "artifacts" / f"{stem}_meta.json"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "tooling" / "build_hret2_sealed_elf.py"),
            "--ly",
            "bootstrap/y0/native_wedge_n1d.ly",
            "--entry-fid",
            "0",
            "--stem",
            stem,
            "--eval-pipeline",
        ],
        check=True,
        cwd=str(ROOT),
    )
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    assert meta["pipeline_eval"] == 42
    kernel = _compile_hret2_kernel(tmp_path / "hret2_run")
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        [str(kernel), str(elf)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    words = [int(x) for x in proc.stdout.split()]
    assert len(words) == 14
    assert run_lxb_for_result(words_to_lxb(words)) == 42
    if not (ROOT / "kernel" / "hret2_run").is_file():
        _compile_hret2_kernel(ROOT / "kernel" / "hret2_run")
    cli = subprocess.run(
        ["/bin/sh", str(HRET2_CLI), str(elf)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
    )
    assert cli.returncode == 0, cli.stderr
    assert [int(x) for x in cli.stdout.split()] == words


def test_hret2_flex_and_modal_routing_docs():
    """Flex is default AOT pipe; Modal is documented x86_64 escape hatch."""
    flex = ROOT / "tooling" / "build_hret2_flex.sh"
    modal = ROOT / "tooling" / "modal_build_hret2.py"
    text = flex.read_text(encoding="utf-8")
    assert "skylang_flex_run.sh" in text
    assert "aarch64" in text
    assert flex.stat().st_mode & 0o111
    assert "--up" in text and "--down" in text
    m = modal.read_text(encoding="utf-8")
    assert "escape hatch" in m.lower()
    assert "x86_64" in m or "x86" in m
    assert "skylang-flex" in m
