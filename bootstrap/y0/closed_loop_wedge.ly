// C1a closed-loop wedge — valid host clay.
// Shape: f0 then main (entry). Y parse maps main → fid 1.
// Witness: planted bytes → y0_parse_expr module compile bit-matches clay_to_ir→y0c.

fn f0(a0: Int, a1: Int) {
  return a0 + a1
}

fn main() {
  return f0(20, 22)
}
