// C1q closed-loop wedge — valid host clay.
// Hardwired Fn/Ctx/Prog match: F@0, C@0, P@0, M@1 → Peek/tag If (clay_to_ir).
// Poke-planted subject (tag 0 cell reused); entry fid 3 (f0/f1/f2/main).

type Expr = | Num(v: Int)
type Fn = F(id: Int, arity: Int, body: Expr)
type Fns = Fnil | Fcons(hd: Fn, tl: Fns)
type Ctx = C(fns: Fns, base: Int)
type Prog = P(body: Expr) | M(entry: Int, fns: Fns)

fn f0(f: Fn) {
  return match f {
    F(id, arity, body) => id
  }
}

fn f1(c: Ctx) {
  return match c {
    C(fns, base) => base
  }
}

fn f2(p: Prog) {
  return match p {
    P(body) => 0,
    M(entry, fns) => entry
  }
}

fn main() {
  let v0 = poke(100000, 0, 0)
  return f0(100000) + f1(100000) + f2(100000)
}
