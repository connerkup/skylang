"""Language X / Language Y Compiler Backend.

Provides bytecode compiler targeting the 16-register Language X Virtual Machine (.lxb)
and WebAssembly compiler targeting IEEE WebAssembly binary format (.wasm).
"""

from skylang.clay.backend.bytecode_compiler import (
    Bytecode,
    BytecodeCompiler,
    RegisterManager,
    compile_to_bytecode,
)
from skylang.clay.backend.wasm_compiler import (
    WasmCompiler,
    compile_to_wasm,
    encode_u32_leb128,
    encode_s64_leb128,
)

__all__ = [
    "Bytecode",
    "BytecodeCompiler",
    "RegisterManager",
    "compile_to_bytecode",
    "WasmCompiler",
    "compile_to_wasm",
    "encode_u32_leb128",
    "encode_s64_leb128",
]
