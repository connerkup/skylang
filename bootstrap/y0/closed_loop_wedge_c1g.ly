// C1g closed-loop wedge — valid host clay.
// Surface: print(enc_i(op, rd, rs, imm)) with literal op/rd/rs; imm may be param.
// Constructor names Print/EncI join codegen dual tags (host-staged last-wins).
// Shape: f0 then main → fid 1.

fn f0(v: Int) {
  let _p = print(enc_i(2, 5, 0, v))
  return v
}

fn main() {
  return f0(42)
}
