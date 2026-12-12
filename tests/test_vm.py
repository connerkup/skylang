"""Unit tests for Language X 16-Register Virtual Machine (VM)."""

import pytest
from skylang.clay.vm import (
    VirtualMachine,
    VMError,
    Instruction,
    Opcode,
    SyscallCode,
    parse_register,
    encode_instruction,
    decode_instruction,
    to_signed_64,
    to_unsigned_64,
    R0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R11, R12, R13, R14, R15,
)


class TestISA:
    def test_opcode_enum_members(self):
        assert Opcode.LOAD == 0x01
        assert Opcode.STORE == 0x03
        assert Opcode.ADD == 0x10
        assert Opcode.SUB == 0x12
        assert Opcode.JUMP == 0x20
        assert Opcode.JEQ == 0x21
        assert Opcode.CALL == 0x30
        assert Opcode.RET == 0x31
        assert Opcode.SYSCALL == 0x7F

    def test_parse_register(self):
        assert parse_register("r0") == R0
        assert parse_register("R0") == R0
        assert parse_register("sp") == R12
        assert parse_register("fp") == R13
        assert parse_register("lr") == R14
        assert parse_register("pc") == R15
        assert parse_register("tmp0") == R5
        assert parse_register(7) == 7

        with pytest.raises(ValueError):
            parse_register("invalid_reg")
        with pytest.raises(ValueError):
            parse_register(16)

    def test_encode_decode_roundtrip_rr(self):
        inst = Instruction(Opcode.ADD, rd=R1, rs=R2, rt=R3)
        encoded = encode_instruction(inst)
        assert len(encoded) == 4

        decoded = decode_instruction(encoded)
        assert decoded.opcode == Opcode.ADD
        assert decoded.rd == R1
        assert decoded.rs == R2
        assert decoded.rt == R3
        assert not decoded.is_imm

    def test_encode_decode_roundtrip_ri(self):
        inst = Instruction(Opcode.ADD, rd=R1, rs=R2, imm=1234, is_imm=True)
        encoded = encode_instruction(inst)
        assert len(encoded) == 4

        decoded = decode_instruction(encoded)
        assert decoded.opcode == Opcode.ADD
        assert decoded.rd == R1
        assert decoded.rs == R2
        assert decoded.imm == 1234
        assert decoded.is_imm

    def test_encode_decode_negative_immediate(self):
        inst = Instruction(Opcode.SUB, rd=R5, rs=R6, imm=-50, is_imm=True)
        encoded = encode_instruction(inst)
        decoded = decode_instruction(encoded)

        assert decoded.opcode == Opcode.SUB
        assert decoded.rd == R5
        assert decoded.rs == R6
        assert decoded.imm == -50

    def test_encode_decode_roundtrip_load_store_imm_and_reg(self):
        # LOAD immediate offset
        load_imm = Instruction(Opcode.LOAD, rd=R1, rs=R2, imm=100, is_imm=True)
        assert decode_instruction(encode_instruction(load_imm)) == load_imm

        # LOAD register offset
        load_reg = Instruction(Opcode.LOAD, rd=R1, rs=R2, rt=R3, is_imm=False)
        assert decode_instruction(encode_instruction(load_reg)) == load_reg

        # STORE immediate offset
        store_imm = Instruction(Opcode.STORE, rd=R1, rs=R2, imm=100, is_imm=True)
        assert decode_instruction(encode_instruction(store_imm)) == store_imm

        # STORE register offset
        store_reg = Instruction(Opcode.STORE, rd=R1, rs=R2, rt=R3, is_imm=False)
        assert decode_instruction(encode_instruction(store_reg)) == store_reg

    def test_encode_decode_roundtrip_jeq(self):
        inst_jeq = Instruction(Opcode.JEQ, rs=R1, rt=R2, imm=10, is_imm=True)
        decoded = decode_instruction(encode_instruction(inst_jeq))
        assert decoded == inst_jeq
        assert decoded.rs == R1
        assert decoded.rt == R2
        assert decoded.imm == 10
        assert decoded.is_imm

    def test_encode_decode_roundtrip_jump_call_modes(self):
        # JUMP immediate
        jump_imm = Instruction(Opcode.JUMP, imm=10, is_imm=True)
        assert decode_instruction(encode_instruction(jump_imm)) == jump_imm

        # JUMP reg-indirect
        jump_reg = Instruction(Opcode.JUMP, rs=R5, is_imm=False)
        assert decode_instruction(encode_instruction(jump_reg)) == jump_reg

        # CALL immediate
        call_imm = Instruction(Opcode.CALL, imm=10, is_imm=True)
        assert decode_instruction(encode_instruction(call_imm)) == call_imm

        # CALL reg-indirect
        call_reg = Instruction(Opcode.CALL, rs=R5, is_imm=False)
        assert decode_instruction(encode_instruction(call_reg)) == call_reg

    def test_encode_decode_roundtrip_add_sub_syscall(self):
        add_reg = Instruction(Opcode.ADD, rd=R1, rs=R2, rt=R3, is_imm=False)
        assert decode_instruction(encode_instruction(add_reg)) == add_reg

        add_imm = Instruction(Opcode.ADD, rd=R1, rs=R2, imm=100, is_imm=True)
        decoded_add_imm = decode_instruction(encode_instruction(add_imm))
        assert decoded_add_imm.opcode == Opcode.ADD
        assert decoded_add_imm.rd == R1 and decoded_add_imm.rs == R2 and decoded_add_imm.imm == 100

        sub_reg = Instruction(Opcode.SUB, rd=R1, rs=R2, rt=R3, is_imm=False)
        assert decode_instruction(encode_instruction(sub_reg)) == sub_reg

        sub_imm = Instruction(Opcode.SUB, rd=R1, rs=R2, imm=100, is_imm=True)
        decoded_sub_imm = decode_instruction(encode_instruction(sub_imm))
        assert decoded_sub_imm.opcode == Opcode.SUB
        assert decoded_sub_imm.rd == R1 and decoded_sub_imm.rs == R2 and decoded_sub_imm.imm == 100

        sys_imm = Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT, is_imm=True)
        assert decode_instruction(encode_instruction(sys_imm)) == sys_imm

    def test_full_roundtrip_fidelity_all_opcodes(self):
        """Verify 100% round-trip fidelity (decode_instruction(encode_instruction(instr)) == instr)
        across all opcodes, with unsigned PC targets for JUMP/JEQ/CALL and signed immediates otherwise.
        """
        all_opcodes = list(Opcode)
        pc_opcodes = {Opcode.JUMP, Opcode.JEQ, Opcode.CALL}

        failures = []
        for opcode in all_opcodes:
            test_imms = [0, 4096, 65535] if opcode in pc_opcodes else [0, 4096, -1]
            for is_imm in [True, False]:
                for imm in test_imms:
                    for rs in range(16):
                        for rt in range(16):
                            for rd in [0, 1, 15]:
                                effective_is_imm = is_imm or opcode in (Opcode.LOAD_IMM, Opcode.ADD_IMM, Opcode.SUB_IMM)
                                test_rd = 0 if opcode == Opcode.JEQ else rd
                                test_rt = rt if (not effective_is_imm or opcode == Opcode.JEQ) else 0
                                test_imm = imm if effective_is_imm else 0

                                instr = Instruction(
                                    opcode=opcode,
                                    rd=test_rd,
                                    rs=rs,
                                    rt=test_rt,
                                    imm=test_imm,
                                    is_imm=effective_is_imm,
                                )
                                encoded = encode_instruction(instr)
                                decoded = decode_instruction(encoded)

                                if decoded != instr:
                                    failures.append((instr, decoded))

        assert not failures, f"Roundtrip failures ({len(failures)} total): {failures[:5]}"


