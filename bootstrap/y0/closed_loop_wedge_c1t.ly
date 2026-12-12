// C1t: Y-scanned Expr ctor table + y0cg_mode (no host plant_y0cg_ctor_table).
// Dual-surface HNum+Num enables mode; Num/HNum match uses scanned tags.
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
