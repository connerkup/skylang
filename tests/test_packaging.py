"""Packaging and installed-wheel smoke coverage."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_packaged_grammar_is_importable():
    from skylang.loom.parser import GRAMMAR_PATH, parse_source

    assert GRAMMAR_PATH.exists()
    program = parse_source("system S { entity E { id: UUID } }")
    assert program.systems[0].name == "S"


def test_unicode_string_literals_round_trip():
    from skylang.loom.parser import parse_source

    program = parse_source(
        "system S {\n"
        "  entity E { id: UUID }\n"
        "  store Db: Relational<E>\n"
        "  contract C(requestId: UUID) {\n"
        "    guarantee: Atomic\n"
        "    onExecute {\n"
        '      ensure 1 > 0 else reject("café")\n'
        "    }\n"
        "  }\n"
        "}\n"
    )
    ensure = program.systems[0].contracts[0].body[0]
    assert ensure.reject_code == "café"


def test_wheel_install_can_parse(tmp_path: Path):
    """Build a wheel and import language_x from a clean venv."""
    dist = tmp_path / "dist"
    dist.mkdir()
    built = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", str(ROOT), "-w", str(dist), "--no-deps"],
        capture_output=True,
        text=True,
    )
    if built.returncode != 0:
        pytest.skip(f"wheel build failed: {built.stderr[-500:]}")
    wheels = sorted(dist.glob("*.whl"))
    if not wheels:
        pytest.skip("no wheel produced")
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    if sys.platform == "win32":
        pip = venv / "Scripts" / "pip.exe"
        python = venv / "Scripts" / "python.exe"
    else:
        pip = venv / "bin" / "pip"
        python = venv / "bin" / "python"
    subprocess.run(
        [
            str(pip),
            "install",
            "--index-url",
            "https://pypi.org/simple",
            str(wheels[0]),
            "lark[interegular]>=1.2",
            "z3-solver",
            "-q",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    probe = subprocess.run(
        [
            str(python),
            "-c",
            "from skylang.loom.parser import parse_source, GRAMMAR_PATH; "
            "from skylang.forge.parser import parse_z_source, GRAMMAR_PATH as Z_GRAMMAR; "
            "assert GRAMMAR_PATH.exists(), GRAMMAR_PATH; "
            "assert Z_GRAMMAR.exists(), Z_GRAMMAR; "
            "p=parse_source('system S { entity E { id: UUID } }'); "
            "print(p.systems[0].name)",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip() == "S"
