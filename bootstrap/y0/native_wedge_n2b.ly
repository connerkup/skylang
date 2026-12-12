// N2b thicker native wedge — declared Clay module subject for module-pipeline AOT.
// Exercises: multi-fn module, match desugar, nested Call2 (add2 ∘ pick).
// Entry fid 2 (main is third fn). Not full y0_codegen / not frozen 37k driver.

fn add2(a: Int, b: Int) {
  return a + b
}

fn pick(n: Int) {
  return match n {
    0 => 10,
    1 => 20
  }
}

fn main() {
  return add2(pick(1), pick(0))
}
