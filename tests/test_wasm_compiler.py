"""Unit tests for WebAssembly (.wasm) Compiler."""

import pytest
from skylang.loom.ast.nodes import (
    BinaryExpr, Contract, EnsureStatement, LiteralExpr, NameExpr, Program,
    SeamAssignStatement, SeamDecl, SeamEnsureStatement, SeamWhileStatement, System, LetStatement
)
from skylang.clay.backend.wasm_compiler import (
    WasmCompiler, compile_to_wasm, encode_s64_leb128, encode_u32_leb128
)


class TestWasmCompiler:
    def test_u32_leb128_encoding(self):
        assert encode_u32_leb128(0) == b"\x00"
        assert encode_u32_leb128(1) == b"\x01"
        assert encode_u32_leb128(127) == b"\x7f"
        assert encode_u32_leb128(128) == b"\x80\x01"
        assert encode_u32_leb128(624485) == b"\xe5\x8e\x26"

    def test_s64_leb128_encoding(self):
        assert encode_s64_leb128(0) == b"\x00"
        assert encode_s64_leb128(1) == b"\x01"
        assert encode_s64_leb128(-1) == b"\x7f"
        assert encode_s64_leb128(123) == b"\xfb\x00"
        assert encode_s64_leb128(-123) == b"\x85\x7f"

    def test_wasm_binary_structure_validation(self):
        expr = BinaryExpr(left=LiteralExpr(10), op="+", right=LiteralExpr(20))
        program = Program(
            systems=[System(name="sys1", contracts=[Contract(name="main", body=[LetStatement(binding="x", value=expr)])])]
        )

        wasm_bytes = compile_to_wasm(program)

        # Magic header \x00asm\x01\x00\x00\x00
        assert wasm_bytes[:4] == b"\x00asm"
        assert wasm_bytes[4:8] == b"\x01\x00\x00\x00"

        # Check section IDs presence
        # Type section (1), Function section (3), Memory section (5), Export section (7), Code section (10)
        section_ids = []
        offset = 8
        while offset < len(wasm_bytes):
            sec_id = wasm_bytes[offset]
            section_ids.append(sec_id)
            offset += 1
            # read LEB128 payload len
            length = 0
            shift = 0
            while True:
                b = wasm_bytes[offset]
                offset += 1
                length |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            offset += length

        assert 1 in section_ids, "Type section (1) missing"
        assert 3 in section_ids, "Function section (3) missing"
        assert 5 in section_ids, "Memory section (5) missing"
        assert 7 in section_ids, "Export section (7) missing"
        assert 10 in section_ids, "Code section (10) missing"

    def test_ast_to_wasm_compilation_while_loop(self):
        # count = 0; i = 1; while (i <= 10) { count += i; i += 1; }
        statements = [
            LetStatement(binding="count", value=LiteralExpr(0)),
            LetStatement(binding="i", value=LiteralExpr(1)),
            SeamWhileStatement(
                condition=BinaryExpr(left=NameExpr("i"), op="<=", right=LiteralExpr(10)),
                body=[
                    SeamAssignStatement(
                        target="count",
                        op="+=",
                        value=BinaryExpr(left=NameExpr("count"), op="+", right=NameExpr("i")),
                    ),
                    SeamAssignStatement(
                        target="i",
                        op="+=",
                        value=BinaryExpr(left=NameExpr("i"), op="+", right=LiteralExpr(1)),
                    ),
                ],
            ),
            EnsureStatement(condition=BinaryExpr(left=NameExpr("count"), op="==", right=LiteralExpr(55)), reject_code="200"),
        ]

        program = Program(systems=[System(name="sys1", seams=[SeamDecl(name="main_seam", body=statements)])])

        wasm_bytes = compile_to_wasm(program)
        assert len(wasm_bytes) > 20
        assert wasm_bytes.startswith(b"\x00asm\x01\x00\x00\x00")

    def test_u32_leb128_multibyte_values(self):
        """Regression: encode_u32_leb128 must not truncate values >= 128."""
        assert encode_u32_leb128(128) == b"\x80\x01"
        assert encode_u32_leb128(16384) == b"\x80\x80\x01"
        assert encode_u32_leb128(65536) == b"\x80\x80\x04"
        assert encode_u32_leb128(4294967295) == b"\xff\xff\xff\xff\x0f"

    def test_wasm_main_returns_i64(self):
        """Regression: function body must leave an i64 on the stack before END."""
        from skylang.clay.backend.wasm_compiler import OP_END, OP_I64_CONST

        program = Program(
            systems=[System(name="sys1", contracts=[Contract(name="main", body=[LetStatement(binding="x", value=LiteralExpr(1))])])]
        )
        wasm_bytes = compile_to_wasm(program)
        # Code section ends with i64.const 0, end
        assert wasm_bytes[-1] == OP_END
        assert OP_I64_CONST in wasm_bytes
