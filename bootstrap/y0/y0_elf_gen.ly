// Self-hosted Native ELF Binary Emitter in Language Y (y0_elf_gen.ly).
// Translates VM bytecode instruction arrays directly into native executable ELF binaries.
// Supports both AArch64 (default) and x86_64 code generation.
// Fits within strict M6g-B thin constraints (≤3 params / ≤1 local per fn).
//
// Mouth A: subject insn words live at elf_gen_subject_slot() (stride 8), not
// VM addr 0 — native AOT of this compiler cannot plant over the inst-byte mirror.
// Emitted ELF bytes land at elf_gen_out_slot() in the VM harness; native seed
// uses elf_gen_native_out_slot() (see emit_stdout_bytes / build_elf_gen_seed.py).
// G2: AArch64 seeds x12/x13 to ELF stack top and translates CALL/RET onto that
// stack (host aot_compiler convention). Hardware BL/x30 cannot nest Call2.
// See docs/MOUTH_A_ELF_GEN_GAP.md.

fn elf_gen_subject_slot() {
  let k = 25000
  let k2 = k + k
  let k4 = k2 + k2
  return k4 + k4
}

fn elf_gen_out_slot() {
  return 10000
}

// Mouth A-seed: native vm_image inst mirror can cover low linear addrs — emit high.
fn elf_gen_native_out_slot() {
  let k = 25000
  let k2 = k + k
  let k4 = k2 + k2
  let k8 = k4 + k4
  return k8 + k8
}

// Shifts represented via multiplication by powers of 2 (no native shift opcodes)
fn shl8(v: Int) {
  let v2 = v + v
  let v4 = v2 + v2
  let v8 = v4 + v4
  let v16 = v8 + v8
  let v32 = v16 + v16
  let v64 = v32 + v32
  let v128 = v64 + v64
  return v128 + v128
}

fn shl16(v: Int) {
  return shl8(shl8(v))
}

fn shl32(v: Int) {
  return shl16(shl16(v))
}

// 64-bit constant builder to bypass LXB 16-bit immediate truncation
fn const64(p0: Int, p1: Int, p2: Int, p3: Int) {
  let w_low = p0 + shl16(p1)
  let w_high = p2 + shl16(p3)
  return w_low + shl32(w_high)
}

// Shift-left by 5 bits (multiplication by 32) using an addition chain (no * operator)
fn mul32(v: Int) {
  let v2 = v + v
  let v4 = v2 + v2
  let v8 = v4 + v4
  let v16 = v8 + v8
  return v16 + v16
}

// Write the 120-byte ELF64 + Program Header structure into memory
fn emit_elf_headers(out_ptr: Int, code_size: Int, is_arm: Int) {
  let base_addr = const64(0, 64, 0, 0) // 0x400000
  let entry_addr = base_addr + 120
  let total_size = 120 + code_size

  // Word 0: e_ident magic: 0x7f, 'E', 'L', 'F', 2 (64-bit), 1 (LSB), 1 (Version), 0 (OSABI)
  let w0_val = const64(17791, 17996, 258, 1)
  let _w0 = poke(out_ptr, 0, w0_val)
  
  // Word 1: e_ident padding (8 bytes of 0)
  let _w1 = poke(out_ptr, 8, 0)

  // Word 2: e_type (2) + e_machine (183 for AArch64 / 62 for x86_64) + e_version (1)
  let w2_val = match is_arm {
    1 => const64(2, 183, 1, 0),
    0 => const64(2, 62, 1, 0)
  }
  let _w2 = poke(out_ptr, 16, w2_val)

  // Word 3: e_entry point address
  let _w3 = poke(out_ptr, 24, entry_addr)

  // Word 4: e_phoff (64 bytes offset to program headers)
  let _w4 = poke(out_ptr, 32, 64)

  // Word 5: e_shoff (0 section header offset)
  let _w5 = poke(out_ptr, 40, 0)

  // Word 6: e_flags (0) + e_ehsize (64) + e_phentsize (56)
  let w6_val = const64(0, 0, 64, 56)
  let _w6 = poke(out_ptr, 48, w6_val)

  // Word 7: e_phnum (1) + e_shentsize (0) + e_shnum (0) + e_shstrndx (0)
  let _w7 = poke(out_ptr, 56, 1)

  // Word 8: p_type (1 = PT_LOAD) + p_flags (7 = PF_R | PF_W | PF_X)
  let w8_val = const64(1, 0, 7, 0)
  let _w8 = poke(out_ptr, 64, w8_val)

  // Word 9: p_offset (0)
  let _w9 = poke(out_ptr, 72, 0)

  // Word 10: p_vaddr (0x400000)
  let _w10 = poke(out_ptr, 80, base_addr)

  // Word 11: p_paddr (0x400000)
  let _w11 = poke(out_ptr, 88, base_addr)

  // Word 12: p_filesz (total size in file)
  let _w12 = poke(out_ptr, 96, total_size)

  // Word 13: p_memsz (total size in memory - map dynamic heap up to 3MB)
  let mem_size = const64(0, 48, 0, 0) // 3MB
  let memsz = match total_size > mem_size {
    1 => total_size,
    0 => mem_size
  }
  let _w13 = poke(out_ptr, 104, memsz)

  // Word 14: p_align (64KB alignment = 0x10000 = 65536)
  let _w14 = poke(out_ptr, 112, 65536)

  return 120
}

fn shl3(v: Int) {
  let v2 = v + v
  let v4 = v2 + v2
  return v4 + v4
}

fn shl4(v: Int) {
  let v2 = v + v
  let v4 = v2 + v2
  let v8 = v4 + v4
  return v8 + v8
}

fn shl6(v: Int) {
  let v2 = v + v
  let v4 = v2 + v2
  let v8 = v4 + v4
  let v16 = v8 + v8
  let v32 = v16 + v16
  return v32 + v32
}

fn shl10(v: Int) {
  let v2 = v + v
  let v4 = v2 + v2
  return shl8(v4)
}

fn shl12(v: Int) {
  return shl8(shl4(v))
}

fn shl20(v: Int) {
  return shl16(shl4(v))
}

fn shl24(v: Int) {
  return shl16(shl8(v))
}

fn shl_k(v: Int, k: Int) {
  return match k {
    56 => shl32(shl24(v)),
    48 => shl32(shl16(v)),
    40 => shl32(shl8(v)),
    32 => shl32(v),
    24 => shl24(v),
    16 => shl16(v),
    8 => shl8(v),
    0 => v,
    _ => v
  }
}

fn init_div_table(table_ptr: Int) {
  return init_div_table_step(table_ptr, 0, 1, 1)
}

fn init_div_table_step(table_ptr: Int, i: Int, p: Int, count: Int) {
  let _s0 = poke(table_ptr, shl4(i), p)
  let _s1 = poke(table_ptr, shl4(i) + 8, count)
  return match i >= 62 {
    1 => 0,
    0 => init_div_table_step(table_ptr, i + 1, p + p, count + count)
  }
}

fn div_power2(v: Int, m: Int, ctx_ptr: Int) {
  let pos_v = match v < 0 {
    1 => v + const64(0, 0, 0, 16384),
    0 => v
  }
  let _s0 = poke(ctx_ptr, 72, m)
  let _s1 = poke(ctx_ptr, 80, pos_v)
  let _s2 = poke(ctx_ptr, 88, 0)
  let max_j = 62 - m
  let q = div_power2_loop(max_j, ctx_ptr)
  return match v < 0 {
    1 => q - peek(peek(ctx_ptr, 64), shl4(max_j)),
    0 => q
  }
}

fn div_power2_loop(j: Int, ctx_ptr: Int) {
  let v = peek(ctx_ptr, 80)
  let q = peek(ctx_ptr, 88)
  let m = peek(ctx_ptr, 72)
  let i = j + m
  let table_ptr = peek(ctx_ptr, 64)
  let p = peek(table_ptr, shl4(i))
  let count = peek(table_ptr, shl4(j) + 8)
  let next_v = match v >= p {
    1 => v - p,
    0 => v
  }
  let next_q = match v >= p {
    1 => q + count,
    0 => q
  }
  let _s0 = poke(ctx_ptr, 80, next_v)
  let _s1 = poke(ctx_ptr, 88, next_q)
  return match j > 0 {
    1 => div_power2_loop(j - 1, ctx_ptr),
    0 => next_q
  }
}

fn and_ff(v: Int, ctx_ptr: Int) {
  return v - shl8(div_power2(v, 8, ctx_ptr))
}

fn and_fff(v: Int, ctx_ptr: Int) {
  return v - shl12(div_power2(v, 12, ctx_ptr))
}

fn and_ffff(v: Int, ctx_ptr: Int) {
  return v - shl16(div_power2(v, 16, ctx_ptr))
}

fn and_7(v: Int) {
  return match v >= 8 {
    1 => v - 8,
    0 => v
  }
}

fn sign_extend_16(v: Int) {
  return match v >= 32768 {
    1 => v - 65536,
    0 => v
  }
}

fn decode_is_imm(word: Int) {
  let bit31 = shl16(shl8(128))
  return match word >= bit31 {
    1 => 1,
    0 => 0
  }
}

fn clear_is_imm(word: Int, is_imm: Int) {
  let bit31 = shl16(shl8(128))
  return match is_imm {
    1 => word - bit31,
    0 => word
  }
}

