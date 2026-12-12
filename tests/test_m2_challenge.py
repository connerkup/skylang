"""Empirical Challenge Test Suite for Milestone 2: 16-Register VM Interpreter.

Tests:
1. Multi-instruction complex programs (Recursive Fibonacci & Factorial using CALL/RET and 16 registers).
2. Deep recursion and stack depth to verify memory/stack overflow/underflow handling.
3. Complex arithmetic sequences and signed 64-bit integer wraparound behavior under ADD and SUB.
4. Binary bytecode roundtrip execution and immediate range limits.
"""

import pytest
from skylang.clay.vm import (
    VirtualMachine,
    VMError,
    Instruction,
    Opcode,
    SyscallCode,
    encode_instruction,
    decode_instruction,
    to_signed_64,
    to_unsigned_64,
    R0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R11, R12, R13, R14, R15,
)

INT64_MAX = 9223372036854775807
INT64_MIN = -9223372036854775808


class TestComplexRecursivePrograms:
    """Test 1: Multi-instruction complex recursive assembly programs using CALL/RET and 16 registers."""

    def build_fib_program_fixed(self) -> list[Instruction]:
        return [
            # Entry setup (0..5):
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),        # 0: r0 = 0 (const 0 for JEQ)
            Instruction(Opcode.LOAD_IMM, rd=R6, imm=0, is_imm=True),        # 1: r6 = 0 (offset 0)
            Instruction(Opcode.LOAD_IMM, rd=R8, imm=8, is_imm=True),        # 2: r8 = 8 (offset 8)
            Instruction(Opcode.CALL, imm=6, is_imm=True),                  # 3: call fib_rec (inst 6)
            Instruction(Opcode.ADD, rd=R1, rs=R0, imm=0, is_imm=True),     # 4: r1 = r0
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True), # 5: exit
            
            # fib_rec (inst 6):
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),                # 6: r0 = 0
            Instruction(Opcode.JEQ, rs=R1, rt=R0, imm=23, is_imm=True),            # 7: if n == 0 goto base_0 (23)
            Instruction(Opcode.SUB_IMM, rd=R5, rs=R1, imm=1, is_imm=True),        # 8: r5 = n - 1
            Instruction(Opcode.JEQ, rs=R5, rt=R0, imm=25, is_imm=True),            # 9: if n - 1 == 0 goto base_1 (25)
            
            # Recursive case (n >= 2):
            Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8, is_imm=True),       # 10: sp -= 8
            Instruction(Opcode.STORE, rd=R12, rs=R1, rt=R6),                       # 11: [sp + r6] = n (offset 0)
            Instruction(Opcode.SUB_IMM, rd=R1, rs=R1, imm=1, is_imm=True),         # 12: n -= 1
            Instruction(Opcode.CALL, imm=6, is_imm=True),                          # 13: call fib_rec (r0 = fib(n-1))
            Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8, is_imm=True),       # 14: sp -= 8
            Instruction(Opcode.STORE, rd=R12, rs=R0, rt=R6),                       # 15: [sp + r6] = fib(n-1) (offset 0)
            Instruction(Opcode.LOAD, rd=R1, rs=R12, rt=R8),                        # 16: r1 = original n from [sp + r8] (offset 8)
            Instruction(Opcode.SUB_IMM, rd=R1, rs=R1, imm=2, is_imm=True),         # 17: r1 = n - 2
            Instruction(Opcode.CALL, imm=6, is_imm=True),                          # 18: call fib_rec (r0 = fib(n-2))
            Instruction(Opcode.LOAD, rd=R5, rs=R12, rt=R6),                        # 19: r5 = saved fib(n-1) from [sp + r6]
            Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=16, is_imm=True),       # 20: pop 16 bytes (sp at ret_addr)
            Instruction(Opcode.ADD, rd=R0, rs=R0, rt=R5),                          # 21: r0 = fib(n-2) + fib(n-1)
            Instruction(Opcode.RET),                                               # 22: return
            
            # Base case 0 (inst 23 & 24):
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),                # 23: return 0
            Instruction(Opcode.RET),                                               # 24
            
            # Base case 1 (inst 25 & 26):
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=1, is_imm=True),                # 25: return 1
            Instruction(Opcode.RET),                                               # 26
        ]

    def build_fact_program_fixed(self) -> list[Instruction]:
        return [
            # Entry (0..4):
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),        # 0: r0 = 0
            Instruction(Opcode.LOAD_IMM, rd=R6, imm=0, is_imm=True),        # 1: r6 = 0
            Instruction(Opcode.CALL, imm=5, is_imm=True),                  # 2: call fact (inst 5)
            Instruction(Opcode.ADD, rd=R1, rs=R0, imm=0, is_imm=True),     # 3: r1 = r0
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True), # 4: exit
            
            # fact (inst 5):
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),                # 5: r0 = 0
            Instruction(Opcode.JEQ, rs=R1, rt=R0, imm=18, is_imm=True),            # 6: if n == 0 goto base_1 (18)
            Instruction(Opcode.SUB_IMM, rd=R5, rs=R1, imm=1, is_imm=True),        # 7: r5 = n - 1
            Instruction(Opcode.JEQ, rs=R5, rt=R0, imm=18, is_imm=True),            # 8: if n == 1 goto base_1 (18)
            
            # Recursive case (n >= 2):
            Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8, is_imm=True),       # 9: sp -= 8
            Instruction(Opcode.STORE, rd=R12, rs=R1, rt=R6),                       # 10: [sp + r6] = n
            Instruction(Opcode.SUB_IMM, rd=R1, rs=R1, imm=1, is_imm=True),         # 11: n -= 1
            Instruction(Opcode.CALL, imm=5, is_imm=True),                          # 12: call fact (r0 = fact(n-1))
            Instruction(Opcode.LOAD, rd=R8, rs=R12, rt=R6),                        # 13: r8 = original n from [sp + r6]
            Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=8, is_imm=True),        # 14: sp += 8 (pop n)
            Instruction(Opcode.ADD, rd=R9, rs=R0, imm=0, is_imm=True),             # 15: r9 = fact(n-1)
            Instruction(Opcode.CALL, imm=20, is_imm=True),                         # 16: call mul(r8, r9) -> r0
            Instruction(Opcode.RET),                                               # 17: return
            
            # base_1 (inst 18 & 19):
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=1, is_imm=True),                # 18: r0 = 1
            Instruction(Opcode.RET),                                               # 19
            
            # mul subroutine (inst 20): inputs r8 (a), r9 (b), returns r0 = a * b
            Instruction(Opcode.LOAD_IMM, rd=R4, imm=0, is_imm=True),                # 20: r4 = 0 (accumulator)
            Instruction(Opcode.LOAD_IMM, rd=R10, imm=0, is_imm=True),               # 21: r10 = 0 (counter)
            # mul_loop (inst 22):
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=0, is_imm=True),                # 22: r0 = 0 (zero register for JEQ)
            Instruction(Opcode.SUB, rd=R5, rs=R10, rt=R9),                         # 23: r5 = counter - b
            Instruction(Opcode.JEQ, rs=R5, rt=R0, imm=28, is_imm=True),            # 24: if counter == b (r5 == 0) goto end (28)
            Instruction(Opcode.ADD, rd=R4, rs=R4, rt=R8),                          # 25: r4 += a
            Instruction(Opcode.ADD_IMM, rd=R10, rs=R10, imm=1, is_imm=True),       # 26: counter += 1
            Instruction(Opcode.JUMP, imm=22, is_imm=True),                         # 27: jump to 22
            # mul end (inst 28):
            Instruction(Opcode.ADD, rd=R0, rs=R4, imm=0, is_imm=True),             # 28: r0 = r4 (result)
            Instruction(Opcode.RET),                                               # 29: return
        ]

    @pytest.mark.parametrize("n, expected", [
        (0, 0),
        (1, 1),
        (5, 5),
        (7, 13),
        (10, 55),
    ])
    def test_recursive_fibonacci(self, n, expected):
        vm = VirtualMachine()
        vm.load_program(self.build_fib_program_fixed())
        vm.registers[R1] = n
        vm.run(max_steps=100000)
        assert vm.registers[R0] == expected

    @pytest.mark.parametrize("n, expected", [
        (0, 1),
        (1, 1),
        (5, 120),
        (6, 720),
    ])
    def test_recursive_factorial(self, n, expected):
        vm = VirtualMachine()
        vm.load_program(self.build_fact_program_fixed())
        vm.registers[R1] = n
        vm.run(max_steps=500000)
        assert vm.registers[R0] == expected

    def test_binary_bytecode_execution_fibonacci(self):
        """Verify that Fibonacci program serialized to 32-bit binary bytecode executes identically."""
        ast_prog = self.build_fib_program_fixed()
        binary_bytecode = b"".join(encode_instruction(inst) for inst in ast_prog)
        
        vm = VirtualMachine()
        vm.load_program(binary_bytecode)
        vm.registers[R1] = 6  # fib(6) = 8
        vm.run(max_steps=100000)
        assert vm.registers[R0] == 8

    def test_binary_bytecode_execution_factorial(self):
        """Verify that Factorial program serialized to 32-bit binary bytecode executes identically."""
        ast_prog = self.build_fact_program_fixed()
        binary_bytecode = b"".join(encode_instruction(inst) for inst in ast_prog)
        
        vm = VirtualMachine()
        vm.load_program(binary_bytecode)
        vm.registers[R1] = 5  # fact(5) = 120
        vm.run(max_steps=500000)
        assert vm.registers[R0] == 120

    def test_all_16_registers_active_use(self):
        """Verify initialization and computation using all general and special registers.
        
        Registers r0..r11 are used for computation.
        Registers r12 (SP), r13 (FP), r14 (LR), r15 (PC) are validated for their control roles.
        """
        insts = []
        # Populate general registers r0..r11
        for i in range(12):
            insts.append(Instruction(Opcode.LOAD_IMM, rd=i, imm=(i + 1) * 10, is_imm=True))
        # Accumulate r1..r11 into r0
        for i in range(1, 12):
            insts.append(Instruction(Opcode.ADD, rd=R0, rs=R0, rt=i))
            
        vm = VirtualMachine()
        vm.load_program(insts)
        vm.run()
        
        expected_sum = sum((i + 1) * 10 for i in range(12))
        assert vm.registers[R0] == expected_sum
        assert vm.registers[R12] == VirtualMachine.DEFAULT_STACK_TOP
        assert vm.registers[R13] == VirtualMachine.DEFAULT_STACK_TOP
        assert vm.registers[R15] == len(insts)


