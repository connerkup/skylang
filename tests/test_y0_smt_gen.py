"""Unit tests for the self-hosted SMT-LIB v2 query generator in Language Y."""

from pathlib import Path
from skylang.clay.bootstrap.ir_builder import (
    parse_clay,
    compile_to_bytecode,
)
from skylang.clay.vm.interpreter import VirtualMachine

ROOT = Path(__file__).resolve().parents[1]
SMT_GEN_PATH = ROOT / "bootstrap" / "y0" / "y0_smt_gen.ly"


def test_y0_smt_generator_executes_in_vm():
    """Verify that y0_smt_gen.ly compiles, runs inside VM, and emits valid SMT-LIB v2 queries."""
    smt_gen_src = SMT_GEN_PATH.read_text(encoding="utf-8")

    driver_src = (
        smt_gen_src
        + """

fn main() {
  // Construct AST representing: (assert (< v1 42))
  let expr_v1 = Var(1)
  let expr_42 = Num(42)
  let constraint = Lt(expr_v1, expr_42)
  
  // Output SMT-LIB v2 declarations
  let _d = print_smt_declare_const(1)
  let _a = print_smt_assert(constraint)
  let _c = print_smt_check_sat_and_proof()
  return 0
}
"""
    )

    # Parse and compile the clay code
    clay = parse_clay(driver_src)
    bc = compile_to_bytecode(clay)

    # Load and run the bytecode on the VM
    vm = VirtualMachine()
    vm.load_program(bc.to_bytes())
    vm.run(max_steps=10000)

    # Decode printed stdout character codes back to text
    output_text = "".join(chr(val) for val in vm.stdout)

    expected_query = (
        "(declare-const v1 Int)\n"
        "(assert (< v1 42))\n"
        "(check-sat)\n"
        "(get-proof)\n"
    )

    assert output_text == expected_query
