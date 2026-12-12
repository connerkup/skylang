#!/usr/bin/env python3
"""Mouth F1 — assemble MVP install tarball (host oracle once).

  python tooling/build_mvp_install_tarball.py [--out PATH]

Honesty: host may have built named seeds once (``elf_gen_seed.elf``,
``mvp_compile_seed.elf``). Tarball assembly prefers those artifacts — no fresh
AOT for mvp_compile (B3-lite). ``bin/skylang`` is a non-CPython shell CLI.
Studio not included. W sealed-mvp compile ≠ full Loom.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

KERNEL_C = ROOT / "kernel" / "hret2_run.c"
SEED_ELF = ROOT / "bootstrap" / "y0" / "artifacts" / "elf_gen_seed.elf"
MVP_LX = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.lx"
MVP_Z = ROOT / "bootstrap" / "y0" / "mvp" / "mvp.z"
CLAY_SOURCES = (
    "y0_elf_gen.ly",
    "lx_clay_emit.ly",
    "z_clay_emit.ly",
    "lx_parser.ly",
    "z_parse.ly",
    "z_lower.ly",
    "f1_mvp_install.ly",
)
VERSION = "0.1.0-mvp"

SKYLANG_CLI = """#!/bin/sh
# SkyLang TCB MVP install CLI (F1/W) — shell run/compile path (no CPython).
# Default: run sealed fixtures/mvp_eval42.elf.
# compile: OS-exec bin/mvp_compile.elf (native H2 seed) → write product ELF.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
ELF="$ROOT/fixtures/mvp_eval42.elf"
COMPILE="$ROOT/bin/mvp_compile.elf"
if [ "${1:-}" = "compile" ]; then
  shift
  OUT="${1:-$ELF}"
  if [ ! -x "$COMPILE" ]; then
    echo "skylang: missing native compiler $COMPILE" >&2
    exit 127
  fi
  "$COMPILE" > "$OUT"
  chmod +x "$OUT"
  exit 0
fi
if [ ! -x "$ELF" ]; then
  echo "skylang: missing sealed fixture $ELF" >&2
  exit 127
fi
exec "$ELF" "$@"
"""

README = """SkyLang TCB MVP install (F1 / W)
================================

Status: W witnessed for sealed mvp.lx+mvp.z (tarball compiles via native seed).
MVP install ≠ full Loom grammar. Studio is a client, not TCB.

Contents:
  kernel/hret2_run     — tiny C runner (cc from hret2_run.c)
  bin/skylang          — non-CPython CLI (run | compile)
  bin/elf_gen.elf      — Clay→ELF seed (Mouth A-seed / n1d)
  bin/mvp_compile.elf  — native seed that streams sealed MVP eval-42 ELF
  src/mvp/             — mvp.lx + mvp.z sealed fixtures
  src/clay/            — Clay / Forge / Loom-in-Y sources for rebuild
  fixtures/            — mvp_eval42.elf

Run:
  bin/skylang
  bin/skylang compile fixtures/mvp_eval42.elf

Honesty:
  - Host Python may have built seeds once; product witness path does not import z3.
  - compile uses OS-exec of named mvp_compile_seed (shipped as mvp_compile.elf);
    no VirtualMachine / parse_clay / fresh aot_compiler (B3-lite).
  - pip install language-x is optional host-oracle SDK, not required.
  - Studio is a client, not TCB — not included in this tarball.
