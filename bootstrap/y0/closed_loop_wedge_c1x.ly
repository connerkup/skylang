// C1x: baked pack_base + entry_fid in static_data header (no scratch plants).
// Host attaches entry_fid||chars||NUL only. Dual-surface; entry fid 1.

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
