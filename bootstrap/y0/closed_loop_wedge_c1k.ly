// C1k closed-loop wedge — valid host clay.
// Tiny ADT registry from ``type Fns``; match Fnil/Fcons → Peek/tag If (clay_to_ir).
// Subject heap cell planted with poke (Fnil tag 0).
// Shape: f0 then main → entry fid 1.

type Fn = F(id: Int, arity: Int, body: Expr)
type Fns = Fnil | Fcons(hd: Fn, tl: Fns)

fn f0(fs: Fns) {
  return match fs {
    Fnil() => 0,
    Fcons(hd, tl) => 1
  }
}

fn main() {
  let v0 = poke(100000, 0, 0)
  return f0(100000)
}
