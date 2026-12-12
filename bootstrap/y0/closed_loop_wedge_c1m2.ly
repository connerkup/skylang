// C1m2 closed-loop wedge — valid host clay.
// HH* match subset: HHNum…HHCall3, HHPeek, HHPoke, HHPrint, HHEncI, HHEncR (wedge tag order).
// Seven match arms with wildcards where >3 binders would exceed thin lock.
// Subject heap cell poke-planted (HHNum tag 0); avoids source HHNum → HHHNum under clay_to_ir.
// Shape: f0 then main → entry fid 1.

type Expr =
  | HHNum(v: Int)
  | HHAdd(l: Expr, r: Expr)
  | HHSub(l: Expr, r: Expr)
  | HHVar(id: Int)
  | HHLet(id: Int, val: Expr, body: Expr)
  | HHEq(l: Expr, r: Expr)
  | HHLt(l: Expr, r: Expr)
  | HHIf(c: Expr, t: Expr, f: Expr)
  | HHArg(i: Int)
  | HHCall0(fid: Int)
  | HHCall1(fid: Int, a0: Expr)
  | HHCall2(fid: Int, a0: Expr, a1: Expr)
  | HHCall3(fid: Int, a0: Expr, a1: Expr, a2: Expr)
  | HHPeek(base: Expr, off: Int)
  | HHPrint(v: Expr)
  | HHEncI(op: Int, rd: Int, rs: Int, imm: Expr)
  | HHEncR(op: Int, rd: Int, rs: Int, rt: Int)
  | HHPoke(base: Expr, off: Int, val: Expr)

fn f0(e: Expr) {
  return match e {
    HHNum(v) => v,
    HHPeek(base, off) => off,
    HHPoke(base, _, val) => 2,
    HHPrint(v) => 3,
    HHEncI(op, _, _, _) => op,
    HHEncR(op, _, _, _) => 4,
    HHCall3(fid, _, _, _) => fid
  }
}

fn main() {
  let v0 = poke(100000, 0, 0)
  let v1 = poke(100000, 8, 42)
  return f0(100000)
}
