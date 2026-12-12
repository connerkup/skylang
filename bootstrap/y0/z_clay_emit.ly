// Forge-in-Y Clay emitter (G1) — Z IR at scratch+7000 → Clay ASCII on stdout.
// Always run after z_lower_planted(); prints marker 12003 then char codes.
// Z0 add subset: body_kind=1, nparams=2 → host-differential
// `fn f1(a0, a1) { return (a0 + a1) }` — not canned n1d main (20+22).
// clay_to_ir-clean: ≤3 locals/params.

fn z_clay_emit_planted() {
  let magic = z_ir_peek(0)
  let _a = assert(magic == 12001, 31)
  return z_clay_emit_after_magic()
}

fn z_clay_emit_after_magic() {
  let n = z_ir_peek(8)
  let _b = assert(n == 1, 32)
  return z_clay_emit_fn_at(16)
}

fn z_clay_emit_fn_at(off: Int) {
  let kind = z_ir_peek(off)
  let nparams = z_ir_peek(off + 8)
  let body = z_ir_peek(off + 16)
  return z_clay_emit_fn_body(kind, nparams, body)
}

fn z_clay_emit_fn_body(kind: Int, nparams: Int, body: Int) {
  let _k = assert(kind == 1, 33)
  return match body == 1 {
    1 => z_clay_emit_add2(nparams),
    0 => z_clay_emit_unsupported()
  }
}

fn z_clay_emit_unsupported() {
  let _f = assert(0 == 1, 34)
  return 0
}

fn z_clay_emit_add2(nparams: Int) {
  let _p = assert(nparams == 2, 35)
  let _m = print(12003)
  return z_clay_emit_add2_text()
}

fn z_clay_emit_add2_text() {
  let _a = print(102)
  let _b = print(110)
  let _c = print(32)
  return z_clay_emit_t1()
}

fn z_clay_emit_t1() {
  let _a = print(102)
  let _b = print(49)
  let _c = print(40)
  return z_clay_emit_t2()
}

fn z_clay_emit_t2() {
  let _a = print(97)
  let _b = print(48)
  let _c = print(44)
  return z_clay_emit_t3()
}

fn z_clay_emit_t3() {
  let _a = print(32)
  let _b = print(97)
  let _c = print(49)
  return z_clay_emit_t4()
}

fn z_clay_emit_t4() {
  let _a = print(41)
  let _b = print(32)
  let _c = print(123)
  return z_clay_emit_t5()
}

fn z_clay_emit_t5() {
  let _a = print(10)
  let _b = print(114)
  let _c = print(101)
  return z_clay_emit_t6()
}

fn z_clay_emit_t6() {
  let _a = print(116)
  let _b = print(117)
  let _c = print(114)
  return z_clay_emit_t7()
}

fn z_clay_emit_t7() {
  let _a = print(110)
  let _b = print(32)
  let _c = print(40)
  return z_clay_emit_t8()
}

fn z_clay_emit_t8() {
  let _a = print(97)
  let _b = print(48)
  let _c = print(32)
  return z_clay_emit_t9()
}

fn z_clay_emit_t9() {
  let _a = print(43)
  let _b = print(32)
  let _c = print(97)
  return z_clay_emit_t10()
}

fn z_clay_emit_t10() {
  let _a = print(49)
  let _b = print(41)
  let _c = print(10)
  return z_clay_emit_t11()
}

fn z_clay_emit_t11() {
  let _a = print(125)
  return 0
}
