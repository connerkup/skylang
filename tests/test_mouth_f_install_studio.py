"""Mouth F — MVP install tarball; Studio is client, not TCB.

F1: tarball with kernel, seed, mvp sources, non-CPython CLI → sealed eval 42.
See docs/ZERO_PYTHON_INSTALL_V0.1.md and docs/TCB_MVP.md.
"""

from __future__ import annotations

import platform
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import pytest

from skylang.clay.bootstrap.ir_builder import (
    F1_INSTALL_MAGIC,
    build_f1_mvp_install_tarball,
    run_f1_install_manifest_words,
)
from skylang.clay.vm.aot_compiler import can_exec_elf

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "ZERO_PYTHON_INSTALL_V0.1.md"
HRET3 = ROOT / "tooling" / "rebuild_hret3.sh"
REBUILD = ROOT / "tooling" / "rebuild_hret2.sh"

_CACHED_F1_TARBALL: Path | None = None


def test_f_install_sketch_studio_is_client_not_tcb():
    text = DOC.read_text(encoding="utf-8")
    assert "Not witnessed" in text
    assert "client, not TCB" in text
    assert "pip install language-x" in text


def test_a5_hret3_rebuild_via_native_seed_no_aot():
    """Mouth A5 / H3: rebuild_hret3 uses elf_gen_seed, not Python aot_compiler."""
    hret3 = HRET3.read_text(encoding="utf-8")
    assert "elf_gen_seed" in hret3
    assert "aot_compiler" in hret3  # named as what we refuse
    assert "exit 0" in hret3
    shaped = REBUILD.read_text(encoding="utf-8")
    assert "build_hret2_sealed_elf.py" in shaped
    if sys.platform != "linux" or platform.machine().lower() not in {"aarch64", "arm64"}:
        pytest.skip("rebuild_hret3.sh executes AArch64 Linux elf_gen_seed.elf")
    result = subprocess.run(
        ["bash", str(HRET3)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    out = ROOT / "bootstrap" / "y0" / "artifacts" / "hret3_n1d_eval42.elf"
    assert out.is_file()
    run = subprocess.run([str(out)], capture_output=True, timeout=5)
    assert run.returncode == 42


def test_a6_elf_gen_aot_image_fixed_point_not_claimed():
    """Mouth A6: no S1==S0 meta for elf_gen."""
    meta = ROOT / "bootstrap" / "y0" / "artifacts" / "elf_gen_seed_meta.json"
    if meta.is_file():
        import json

        data = json.loads(meta.read_text(encoding="utf-8"))
        assert data.get("s1_eq_s0") is False
    else:
        assert not (ROOT / "bootstrap" / "y0" / "artifacts" / "elf_gen_fixed_point_meta.json").exists()


def _f1_tarball(tmp_path: Path) -> Path:
    global _CACHED_F1_TARBALL
    if _CACHED_F1_TARBALL is None:
        out = tmp_path / "skylang-mvp-install.tar.gz"
        _CACHED_F1_TARBALL = build_f1_mvp_install_tarball(out)
    return _CACHED_F1_TARBALL


def test_f1_mvp_tarball_runs_sealed_elf_eval42(tmp_path: Path):
    """Mouth F1: MVP install tarball; bin/skylang (non-CPython) OS-execs eval 42.

    Host oracle builds tarball (seed + sealed ELF + mvp_compile.elf).
    Run path uses shell CLI only; compile path OS-execs mvp_compile.elf.
    Studio not included. W sealed-mvp compile ≠ full Loom grammar.
    """
    tarball = _f1_tarball(tmp_path)
    assert tarball.is_file()

    extract_root = tmp_path / "extract"
    extract_root.mkdir()
    with tarfile.open(tarball, "r:gz") as tar:
        tar.extractall(extract_root)

    roots = [p for p in extract_root.iterdir() if p.is_dir()]
    assert len(roots) == 1
    install = roots[0]

    kernel = install / "kernel" / "hret2_run"
    cli = install / "bin" / "skylang"
    seed = install / "bin" / "elf_gen.elf"
    fixture = install / "fixtures" / "mvp_eval42.elf"
    mvp_lx = install / "src" / "mvp" / "mvp.lx"
    mvp_z = install / "src" / "mvp" / "mvp.z"
    clay_elf_gen = install / "src" / "clay" / "y0_elf_gen.ly"

    assert kernel.is_file() and kernel.stat().st_mode & 0o111
    assert cli.is_file() and cli.stat().st_mode & 0o111
    assert seed.is_file() and seed.stat().st_mode & 0o111
    assert fixture.is_file() and fixture.stat().st_mode & 0o111
    assert mvp_lx.is_file() and "ensure true" in mvp_lx.read_text(encoding="utf-8")
    assert mvp_z.is_file() and "fast_add" in mvp_z.read_text(encoding="utf-8")
    assert clay_elf_gen.is_file()
    assert "Studio is a client, not TCB" in (install / "README").read_text(encoding="utf-8")
    compile_bin = install / "bin" / "mvp_compile.elf"
    assert compile_bin.is_file() and compile_bin.stat().st_mode & 0o111

    cli_text = cli.read_text(encoding="utf-8")
    assert cli_text.startswith("#!/bin/sh")
    assert "compile" in cli_text
    cli_code = "\n".join(
        ln for ln in cli_text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
    )
    assert "python" not in cli_code.lower()

    manifest = run_f1_install_manifest_words()
    assert manifest[0] == F1_INSTALL_MAGIC
    assert manifest[1:] == [7, 1, 2, 3, 4, 5, 6, 7]

    ok, reason = can_exec_elf(compile_bin.read_bytes())
    if not ok:
        pytest.skip(reason)

    env = {"PATH": "/bin:/usr/bin", "HOME": str(tmp_path)}
    proc = subprocess.run(
        ["/bin/sh", str(cli)],
        capture_output=True,
        timeout=120,
        env=env,
        cwd=str(install),
    )
    assert proc.returncode == 42, proc.stderr.decode("utf-8", errors="replace")
    assert proc.stdout == b"*"

    compiled = install / "fixtures" / "from_compile.elf"
    comp = subprocess.run(
        ["/bin/sh", str(cli), "compile", str(compiled)],
        capture_output=True,
        timeout=120,
        env=env,
        cwd=str(install),
    )
    assert comp.returncode == 0, comp.stderr.decode("utf-8", errors="replace")
    run_c = subprocess.run([str(compiled)], capture_output=True, timeout=5, env=env)
    assert run_c.returncode == 42
    assert run_c.stdout == b"*"

    direct = subprocess.run(
        [str(fixture)],
        capture_output=True,
        timeout=120,
        env=env,
        cwd=str(install),
    )
    assert direct.returncode == 42
    assert direct.stdout == b"*"
