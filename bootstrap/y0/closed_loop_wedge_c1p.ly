// C1p closed-loop wedge — valid host clay.
// Named let binder ``v`` (not legacy ``v0``): ``let v = …`` must not steal v-digit path.
// Shape: f0 then main → entry fid 1.

fn f0(e: Int) {
  let v = e + 1
  return v + 20
}

fn main() {
  return f0(21)
}
