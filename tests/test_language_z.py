"""Unit tests for Language Z (The Forge) parser and AST generation."""

import pytest
from skylang.forge.parser import parse_z_source
from skylang.forge.ast.z_nodes import (
    ZModule,
    ZRegisterDecl,
    ZStructDecl,
    ZFnDecl,
    ZConstDecl,
    ZLetStmt,
    ZRegionStmt,
    ZUnsafeStmt,
    ZAsmStmt,
)


def test_parse_z_module_header():
    src = "module z.hardware.uart"
    mod = parse_z_source(src)
    assert isinstance(mod, ZModule)
    assert mod.name == "z.hardware.uart"


def test_parse_z_register_decl():
    src = """
    module z.hardware
    register UART_DR: u32 @mmio(0x09000000);
    register R0: u64 @register("x0");
    """
    mod = parse_z_source(src)
    assert len(mod.items) == 2
    reg1, reg2 = mod.items[0], mod.items[1]
    assert isinstance(reg1, ZRegisterDecl)
    assert reg1.name == "UART_DR"
    assert reg1.mmio_addr == 0x09000000

    assert isinstance(reg2, ZRegisterDecl)
    assert reg2.name == "R0"
    assert reg2.reg_name == "x0"


def test_parse_z_struct_aligned_and_packed():
    src = """
    module z.types

    @align(16)
    struct Vector4 {
        x: f32;
        y: f32;
        z: f32;
        w: f32;
    }

    @packed
    struct Header {
        magic: u16;
        seq: u32;
    }
    """
    mod = parse_z_source(src)
    s1, s2 = mod.items[0], mod.items[1]
    assert isinstance(s1, ZStructDecl)
    assert s1.name == "Vector4"
    assert s1.align == 16
    assert len(s1.fields) == 4

    assert isinstance(s2, ZStructDecl)
    assert s2.name == "Header"
    assert s2.is_packed is True


def test_parse_z_fn_with_region_linear_and_asm():
    src = """
    module z.sys

    pub fn write_serial(buf: *u8, len: u64) -> u64 {
        region FrameArena {
            linear let mut lock: Lock = acquire_lock();
            unsafe {
                asm!("nop");
            }
        }
        return len;
    }
    """
    mod = parse_z_source(src)
    fn = mod.items[0]
    assert isinstance(fn, ZFnDecl)
    assert fn.name == "write_serial"
    assert len(fn.params) == 2
    assert fn.params[0].type_ref.is_pointer is True

    body = fn.body
    assert isinstance(body[0], ZRegionStmt)
    region_body = body[0].body
    let_stmt = region_body[0]
    assert isinstance(let_stmt, ZLetStmt)
    assert let_stmt.is_linear is True
    assert let_stmt.is_mutable is True

    unsafe_stmt = region_body[1]
    assert isinstance(unsafe_stmt, ZUnsafeStmt)
    asm_stmt = unsafe_stmt.body[0]
    assert isinstance(asm_stmt, ZAsmStmt)
    assert asm_stmt.instruction == "nop"


def test_parse_z_forge_compile_time_blocks():
    src = """
    module z.crypto

    forge fn build_table() -> u32 {
        return 0xEDB88320;
    }

    const TABLE_VAL: u32 = forge build_table();
    """
    mod = parse_z_source(src)
    forge_fn = mod.items[0]
    assert isinstance(forge_fn, ZFnDecl)
    assert forge_fn.is_forge is True

    const_decl = mod.items[1]
    assert isinstance(const_decl, ZConstDecl)
    assert const_decl.is_forge is True
