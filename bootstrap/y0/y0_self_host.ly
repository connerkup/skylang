// Y0 Self-Hosting Pipeline Driver — Language Y
// Combines y0_parse_expr.ly and y0_codegen.ly into a unified self-hosting compiler.

fn parse_and_compile() {
  let e = parse_all()
  let p = P(e)
  return compile_prog(p)
}

fn main() {
  let _i = init_parse(40)
  let _r = parse_and_compile()
  return 0
}
