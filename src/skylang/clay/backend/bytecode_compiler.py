"""Bytecode Compiler for Language X / Language Y.

Compiles Language Y AST into custom 16-register VM bytecode instructions
and serializes to/from the .lxb binary file format.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import struct
from typing import Dict, List, Optional, Set, Tuple, Union, Any

from skylang.loom.ast.nodes import (
    ADTDecl,
    ArrayAccess,
    AssignmentStatement,
    BinaryExpr,
    CallExpr,
    ClayProgram,
    ConstructorPattern,
    ConstructStatement,
    Contract,
    EnsureStatement,
    Entity,
    ExprStatement,
    Expression,
    Field,
    FieldExpr,
    FnDecl,
    InvokeStatement,
    LetStatement,
    LiteralExpr,
    LiteralPattern,
    LookupStatement,
    MatchArm,
    MatchExpr,
    NameExpr,
    Param,
    Pattern,
    Program,
    SaveStatement,
    SeamAssignStatement,
    SeamDecl,
    SeamEnsureStatement,
    SeamStatement,
    SeamWhileStatement,
    Statement,
    System,
    VariantDef,
    VarPattern,
    WildcardPattern,
)
from skylang.clay.vm.isa import (
    Instruction,
    Opcode,
    SyscallCode,
    R0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R11, R12, R13, R14, R15,
    encode_instruction,
    decode_instruction,
)


@dataclass
class Bytecode:
    """Dataclass representing compiled 16-register VM bytecode program."""

    instructions: List[Instruction]
    entry_point: int = 0
    static_data: bytes = b""

    def to_bytes(self) -> bytes:
        """Serialize bytecode into 20-byte header LXB\\x01 format and instruction stream."""
        header = struct.pack(
            ">4sHHIII",
            b"LXB\x01",
            1,  # version
            0,  # flags
            len(self.instructions),
            self.entry_point,
            len(self.static_data),
        )
        inst_bytes = b"".join(encode_instruction(inst) for inst in self.instructions)
        return header + inst_bytes + self.static_data

    @classmethod
    def from_bytes(cls, data: bytes) -> Bytecode:
        """Deserialize bytecode from 20-byte header LXB\\x01 format binary payload."""
        if len(data) < 20 or data[:4] != b"LXB\x01":
            raise ValueError("Invalid .lxb binary file header")
        magic, ver, flags, num_insts, entry_pc, data_size = struct.unpack(">4sHHIII", data[:20])
        inst_len = num_insts * 4
        if len(data) < 20 + inst_len + data_size:
            raise ValueError("Truncated .lxb data payload")
        inst_payload = data[20 : 20 + inst_len]
        static_data = data[20 + inst_len : 20 + inst_len + data_size]
        insts = [
            decode_instruction(inst_payload[i : i + 4])
            for i in range(0, len(inst_payload), 4)
        ]
        return cls(instructions=insts, entry_point=entry_pc, static_data=static_data)


@dataclass(frozen=True)
class Label:
    """Symbolic label placeholder for jump target resolution."""

    name: str


TEMP_REGS = [R5, R6, R7, R8, R9, R10]


class RegisterManager:
    """Manages expression temps in r5..r10; named locals always live in FP stack slots.

    Keeping locals in memory (not registers) avoids stale-register bugs across loop
    back-edges when later expressions force spills.
    """

    def __init__(self, compiler: BytecodeCompiler):
        self.compiler = compiler
        self.var_locations: Dict[str, int] = {}  # var_name -> negative stack slot offset
        self.reg_to_var: Dict[int, str] = {}  # retained for spill-test compatibility (always empty for locals)
        self.active_temps: Set[int] = set()
        self.current_fp_offset: int = -8

    def ensure_var_slot(self, var_name: str) -> int:
        """Allocate a frame slot for var_name if needed; return negative FP offset.

        Stack pointer growth is done once via ``reserve_frame`` so slots remain
        valid even when match-arm bindings are skipped at runtime.
        """
        if var_name not in self.var_locations:
            slot = self.current_fp_offset
            self.current_fp_offset -= 8
            self.var_locations[var_name] = slot
        return self.var_locations[var_name]

    def reserve_frame(self):
        """Grow SP to cover every assigned local slot."""
        n = len(self.var_locations)
        if not n:
            return
        bytes_needed = 8 * n
        min_off = min(self.var_locations.values())
        # LOAD/STORE/SUB_IMM immediates are signed 16-bit; past this, offsets wrap.
        if bytes_needed > 32767 or min_off < -32768:
            raise RuntimeError(
                f"Frame too large for 16-bit immediates: {n} locals "
                f"(bytes={bytes_needed}, min_fp_off={min_off})"
            )
        self.compiler.emit(
            Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=bytes_needed)
        )

    def alloc_temp_reg(self, var_name: Optional[str] = None) -> int:
        """Allocate an expression temporary from r5..r10.

        If var_name is provided, allocate/ensure its stack slot and return a register
        loaded from that slot (caller may overwrite and should store back via
        store_var if binding).
        """
        if var_name is not None:
            slot = self.ensure_var_slot(var_name)
            r = self.alloc_temp_reg()
            self.compiler.emit(Instruction(Opcode.LOAD, rd=r, rs=R13, imm=slot, is_imm=True))
            return r

        occupied = set(self.active_temps)
        for r in TEMP_REGS:
            if r not in occupied:
                self.active_temps.add(r)
                return r

        raise RuntimeError(
            "Register allocation failed: too many live temporaries (max 6). "
            "Simplify expression lowering to free temps earlier."
        )

    def store_var(self, var_name: str, reg: int):
        """Write register value into the named local's stack slot."""
        slot = self.ensure_var_slot(var_name)
        self.compiler.emit(Instruction(Opcode.STORE, rd=R13, rs=reg, imm=slot, is_imm=True))

    def free_temp_reg(self, reg: int):
        """Release an intermediate expression temporary register."""
        if reg in TEMP_REGS:
            self.active_temps.discard(reg)

    def get_var_reg(self, var_name: str) -> int:
        """Load named local from its stack slot into a fresh temporary register."""
        slot = self.ensure_var_slot(var_name)
        r_dest = self.alloc_temp_reg()
        self.compiler.emit(Instruction(Opcode.LOAD, rd=r_dest, rs=R13, imm=slot, is_imm=True))
        return r_dest