class TestStackDepthAndRecursion:
    """Test 2: Deep recursion and stack depth to verify memory/stack overflow handling."""

    def test_pure_infinite_recursion_stack_overflow(self):
        """Infinite CALL recursion triggers stack overflow VMError when SP < 0."""
        insts = [
            Instruction(Opcode.CALL, imm=0, is_imm=True)
        ]
        vm = VirtualMachine(memory_size=65536)
        vm.load_program(insts)
        
        with pytest.raises(VMError, match="Stack overflow during CALL"):
            vm.run(max_steps=100000)

    def test_stack_underflow_on_unmatched_ret(self):
        """RET with empty stack triggers stack underflow VMError when SP + 8 > memory_size."""
        insts = [
            Instruction(Opcode.RET)
        ]
        vm = VirtualMachine(memory_size=65536)
        vm.load_program(insts)
        vm.registers[R12] = 65528  # SP near memory top
        
        # Step 1: RET pops at 65528, SP becomes 65536
        vm.step()
        assert vm.registers[R12] == 65536
        
        # Step 2: RET pops at 65536 -> 65544 > 65536
        with pytest.raises(VMError, match="Stack underflow during RET"):
            vm.step()

    def test_max_steps_prevention(self):
        """Execution halts with VMError when step count exceeds max_steps limit."""
        insts = [
            Instruction(Opcode.JUMP, imm=0, is_imm=True)
        ]
        vm = VirtualMachine()
        vm.load_program(insts)
        
        with pytest.raises(VMError, match="Execution exceeded maximum step limit"):
            vm.run(max_steps=500)