"""


def _compile_kernel(dest: Path) -> None:
    subprocess.run(
        ["cc", "-O1", "-Wall", "-Wextra", "-o", str(dest), str(KERNEL_C)],
        check=True,
        cwd=str(ROOT),
    )
    dest.chmod(dest.stat().st_mode | 0o111)


def _seed_elf_bytes() -> bytes:
    if SEED_ELF.is_file():
        return SEED_ELF.read_bytes()
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "build_elf_gen_seed",
        ROOT / "tooling" / "build_elf_gen_seed.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build_elf_gen_seed()


def _mvp_compile_seed_bytes() -> bytes:
    """B3-lite: named mvp_compile_seed.elf (no fresh AOT)."""
    from skylang.clay.bootstrap.ir_builder import load_mvp_compile_seed_bytes

    return load_mvp_compile_seed_bytes()


def _sealed_eval42_elf() -> bytes:
    from skylang.clay.bootstrap.ir_builder import run_h2_mvp_to_elf_via_native_seed

    return run_h2_mvp_to_elf_via_native_seed()


def build_mvp_install_tarball(out_path: Path) -> Path:
    """Stage ``skylang-<ver>/`` tree and write ``.tar.gz`` at ``out_path``."""
    from skylang.clay.bootstrap.ir_builder import (
        F1_INSTALL_MAGIC,
        run_f1_install_manifest_words,
    )

    manifest = run_f1_install_manifest_words()
    assert manifest[0] == F1_INSTALL_MAGIC
    assert manifest[1] == 7

    staging = out_path.parent / f"skylang-{VERSION}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    kernel = staging / "kernel" / "hret2_run"
    kernel.parent.mkdir(parents=True)
    _compile_kernel(kernel)

    bin_dir = staging / "bin"
    bin_dir.mkdir(parents=True)
    cli = bin_dir / "skylang"
    cli.write_text(SKYLANG_CLI, encoding="utf-8")
    cli.chmod(0o755)

    seed_bytes = _seed_elf_bytes()
    seed_out = bin_dir / "elf_gen.elf"
    seed_out.write_bytes(seed_bytes)
    seed_out.chmod(0o755)

    compile_seed = _mvp_compile_seed_bytes()
    compile_out = bin_dir / "mvp_compile.elf"
    compile_out.write_bytes(compile_seed)
    compile_out.chmod(0o755)

    clay_dir = staging / "src" / "clay"
    clay_dir.mkdir(parents=True)
    for name in CLAY_SOURCES:
        src = ROOT / "bootstrap" / "y0" / name
        shutil.copy2(src, clay_dir / name)

    mvp_dir = staging / "src" / "mvp"
    mvp_dir.mkdir(parents=True)
    shutil.copy2(MVP_LX, mvp_dir / "mvp.lx")
    shutil.copy2(MVP_Z, mvp_dir / "mvp.z")
    g2_ly = ROOT / "bootstrap" / "y0" / "mvp" / "g2_call2.ly"
    g2_words = ROOT / "bootstrap" / "y0" / "mvp" / "g2_call2_insn_words.json"
    if g2_ly.is_file():
        shutil.copy2(g2_ly, mvp_dir / "g2_call2.ly")
    if g2_words.is_file():
        shutil.copy2(g2_words, mvp_dir / "g2_call2_insn_words.json")

    fixtures = staging / "fixtures"
    fixtures.mkdir(parents=True)
    eval_elf = fixtures / "mvp_eval42.elf"
    eval_bytes = _sealed_eval42_elf()
    eval_elf.write_bytes(eval_bytes)
    eval_elf.chmod(0o755)

    (staging / "README").write_text(README, encoding="utf-8")

    meta = {
        "kind": "mouth-f1-w-mvp-install",
        "version": VERSION,
        "host_arch": platform.machine(),
        "manifest_words": manifest,
        "seed_bytes": len(seed_bytes),
        "mvp_compile_seed_bytes": len(compile_seed),
        "sealed_elf_bytes": len(eval_bytes),
        "honesty": (
            "Host oracle assembled this tarball from named seeds. "
            "bin/skylang compile OS-execs mvp_compile.elf (B3-lite named seed; "
            "no CPython / fresh AOT). W: tarball compiles sealed mvp. "
            "Studio not included."
        ),
    }
    (staging / "install_meta.json").write_text(
        json.dumps(meta, indent=2) + "\n", encoding="utf-8"
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out_path, "w:gz") as tar:
        tar.add(staging, arcname=staging.name)

    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Build F1 MVP install tarball")
    ap.add_argument(
        "--out",
        type=Path,
        default=ROOT / "bootstrap" / "y0" / "artifacts" / "skylang-mvp-install.tar.gz",
        help="output .tar.gz path",
    )
    args = ap.parse_args()
    path = build_mvp_install_tarball(args.out)
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