fn decode_to_heap(word: Int, ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let is_imm = decode_is_imm(word)
  let _s0 = poke(scratch_ptr, 40, is_imm)
  
  let word_no_imm = clear_is_imm(word, is_imm)
  let op = div_power2(word_no_imm, 24, ctx_ptr)
  let _s1 = poke(scratch_ptr, 0, op)
  
  let rem24 = word_no_imm - shl24(op)
  let field1 = div_power2(rem24, 20, ctx_ptr)
  let rem20 = rem24 - shl20(field1)
  let field2 = div_power2(rem20, 16, ctx_ptr)
  let rem16 = rem20 - shl16(field2)
  
  let rt = div_power2(rem16, 12, ctx_ptr)
  let imm = sign_extend_16(rem16)
  
  let _s_rd = match op == 33 {
    1 => poke(scratch_ptr, 8, 0),
    0 => poke(scratch_ptr, 8, field1)
  }
  let _s_rs = match op == 33 {
    1 => poke(scratch_ptr, 16, field1),
    0 => poke(scratch_ptr, 16, field2)
  }
  let _s_rt = match op == 33 {
    1 => poke(scratch_ptr, 24, field2),
    0 => match is_imm {
      1 => poke(scratch_ptr, 24, 0),
      0 => poke(scratch_ptr, 24, rt)
    }
  }
  let _s_imm = match op == 33 {
    1 => poke(scratch_ptr, 32, imm),
    0 => match is_imm {
      1 => poke(scratch_ptr, 32, imm),
      0 => poke(scratch_ptr, 32, 0)
    }
  }
  return 0
}

fn extract_bytes_to_heap(word: Int, ptr: Int, ctx_ptr: Int) {
  let b0 = and_ff(word, ctx_ptr)
  let w1 = div_power2(word, 8, ctx_ptr)
  let b1 = and_ff(w1, ctx_ptr)
  let w2 = div_power2(w1, 8, ctx_ptr)
  let b2 = and_ff(w2, ctx_ptr)
  let w3 = div_power2(w2, 8, ctx_ptr)
  let b3 = and_ff(w3, ctx_ptr)
  let w4 = div_power2(w3, 8, ctx_ptr)
  let b4 = and_ff(w4, ctx_ptr)
  let w5 = div_power2(w4, 8, ctx_ptr)
  let b5 = and_ff(w5, ctx_ptr)
  let w6 = div_power2(w5, 8, ctx_ptr)
  let b6 = and_ff(w6, ctx_ptr)
  let b7 = div_power2(w6, 8, ctx_ptr)
  let _s0 = poke(ptr, 0, b0)
  let _s1 = poke(ptr, 8, b1)
  let _s2 = poke(ptr, 16, b2)
  let _s3 = poke(ptr, 24, b3)
  let _s4 = poke(ptr, 32, b4)
  let _s5 = poke(ptr, 40, b5)
  let _s6 = poke(ptr, 48, b6)
  let _s7 = poke(ptr, 56, b7)
  return 0
}

fn update_byte_in_word(word: Int, idx: Int, val: Int, ctx_ptr: Int) {
  let ptr = peek(ctx_ptr, 48)
  let _ext = extract_bytes_to_heap(word, ptr, ctx_ptr)
  let _upd = poke(ptr, shl3(idx), val)
  let b0 = peek(ptr, 0)
  let b1 = peek(ptr, 8)
  let b2 = peek(ptr, 16)
  let b3 = peek(ptr, 24)
  let b4 = peek(ptr, 32)
  let b5 = peek(ptr, 40)
  let b6 = peek(ptr, 48)
  let b7 = peek(ptr, 56)
  return b0 + shl8(b1) + shl16(b2) + shl24(b3) + shl32(b4 + shl8(b5) + shl16(b6) + shl24(b7))
}

fn rem8_loop(v: Int) {
  return match v >= 8 {
    1 => rem8_loop(v - 8),
    0 => v
  }
}
fn rem8(v: Int) {
  return rem8_loop(v)
}

fn write_byte(off: Int, val: Int, ctx_ptr: Int) {
  let base = peek(ctx_ptr, 16)
  let align_off = off - rem8(off)
  let word = peek(base, align_off)
  let byte_idx = off - align_off
  let new_word = update_byte_in_word(word, byte_idx, val, ctx_ptr)
  let _p = poke(base, align_off, new_word)
  return 0
}

fn write_bytes(off: Int, val: Int, len: Int, ctx_ptr: Int) {
  let _s0 = poke(ctx_ptr, 96, val)
  let _s1 = poke(ctx_ptr, 104, len)
  return write_bytes_loop(off, ctx_ptr)
}

fn write_bytes_loop(off: Int, ctx_ptr: Int) {
  let len = peek(ctx_ptr, 104)
  return match len > 0 {
    1 => write_bytes_step(off, ctx_ptr),
    0 => 0
  }
}

fn write_bytes_step(off: Int, ctx_ptr: Int) {
  let val = peek(ctx_ptr, 96)
  let len = peek(ctx_ptr, 104)
  let b = and_ff(val, ctx_ptr)
  let _w = write_byte(off, b, ctx_ptr)
  let next_val = div_power2(val, 8, ctx_ptr)
  let _s0 = poke(ctx_ptr, 96, next_val)
  let _s1 = poke(ctx_ptr, 104, len - 1)
  return write_bytes_loop(off + 1, ctx_ptr)
}

fn get_instruction_bytes_len(scratch_ptr: Int, is_arm: Int, ctx_ptr: Int) {
  let op = peek(scratch_ptr, 0)
  let imm = peek(scratch_ptr, 32)
  let is_imm = peek(scratch_ptr, 40)
  return match is_arm {
    1 => get_arm64_bytes_len(op, imm, is_imm, ctx_ptr),
    0 => get_x86_bytes_len(op, imm, is_imm, scratch_ptr, ctx_ptr)
  }
}

fn get_arm64_bytes_len(op: Int, imm: Int, is_imm: Int, ctx_ptr: Int) {
  let words = match op {
    1 => 1,
    2 => get_arm64_load_imm_words(imm, ctx_ptr),
    3 => 1,
    16 => 1,
    17 => 1,
    18 => 1,
    19 => 1,
    32 => 1,
    33 => 2,
    48 => 3,
    49 => 2,
    127 => get_arm64_syscall_words(imm),
    _ => 1
  }
  return mul4(words)
}

fn get_arm64_load_imm_words(imm: Int, ctx_ptr: Int) {
  let is_simple = match imm >= 0 {
    1 => match imm <= 65535 {
      1 => 1,
      0 => 0
    },
    0 => 0
  }
  return match is_simple {
    1 => 1,
    0 => get_arm64_load_imm_words_complex(imm, ctx_ptr)
  }
}

fn get_arm64_load_imm_words_complex(imm: Int, ctx_ptr: Int) {
  let h1 = div_power2(imm, 16, ctx_ptr)
  let h2 = div_power2(h1, 16, ctx_ptr)
  let h3 = div_power2(h2, 16, ctx_ptr)
  let c1 = match and_ffff(h1, ctx_ptr) != 0 { 1 => 1, 0 => 0 }
  let c2 = match and_ffff(h2, ctx_ptr) != 0 { 1 => 1, 0 => 0 }
  let c3 = match and_ffff(h3, ctx_ptr) != 0 { 1 => 1, 0 => 0 }
  return 1 + c1 + c2 + c3
}

fn get_arm64_syscall_words(sys_code: Int) {
  return match sys_code {
    1 => 7,
    5 => 3,
    3 => 5,
    4 => 1,
    6 => 2,
    8 => 7,
    9 => 5,
    10 => 18,
    _ => 3
  }
}

fn mul4(v: Int) {
  let v2 = v + v
  return v2 + v2
}

fn get_x86_bytes_len(op: Int, imm: Int, is_imm: Int, scratch_ptr: Int, ctx_ptr: Int) {
  let rd = peek(scratch_ptr, 8)
  let rs = peek(scratch_ptr, 16)
  return match op {
    1 => get_x86_load_len(imm, is_imm, rs),
    2 => 10,
    3 => get_x86_store_len(imm, is_imm, rd),
    16 => match is_imm { 1 => 7, 0 => 3 },
    17 => 7,
    18 => match is_imm { 1 => 7, 0 => 3 },
    19 => 7,
    32 => match is_imm { 1 => 13, 0 => 3 },
    33 => 9,
    48 => match is_imm { 1 => 13, 0 => 3 },
    49 => 1,
    127 => get_x86_syscall_len(imm),
    _ => 1
  }
}

fn get_x86_load_len(imm: Int, is_imm: Int, rs: Int) {
  let offset = match is_imm {
    1 => imm,
    0 => 0
  }
  let is_sp = match rs == 12 {
    1 => 1,
    0 => 0
  }
  return match offset == 0 {
    1 => match is_sp {
      1 => 4,
      0 => 3
    },
    0 => match is_sp {
      1 => 8,
      0 => 7
    }
  }
}

fn get_x86_store_len(imm: Int, is_imm: Int, rd: Int) {
  let offset = match is_imm {
    1 => imm,
    0 => 0
  }
  let is_sp = match rd == 12 {
    1 => 1,
    0 => 0
  }
  return match offset == 0 {
    1 => match is_sp {
      1 => 4,
      0 => 3
    },
    0 => match is_sp {
      1 => 8,
      0 => 7
    }
  }
}

fn get_x86_syscall_len(sys_code: Int) {
  return match sys_code {
    1 => 22,
    5 => 7,
    3 => 16,
    4 => 7,
    6 => 15,
    8 => 7,
    9 => 7,
    10 => 54,
    _ => 54
  }
}

fn get_x86_reg(r: Int) {
  return match r {
    0 => 0,
    1 => 7,
    2 => 6,
    3 => 2,
    4 => 1,
    5 => 8,
    6 => 9,
    7 => 10,
    8 => 13,
    9 => 14,
    10 => 15,
    11 => 12,
    12 => 4,
    13 => 5,
    14 => 3,
    _ => 0
  }
}

