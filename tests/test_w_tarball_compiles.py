"""W — tarball compiles sealed mvp.lx+mvp.z (no CPython / VM / parse_clay).

See docs/TCB_MVP.md.
"""

from __future__ import annotations

import subprocess
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest

from skylang.clay.bootstrap.ir_builder import (
    build_f1_mvp_install_tarball,
    run_h2_mvp_to_elf_via_native_seed,
    run_w_compile_mvp_via_native,
)
from skylang.clay.vm.aot_compiler import can_exec_elf
from skylang.clay.vm.interpreter import VirtualMachine

ROOT = Path(__file__).resolve().parents[1]


def test_w_compile_mvp_native_eval42_no_vm():
    with patch.object(VirtualMachine, "run", side_effect=AssertionError("W: no LXBVM")):
        elf = run_w_compile_mvp_via_native()
    assert elf[:4] == b"\x7fELF"


def test_w_tarball_skylang_compile_writes_eval42(tmp_path: Path):
    """W: bin/skylang compile OS-execs mvp_compile.elf → product ELF exit 42."""
    out = tmp_path / "skylang-mvp-install.tar.gz"
    tarball = build_f1_mvp_install_tarball(out)
    extract = tmp_path / "extract"
    extract.mkdir()
    with tarfile.open(tarball, "r:gz") as tar:
        tar.extractall(extract)
    install = next(p for p in extract.iterdir() if p.is_dir())
    cli = install / "bin" / "skylang"
    compile_bin = install / "bin" / "mvp_compile.elf"
    assert compile_bin.is_file() and compile_bin.stat().st_mode & 0o111

    cli_code = "\n".join(
        ln
        for ln in cli.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    )
    assert "python" not in cli_code.lower()

    ok, reason = can_exec_elf(compile_bin.read_bytes())
    if not ok:
        pytest.skip(reason)

    dest = install / "fixtures" / "compiled_mvp.elf"
    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        ["/bin/sh", str(cli), "compile", str(dest)],
        capture_output=True,
        timeout=120,
        env=env,
        cwd=str(install),
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    assert dest.is_file()
    run = subprocess.run([str(dest)], capture_output=True, timeout=5, env=env)
    assert run.returncode == 42
    assert run.stdout == b"*"
