// C1s: Y-scanned fn-name registry (no host plant_y0cg_fn_registry).
// HNum+Num enables y0cg_mode via host ctor plant; forward named call needs full table.
// Shape: early → later → main (entry fid 2).

type Expr =
  | HNum(v: Int)
  | Num(v: Int)

fn early() {
  return later(41)
}

fn later(a0: Int) {
  return a0 + 1
}

fn main() {
  return early()
}
