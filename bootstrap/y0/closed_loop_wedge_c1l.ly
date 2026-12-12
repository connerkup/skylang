// C1l closed-loop wedge — valid host clay.
// Dual Expr match subset: Num…Call3, Peek, Poke, Print, EncI, EncR (~18 ctors in type).
// Seven match arms with wildcards where >3 binders would exceed thin lock.
// main uses explicit dual Num(42) (C1j path, not poke-planted heap).
// Shape: f0 then main → entry fid 1.

type Expr =
  | Num(v: Int)
  | Add(l: Expr, r: Expr)
  | Sub(l: Expr, r: Expr)
  | Var(id: Int)
  | Let(id: Int, val: Expr, body: Expr)
  | Eq(l: Expr, r: Expr)
  | Lt(l: Expr, r: Expr)
  | If(c: Expr, t: Expr, f: Expr)
  | Arg(i: Int)
  | Call0(fid: Int)
  | Call1(fid: Int, a0: Expr)
  | Call2(fid: Int, a0: Expr, a1: Expr)
  | Call3(fid: Int, a0: Expr, a1: Expr, a2: Expr)
  | Peek(base: Expr, off: Int)
  | Poke(base: Expr, off: Int, val: Expr)
  | Print(v: Expr)
  | EncI(op: Int, rd: Int, rs: Int, imm: Expr)
  | EncR(op: Int, rd: Int, rs: Int, rt: Int)

fn f0(e: Expr) {
  return match e {
    Num(v) => v,
    Peek(base, off) => off,
    Poke(base, _, val) => 2,
    Print(v) => 3,
    EncI(op, _, _, _) => op,
    EncR(op, _, _, _) => 4,
    Call3(fid, _, _, _) => fid
  }
}

fn main() {
  return f0(Num(42))
}
