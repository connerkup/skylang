"""Unit tests for 16-register VM Bytecode Compiler (.lxb)."""

import pytest
from skylang.loom.ast.nodes import (
    ADTDecl, BinaryExpr, CallExpr, ConstructorPattern, ConstructStatement,
    Contract, EnsureStatement, LiteralExpr, LiteralPattern, MatchArm, MatchExpr,
    NameExpr, Param, Program, SeamAssignStatement, SeamDecl, SeamEnsureStatement,
    SeamWhileStatement, System, VarPattern, VariantDef, LetStatement, Field
)
from skylang.clay.backend.bytecode_compiler import (
    Bytecode, BytecodeCompiler, RegisterManager, compile_to_bytecode, Label
)
from skylang.clay.vm import VirtualMachine, VMError, R0, R1, R13, Opcode


class TestBytecodeCompiler:
    def test_literal_and_arithmetic_compilation_and_execution(self):
        # sum = 10 + 20 - 5
        expr = BinaryExpr(
            left=BinaryExpr(left=LiteralExpr(10), op="+", right=LiteralExpr(20)),
            op="-",
            right=LiteralExpr(5),
        )
        program = Program(
            systems=[
                System(
                    name="sys1",
                    contracts=[Contract(name="main", body=[LetStatement(binding="res", value=expr)])],
                )
            ]
        )

        bytecode = compile_to_bytecode(program)
        assert len(bytecode.instructions) > 0

        vm = VirtualMachine()
        vm.load_program(bytecode.to_bytes())
        vm.run()

        # Variable res should hold 25
        assert 25 in vm.registers

    def test_multiplication_and_division(self):
        # res = 6 * 7
        mul_expr = BinaryExpr(left=LiteralExpr(6), op="*", right=LiteralExpr(7))
        # div = 50 / 5
        div_expr = BinaryExpr(left=LiteralExpr(50), op="/", right=LiteralExpr(5))

        program = Program(
            systems=[
                System(
                    name="sys1",
                    contracts=[
                        Contract(
                            name="main",
                            body=[
                                LetStatement(binding="res", value=mul_expr),
                                LetStatement(binding="div", value=div_expr),
                            ],
                        )
                    ],
                )
            ]
        )

        bytecode = compile_to_bytecode(program)
        vm = VirtualMachine()
        vm.load_program(bytecode.to_bytes())
        vm.run()

        sp = vm.registers[R13]
        vals = set(vm.registers) | {vm.read_i64(sp + offset) for offset in range(-64, 0, 8)}
        assert 42 in vals
        assert 10 in vals

    def test_register_allocation_and_spilling_over_six_vars(self):
        """Test compiling >6 active variables to verify register spilling to stack frame (fp - offset)."""
        stmts = [
            LetStatement(binding="v1", value=LiteralExpr(1)),
            LetStatement(binding="v2", value=LiteralExpr(2)),
            LetStatement(binding="v3", value=LiteralExpr(3)),
            LetStatement(binding="v4", value=LiteralExpr(4)),
            LetStatement(binding="v5", value=LiteralExpr(5)),
            LetStatement(binding="v6", value=LiteralExpr(6)),
            LetStatement(binding="v7", value=LiteralExpr(7)),
            LetStatement(binding="v8", value=LiteralExpr(8)),
        ]

        # total = v1 + v2 + v3 + v4 + v5 + v6 + v7 + v8
        sum_expr = NameExpr("v1")
        for var_name in ["v2", "v3", "v4", "v5", "v6", "v7", "v8"]:
            sum_expr = BinaryExpr(left=sum_expr, op="+", right=NameExpr(var_name))

        stmts.append(LetStatement(binding="total", value=sum_expr))
        program = Program(systems=[System(name="sys1", contracts=[Contract(name="main", body=stmts)])])

        bytecode = compile_to_bytecode(program)

        # Check that STORE instructions to fp (R13) are present due to spilling
        store_spills = [inst for inst in bytecode.instructions if inst.opcode == Opcode.STORE and inst.rd == R13]
        assert len(store_spills) >= 2, "Expected register spill STORE instructions to fp frame pointer"

        # Execute on VirtualMachine
        vm = VirtualMachine()
        vm.load_program(bytecode.to_bytes())
        vm.run()

        # 1 + 2 + 3 + 4 + 5 + 6 + 7 + 8 = 36
        assert 36 in vm.registers

    def test_control_flow_while_loop_and_ensure(self):
        """Test compiling SeamWhileStatement loop and EnsureStatement assertions."""
        # count = 0; i = 1; while (i <= 5) { count += i; i += 1; }
        statements = [
            LetStatement(binding="count", value=LiteralExpr(0)),
            LetStatement(binding="i", value=LiteralExpr(1)),
            SeamWhileStatement(
                condition=BinaryExpr(left=NameExpr("i"), op="<=", right=LiteralExpr(5)),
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
            EnsureStatement(condition=BinaryExpr(left=NameExpr("count"), op="==", right=LiteralExpr(15)), reject_code="101"),
        ]

        program = Program(systems=[System(name="sys1", seams=[SeamDecl(name="run_loop", body=statements)])])

        bytecode = compile_to_bytecode(program)

        vm = VirtualMachine()
        vm.load_program(bytecode.to_bytes())
        vm.run()

        assert 15 in vm.registers

    def test_adt_and_match_expression(self):
        """Test ADT variant definition and pattern match expression compilation and execution."""
        option_adt = ADTDecl(
            name="Option",
            variants=[
                VariantDef(name="Some", fields=[Field(name="val", type_name="Int")]),
                VariantDef(name="None"),
            ],
        )

        # construct Some(42)
        construct_stmt = ConstructStatement(binding="opt", entity="Some", fields={"val": LiteralExpr(42)})

        # match opt { Some(v) => v + 1, None => 0 }
        match_expr = MatchExpr(
            expr=NameExpr("opt"),
            arms=[
                MatchArm(
                    pattern=ConstructorPattern(name="Some", args=[VarPattern("v")]),
                    body=BinaryExpr(left=NameExpr("v"), op="+", right=LiteralExpr(1)),
                ),
                MatchArm(pattern=ConstructorPattern(name="None"), body=LiteralExpr(0)),
            ],
        )

        program = Program(
            systems=[
                System(
                    name="sys1",
                    adts=[option_adt],
                    contracts=[
                        Contract(
                            name="main",
                            body=[
                                construct_stmt,
                                LetStatement(binding="matched", value=match_expr),
                            ],
                        )
                    ],
                )
            ]
        )

        bytecode = compile_to_bytecode(program)

        vm = VirtualMachine()
        vm.load_program(bytecode.to_bytes())
        vm.run()

        sp = vm.registers[R13]
        vals = set(vm.registers) | {vm.read_i64(sp + offset) for offset in range(-64, 0, 8)}
        assert 43 in vals

    def test_lxb_binary_serialization_roundtrip(self):
        """Test Bytecode.to_bytes() and Bytecode.from_bytes() roundtrip fidelity."""
        expr = BinaryExpr(left=LiteralExpr(100), op="+", right=LiteralExpr(200))
        program = Program(systems=[System(name="sys1", contracts=[Contract(name="main", body=[LetStatement(binding="r", value=expr)])])])

        bc_original = compile_to_bytecode(program)
        raw_bytes = bc_original.to_bytes()

        # Check binary LXB\x01 header
        assert raw_bytes[:4] == b"LXB\x01"
        assert len(raw_bytes) >= 20

        # Deserialization
        bc_restored = Bytecode.from_bytes(raw_bytes)
        assert len(bc_restored.instructions) == len(bc_original.instructions)
        assert bc_restored.entry_point == bc_original.entry_point

        for inst_orig, inst_rest in zip(bc_original.instructions, bc_restored.instructions):
            assert inst_orig.opcode == inst_rest.opcode
            assert inst_orig.rd == inst_rest.rd
            assert inst_orig.rs == inst_rest.rs
            assert inst_orig.rt == inst_rest.rt
            assert inst_orig.imm == inst_rest.imm

        # Run deserialized bytecode on VM
        vm = VirtualMachine()
        vm.load_program(bc_restored.to_bytes())
        vm.run()
        assert 300 in vm.registers

    def test_signed_comparison_crossing_zero(self):
        """Regression: -5 < 10 must be true (signed compare across 0)."""
        expr = BinaryExpr(left=LiteralExpr(-5), op="<", right=LiteralExpr(10))
        program = Program(
            systems=[System(name="sys1", contracts=[Contract(name="main", body=[LetStatement(binding="res", value=expr)])])]
        )
        bytecode = compile_to_bytecode(program)
        vm = VirtualMachine()
        vm.load_program(bytecode.to_bytes())
        vm.run(max_steps=100000)
        assert 1 in vm.registers

    def test_negative_multiplication_and_division(self):
        """Regression: signed mul/div must not infinite-loop or clobber SP."""
        from skylang.clay.vm.isa import R13

        stmts = [
            LetStatement(binding="a", value=BinaryExpr(left=LiteralExpr(-6), op="*", right=LiteralExpr(7))),
            LetStatement(binding="b", value=BinaryExpr(left=LiteralExpr(-50), op="/", right=LiteralExpr(5))),
        ]
        program = Program(systems=[System(name="sys1", contracts=[Contract(name="main", body=stmts)])])
        bytecode = compile_to_bytecode(program)
        vm = VirtualMachine()
        vm.load_program(bytecode.to_bytes())
        vm.run(max_steps=100000)
        fp = vm.registers[R13]
        vals = set(vm.registers) | {vm.read_i64(fp + offset) for offset in range(-64, 8, 8)}
        assert -42 in vals
        assert -10 in vals

    def test_inter_contract_call_label_resolution(self):
        """Regression: Contract/Seam names must be mark_label'd for CallExpr."""
        add_contract = Contract(
            name="add2",
            params=[Param(name="x", type_name="Int")],
            body=[
                LetStatement(
                    binding="out",
                    value=BinaryExpr(left=NameExpr("x"), op="+", right=LiteralExpr(2)),
                )
            ],
        )
        main_contract = Contract(
            name="main",
            body=[LetStatement(binding="res", value=CallExpr(function="add2", args=[LiteralExpr(40)]))],
        )
        program = Program(systems=[System(name="sys1", contracts=[add_contract, main_contract])])
        bytecode = compile_to_bytecode(program)
        vm = VirtualMachine()
        vm.load_program(bytecode.to_bytes())
        vm.run(max_steps=100000)
        assert 42 in vm.registers

    def test_sp_preserved_across_multiplication(self):
        """Regression: mul/div must never overwrite R12 (sp)."""
        from skylang.clay.vm.isa import R12

        expr = BinaryExpr(left=LiteralExpr(6), op="*", right=LiteralExpr(7))
        program = Program(
            systems=[System(name="sys1", contracts=[Contract(name="main", body=[LetStatement(binding="res", value=expr)])])]
        )
        bytecode = compile_to_bytecode(program)
        # No instruction should write R12 as rd except prologue/epilogue SUB/ADD_IMM/moves on SP.
        # Multiplication lowering itself must not use R12 as a loop counter destination
        # beyond the is_neg stack save/restore pairs (SUB_IMM/ADD_IMM by 8 only).
        suspicious = []
        for inst in bytecode.instructions:
            if inst.rd == R12 and inst.opcode.name in {"ADD", "SUB", "LOAD_IMM", "LOAD"}:
                suspicious.append(inst)
        assert not suspicious, f"SP-corrupting instructions in mul lowering: {suspicious}"
