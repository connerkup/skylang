// C1n closed-loop wedge — valid host clay.
// Named fn decl-order fids (zero/zone/ztriple/main); z-prefix zero() call via parse_prim2.
// zone/ztriple declared for arity 1/3; main uses zero()+literals (CALL-PC headroom).

fn zero() {
  return 0
}

fn zone(n: Int) {
  return n
}

fn ztriple(a: Int, b: Int, c: Int) {
  return a + b + c
}

fn main() {
  return zero() + 20 + 22
}