fn x86_encode_rex(w: Int, r: Int, b: Int) {
  let r_bit = match r >= 8 { 1 => 4, 0 => 0 }
  let b_bit = match b >= 8 { 1 => 1, 0 => 0 }
  let w_bit = match w { 1 => 8, 0 => 0 }
  let rex = 64 + w_bit + r_bit + b_bit
  return rex
}

fn x86_modrm_byte(mod: Int, reg: Int, rm: Int) {
  let part_mod = shl6(and_3(mod))
  let part_reg = shl3(and_7(reg))
  let part_rm = and_7(rm)
  return part_mod + part_reg + part_rm
}

fn and_3(v: Int) {
  return v
}

fn emit_x86_sys_print(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let _w0 = write_byte(out_ptr, off, 87, ptr, ctx_ptr)
  let w1 = 72 + shl8(137) + shl16(230)
  let _w1 = write_bytes(out_ptr, off + 1, w1, 3, ptr, ctx_ptr)
  let w2 = 191 + shl8(1)
  let _w2 = write_bytes(out_ptr, off + 4, w2, 2, ptr, ctx_ptr)
  let _w2b = write_bytes(out_ptr, off + 6, 0, 3, ptr, ctx_ptr)
  let w3 = 186 + shl8(1)
  let _w3 = write_bytes(out_ptr, off + 9, w3, 2, ptr, ctx_ptr)
  let _w3b = write_bytes(out_ptr, off + 11, 0, 3, ptr, ctx_ptr)
  let w4 = 184 + shl8(1)
  let _w4 = write_bytes(out_ptr, off + 14, w4, 2, ptr, ctx_ptr)
  let _w4b = write_bytes(out_ptr, off + 16, 0, 3, ptr, ctx_ptr)
  let w5 = 15 + shl8(5)
  let _w5 = write_bytes(out_ptr, off + 19, w5, 2, ptr, ctx_ptr)
  let _w6 = write_byte(out_ptr, off + 21, 95, ptr, ctx_ptr)
  return 22
}

fn emit_x86_sys_exit(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let w1 = 184 + shl8(60)
  let _w1 = write_bytes(out_ptr, off, w1, 2, ptr, ctx_ptr)
  let _w1b = write_bytes(out_ptr, off + 2, 0, 3, ptr, ctx_ptr)
  let w2 = 15 + shl8(5)
  let _w2 = write_bytes(out_ptr, off + 5, w2, 2, ptr, ctx_ptr)
  return 7
}

fn emit_x86_sys_assert(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let w1 = 72 + shl8(131) + shl16(255) + shl24(0)
  let _w1 = write_bytes(out_ptr, off, w1, 4, ptr, ctx_ptr)
  let w2 = 117 + shl8(12)
  let _w2 = write_bytes(out_ptr, off + 4, w2, 2, ptr, ctx_ptr)
  let w3 = 72 + shl8(137) + shl16(247)
  let _w3 = write_bytes(out_ptr, off + 6, w3, 3, ptr, ctx_ptr)
  let w4 = 184 + shl8(60)
  let _w4 = write_bytes(out_ptr, off + 9, w4, 2, ptr, ctx_ptr)
  let _w4b = write_bytes(out_ptr, off + 11, 0, 3, ptr, ctx_ptr)
  let w5 = 15 + shl8(5)
  let _w5 = write_bytes(out_ptr, off + 14, w5, 2, ptr, ctx_ptr)
  return 16
}

fn emit_x86_sys_alloc(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let w1 = 72 + shl8(199) + shl16(192)
  let _w1 = write_bytes(out_ptr, off, w1, 3, ptr, ctx_ptr)
  let _w1b = write_bytes(out_ptr, off + 3, 0, 2, ptr, ctx_ptr)
  let _w1c = write_bytes(out_ptr, off + 5, 96, 1, ptr, ctx_ptr)
  let _w1d = write_byte(out_ptr, off + 6, 0, ptr, ctx_ptr)
  return 7
}

fn emit_x86_sys_isneg(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let w1 = 49 + shl8(192)
  let _w1 = write_bytes(out_ptr, off, w1, 2, ptr, ctx_ptr)
  let w2 = 72 + shl8(131) + shl16(255) + shl24(0)
  let _w2 = write_bytes(out_ptr, off + 2, w2, 4, ptr, ctx_ptr)
  let w3 = 121 + shl8(7)
  let _w3 = write_bytes(out_ptr, off + 6, w3, 2, ptr, ctx_ptr)
  let w4 = 72 + shl8(199) + shl16(192) + shl24(1)
  let _w4 = write_bytes(out_ptr, off + 8, w4, 4, ptr, ctx_ptr)
  let _w4b = write_bytes(out_ptr, off + 12, 0, 3, ptr, ctx_ptr)
  return 15
}

fn emit_x86_sys_fork(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let w1 = 184 + shl8(57)
  let _w1 = write_bytes(out_ptr, off, w1, 2, ptr, ctx_ptr)
  let _w1b = write_bytes(out_ptr, off + 2, 0, 3, ptr, ctx_ptr)
  let w2 = 15 + shl8(5)
  let _w2 = write_bytes(out_ptr, off + 5, w2, 2, ptr, ctx_ptr)
  return 7
}

fn emit_x86_sys_execve(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let w1 = 184 + shl8(59)
  let _w1 = write_bytes(out_ptr, off, w1, 2, ptr, ctx_ptr)
  let _w1b = write_bytes(out_ptr, off + 2, 0, 3, ptr, ctx_ptr)
  let w2 = 15 + shl8(5)
  let _w2 = write_bytes(out_ptr, off + 5, w2, 2, ptr, ctx_ptr)
  return 7
}

fn emit_x86_sys_waitpid(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let w1 = 72 + shl8(131) + shl16(236) + shl24(8)
  let _w1 = write_bytes(out_ptr, off, w1, 4, ptr, ctx_ptr)
  let w2 = 72 + shl8(137) + shl16(230)
  let _w2 = write_bytes(out_ptr, off + 4, w2, 3, ptr, ctx_ptr)
  let w3 = 49 + shl8(210)
  let _w3 = write_bytes(out_ptr, off + 7, w3, 2, ptr, ctx_ptr)
  let w4 = 69 + shl8(49) + shl16(210)
  let _w4 = write_bytes(out_ptr, off + 9, w4, 3, ptr, ctx_ptr)
  let w5 = 72 + shl8(199) + shl16(192) + shl24(61)
  let _w5 = write_bytes(out_ptr, off + 12, w5, 4, ptr, ctx_ptr)
  let _w5b = write_bytes(out_ptr, off + 16, 0, 3, ptr, ctx_ptr)
  let w6 = 15 + shl8(5)
  let _w6 = write_bytes(out_ptr, off + 19, w6, 2, ptr, ctx_ptr)
  let w7 = 72 + shl8(133) + shl16(192)
  let _w7 = write_bytes(out_ptr, off + 21, w7, 3, ptr, ctx_ptr)
  let w8 = 120 + shl8(18)
  let _w8 = write_bytes(out_ptr, off + 24, w8, 2, ptr, ctx_ptr)
  let w9 = 139 + shl8(52) + shl16(36)
  let _w9 = write_bytes(out_ptr, off + 26, w9, 3, ptr, ctx_ptr)
  let w10 = 64 + shl8(246) + shl16(198) + shl24(127)
  let _w10 = write_bytes(out_ptr, off + 29, w10, 4, ptr, ctx_ptr)
  let w11 = 117 + shl8(8)
  let _w11 = write_bytes(out_ptr, off + 33, w11, 2, ptr, ctx_ptr)
  let w12 = 193 + shl8(238) + shl16(8)
  let _w12 = write_bytes(out_ptr, off + 35, w12, 3, ptr, ctx_ptr)
  let w13 = 72 + shl8(137) + shl16(240)
  let _w13 = write_bytes(out_ptr, off + 38, w13, 3, ptr, ctx_ptr)
  let w14 = 235 + shl8(7)
  let _w14 = write_bytes(out_ptr, off + 41, w14, 2, ptr, ctx_ptr)
  let w15 = 72 + shl8(199) + shl16(192) + shl24(255)
  let _w15 = write_bytes(out_ptr, off + 43, w15, 4, ptr, ctx_ptr)
  let _w15b = write_bytes(out_ptr, off + 47, 255 + shl8(255) + shl16(255), 3, ptr, ctx_ptr)
  let w16 = 72 + shl8(131) + shl16(196) + shl24(8)
  let _w16 = write_bytes(out_ptr, off + 50, w16, 4, ptr, ctx_ptr)
  return 54
}

fn emit_arm64_sys_print_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(4065, 63519, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(32, 53888, 0, 0), 4, ctx_ptr)
  let _w2 = write_bytes(off + 8, const64(993, 37120, 0, 0), 4, ctx_ptr)
  let _w3 = write_bytes(off + 12, const64(34, 53888, 0, 0), 4, ctx_ptr)
  let _w4 = write_bytes(off + 16, const64(2056, 53888, 0, 0), 4, ctx_ptr)
  let _w5 = write_bytes(off + 20, const64(1, 54272, 0, 0), 4, ctx_ptr)
  let _w6 = write_bytes(off + 24, const64(2017, 63553, 0, 0), 4, ctx_ptr)
  return 28
}

fn emit_arm64_sys_exit_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(992, 43521, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(2984, 53888, 0, 0), 4, ctx_ptr)
  let _w2 = write_bytes(off + 8, const64(1, 54272, 0, 0), 4, ctx_ptr)
  return 12
}

