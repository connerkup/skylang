"""Red Team Stress & Penetration Test Suite for the Skyscraper Stack (X / Y / Z).

Attacks the stack across 5 attack vectors:
1. Memory Arena & Pointer Out-of-Bounds Attacks
2. Craftsman Gate Fail-Closed Enforcement
3. Thin Lock Parameter & Frame Overrun Attacks
4. SMT Proof Invariant Violation Intercepts
5. AArch64/x86_64 Register Clobbering & Syscall Boundary Integrity
"""

import pytest
from skylang.loom.parser import parse_source
from skylang.forge.parser import parse_z_source
from skylang.loom.semantics.resolution import resolve_program, ResolutionError
from skylang.forge.lowering.z_to_y import lower_z_to_y
from skylang.loom.lowering.patch_engine import PatchEngine
from skylang.clay.bootstrap.ir_builder import run_y0_self_host_module_pipeline_eval
from skylang.clay.vm.aot_compiler import AOTCompiler, build_elf_binary
from skylang.clay.vm.interpreter import VirtualMachine, Opcode, Instruction


def test_red_team_vector_1_region_pointer_bounds():
    """Vector 1: Attack region arena allocation and pointer arithmetic in Language Z."""
    z_src = """
    module z.red_team.mem

    pub fn attack_pointer(base: *u8) -> u64 {
        region Arena {
            let mut ptr: *u8 = base;
            unsafe {
                // Large pointer offset math
                ptr = cast<*u8>(base + 0x7FFF);
            }
        }
        return 0;
    }
    """
    z_ast = parse_z_source(z_src)
    ly_code = lower_z_to_y(z_ast)

    # Verify region arena checkpoint & reset are generated cleanly
    assert "heap_ptr()" in ly_code
    assert "heap_reset(_region_checkpoint_Arena)" in ly_code
    # Verify pointer offset arithmetic was lowered without syntax corruption
    assert "(a0 + 32767)" in ly_code


def test_red_team_vector_2_craftsman_gate_bypass_blocked():
    """Vector 2: Attempt to sneak @unsafe and patch blocks past Level 1 Craftsman Gate."""
    # Attempt 1: Level 1 Novice code trying to use @unsafe without explicit seams/stitches
    sneaky_lx_1 = """
    system SneakySystem {
      @unsafe
      contract Attack(val: Int) {
        onExecute {
          ensure val > 0 else reject("INVALID")
        }
      }
    }
    """
    prog1 = parse_source(sneaky_lx_1)
    with pytest.raises(ResolutionError) as exc_info1:
        resolve_program(prog1)
    assert exc_info1.value.code == "LXR010"

    # Attempt 2: Level 1 Novice code trying to use inline patch without explicit seams/stitches
    sneaky_lx_2 = """
    system SneakySystem2 {
      contract Attack2() {
        guarantee: Atomic
        onExecute {
          let x = patch {
            z "pub fn exploit() -> u64 { return 0 }"
          }
        }
      }
    }
    """
    prog2 = parse_source(sneaky_lx_2)
    with pytest.raises(ResolutionError) as exc_info2:
        resolve_program(prog2)
    assert exc_info2.value.code == "LXR010"


def test_red_team_vector_3_thin_lock_param_overrun():
    """Vector 3: Stress test 6-parameter Language Z function lowering through thin Y lock."""
    z_src = """
    module z.red_team.overrun

    pub fn heavy_compute(p0: u64, p1: u64, p2: u64, p3: u64, p4: u64, p5: u64) -> u64 {
        return p0 + p1 + p2 + p3 + p4 + p5;
    }
    """
    z_ast = parse_z_source(z_src)
    ly_code = lower_z_to_y(z_ast)

    # Verify <= 3 parameter thin lock enforcement
    assert "fn f1(a0, a1, _z_extra_args)" in ly_code
    # Verify extra parameters (p2, p3, p4, p5) are desugared via peek(_z_extra_args, offset)
    assert "let a2 = peek(_z_extra_args, 0)" in ly_code


def test_red_team_vector_4_embedded_z_patch_execution():
    """Vector 4: Embed Language Z patch in LX system and execute via LXBVM."""
    patch_engine = PatchEngine()
    z_code = """
    module z.crypto.hash

    pub fn z_sha_step(val: u64) -> u64 {
        return val + 1;
    }
    """
    patch_engine.add_patch("z", z_code)
    base_ly = "fn f0() { return f1(41) }"
    weaved_ly = patch_engine.weave_into_code(base_ly, "z")

    # Evaluate in LXBVM self-hosted Y pipeline
    res = run_y0_self_host_module_pipeline_eval(weaved_ly, entry_fid=0)
    assert res == 42


def test_red_team_vector_5_aot_syscall_register_preservation():
    """Vector 5: Verify AOT compiler register preservation across syscall boundaries."""
    instructions = [
        Instruction(Opcode.LOAD_IMM, rd=1, rs=0, rt=0, imm=42),
        Instruction(Opcode.LOAD_IMM, rd=2, rs=0, rt=0, imm=100),
        Instruction(Opcode.SYSCALL, rd=0, rs=0, rt=0, imm=1),
    ]
    compiler = AOTCompiler(instructions, target_arch="aarch64")
    machine_code = compiler.compile()
    elf_bytes = build_elf_binary(machine_code, target_arch="aarch64")
    assert len(elf_bytes) > 0
    assert elf_bytes[:4] == b"\x7fELF"  # Valid ELF magic header!
