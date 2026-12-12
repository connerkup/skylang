// C1u: Y NUL-scan discovers src_end (no host plant_parse_src_end).
// Host plants ASCII + trailing NUL word only. Dual-surface for y0cg_mode.
// Shape: f0 then main → entry fid 1.

type Expr =
  | HNum(v: Int)
  | Num(v: Int)

fn f0(e: Expr) {
  return match e {
    Num(v) => v,
    HNum(v) => v + 1
  }
}

fn main() {
  return f0(Num(41))
}