fn emit_arm64_sys_assert_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(63, 61696, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(129, 21504, 0, 0), 4, ctx_ptr)
  let _w2 = write_bytes(off + 8, const64(992, 43522, 0, 0), 4, ctx_ptr)
  let _w3 = write_bytes(off + 12, const64(2984, 53888, 0, 0), 4, ctx_ptr)
  let _w4 = write_bytes(off + 16, const64(1, 54272, 0, 0), 4, ctx_ptr)
  return 20
}

fn emit_arm64_sys_alloc_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(0, 53920, 0, 0), 4, ctx_ptr)
  return 4
}

fn emit_arm64_sys_isneg_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(63, 61696, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(39648, 39583, 0, 0), 4, ctx_ptr)
  return 8
}

fn emit_arm64_sys_fork_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(544, 53888, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(1, 53888, 0, 0), 4, ctx_ptr)
  let _w2 = write_bytes(off + 8, const64(2, 53888, 0, 0), 4, ctx_ptr)
  let _w3 = write_bytes(off + 12, const64(3, 53888, 0, 0), 4, ctx_ptr)
  let _w4 = write_bytes(off + 16, const64(4, 53888, 0, 0), 4, ctx_ptr)
  let _w5 = write_bytes(off + 20, const64(7048, 53888, 0, 0), 4, ctx_ptr)
  let _w6 = write_bytes(off + 24, const64(1, 54272, 0, 0), 4, ctx_ptr)
  return 28
}

fn emit_arm64_sys_execve_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(992, 43521, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(993, 43522, 0, 0), 4, ctx_ptr)
  let _w2 = write_bytes(off + 8, const64(994, 43523, 0, 0), 4, ctx_ptr)
  let _w3 = write_bytes(off + 12, const64(7080, 53888, 0, 0), 4, ctx_ptr)
  let _w4 = write_bytes(off + 16, const64(1, 54272, 0, 0), 4, ctx_ptr)
  return 20
}

fn emit_arm64_sys_waitpid_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(17375, 53504, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(1023, 63744, 0, 0), 4, ctx_ptr)
  let _w2 = write_bytes(off + 8, const64(992, 43521, 0, 0), 4, ctx_ptr)
  let _w3 = write_bytes(off + 12, const64(993, 37120, 0, 0), 4, ctx_ptr)
  let _w4 = write_bytes(off + 16, const64(994, 43551, 0, 0), 4, ctx_ptr)
  let _w5 = write_bytes(off + 20, const64(995, 43551, 0, 0), 4, ctx_ptr)
  let _w6 = write_bytes(off + 24, const64(8328, 53888, 0, 0), 4, ctx_ptr)
  let _w7 = write_bytes(off + 28, const64(1, 54272, 0, 0), 4, ctx_ptr)
  let _w8 = write_bytes(off + 32, const64(63, 61696, 0, 0), 4, ctx_ptr)
  let _w9 = write_bytes(off + 36, const64(235, 21504, 0, 0), 4, ctx_ptr)
  let _w10 = write_bytes(off + 40, const64(1020, 47424, 0, 0), 4, ctx_ptr)
  let _w11 = write_bytes(off + 44, const64(6149, 21248, 0, 0), 4, ctx_ptr)
  let _w12 = write_bytes(off + 48, const64(63, 29056, 0, 0), 4, ctx_ptr)
  let _w13 = write_bytes(off + 52, const64(97, 21504, 0, 0), 4, ctx_ptr)
  let _w14 = write_bytes(off + 56, const64(15488, 21256, 0, 0), 4, ctx_ptr)
  let _w15 = write_bytes(off + 60, const64(2, 5120, 0, 0), 4, ctx_ptr)
  let _w16 = write_bytes(off + 64, const64(0, 37504, 0, 0), 4, ctx_ptr)
  let _w17 = write_bytes(off + 68, const64(17375, 37120, 0, 0), 4, ctx_ptr)
  return 72
}

fn emit_arm64_sys_read_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(992, 43521, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(993, 43522, 0, 0), 4, ctx_ptr)
  let _w2 = write_bytes(off + 8, const64(994, 43523, 0, 0), 4, ctx_ptr)
  let _w3 = write_bytes(off + 12, const64(2024, 53888, 0, 0), 4, ctx_ptr)
  let _w4 = write_bytes(off + 16, const64(1, 54272, 0, 0), 4, ctx_ptr)
  return 20
}

fn emit_arm64_sys_enc_dyn(off: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(off, const64(1215, 61696, 0, 0), 4, ctx_ptr)
  let _w1 = write_bytes(off + 4, const64(449, 21504, 0, 0), 4, ctx_ptr)
  let _w2 = write_bytes(off + 8, const64(6177, 37440, 0, 0), 4, ctx_ptr)
  let _w3 = write_bytes(off + 12, const64(39969, 54120, 0, 0), 4, ctx_ptr)
  let _w4 = write_bytes(off + 16, const64(3138, 37440, 0, 0), 4, ctx_ptr)
  let _w5 = write_bytes(off + 20, const64(44098, 54124, 0, 0), 4, ctx_ptr)
  let _w6 = write_bytes(off + 24, const64(3171, 37440, 0, 0), 4, ctx_ptr)
  let _w7 = write_bytes(off + 28, const64(48227, 54128, 0, 0), 4, ctx_ptr)
  let _w8 = write_bytes(off + 32, const64(15492, 37440, 0, 0), 4, ctx_ptr)
  let _w9 = write_bytes(off + 36, const64(32, 43522, 0, 0), 4, ctx_ptr)
  let _w10 = write_bytes(off + 40, const64(0, 43523, 0, 0), 4, ctx_ptr)
  let _w11 = write_bytes(off + 44, const64(0, 43524, 0, 0), 4, ctx_ptr)
  let _w12 = write_bytes(off + 48, const64(5, 53936, 0, 0), 4, ctx_ptr)
  let _w13 = write_bytes(off + 52, const64(0, 43525, 0, 0), 4, ctx_ptr)
  let _w14 = write_bytes(off + 56, const64(12, 5120, 0, 0), 4, ctx_ptr)
  let _w15 = write_bytes(off + 60, const64(6177, 37440, 0, 0), 4, ctx_ptr)
  let _w16 = write_bytes(off + 64, const64(39969, 54120, 0, 0), 4, ctx_ptr)
  let _w17 = write_bytes(off + 68, const64(3138, 37440, 0, 0), 4, ctx_ptr)
  let _w18 = write_bytes(off + 72, const64(44098, 54124, 0, 0), 4, ctx_ptr)
  let _w19 = write_bytes(off + 76, const64(3171, 37440, 0, 0), 4, ctx_ptr)
  let _w20 = write_bytes(off + 80, const64(48227, 54128, 0, 0), 4, ctx_ptr)
  let _w21 = write_bytes(off + 84, const64(3204, 37440, 0, 0), 4, ctx_ptr)
  let _w22 = write_bytes(off + 88, const64(52356, 54132, 0, 0), 4, ctx_ptr)
  let _w23 = write_bytes(off + 92, const64(32, 43522, 0, 0), 4, ctx_ptr)
  let _w24 = write_bytes(off + 96, const64(0, 43523, 0, 0), 4, ctx_ptr)
  let _w25 = write_bytes(off + 100, const64(0, 43524, 0, 0), 4, ctx_ptr)
  let _w26 = write_bytes(off + 104, const64(960, 54879, 0, 0), 4, ctx_ptr)
  return 108
}

fn emit_x86_instruction(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let op = peek(scratch_ptr, 0)
  let rd = peek(scratch_ptr, 8)
  let rs = peek(scratch_ptr, 16)
  let rt = peek(scratch_ptr, 24)
  let imm = peek(scratch_ptr, 32)
  let is_imm = peek(scratch_ptr, 40)
  let out_ptr = peek(ctx_ptr, 16)
  let off = peek(ctx_ptr, 56)
  let offsets_ptr = peek(ctx_ptr, 32)
  let ptr = peek(ctx_ptr, 48)
  return match op {
    1 => get_x86_load_and_emit(imm, is_imm, rd, rs, out_ptr, off, ptr, ctx_ptr),
    2 => emit_x86_load_imm(out_ptr, off, rd, imm, ptr, ctx_ptr),
    3 => get_x86_store_and_emit(imm, is_imm, rd, rs, out_ptr, off, ptr, ctx_ptr),
    16 => match is_imm { 1 => emit_x86_add_imm(out_ptr, off, rd, imm, ptr, ctx_ptr), 0 => emit_x86_add_reg(out_ptr, off, rd, rt, ptr, ctx_ptr) },
    17 => emit_x86_add_imm(out_ptr, off, rd, imm, ptr, ctx_ptr),
    18 => match is_imm { 1 => emit_x86_sub_imm(out_ptr, off, rd, imm, ptr, ctx_ptr), 0 => emit_x86_sub_reg(out_ptr, off, rd, rt, ptr, ctx_ptr) },
    19 => emit_x86_sub_imm(out_ptr, off, rd, imm, ptr, ctx_ptr),
    32 => match is_imm { 1 => emit_x86_jump_imm(out_ptr, off, imm, offsets_ptr, ptr, ctx_ptr), 0 => emit_x86_jump_reg(out_ptr, off, rs, ptr, ctx_ptr) },
    33 => emit_x86_jeq(out_ptr, off, rs, rt, imm, offsets_ptr, ptr, ctx_ptr),
    48 => match is_imm { 1 => emit_x86_call_imm(out_ptr, off, imm, offsets_ptr, ptr, ctx_ptr), 0 => emit_x86_call_reg(out_ptr, off, rs, ptr, ctx_ptr) },
    49 => emit_x86_ret(out_ptr, off, ptr, ctx_ptr),
    127 => emit_x86_syscall(out_ptr, off, imm, ptr, ctx_ptr),
    _ => 0
  }
}

