// C1m1 closed-loop wedge — valid host clay.
// H* match subset: HNum…HCall3, HPeek, HPoke, HPrint, HEncI, HEncR (y0_codegen tag order).
// Seven match arms with wildcards where >3 binders would exceed thin lock.
// Subject heap cell poke-planted (HNum tag 0); avoids source HNum → HHNum under clay_to_ir.
// Shape: f0 then main → entry fid 1.

type Expr =
  | HNum(v: Int)
  | HAdd(l: Expr, r: Expr)
  | HSub(l: Expr, r: Expr)
  | HVar(id: Int)
  | HLet(id: Int, val: Expr, body: Expr)
  | HEq(l: Expr, r: Expr)
  | HLt(l: Expr, r: Expr)
  | HIf(c: Expr, t: Expr, f: Expr)
  | HArg(i: Int)
  | HCall0(fid: Int)
  | HCall1(fid: Int, a0: Expr)
  | HCall2(fid: Int, a0: Expr, a1: Expr)
  | HCall3(fid: Int, a0: Expr, a1: Expr, a2: Expr)
  | HPeek(base: Expr, off: Int)
  | HPrint(v: Expr)
  | HEncI(op: Int, rd: Int, rs: Int, imm: Expr)
  | HEncR(op: Int, rd: Int, rs: Int, rt: Int)
  | HPoke(base: Expr, off: Int, val: Expr)

fn f0(e: Expr) {
  return match e {
    HNum(v) => v,
    HPeek(base, off) => off,
    HPoke(base, _, val) => 2,
    HPrint(v) => 3,
    HEncI(op, _, _, _) => op,
    HEncR(op, _, _, _) => 4,
    HCall3(fid, _, _, _) => fid
  }
}

fn main() {
  let v0 = poke(100000, 0, 0)
  let v1 = poke(100000, 8, 42)
  return f0(100000)
}
