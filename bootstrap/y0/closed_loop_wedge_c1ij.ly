// C1i+C1j closed-loop wedge — valid host clay.
// C1i: skip param annots :Expr/:Ctx/:Prog/:Fns (not only :Int).
// C1j: explicit Num/Add ctor calls → codegen dual Num/Add (not Num@0→HNum).
// Expr type decl for match desugar (C1e); Ctx/Prog/Fns annots need no registry.
// Shape: f0, f1, main → entry fid 2.

type Expr =
  | Num(v: Int)
  | Add(l: Expr, r: Expr)

fn f0(e: Expr) {
  return match e {
    Num(v0) => v0,
    Add(l0, r0) => 42
  }
}

fn f1(c: Ctx, p: Prog, fs: Fns) {
  return 0
}

fn main() {
  return f0(Add(Num(20), Num(22)))
}
