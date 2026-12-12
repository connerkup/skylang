// C1e closed-loop wedge — valid host clay.
// Surface: skip ``type``; match Num(v0)/Add(l0,r0) → Peek/tag If (clay_to_ir ADT match).
// Heap cell planted with poke (avoids Num@0 → HNum under dual codegen).
// Locals v0/v1. Shape: f0 then main → fid 1.

type Expr =
  | Num(v0: Int)
  | Add(l0: Expr, r0: Expr)

fn f0(a0: Int) {
  return match a0 {
    Num(v0) => v0,
    Add(l0, r0) => 1
  }
}

fn main() {
  let v0 = poke(100000, 0, 0)
  let v1 = poke(100000, 8, 42)
  return f0(100000)
}
