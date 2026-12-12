// C1b closed-loop wedge — valid host clay.
// Surface: match 0/1 arms (any order) desugar to If, same as clay_to_ir.
// Shape: f0 then main (entry). Y parse maps main → fid 1.
// Witness: planted bytes → y0_parse_expr module compile bit-matches clay_to_ir→y0c.

fn f0(a0: Int) {
  return match a0 {
    0 => 10,
    1 => 20
  }
}

fn main() {
  return f0(1)
}
