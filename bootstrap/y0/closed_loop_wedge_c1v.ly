// C1v: subject ASCII rides in LXB static_data (no post-load plant_ascii_char_words).
// Host plants only pack_base at scratch+24; Y NUL-scans src_end (C1u).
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
