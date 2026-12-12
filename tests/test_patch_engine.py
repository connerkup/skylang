"""Tests for Craftsman Patch Engine (Inserted Language Y, C, and Python code)."""

from pathlib import Path
from skylang.loom.parser import parse_source
from skylang.loom.lowering import lower_lx_to_ly, PatchEngine
from skylang.loom.emitters import get_y_to_z_emitter
from skylang.clay.bootstrap.ir_builder import run_y0_self_host_module_pipeline_eval


def test_inserted_ly_patch_execution_in_lxbvm():
    """Test inserting custom Language Y (Clay) patch and executing in LXBVM."""
    lx_src = (
        "system PatchSystem {\n"
        "  import patch CustomKernel {\n"
        '    ly "fn f1(a0) { return (a0 + 1) }"\n'
        "  }\n"
        "  contract ProcessItem(item: Int) {\n"
        "    guarantee: Atomic\n"
        "    onExecute {\n"
        '      ensure item > 0 else reject("INVALID_ITEM")\n'
        "    }\n"
        "  }\n"
        "}\n"
    )

    program = parse_source(lx_src)
    assert program is not None

    patch_engine = PatchEngine(program)
    ly_patches = patch_engine.get_patches("ly")
    assert len(ly_patches) == 1
    assert "fn f1(a0)" in ly_patches[0]

    # Combine base lowered LX code with inserted Language Y patch
    base_ly = lower_lx_to_ly(program)
    full_ly = patch_engine.weave_into_code(base_ly, "ly")
    assert "fn f1(a0)" in full_ly

    # Evaluate inserted LY patch inside LXBVM!
    clay_src = f"fn f0() {{ return f1(41) }} {ly_patches[0]}"
    res = run_y0_self_host_module_pipeline_eval(clay_src, entry_fid=0)
    assert res == 42


def test_inserted_c_and_python_patches():
    """Test weaving inserted C and Python patches into target emitters."""
    patch_engine = PatchEngine()
    patch_engine.add_patch("c", "int64_t dma_transfer(int64_t src, int64_t dst) { return 0; }")
    patch_engine.add_patch("python", "def custom_py_logger(msg):\n    print(f'[PATCH]: {msg}')")

    c_patches = patch_engine.get_patches("c")
    py_patches = patch_engine.get_patches("python")

    assert len(c_patches) == 1
    assert "dma_transfer" in c_patches[0]
    assert len(py_patches) == 1
    assert "custom_py_logger" in py_patches[0]

    # Test weaving into C target code
    c_emitter = get_y_to_z_emitter("c")
    c_base = c_emitter.emit_function_header("contract_Checkout", ["qty"]) + "\n  return 0;\n}"
    weaved_c = patch_engine.weave_into_code(c_base, "c")

    assert "int64_t contract_Checkout" in weaved_c
    assert "dma_transfer" in weaved_c
    assert "Craftsman Inserted Patches for target: c" in weaved_c
