// C1w: frozen module closed-loop driver LXB (no per-run parse_clay/compile).
// Host loads y0c_module_closed_loop.lxb; plants pack_base + entry_fid; subject in static_data.
// Dual-surface for y0cg_mode. Shape: f0 then main → entry fid 1.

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
