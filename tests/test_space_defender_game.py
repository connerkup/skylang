"""Tests for Language X / Y SpaceDefender Game Engine specification and projection."""

from pathlib import Path
from skylang.loom.parser import parse_file
from skylang.loom.lowering import lower_lx_to_ly
from skylang.loom.surfaces.pipeline import run_surface_pipeline

ROOT = Path(__file__).resolve().parents[1]
GAME_LX = ROOT / "examples" / "space_defender_game" / "SpaceDefender.lx"


def test_space_defender_game_spec_and_lowering():
    assert GAME_LX.exists()
    program = parse_file(GAME_LX)
    assert program is not None

    # Verify lowering into Language Y Clay kernel
    ly_code = lower_lx_to_ly(program)
    assert "fn contract_FireBullet(" in ly_code
    assert "fn contract_DamagePlayer(" in ly_code
    assert "fn construct_Player(" in ly_code
    assert "assert(" in ly_code


def test_space_defender_surface_projection():
    assert GAME_LX.exists()
    program = parse_file(GAME_LX)
    result = run_surface_pipeline(program, source_dir=GAME_LX.parent)

    assert not result.halted, f"Projection errors: {result.errors}"
    assert len(result.runs) == 3

    # Check game HTML canvas, CSS, and JS engine files
    html_run = next(r for r in result.runs if r.decl.name == "WebGame")
    css_run = next(r for r in result.runs if r.decl.name == "GameStyles")
    js_run = next(r for r in result.runs if r.decl.name == "GameEngine")

    assert '<canvas id="gameCanvas"' in html_run.projected_text
    assert ".arcadeContainer {" in css_run.projected_text
    assert "requestAnimationFrame(gameLoop);" in js_run.projected_text