class BytecodeCompiler:
    """AST to 16-register VM bytecode compiler."""

    def __init__(self):
        self.instructions: List[Instruction] = []
        self.label_map: Dict[str, int] = {}
        self.label_counter: int = 0
        self.static_data: bytearray = bytearray()
        self.reg_mgr = RegisterManager(self)
        self.adt_registry: Dict[str, Tuple[int, VariantDef]] = {}
        self._ctor_spill_depth: int = 0
        self._match_spill_depth: int = 0

    def new_label(self, prefix: str = "L") -> str:
        self.label_counter += 1
        return f"{prefix}_{self.label_counter}"

    def mark_label(self, name: str):
        self.label_map[name] = len(self.instructions)

    def emit(self, inst: Instruction):
        self.instructions.append(inst)

    def _emit_move(self, rd: int, rs: int):
        """Copy rs -> rd without assuming R0 is zero."""
        if rd != rs:
            self.emit(Instruction(Opcode.ADD_IMM, rd=rd, rs=rs, imm=0))


    def compile(self, ast: Any) -> Bytecode:
        """Compile AST node into Bytecode object."""
        self.instructions = []
        self.label_map = {}
        self.label_counter = 0
        self.static_data = bytearray()
        self.reg_mgr = RegisterManager(self)
        self.adt_registry = {}

        main_target = None
        if isinstance(ast, ClayProgram):
            main_target = ast.entry_name()
        elif isinstance(ast, Program):
            for sys in ast.systems:
                for c in sys.contracts:
                    if c.name == "main" or main_target is None:
                        main_target = c.name
                for s in sys.seams:
                    if s.name == "main" or main_target is None:
                        main_target = s.name
        elif isinstance(ast, (Contract, SeamDecl, FnDecl)):
            main_target = ast.name

        if main_target:
            self.emit(Instruction(Opcode.CALL, imm=Label(main_target), is_imm=True))
            self.emit(Instruction(Opcode.LOAD_IMM, rd=R1, imm=0))
            self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT))

        last_reg = self._lower_node(ast)
        if last_reg is not None and last_reg != R0:
            self.emit(Instruction(Opcode.ADD_IMM, rd=R0, rs=last_reg, imm=0))

        # Ensure program terminates with SYS_EXIT if not halted
        if not self.instructions or self.instructions[-1].opcode != Opcode.SYSCALL:
            self.emit(Instruction(Opcode.LOAD_IMM, rd=R1, imm=0))
            self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_EXIT))

        # Pass 2: Label resolution
        resolved_insts: List[Instruction] = []
        for inst in self.instructions:
            imm_val = inst.imm
            is_imm = inst.is_imm
            if isinstance(imm_val, Label):
                lbl_name = imm_val.name
                if lbl_name not in self.label_map:
                    raise ValueError(f"Unresolved label: {lbl_name}")
                imm_val = self.label_map[lbl_name]
                is_imm = True
            elif isinstance(imm_val, str) and imm_val in self.label_map:
                imm_val = self.label_map[imm_val]
                is_imm = True

            resolved_insts.append(
                Instruction(
                    opcode=inst.opcode,
                    rd=inst.rd,
                    rs=inst.rs,
                    rt=inst.rt,
                    imm=int(imm_val),
                    is_imm=is_imm,
                )
            )

        return Bytecode(instructions=resolved_insts, entry_point=0, static_data=bytes(self.static_data))

    def _lower_node(self, node: Any) -> int:
        """Recursively lower an AST node. Returns register index containing result."""
        if isinstance(node, ClayProgram):
            for adt in node.adts:
                self._lower_node(adt)
            res = R0
            for fn in node.functions:
                res = self._lower_node(fn)
            return res

        if isinstance(node, Program):
            res = R0
            for sys in node.systems:
                res = self._lower_node(sys)
            return res

        elif isinstance(node, System):
            res = R0
            for adt in node.adts:
                self._lower_node(adt)
            for contract in node.contracts:
                res = self._lower_node(contract)
            for seam in node.seams:
                res = self._lower_node(seam)
            return res

        elif isinstance(node, ADTDecl):
            for tag_idx, variant in enumerate(node.variants):
                self.adt_registry[variant.name] = (tag_idx, variant)
            return R0

        elif isinstance(node, (Contract, SeamDecl, FnDecl)):
            self.mark_label(node.name)
            self._emit_function_prologue()
            self.reg_mgr = RegisterManager(self)
            self._ctor_spill_depth = 0
            self._match_spill_depth = 0
            self._preassign_function_locals(node)
            self.reg_mgr.reserve_frame()
            res = R0
            for idx, param in enumerate(node.params[:4]):
                r_param = self.reg_mgr.alloc_temp_reg()
                self._emit_move(r_param, R1 + idx)
                self.reg_mgr.store_var(param.name, r_param)
                self.reg_mgr.free_temp_reg(r_param)
            for stmt in node.body:
                res = self._lower_node(stmt)
            if res is not None and res != R0:
                self._emit_move(R0, res)
            self._emit_function_epilogue()
            return R0

        # --- Statements ---
        elif isinstance(node, ExprStatement):
            return self._lower_node(node.expression)

        elif isinstance(node, LetStatement):
            r_val = self._lower_node(node.value)
            if r_val is None:
                r_val = R0
            self.reg_mgr.store_var(node.binding, r_val)
            self.reg_mgr.free_temp_reg(r_val)
            return r_val

        elif isinstance(node, (EnsureStatement, SeamEnsureStatement)):
            r_cond = self._lower_node(node.condition)
            code_num = 1
            if isinstance(node.reject_code, str):
                if node.reject_code.isdigit():
                    code_num = int(node.reject_code)
                else:
                    code_num = abs(hash(node.reject_code)) % 65535 + 1
            elif isinstance(node.reject_code, int):
                code_num = node.reject_code

            self.emit(Instruction(Opcode.LOAD_IMM, rd=R1, imm=0))
            self._emit_move(R1, r_cond)
            self.emit(Instruction(Opcode.LOAD_IMM, rd=R2, imm=code_num))
            self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ASSERT))
            self.reg_mgr.free_temp_reg(r_cond)
            return R0

        elif isinstance(node, SeamWhileStatement):
            lbl_start = self.new_label("while_start")
            lbl_end = self.new_label("while_end")
            self.mark_label(lbl_start)

            r_cond = self._lower_node(node.condition)
            self.emit(Instruction(Opcode.JEQ, rs=r_cond, rt=R0, imm=Label(lbl_end), is_imm=True))
            self.reg_mgr.free_temp_reg(r_cond)

            for stmt in node.body:
                self._lower_node(stmt)

            self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_start), is_imm=True))
            self.mark_label(lbl_end)
            return R0

        elif isinstance(node, (AssignmentStatement, SeamAssignStatement)):
            if isinstance(node.target, str):
                if node.op == "=":
                    r_val = self._lower_node(node.value)
                    self.reg_mgr.store_var(node.target, r_val)
                    self.reg_mgr.free_temp_reg(r_val)
                    return r_val

                # Read-modify-write for += / -=
                r_dest = self.reg_mgr.get_var_reg(node.target)
                r_val = self._lower_node(node.value)
                if node.op == "+=":
                    if (
                        isinstance(node.value, BinaryExpr)
                        and node.value.op == "+"
                        and isinstance(node.value.left, NameExpr)
                        and node.value.left.name == node.target
                    ):
                        self.reg_mgr.store_var(node.target, r_val)
                        self.reg_mgr.free_temp_reg(r_dest)
                        self.reg_mgr.free_temp_reg(r_val)
                        return r_val
                    self.emit(Instruction(Opcode.ADD, rd=r_dest, rs=r_dest, rt=r_val))
                elif node.op == "-=":
                    if (
                        isinstance(node.value, BinaryExpr)
                        and node.value.op == "-"
                        and isinstance(node.value.left, NameExpr)
                        and node.value.left.name == node.target
                    ):
                        self.reg_mgr.store_var(node.target, r_val)
                        self.reg_mgr.free_temp_reg(r_dest)
                        self.reg_mgr.free_temp_reg(r_val)
                        return r_val
                    self.emit(Instruction(Opcode.SUB, rd=r_dest, rs=r_dest, rt=r_val))
                self.reg_mgr.store_var(node.target, r_dest)
                self.reg_mgr.free_temp_reg(r_val)
                self.reg_mgr.free_temp_reg(r_dest)
                return r_dest
            elif isinstance(node.target, FieldExpr):
                r_val = self._lower_node(node.value)
                r_target = self._lower_node(node.target.target)
                offset = abs(hash(node.target.field)) % 128 * 8
                self.emit(Instruction(Opcode.STORE, rd=r_target, rs=r_val, imm=offset, is_imm=True))
                self.reg_mgr.free_temp_reg(r_val)
                self.reg_mgr.free_temp_reg(r_target)
                return r_val
            return R0

        elif isinstance(node, ConstructStatement):
            num_fields = len(node.fields)
            r_ptr = self.reg_mgr.alloc_temp_reg()
            if node.entity in self.adt_registry:
                tag_idx, _ = self.adt_registry[node.entity]
                alloc_bytes = 8 * (1 + num_fields)
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R1, imm=alloc_bytes))
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ALLOC))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R11, imm=0))
                self.emit(Instruction(Opcode.ADD, rd=r_ptr, rs=R0, rt=R11))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))

                self.emit(Instruction(Opcode.LOAD_IMM, rd=R11, imm=tag_idx))
                self.emit(Instruction(Opcode.STORE, rd=r_ptr, rs=R11, imm=0, is_imm=True))

                for f_idx, (f_name, f_expr) in enumerate(node.fields.items()):
                    r_fval = self._lower_node(f_expr)
                    self.emit(Instruction(Opcode.STORE, rd=r_ptr, rs=r_fval, imm=8 * (f_idx + 1), is_imm=True))
                    self.reg_mgr.free_temp_reg(r_fval)
            else:
                alloc_bytes = 8 * num_fields
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R1, imm=alloc_bytes))
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ALLOC))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R11, imm=0))
                self.emit(Instruction(Opcode.ADD, rd=r_ptr, rs=R0, rt=R11))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))

                for f_idx, (f_name, f_expr) in enumerate(node.fields.items()):
                    r_fval = self._lower_node(f_expr)
                    self.emit(Instruction(Opcode.STORE, rd=r_ptr, rs=r_fval, imm=f_idx * 8, is_imm=True))
                    self.reg_mgr.free_temp_reg(r_fval)
            self.reg_mgr.store_var(node.binding, r_ptr)
            self.reg_mgr.free_temp_reg(r_ptr)
            return r_ptr

        # --- Expressions ---
        elif isinstance(node, LiteralExpr):
            r_dest = self.reg_mgr.alloc_temp_reg()
            if isinstance(node.value, bool):
                self.emit(Instruction(Opcode.LOAD_IMM, rd=r_dest, imm=1 if node.value else 0))
            elif isinstance(node.value, (int, Decimal)):
                val = int(node.value)
                self.emit(Instruction(Opcode.LOAD_IMM, rd=r_dest, imm=val))
            elif isinstance(node.value, str):
                str_bytes = node.value.encode("utf-8") + b"\x00"
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R1, imm=len(str_bytes)))
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ALLOC))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R11, imm=0))
                self.emit(Instruction(Opcode.ADD, rd=r_dest, rs=R0, rt=R11))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))
            return r_dest

        elif isinstance(node, NameExpr):
            return self.reg_mgr.get_var_reg(node.name)

        elif isinstance(node, BinaryExpr):
            r_left = self._lower_node(node.left)
            r_right = self._lower_node(node.right)

            # Prevent mutating variable registers in place
            if r_left in self.reg_mgr.reg_to_var:
                r_tmp = self.reg_mgr.alloc_temp_reg()
                self.emit(Instruction(Opcode.ADD_IMM, rd=r_tmp, rs=r_left, imm=0))
                r_left = r_tmp

            op = node.op
            if op == "+":
                self.emit(Instruction(Opcode.ADD, rd=r_left, rs=r_left, rt=r_right))
            elif op == "-":
                self.emit(Instruction(Opcode.SUB, rd=r_left, rs=r_left, rt=r_right))
            elif op == "*":
                self._lower_multiplication(r_left, r_left, r_right)
            elif op in ("/", "%"):
                self._lower_division_or_modulo(r_left, r_left, r_right, is_mod=(op == "%"))
            elif op == "==":
                lbl_eq = self.new_label("eq")
                lbl_end = self.new_label("eq_end")
                self.emit(Instruction(Opcode.JEQ, rs=r_left, rt=r_right, imm=Label(lbl_eq), is_imm=True))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=r_left, imm=0))
                self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_end), is_imm=True))
                self.mark_label(lbl_eq)
                self.emit(Instruction(Opcode.LOAD_IMM, rd=r_left, imm=1))
                self.mark_label(lbl_end)
            elif op == "!=":
                lbl_ne = self.new_label("ne")
                lbl_end = self.new_label("ne_end")
                self.emit(Instruction(Opcode.JEQ, rs=r_left, rt=r_right, imm=Label(lbl_ne), is_imm=True))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=r_left, imm=1))
                self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_end), is_imm=True))
                self.mark_label(lbl_ne)
                self.emit(Instruction(Opcode.LOAD_IMM, rd=r_left, imm=0))
                self.mark_label(lbl_end)
            elif op == "<":
                self._lower_signed_lt(r_left, r_left, r_right)
            elif op == "<=":
                lbl_true = self.new_label("le_true")
                lbl_end = self.new_label("le_end")
                self.emit(Instruction(Opcode.JEQ, rs=r_left, rt=r_right, imm=Label(lbl_true), is_imm=True))
                self._lower_signed_lt(r_left, r_left, r_right)
                self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_end), is_imm=True))
                self.mark_label(lbl_true)
                self.emit(Instruction(Opcode.LOAD_IMM, rd=r_left, imm=1))
                self.mark_label(lbl_end)
            elif op == ">":
                self._lower_signed_lt(r_left, r_right, r_left)
            elif op == ">=":
                lbl_true = self.new_label("ge_true")
                lbl_end = self.new_label("ge_end")
                self.emit(Instruction(Opcode.JEQ, rs=r_left, rt=r_right, imm=Label(lbl_true), is_imm=True))
                self._lower_signed_lt(r_left, r_right, r_left)
                self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_end), is_imm=True))
                self.mark_label(lbl_true)
                self.emit(Instruction(Opcode.LOAD_IMM, rd=r_left, imm=1))
                self.mark_label(lbl_end)

            self.reg_mgr.free_temp_reg(r_right)
            return r_left

        elif isinstance(node, CallExpr):
            if node.function in self.adt_registry:
                tag_idx, variant_def = self.adt_registry[node.function]
                num_args = len(node.args)
                alloc_bytes = 8 * (1 + num_args)
                r_ptr = self.reg_mgr.alloc_temp_reg()
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R1, imm=alloc_bytes))
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ALLOC))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R11, imm=0))
                self.emit(Instruction(Opcode.ADD, rd=r_ptr, rs=R0, rt=R11))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))

                self.emit(Instruction(Opcode.LOAD_IMM, rd=R11, imm=tag_idx))
                self.emit(Instruction(Opcode.STORE, rd=r_ptr, rs=R11, imm=0, is_imm=True))

                # Depth-indexed spill (preassigned): nested ctors reuse by depth
                # instead of allocating a unique slot per call site.
                ctor_slot = f"__ctor_spill_{self._ctor_spill_depth}"
                self._ctor_spill_depth += 1
                self.reg_mgr.store_var(ctor_slot, r_ptr)
                self.reg_mgr.free_temp_reg(r_ptr)

                for arg_idx, arg_expr in enumerate(node.args):
                    r_arg = self._lower_node(arg_expr)
                    r_base = self.reg_mgr.get_var_reg(ctor_slot)
                    self.emit(Instruction(Opcode.STORE, rd=r_base, rs=r_arg, imm=8 * (arg_idx + 1), is_imm=True))
                    self.reg_mgr.free_temp_reg(r_arg)
                    self.reg_mgr.free_temp_reg(r_base)
                self._ctor_spill_depth -= 1
                return self.reg_mgr.get_var_reg(ctor_slot)

            elif node.function == "print":
                if node.args:
                    r_arg = self._lower_node(node.args[0])
                    self._emit_move(R1, r_arg)
                    self.reg_mgr.free_temp_reg(r_arg)
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_PRINT))
                return R0

            elif node.function == "assert":
                # assert(cond, code) → SYS_ASSERT (r1=cond, r2=code); result 0
                if len(node.args) < 2:
                    raise ValueError("assert expects 2 arguments")
                r_cond = self._lower_node(node.args[0])
                r_code = self._lower_node(node.args[1])
                self._emit_move(R1, r_cond)
                self.reg_mgr.free_temp_reg(r_cond)
                self._emit_move(R2, r_code)
                self.reg_mgr.free_temp_reg(r_code)
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ASSERT))
                return R0

            elif node.function == "read":
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_READ))
                r_dest = self.reg_mgr.alloc_temp_reg()
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R11, imm=0))
                self.emit(Instruction(Opcode.ADD, rd=r_dest, rs=R0, rt=R11))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))
                return r_dest

            elif node.function == "alloc":
                r_dest = self.reg_mgr.alloc_temp_reg()
                if node.args:
                    r_arg = self._lower_node(node.args[0])
                    self._emit_move(R1, r_arg)
                    self.reg_mgr.free_temp_reg(r_arg)
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ALLOC))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R11, imm=0))
                self.emit(Instruction(Opcode.ADD, rd=r_dest, rs=R0, rt=R11))
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))
                return r_dest

            elif node.function == "peek":
                # peek(addr, offset) -> i64 at addr+offset
                r_addr = self._lower_node(node.args[0]) if node.args else R0
                r_off = self._lower_node(node.args[1]) if len(node.args) > 1 else None
                r_dest = self.reg_mgr.alloc_temp_reg()
                if r_off is not None:
                    self.emit(Instruction(Opcode.ADD, rd=r_dest, rs=r_addr, rt=r_off))
                    self.reg_mgr.free_temp_reg(r_off)
                    self.emit(Instruction(Opcode.LOAD, rd=r_dest, rs=r_dest, imm=0, is_imm=True))
                else:
                    self.emit(Instruction(Opcode.LOAD, rd=r_dest, rs=r_addr, imm=0, is_imm=True))
                self.reg_mgr.free_temp_reg(r_addr)
                return r_dest

            elif node.function == "poke":
                # poke(addr, offset, value)
                r_addr = self._lower_node(node.args[0])
                r_off = self._lower_node(node.args[1])
                r_val = self._lower_node(node.args[2])
                r_ptr = self.reg_mgr.alloc_temp_reg()
                self.emit(Instruction(Opcode.ADD, rd=r_ptr, rs=r_addr, rt=r_off))
                self.emit(Instruction(Opcode.STORE, rd=r_ptr, rs=r_val, imm=0, is_imm=True))
                self.reg_mgr.free_temp_reg(r_addr)
                self.reg_mgr.free_temp_reg(r_off)
                self.reg_mgr.free_temp_reg(r_val)
                self.reg_mgr.free_temp_reg(r_ptr)
                return R0

            elif node.function in ("enc_i", "enc_r", "enc"):
                # enc(op, rd, rs, rt_or_imm, is_imm) -> 32-bit instruction word via SYS_ENC
                # enc_i(op, rd, rs, imm) / enc_r(op, rd, rs, rt) are sugar.
                if node.function == "enc_i":
                    args = list(node.args[:4]) + [LiteralExpr(1)]
                elif node.function == "enc_r":
                    args = list(node.args[:4]) + [LiteralExpr(0)]
                else:
                    args = list(node.args[:5])
                while len(args) < 5:
                    args.append(LiteralExpr(0))
                regs_out = [R1, R2, R3, R4, R5]
                r_args = []
                for arg in args[:5]:
                    r_args.append(self._lower_node(arg))
                for idx, r_arg in enumerate(r_args):
                    self._emit_move(regs_out[idx], r_arg)
                    self.reg_mgr.free_temp_reg(r_arg)
                self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ENC))
                r_dest = self.reg_mgr.alloc_temp_reg()
                self._emit_move(r_dest, R0)
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))
                return r_dest

            else:
                # Spill live expression temps so callee register use cannot clobber them.
                spilled: List[int] = []
                for r_live in sorted(self.reg_mgr.active_temps):
                    self.emit(Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8))
                    self.emit(Instruction(Opcode.STORE, rd=R12, rs=r_live, imm=0, is_imm=True))
                    spilled.append(r_live)

                arg_regs = [R1, R2, R3, R4]
                r_args = []
                for arg in node.args[:4]:
                    r_args.append(self._lower_node(arg))
                for idx, r_arg in enumerate(r_args):
                    self._emit_move(arg_regs[idx], r_arg)
                    self.reg_mgr.free_temp_reg(r_arg)
                lbl_call = Label(node.function)
                self.emit(Instruction(Opcode.CALL, imm=lbl_call, is_imm=True))

                # Restore spilled temps (still on stack after callee returns), then grab R0.
                for r_live in reversed(spilled):
                    self.emit(Instruction(Opcode.LOAD, rd=r_live, rs=R12, imm=0, is_imm=True))
                    self.emit(Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=8))
                r_dest = self.reg_mgr.alloc_temp_reg()
                self._emit_move(r_dest, R0)
                self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))
                return r_dest

        elif isinstance(node, FieldExpr):
            r_target = self._lower_node(node.target)
            r_dest = self.reg_mgr.alloc_temp_reg()
            field_idx = 0
            try:
                field_idx = int(node.field)
            except ValueError:
                field_idx = 0
            self.emit(Instruction(Opcode.LOAD, rd=r_dest, rs=r_target, imm=field_idx * 8, is_imm=True))
            self.reg_mgr.free_temp_reg(r_target)
            return r_dest

        elif isinstance(node, MatchExpr):
            return self._lower_match_expr(node)

        return R0

    def _emit_function_prologue(self):
        """Push old FP and set FP=SP so spills sit below the CALL return address."""
        self.emit(Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8))
        self.emit(Instruction(Opcode.STORE, rd=R12, rs=R13, imm=0, is_imm=True))
        self._emit_move(R13, R12)

    def _preassign_function_locals(self, node: Any):
        """Assign FP slots for params and all body locals before lowering."""
        for param in node.params[:4]:
            self.reg_mgr.ensure_var_slot(param.name)
        self._preassign_stmts(node.body)
        ctor_depth, match_depth = self._max_spill_depths_stmts(node.body)
        for i in range(ctor_depth):
            self.reg_mgr.ensure_var_slot(f"__ctor_spill_{i}")
        for i in range(match_depth):
            self.reg_mgr.ensure_var_slot(f"__match_spill_{i}")
            self.reg_mgr.ensure_var_slot(f"__match_res_spill_{i}")

    def _preassign_stmts(self, stmts: List[Any]):
        for stmt in stmts:
            if isinstance(stmt, LetStatement):
                self.reg_mgr.ensure_var_slot(stmt.binding)
                self._preassign_expr(stmt.value)
            elif isinstance(stmt, ExprStatement):
                self._preassign_expr(stmt.expression)
            elif isinstance(stmt, SeamWhileStatement):
                self._preassign_expr(stmt.condition)
                self._preassign_stmts(stmt.body)
            elif isinstance(stmt, (AssignmentStatement, SeamAssignStatement)):
                if isinstance(stmt.target, str):
                    self.reg_mgr.ensure_var_slot(stmt.target)
                self._preassign_expr(stmt.value)
            elif isinstance(stmt, (EnsureStatement, SeamEnsureStatement)):
                self._preassign_expr(stmt.condition)

    def _max_spill_depths_stmts(self, stmts: List[Any]) -> tuple:
        ctor_d, match_d = 0, 0
        for stmt in stmts:
            c, m = self._max_spill_depths_stmt(stmt)
            ctor_d = max(ctor_d, c)
            match_d = max(match_d, m)
        return ctor_d, match_d

    def _max_spill_depths_stmt(self, stmt: Any) -> tuple:
        if isinstance(stmt, LetStatement):
            return self._max_spill_depths_expr(stmt.value)
        if isinstance(stmt, ExprStatement):
            return self._max_spill_depths_expr(stmt.expression)
        if isinstance(stmt, SeamWhileStatement):
            c1, m1 = self._max_spill_depths_expr(stmt.condition)
            c2, m2 = self._max_spill_depths_stmts(stmt.body)
            return max(c1, c2), max(m1, m2)
        if isinstance(stmt, (AssignmentStatement, SeamAssignStatement)):
            return self._max_spill_depths_expr(stmt.value)
        if isinstance(stmt, (EnsureStatement, SeamEnsureStatement)):
            return self._max_spill_depths_expr(stmt.condition)
        return 0, 0

    def _max_spill_depths_expr(self, expr: Any) -> tuple:
        if isinstance(expr, MatchExpr):
            c, m = self._max_spill_depths_expr(expr.expr)
            for arm in expr.arms:
                if arm.guard is not None:
                    cg, mg = self._max_spill_depths_expr(arm.guard)
                    c, m = max(c, cg), max(m, mg)
                cb, mb = self._max_spill_depths_expr(arm.body)
                c, m = max(c, cb), max(m, mb)
            return c, m + 1
        if isinstance(expr, BinaryExpr):
            c1, m1 = self._max_spill_depths_expr(expr.left)
            c2, m2 = self._max_spill_depths_expr(expr.right)
            return max(c1, c2), max(m1, m2)
        if isinstance(expr, CallExpr):
            child_c, child_m = 0, 0
            for arg in expr.args:
                ca, ma = self._max_spill_depths_expr(arg)
                child_c, child_m = max(child_c, ca), max(child_m, ma)
            if expr.function in self.adt_registry:
                return child_c + 1, child_m
            return child_c, child_m
        if isinstance(expr, FieldExpr):
            return self._max_spill_depths_expr(expr.target)
        if isinstance(expr, ArrayAccess):
            c1, m1 = self._max_spill_depths_expr(expr.array)
            c2, m2 = self._max_spill_depths_expr(expr.index)
            return max(c1, c2), max(m1, m2)
        return 0, 0

    def _preassign_expr(self, expr: Any):
        if isinstance(expr, MatchExpr):
            self._preassign_expr(expr.expr)
            for arm in expr.arms:
                self._preassign_pattern(arm.pattern)
                if arm.guard is not None:
                    self._preassign_expr(arm.guard)
                self._preassign_expr(arm.body)
        elif isinstance(expr, BinaryExpr):
            self._preassign_expr(expr.left)
            self._preassign_expr(expr.right)
        elif isinstance(expr, CallExpr):
            for arg in expr.args:
                self._preassign_expr(arg)
        elif isinstance(expr, FieldExpr):
            self._preassign_expr(expr.target)
        elif isinstance(expr, ArrayAccess):
            self._preassign_expr(expr.array)
            self._preassign_expr(expr.index)

    def _preassign_pattern(self, pattern: Pattern):
        if isinstance(pattern, VarPattern):
            self.reg_mgr.ensure_var_slot(pattern.name)
        elif isinstance(pattern, ConstructorPattern):
            for arg in pattern.args:
                self._preassign_pattern(arg)

    def _emit_function_epilogue(self):
        """Restore FP/SP and return to caller."""
        self._emit_move(R12, R13)
        self.emit(Instruction(Opcode.LOAD, rd=R13, rs=R12, imm=0, is_imm=True))
        self.emit(Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=8))
        self.emit(Instruction(Opcode.RET))

    def _emit_is_negative(self, r_dest: int, r_src: int):
        """Test r_src < 0 via SYS_ISNEG. Restores R0=0. Saves R1 on the stack."""
        self.emit(Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8))
        self.emit(Instruction(Opcode.STORE, rd=R12, rs=R1, imm=0, is_imm=True))
        self._emit_move(R1, r_src)
        self.emit(Instruction(Opcode.SYSCALL, imm=SyscallCode.SYS_ISNEG))
        self._emit_move(r_dest, R0)
        self.emit(Instruction(Opcode.LOAD, rd=R1, rs=R12, imm=0, is_imm=True))
        self.emit(Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=8))
        self.emit(Instruction(Opcode.LOAD_IMM, rd=R0, imm=0))

    def _emit_abs(self, r_dest: int, r_src: int):
        """r_dest = abs(r_src). Uses R11 as scratch. Requires R0==0."""
        lbl_pos = self.new_label("abs_pos")
        lbl_done = self.new_label("abs_done")
        self._emit_is_negative(R11, r_src)
        self.emit(Instruction(Opcode.JEQ, rs=R11, rt=R0, imm=Label(lbl_pos), is_imm=True))
        self.emit(Instruction(Opcode.SUB, rd=r_dest, rs=R0, rt=r_src))
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_done), is_imm=True))
        self.mark_label(lbl_pos)
        self._emit_move(r_dest, r_src)
        self.mark_label(lbl_done)

    def _lower_signed_lt(self, r_dest: int, r_left: int, r_right: int):
        """Lower signed less-than (r_left < r_right) into r_dest as 1/0."""
        lbl_false = self.new_label("lt_false")
        lbl_end = self.new_label("lt_end")
        self.emit(Instruction(Opcode.JEQ, rs=r_left, rt=r_right, imm=Label(lbl_false), is_imm=True))

        if r_left in TEMP_REGS:
            self.reg_mgr.active_temps.add(r_left)
        if r_right in TEMP_REGS:
            self.reg_mgr.active_temps.add(r_right)

        r_scratch = self.reg_mgr.alloc_temp_reg()
        self._emit_is_negative(r_scratch, r_left)
        # Push neg_left; keep r_left intact (r_dest may alias r_left).
        self.emit(Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8))
        self.emit(Instruction(Opcode.STORE, rd=R12, rs=r_scratch, imm=0, is_imm=True))
        self._emit_is_negative(r_scratch, r_right)

        lbl_same = self.new_label("lt_same")
        self.emit(Instruction(Opcode.LOAD, rd=R11, rs=R12, imm=0, is_imm=True))
        self.emit(Instruction(Opcode.JEQ, rs=R11, rt=r_scratch, imm=Label(lbl_same), is_imm=True))
        # Different signs: left < right iff left is negative.
        self._emit_move(r_dest, R11)
        self.emit(Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=8))
        self.reg_mgr.free_temp_reg(r_scratch)
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_end), is_imm=True))

        self.mark_label(lbl_same)
        self.emit(Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=8))
        self.emit(Instruction(Opcode.SUB, rd=r_scratch, rs=r_left, rt=r_right))
        self._emit_is_negative(r_dest, r_scratch)
        self.reg_mgr.free_temp_reg(r_scratch)
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_end), is_imm=True))

        self.mark_label(lbl_false)
        self.emit(Instruction(Opcode.LOAD_IMM, rd=r_dest, imm=0))
        self.mark_label(lbl_end)

    def _lower_multiplication(self, r_dest: int, r_left: int, r_right: int):
        """Multiply via abs + repeated addition. Does not touch R12 except via is_neg saves."""
        if r_left in TEMP_REGS:
            self.reg_mgr.active_temps.add(r_left)
        if r_right in TEMP_REGS:
            self.reg_mgr.active_temps.add(r_right)

        r_sign = self.reg_mgr.alloc_temp_reg()
        r_scratch = self.reg_mgr.alloc_temp_reg()
        self._emit_is_negative(r_sign, r_left)
        self.emit(Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8))
        self.emit(Instruction(Opcode.STORE, rd=R12, rs=r_sign, imm=0, is_imm=True))
        self._emit_is_negative(r_scratch, r_right)
        self.emit(Instruction(Opcode.LOAD, rd=r_sign, rs=R12, imm=0, is_imm=True))
        self.emit(Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=8))
        # r_sign=neg_left, r_scratch=neg_right -> xor into r_sign
        lbl_same = self.new_label("mul_same")
        lbl_sdone = self.new_label("mul_sdone")
        self.emit(Instruction(Opcode.JEQ, rs=r_sign, rt=r_scratch, imm=Label(lbl_same), is_imm=True))
        self.emit(Instruction(Opcode.LOAD_IMM, rd=r_sign, imm=1))
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_sdone), is_imm=True))
        self.mark_label(lbl_same)
        self.emit(Instruction(Opcode.LOAD_IMM, rd=r_sign, imm=0))
        self.mark_label(lbl_sdone)
        self.reg_mgr.free_temp_reg(r_scratch)

        r_abs_l = self.reg_mgr.alloc_temp_reg()
        self._emit_abs(r_abs_l, r_left)
        r_cnt = self.reg_mgr.alloc_temp_reg()
        self._emit_abs(r_cnt, r_right)

        # Accumulate in a fresh register so r_dest aliasing r_left is safe.
        r_acc = self.reg_mgr.alloc_temp_reg()
        self.emit(Instruction(Opcode.LOAD_IMM, rd=r_acc, imm=0))
        lbl_loop = self.new_label("mul_loop")
        lbl_end = self.new_label("mul_end")
        self.mark_label(lbl_loop)
        self.emit(Instruction(Opcode.JEQ, rs=r_cnt, rt=R0, imm=Label(lbl_end), is_imm=True))
        self.emit(Instruction(Opcode.ADD, rd=r_acc, rs=r_acc, rt=r_abs_l))
        self.emit(Instruction(Opcode.SUB_IMM, rd=r_cnt, rs=r_cnt, imm=1))
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_loop), is_imm=True))
        self.mark_label(lbl_end)

        self.reg_mgr.free_temp_reg(r_abs_l)
        self.reg_mgr.free_temp_reg(r_cnt)

        lbl_pos = self.new_label("mul_pos")
        lbl_done = self.new_label("mul_done")
        self.emit(Instruction(Opcode.JEQ, rs=r_sign, rt=R0, imm=Label(lbl_pos), is_imm=True))
        self.emit(Instruction(Opcode.SUB, rd=r_dest, rs=R0, rt=r_acc))
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_done), is_imm=True))
        self.mark_label(lbl_pos)
        self._emit_move(r_dest, r_acc)
        self.mark_label(lbl_done)
        self.reg_mgr.free_temp_reg(r_acc)
        self.reg_mgr.free_temp_reg(r_sign)

    def _lower_division_or_modulo(self, r_dest: int, r_left: int, r_right: int, is_mod: bool):
        """Divide/mod via abs + repeated subtraction."""
        if r_left in TEMP_REGS:
            self.reg_mgr.active_temps.add(r_left)
        if r_right in TEMP_REGS:
            self.reg_mgr.active_temps.add(r_right)

        lbl_div_end = self.new_label("div_end")
        lbl_div_zero = self.new_label("div_zero")
        self.emit(Instruction(Opcode.JEQ, rs=r_right, rt=R0, imm=Label(lbl_div_zero), is_imm=True))

        r_sign = self.reg_mgr.alloc_temp_reg()
        self._emit_is_negative(r_sign, r_left)
        self.emit(Instruction(Opcode.SUB_IMM, rd=R12, rs=R12, imm=8))
        self.emit(Instruction(Opcode.STORE, rd=R12, rs=r_sign, imm=0, is_imm=True))  # rem_sign
        self._emit_is_negative(R11, r_right)
        lbl_same = self.new_label("div_same")
        lbl_sdone = self.new_label("div_sdone")
        self.emit(Instruction(Opcode.JEQ, rs=r_sign, rt=R11, imm=Label(lbl_same), is_imm=True))
        self.emit(Instruction(Opcode.LOAD_IMM, rd=r_sign, imm=1))
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_sdone), is_imm=True))
        self.mark_label(lbl_same)
        self.emit(Instruction(Opcode.LOAD_IMM, rd=r_sign, imm=0))
        self.mark_label(lbl_sdone)

        r_dividend = self.reg_mgr.alloc_temp_reg()
        self._emit_abs(r_dividend, r_left)
        r_divisor = self.reg_mgr.alloc_temp_reg()
        self._emit_abs(r_divisor, r_right)
        r_quot = self.reg_mgr.alloc_temp_reg()
        self.emit(Instruction(Opcode.LOAD_IMM, rd=r_quot, imm=0))

        lbl_loop = self.new_label("div_loop")
        lbl_loop_end = self.new_label("div_loop_end")
        self.mark_label(lbl_loop)
        self.emit(Instruction(Opcode.SUB, rd=R11, rs=r_dividend, rt=r_divisor))
        self._emit_is_negative(R11, R11)
        # R11==1 => dividend < divisor. Test without clobbering r_dest/operands.
        self.emit(Instruction(Opcode.SUB_IMM, rd=R11, rs=R11, imm=1))
        self.emit(Instruction(Opcode.JEQ, rs=R11, rt=R0, imm=Label(lbl_loop_end), is_imm=True))
        self.emit(Instruction(Opcode.SUB, rd=r_dividend, rs=r_dividend, rt=r_divisor))
        self.emit(Instruction(Opcode.ADD_IMM, rd=r_quot, rs=r_quot, imm=1))
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_loop), is_imm=True))
        self.mark_label(lbl_loop_end)

        self.reg_mgr.free_temp_reg(r_divisor)

        if is_mod:
            self.emit(Instruction(Opcode.LOAD, rd=r_sign, rs=R12, imm=0, is_imm=True))
            self._emit_move(r_dest, r_dividend)
        else:
            self._emit_move(r_dest, r_quot)
        self.emit(Instruction(Opcode.ADD_IMM, rd=R12, rs=R12, imm=8))

        lbl_pos = self.new_label("div_pos")
        lbl_done = self.new_label("div_done")
        self.emit(Instruction(Opcode.JEQ, rs=r_sign, rt=R0, imm=Label(lbl_pos), is_imm=True))
        self.emit(Instruction(Opcode.SUB, rd=r_dest, rs=R0, rt=r_dest))
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_done), is_imm=True))
        self.mark_label(lbl_pos)
        self.mark_label(lbl_done)

        self.reg_mgr.free_temp_reg(r_dividend)
        self.reg_mgr.free_temp_reg(r_quot)
        self.reg_mgr.free_temp_reg(r_sign)
        self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_div_end), is_imm=True))
        self.mark_label(lbl_div_zero)
        self.emit(Instruction(Opcode.LOAD_IMM, rd=r_dest, imm=0))
        self.mark_label(lbl_div_end)

    def _lower_match_expr(self, match_expr: MatchExpr) -> int:
        """Lower MatchExpr pattern matching.

        Scrutinee lives in a frame slot so arm bodies (which may nest further
        matches) do not exhaust the six expression temporaries.
        """
        r_scrut = self._lower_node(match_expr.expr)
        scrut_slot = f"__match_spill_{self._match_spill_depth}"
        dest_slot = f"__match_res_spill_{self._match_spill_depth}"
        self._match_spill_depth += 1
        self.reg_mgr.store_var(scrut_slot, r_scrut)
        self.reg_mgr.free_temp_reg(r_scrut)

        lbl_match_end = self.new_label("match_end")

        for arm in match_expr.arms:
            lbl_arm_next = self.new_label("arm_next")

            r_target = self.reg_mgr.get_var_reg(scrut_slot)
            self._lower_pattern_check(r_target, arm.pattern, lbl_arm_next)
            self.reg_mgr.free_temp_reg(r_target)

            if arm.guard is not None:
                r_guard = self._lower_node(arm.guard)
                self.emit(Instruction(Opcode.JEQ, rs=r_guard, rt=R0, imm=Label(lbl_arm_next), is_imm=True))
                self.reg_mgr.free_temp_reg(r_guard)

            r_arm_res = self._lower_node(arm.body)
            self.reg_mgr.store_var(dest_slot, r_arm_res)
            self.reg_mgr.free_temp_reg(r_arm_res)
            self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_match_end), is_imm=True))
            self.mark_label(lbl_arm_next)

        self.mark_label(lbl_match_end)
        self._match_spill_depth -= 1
        return self.reg_mgr.get_var_reg(dest_slot)

    def _lower_pattern_check(self, r_val: int, pattern: Pattern, lbl_fail: str):
        """Check pattern matching against r_val, jumping to lbl_fail if mismatch."""
        if isinstance(pattern, ConstructorPattern):
            if pattern.name not in self.adt_registry:
                raise ValueError(f"Unknown constructor pattern: {pattern.name}")
            expected_tag, variant_def = self.adt_registry[pattern.name]

            r_tag = self.reg_mgr.alloc_temp_reg()
            self.emit(Instruction(Opcode.LOAD, rd=r_tag, rs=r_val, imm=0, is_imm=True))
            r_expected = self.reg_mgr.alloc_temp_reg()
            self.emit(Instruction(Opcode.LOAD_IMM, rd=r_expected, imm=expected_tag))

            lbl_tag_ok = self.new_label("tag_ok")
            self.emit(Instruction(Opcode.JEQ, rs=r_tag, rt=r_expected, imm=Label(lbl_tag_ok), is_imm=True))
            self.reg_mgr.free_temp_reg(r_tag)
            self.reg_mgr.free_temp_reg(r_expected)
            self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_fail), is_imm=True))
            self.mark_label(lbl_tag_ok)

            self.reg_mgr.free_temp_reg(r_tag)
            self.reg_mgr.free_temp_reg(r_expected)

            for arg_idx, arg_pat in enumerate(pattern.args):
                r_field = self.reg_mgr.alloc_temp_reg()
                self.emit(Instruction(Opcode.LOAD, rd=r_field, rs=r_val, imm=8 * (arg_idx + 1), is_imm=True))
                self._lower_pattern_check(r_field, arg_pat, lbl_fail)
                self.reg_mgr.free_temp_reg(r_field)

        elif isinstance(pattern, LiteralPattern):
            r_lit = self._lower_node(LiteralExpr(value=pattern.value))
            lbl_lit_ok = self.new_label("lit_ok")
            self.emit(Instruction(Opcode.JEQ, rs=r_val, rt=r_lit, imm=Label(lbl_lit_ok), is_imm=True))
            self.reg_mgr.free_temp_reg(r_lit)
            self.emit(Instruction(Opcode.JUMP, imm=Label(lbl_fail), is_imm=True))
            self.mark_label(lbl_lit_ok)
            self.reg_mgr.free_temp_reg(r_lit)

        elif isinstance(pattern, VarPattern):
            self.reg_mgr.store_var(pattern.name, r_val)

        elif isinstance(pattern, WildcardPattern):
            pass


def compile_to_bytecode(ast: Any) -> Bytecode:
    """Compile a Program, ClayProgram, or callable decl into .lxb bytecode."""
    return BytecodeCompiler().compile(ast)
