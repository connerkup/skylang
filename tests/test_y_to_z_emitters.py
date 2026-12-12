"""Tests for Universal Y -> Z Target Emitter Framework."""

import pytest
from skylang.loom.emitters import (
    JavaScriptYToZEmitter,
    PythonYToZEmitter,
    TypeScriptYToZEmitter,
    RustYToZEmitter,
    CYToZEmitter,
    CppYToZEmitter,
    WasmYToZEmitter,
    DeclarativeYToZEmitter,
    get_y_to_z_emitter,
    load_declarative_emitter,
    register_emitter,
)


def test_javascript_emitter():
    emitter = JavaScriptYToZEmitter()
    assert emitter.target_name == "JavaScript"
    fn_hdr = emitter.emit_function_header("contract_Checkout", ["quantity"])
    assert fn_hdr == "function contract_Checkout(quantity) {"

    let_stmt = emitter.emit_let("v0", "42")
    assert let_stmt == "let v0 = 42;"

    assert_stmt = emitter.emit_assert("quantity > 0", 101)
    assert "throw new Error" in assert_stmt

    ret_stmt = emitter.emit_return("0")
    assert ret_stmt == "return 0;"


def test_python_emitter():
    emitter = PythonYToZEmitter()
    assert emitter.target_name == "Python"
    fn_hdr = emitter.emit_function_header("contract_Checkout", ["quantity"])
    assert fn_hdr == "def contract_Checkout(quantity):"

    let_stmt = emitter.emit_let("v0", "42")
    assert let_stmt == "v0 = 42"

    assert_stmt = emitter.emit_assert("quantity > 0", 101)
    assert "assert quantity > 0" in assert_stmt


def test_typescript_emitter():
    emitter = TypeScriptYToZEmitter()
    assert emitter.target_name == "TypeScript"
    fn_hdr = emitter.emit_function_header("contract_Checkout", ["quantity"])
    assert fn_hdr == "export function contract_Checkout(quantity: number): number {"

    let_stmt = emitter.emit_let("v0", "42")
    assert let_stmt == "const v0: number = 42;"


def test_rust_emitter():
    emitter = RustYToZEmitter()
    assert emitter.target_name == "Rust"
    fn_hdr = emitter.emit_function_header("contract_Checkout", ["quantity"])
    assert fn_hdr == "pub fn contract_Checkout(quantity: i64) -> i64 {"

    assert_stmt = emitter.emit_assert("quantity > 0", 101)
    assert "assert!(quantity > 0" in assert_stmt


def test_c_emitter():
    emitter = CYToZEmitter()
    assert emitter.target_name == "C"
    fn_hdr = emitter.emit_function_header("contract_Checkout", ["quantity"])
    assert fn_hdr == "int64_t contract_Checkout(int64_t quantity) {"

    let_stmt = emitter.emit_let("v0", "42")
    assert let_stmt == "int64_t v0 = 42;"


def test_cpp_emitter():
    emitter = CppYToZEmitter()
    assert emitter.target_name == "C++"
    fn_hdr = emitter.emit_function_header("contract_Checkout", ["quantity"])
    assert fn_hdr == "auto contract_Checkout(int64_t quantity) -> int64_t {"


def test_wasm_emitter():
    emitter = WasmYToZEmitter()
    assert emitter.target_name == "WebAssembly"
    fn_hdr = emitter.emit_function_header("contract_Checkout", ["quantity"])
    assert fn_hdr == "(func $contract_Checkout (param $quantity i64) (result i64)"

    let_stmt = emitter.emit_let("v0", "42")
    assert let_stmt == "(local.set $v0 42)"


def test_get_y_to_z_emitter_registry():
    js = get_y_to_z_emitter("js")
    assert isinstance(js, JavaScriptYToZEmitter)

    py = get_y_to_z_emitter("python")
    assert isinstance(py, PythonYToZEmitter)

    ts = get_y_to_z_emitter("ts")
    assert isinstance(ts, TypeScriptYToZEmitter)

    rs = get_y_to_z_emitter("rust")
    assert isinstance(rs, RustYToZEmitter)

    c = get_y_to_z_emitter("c")
    assert isinstance(c, CYToZEmitter)

    cpp = get_y_to_z_emitter("cpp")
    assert isinstance(cpp, CppYToZEmitter)

    wasm = get_y_to_z_emitter("wasm")
    assert isinstance(wasm, WasmYToZEmitter)

    with pytest.raises(KeyError):
        get_y_to_z_emitter("unknown_lang")


def test_declarative_emitter(tmp_path):
    import json

    config = {
        "target_name": "Go",
        "function_header": "func {name}({params}) int64 {{",
        "function_footer": "}",
        "let": "{binding} := {val_str};",
        "assert": "if !({cond_str}) {{ panic(\"SYS_ASSERT failed code: {code}\") }}",
        "return": "return {val_str};",
        "parameter_format": "{param} int64",
        "parameter_separator": ", ",
    }

    # Test loading from dict
    emitter = DeclarativeYToZEmitter(config)
    assert emitter.target_name == "Go"
    assert emitter.emit_function_header("contract_Checkout", ["quantity", "price"]) == "func contract_Checkout(quantity int64, price int64) int64 {"
    assert emitter.emit_function_footer() == "}"
    assert emitter.emit_let("v0", "42") == "v0 := 42;"
    assert emitter.emit_assert("quantity > 0", 101) == 'if !(quantity > 0) { panic("SYS_ASSERT failed code: 101") }'
    assert emitter.emit_return("0") == "return 0;"

    # Test register_emitter
    register_emitter("go", emitter)
    emitter_registered = get_y_to_z_emitter("go")
    assert emitter_registered.target_name == "Go"

    # Test load_declarative_emitter from JSON file
    config_file = tmp_path / "go_emitter.json"
    config_file.write_text(json.dumps(config), encoding="utf-8")
    
    emitter_loaded = get_y_to_z_emitter(str(config_file))
    assert emitter_loaded.target_name == "Go"
    assert emitter_loaded.emit_let("x", "100") == "x := 100;"

