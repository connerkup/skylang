// Forge-in-Y thin lowerer (Z0/Z1) — walks Z IR tags at scratch+7000.
// Declared Z IR (host plants words at base 7000):
//   [0] magic 12001
//   [1] n_fns
//   per fn: kind(1=fn), n_params, body_kind
//     body_kind 1 = return (a0 + a1)   [Z0 add]
//     body_kind 2 = region Frame + return 0  [Z1b]
// Y prints: magic 12002, n_fns, then for each fn sealed shape words.
// clay_to_ir-clean: ≤3 locals/params.

fn z_k25000() {
  return 25000
}

fn z_k300000() {
  let a = z_k25000()
  let b = a + a + a // 75000
  let c = b + b + b + b // 300000
  return c
}

fn scratch() {
  let c = z_k300000()
  let d = c + c
  return d + d + c
}

fn z_ir_base() {
  return 7000
}

fn z_ir_peek(off: Int) {
  return peek(scratch(), z_ir_base() + off)
}

fn z_print_fn_add(nparams: Int) {
  let _a = print(1)
  let _b = print(nparams)
  let _c = print(1)
  return 0
}

fn z_print_fn_region(nparams: Int) {
  let _a = print(1)
  let _b = print(nparams)
  let _c = print(2)
  let _d = print(42)
  let _e = print(43)
  return 0
}

fn z_lower_fn_at(off: Int) {
  let kind = z_ir_peek(off)
  let nparams = z_ir_peek(off + 8)
  let body = z_ir_peek(off + 16)
  return match body == 1 {
    1 => z_print_fn_add(nparams),
    0 => z_print_fn_region(nparams)
  }
}

fn z_lower_fns_from(i: Int, n: Int, off: Int) {
  return match i >= n {
    1 => 0,
    0 => z_lower_fns_step(i, n, off)
  }
}

fn z_lower_fns_step(i: Int, n: Int, off: Int) {
  let _p = z_lower_fn_at(off)
  return z_lower_fns_from(i + 1, n, off + 24)
}

fn z_lower_planted() {
  let magic = z_ir_peek(0)
  let _a = assert(magic == 12001, 30)
  let n = z_ir_peek(8)
  let _h = print(12002)
  let _n = print(n)
  let _p = z_lower_fns_from(0, n, 16)
  return n
}