fn get_x86_load_and_emit(imm: Int, is_imm: Int, rd: Int, rs: Int, out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let offset = match is_imm { 1 => imm, 0 => 0 }
  let rd_x86 = get_x86_reg(rd)
  let rs_x86 = get_x86_reg(rs)
  let is_sp = match rs_x86 == 4 { 1 => 1, 0 => 0 }
  return match offset == 0 {
    1 => match is_sp {
      1 => emit_load_sp_0(out_ptr, off, x86_encode_rex(1, rd_x86, rs_x86), x86_modrm_byte(0, rd_x86, rs_x86), ptr, ctx_ptr),
      0 => emit_load_reg_0(out_ptr, off, x86_encode_rex(1, rd_x86, rs_x86), x86_modrm_byte(0, rd_x86, rs_x86), ptr, ctx_ptr)
    },
    0 => match is_sp {
      1 => emit_load_sp_offset(out_ptr, off, x86_encode_rex(1, rd_x86, rs_x86), x86_modrm_byte(2, rd_x86, rs_x86), offset, ptr, ctx_ptr),
      0 => emit_load_reg_offset(out_ptr, off, x86_encode_rex(1, rd_x86, rs_x86), x86_modrm_byte(2, rd_x86, rs_x86), offset, ptr, ctx_ptr)
    }
  }
}

fn emit_load_sp_0(out_ptr: Int, off: Int, rex: Int, modrm: Int, ptr: Int, ctx_ptr: Int) {
  let val = rex + shl8(139) + shl16(modrm) + shl24(36)
  let _w = write_bytes(out_ptr, off, val, 4, ptr, ctx_ptr)
  return 4
}

fn emit_load_reg_0(out_ptr: Int, off: Int, rex: Int, modrm: Int, ptr: Int, ctx_ptr: Int) {
  let val = rex + shl8(139) + shl16(modrm)
  let _w = write_bytes(out_ptr, off, val, 3, ptr, ctx_ptr)
  return 3
}

fn emit_load_sp_offset(out_ptr: Int, off: Int, rex: Int, modrm: Int, offset: Int, ptr: Int, ctx_ptr: Int) {
  let prefix = rex + shl8(139) + shl16(modrm) + shl24(36)
  let _w1 = write_bytes(out_ptr, off, prefix, 4, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 4, offset, 4, ptr, ctx_ptr)
  return 8
}

fn emit_load_reg_offset(out_ptr: Int, off: Int, rex: Int, modrm: Int, offset: Int, ptr: Int, ctx_ptr: Int) {
  let prefix = rex + shl8(139) + shl16(modrm)
  let _w1 = write_bytes(out_ptr, off, prefix, 3, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 3, offset, 4, ptr, ctx_ptr)
  return 7
}

fn get_x86_store_and_emit(imm: Int, is_imm: Int, rd: Int, rs: Int, out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let offset = match is_imm { 1 => imm, 0 => 0 }
  let rd_x86 = get_x86_reg(rd)
  let rs_x86 = get_x86_reg(rs)
  let is_sp = match rd_x86 == 4 { 1 => 1, 0 => 0 }
  return match offset == 0 {
    1 => match is_sp {
      1 => emit_store_sp_0(out_ptr, off, x86_encode_rex(1, rs_x86, rd_x86), x86_modrm_byte(0, rs_x86, rd_x86), ptr, ctx_ptr),
      0 => emit_store_reg_0(out_ptr, off, x86_encode_rex(1, rs_x86, rd_x86), x86_modrm_byte(0, rs_x86, rd_x86), ptr, ctx_ptr)
    },
    0 => match is_sp {
      1 => emit_store_sp_offset(out_ptr, off, x86_encode_rex(1, rs_x86, rd_x86), x86_modrm_byte(2, rs_x86, rd_x86), offset, ptr, ctx_ptr),
      0 => emit_store_reg_offset(out_ptr, off, x86_encode_rex(1, rs_x86, rd_x86), x86_modrm_byte(2, rs_x86, rd_x86), offset, ptr, ctx_ptr)
    }
  }
}

fn emit_store_sp_0(out_ptr: Int, off: Int, rex: Int, modrm: Int, ptr: Int, ctx_ptr: Int) {
  let val = rex + shl8(137) + shl16(modrm) + shl24(36)
  let _w = write_bytes(out_ptr, off, val, 4, ptr, ctx_ptr)
  return 4
}

fn emit_store_reg_0(out_ptr: Int, off: Int, rex: Int, modrm: Int, ptr: Int, ctx_ptr: Int) {
  let val = rex + shl8(137) + shl16(modrm)
  let _w = write_bytes(out_ptr, off, val, 3, ptr, ctx_ptr)
  return 3
}

fn emit_store_sp_offset(out_ptr: Int, off: Int, rex: Int, modrm: Int, offset: Int, ptr: Int, ctx_ptr: Int) {
  let prefix = rex + shl8(137) + shl16(modrm) + shl24(36)
  let _w1 = write_bytes(out_ptr, off, prefix, 4, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 4, offset, 4, ptr, ctx_ptr)
  return 8
}

fn emit_store_reg_offset(out_ptr: Int, off: Int, rex: Int, modrm: Int, offset: Int, ptr: Int, ctx_ptr: Int) {
  let prefix = rex + shl8(137) + shl16(modrm)
  let _w1 = write_bytes(out_ptr, off, prefix, 3, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 3, offset, 4, ptr, ctx_ptr)
  return 7
}

fn emit_x86_load_imm(out_ptr: Int, off: Int, rd: Int, imm: Int, ptr: Int, ctx_ptr: Int) {
  let rd_x86 = get_x86_reg(rd)
  let rex = x86_encode_rex(1, 0, rd_x86)
  let op = 184 + and_7(rd_x86)
  let prefix = rex + shl8(op)
  let _w1 = write_bytes(out_ptr, off, prefix, 2, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 2, imm, 8, ptr, ctx_ptr)
  return 10
}

fn emit_x86_add_imm(out_ptr: Int, off: Int, rd: Int, imm: Int, ptr: Int, ctx_ptr: Int) {
  let rd_x86 = get_x86_reg(rd)
  let rex = x86_encode_rex(1, 0, rd_x86)
  let modrm = x86_modrm_byte(3, 0, rd_x86)
  let prefix = rex + shl8(129) + shl16(modrm)
  let _w1 = write_bytes(out_ptr, off, prefix, 3, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 3, imm, 4, ptr, ctx_ptr)
  return 7
}

fn emit_x86_add_reg(out_ptr: Int, off: Int, rd: Int, rt: Int, ptr: Int, ctx_ptr: Int) {
  let rd_x86 = get_x86_reg(rd)
  let rt_x86 = get_x86_reg(rt)
  let rex = x86_encode_rex(1, rt_x86, rd_x86)
  let modrm = x86_modrm_byte(3, rt_x86, rd_x86)
  let val = rex + shl8(1) + shl16(modrm)
  let _w = write_bytes(out_ptr, off, val, 3, ptr, ctx_ptr)
  return 3
}

fn emit_x86_sub_imm(out_ptr: Int, off: Int, rd: Int, imm: Int, ptr: Int, ctx_ptr: Int) {
  let rd_x86 = get_x86_reg(rd)
  let rex = x86_encode_rex(1, 0, rd_x86)
  let modrm = x86_modrm_byte(3, 5, rd_x86)
  let prefix = rex + shl8(129) + shl16(modrm)
  let _w1 = write_bytes(out_ptr, off, prefix, 3, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 3, imm, 4, ptr, ctx_ptr)
  return 7
}

fn emit_x86_sub_reg(out_ptr: Int, off: Int, rd: Int, rt: Int, ptr: Int, ctx_ptr: Int) {
  let rd_x86 = get_x86_reg(rd)
  let rt_x86 = get_x86_reg(rt)
  let rex = x86_encode_rex(1, rt_x86, rd_x86)
  let modrm = x86_modrm_byte(3, rt_x86, rd_x86)
  let val = rex + shl8(41) + shl16(modrm)
  let _w = write_bytes(out_ptr, off, val, 3, ptr, ctx_ptr)
  return 3
}

fn emit_x86_jump_reg(out_ptr: Int, off: Int, rs: Int, ptr: Int, ctx_ptr: Int) {
  let rs_x86 = get_x86_reg(rs)
  let rex = x86_encode_rex(0, 0, rs_x86)
  let modrm = x86_modrm_byte(3, 4, rs_x86)
  let val = rex + shl8(255) + shl16(modrm)
  let _w = write_bytes(out_ptr, off, val, 3, ptr, ctx_ptr)
  return 3
}

fn emit_x86_call_reg(out_ptr: Int, off: Int, rs: Int, ptr: Int, ctx_ptr: Int) {
  let rs_x86 = get_x86_reg(rs)
  let rex = x86_encode_rex(0, 0, rs_x86)
  let modrm = x86_modrm_byte(3, 2, rs_x86)
  let val = rex + shl8(255) + shl16(modrm)
  let _w = write_bytes(out_ptr, off, val, 3, ptr, ctx_ptr)
  return 3
}

fn emit_x86_ret(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let _w = write_byte(out_ptr, off, 195, ptr, ctx_ptr)
  return 1
}