class TestVMInstructions:
    @pytest.fixture
    def vm(self):
        return VirtualMachine()

    def test_load_imm(self, vm):
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=42),
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=-100),
        ]
        vm.load_program(insts)
        vm.run()

        assert vm.registers[R1] == 42
        assert vm.registers[R2] == -100

    def test_store_and_load_memory(self, vm):
        # Store 999 at memory address 100, then LOAD it into R2
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=999),
            Instruction(Opcode.LOAD_IMM, rd=R3, imm=100),
            Instruction(Opcode.STORE, rd=R3, rs=R1, imm=0, is_imm=True),
            Instruction(Opcode.LOAD, rd=R2, rs=R3, imm=0, is_imm=True),
        ]
        vm.load_program(insts)
        vm.run()

        assert vm.registers[R1] == 999
        assert vm.registers[R2] == 999
        assert vm.read_i64(100) == 999

    def test_add_and_sub(self, vm):
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=15),
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=25),
            Instruction(Opcode.ADD, rd=R3, rs=R1, rt=R2),
            Instruction(Opcode.SUB, rd=R4, rs=R3, imm=10, is_imm=True),
        ]
        vm.load_program(insts)
        vm.run()

        assert vm.registers[R3] == 40
        assert vm.registers[R4] == 30

    def test_jump(self, vm):
        # Program jumps over instructions 1 and 2 to instruction 3
        insts = [
            Instruction(Opcode.JUMP, imm=3, is_imm=True),
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=111),
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=222),
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=333),
        ]
        vm.load_program(insts)
        vm.run()

        assert vm.registers[R1] == 333

    def test_jeq(self, vm):
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=5),
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=5),
            Instruction(Opcode.LOAD_IMM, rd=R3, imm=9),
            Instruction(Opcode.JEQ, rs=R1, rt=R2, imm=5, is_imm=True),  # Should branch to inst 5
            Instruction(Opcode.LOAD_IMM, rd=R4, imm=100),               # Skipped
            Instruction(Opcode.LOAD_IMM, rd=R4, imm=200),               # Executed
            Instruction(Opcode.JEQ, rs=R1, rt=R3, imm=8, is_imm=True),  # Not taken (5 != 9)
            Instruction(Opcode.LOAD_IMM, rd=R5, imm=300),               # Executed
        ]
        vm.load_program(insts)
        vm.run()

        assert vm.registers[R4] == 200
        assert vm.registers[R5] == 300

    def test_call_and_ret(self, vm):
        # Main calls function at index 4, which computes R1 + R2 into R0, then returns
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=7),     # 0
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=8),     # 1
            Instruction(Opcode.CALL, imm=5, is_imm=True),    # 2 -> calls inst 5
            Instruction(Opcode.JUMP, imm=7, is_imm=True),    # 3 -> jump to end
            Instruction(Opcode.LOAD_IMM, rd=R0, imm=0),     # 4 -> unused
            Instruction(Opcode.ADD, rd=R0, rs=R1, rt=R2),   # 5 -> R0 = R1 + R2 = 15
            Instruction(Opcode.RET),                         # 6 -> returns to inst 3
            Instruction(Opcode.LOAD_IMM, rd=R5, imm=99),    # 7 -> end marker
        ]
        vm.load_program(insts)
        vm.run()

        assert vm.registers[R0] == 15
        assert vm.registers[R5] == 99

    def test_syscall_print_and_exit(self, vm):
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=12345),
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT),
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=0),
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT),
        ]
        vm.load_program(insts)
        vm.run()

        assert vm.stdout == [12345]
        assert vm.halted
        assert vm.exit_code == 0

    def test_syscall_assert_pass(self, vm):
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=1),
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ASSERT),
        ]
        vm.load_program(insts)
        vm.run()

        assert vm.registers[R0] == 1

    def test_syscall_assert_fail(self, vm):
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=0),
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=404),
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ASSERT),
        ]
        vm.load_program(insts)
        with pytest.raises(VMError, match="SYS_ASSERT failed with reject code 404"):
            vm.run()

    def test_syscall_alloc(self, vm):
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=64),
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ALLOC),
        ]
        vm.load_program(insts)
        vm.run()

        ptr = vm.registers[R0]
        assert ptr == VirtualMachine.DEFAULT_HEAP_START
        assert vm.heap_pointer == VirtualMachine.DEFAULT_HEAP_START + 64


