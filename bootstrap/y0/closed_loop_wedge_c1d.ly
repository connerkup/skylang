// C1d closed-loop wedge — valid host clay.
// Surface: poke(base, lit, val) + peek (literal offs). Name-join to codegen dual.
// Locals are v0.. (Y parse let binding). Shape: f0 then main → fid 1.

fn f0(a0: Int, a1: Int) {
  let v0 = poke(a0, 0, a1)
  return peek(a0, 0)
}

fn main() {
  return f0(100000, 42)
}
