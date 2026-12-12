// Dual mini Y0 codegen — Num/Add/Sub only (fixed-point vs primary on that subset).
type Expr = Num(v: Int) | Add(l: Expr, r: Expr) | Sub(l: Expr, r: Expr)
type Prog = P(body: Expr)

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

fn emit_sub(l: Expr, r: Expr, pc: Int) {
  let pc1 = compile_expr(l, pc)
  let m = enc_i(17, 7, 5, 0)
  let _p1 = print(m)
  let pc2 = compile_expr(r, pc1 + 1)
  let a = enc_r(18, 5, 7, 5)
  let _p2 = print(a)
  return pc2 + 1
}

fn compile_expr(e: Expr, pc: Int) {
  return match e {
    Num(v) => emit_num(v, pc),
    Add(l, r) => emit_add(l, r, pc),
    Sub(l, r) => emit_sub(l, r, pc)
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
