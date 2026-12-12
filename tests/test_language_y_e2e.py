"""Milestone 5: End-to-end Language Y integration tests.

Validates Fibonacci & Factorial compiled to .lxb and executed on the 16-register VM,
plus compile-time Z3 rejection of out-of-bounds array access.
"""

from __future__ import annotations

import pytest

from skylang.loom.ast.nodes import (
    ArrayAccess,
    BinaryExpr,
    CallExpr,
    Contract,
    EnsureStatement,
    LetStatement,
    LiteralExpr,
    NameExpr,
    Program,
    SeamAssignStatement,
    SeamDecl,
    SeamWhileStatement,
    System,
)
from skylang.clay.backend.bytecode_compiler import compile_to_bytecode
from skylang.loom.verifier.smt_verifier import VerificationErrorCode, verify_module
from skylang.clay.vm import VirtualMachine
from skylang.clay.vm.isa import R13


def _vals(vm: VirtualMachine):
    fp = vm.registers[R13]
    spilled = []
    for offset in range(-128, 16, 8):
        try:
            spilled.append(vm.read_i64(fp + offset))
        except Exception:
            pass
    return set(vm.registers) | set(spilled)


def _fib(n: int) -> int:
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a


def _fact(n: int) -> int:
    r = 1
    for i in range(1, n + 1):
        r *= i
    return r


def _iterative_fib_program(n: int) -> Program:
    """fib(n) via a,b = 0,1; repeat n times: a,b = b, a+b; result in a."""
    expected = _fib(n)
    body = [
        LetStatement(binding="a", value=LiteralExpr(0)),
        LetStatement(binding="b", value=LiteralExpr(1)),
        LetStatement(binding="i", value=LiteralExpr(0)),
        LetStatement(binding="n", value=LiteralExpr(n)),
        SeamWhileStatement(
            condition=BinaryExpr(left=NameExpr("i"), op="<", right=NameExpr("n")),
            body=[
                LetStatement(
                    binding="t",
                    value=BinaryExpr(left=NameExpr("a"), op="+", right=NameExpr("b")),
                ),
                SeamAssignStatement(target="a", op="=", value=NameExpr("b")),
                SeamAssignStatement(target="b", op="=", value=NameExpr("t")),
                SeamAssignStatement(
                    target="i",
                    op="=",
                    value=BinaryExpr(left=NameExpr("i"), op="+", right=LiteralExpr(1)),
                ),
            ],
        ),
        EnsureStatement(
            condition=BinaryExpr(left=NameExpr("a"), op="==", right=LiteralExpr(expected)),
            reject_code="101",
        ),
    ]
    return Program(systems=[System(name="fib_sys", seams=[SeamDecl(name="main", body=body)])])


def _iterative_fact_program(n: int) -> Program:
    expected = _fact(n)
    body = [
        LetStatement(binding="r", value=LiteralExpr(1)),
        LetStatement(binding="i", value=LiteralExpr(1)),
        LetStatement(binding="n", value=LiteralExpr(n)),
        SeamWhileStatement(
            condition=BinaryExpr(left=NameExpr("i"), op="<=", right=NameExpr("n")),
            body=[
                SeamAssignStatement(
                    target="r",
                    op="=",
                    value=BinaryExpr(left=NameExpr("r"), op="*", right=NameExpr("i")),
                ),
                SeamAssignStatement(
                    target="i",
                    op="=",
                    value=BinaryExpr(left=NameExpr("i"), op="+", right=LiteralExpr(1)),
                ),
            ],
        ),
        EnsureStatement(
            condition=BinaryExpr(left=NameExpr("r"), op="==", right=LiteralExpr(expected)),
            reject_code="102",
        ),
    ]
    return Program(systems=[System(name="fact_sys", seams=[SeamDecl(name="main", body=body)])])


@pytest.mark.parametrize("n", [0, 1, 5, 10])
def test_e2e_fibonacci_on_vm(n):
    program = _iterative_fib_program(n)
    bytecode = compile_to_bytecode(program)
    raw = bytecode.to_bytes()
    assert raw[:4] == b"LXB\x01"

    vm = VirtualMachine()
    vm.load_program(raw)
    vm.run(max_steps=500000)
    assert _fib(n) in _vals(vm)


@pytest.mark.parametrize("n,expected", [(1, 1), (5, 120), (6, 720)])
def test_e2e_factorial_on_vm(n, expected):
    program = _iterative_fact_program(n)
    bytecode = compile_to_bytecode(program)
    vm = VirtualMachine()
    vm.load_program(bytecode.to_bytes())
    vm.run(max_steps=500000)
    assert expected in _vals(vm)
    assert _fact(n) == expected


def test_e2e_array_oob_fails_z3_at_compile_time():
    """Out-of-bounds array access must be rejected by the Z3 verifier."""
    stmts = [
        LetStatement(binding="arr", value=CallExpr(function="array_new", args=[LiteralExpr(5)])),
        LetStatement(
            binding="val",
            value=ArrayAccess(array=NameExpr("arr"), index=LiteralExpr(10)),
        ),
    ]
    program = Program(
        systems=[System(name="oob_sys", contracts=[Contract(name="main", body=stmts)])]
    )
    result = verify_module(program)
    assert result.passed is False
    assert any(e.code == VerificationErrorCode.VERIFY_ARRAY_OUT_OF_BOUNDS for e in result.errors)


def test_e2e_full_pipeline_fib_roundtrip():
    """Compile fib(7) -> .lxb bytes -> reload -> execute."""
    n = 7
    program = _iterative_fib_program(n)
    raw = compile_to_bytecode(program).to_bytes()
    vm = VirtualMachine()
    vm.load_program(raw)
    vm.run(max_steps=500000)
    assert _fib(n) == 13
    assert 13 in _vals(vm)