class TestSigned64BitArithmeticWraparound:
    """Test 3: Complex arithmetic sequences and signed 64-bit integer wraparound under ADD and SUB."""

    def test_add_imm_int64_max_overflow(self):
        """INT64_MAX + 1 wraps to INT64_MIN (-2^63)."""
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=INT64_MAX, is_imm=True),
            Instruction(Opcode.ADD_IMM, rd=R2, rs=R1, imm=1, is_imm=True),
        ]
        vm = VirtualMachine()
        vm.load_program(insts)
        vm.run()
        
        assert vm.registers[R2] == INT64_MIN

    def test_sub_imm_int64_min_underflow(self):
        """INT64_MIN - 1 wraps to INT64_MAX (2^63 - 1)."""
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=INT64_MIN, is_imm=True),
            Instruction(Opcode.SUB_IMM, rd=R2, rs=R1, imm=1, is_imm=True),
        ]
        vm = VirtualMachine()
        vm.load_program(insts)
        vm.run()
        
        assert vm.registers[R2] == INT64_MAX

    def test_add_register_register_overflow(self):
        """INT64_MAX + INT64_MAX wraps to -2."""
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=INT64_MAX, is_imm=True),
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=INT64_MAX, is_imm=True),
            Instruction(Opcode.ADD, rd=R3, rs=R1, rt=R2),
        ]
        vm = VirtualMachine()
        vm.load_program(insts)
        vm.run()
        
        expected = to_signed_64(INT64_MAX + INT64_MAX)
        assert expected == -2
        assert vm.registers[R3] == -2

    def test_sub_register_register_underflow(self):
        """INT64_MIN - INT64_MAX wraps to 1."""
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=INT64_MIN, is_imm=True),
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=INT64_MAX, is_imm=True),
            Instruction(Opcode.SUB, rd=R3, rs=R1, rt=R2),
        ]
        vm = VirtualMachine()
        vm.load_program(insts)
        vm.run()
        
        expected = to_signed_64(INT64_MIN - INT64_MAX)
        assert expected == 1
        assert vm.registers[R3] == 1

    def test_memory_store_load_wrapped_int64(self):
        """Verify little-endian 64-bit memory roundtrip of wrapped signed int64 values."""
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=INT64_MAX, is_imm=True),
            Instruction(Opcode.ADD_IMM, rd=R1, rs=R1, imm=1, is_imm=True),  # r1 = INT64_MIN
            Instruction(Opcode.LOAD_IMM, rd=R3, imm=400, is_imm=True),        # addr = 400
            Instruction(Opcode.LOAD_IMM, rd=R5, imm=0, is_imm=True),          # offset = 0
            Instruction(Opcode.STORE, rd=R3, rs=R1, rt=R5),                 # store r1 at 400
            Instruction(Opcode.LOAD, rd=R4, rs=R3, rt=R5),                  # load r4 from 400
        ]
        vm = VirtualMachine()
        vm.load_program(insts)
        vm.run()
        
        assert vm.registers[R4] == INT64_MIN

    def test_complex_alternating_arithmetic_chain(self):
        """Complex sequence of ADD/SUB across signed 64-bit boundaries."""
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=INT64_MAX, is_imm=True),
            Instruction(Opcode.ADD, rd=R1, rs=R1, rt=R1),                          # INT64_MAX * 2 -> -2
            Instruction(Opcode.SUB_IMM, rd=R1, rs=R1, imm=INT64_MAX, is_imm=True), # -2 - INT64_MAX -> INT64_MAX
            Instruction(Opcode.ADD_IMM, rd=R1, rs=R1, imm=10, is_imm=True),        # INT64_MAX + 10 -> INT64_MIN + 9
        ]
        vm = VirtualMachine()
        vm.load_program(insts)
        vm.run()
        
        step1 = to_signed_64(INT64_MAX + INT64_MAX) # -2
        step2 = to_signed_64(step1 - INT64_MAX)       # INT64_MAX
        step3 = to_signed_64(step2 + 10)              # INT64_MIN + 9
        
        assert vm.registers[R1] == step3
