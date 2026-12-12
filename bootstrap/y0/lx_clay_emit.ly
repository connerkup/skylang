// Loom-in-Y Clay emitter (G3) — F11i structural buffer → Clay ASCII on stdout.
// Call after parse_lx_clay_ir(); validates sealed MVP shape (entity+store+contract,
// no patch/seam), then prints marker 12003 + Call2 harness that *names* the
// Forge joint: `fn main() { return f1(20, 22) }`. Not canned n1d add.
// Product Clay = Forge `f1` body + this harness (composed in C1 host glue).
// clay_to_ir-clean: ≤3 locals/params.

fn lx_clay_emit_planted() {
  let s = scratch()
  let ne = peek(s, 5000)
  let nc = peek(s, 5008)
  let ns = peek(s, 5016)
  let np = peek(s, 5024)
  let _e = assert(ne == 1, 41)
  let _c = assert(nc == 1, 42)
  let _s = assert(ns == 0, 43)
  let _p = assert(np == 0, 44)
  let _m = print(12003)
  return lx_clay_emit_harness_text()
}

fn lx_clay_emit_harness_text() {
  let _a = print(102)
  let _b = print(110)
  let _c = print(32)
  return lx_clay_emit_t1()
}

fn lx_clay_emit_t1() {
  let _a = print(109)
  let _b = print(97)
  let _c = print(105)
  return lx_clay_emit_t2()
}

fn lx_clay_emit_t2() {
  let _a = print(110)
  let _b = print(40)
  let _c = print(41)
  return lx_clay_emit_t3()
}

fn lx_clay_emit_t3() {
  let _a = print(32)
  let _b = print(123)
  let _c = print(10)
  return lx_clay_emit_t4()
}

fn lx_clay_emit_t4() {
  let _a = print(114)
  let _b = print(101)
  let _c = print(116)
  return lx_clay_emit_t5()
}

fn lx_clay_emit_t5() {
  let _a = print(117)
  let _b = print(114)
  let _c = print(110)
  return lx_clay_emit_t6()
}

fn lx_clay_emit_t6() {
  let _a = print(32)
  let _b = print(102)
  let _c = print(49)
  return lx_clay_emit_t7()
}

fn lx_clay_emit_t7() {
  let _a = print(40)
  let _b = print(50)
  let _c = print(48)
  return lx_clay_emit_t8()
}

fn lx_clay_emit_t8() {
  let _a = print(44)
  let _b = print(32)
  let _c = print(50)
  return lx_clay_emit_t9()
}

fn lx_clay_emit_t9() {
  let _a = print(50)
  let _b = print(41)
  let _c = print(10)
  return lx_clay_emit_t10()
}

fn lx_clay_emit_t10() {
  let _a = print(125)
  let _b = print(10)
  return 0
}
