// C1h closed-loop wedge — valid host clay.
// Dynamic enc_i rs: enc_i(17, 5, rs, 0) → Eq/If ladder (clay_to_ir desugar).
// Constructor names Print/EncI join codegen dual tags (host-staged last-wins).
// Shape: f0 then main → fid 1.

fn f0(rs: Int) {
  let w = enc_i(17, 5, rs, 0)
  let _p = print(w)
  return 0
}

fn main() {
  let _m = f0(8)
  return 0
}