fn emit_x86_jump_imm(out_ptr: Int, off: Int, imm: Int, offsets_ptr: Int, ptr: Int, ctx_ptr: Int) {
  let target_offset = peek(offsets_ptr, shl3(imm))
  let target_addr = const64(120, 64, 0, 0) + target_offset
  let _w1 = write_bytes(out_ptr, off, 73 + shl8(187), 2, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 2, target_addr, 8, ptr, ctx_ptr)
  let _w3 = write_bytes(out_ptr, off + 10, 65 + shl8(255) + shl16(227), 3, ptr, ctx_ptr)
  return 13
}

fn emit_x86_jeq(out_ptr: Int, off: Int, rs: Int, rt: Int, imm: Int, offsets_ptr: Int, ptr: Int, ctx_ptr: Int) {
  let rs_x86 = get_x86_reg(rs)
  let rt_x86 = get_x86_reg(rt)
  let cmp_rex = x86_encode_rex(1, rt_x86, rs_x86)
  let cmp_modrm = x86_modrm_byte(3, rt_x86, rs_x86)
  let cmp_bytes = cmp_rex + shl8(57) + shl16(cmp_modrm)
  let _w1 = write_bytes(out_ptr, off, cmp_bytes, 3, ptr, ctx_ptr)
  
  let target_offset = peek(offsets_ptr, shl3(imm))
  let rel_offset = target_offset - (off + 9)
  let je_prefix = 15 + shl8(132)
  let _w2 = write_bytes(out_ptr, off + 3, je_prefix, 2, ptr, ctx_ptr)
  let _w3 = write_bytes(out_ptr, off + 5, rel_offset, 4, ptr, ctx_ptr)
  return 9
}

fn emit_x86_call_imm(out_ptr: Int, off: Int, imm: Int, offsets_ptr: Int, ptr: Int, ctx_ptr: Int) {
  let target_offset = peek(offsets_ptr, shl3(imm))
  let target_addr = const64(120, 64, 0, 0) + target_offset
  let _w1 = write_bytes(out_ptr, off, 73 + shl8(187), 2, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 2, target_addr, 8, ptr, ctx_ptr)
  let _w3 = write_bytes(out_ptr, off + 10, 65 + shl8(255) + shl16(211), 3, ptr, ctx_ptr)
  return 13
}

fn emit_x86_sys_read(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(out_ptr, off, 72 + shl8(199) + shl16(192), 3, ptr, ctx_ptr)
  let _w1 = write_bytes(out_ptr, off + 3, 0, 4, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 7, 15 + shl8(5), 2, ptr, ctx_ptr)
  return 9
}

fn emit_x86_sys_enc(out_ptr: Int, off: Int, ptr: Int, ctx_ptr: Int) {
  let _w0 = write_bytes(out_ptr, off + 0, 73 + shl8(131) + shl16(248) + shl24(1), 4, ptr, ctx_ptr)
  let _w1 = write_bytes(out_ptr, off + 4, 117 + shl8(58) + shl16(72) + shl24(131), 4, ptr, ctx_ptr)
  let _w2 = write_bytes(out_ptr, off + 8, 231 + shl8(127) + shl16(72) + shl24(193), 4, ptr, ctx_ptr)
  let _w3 = write_bytes(out_ptr, off + 12, 231 + shl8(24) + shl16(72) + shl24(131), 4, ptr, ctx_ptr)
  let _w4 = write_bytes(out_ptr, off + 16, 230 + shl8(15) + shl16(72) + shl24(193), 4, ptr, ctx_ptr)
  let _w5 = write_bytes(out_ptr, off + 20, 230 + shl8(20) + shl16(72) + shl24(131), 4, ptr, ctx_ptr)
  let _w6 = write_bytes(out_ptr, off + 24, 226 + shl8(15) + shl16(72) + shl24(193), 4, ptr, ctx_ptr)
  let _w7 = write_bytes(out_ptr, off + 28, 226 + shl8(16) + shl16(72) + shl24(129), 4, ptr, ctx_ptr)
  let _w8 = write_bytes(out_ptr, off + 32, 225 + shl8(255) + shl16(255), 4, ptr, ctx_ptr)
  let _w9 = write_bytes(out_ptr, off + 36, shl8(72) + shl16(137) + shl24(248), 4, ptr, ctx_ptr)
  let _w10 = write_bytes(out_ptr, off + 40, 72 + shl8(9) + shl16(240) + shl24(72), 4, ptr, ctx_ptr)
  let _w11 = write_bytes(out_ptr, off + 44, 9 + shl8(208) + shl16(72) + shl24(9), 4, ptr, ctx_ptr)
  let _w12 = write_bytes(out_ptr, off + 48, 200 + shl8(73) + shl16(187), 4, ptr, ctx_ptr)
  let _w13 = write_bytes(out_ptr, off + 52, shl16(128), 4, ptr, ctx_ptr)
  let _w14 = write_bytes(out_ptr, off + 56, shl24(76), 4, ptr, ctx_ptr)
  let _w15 = write_bytes(out_ptr, off + 60, 9 + shl8(216) + shl16(235) + shl24(44), 4, ptr, ctx_ptr)
  let _w16 = write_bytes(out_ptr, off + 64, 72 + shl8(131) + shl16(231) + shl24(127), 4, ptr, ctx_ptr)
  let _w17 = write_bytes(out_ptr, off + 68, 72 + shl8(193) + shl16(231) + shl24(24), 4, ptr, ctx_ptr)
  let _w18 = write_bytes(out_ptr, off + 72, 72 + shl8(131) + shl16(230) + shl24(15), 4, ptr, ctx_ptr)
  let _w19 = write_bytes(out_ptr, off + 76, 72 + shl8(193) + shl16(230) + shl24(20), 4, ptr, ctx_ptr)
  let _w20 = write_bytes(out_ptr, off + 80, 72 + shl8(131) + shl16(226) + shl24(15), 4, ptr, ctx_ptr)
  let _w21 = write_bytes(out_ptr, off + 84, 72 + shl8(193) + shl16(226) + shl24(16), 4, ptr, ctx_ptr)
  let _w22 = write_bytes(out_ptr, off + 88, 72 + shl8(131) + shl16(225) + shl24(15), 4, ptr, ctx_ptr)
  let _w23 = write_bytes(out_ptr, off + 92, 72 + shl8(193) + shl16(225) + shl24(12), 4, ptr, ctx_ptr)
  let _w24 = write_bytes(out_ptr, off + 96, 72 + shl8(137) + shl16(248) + shl24(72), 4, ptr, ctx_ptr)
  let _w25 = write_bytes(out_ptr, off + 100, 9 + shl8(240) + shl16(72) + shl24(9), 4, ptr, ctx_ptr)
  let _w26 = write_bytes(out_ptr, off + 104, 208 + shl8(72) + shl16(9) + shl24(200), 4, ptr, ctx_ptr)
  return 108
}

fn emit_x86_syscall(out_ptr: Int, off: Int, sys_code: Int, ptr: Int, ctx_ptr: Int) {
  return match sys_code {
    1 => emit_x86_sys_print(out_ptr, off, ptr, ctx_ptr),
    2 => emit_x86_sys_read(out_ptr, off, ptr, ctx_ptr),
    3 => emit_x86_sys_assert(out_ptr, off, ptr, ctx_ptr),
    4 => emit_x86_sys_alloc(out_ptr, off, ptr, ctx_ptr),
    5 => emit_x86_sys_exit(out_ptr, off, ptr, ctx_ptr),
    6 => emit_x86_sys_isneg(out_ptr, off, ptr, ctx_ptr),
    7 => emit_x86_sys_enc(out_ptr, off, ptr, ctx_ptr),
    8 => emit_x86_sys_fork(out_ptr, off, ptr, ctx_ptr),
    9 => emit_x86_sys_execve(out_ptr, off, ptr, ctx_ptr),
    10 => emit_x86_sys_waitpid(out_ptr, off, ptr, ctx_ptr),
    _ => emit_x86_sys_waitpid(out_ptr, off, ptr, ctx_ptr)
  }
}

fn emit_instruction(ctx_ptr: Int) {
  let is_arm = peek(ctx_ptr, 24)
  return match is_arm {
    1 => emit_arm64_instruction(ctx_ptr),
    0 => emit_x86_instruction(ctx_ptr)
  }
}

fn emit_arm64_instruction(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let op = peek(scratch_ptr, 0)
  let is_imm = peek(scratch_ptr, 40)
  return match op {
    1 => emit_arm64_load(ctx_ptr),
    2 => emit_arm64_load_imm(ctx_ptr),
    3 => emit_arm64_store(ctx_ptr),
    16 => match is_imm { 1 => emit_arm64_add_imm(ctx_ptr), 0 => emit_arm64_add_reg(ctx_ptr) },
    17 => emit_arm64_add_imm(ctx_ptr),
    18 => match is_imm { 1 => emit_arm64_sub_imm(ctx_ptr), 0 => emit_arm64_sub_reg(ctx_ptr) },
    19 => emit_arm64_sub_imm(ctx_ptr),
    32 => match is_imm { 1 => emit_arm64_jump_imm_ctx(ctx_ptr), 0 => emit_arm64_jump_reg(ctx_ptr) },
    33 => emit_arm64_jeq_ctx(ctx_ptr),
    48 => match is_imm { 1 => emit_arm64_call_imm_ctx(ctx_ptr), 0 => emit_arm64_call_reg(ctx_ptr) },
    49 => emit_arm64_ret(ctx_ptr),
    127 => emit_arm64_syscall(ctx_ptr),
    _ => 0
  }
}

