"""WebAssembly (.wasm) Pure-Python Binary Compiler for Language X / Language Y AST.

Generates standard IEEE WebAssembly 1.0 binary modules (.wasm) using LEB128 encoding
and struct packing without external compiler toolchain dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import struct
from typing import Any, Dict, List, Optional, Tuple, Union

from skylang.loom.ast.nodes import (
    ADTDecl, AssignmentStatement, BinaryExpr, CallExpr, ClayProgram, ConstructorPattern,
    ConstructStatement, Contract, EnsureStatement, ExprStatement, FieldExpr, FnDecl,
    LiteralExpr, LiteralPattern, MatchArm, MatchExpr, NameExpr, Pattern, Program,
    SeamAssignStatement, SeamDecl, SeamEnsureStatement, SeamWhileStatement,
    Statement, System, VarPattern, VariantDef, WildcardPattern, LetStatement
)


def encode_u32_leb128(val: int) -> bytes:
    """Encode an unsigned integer into LEB128 byte sequence."""
    res = bytearray()
    val &= 0xFFFFFFFF
    while True:
        byte = val & 0x7F
        val >>= 7
        if val != 0:
            byte |= 0x80
        res.append(byte)
        if val == 0:
            break
    return bytes(res)


def encode_s64_leb128(val: int) -> bytes:
    """Encode a signed 64-bit integer into LEB128 byte sequence."""
    res = bytearray()
    more = True
    while more:
        byte = val & 0x7F
        val >>= 7
        if (val == 0 and (byte & 0x40) == 0) or (val == -1 and (byte & 0x40) != 0):
            more = False
        else:
            byte |= 0x80
        res.append(byte)
    return bytes(res)


# WebAssembly MVP Opcodes
OP_UNREACHABLE = 0x00
OP_NOP = 0x01
OP_BLOCK = 0x02
OP_LOOP = 0x03
OP_IF = 0x04
OP_ELSE = 0x05
OP_END = 0x0B
OP_BR = 0x0C
OP_BR_IF = 0x0D
OP_RETURN = 0x0F
OP_CALL = 0x10
OP_DROP = 0x1A
OP_LOCAL_GET = 0x20
OP_LOCAL_SET = 0x21
OP_LOCAL_TEE = 0x22
OP_I64_LOAD = 0x29
OP_I64_STORE = 0x36
OP_I64_CONST = 0x42
OP_I64_EQZ = 0x50
OP_I64_EQ = 0x51
OP_I64_NE = 0x52
OP_I64_LT_S = 0x53
OP_I64_GT_S = 0x55
OP_I64_LE_S = 0x57
OP_I64_GE_S = 0x59
OP_I64_ADD = 0x7C
OP_I64_SUB = 0x7D
OP_I64_MUL = 0x7E
OP_I64_DIV_S = 0x7F
OP_I64_REM_S = 0x81

VALTYPE_I64 = 0x7E
BLOCKTYPE_EMPTY = 0x40


class WasmCompiler:
    """AST to WebAssembly (.wasm) pure-Python binary compiler."""

    def __init__(self):
        self.code = bytearray()
        self.locals_map: Dict[str, int] = {}
        self.num_locals: int = 0
        self.adt_registry: Dict[str, int] = {}  # variant_name -> tag_index

    def get_local_idx(self, var_name: str) -> int:
        """Get or allocate a local variable index for var_name."""
        if var_name not in self.locals_map:
            self.locals_map[var_name] = self.num_locals
            self.num_locals += 1
        return self.locals_map[var_name]

    def alloc_temp_local(self) -> int:
        """Allocate an anonymous temporary local variable index."""
        idx = self.num_locals
        self.num_locals += 1
        return idx

    def compile(self, ast: Any) -> bytes:
        """Compile AST node into a binary IEEE WebAssembly module (.wasm)."""
        self.code = bytearray()
        self.locals_map = {}
        self.num_locals = 0

        self._lower_node(ast)

        # Signature is () -> i64: guarantee exactly one i64 on the eval stack at END.
        # Statement lowering leaves the stack empty, so push a default return value.
        self.code.append(OP_I64_CONST)
        self.code.extend(encode_s64_leb128(0))
        self.code.append(OP_END)

        # Assemble Wasm sections
        # Header: \x00asm \x01\x00\x00\x00
        header = b"\x00asm\x01\x00\x00\x00"

        # 1. Type Section (ID 1): Function signature () -> i64
        type_payload = (
            encode_u32_leb128(1)  # 1 type
            + bytes([0x60])       # func type
            + encode_u32_leb128(0)  # 0 params
            + encode_u32_leb128(1)  # 1 result
            + bytes([VALTYPE_I64])
        )
        sec_type = bytes([1]) + encode_u32_leb128(len(type_payload)) + type_payload

        # 2. Function Section (ID 3): Map func 0 -> type 0
        fn_payload = encode_u32_leb128(1) + encode_u32_leb128(0)
        sec_func = bytes([3]) + encode_u32_leb128(len(fn_payload)) + fn_payload

        # 3. Memory Section (ID 5): 1 page linear memory
        mem_payload = (
            encode_u32_leb128(1)    # 1 memory
            + bytes([0x00])         # no max
            + encode_u32_leb128(1)  # min 1 page
        )
        sec_mem = bytes([5]) + encode_u32_leb128(len(mem_payload)) + mem_payload

        # 4. Export Section (ID 7): Export "main" (func 0) and "memory" (mem 0)
        exp_main_name = b"main"
        exp_mem_name = b"memory"
        exp_payload = (
            encode_u32_leb128(2)
            # export "main" -> func 0
            + encode_u32_leb128(len(exp_main_name)) + exp_main_name + bytes([0x00]) + encode_u32_leb128(0)
            # export "memory" -> mem 0
            + encode_u32_leb128(len(exp_mem_name)) + exp_mem_name + bytes([0x02]) + encode_u32_leb128(0)
        )
        sec_exp = bytes([7]) + encode_u32_leb128(len(exp_payload)) + exp_payload

        # 5. Code Section (ID 10): Function body with locals declaration
        local_entries = (
            encode_u32_leb128(1) + encode_u32_leb128(self.num_locals) + bytes([VALTYPE_I64])
            if self.num_locals > 0
            else encode_u32_leb128(0)
        )
        body_payload = local_entries + bytes(self.code)
        func_body = encode_u32_leb128(len(body_payload)) + body_payload
        code_payload = encode_u32_leb128(1) + func_body
        sec_code = bytes([10]) + encode_u32_leb128(len(code_payload)) + code_payload

        return header + sec_type + sec_func + sec_mem + sec_exp + sec_code

    def _lower_node(self, node: Any):
        """Recursively lower AST nodes to Wasm bytecode instructions."""
        if isinstance(node, ClayProgram):
            for adt in node.adts:
                self._lower_node(adt)
            for fn in node.functions:
                self._lower_node(fn)

        elif isinstance(node, Program):
            for sys in node.systems:
                self._lower_node(sys)

        elif isinstance(node, System):
            for adt in node.adts:
                self._lower_node(adt)
            for contract in node.contracts:
                self._lower_node(contract)
            for seam in node.seams:
                self._lower_node(seam)

        elif isinstance(node, ADTDecl):
            for tag_idx, variant in enumerate(node.variants):
                self.adt_registry[variant.name] = tag_idx

        elif isinstance(node, (Contract, SeamDecl, FnDecl)):
            for param in node.params:
                self.get_local_idx(param.name)
            for stmt in node.body:
                self._lower_node(stmt)

        elif isinstance(node, ExprStatement):
            self._lower_node(node.expression)

        # --- Statements ---
        elif isinstance(node, LetStatement):
            self._lower_node(node.value)
            idx = self.get_local_idx(node.binding)
            self.code.append(OP_LOCAL_SET)
            self.code.extend(encode_u32_leb128(idx))

        elif isinstance(node, (EnsureStatement, SeamEnsureStatement)):
            self._lower_node(node.condition)
            self.code.append(OP_I64_EQZ)
            self.code.append(OP_IF)
            self.code.append(BLOCKTYPE_EMPTY)
            self.code.append(OP_UNREACHABLE)
            self.code.append(OP_END)

        elif isinstance(node, SeamWhileStatement):
            # block (0x02 0x40) -> loop (0x03 0x40)
            self.code.append(OP_BLOCK)
            self.code.append(BLOCKTYPE_EMPTY)
            self.code.append(OP_LOOP)
            self.code.append(BLOCKTYPE_EMPTY)

            self._lower_node(node.condition)
            self.code.append(OP_I64_EQZ)
            self.code.append(OP_BR_IF)
            self.code.extend(encode_u32_leb128(1))  # break out of block

            for stmt in node.body:
                self._lower_node(stmt)

            self.code.append(OP_BR)
            self.code.extend(encode_u32_leb128(0))  # continue loop

            self.code.append(OP_END)
            self.code.append(OP_END)

        elif isinstance(node, (AssignmentStatement, SeamAssignStatement)):
            if isinstance(node.target, str):
                self._lower_node(node.value)
                idx = self.get_local_idx(node.target)
                self.code.append(OP_LOCAL_SET)
                self.code.extend(encode_u32_leb128(idx))
            elif isinstance(node.target, FieldExpr):
                self._lower_node(node.target.target)
                self._lower_node(node.value)
                offset = abs(hash(node.target.field)) % 128 * 8
                self.code.append(OP_I64_STORE)
                self.code.extend(encode_u32_leb128(3))  # align
                self.code.extend(encode_u32_leb128(offset))

        elif isinstance(node, ConstructStatement):
            idx = self.get_local_idx(node.binding)
            tag_val = self.adt_registry.get(node.entity, 0)
            self.code.append(OP_I64_CONST)
            self.code.extend(encode_s64_leb128(tag_val))
            self.code.append(OP_LOCAL_SET)
            self.code.extend(encode_u32_leb128(idx))

        # --- Expressions ---
        elif isinstance(node, LiteralExpr):
            val = int(node.value) if isinstance(node.value, (int, Decimal)) else 0
            self.code.append(OP_I64_CONST)
            self.code.extend(encode_s64_leb128(val))

        elif isinstance(node, NameExpr):
            idx = self.get_local_idx(node.name)
            self.code.append(OP_LOCAL_GET)
            self.code.extend(encode_u32_leb128(idx))

        elif isinstance(node, BinaryExpr):
            self._lower_node(node.left)
            self._lower_node(node.right)
            op = node.op
            if op == "+":
                self.code.append(OP_I64_ADD)
            elif op == "-":
                self.code.append(OP_I64_SUB)
            elif op == "*":
                self.code.append(OP_I64_MUL)
            elif op == "/":
                self.code.append(OP_I64_DIV_S)
            elif op == "%":
                self.code.append(OP_I64_REM_S)
            elif op == "==":
                self.code.append(OP_I64_EQ)
            elif op == "!=":
                self.code.append(OP_I64_NE)
            elif op == "<":
                self.code.append(OP_I64_LT_S)
            elif op == "<=":
                self.code.append(OP_I64_LE_S)
            elif op == ">":
                self.code.append(OP_I64_GT_S)
            elif op == ">=":
                self.code.append(OP_I64_GE_S)

        elif isinstance(node, CallExpr):
            for arg in node.args:
                self._lower_node(arg)

        elif isinstance(node, MatchExpr):
            self._lower_node(node.expr)
            target_idx = self.alloc_temp_local()
            self.code.append(OP_LOCAL_SET)
            self.code.extend(encode_u32_leb128(target_idx))

            for arm in node.arms:
                if isinstance(arm.pattern, LiteralPattern):
                    self.code.append(OP_LOCAL_GET)
                    self.code.extend(encode_u32_leb128(target_idx))
                    val = int(arm.pattern.value) if isinstance(arm.pattern.value, (int, Decimal)) else 0
                    self.code.append(OP_I64_CONST)
                    self.code.extend(encode_s64_leb128(val))
                    self.code.append(OP_I64_EQ)
                    self.code.append(OP_IF)
                    self.code.append(BLOCKTYPE_EMPTY)
                    self._lower_node(arm.body)
                    self.code.append(OP_END)
                elif isinstance(arm.pattern, VarPattern):
                    idx = self.get_local_idx(arm.pattern.name)
                    self.code.append(OP_LOCAL_GET)
                    self.code.extend(encode_u32_leb128(target_idx))
                    self.code.append(OP_LOCAL_SET)
                    self.code.extend(encode_u32_leb128(idx))
                    self._lower_node(arm.body)
                else:
                    self._lower_node(arm.body)


def compile_to_wasm(ast: Any) -> bytes:
    """Compile Language X / Language Y AST into IEEE WebAssembly binary (.wasm)."""
    compiler = WasmCompiler()
    return compiler.compile(ast)


OP_GLOBAL_GET = 0x23
OP_GLOBAL_SET = 0x24
OP_MEMORY_SIZE = 0x3F
OP_MEMORY_GROW = 0x40
OP_I32_CONST = 0x41
OP_I32_EQZ = 0x45
OP_I32_EQ = 0x46
OP_I32_AND = 0x71
OP_I32_OR = 0x72
OP_I32_WRAP_I64 = 0xA7
OP_I64_EXTEND_I32_S = 0xAC
OP_I64_EXTEND_I32_U = 0xAD
OP_I64_LOAD8_U = 0x31
OP_I64_STORE8 = 0x3C
OP_I64_STORE_FIXED = 0x37
OP_MEM_BYTES = 4 * 65536
OP_MEM_MAX_PAGES = 64
_COND_OPS = {"==", "!=", "<", "<=", ">", ">=", "&&", "||"}


class ForgeWasmCompiler:
    """Multi-function IEEE Wasm 1.0 compiler for Forge (.z) modules (loops, linear memory, fuel)."""

    def compile_module(self, module: Any) -> bytes:
        from skylang.forge.ast.z_nodes import ZFnDecl, ZStructDecl

        fns = [item for item in module.items if isinstance(item, ZFnDecl)]
        if not fns:
            raise ValueError(f"Forge module {module.name!r} defines no functions")

        structs: Dict[str, List[Tuple[str, int]]] = {}
        struct_strides: Dict[str, int] = {}
        for item in module.items:
            if isinstance(item, ZStructDecl):
                layout = [(f.name, idx * 8) for idx, f in enumerate(item.fields)]
                structs[item.name] = layout
                struct_strides[item.name] = max(8, len(item.fields) * 8)

        # Function table layout:
        # [0 .. len(fns)-1]: public/declared functions (trampolines if unbounded)
        # internal helpers appended after:
        #   __alloc(1), __reset_heap(0), __mem_load(1), __mem_store(2), and __body_<fn> for unbounded fns
        fn_indices: Dict[str, int] = {fn.name: idx for idx, fn in enumerate(fns)}
        next_idx = len(fns)
        alloc_idx = next_idx; next_idx += 1
        reset_heap_idx = next_idx; next_idx += 1
        mem_load_idx = next_idx; next_idx += 1
        mem_store_idx = next_idx; next_idx += 1
        load_u8_idx = next_idx; next_idx += 1
        store_u8_idx = next_idx; next_idx += 1
        mem_pages_idx = next_idx; next_idx += 1

        fn_indices["alloc"] = alloc_idx
        fn_indices["reset_heap"] = reset_heap_idx
        fn_indices["mem_alloc"] = alloc_idx
        fn_indices["mem_load"] = mem_load_idx
        fn_indices["mem_store"] = mem_store_idx
        fn_indices["load_u8"] = load_u8_idx
        fn_indices["store_u8"] = store_u8_idx
        fn_indices["memory_pages"] = mem_pages_idx

        unbounded_body_indices: Dict[str, int] = {}
        call_targets = dict(fn_indices)
        for fn in fns:
            if getattr(fn, "is_unbounded", False):
                b_idx = next_idx
                next_idx += 1
                unbounded_body_indices[fn.name] = b_idx
                call_targets[fn.name] = b_idx

        # Type signatures deduplicated by arity
        arity_to_type_idx: Dict[int, int] = {}
        types: List[int] = []

        def type_for(arity: int) -> int:
            if arity not in arity_to_type_idx:
                arity_to_type_idx[arity] = len(types)
                types.append(arity)
            return arity_to_type_idx[arity]

        fn_type_indices: List[int] = [type_for(len(fn.params)) for fn in fns]
        fn_type_indices.extend([
            type_for(1),  # alloc
            type_for(0),  # reset_heap
            type_for(1),  # mem_load
            type_for(2),  # mem_store
            type_for(1),  # load_u8
            type_for(2),  # store_u8
            type_for(0),  # memory_pages
        ])
        for fn in fns:
            if fn.name in unbounded_body_indices:
                fn_type_indices.append(type_for(len(fn.params)))

        bodies: List[bytes] = []
        extra_bodies: List[bytes] = []
        for fn in fns:
            if fn.name in unbounded_body_indices:
                bodies.append(
                    self._compile_unbounded_trampoline(
                        len(fn.params), getattr(fn, "fuel", 100_000), unbounded_body_indices[fn.name]
                    )
                )
                extra_bodies.append(
                    self._compile_fn(
                        fn,
                        call_targets,
                        structs=structs,
                        struct_strides=struct_strides,
                        unbounded=True,
                    )
                )
            else:
                bodies.append(
                    self._compile_fn(
                        fn,
                        call_targets,
                        structs=structs,
                        struct_strides=struct_strides,
                        unbounded=False,
                    )
                )

        # Built-in memory helper bodies
        bodies.append(self._compile_alloc_helper())
        bodies.append(self._compile_reset_heap_helper())
        bodies.append(self._compile_mem_load_helper())
        bodies.append(self._compile_mem_store_helper())
        bodies.append(self._compile_mem_load_u8_helper())
        bodies.append(self._compile_mem_store_u8_helper())
        bodies.append(self._compile_memory_pages_helper())
        bodies.extend(extra_bodies)

        header = b"\x00asm\x01\x00\x00\x00"

        # 1. Type Section (ID 1)
        type_payload = bytearray(encode_u32_leb128(len(types)))
        for arity in types:
            type_payload.append(0x60)
            type_payload.extend(encode_u32_leb128(arity))
            type_payload.extend(bytes([VALTYPE_I64] * arity))
            type_payload.extend(encode_u32_leb128(1))
            type_payload.append(VALTYPE_I64)
        sec_type = bytes([1]) + encode_u32_leb128(len(type_payload)) + bytes(type_payload)

        # 3. Function Section (ID 3)
        fn_payload = bytearray(encode_u32_leb128(len(fn_type_indices)))
        for t_idx in fn_type_indices:
            fn_payload.extend(encode_u32_leb128(t_idx))
        sec_func = bytes([3]) + encode_u32_leb128(len(fn_payload)) + bytes(fn_payload)

        # 5. Memory Section (ID 5): min 4 pages (256 KB), max 64 pages (4 MB)
        mem_payload = (
            encode_u32_leb128(1)
            + bytes([0x01])
            + encode_u32_leb128(4)
            + encode_u32_leb128(OP_MEM_MAX_PAGES)
        )
        sec_mem = bytes([5]) + encode_u32_leb128(len(mem_payload)) + mem_payload

        # 6. Global Section (ID 6): global 0 = __heap_ptr (1024), global 1 = __fuel (100000)
        glob_payload = bytearray(encode_u32_leb128(2))
        for init_val in (1024, 100_000):
            glob_payload.append(VALTYPE_I64)
            glob_payload.append(0x01)  # mutable
            glob_payload.append(OP_I64_CONST)
            glob_payload.extend(encode_s64_leb128(init_val))
            glob_payload.append(OP_END)
        sec_glob = bytes([6]) + encode_u32_leb128(len(glob_payload)) + bytes(glob_payload)

        # 7. Export Section (ID 7): export public functions + alloc + reset_heap + memory
        exports: List[Tuple[bytes, int, int]] = []
        for idx, fn in enumerate(fns):
            if fn.is_public:
                exports.append((fn.name.encode("utf-8"), 0x00, idx))
        exports.append((b"alloc", 0x00, alloc_idx))
        exports.append((b"reset_heap", 0x00, reset_heap_idx))
        exports.append((b"load_u8", 0x00, load_u8_idx))
        exports.append((b"store_u8", 0x00, store_u8_idx))
        exports.append((b"memory_pages", 0x00, mem_pages_idx))
        exports.append((b"memory", 0x02, 0))
        exp_payload = bytearray(encode_u32_leb128(len(exports)))
        for ename, kind, index in exports:
            exp_payload.extend(encode_u32_leb128(len(ename)))
            exp_payload.extend(ename)
            exp_payload.append(kind)
            exp_payload.extend(encode_u32_leb128(index))
        sec_exp = bytes([7]) + encode_u32_leb128(len(exp_payload)) + bytes(exp_payload)

        # 10. Code Section (ID 10)
        code_payload = bytearray(encode_u32_leb128(len(bodies)))
        for body in bodies:
            code_payload.extend(encode_u32_leb128(len(body)))
            code_payload.extend(body)
        sec_code = bytes([10]) + encode_u32_leb128(len(code_payload)) + bytes(code_payload)

        return header + sec_type + sec_func + sec_mem + sec_glob + sec_exp + sec_code

    def _compile_unbounded_trampoline(self, arity: int, fuel: int, body_idx: int) -> bytes:
        code = bytearray()
        code.append(OP_I64_CONST)
        code.extend(encode_s64_leb128(fuel))
        code.append(OP_GLOBAL_SET)
        code.extend(encode_u32_leb128(1))
        for i in range(arity):
            code.append(OP_LOCAL_GET)
            code.extend(encode_u32_leb128(i))
        code.append(OP_CALL)
        code.extend(encode_u32_leb128(body_idx))
        code.append(OP_END)
        return encode_u32_leb128(0) + bytes(code)

    def _compile_alloc_helper(self) -> bytes:
        # param 0: n_bytes; aligns to 8 bytes and grows Wasm memory dynamically via memory.grow.
        # Locals: 1 = ptr, 2 = next_ptr, 3 = cur_bytes
        code = bytearray()
        # if n_bytes < 0 -> unreachable
        code.extend([OP_LOCAL_GET, 0, OP_I64_CONST])
        code.extend(encode_s64_leb128(0))
        code.extend([OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        # ptr = __heap_ptr
        code.extend([OP_GLOBAL_GET, 0, OP_LOCAL_SET, 1])
        # next_ptr = ptr + ((n_bytes + 7) / 8) * 8
        code.extend([OP_LOCAL_GET, 1, OP_LOCAL_GET, 0, OP_I64_CONST])
        code.extend(encode_s64_leb128(7))
        code.extend([OP_I64_ADD, OP_I64_CONST])
        code.extend(encode_s64_leb128(8))
        code.extend([OP_I64_DIV_S, OP_I64_CONST])
        code.extend(encode_s64_leb128(8))
        code.extend([OP_I64_MUL, OP_I64_ADD, OP_LOCAL_SET, 2])
        # cur_bytes = (memory.size 0 as i64) * 65536
        code.extend([OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST])
        code.extend(encode_s64_leb128(65536))
        code.extend([OP_I64_MUL, OP_LOCAL_SET, 3])
        # if next_ptr > cur_bytes: memory.grow(((next_ptr - cur_bytes + 65535) / 65536) as i32)
        code.extend([OP_LOCAL_GET, 2, OP_LOCAL_GET, 3, OP_I64_GT_S, OP_IF, BLOCKTYPE_EMPTY])
        code.extend([OP_LOCAL_GET, 2, OP_LOCAL_GET, 3, OP_I64_SUB, OP_I64_CONST])
        code.extend(encode_s64_leb128(65535))
        code.extend([OP_I64_ADD, OP_I64_CONST])
        code.extend(encode_s64_leb128(65536))
        code.extend([OP_I64_DIV_S, OP_I32_WRAP_I64, OP_MEMORY_GROW, 0x00])
        code.extend([OP_I32_CONST, 0x7F, OP_I32_EQ, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.append(OP_END)
        code.extend([OP_LOCAL_GET, 2, OP_GLOBAL_SET, 0])
        code.extend([OP_LOCAL_GET, 1, OP_END])
        return encode_u32_leb128(1) + encode_u32_leb128(3) + bytes([VALTYPE_I64]) + bytes(code)

    def _compile_reset_heap_helper(self) -> bytes:
        code = bytearray()
        code.append(OP_I64_CONST)
        code.extend(encode_s64_leb128(1024))
        code.extend([OP_GLOBAL_SET, 0, OP_I64_CONST])
        code.extend(encode_s64_leb128(1024))
        code.append(OP_END)
        return encode_u32_leb128(0) + bytes(code)

    def _compile_mem_load_helper(self) -> bytes:
        # param 0: byte_addr
        code = bytearray()
        code.extend([OP_LOCAL_GET, 0, OP_I64_CONST])
        code.extend(encode_s64_leb128(0))
        code.extend([OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.extend([OP_LOCAL_GET, 0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST])
        code.extend(encode_s64_leb128(65536))
        code.extend([OP_I64_MUL, OP_I64_CONST])
        code.extend(encode_s64_leb128(8))
        code.extend([OP_I64_SUB, OP_I64_GT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.extend([OP_LOCAL_GET, 0, OP_I32_WRAP_I64, OP_I64_LOAD, 0x03, 0x00, OP_END])
        return encode_u32_leb128(0) + bytes(code)

    def _compile_mem_store_helper(self) -> bytes:
        # param 0: byte_addr, param 1: val
        code = bytearray()
        code.extend([OP_LOCAL_GET, 0, OP_I64_CONST])
        code.extend(encode_s64_leb128(0))
        code.extend([OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.extend([OP_LOCAL_GET, 0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST])
        code.extend(encode_s64_leb128(65536))
        code.extend([OP_I64_MUL, OP_I64_CONST])
        code.extend(encode_s64_leb128(8))
        code.extend([OP_I64_SUB, OP_I64_GT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.extend([OP_LOCAL_GET, 0, OP_I32_WRAP_I64, OP_LOCAL_GET, 1, OP_I64_STORE_FIXED, 0x03, 0x00])
        code.extend([OP_I64_CONST, 0, OP_END])
        return encode_u32_leb128(0) + bytes(code)

    def _compile_mem_load_u8_helper(self) -> bytes:
        code = bytearray()
        code.extend([OP_LOCAL_GET, 0, OP_I64_CONST])
        code.extend(encode_s64_leb128(0))
        code.extend([OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.extend([OP_LOCAL_GET, 0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST])
        code.extend(encode_s64_leb128(65536))
        code.extend([OP_I64_MUL, OP_I64_GE_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.extend([OP_LOCAL_GET, 0, OP_I32_WRAP_I64, OP_I64_LOAD8_U, 0x00, 0x00, OP_END])
        return encode_u32_leb128(0) + bytes(code)

    def _compile_mem_store_u8_helper(self) -> bytes:
        code = bytearray()
        code.extend([OP_LOCAL_GET, 0, OP_I64_CONST])
        code.extend(encode_s64_leb128(0))
        code.extend([OP_I64_LT_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.extend([OP_LOCAL_GET, 0, OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_I64_CONST])
        code.extend(encode_s64_leb128(65536))
        code.extend([OP_I64_MUL, OP_I64_GE_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])
        code.extend([OP_LOCAL_GET, 0, OP_I32_WRAP_I64, OP_LOCAL_GET, 1, OP_I64_STORE8, 0x00, 0x00])
        code.extend([OP_I64_CONST, 0, OP_END])
        return encode_u32_leb128(0) + bytes(code)

    def _compile_memory_pages_helper(self) -> bytes:
        code = bytearray([OP_MEMORY_SIZE, 0x00, OP_I64_EXTEND_I32_U, OP_END])
        return encode_u32_leb128(0) + bytes(code)

    def _compile_fn(
        self,
        fn: Any,
        fn_indices: Dict[str, int],
        *,
        structs: Optional[Dict[str, List[Tuple[str, int]]]] = None,
        struct_strides: Optional[Dict[str, int]] = None,
        unbounded: bool = False,
    ) -> bytes:
        from skylang.forge.ast.z_nodes import (
            ZAssignStmt,
            ZBreakStmt,
            ZContinueStmt,
            ZForStmt,
            ZIfStmt,
            ZIndexExpr,
            ZLetStmt,
            ZReturnStmt,
            ZUnaryExpr,
            ZWhileStmt,
        )

        structs = structs or {}
        struct_strides = struct_strides or {}
        code = bytearray()
        locals_map: Dict[str, int] = {p.name: i for i, p in enumerate(fn.params)}
        var_types: Dict[str, Any] = {p.name: p.type_ref for p in fn.params}
        num_params = len(fn.params)
        num_locals = num_params
        ctrl_depth = 0
        loop_stack: List[Tuple[int, int]] = []  # (break_depth, continue_depth)

        def local_idx(name: str) -> int:
            nonlocal num_locals
            if name not in locals_map:
                locals_map[name] = num_locals
                num_locals += 1
            return locals_map[name]

        def emit_fuel_tick() -> None:
            if not unbounded:
                return
            code.extend([OP_GLOBAL_GET, 1, OP_I64_CONST])
            code.extend(encode_s64_leb128(1))
            code.extend([OP_I64_SUB, OP_GLOBAL_SET, 1, OP_GLOBAL_GET, 1, OP_I64_CONST])
            code.extend(encode_s64_leb128(0))
            code.extend([OP_I64_LE_S, OP_IF, BLOCKTYPE_EMPTY, OP_UNREACHABLE, OP_END])

        # Check fuel on entry for unbounded fns (catches infinite recursion)
        emit_fuel_tick()

        def resolve_addr(expr: Any) -> None:
            """Emit byte address on Wasm stack as i64 for ZIndexExpr or FieldExpr."""
            if isinstance(expr, ZIndexExpr):
                emit_i64(expr.target)
                emit_i64(expr.index)
                stride = 8
                if isinstance(expr.target, NameExpr) and expr.target.name in var_types:
                    zt = var_types[expr.target.name]
                    if zt.name in struct_strides:
                        stride = struct_strides[zt.name]
                code.append(OP_I64_CONST)
                code.extend(encode_s64_leb128(stride))
                code.append(OP_I64_MUL)
                code.append(OP_I64_ADD)
                return
            if isinstance(expr, FieldExpr):
                field_offset = None
                if isinstance(expr.target, ZIndexExpr) and isinstance(expr.target.target, NameExpr):
                    tname = expr.target.target.name
                    zt = var_types.get(tname)
                    if zt and zt.name in structs:
                        for fname, off in structs[zt.name]:
                            if fname == expr.field:
                                field_offset = off
                                break
                elif isinstance(expr.target, NameExpr):
                    zt = var_types.get(expr.target.name)
                    if zt and zt.name in structs:
                        for fname, off in structs[zt.name]:
                            if fname == expr.field:
                                field_offset = off
                                break
                if field_offset is None:
                    raise ValueError(f"cannot resolve struct offset for .{expr.field}")
                if isinstance(expr.target, ZIndexExpr):
                    resolve_addr(expr.target)
                else:
                    emit_i64(expr.target)
                code.append(OP_I64_CONST)
                code.extend(encode_s64_leb128(field_offset))
                code.append(OP_I64_ADD)
                return
            raise ValueError(f"cannot take memory address of {type(expr).__name__}")

        def emit_cond(expr: Any) -> None:
            """Emit expression leaving a single i32 (0 or 1) on the Wasm stack."""
            if isinstance(expr, LiteralExpr) and isinstance(expr.value, bool):
                code.append(0x41)  # i32.const
                code.extend(encode_s64_leb128(1 if expr.value else 0))
                return
            if isinstance(expr, ZUnaryExpr) and expr.op == "!":
                emit_cond(expr.operand)
                code.append(OP_I32_EQZ)
                return
            if isinstance(expr, BinaryExpr) and expr.op in _COND_OPS:
                if expr.op == "&&":
                    emit_cond(expr.left)
                    code.append(OP_IF)
                    code.append(0x7F)  # result i32
                    emit_cond(expr.right)
                    code.append(OP_ELSE)
                    code.append(0x41)
                    code.extend(encode_s64_leb128(0))
                    code.append(OP_END)
                    return
                if expr.op == "||":
                    emit_cond(expr.left)
                    code.append(OP_IF)
                    code.append(0x7F)  # result i32
                    code.append(0x41)
                    code.extend(encode_s64_leb128(1))
                    code.append(OP_ELSE)
                    emit_cond(expr.right)
                    code.append(OP_END)
                    return
                emit_i64(expr.left)
                emit_i64(expr.right)
                cmp_map = {
                    "==": OP_I64_EQ,
                    "!=": OP_I64_NE,
                    "<": OP_I64_LT_S,
                    "<=": OP_I64_LE_S,
                    ">": OP_I64_GT_S,
                    ">=": OP_I64_GE_S,
                }
                code.append(cmp_map[expr.op])
                return
            emit_i64(expr)
            code.append(OP_I64_CONST)
            code.extend(encode_s64_leb128(0))
            code.append(OP_I64_NE)

        def emit_i64(expr: Any) -> None:
            """Emit expression leaving a single i64 on the Wasm stack."""
            if isinstance(expr, LiteralExpr):
                if isinstance(expr.value, bool):
                    val = 1 if expr.value else 0
                elif isinstance(expr.value, int):
                    val = expr.value
                else:
                    raise ValueError(f"unsupported Wasm literal {expr.value!r}")
                code.append(OP_I64_CONST)
                code.extend(encode_s64_leb128(val))
                return
            if isinstance(expr, NameExpr):
                code.append(OP_LOCAL_GET)
                code.extend(encode_u32_leb128(local_idx(expr.name)))
                return
            if isinstance(expr, ZUnaryExpr):
                if expr.op == "-":
                    code.append(OP_I64_CONST)
                    code.extend(encode_s64_leb128(0))
                    emit_i64(expr.operand)
                    code.append(OP_I64_SUB)
                    return
                if expr.op == "!":
                    emit_cond(expr)
                    code.append(OP_I64_EXTEND_I32_U)
                    return
            if isinstance(expr, BinaryExpr):
                if expr.op in _COND_OPS:
                    emit_cond(expr)
                    code.append(OP_I64_EXTEND_I32_U)
                    return
                emit_i64(expr.left)
                emit_i64(expr.right)
                arith_map = {
                    "+": OP_I64_ADD,
                    "-": OP_I64_SUB,
                    "*": OP_I64_MUL,
                    "/": OP_I64_DIV_S,
                    "%": OP_I64_REM_S,
                }
                if expr.op not in arith_map:
                    raise ValueError(f"unsupported Wasm binary op {expr.op!r}")
                code.append(arith_map[expr.op])
                return
            if isinstance(expr, (ZIndexExpr, FieldExpr)):
                resolve_addr(expr)
                code.append(OP_CALL)
                code.extend(encode_u32_leb128(fn_indices["mem_load"]))
                return
            if isinstance(expr, CallExpr):
                if expr.function not in fn_indices:
                    raise ValueError(f"unknown Forge Wasm callee {expr.function!r}")
                if expr.function == "mem_alloc":
                    # mem_alloc(count_i64s) -> alloc(count * 8)
                    emit_i64(expr.args[0])
                    code.append(OP_I64_CONST)
                    code.extend(encode_s64_leb128(8))
                    code.append(OP_I64_MUL)
                    code.append(OP_CALL)
                    code.extend(encode_u32_leb128(fn_indices["alloc"]))
                    return
                for arg in expr.args:
                    if arg is not None:
                        emit_i64(arg)
                code.append(OP_CALL)
                code.extend(encode_u32_leb128(fn_indices[expr.function]))
                return
            raise ValueError(f"unsupported Forge Wasm expression {type(expr).__name__}")

        def emit_stmt(stmt: Any) -> None:
            nonlocal ctrl_depth
            if isinstance(stmt, ZLetStmt):
                if stmt.type_ref is not None:
                    var_types[stmt.binding] = stmt.type_ref
                emit_i64(stmt.value)
                idx = local_idx(stmt.binding)
                code.append(OP_LOCAL_SET)
                code.extend(encode_u32_leb128(idx))
            elif isinstance(stmt, ZAssignStmt):
                if stmt.is_deref:
                    raise ValueError("Forge Wasm does not support raw pointer deref assignments")
                if isinstance(stmt.target, (ZIndexExpr, FieldExpr)):
                    addr_tmp = local_idx(f"__addr_{num_locals}")
                    resolve_addr(stmt.target)
                    code.append(OP_LOCAL_SET)
                    code.extend(encode_u32_leb128(addr_tmp))
                    code.append(OP_LOCAL_GET)
                    code.extend(encode_u32_leb128(addr_tmp))
                    if stmt.op == "=":
                        emit_i64(stmt.value)
                    else:
                        code.append(OP_LOCAL_GET)
                        code.extend(encode_u32_leb128(addr_tmp))
                        code.append(OP_CALL)
                        code.extend(encode_u32_leb128(fn_indices["mem_load"]))
                        emit_i64(stmt.value)
                        arith_map = {
                            "+=": OP_I64_ADD,
                            "-=": OP_I64_SUB,
                            "*=": OP_I64_MUL,
                            "/=": OP_I64_DIV_S,
                            "%=": OP_I64_REM_S,
                        }
                        code.append(arith_map[stmt.op])
                    code.append(OP_CALL)
                    code.extend(encode_u32_leb128(fn_indices["mem_store"]))
                    code.append(OP_DROP)
                    return
                if not isinstance(stmt.target, NameExpr):
                    raise ValueError("Forge Wasm assignment target must be variable, index, or field")
                idx = local_idx(stmt.target.name)
                if stmt.op == "=":
                    emit_i64(stmt.value)
                else:
                    emit_i64(
                        BinaryExpr(
                            left=NameExpr(stmt.target.name),
                            op=stmt.op[:-1],
                            right=stmt.value,
                        )
                    )
                code.append(OP_LOCAL_SET)
                code.extend(encode_u32_leb128(idx))
            elif isinstance(stmt, ZIfStmt):
                emit_cond(stmt.condition)
                code.append(OP_IF)
                code.append(BLOCKTYPE_EMPTY)
                ctrl_depth += 1
                for s in stmt.then_body:
                    emit_stmt(s)
                if stmt.else_body:
                    code.append(OP_ELSE)
                    for s in stmt.else_body:
                        emit_stmt(s)
                code.append(OP_END)
                ctrl_depth -= 1
            elif isinstance(stmt, ZWhileStmt):
                code.append(OP_BLOCK)
                code.append(BLOCKTYPE_EMPTY)
                ctrl_depth += 1
                break_depth = ctrl_depth
                code.append(OP_LOOP)
                code.append(BLOCKTYPE_EMPTY)
                ctrl_depth += 1
                continue_depth = ctrl_depth
                emit_cond(stmt.condition)
                code.append(OP_I32_EQZ)
                code.append(OP_BR_IF)
                code.extend(encode_u32_leb128(ctrl_depth - break_depth))
                emit_fuel_tick()
                loop_stack.append((break_depth, continue_depth))
                for s in stmt.body:
                    emit_stmt(s)
                loop_stack.pop()
                code.append(OP_BR)
                code.extend(encode_u32_leb128(ctrl_depth - continue_depth))
                code.append(OP_END)
                ctrl_depth -= 1
                code.append(OP_END)
                ctrl_depth -= 1
            elif isinstance(stmt, ZForStmt):
                idx = local_idx(stmt.var_name)
                end_tmp = local_idx(f"__end_{stmt.var_name}_{num_locals}")
                emit_i64(stmt.start_expr)
                code.append(OP_LOCAL_SET)
                code.extend(encode_u32_leb128(idx))
                emit_i64(stmt.end_expr)
                code.append(OP_LOCAL_SET)
                code.extend(encode_u32_leb128(end_tmp))
                code.append(OP_BLOCK)
                code.append(BLOCKTYPE_EMPTY)
                ctrl_depth += 1
                break_depth = ctrl_depth
                code.append(OP_LOOP)
                code.append(BLOCKTYPE_EMPTY)
                ctrl_depth += 1
                loop_depth = ctrl_depth
                code.append(OP_LOCAL_GET)
                code.extend(encode_u32_leb128(idx))
                code.append(OP_LOCAL_GET)
                code.extend(encode_u32_leb128(end_tmp))
                code.append(OP_I64_GE_S)
                code.append(OP_BR_IF)
                code.extend(encode_u32_leb128(ctrl_depth - break_depth))
                emit_fuel_tick()
                code.append(OP_BLOCK)
                code.append(BLOCKTYPE_EMPTY)
                ctrl_depth += 1
                cont_block_depth = ctrl_depth
                loop_stack.append((break_depth, cont_block_depth))
                for s in stmt.body:
                    emit_stmt(s)
                loop_stack.pop()
                code.append(OP_END)
                ctrl_depth -= 1
                code.append(OP_LOCAL_GET)
                code.extend(encode_u32_leb128(idx))
                code.append(OP_I64_CONST)
                code.extend(encode_s64_leb128(1))
                code.append(OP_I64_ADD)
                code.append(OP_LOCAL_SET)
                code.extend(encode_u32_leb128(idx))
                code.append(OP_BR)
                code.extend(encode_u32_leb128(ctrl_depth - loop_depth))
                code.append(OP_END)
                ctrl_depth -= 1
                code.append(OP_END)
                ctrl_depth -= 1
            elif isinstance(stmt, ZBreakStmt):
                if not loop_stack:
                    raise ValueError("break outside loop")
                bd, _ = loop_stack[-1]
                code.append(OP_BR)
                code.extend(encode_u32_leb128(ctrl_depth - bd))
            elif isinstance(stmt, ZContinueStmt):
                if not loop_stack:
                    raise ValueError("continue outside loop")
                _, cd = loop_stack[-1]
                code.append(OP_BR)
                code.extend(encode_u32_leb128(ctrl_depth - cd))
            elif isinstance(stmt, ZReturnStmt):
                if stmt.value is not None:
                    emit_i64(stmt.value)
                else:
                    code.append(OP_I64_CONST)
                    code.extend(encode_s64_leb128(0))
                code.append(OP_RETURN)
            else:
                raise ValueError(f"unsupported Forge Wasm statement {type(stmt).__name__}")

        for s in fn.body:
            emit_stmt(s)

        # Stack-valid fallback return i64
        code.append(OP_I64_CONST)
        code.extend(encode_s64_leb128(0))
        code.append(OP_END)

        extra_locals = num_locals - num_params
        local_entries = (
            encode_u32_leb128(1) + encode_u32_leb128(extra_locals) + bytes([VALTYPE_I64])
            if extra_locals > 0
            else encode_u32_leb128(0)
        )
        return local_entries + bytes(code)


def compile_forge_module(module: Any) -> bytes:
    """Compile a Forge ZModule AST directly to a multi-function IEEE .wasm binary."""
    return ForgeWasmCompiler().compile_module(module)


def compile_forge_to_wasm(module: Any) -> Tuple[str, bytes]:
    """Lower a Forge ZModule to Clay (.ly) IR and compile to IEEE .wasm binary."""
    from skylang.forge.lowering.z_to_y import lower_z_to_clay_source

    clay_src = lower_z_to_clay_source(module)
    wasm_bytes = compile_forge_module(module)
    return clay_src, wasm_bytes
