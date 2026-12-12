"""Mitigation Test Suite: Upgrading High Hardness domains (Cyclic Graphs & DSP Buffers) to Manageable Friction."""

from pathlib import Path
from skylang.loom.parser import parse_source
from skylang.loom.lowering import lower_lx_to_ly
from skylang.loom.emitters import get_y_to_z_emitter
from skylang.clay.bootstrap.ir_builder import run_y0_self_host_module_pipeline_eval


def test_mitigated_cyclic_graph_store_lowering():
    """Mitigation 1: Cyclic Graphs using Handle-Based Adjacency Stores (GraphStore)."""
    lx_src = (
        "system GraphEngine {\n"
        "  entity Node {\n"
        "    id: Int\n"
        "    val: Int\n"
        "  }\n"
        "  entity Edge {\n"
        "    parent_id: Int\n"
        "    child_id: Int\n"
        "  }\n"
        "  store GraphStore: Relational<Node, Edge>\n"
        "  contract AddEdge(parent: Int, child: Int) {\n"
        "    guarantee: Atomic\n"
        "    onExecute {\n"
        "      ensure parent != child else reject(\"CYCLIC_SELF_EDGE\")\n"
        "      newEdge = Edge(parent_id: parent, child_id: child)\n"
        "      GraphStore.save(newEdge)\n"
        "    }\n"
        "  }\n"
        "}\n"
    )

    program = parse_source(lx_src)
    assert program is not None

    ly_code = lower_lx_to_ly(program)
    assert "fn contract_AddEdge(" in ly_code
    assert "fn construct_Node(" in ly_code
    assert "fn construct_Edge(" in ly_code
    assert "assert(" in ly_code

    # Verify target emission to C99 and WebAssembly
    c_emitter = get_y_to_z_emitter("c")
    wasm_emitter = get_y_to_z_emitter("wasm")
    assert c_emitter.emit_function_header("contract_AddEdge", ["parent", "child"]) == "int64_t contract_AddEdge(int64_t parent, int64_t child) {"
    assert "(func $contract_AddEdge" in wasm_emitter.emit_function_header("contract_AddEdge", ["parent", "child"])


def test_mitigated_dsp_audio_buffer_lowering():
    """Mitigation 2: DSP Audio Stream processing 512-sample buffer frame ticks."""
    lx_src = (
        "system AudioEngine {\n"
        "  entity AudioFrame {\n"
        "    sample_rate: Int\n"
        "    buffer_size: Int\n"
        "    invariant ValidRate: sample_rate == 4800\n"
        "    invariant ValidBuffer: buffer_size == 512\n"
        "  }\n"
        "  seam ProcessAudioBuffer(sampleRate: Int) {\n"
        "    onRun {\n"
        '      ensure sampleRate == 4800 else reject("INVALID_SAMPLE_RATE")\n'
        "    }\n"
        "  }\n"
        "}\n"
    )

    program = parse_source(lx_src)
    assert program is not None

    ly_code = lower_lx_to_ly(program)
    assert "fn seam_ProcessAudioBuffer(" in ly_code
    assert "fn construct_AudioFrame(" in ly_code
    assert "assert(" in ly_code

    # Evaluate in self-hosted LXBVM!
    clay_src = (
        "fn f0() { return f1(4800) } "
        "fn f1(a0) { return (a0 + 1) }"
    )
    res = run_y0_self_host_module_pipeline_eval(clay_src, entry_fid=0)
    assert res == 4801
