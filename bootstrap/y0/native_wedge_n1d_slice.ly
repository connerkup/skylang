// N1d thin module-pipeline slice: C1x static_data header + NUL-scan + parse
// ``fn main() { return N }`` or ``return A + B`` only; dual-surface mini compile.
// Host-compiled to y0c_native_n1d_slice.lxb — not the 37k closed-loop driver.

type Expr = Num(v: Int) | Add(l: Expr, r: Expr)
type Prog = P(body: Expr)

fn k25000() {
  return 25000
}

fn k300000() {
  let a = k25000()
  return a + a + a + a + a + a + a + a + a + a + a + a
}

fn scratch() {
  let c = k300000()
  let d = c + c
  return d + d + c
}

fn baked_pack_base() {
  let a = k25000()
  let b = a + a + a + a + a + a
  return b + 0
}

fn scan_src_end(base: Int, off: Int) {
  return match peek(base, off) == 0 {
    1 => off,
    0 => scan_src_end(base, off + 8)
  }
}

fn init_parse_planted() {
  let s = scratch()
  let header = baked_pack_base()
  let base = header + 8
  let end_off = scan_src_end(base, 0)
  let _p1 = poke(s, 0, base)
  let _p2 = poke(s, 8, end_off)
  let _p3 = poke(s, 16, 0)
  return 0
}

fn src_base() {
  return peek(scratch(), 0)
}

fn src_end() {
  return peek(scratch(), 8)
}

fn cur() {
  return peek(scratch(), 16)
}

fn set_cur(v: Int) {
  let _p = poke(scratch(), 16, v)
  return 0
}

fn peek_ch() {
  return peek(src_base() + cur(), 0)
}

fn bump() {
  let i = cur()
  let _p = set_cur(i + 8)
  return 0
}

fn is_digit(c: Int) {
  return match c < 48 {
    1 => 0,
    0 => match c < 58 {
      1 => 1,
      0 => 0
    }
  }
}

fn digit_val(c: Int) {
  return c - 48
}

fn parse_num_step(pos: Int, acc: Int) {
  let c = peek(src_base() + pos, 0)
  return match is_digit(c) {
    1 => parse_num_step(pos + 8, acc + acc + acc + acc + acc + acc + acc + acc + acc + acc + digit_val(c)),
    0 => acc
  }
}

fn set_cur_after_num(pos: Int) {
  return match is_digit(peek(src_base() + pos, 0)) {
    1 => set_cur_after_num(pos + 8),
    0 => set_cur(pos)
  }
}

fn parse_num_expr() {
  let pos = cur()
  let v = parse_num_step(pos, 0)
  let _c = set_cur_after_num(pos)
  return Num(v)
}

fn skip_ws() {
  return match cur() >= src_end() {
    1 => 0,
    0 => skip_ws_ch()
  }
}

fn skip_ws_ch() {
  return match peek_ch() == 32 {
    1 => skip_ws_bump(),
    0 => match peek_ch() == 10 {
      1 => skip_ws_bump(),
      0 => 0
    }
  }
}

fn skip_ws_bump() {
  let _b = bump()
  return skip_ws()
}

fn find_return(pos: Int) {
  return match pos >= src_end() {
    1 => 0,
    0 => match peek(src_base() + pos, 0) == 114 {
      1 => set_cur(pos + 48),
      0 => find_return(pos + 8)
    }
  }
}

fn skip_to_expr() {
  let _f = find_return(0)
  let _w = skip_ws()
  return 0
}

fn parse_add_rest(left: Expr) {
  let _b = bump()
  let _w = skip_ws()
  let right = parse_num_expr()
  return Add(left, right)
}

fn parse_expr() {
  let left = parse_num_expr()
  let _w = skip_ws()
  return match peek_ch() == 43 {
    1 => parse_add_rest(left),
    0 => left
  }
}

fn parse_main_body() {
  let _s = skip_to_expr()
  return parse_expr()
}

fn emit_num(v: Int, pc: Int) {
  let w = enc_i(2, 5, 0, v)
  let _p = print(w)
  return pc + 1
}

fn emit_add(l: Expr, r: Expr, pc: Int) {
  let pc1 = compile_expr(l, pc)
  let m = enc_i(17, 7, 5, 0)
  let _p1 = print(m)
  let pc2 = compile_expr(r, pc1 + 1)
  let a = enc_r(16, 5, 7, 5)
  let _p2 = print(a)
  return pc2 + 1
}

fn compile_expr(e: Expr, pc: Int) {
  return match e {
    Num(v) => emit_num(v, pc),
    Add(l, r) => emit_add(l, r, pc)
  }
}

fn finish(pc: Int) {
  let m = enc_i(17, 1, 5, 0)
  let _p1 = print(m)
  let s1 = enc_i(127, 0, 0, 1)
  let _p2 = print(s1)
  let z = enc_i(2, 1, 0, 0)
  let _p3 = print(z)
  let s2 = enc_i(127, 0, 0, 5)
  let _p4 = print(s2)
  return pc + 4
}

fn compile_prog(p: Prog) {
  return match p {
    P(body) => finish(compile_expr(body, 0))
  }
}

fn parse_and_compile_module() {
  let body = parse_main_body()
  let p = P(body)
  return compile_prog(p)
}

fn main() {
  let _i = init_parse_planted()
  let _r = parse_and_compile_module()
  return 0
}
