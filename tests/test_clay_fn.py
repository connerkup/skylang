"""Clay / fn host surface tests (bootstrap Stage B)."""

from __future__ import annotations

from skylang.clay.backend.bytecode_compiler import compile_to_bytecode
from skylang.loom.parser import parse_clay
from skylang.clay.vm import VirtualMachine


def _run_clay(src: str) -> VirtualMachine:
    clay = parse_clay(src)
    bc = compile_to_bytecode(clay)
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    vm.run()
    return vm


def test_parse_and_run_simple_fn():
    src = """
fn main() {
  let x = 40
  let y = 2
  return x + y
}
"""
    vm = _run_clay(src)
    assert 42 in set(vm.registers) | set(vm.stdout)


def test_multi_fn_call():
    src = """
fn add2(a: Int) {
  return a + 2
}
fn main() {
  return add2(40)
}
"""
    vm = _run_clay(src)
    assert 42 in set(vm.registers) | set(vm.stdout)


def test_recursive_fib():
    src = """
fn fib(n: Int) {
  return match n < 2 {
    1 => n,
    0 => fib(n - 1) + fib(n - 2)
  }
}
fn main() {
  return fib(7)
}
"""
    vm = _run_clay(src)
    assert 13 in set(vm.registers) | set(vm.stdout)


def test_adt_match_in_clay():
    src = """
type Expr = Num(v: Int) | Add(l: Expr, r: Expr)
fn eval(e: Expr) {
  return match e {
    Num(v) => v,
    Add(l, r) => eval(l) + eval(r)
  }
}
fn main() {
  return eval(Add(Num(20), Num(22)))
}
"""
    vm = _run_clay(src)
    assert 42 in set(vm.registers) | set(vm.stdout)
