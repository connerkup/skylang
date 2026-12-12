"""Tests for reverse-engineered RealWorldTaskApp projection."""

from pathlib import Path
from skylang.loom.parser import parse_file
from skylang.loom.surfaces.pipeline import run_surface_pipeline

ROOT = Path(__file__).resolve().parents[1]
APP_LX = ROOT / "examples" / "realworld_app" / "RealWorldApp.lx"


def test_realworld_task_app_projection():
    assert APP_LX.exists()
    program = parse_file(APP_LX)
    result = run_surface_pipeline(program, source_dir=APP_LX.parent)

    assert not result.halted
    assert not result.errors
    assert len(result.runs) == 3

    for run in result.runs:
        assert run.verify.passed
