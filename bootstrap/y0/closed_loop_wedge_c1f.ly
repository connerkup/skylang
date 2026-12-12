// C1f closed-loop wedge — valid host clay.
// Named binders: params pc/e, local _p (not a0/v0). Same Arg/Var/Let slots as clay_to_ir.
// Shape: f0 then main → fid 1.

fn f0(pc: Int, e: Int) {
  let _p = pc + e
  return _p
}

fn main() {
  return f0(20, 22)
}
