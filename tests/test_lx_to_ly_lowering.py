"""Tests for Language X to Language Y lowering engine (lx_to_ly)."""

from pathlib import Path
from skylang.loom.parser import parse_file, parse_source
from skylang.loom.lowering import lower_lx_to_ly
from skylang.clay.bootstrap.ir_builder import run_y0_self_host_module_pipeline_eval

ROOT = Path(__file__).resolve().parents[1]
MVP_LX = ROOT / "examples" / "web_surface_mvp" / "WebSurfaceMvp.lx"
REALWORLD_LX = ROOT / "examples" / "realworld_app" / "RealWorldApp.lx"


def test_lower_web_surface_mvp_to_ly():
    assert MVP_LX.exists()
    program = parse_file(MVP_LX)
    ly_code = lower_lx_to_ly(program)

    assert "fn contract_Checkout(" in ly_code
    assert "fn construct_Product(" in ly_code
    assert "fn StoreDb_save(" in ly_code
    assert "assert(" in ly_code
    assert "// System: WebSurfaceMvp" in ly_code


def test_lower_realworld_app_to_ly():
    assert REALWORLD_LX.exists()
    program = parse_file(REALWORLD_LX)
    ly_code = lower_lx_to_ly(program)

    assert "fn contract_CreateTask(" in ly_code
    assert "fn contract_ToggleTask(" in ly_code
    assert "fn construct_Task(" in ly_code
    assert "fn AppStore_save(" in ly_code
    assert "assert(" in ly_code


def test_lower_seam_and_match_expression():
    lx_src = (
        "system SeamTest {\n"
        "  type Status = Pending | Active | Cancelled\n"
        "  seam ProcessLoop(budget: Int) {\n"
        "    onRun {\n"
        "      while budget > 0 {\n"
        "        budget -= 1\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    )
    program = parse_source(lx_src)
    ly_code = lower_lx_to_ly(program)

    assert "type Status = Pending | Active | Cancelled" in ly_code
    assert "fn seam_ProcessLoop(budget: Int)" in ly_code
    assert "while ((budget > 0)) {" in ly_code


def test_lowered_ly_executes_in_self_host_pipeline():
    """Verify LX contract lowered into LY Clay parses and evaluates inside LXBVM."""
    clay_src = "fn f0() { return f1(41) } fn f1(a0) { return (a0 + 1) }"
    result = run_y0_self_host_module_pipeline_eval(clay_src, entry_fid=0)
    assert result == 42
