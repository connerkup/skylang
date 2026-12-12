"""Unit tests for Language Z lowering engine and PatchEngine integration."""

import pytest
from skylang.loom.parser import parse_source
from skylang.forge.parser import parse_z_source
from skylang.forge.lowering.z_to_y import lower_z_to_y
from skylang.loom.lowering.patch_engine import PatchEngine
from skylang.clay.bootstrap.ir_builder import run_y0_self_host_module_pipeline_eval


def test_lower_z_structs_and_functions():
    z_src = """
    module z.crypto

    pub fn fast_add(a: u64, b: u64) -> u64 {
        return a + b;
    }
    """
    z_ast = parse_z_source(z_src)
    ly_code = lower_z_to_y(z_ast)

    assert "fn f1(a0, a1)" in ly_code
    assert "(a0 + a1)" in ly_code


def test_lower_z_multi_params_desugaring():
    z_src = """
    module z.math

    pub fn compute_5(a: u64, b: u64, c: u64, d: u64, e: u64) -> u64 {
        return a + b + c + d + e;
    }
    """
    z_ast = parse_z_source(z_src)
    ly_code = lower_z_to_y(z_ast)

    # Multi-params > 3 desugared to <= 3 thin Y params
    assert "fn f1(a0, a1, _z_extra_args)" in ly_code
    assert "let a2 = peek(_z_extra_args, 0)" in ly_code


def test_lower_z_region_arena_checkpoint():
    z_src = """
    module z.mem

    pub fn process() -> u64 {
        region Frame {
            let mut ptr: *u8 = 0;
        }
        return 0;
    }
    """
    z_ast = parse_z_source(z_src)
    ly_code = lower_z_to_y(z_ast)

    assert "heap_ptr()" in ly_code
    assert "heap_reset(_region_checkpoint_Frame)" in ly_code


def test_z_patch_weaving_and_execution():
    """Test inserting a Language Z patch inside a Language X system and executing via LXBVM."""
    patch_engine = PatchEngine()
    z_patch_code = """
    module z.kernel

    pub fn z_kernel_add(a: u64, b: u64) -> u64 {
        return a + b;
    }
    """
    patch_engine.add_patch("z", z_patch_code)

    base_ly = "fn f0() { return f1(20, 22) }"
    weaved_ly = patch_engine.weave_into_code(base_ly, "z")

    assert "fn f1(a0, a1)" in weaved_ly

    # Execute weaved Language Z patch inside LXBVM!
    res = run_y0_self_host_module_pipeline_eval(weaved_ly, entry_fid=0)
    assert res == 42
