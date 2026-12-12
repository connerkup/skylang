// M6g-B thin spike: Num | Add | Sub only — Ctx-elim + y0_heap helper-split.
// Subject uses Int heap pointers + peek(tag) dispatch (not ADT match on Expr).
// No Call*, no Prog/Fns/Ctx, no H* heap ctors — stays within ≤3 params/locals.

type Expr =
  | Num(v: Int)
  | Add(l: Expr, r: Expr)
  | Sub(l: Expr, r: Expr)

fn print_load_imm_r5(v: Int) {
  let w = enc_i(2, 5, 0, v)
  let _p = print(w)
  return 0
}

fn emit_num(v: Int, pc: Int) {
  let _w = print_load_imm_r5(v)
  return pc + 1
}

fn print_move_r7() {
  let m = enc_i(17, 7, 5, 0)
  let _p = print(m)
  return 0
}

fn print_add_insn() {
  let a = enc_r(16, 5, 7, 5)
  let _p = print(a)
  return 0
}

fn print_sub_insn() {
  let a = enc_r(18, 5, 7, 5)
  let _p = print(a)
  return 0
}

fn compile_bin_left(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 8), pc)
  let _x = print_move_r7()
  return pc1 + 1
}

fn emit_add(e: Int, pc: Int) {
  let base = e
  let pc1 = compile_bin_left(base, pc)
  return emit_add_right(base, pc1)
}

fn emit_add_right(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 16), pc1)
  let _y = print_add_insn()
  return pc2 + 1
}

fn emit_sub(e: Int, pc: Int) {
  let base = e
  let pc1 = compile_bin_left(base, pc)
  return emit_sub_right(base, pc1)
}

fn emit_sub_right(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 16), pc1)
  let _y = print_sub_insn()
  return pc2 + 1
}

fn compile_expr_num(e: Int, pc: Int) {
  return emit_num(peek(e, 8), pc)
}

fn compile_expr(e: Int, pc: Int) {
  let tag = peek(e, 0)
  return compile_dispatch(tag, e, pc)
}

fn compile_dispatch(tag: Int, e: Int, pc: Int) {
  return match tag == 0 {
    1 => compile_expr_num(e, pc),
    0 => compile_dispatch_ge1(tag, e, pc)
  }
}

fn compile_dispatch_ge1(tag: Int, e: Int, pc: Int) {
  return match tag == 1 {
    1 => emit_add(e, pc),
    0 => compile_dispatch_ge2(tag, e, pc)
  }
}

fn compile_dispatch_ge2(tag: Int, e: Int, pc: Int) {
  return match tag == 2 {
    1 => emit_sub(e, pc),
    0 => 0
  }
}

fn print_move_r1() {
  let m = enc_i(17, 1, 5, 0)
  let _p = print(m)
  return 0
}

fn print_syscall1() {
  let s1 = enc_i(127, 0, 0, 1)
  let _p = print(s1)
  return 0
}

fn print_zero_r1() {
  let z = enc_i(2, 1, 0, 0)
  let _p = print(z)
  return 0
}

fn print_syscall5() {
  let s2 = enc_i(127, 0, 0, 5)
  let _p = print(s2)
  return 0
}

fn finish_tail() {
  let _c = print_zero_r1()
  let _d = print_syscall5()
  return 0
}

fn finish(pc: Int) {
  let _a = print_move_r1()
  let _b = print_syscall1()
  let _t = finish_tail()
  return pc + 4
}

fn compile_prog(e: Int) {
  return finish(compile_expr(e, 0))
}
