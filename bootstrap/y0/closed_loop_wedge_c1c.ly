// C1c closed-loop wedge — valid host clay.
// Surface: peek(base, lit) → Peek (literal off). Constructor name joins codegen
// dual Peek under host-staged parse+codegen (ADT registry last-wins).
// Shape: f0 then main (entry). Y parse maps main → fid 1.

fn f0(a0: Int) {
  return peek(a0, 0)
}

fn main() {
  return f0(100000)
}