fn emit_arm64_load(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rd = peek(scratch_ptr, 8)
  let rs = peek(scratch_ptr, 16)
  let imm = peek(scratch_ptr, 32)
  let is_imm = peek(scratch_ptr, 40)
  let base = const64(0, 63808, 0, 0)
  let offset = match is_imm { 1 => imm, 0 => 0 }
  let offset_scaled = and_fff(div_power2(offset, 3, ctx_ptr), ctx_ptr)
  let w = base + shl10(offset_scaled) + mul32(rs) + rd
  let off = peek(ctx_ptr, 56)
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_load_imm(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rd = peek(scratch_ptr, 8)
  let imm = peek(scratch_ptr, 32)
  let is_simple = match imm >= 0 {
    1 => match imm <= 65535 {
      1 => 1,
      0 => 0
    },
    0 => 0
  }
  let off = peek(ctx_ptr, 56)
  return match is_simple {
    1 => emit_arm64_load_imm_simple(off, rd, imm, ctx_ptr),
    0 => emit_arm64_load_imm_complex(off, rd, imm, ctx_ptr)
  }
}

fn emit_arm64_load_imm_simple(off: Int, rd: Int, imm: Int, ctx_ptr: Int) {
  let w = const64(0, 53888, 0, 0) + mul32(imm) + rd
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_load_imm_complex(off: Int, rd: Int, imm: Int, ctx_ptr: Int) {
  let low = and_ffff(imm, ctx_ptr)
  let h1 = and_ffff(div_power2(imm, 16, ctx_ptr), ctx_ptr)
  let h2 = and_ffff(div_power2(div_power2(imm, 16, ctx_ptr), 16, ctx_ptr), ctx_ptr)
  let h3 = and_ffff(div_power2(div_power2(div_power2(imm, 16, ctx_ptr), 16, ctx_ptr), 16, ctx_ptr), ctx_ptr)
  let base_movz = const64(0, 53888, 0, 0)
  let w_movz = base_movz + mul32(low) + rd
  let _w = write_bytes(off, w_movz, 4, ctx_ptr)
  let next_off = off + 4
  let _w1 = match h1 != 0 {
    1 => emit_movk(next_off, 62112, h1, rd, ctx_ptr),
    0 => 0
  }
  let next_off = match h1 != 0 { 1 => next_off + 4, 0 => next_off }
  let _w2 = match h2 != 0 {
    1 => emit_movk(next_off, 62144, h2, rd, ctx_ptr),
    0 => 0
  }
  let next_off = match h2 != 0 { 1 => next_off + 4, 0 => next_off }
  let _w3 = match h3 != 0 {
    1 => emit_movk(next_off, 62176, h3, rd, ctx_ptr),
    0 => 0
  }
  let next_off = match h3 != 0 { 1 => next_off + 4, 0 => next_off }
  return next_off - off
}

fn emit_movk(off: Int, prefix_h: Int, val: Int, rd: Int, ctx_ptr: Int) {
  let base = const64(0, prefix_h, 0, 0)
  let w = base + mul32(val) + rd
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_store(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rd = peek(scratch_ptr, 8)
  let rs = peek(scratch_ptr, 16)
  let imm = peek(scratch_ptr, 32)
  let is_imm = peek(scratch_ptr, 40)
  let base = const64(0, 63744, 0, 0)
  let offset = match is_imm { 1 => imm, 0 => 0 }
  let offset_scaled = and_fff(div_power2(offset, 3, ctx_ptr), ctx_ptr)
  let w = base + shl10(offset_scaled) + mul32(rd) + rs
  let off = peek(ctx_ptr, 56)
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_add_imm(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rd = peek(scratch_ptr, 8)
  let rs = peek(scratch_ptr, 16)
  let imm = peek(scratch_ptr, 32)
  let base = const64(0, 37120, 0, 0)
  let imm12 = and_fff(imm, ctx_ptr)
  let w = base + shl10(imm12) + mul32(rs) + rd
  let off = peek(ctx_ptr, 56)
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_add_reg(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rd = peek(scratch_ptr, 8)
  let rs = peek(scratch_ptr, 16)
  let rt = peek(scratch_ptr, 24)
  let base = const64(0, 35584, 0, 0)
  let w = base + shl16(rt) + mul32(rs) + rd
  let off = peek(ctx_ptr, 56)
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_sub_imm(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rd = peek(scratch_ptr, 8)
  let rs = peek(scratch_ptr, 16)
  let imm = peek(scratch_ptr, 32)
  let base = const64(0, 53504, 0, 0)
  let imm12 = and_fff(imm, ctx_ptr)
  let w = base + shl10(imm12) + mul32(rs) + rd
  let off = peek(ctx_ptr, 56)
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_sub_reg(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rd = peek(scratch_ptr, 8)
  let rs = peek(scratch_ptr, 16)
  let rt = peek(scratch_ptr, 24)
  let base = const64(0, 52000, 0, 0)
  let w = base + shl16(rt) + mul32(rs) + rd
  let off = peek(ctx_ptr, 56)
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_jump_reg(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rs = peek(scratch_ptr, 16)
  let base = const64(0, 54815, 0, 0)
  let w = base + mul32(rs)
  let off = peek(ctx_ptr, 56)
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_call_link(ctx_ptr: Int) {
  let off = peek(ctx_ptr, 56)
  let adr = const64(110, 4096, 0, 0)
  let _a = write_bytes(off, adr, 4, ctx_ptr)
  return emit_arm64_call_link_str(ctx_ptr)
}

fn emit_arm64_call_link_str(ctx_ptr: Int) {
  let off = peek(ctx_ptr, 56)
  let st = const64(32767, 63519, 0, 0) + const64(3471, 0, 0, 0)
  let _b = write_bytes(off + 4, st, 4, ctx_ptr)
  return 8
}

fn emit_arm64_call_reg(ctx_ptr: Int) {
  let _l = emit_arm64_call_link(ctx_ptr)
  return emit_arm64_call_reg_br(ctx_ptr)
}

fn emit_arm64_call_reg_br(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rs = peek(scratch_ptr, 16)
  let base = const64(0, 54815, 0, 0)
  let w = base + mul32(rs)
  let off = peek(ctx_ptr, 56)
  let _w = write_bytes(off + 8, w, 4, ctx_ptr)
  return 12
}

fn emit_arm64_ret(ctx_ptr: Int) {
  let off = peek(ctx_ptr, 56)
  let ldr = const64(32767, 63552, 0, 0) + const64(1423, 0, 0, 0)
  let _a = write_bytes(off, ldr, 4, ctx_ptr)
  return emit_arm64_ret_br(ctx_ptr)
}

fn emit_arm64_ret_br(ctx_ptr: Int) {
  let off = peek(ctx_ptr, 56)
  let br = const64(448, 54815, 0, 0)
  let _b = write_bytes(off + 4, br, 4, ctx_ptr)
  return 8
}

fn emit_arm64_syscall(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let imm = peek(scratch_ptr, 32)
  let off = peek(ctx_ptr, 56)
  return match imm {
    1 => emit_arm64_sys_print_dyn(off, ctx_ptr),
    2 => emit_arm64_sys_read_dyn(off, ctx_ptr),
    3 => emit_arm64_sys_assert_dyn(off, ctx_ptr),
    4 => emit_arm64_sys_alloc_dyn(off, ctx_ptr),
    5 => emit_arm64_sys_exit_dyn(off, ctx_ptr),
    6 => emit_arm64_sys_isneg_dyn(off, ctx_ptr),
    7 => emit_arm64_sys_enc_dyn(off, ctx_ptr),
    8 => emit_arm64_sys_fork_dyn(off, ctx_ptr),
    9 => emit_arm64_sys_execve_dyn(off, ctx_ptr),
    10 => emit_arm64_sys_waitpid_dyn(off, ctx_ptr),
    _ => emit_arm64_sys_exit_dyn(off, ctx_ptr)
  }
}

fn arm64_b_imm26(rel_words: Int) {
  return match rel_words < 0 {
    1 => rel_words + const64(0, 1024, 0, 0),
    0 => rel_words
  }
}

fn arm64_bcond_imm19(rel_words: Int) {
  return match rel_words < 0 {
    1 => rel_words + const64(0, 8, 0, 0),
    0 => rel_words
  }
}

fn emit_arm64_jump_imm_ctx(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let imm = peek(scratch_ptr, 32)
  let offsets_ptr = peek(ctx_ptr, 32)
  let off = peek(ctx_ptr, 56)
  let target_offset = peek(offsets_ptr, shl3(imm))
  let rel_bytes = target_offset - off
  let rel_words = div_p2(rel_bytes, ctx_ptr)
  let rel_words_masked = arm64_b_imm26(rel_words)
  let w = const64(0, 5120, 0, 0) + rel_words_masked
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 4
}

fn emit_arm64_call_imm_ctx(ctx_ptr: Int) {
  let _l = emit_arm64_call_link(ctx_ptr)
  return emit_arm64_call_imm_b(ctx_ptr)
}

fn emit_arm64_call_imm_b(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let imm = peek(scratch_ptr, 32)
  let offsets_ptr = peek(ctx_ptr, 32)
  let off = peek(ctx_ptr, 56) + 8
  let target_offset = peek(offsets_ptr, shl3(imm))
  let rel_bytes = target_offset - off
  let rel_words = div_p2(rel_bytes, ctx_ptr)
  let rel_words_masked = arm64_b_imm26(rel_words)
  let w = const64(0, 5120, 0, 0) + rel_words_masked
  let _w = write_bytes(off, w, 4, ctx_ptr)
  return 12
}

fn emit_arm64_jeq_ctx(ctx_ptr: Int) {
  let scratch_ptr = peek(ctx_ptr, 40)
  let rs = peek(scratch_ptr, 16)
  let rt = peek(scratch_ptr, 24)
  let imm = peek(scratch_ptr, 32)
  let offsets_ptr = peek(ctx_ptr, 32)
  let off = peek(ctx_ptr, 56)
  let base = const64(0, 60160, 0, 0)
  let cmp_w = base + shl16(rt) + mul32(rs) + 31
  let _w1 = write_bytes(off, cmp_w, 4, ctx_ptr)
  
  let target_offset = peek(offsets_ptr, shl3(imm))
  let rel_bytes = target_offset - (off + 4)
  let rel_words = div_p2(rel_bytes, ctx_ptr)
  let rel_words_masked = arm64_bcond_imm19(rel_words)
  let b_eq = const64(0, 21504, 0, 0) + mul32(rel_words_masked)
  let _w2 = write_bytes(off + 4, b_eq, 4, ctx_ptr)
  return 8
}

fn div_p2(v: Int, ctx_ptr: Int) {
  return match v < 0 {
    1 => 0 - div_power2(0 - v, 2, ctx_ptr),
    0 => div_power2(v, 2, ctx_ptr)
  }
}

fn first_pass_seeded(ctx_ptr: Int) {
  let prelude = emit_stack_seed(ctx_ptr)
  return first_pass_seeded2(ctx_ptr, prelude)
}

fn first_pass_seeded2(ctx_ptr: Int, prelude: Int) {
  let after = 120 + prelude
  let _k = poke(ctx_ptr, 112, after)
  let _s = poke(ctx_ptr, 56, after)
  return first_pass(ctx_ptr, 0)
}

fn first_pass(ctx_ptr: Int, idx: Int) {
  let count = peek(ctx_ptr, 8)
  let _stop = match idx >= count {
    1 => 1,
    0 => 0
  }
  return match _stop {
    1 => peek(ctx_ptr, 56),
    0 => first_pass_step(ctx_ptr, idx)
  }
}

fn first_pass_step(ctx_ptr: Int, idx: Int) {
  let inst_ptr = peek(ctx_ptr, 0)
  let word = peek(inst_ptr, shl3(idx))
  let scratch_ptr = peek(ctx_ptr, 40)
  let _dec = decode_to_heap(word, ctx_ptr)
  
  let current_off = peek(ctx_ptr, 56)
  let offsets_ptr = peek(ctx_ptr, 32)
  let _store_offset = poke(offsets_ptr, shl3(idx), current_off)
  
  let is_arm = peek(ctx_ptr, 24)
  let bytes_len = get_instruction_bytes_len(scratch_ptr, is_arm, ctx_ptr)
  let next_off = current_off + bytes_len
  let _store_next_off = poke(ctx_ptr, 56, next_off)
  return first_pass(ctx_ptr, idx + 1)
}

fn second_pass_seeded(ctx_ptr: Int) {
  let after = peek(ctx_ptr, 112)
  let _r = poke(ctx_ptr, 56, after)
  return second_pass(ctx_ptr, 0)
}

fn second_pass(ctx_ptr: Int, idx: Int) {
  let count = peek(ctx_ptr, 8)
  let _stop = match idx >= count {
    1 => 1,
    0 => 0
  }
  return match _stop {
    1 => peek(ctx_ptr, 56),
    0 => second_pass_step(ctx_ptr, idx)
  }
}

fn second_pass_step(ctx_ptr: Int, idx: Int) {
  let inst_ptr = peek(ctx_ptr, 0)
  let word = peek(inst_ptr, shl3(idx))
  let scratch_ptr = peek(ctx_ptr, 40)
  let _dec = decode_to_heap(word, ctx_ptr)
  
  let bytes_written = emit_instruction(ctx_ptr)
  let current_off = peek(ctx_ptr, 56)
  let next_off = current_off + bytes_written
  let _store_next_off = poke(ctx_ptr, 56, next_off)
  return second_pass(ctx_ptr, idx + 1)
}

// Top-level AOT Bytecode to ELF synthesis driver loop
fn emit_arm64_stack_seed(ctx_ptr: Int) {
  let off = peek(ctx_ptr, 56)
  let w12z = const64(32767, 53919, 0, 0) + const64(32269, 0, 0, 0)
  let _a = write_bytes(off, w12z, 4, ctx_ptr)
  return emit_arm64_stack_seed_k12(ctx_ptr)
}

fn emit_arm64_stack_seed_k12(ctx_ptr: Int) {
  let off = peek(ctx_ptr, 56)
  let w12k = const64(3564, 62112, 0, 0)
  let _a = write_bytes(off + 4, w12k, 4, ctx_ptr)
  return emit_arm64_stack_seed_z13(ctx_ptr)
}

fn emit_arm64_stack_seed_z13(ctx_ptr: Int) {
  let off = peek(ctx_ptr, 56)
  let w13z = const64(32767, 53919, 0, 0) + const64(32270, 0, 0, 0)
  let _a = write_bytes(off + 8, w13z, 4, ctx_ptr)
  return emit_arm64_stack_seed_k13(ctx_ptr)
}

fn emit_arm64_stack_seed_k13(ctx_ptr: Int) {
  let off = peek(ctx_ptr, 56)
  let w13k = const64(3565, 62112, 0, 0)
  let _a = write_bytes(off + 12, w13k, 4, ctx_ptr)
  return 16
}

fn emit_x86_stack_seed(ctx_ptr: Int) {
  let _c = ctx_ptr
  return 0
}

fn emit_stack_seed(ctx_ptr: Int) {
  let is_arm = peek(ctx_ptr, 24)
  return match is_arm {
    1 => emit_arm64_stack_seed(ctx_ptr),
    0 => emit_x86_stack_seed(ctx_ptr)
  }
}

fn compile_bytecode_to_elf(inst_ptr: Int, count: Int, out_ptr: Int, is_arm: Int) {
  let offsets_ptr = out_ptr + shl16(4) + shl8(128) + 5088
  let scratch_ptr = out_ptr + shl16(6) + 6784
  let ptr = out_ptr + shl16(6) + shl8(128) + 23968
  let table_ptr = out_ptr + shl16(8) + 25920
  let ctx_ptr = out_ptr + shl16(7) + shl8(128) + 8480
  
  let _s0 = poke(ctx_ptr, 0, inst_ptr)
  let _s1 = poke(ctx_ptr, 8, count)
  let _s2 = poke(ctx_ptr, 16, out_ptr)
  let _s3 = poke(ctx_ptr, 24, is_arm)
  let _s4 = poke(ctx_ptr, 32, offsets_ptr)
  let _s5 = poke(ctx_ptr, 40, scratch_ptr)
  let _s6 = poke(ctx_ptr, 48, ptr)
  let _s8 = poke(ctx_ptr, 64, table_ptr)
  
  let _init = init_div_table(table_ptr)
  
  let code_start_off = 120
  let _s7 = poke(ctx_ptr, 56, code_start_off)
  let code_size = first_pass_seeded(ctx_ptr) - code_start_off
  let _emit = second_pass_seeded(ctx_ptr)
  
  let stored_out = peek(ctx_ptr, 16)
  let _h = emit_elf_headers(stored_out, code_size, is_arm)
  return total_size_val(code_size)
}

fn total_size_val(code_size: Int) {
  return 120 + code_size
}

// A-seed: scratch for div_power2 while streaming an emitted ELF to stdout.
fn seed_emit_scratch() {
  let k = 25000
  let k2 = k + k
  let k4 = k2 + k2
  let k8 = k4 + k4
  let k16 = k8 + k8
  return k8 + k16
}

fn seed_emit_table(ctx: Int) {
  return ctx + 1024
}

fn seed_emit_ctx_init(ctx_ptr: Int, table_ptr: Int) {
  let _s0 = poke(ctx_ptr, 64, table_ptr)
  let _t = init_div_table(table_ptr)
  return 0
}

fn emit_stdout_byte_at(mem_ptr: Int, idx: Int, size: Int, ctx_ptr: Int) {
  let w = peek(mem_ptr, idx)
  let b = and_ff(w, ctx_ptr)
  let _p = print(b)
  return emit_stdout_bytes_step(mem_ptr, idx + 1, size, ctx_ptr)
}

fn emit_stdout_bytes_step(mem_ptr: Int, idx: Int, size: Int, ctx_ptr: Int) {
  return match idx >= size {
    1 => 0,
    0 => emit_stdout_byte_at(mem_ptr, idx, size, ctx_ptr)
  }
}

fn emit_stdout_bytes(mem_ptr: Int, size: Int) {
  let ctx = seed_emit_scratch()
  let table = seed_emit_table(ctx)
  let _i = seed_emit_ctx_init(ctx, table)
  return emit_stdout_bytes_step(mem_ptr, 0, size, ctx)
}

// Mouth B1: insn words pre-planted at elf_gen_subject_slot() by Y module pipeline.
fn b1_compile_planted_subject(count: Int, out_ptr: Int, is_arm: Int) {
  let slot = elf_gen_subject_slot()
  return compile_bytecode_to_elf(slot, count, out_ptr, is_arm)
}

// Mouth F1: C1 triad pipeline insn count for sealed MVP eval-42 fixture.
fn f1_sealed_pipeline_word_count() {
  let k = 7
  let k2 = k + k
  return k2
}

// Mouth F1: compile pre-planted C1 subject words → eval-42 ELF.
fn f1_compile_sealed_mvp(count: Int, out_ptr: Int, is_arm: Int) {
  return b1_compile_planted_subject(count, out_ptr, is_arm)
}
