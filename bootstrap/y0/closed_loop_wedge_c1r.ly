// C1r closed-loop wedge — valid host clay.
// (1) Call1(fid, a0) binder ``a0`` → Var (not legacy Arg(0)).
// (2) HFnil() nf=0 apply_binds (no stale 4-field peeks).
// (3) Param ``a2`` at slot 1 → Arg(1) (not legacy Arg(2)).
// Dual-surface HNum+Num enables y0cg plant; entry fid 2.

type Expr =
  | HNum(v: Int)
  | Num(v: Int)
  | Call1(fid: Int, a0: Expr)
  | HF(id: Int, arity: Int, body: Expr)
  | HFnil()

fn size_expr(e: Expr) {
  return match e {
    Call1(fid, a0) => size_expr(a0) + 35,
    HFnil() => 5,
    Num(v) => 1,
    HNum(v) => 8,
    HF(id, arity, body) => size_expr(body) + 11
  }
}

fn size_call3_fin(base: Int, a2: Expr, extra: Int) {
  let s2 = size_expr(a2)
  return base + s2 + extra
}

fn main() {
  return size_call3_fin(0, 100000, 2)
}
