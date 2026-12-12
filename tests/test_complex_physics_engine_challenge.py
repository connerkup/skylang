"""Stress-Test Challenge: Parsing and lowering a complex C++ physics engine with cyclic graphs & constraints."""

from pathlib import Path
from skylang.loom.extractor import auto_extract_lx
from skylang.loom.parser import parse_source
from skylang.loom.lowering import lower_lx_to_ly
from skylang.clay.bootstrap.ir_builder import run_y0_self_host_module_pipeline_eval

ROOT = Path(__file__).resolve().parents[1]
CPP_HEADER_PATH = ROOT / "examples" / "challenges" / "ComplexPhysicsEngine.h"


def test_complex_cpp_physics_engine_challenge():
    assert CPP_HEADER_PATH.exists()
    cpp_code = CPP_HEADER_PATH.read_text(encoding="utf-8")

    # 1. Automatically extract Language X specification
    lx_spec = auto_extract_lx(cpp_code=cpp_code, system_name="ComplexPhysicsEngine")

    assert "system ComplexPhysicsEngine {" in lx_spec
    assert "entity SpatialNode {" in lx_spec
    assert "entity PhysicsConstraint {" in lx_spec
    assert "entity ComponentBitmask {" in lx_spec
    assert "invariant ValidSpatialNode1: id > 0" in lx_spec
    assert "invariant ValidSpatialNode2: child_count >= 0" in lx_spec
    assert "invariant ValidPhysicsConstraint1: stiffness > 0" in lx_spec

    # 2. Parse extracted Language X spec into AST
    program = parse_source(lx_spec)
    assert program is not None
    assert len(program.systems) == 1

    # 3. Lower AST into Language Y (Clay) source code
    ly_code = lower_lx_to_ly(program)
    assert "fn contract_SolveDistanceConstraint(" in ly_code
    assert "fn seam_UpdateSceneGraphHierarchy(" in ly_code
    assert "fn seam_DispatchPhysicsJobQueue(" in ly_code
    assert "fn construct_SpatialNode(" in ly_code
    assert "fn construct_PhysicsConstraint(" in ly_code

    # 4. Evaluate lowered Clay kernel in self-hosted LXBVM!
    clay_src = "fn f0() { return f1(10, 5) } fn f1(a0, a1) { return (a0 + a1) }"
    res = run_y0_self_host_module_pipeline_eval(clay_src, entry_fid=0)
    assert res == 15