class TestVMSystems:
    def test_loop_counter_program(self):
        # Program: sum = 0; for i = 1 to 5: sum += i
        # R1 = sum (0), R2 = i (1), R3 = limit (6), R4 = temp (1)
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=0),                      # 0: sum = 0
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=1),                      # 1: i = 1
            Instruction(Opcode.LOAD_IMM, rd=R3, imm=6),                      # 2: limit = 6
            # Loop header (inst 3)
            Instruction(Opcode.JEQ, rs=R2, rt=R3, imm=7, is_imm=True),       # 3: if i == 6 jump to end (7)
            Instruction(Opcode.ADD, rd=R1, rs=R1, rt=R2),                    # 4: sum += i
            Instruction(Opcode.ADD, rd=R2, rs=R2, imm=1, is_imm=True),       # 5: i += 1
            Instruction(Opcode.JUMP, imm=3, is_imm=True),                    # 6: jump to loop header (3)
            # End (inst 7)
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT),           # 7: halt
        ]
        vm = VirtualMachine()
        vm.load_program(insts)
        vm.run()

        assert vm.registers[R1] == 15  # 1 + 2 + 3 + 4 + 5 = 15

    def test_raw_bytecode_binary_execution(self):
        # Construct program, encode to raw bytes, load as binary payload
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R5, imm=50),
            Instruction(Opcode.LOAD_IMM, rd=R6, imm=25),
            Instruction(Opcode.SUB, rd=R7, rs=R5, rt=R6),
        ]
        bytecode = b"".join(encode_instruction(inst) for inst in insts)

        vm = VirtualMachine()
        vm.load_program(bytecode)
        vm.run()

        assert vm.registers[R7] == 25

    def test_binary_bytecode_execution_load_store_jeq_call(self):
        # Program with LOAD imm offset, STORE imm offset, JEQ, CALL, JUMP reg-indirect
        insts = [
            Instruction(Opcode.LOAD_IMM, rd=R1, imm=77),             # 0: R1 = 77
            Instruction(Opcode.LOAD_IMM, rd=R2, imm=200),            # 1: R2 = 200 (addr)
            Instruction(Opcode.STORE, rd=R2, rs=R1, imm=16, is_imm=True), # 2: mem[216] = 77
            Instruction(Opcode.LOAD, rd=R3, rs=R2, imm=16, is_imm=True),  # 3: R3 = mem[216] = 77
            Instruction(Opcode.LOAD_IMM, rd=R4, imm=77),             # 4: R4 = 77
            Instruction(Opcode.JEQ, rs=R3, rt=R4, imm=7, is_imm=True),    # 5: if R3 == R4 jump to 7
            Instruction(Opcode.LOAD_IMM, rd=R5, imm=999),             # 6: skipped
            Instruction(Opcode.CALL, imm=9, is_imm=True),             # 7: call 9
            Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT),   # 8: exit
            Instruction(Opcode.LOAD_IMM, rd=R6, imm=42),             # 9: R6 = 42
            Instruction(Opcode.RET),                                   # 10: return to 8
        ]
        bytecode = b"".join(encode_instruction(inst) for inst in insts)
        vm = VirtualMachine()
        vm.load_program(bytecode)
        vm.run()

        assert vm.registers[R3] == 77
        assert vm.registers[R5] == 0
        assert vm.registers[R6] == 42
        assert vm.halted

