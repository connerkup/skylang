// Y0 expression codegen — Language Y clay (M6d: Call/Arg + multi-fn M).
// Thin lock climb: Call0–3 / ≤3 locals/params; tag curry via emit_tag_slot.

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
  | Num(v: Int)
  | Add(l: Expr, r: Expr)
  | Sub(l: Expr, r: Expr)
  | Var(id: Int)
  | Let(id: Int, val: Expr, body: Expr)
  | Eq(l: Expr, r: Expr)
  | Lt(l: Expr, r: Expr)
  | If(c: Expr, t: Expr, f: Expr)
  | Arg(i: Int)
  | Call0(fid: Int)
  | Call1(fid: Int, a0: Expr)
  | Call2(fid: Int, a0: Expr, a1: Expr)
  | Call3(fid: Int, a0: Expr, a1: Expr, a2: Expr)
  | Peek(base: Expr, off: Int)
  | Print(v: Expr)
  | EncI(op: Int, rd: Int, rs: Int, imm: Expr)
  | EncR(op: Int, rd: Int, rs: Int, rt: Int)
  | HPeek(base: Expr, off: Int)
  | HPrint(v: Expr)
  | HEncI(op: Int, rd: Int, rs: Int, imm: Expr)
  | HEncR(op: Int, rd: Int, rs: Int, rt: Int)
  | Poke(base: Expr, off: Int, val: Expr)
  | HF(id: Int, arity: Int, body: Expr)
  | HFnil()
  | HFcons(hd: Expr, tl: Expr)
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
  | HP(body: Expr)
  | HM(entry: Int, fns: Expr)
  | HC(fns: Expr, base: Int)
  | Assert(c: Expr, code: Int)
  | HNumDyn(v: Expr)
  | HAssert(c: Expr, code: Int)
  | HHNumDyn(v: Expr)
  | HPoke(base: Expr, off: Int, val: Expr)
  | HHF(id: Int, arity: Int, body: Expr)
  | HHFnil()
  | HHFcons(hd: Expr, tl: Expr)
  | HHAssert(c: Expr, code: Int)
  | HHPoke(base: Expr, off: Int, val: Expr)
  | HHHNumDyn(v: Expr)
  | HHHAssert(c: Expr, code: Int)
  | HHHPoke(base: Expr, off: Int, val: Expr)
  | HHHHNumDyn(v: Expr)
  | HHHF(id: Int, arity: Int, body: Expr)
  | HHHFnil()
  | HHHFcons(hd: Expr, tl: Expr)
  | HHHHAssert(c: Expr, code: Int)
  | HHHHPoke(base: Expr, off: Int, val: Expr)
  | HHHHHNumDyn(v: Expr)

type Fn = F(id: Int, arity: Int, body: Expr)
type Fns = Fnil | Fcons(hd: Fn, tl: Fns)
type Ctx = C(fns: Fns, base: Int)
type Prog = P(body: Expr) | M(entry: Int, fns: Fns)

fn size_expr(e: Expr) {
  return match e {
    Num(v) => 1,
    Add(l, r) => size_expr(l) + 1 + size_expr(r) + 1,
    Sub(l, r) => size_expr(l) + 1 + size_expr(r) + 1,
    Var(id) => 1,
    Let(id, val, body) => size_expr(val) + 1 + size_expr(body),
    Eq(l, r) => size_expr(l) + size_expr(r) + 5,
    Lt(l, r) => size_expr(l) + size_expr(r) + 5,
    If(c, t, f) => size_expr(c) + 2 + size_expr(t) + 1 + size_expr(f),
    Arg(i) => 1,
    Call0(fid) => 34,
    Call1(fid, a0) => size_expr(a0) + 35,
    Call2(fid, a0, a1) => size_expr(a0) + 2 + size_expr(a1) + 39,
    Call3(_, _, _, _) => size_call3_e(e, 42),
    Peek(base, off) => size_expr(base) + 1,
    Print(v) => size_expr(v) + 7,
    EncI(_, _, _, imm) => size_expr(imm) + 7,
    EncR(_, _, _, _) => 8,
    HNum(v) => 8,
    HAdd(l, r) => size_expr(l) + 2 + size_expr(r) + 11,
    HSub(l, r) => size_expr(l) + 2 + size_expr(r) + 11,
    HVar(id) => 8,
    HLet(id, val, body) => size_expr(val) + 2 + size_expr(body) + 12,
    HEq(l, r) => size_expr(l) + 2 + size_expr(r) + 11,
    HLt(l, r) => size_expr(l) + 2 + size_expr(r) + 11,
    HIf(c, t, f) => size_expr(c) + 2 + size_expr(t) + 2 + size_expr(f) + 13,
    HArg(i) => 8,
    HCall0(fid) => 8,
    HCall1(fid, a0) => size_expr(a0) + 9,
    HCall2(fid, a0, a1) => size_expr(a0) + 2 + size_expr(a1) + 12,
    HCall3(_, _, _, _) => size_call3_e(e, 15),
    HPeek(base, off) => size_expr(base) + 12,
    HPrint(v) => size_expr(v) + 7,
    HEncI(_, _, _, imm) => size_expr(imm) + 16,
    HEncR(_, _, _, _) => 13,
    Poke(base, off, val) => size_expr(base) + 2 + size_expr(val) + 5,
    HF(id, arity, body) => size_expr(body) + 11,
    HFnil() => 5,
    HFcons(hd, tl) => size_expr(hd) + 2 + size_expr(tl) + 11,
    HHNum(v) => 8,
    HHAdd(l, r) => size_expr(l) + 2 + size_expr(r) + 11,
    HHSub(l, r) => size_expr(l) + 2 + size_expr(r) + 11,
    HHVar(id) => 8,
    HHLet(id, val, body) => size_expr(val) + 2 + size_expr(body) + 12,
    HHEq(l, r) => size_expr(l) + 2 + size_expr(r) + 11,
    HHLt(l, r) => size_expr(l) + 2 + size_expr(r) + 11,
    HHIf(c, t, f) => size_expr(c) + 2 + size_expr(t) + 2 + size_expr(f) + 13,
    HHArg(i) => 8,
    HHCall0(fid) => 8,
    HHCall1(fid, a0) => size_expr(a0) + 9,
    HHCall2(fid, a0, a1) => size_expr(a0) + 2 + size_expr(a1) + 12,
    HHCall3(_, _, _, _) => size_call3_e(e, 15),
    HHPeek(base, off) => size_expr(base) + 12,
    HHPrint(v) => size_expr(v) + 7,
    HHEncI(_, _, _, imm) => size_expr(imm) + 16,
    HHEncR(_, _, _, _) => 13,
    HP(body) => size_expr(body) + 7,
    HM(entry, fns) => size_expr(fns) + 9,
    HC(fns, base) => size_expr(fns) + 12,
    Assert(c, code) => size_expr(c) + 8,
    HNumDyn(v) => size_expr(v) + 11,
    HAssert(c, code) => size_expr(c) + 12,
    HHNumDyn(v) => size_expr(v) + 7,
    HPoke(base, off, val) => size_expr(base) + 2 + size_expr(val) + 15,
    HHF(id, arity, body) => size_expr(body) + 11,
    HHFnil() => 5,
    HHFcons(hd, tl) => size_expr(hd) + 2 + size_expr(tl) + 11,
    HHAssert(c, code) => size_expr(c) + 12,
    HHPoke(base, off, val) => size_expr(base) + 2 + size_expr(val) + 15,
    HHHNumDyn(v) => size_expr(v) + 7,
    HHHAssert(c, code) => size_expr(c) + 12,
    HHHPoke(base, off, val) => size_expr(base) + 2 + size_expr(val) + 15,
    HHHHNumDyn(v) => size_expr(v) + 7,
    HHHF(id, arity, body) => size_expr(body) + 11,
    HHHFnil() => 5,
    HHHFcons(hd, tl) => size_expr(hd) + 2 + size_expr(tl) + 11,
    HHHHAssert(c, code) => size_expr(c) + 12,
    HHHHPoke(base, off, val) => size_expr(base) + 2 + size_expr(val) + 15,
    HHHHHNumDyn(v) => size_expr(v) + 7
  }
}

fn size_call3_e(e: Expr, extra: Int) {
  let a0 = size_expr(peek(e, 16))
  let a1 = size_expr(peek(e, 24))
  return size_call3_fin(a0 + 2 + a1 + 2, peek(e, 32), extra)
}

fn size_call3_fin(base: Int, a2: Expr, extra: Int) {
  let s2 = size_expr(a2)
  return base + s2 + extra
}

fn size_fn(f: Fn) {
  return match f {
    F(id, arity, body) => size_expr(body) + 2
  }
}

fn size_fns(fns: Fns) {
  return match fns {
    Fnil() => 0,
    Fcons(hd, tl) => size_fn(hd) + size_fns(tl)
  }
}

fn fn_id_is(hd: Fn, fid: Int) {
  return match hd {
    F(id, arity, body) => match id == fid {
      1 => 1,
      0 => 0
    }
  }
}

fn lookup_pc(fns: Fns, fid: Int, pc: Int) {
  return match fns {
    Fnil() => pc,
    Fcons(hd, tl) => match fn_id_is(hd, fid) {
      1 => pc,
      0 => lookup_pc(tl, fid, pc + size_fn(hd))
    }
  }
}

fn emit_num(v: Int, pc: Int) {
  let p = pc
  let _p = print(enc_i(2, 5, 0, v))
  return p + 1
}

// Dynamic rs via Call1 helper — avoids enc_i rs-ladder under emit_var's 3-local cap
// (ladder default rs=12 was leaking into self-apply dumps).
fn print_move_r5_from_rs(rs: Int) {
  let s = rs
  let _p = print(enc_i(17, 5, s, 0))
  return 0
}

// Shared Var/Arg MOVE r5←rN (Var base 8, Arg base 1).
fn emit_reg_move(pc: Int, r: Int) {
  let _x = print_move_r5_from_rs(r)
  return pc + 1
}

fn push_adj() {
  let _p1 = print(enc_i(19, 12, 12, 8))
  return 0
}

fn push_reg_store(r: Int) {
  let _p2 = print(enc_i(3, 12, r, 0))
  return 0
}

fn push_reg(r: Int) {
  let _a = push_adj()
  return push_reg_store(r)
}

fn pop_adj() {
  let _p2 = print(enc_i(17, 12, 12, 8))
  return 0
}

fn pop_reg_load(r: Int) {
  let _p1 = print(enc_i(1, r, 12, 0))
  return 0
}

fn pop_reg(r: Int) {
  let _l = pop_reg_load(r)
  return pop_adj()
}

fn save_cross_call() {
  let _a = push_reg(1)
  let _b = push_reg(2)
  let _c = push_reg(3)
  return save_cross_call2()
}

fn save_cross_call2() {
  let _d = push_reg(4)
  let _e = push_reg(7)
  let _f = push_reg(8)
  return save_cross_call3()
}

fn save_cross_call3() {
  let _g = push_reg(9)
  let _h = push_reg(10)
  return 0
}

fn restore_cross_call() {
  let _h = pop_reg(10)
  let _g = pop_reg(9)
  let _f = pop_reg(8)
  return restore_cross_call2()
}

fn restore_cross_call2() {
  let _e = pop_reg(7)
  let _d = pop_reg(4)
  let _c = pop_reg(3)
  return restore_cross_call3()
}

fn restore_cross_call3() {
  let _b = pop_reg(2)
  let _a = pop_reg(1)
  return 0
}

fn ctx_target(ctx: Ctx, fid: Int) {
  return match ctx {
    C(fns, base) => lookup_pc(fns, fid, base)
  }
}

// Thin-lock tag curry: 4th param → scratch (Call3 emit_*_tag_e / emit_hbin2_e).
fn emit_tag_slot() {
  let a = 25000
  let b = a + a + a + a
  return b + a
}

fn emit_ctx_slot() {
  let s = emit_tag_slot()
  return s + 8
}

fn set_emit_tag(tag: Int) {
  let slot = emit_tag_slot()
  let _p = poke(slot, 0, tag)
  return 0
}

fn get_emit_tag() {
  let slot = emit_tag_slot()
  return peek(slot, 0)
}

fn set_emit_ctx(ctx: Ctx) {
  let _p = poke(emit_ctx_slot(), 0, ctx)
  return 0
}

fn get_emit_ctx() {
  return peek(emit_ctx_slot(), 0)
}

// Host-planted Prog root pointer lives here (225000 = 9*25000). Distinct from
// emit_tag (125000), parse src (200000), native_base (500000).
// Full plant-driver IR grows past ~350k — native_base must stay above that.
fn plant_slot() {
  let a = 25000
  return plant_slot2(a + a)
}

fn plant_slot2(b: Int) {
  let c = b + b + b + b
  return c + 25000
}

fn compile_planted() {
  let p = peek(plant_slot(), 0)
  return compile_prog(p)
}

// Shared Add/Sub/Eq/Lt body: left, MOVE r7←r5, right. Caller emits op/tail.
// print(enc_i) clobbers args — MOVE goes through Call so save_cross_call restores.
fn print_move_rd_from_r5(rd: Int) {
  let d = rd
  let _p = print(enc_i(17, d, 5, 0))
  return 0
}

fn emit_bin_arith_body(e: Expr, pc: Int, ctx: Ctx) {
  let ee = e
  let c = ctx
  let pc1 = compile_expr(peek(ee, 8), pc, c)
  return emit_bin_arith_after_move(ee, pc1, c)
}

fn emit_bin_arith_after_move(e: Expr, pc1: Int, ctx: Ctx) {
  let _m = print_move_rd_from_r5(7)
  return compile_expr(peek(e, 16), pc1 + 1, ctx)
}

// print clobbers arg regs — stash pc before return (same pattern as emit_num).
fn emit_bin_add_op(pc2: Int) {
  let p = pc2
  let _p2 = print(enc_r(16, 5, 7, 5))
  return p + 1
}

fn emit_bin_sub_op(pc2: Int) {
  let p = pc2
  let _p2 = print(enc_r(18, 5, 7, 5))
  return p + 1
}

// enc_i clobbers arg regs — stash pc before embedding pc+N immediates.
fn emit_bin_eq_tail(pc2: Int) {
  let p = pc2
  let tgt = p + 3
  let _p2 = print(enc_i(33, 7, 5, tgt))
  return emit_bin_eq_tail2(p)
}

fn emit_bin_eq_tail2(pc2: Int) {
  let p = pc2
  let _p3 = print(enc_i(2, 5, 0, 0))
  return emit_bin_eq_tail3(p)
}

fn emit_bin_eq_tail3(pc2: Int) {
  let p = pc2
  let tgt = p + 4
  let _p4 = print(enc_i(32, 0, 0, tgt))
  return emit_bin_eq_tail4(p)
}

fn emit_bin_eq_tail4(pc2: Int) {
  let p = pc2
  let _p5 = print(enc_i(2, 5, 0, 1))
  return p + 4
}

fn emit_bin_lt_tail(pc2: Int) {
  let p = pc2
  let _p2 = print(enc_r(18, 6, 7, 5))
  return emit_bin_lt_tail2(p)
}

fn emit_bin_lt_tail2(pc2: Int) {
  let p = pc2
  let _p3 = print(enc_i(17, 1, 6, 0))
  return emit_bin_lt_tail3(p)
}

fn emit_bin_lt_tail3(pc2: Int) {
  let p = pc2
  let _p4 = print(enc_i(127, 0, 0, 6))
  return emit_bin_lt_tail4(p)
}

fn emit_bin_lt_tail4(pc2: Int) {
  let p = pc2
  let _p5 = print(enc_i(17, 5, 0, 0))
  return p + 4
}

fn emit_let_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 16), pc, ctx)
  return emit_let_store(e, pc1, ctx)
}

// print(enc_i) clobbers args — MOVE via Call1 so save_cross_call restores e/pc1/ctx.
fn emit_let_store(e: Expr, pc1: Int, ctx: Ctx) {
  let rd = 8 + peek(e, 8)
  let _p = print_move_rd_from_r5(rd)
  return compile_expr(peek(e, 24), pc1 + 1, ctx)
}

fn emit_if_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  return emit_if_sizes(e, pc1, ctx)
}

fn emit_if_sizes(e: Expr, pc1: Int, ctx: Ctx) {
  let then_n = size_expr(peek(e, 16))
  let else_pc = pc1 + 2 + then_n + 1
  return emit_if_br(e, else_pc, ctx)
}

// print(enc_i) clobbers arg regs — Call1 prints both branch words so e/else_pc/ctx restore.
fn print_if_br(else_pc: Int) {
  let t = else_pc
  let _pz = print(enc_i(2, 6, 0, 0))
  let _p1 = print(enc_i(33, 5, 6, t))
  return 0
}

fn print_jump(tgt: Int) {
  let t = tgt
  let _p = print(enc_i(32, 0, 0, t))
  return 0
}

fn emit_if_br(e: Expr, else_pc: Int, ctx: Ctx) {
  let _j = print_if_br(else_pc)
  return emit_if_then(e, else_pc, ctx)
}

fn emit_if_then(e: Expr, else_pc: Int, ctx: Ctx) {
  let then_pc = else_pc - 1 - size_expr(peek(e, 16))
  return emit_if_then2(e, then_pc, ctx)
}

fn emit_if_then2(e: Expr, then_pc: Int, ctx: Ctx) {
  let pc2 = compile_expr(peek(e, 16), then_pc, ctx)
  return emit_if_jmp(e, pc2, ctx)
}

// end_pc is a 4th value — park in emit_tag_slot; Jump via Call0 restores args.
fn emit_if_jmp(e: Expr, pc2: Int, ctx: Ctx) {
  let end_pc = pc2 + 1 + size_expr(peek(e, 24))
  let _s = set_emit_tag(end_pc)
  return emit_if_jmp_do(e, pc2, ctx)
}

fn emit_if_jmp_do(e: Expr, pc2: Int, ctx: Ctx) {
  let _j = print_jump(get_emit_tag())
  return compile_expr(peek(e, 24), pc2 + 1, ctx)
}

fn emit_call0_e(e: Expr, pc: Int, ctx: Ctx) {
  let fid = peek(e, 8)
  let target = ctx_target(ctx, fid)
  return emit_call0_save(pc, target)
}

fn emit_call0_save(pc: Int, target: Int) {
  let p = pc
  let t = target
  let _s = save_cross_call()
  return emit_call_rest(p + print_call(t), 34)
}

fn emit_call_rest(pc: Int, extra: Int) {
  let p = pc
  let x = extra
  let _r = restore_cross_call()
  return emit_call_rest2(p, x)
}

fn emit_call_rest2(pc: Int, extra: Int) {
  let p = pc
  let x = extra
  let _po = print_move_r5_from_rs(0)
  return p + x
}

fn emit_call1_e(e: Expr, pc: Int, ctx: Ctx) {
  let fid = peek(e, 8)
  let a0 = peek(e, 16)
  let pc1 = compile_expr(a0, pc, ctx)
  return emit_call1_e_1(get_emit_ctx(), fid, pc1)
}

fn emit_call1_e_1(ctx: Ctx, fid: Int, pc1: Int) {
  let target = ctx_target(ctx, fid)
  return emit_call1_save(pc1, target)
}

fn emit_call1_save(pc1: Int, target: Int) {
  let p = pc1
  let t = target
  let _s = save_cross_call()
  return emit_call1_move(p, t)
}

fn emit_call1_move(pc1: Int, target: Int) {
  let p = pc1
  let t = target
  let _p1 = print_move_rd_from_r5(1)
  return emit_call_rest(p + print_call(t), 35)
}

fn emit_call2_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 16), pc, ctx)
  let _psh0 = push_reg(5)
  let pc2 = compile_expr(peek(e, 24), pc1 + 2, ctx)
  return emit_call2_e_1(e, ctx, pc2)
}

fn emit_call2_e_1(e: Expr, ctx: Ctx, pc2: Int) {
  let _p6 = print_move_rd_from_r5(6)
  let _pop0 = pop_reg(5)
  let _s = save_cross_call()
  return emit_call2_e_2(e, ctx, pc2)
}

fn emit_call2_e_2(e: Expr, ctx: Ctx, pc2: Int) {
  let _p1 = print_move_rd_from_r5(1)
  let _p2 = print_move_r2_from_r6()
  let target = ctx_target(ctx, peek(e, 8))
  // print_call returns 0; Call restores pc2 after syscall clobber.
  return emit_call_rest(pc2 + print_call(target), 39)
}

fn print_move_r2_from_r6() {
  let _p = print(enc_i(17, 2, 6, 0))
  return 0
}

fn print_call(tgt: Int) {
  let t = tgt
  let _p = print(enc_i(48, 0, 0, t))
  return 0
}

fn emit_peek_e(e: Expr, pc: Int, ctx: Ctx) {
  let base = peek(e, 8)
  let off = peek(e, 16)
  let pc1 = compile_expr(base, pc, ctx)
  return emit_peek_e_1(off, pc1)
}

fn print_load_r5_off(off: Int) {
  let o = off
  let _p = print(enc_i(1, 5, 5, o))
  return 0
}

fn emit_peek_e_1(off: Int, pc1: Int) {
  let _p = print_load_r5_off(off)
  return pc1 + 1
}

fn emit_poke_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  let _psh = push_reg(5)
  return emit_poke_e_val(e, pc1, ctx)
}

fn emit_poke_e_val(e: Expr, pc1: Int, ctx: Ctx) {
  let pc2 = compile_expr(peek(e, 24), pc1 + 2, ctx)
  return emit_poke_e_1(e, pc2)
}

fn emit_poke_e_1(e: Expr, pc2: Int) {
  let p = pc2
  let off = peek(e, 16)
  let _p1 = print(enc_i(17, 6, 5, 0))
  return emit_poke_e_1b(p, off)
}

fn emit_poke_e_1b(pc2: Int, off: Int) {
  let p = pc2
  let _pop = pop_reg(5)
  let _p2 = print(enc_i(3, 5, 6, off))
  return emit_poke_e_2(p)
}

fn emit_poke_e_2(pc2: Int) {
  let p = pc2
  let _p3 = print(enc_i(2, 5, 0, 0))
  return p + 5
}

// Park pc1 in local and pass via Call — print/pop clobber arg regs only.
fn emit_print_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  let _ps = push_reg(1)
  return emit_print_e_mov(pc1)
}

fn emit_print_e_mov(pc1: Int) {
  let p = pc1
  let _p1 = print(enc_i(17, 1, 5, 0))
  return emit_print_e_1(p)
}

fn emit_print_e_1(pc1: Int) {
  let p = pc1
  let _p2 = print(enc_i(127, 0, 0, 1))
  return emit_print_e_2(p)
}

fn emit_print_e_2(pc1: Int) {
  let p = pc1
  let _pr = pop_reg(1)
  return emit_print_e_3(p)
}

fn emit_print_e_3(pc1: Int) {
  let p = pc1
  let _p3 = print(enc_i(2, 5, 0, 0))
  return p + 7
}

// Assert unused in plant-driver IR — compact form (seed PC honesty not required here).
fn emit_assert_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  let _ps = push_reg(1)
  let _p1 = print(enc_i(17, 1, 5, 0))
  return emit_assert_e_1(e, pc1)
}

fn emit_assert_e_1(e: Expr, pc1: Int) {
  let _p2 = print(enc_i(2, 2, 0, peek(e, 16)))
  let _p3 = print(enc_i(127, 0, 0, 3))
  let _pr = pop_reg(1)
  return emit_assert_e_2(pc1)
}

fn emit_assert_e_2(pc1: Int) {
  let p = pc1
  let _p4 = print(enc_i(2, 5, 0, 0))
  return p + 8
}

fn emit_hnum_dyn_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  let _psh = push_reg(5)
  let _p1 = print(enc_i(2, 1, 0, 16))
  return emit_hnum_dyn_e_1(pc1)
}

fn emit_hnum_dyn_e_1(pc1: Int) {
  let _p2 = print(enc_i(127, 0, 0, 4))
  let _p3 = print(enc_i(17, 5, 0, 0))
  let _p4 = print(enc_i(2, 0, 0, 0))
  return emit_hnum_dyn_e_2(pc1)
}

fn emit_hnum_dyn_e_2(pc1: Int) {
  let _p5 = print(enc_i(2, 6, 0, 0))
  let _p6 = print(enc_i(3, 5, 6, 0))
  let _pop = pop_reg(6)
  return emit_hnum_dyn_e_3(pc1)
}

fn emit_hnum_dyn_e_3(pc1: Int) {
  let _p8 = print(enc_i(3, 5, 6, 8))
  return pc1 + 11
}

fn emit_hassert_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  let _psh = push_reg(5)
  let _p1 = print(enc_i(2, 1, 0, 24))
  return emit_hassert_tag_e_1(e, pc1)
}

fn emit_hassert_tag_e_1(e: Expr, pc1: Int) {
  let _p2 = print(enc_i(127, 0, 0, 4))
  let _p3 = print(enc_i(17, 5, 0, 0))
  let _p4 = print(enc_i(2, 8, 0, get_emit_tag()))
  return emit_hassert_tag_e_2(e, pc1)
}

fn emit_hassert_tag_e_2(e: Expr, pc1: Int) {
  let _p5 = print(enc_i(3, 5, 8, 0))
  let _pop = pop_reg(6)
  let _p6 = print(enc_i(3, 5, 6, 8))
  return emit_hassert_tag_e_3(e, pc1)
}

fn emit_hassert_tag_e_3(e: Expr, pc1: Int) {
  let _p7 = print(enc_i(2, 8, 0, peek(e, 16)))
  let _p8 = print(enc_i(3, 5, 8, 16))
  return pc1 + 12
}

fn emit_hpoke_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  let _psh0 = push_reg(5)
  let pc2 = compile_expr(peek(e, 24), pc1 + 2, ctx)
  return emit_hpoke_tag_e_1(e, pc2)
}

fn emit_hpoke_tag_e_1(e: Expr, pc2: Int) {
  let _psh1 = push_reg(5)
  let _p1 = print(enc_i(2, 1, 0, 32))
  let _p2 = print(enc_i(127, 0, 0, 4))
  return emit_hpoke_tag_e_2(e, pc2)
}

fn emit_hpoke_tag_e_2(e: Expr, pc2: Int) {
  let _p3 = print(enc_i(17, 5, 0, 0))
  let _p4 = print(enc_i(2, 8, 0, get_emit_tag()))
  let _p5 = print(enc_i(3, 5, 8, 0))
  return emit_hpoke_tag_e_3(e, pc2)
}

fn emit_hpoke_tag_e_3(e: Expr, pc2: Int) {
  let _popv = pop_reg(6)
  let _p6 = print(enc_i(3, 5, 6, 24))
  let _popb = pop_reg(6)
  return emit_hpoke_tag_e_4(e, pc2)
}

fn emit_hpoke_tag_e_4(e: Expr, pc2: Int) {
  let _p7 = print(enc_i(3, 5, 6, 8))
  let _p8 = print(enc_i(2, 8, 0, peek(e, 16)))
  let _p9 = print(enc_i(3, 5, 8, 16))
  return pc2 + 15
}

fn emit_hhf_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 24), pc, ctx)
  let _p1 = print(enc_i(17, 6, 5, 0))
  let _p2 = print(enc_i(2, 1, 0, 32))
  return emit_hhf_tag_e_3(e, emit_halloc_tag_fid(e, pc1))
}

fn emit_hhf_tag_e_3(e: Expr, pc1: Int) {
  let _p9 = print(enc_i(2, 8, 0, peek(e, 16)))
  let _p10 = print(enc_i(3, 5, 8, 16))
  let _p11 = print(enc_i(3, 5, 6, 24))
  return pc1 + 11
}



fn emit_hhfnil_tag(pc: Int, tag: Int) {
  let _p1 = print(enc_i(2, 1, 0, 8))
  let _p2 = print(enc_i(127, 0, 0, 4))
  let _p3 = print(enc_i(17, 5, 0, 0))
  return emit_hhfnil_tag_1(pc, tag)
}

fn emit_hhfnil_tag_1(pc: Int, tag: Int) {
  let _p4 = print(enc_i(2, 6, 0, tag))
  let _p5 = print(enc_i(3, 5, 6, 0))
  return pc + 5
}

// Call1 print helpers — restore e across prints (syscall alone clobbers args).
// Keep per-rd copies: a shared print_imm_rd EncI ladder grows the subject.
fn print_imm_r1(v: Int) {
  let _p = print(enc_i(2, 1, 0, v))
  return 0
}

fn print_imm_r2(v: Int) {
  let _p = print(enc_i(2, 2, 0, v))
  return 0
}

fn print_imm_r3(v: Int) {
  let _p = print(enc_i(2, 3, 0, v))
  return 0
}

fn print_imm_r4(v: Int) {
  let _p = print(enc_i(2, 4, 0, v))
  return 0
}

// print clobbers e — snapshot via Call1 helpers; park pc1 in emit_tag.
fn emit_enci_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 32), pc, ctx)
  let _s = set_emit_tag(pc1)
  return emit_enci_fields(e)
}

fn emit_enci_fields(e: Expr) {
  let _a = print_imm_r1(peek(e, 8))
  let _b = print_imm_r2(peek(e, 16))
  let _c = print_imm_r3(peek(e, 24))
  return emit_enci_put2()
}

fn emit_enci_put2() {
  let _p4 = print(enc_i(17, 4, 5, 0))
  let _p5 = print(enc_i(2, 5, 0, 1))
  return emit_enci_e_2()
}

fn emit_enci_e_2() {
  let _p6 = print(enc_i(127, 0, 0, 7))
  let _p7 = print(enc_i(17, 5, 0, 0))
  return get_emit_tag() + 7
}


fn emit_hbin2_tag(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hbin2_e(e, pc, get_emit_ctx())
}

fn emit_hassert_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hassert_tag_e(e, pc, get_emit_ctx())
}

fn emit_hprint_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hprint_tag_e(e, pc, get_emit_ctx())
}

fn emit_hpoke_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hpoke_tag_e(e, pc, get_emit_ctx())
}

fn emit_hhf_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hhf_tag_e(e, pc, get_emit_ctx())
}

fn emit_hlet_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hlet_tag_e(e, pc, get_emit_ctx())
}

fn emit_hif_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hif_tag_e(e, pc, get_emit_ctx())
}

fn emit_hcall1_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hcall1_tag_e(e, pc, get_emit_ctx())
}

fn emit_hcall3_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hcall3_tag_e(e, pc, get_emit_ctx())
}

fn emit_henci_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_henci_tag_e(e, pc, get_emit_ctx())
}

fn emit_hencr_set(e: Expr, pc: Int, tag: Int) {
  let _t = set_emit_tag(tag)
  return emit_hencr_tag_e(e, pc, get_emit_ctx())
}


fn emit_htag1(v: Int, tag: Int, pc: Int) {
  let _p1 = print(enc_i(2, 1, 0, 16))
  let _p2 = print(enc_i(127, 0, 0, 4))
  let _p3 = print(enc_i(17, 5, 0, 0))
  return emit_htag1_1(v, tag, pc)
}

fn emit_htag1_1(v: Int, tag: Int, pc: Int) {
  let _p4 = print(enc_i(2, 0, 0, 0))
  let _p5 = print(enc_i(2, 6, 0, tag))
  let _p6 = print(enc_i(3, 5, 6, 0))
  return emit_htag1_2(v, tag, pc)
}

fn emit_htag1_2(v: Int, tag: Int, pc: Int) {
  let _p7 = print(enc_i(2, 6, 0, v))
  let _p8 = print(enc_i(3, 5, 6, 8))
  return pc + 8
}




fn emit_hbin2_e(e: Expr, pc: Int, ctx: Ctx) {
  let tag = get_emit_tag()
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  return emit_hbin2_right(e, pc1, ctx)
}

fn emit_hbin2_right(e: Expr, pc1: Int, ctx: Ctx) {
  let _psh = push_reg(5)
  let pc2 = compile_expr(peek(e, 16), pc1 + 2, ctx)
  return emit_hbin2_pack(pc2)
}

fn emit_hbin2_pack(pc2: Int) {
  let _p1 = print(enc_i(17, 7, 5, 0))
  let _pop = pop_reg(6)
  return emit_hbin2_alloc(pc2)
}

fn emit_hbin2_alloc(pc2: Int) {
  let _p2 = print(enc_i(2, 1, 0, 24))
  let _p3 = print(enc_i(127, 0, 0, 4))
  return emit_hbin2_fill(pc2)
}

fn emit_hbin2_fill(pc2: Int) {
  let _p4 = print(enc_i(17, 5, 0, 0))
  let _p5 = print(enc_i(2, 0, 0, 0))
  return emit_hbin2_stores(pc2)
}

fn emit_hbin2_stores(pc2: Int) {
  let tag = get_emit_tag()
  let _p6 = print(enc_i(2, 8, 0, tag))
  return emit_hbin2_stores2(pc2)
}

fn emit_hbin2_stores2(pc2: Int) {
  let _p7 = print(enc_i(3, 5, 8, 0))
  let _p8 = print(enc_i(3, 5, 6, 8))
  return emit_hbin2_stores3(pc2)
}

fn emit_hbin2_stores3(pc2: Int) {
  let _p9 = print(enc_i(3, 5, 7, 16))
  return pc2 + 11
}

// HP/HM/HC: meta-ctors that allocate Prog/Ctx cells (Prog P=0, M=1; Ctx C=0).
// HH*: meta-ctors that allocate H* subject cells (tags 17–33).

fn emit_hlet_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 16), pc, ctx)
  let _psh = push_reg(5)
  let pc2 = compile_expr(peek(e, 24), pc1 + 2, ctx)
  return emit_hlet_tag_e_1(e, pc2)
}

fn emit_hlet_tag_e_1(e: Expr, pc2: Int) {
  let _p1 = print(enc_i(17, 7, 5, 0))
  let _pop = pop_reg(6)
  let _p2 = print(enc_i(2, 1, 0, 32))
  return emit_hlet_tag_e_4(emit_halloc_tag_fid(e, pc2))
}

fn emit_hlet_tag_e_4(pc2: Int) {
  let _p9 = print(enc_i(3, 5, 6, 16))
  let _p10 = print(enc_i(3, 5, 7, 24))
  return pc2 + 12
}

// Shared: SYS_ALLOC + MOVE r5←r0 + LI tag→r8 + STORE tag@0 + LI fid + STORE fid@8.
fn emit_halloc_tag_fid(e: Expr, pc: Int) {
  let _p3 = print(enc_i(127, 0, 0, 4))
  let _p4 = print(enc_i(17, 5, 0, 0))
  let _p5 = print(enc_i(2, 8, 0, get_emit_tag()))
  return emit_halloc_tag_fid2(e, pc)
}

fn emit_halloc_tag_fid2(e: Expr, pc: Int) {
  let _p6 = print(enc_i(3, 5, 8, 0))
  let _p7 = print(enc_i(2, 8, 0, peek(e, 8)))
  let _p8 = print(enc_i(3, 5, 8, 8))
  return pc
}

fn emit_hif_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 8), pc, ctx)
  let _psh1 = push_reg(5)
  let pc2 = compile_expr(peek(e, 16), pc1 + 2, ctx)
  return emit_hif_tag_e_1(e, ctx, pc2)
}

fn emit_hif_tag_e_1(e: Expr, ctx: Ctx, pc2: Int) {
  let _psh2 = push_reg(5)
  let pc3 = compile_expr(peek(e, 24), pc2 + 2, ctx)
  let _p1 = print(enc_i(17, 9, 5, 0))
  return emit_hif_tag_e_2(pc3)
}

fn emit_hif_tag_e_2(pc3: Int) {
  let _pop1 = pop_reg(7)
  let _pop2 = pop_reg(6)
  let _p2 = print(enc_i(2, 1, 0, 32))
  return emit_hif_tag_e_3(pc3)
}

fn emit_hif_tag_e_3(pc3: Int) {
  let _p3 = print(enc_i(127, 0, 0, 4))
  let _p4 = print(enc_i(17, 5, 0, 0))
  let _p5 = print(enc_i(2, 8, 0, get_emit_tag()))
  return emit_hif_tag_e_4(pc3)
}

fn emit_hif_tag_e_4(pc3: Int) {
  let _p6 = print(enc_i(3, 5, 8, 0))
  let _p7 = print(enc_i(3, 5, 6, 8))
  let _p8 = print(enc_i(3, 5, 7, 16))
  return emit_hif_tag_e_5(pc3)
}

fn emit_hif_tag_e_5(pc3: Int) {
  let _p9 = print(enc_i(3, 5, 9, 24))
  return pc3 + 13
}

fn emit_hcall1_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 16), pc, ctx)
  let _p1 = print(enc_i(17, 6, 5, 0))
  let _p2 = print(enc_i(2, 1, 0, 24))
  return emit_hcall1_tag_e_3(emit_halloc_tag_fid(e, pc1))
}

fn emit_hcall1_tag_e_3(pc1: Int) {
  let _p9 = print(enc_i(3, 5, 6, 16))
  return pc1 + 9
}

fn emit_hcall3_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 16), pc, ctx)
  let _psh0 = push_reg(5)
  let pc2 = compile_expr(peek(e, 24), pc1 + 2, ctx)
  return emit_hcall3_tag_e_1(e, ctx, pc2)
}

fn emit_hcall3_tag_e_1(e: Expr, ctx: Ctx, pc2: Int) {
  let _psh1 = push_reg(5)
  let pc3 = compile_expr(peek(e, 32), pc2 + 2, ctx)
  let _p1 = print(enc_i(17, 7, 5, 0))
  return emit_hcall3_tag_e_2(e, pc3)
}

fn emit_hcall3_tag_e_2(e: Expr, pc3: Int) {
  let _pop1 = pop_reg(6)
  let _pop0 = pop_reg(8)
  let _p2 = print(enc_i(2, 1, 0, 40))
  return emit_hcall3_tag_e_3(e, pc3)
}

fn emit_hcall3_tag_e_3(e: Expr, pc3: Int) {
  let _p3 = print(enc_i(127, 0, 0, 4))
  let _p4 = print(enc_i(17, 5, 0, 0))
  let _p5 = print(enc_i(2, 9, 0, get_emit_tag()))
  return emit_hcall3_tag_e_4(e, pc3)
}

fn emit_hcall3_tag_e_4(e: Expr, pc3: Int) {
  let _p6 = print(enc_i(3, 5, 9, 0))
  let _p7 = print(enc_i(2, 9, 0, peek(e, 8)))
  let _p8 = print(enc_i(3, 5, 9, 8))
  return emit_hcall3_tag_e_5(pc3)
}

fn emit_hcall3_tag_e_5(pc3: Int) {
  let _p9 = print(enc_i(3, 5, 8, 16))
  let _p10 = print(enc_i(3, 5, 6, 24))
  let _p11 = print(enc_i(3, 5, 7, 32))
  return pc3 + 15
}

fn emit_hprint_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let tag = get_emit_tag()
  let v = peek(e, 8)
  let pc1 = compile_expr(v, pc, ctx)
  return emit_hprint_tag_e_1(tag, pc1)
}

fn emit_hprint_tag_e_1(tag: Int, pc1: Int) {
  let _p1 = print(enc_i(17, 6, 5, 0))
  let _p2 = print(enc_i(2, 1, 0, 16))
  let _p3 = print(enc_i(127, 0, 0, 4))
  return emit_hprint_tag_e_2(tag, pc1)
}

fn emit_hprint_tag_e_2(tag: Int, pc1: Int) {
  let _p4 = print(enc_i(17, 5, 0, 0))
  let _p5 = print(enc_i(2, 8, 0, tag))
  let _p6 = print(enc_i(3, 5, 8, 0))
  return emit_hprint_tag_e_3(pc1)
}

fn emit_hprint_tag_e_3(pc1: Int) {
  let _p7 = print(enc_i(3, 5, 6, 8))
  return pc1 + 7
}

fn emit_henci_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 32), pc, ctx)
  let _psh = push_reg(5)
  let _p2 = print(enc_i(2, 1, 0, 40))
  return emit_henci_tag_e_3(e, emit_halloc_tag_fid(e, pc1))
}

fn emit_henci_tag_e_3(e: Expr, pc1: Int) {
  let _p9 = print(enc_i(2, 8, 0, peek(e, 16)))
  let _p10 = print(enc_i(3, 5, 8, 16))
  let _p11 = print(enc_i(2, 8, 0, peek(e, 24)))
  return emit_henci_tag_e_4(pc1)
}

fn emit_henci_tag_e_4(pc1: Int) {
  let _p12 = print(enc_i(3, 5, 8, 24))
  let _pop = pop_reg(6)
  let _p13 = print(enc_i(3, 5, 6, 32))
  return pc1 + 16
}

fn emit_hencr_tag_e(e: Expr, pc: Int, ctx: Ctx) {
  let _p1 = print(enc_i(2, 1, 0, 40))
  let _p2 = print(enc_i(127, 0, 0, 4))
  let _p3 = print(enc_i(17, 5, 0, 0))
  return emit_hencr_tag_e_1(e, pc)
}

fn emit_hencr_tag_e_1(e: Expr, pc: Int) {
  let _p4 = print(enc_i(2, 8, 0, get_emit_tag()))
  let _p5 = print(enc_i(3, 5, 8, 0))
  let _p6 = print(enc_i(2, 8, 0, peek(e, 8)))
  return emit_hencr_tag_e_2(e, pc)
}

fn emit_hencr_tag_e_2(e: Expr, pc: Int) {
  let _p7 = print(enc_i(3, 5, 8, 8))
  let _p8 = print(enc_i(2, 8, 0, peek(e, 16)))
  let _p9 = print(enc_i(3, 5, 8, 16))
  return emit_hencr_tag_e_3(e, pc)
}

fn emit_hencr_tag_e_3(e: Expr, pc: Int) {
  let _p10 = print(enc_i(2, 8, 0, peek(e, 24)))
  let _p11 = print(enc_i(3, 5, 8, 24))
  let _p12 = print(enc_i(2, 8, 0, peek(e, 32)))
  return emit_hencr_tag_e_4(pc)
}

fn emit_hencr_tag_e_4(pc: Int) {
  let _p13 = print(enc_i(3, 5, 8, 32))
  return pc + 13
}

// print clobbers e — Call1 imm helpers restore e; park pc in emit_tag.
fn emit_encr_e(e: Expr, pc: Int, ctx: Ctx) {
  let _s = set_emit_tag(pc)
  return emit_encr_body(e)
}

fn emit_encr_body(e: Expr) {
  let _a = print_imm_r1(peek(e, 8))
  let _b = print_imm_r2(peek(e, 16))
  let _c = print_imm_r3(peek(e, 24))
  return emit_encr_tail(e)
}

fn emit_encr_tail(e: Expr) {
  let _d = print_imm_r4(peek(e, 32))
  let _p5 = print(enc_i(2, 5, 0, 0))
  return emit_encr_fin()
}

fn emit_encr_fin() {
  let _p6 = print(enc_i(127, 0, 0, 7))
  let _p7 = print(enc_i(17, 5, 0, 0))
  return emit_encr_fin2()
}

fn emit_encr_fin2() {
  let _p8 = print(enc_i(2, 0, 0, 0))
  return get_emit_tag() + 8
}

fn emit_call3_e(e: Expr, pc: Int, ctx: Ctx) {
  let pc1 = compile_expr(peek(e, 16), pc, ctx)
  let _p0 = push_reg(5)
  let pc2 = compile_expr(peek(e, 24), pc1 + 2, ctx)
  return emit_call3_e_1(e, get_emit_ctx(), pc2)
}

fn emit_call3_e_1(e: Expr, ctx: Ctx, pc2: Int) {
  let _p1 = push_reg(5)
  return emit_call3_e_1c(e, ctx, pc2)
}

fn emit_call3_e_1c(e: Expr, ctx: Ctx, pc2: Int) {
  let pc3 = compile_expr(peek(e, 32), pc2 + 2, ctx)
  return emit_call3_e_1d(e, get_emit_ctx(), pc3)
}

fn emit_call3_e_1d(e: Expr, ctx: Ctx, pc3: Int) {
  let _p7 = print_move_rd_from_r5(7)
  return emit_call3_e_2(e, ctx, pc3)
}

fn emit_call3_e_2(e: Expr, ctx: Ctx, pc3: Int) {
  let _pop1 = pop_reg(6)
  let _pop0 = pop_reg(5)
  let _s = save_cross_call()
  return emit_call3_e_3(e, ctx, pc3)
}

fn emit_call3_e_3(e: Expr, ctx: Ctx, pc3: Int) {
  let _pm1 = print_move_rd_from_r5(1)
  let _pm2 = print_move_r2_from_r6()
  let _pm3 = print_move_r3_from_r7()
  return emit_call3_e_4(e, ctx, pc3)
}

fn print_move_r3_from_r7() {
  let _p = print(enc_i(17, 3, 7, 0))
  return 0
}

fn emit_call3_e_4(e: Expr, ctx: Ctx, pc3: Int) {
  let p = pc3
  let target = ctx_target(ctx, peek(e, 8))
  return emit_call_rest(p + print_call(target), 42)
}

fn compile_expr(e: Expr, pc: Int, ctx: Ctx) {
  let _s = set_emit_ctx(ctx)
  return compile_expr_disp(e, pc, ctx)
}

fn compile_expr_disp(e: Expr, pc: Int, ctx: Ctx) {
  return match e {
    Num(v) => emit_num(v, pc),
    Add(l, r) => emit_bin_add_op(emit_bin_arith_body(e, pc, ctx)),
    Sub(l, r) => emit_bin_sub_op(emit_bin_arith_body(e, pc, ctx)),
    Var(id) => emit_reg_move(pc, 8 + id),
    Let(id, val, body) => emit_let_e(e, pc, ctx),
    Eq(l, r) => emit_bin_eq_tail(emit_bin_arith_body(e, pc, ctx)),
    Lt(l, r) => emit_bin_lt_tail(emit_bin_arith_body(e, pc, ctx)),
    If(c, t, f) => emit_if_e(e, pc, ctx),
    Arg(i) => emit_reg_move(pc, 1 + i),
    Call0(fid) => emit_call0_e(e, pc, ctx),
    Call1(fid, a0) => emit_call1_e(e, pc, ctx),
    Call2(fid, a0, a1) => emit_call2_e(e, pc, ctx),
    Call3(_, _, _, _) => emit_call3_e(e, pc, ctx),
    Peek(base, off) => emit_peek_e(e, pc, ctx),
    Print(v) => emit_print_e(e, pc, ctx),
    EncI(_, _, _, _) => emit_enci_e(e, pc, ctx),
    EncR(_, _, _, _) => emit_encr_e(e, pc, ctx),
    HNum(v) => emit_htag1(v, 0, pc),
    HAdd(l, r) => emit_hbin2_tag(e, pc, 1),
    HSub(l, r) => emit_hbin2_tag(e, pc, 2),
    HVar(id) => emit_htag1(id, 3, pc),
    HLet(id, val, body) => emit_hlet_set(e, pc, 4),
    HEq(l, r) => emit_hbin2_tag(e, pc, 5),
    HLt(l, r) => emit_hbin2_tag(e, pc, 6),
    HIf(c, t, f) => emit_hif_set(e, pc, 7),
    HArg(i) => emit_htag1(i, 8, pc),
    HCall0(fid) => emit_htag1(fid, 9, pc),
    HCall1(fid, a0) => emit_hcall1_set(e, pc, 10),
    HCall2(fid, a0, a1) => emit_hlet_set(e, pc, 11),
    HCall3(_, _, _, _) => emit_hcall3_set(e, pc, 12),
    HPeek(base, off) => emit_hassert_set(e, pc, 13),
    HPrint(v) => emit_hprint_set(e, pc, 14),
    HEncI(_, _, _, _) => emit_henci_set(e, pc, 15),
    HEncR(_, _, _, _) => emit_hencr_set(e, pc, 16),
    Poke(base, off, val) => emit_poke_e(e, pc, ctx),
    HF(id, arity, body) => emit_hhf_set(e, pc, 0),
    HFnil() => emit_hhfnil_tag(pc, 0),
    HFcons(hd, tl) => emit_hbin2_tag(e, pc, 1),
    HHNum(v) => emit_htag1(v, 17, pc),
    HHAdd(l, r) => emit_hbin2_tag(e, pc, 18),
    HHSub(l, r) => emit_hbin2_tag(e, pc, 19),
    HHVar(id) => emit_htag1(id, 20, pc),
    HHLet(id, val, body) => emit_hlet_set(e, pc, 21),
    HHEq(l, r) => emit_hbin2_tag(e, pc, 22),
    HHLt(l, r) => emit_hbin2_tag(e, pc, 23),
    HHIf(c, t, f) => emit_hif_set(e, pc, 24),
    HHArg(i) => emit_htag1(i, 25, pc),
    HHCall0(fid) => emit_htag1(fid, 26, pc),
    HHCall1(fid, a0) => emit_hcall1_set(e, pc, 27),
    HHCall2(fid, a0, a1) => emit_hlet_set(e, pc, 28),
    HHCall3(_, _, _, _) => emit_hcall3_set(e, pc, 29),
    HHPeek(base, off) => emit_hassert_set(e, pc, 30),
    HHPrint(v) => emit_hprint_set(e, pc, 31),
    HHEncI(_, _, _, _) => emit_henci_set(e, pc, 32),
    HHEncR(_, _, _, _) => emit_hencr_set(e, pc, 33),
    HP(body) => emit_hprint_set(e, pc, 0),
    HM(entry, fns) => emit_hcall1_set(e, pc, 1),
    HC(fns, base) => emit_hassert_set(e, pc, 0),
    Assert(c, code) => emit_assert_e(e, pc, ctx),
    HNumDyn(v) => emit_hnum_dyn_e(e, pc, ctx),
    HAssert(c, code) => emit_hassert_set(e, pc, 34),
    HHNumDyn(v) => emit_hprint_set(e, pc, 35),
    HPoke(base, off, val) => emit_hpoke_set(e, pc, 36),
    HHF(id, arity, body) => emit_hhf_set(e, pc, 37),
    HHFnil() => emit_hhfnil_tag(pc, 38),
    HHFcons(hd, tl) => emit_hbin2_tag(e, pc, 39),
    HHAssert(c, code) => emit_hassert_set(e, pc, 40),
    HHPoke(base, off, val) => emit_hpoke_set(e, pc, 41),
    HHHNumDyn(v) => emit_hprint_set(e, pc, 42),
    HHHAssert(c, code) => emit_hassert_set(e, pc, 43),
    HHHPoke(base, off, val) => emit_hpoke_set(e, pc, 44),
    HHHHNumDyn(v) => emit_hprint_set(e, pc, 45),
    HHHF(id, arity, body) => emit_hhf_set(e, pc, 46),
    HHHFnil() => emit_hhfnil_tag(pc, 47),
    HHHFcons(hd, tl) => emit_hbin2_tag(e, pc, 48),
    HHHHAssert(c, code) => emit_hassert_set(e, pc, 49),
    HHHHPoke(base, off, val) => emit_hpoke_set(e, pc, 50),
    HHHHHNumDyn(v) => emit_hprint_set(e, pc, 51)
  }
}

// print clobbers arg regs — stash pc in local (r8) across both words.
fn emit_ret(pc: Int) {
  let p = pc
  let _p1 = print(enc_i(17, 0, 5, 0))
  let _p2 = print(enc_r(49, 0, 0, 0))
  return p + 2
}

fn emit_fn_body(f: Fn, pc: Int, ctx: Ctx) {
  return match f {
    F(id, arity, body) => emit_ret(compile_expr(body, pc, ctx))
  }
}

fn emit_fns(fns: Fns, pc: Int, ctx: Ctx) {
  return match fns {
    Fnil() => pc,
    Fcons(hd, tl) => emit_fns(tl, emit_fn_body(hd, pc, ctx), ctx)
  }
}

// enc_i/print clobber arg regs (r1..r5); stash pc in a local first.
fn finish(pc: Int) {
  let p = pc
  let _p1 = print(enc_i(17, 1, 5, 0))
  let _p2 = print(enc_i(127, 0, 0, 1))
  return finish2(p)
}

fn finish2(pc: Int) {
  let p = pc
  let _p3 = print(enc_i(2, 1, 0, 0))
  let _p4 = print(enc_i(127, 0, 0, 5))
  return p + 4
}

fn emit_prelude(entry_pc: Int) {
  let ep = entry_pc
  let _p0 = print(enc_i(48, 0, 0, ep))
  let _p1 = print(enc_i(17, 6, 0, 0))
  return emit_prelude2()
}

fn emit_prelude2() {
  let _p2 = print(enc_i(2, 5, 0, 0))
  let _p3 = print(enc_i(33, 6, 5, 6))
  return emit_prelude3()
}

fn emit_prelude3() {
  let _p4 = print(enc_i(17, 1, 6, 0))
  let _p5 = print(enc_i(127, 0, 0, 1))
  return emit_prelude4()
}

fn emit_prelude4() {
  let _p6 = print(enc_i(17, 1, 6, 0))
  let _p7 = print(enc_i(127, 0, 0, 5))
  return 8
}

fn compile_module(entry: Int, fns: Fns) {
  let fs = fns
  let entry_pc = lookup_pc(fs, entry, 8)
  return compile_module_stashed(fs, entry_pc)
}

// emit_prelude prints clobber args — keep fns in a local across the Call1.
fn compile_module_stashed(fns: Fns, entry_pc: Int) {
  let fs = fns
  let _pre = emit_prelude(entry_pc)
  return compile_module_bodies(fs)
}

fn compile_module_bodies(fns: Fns) {
  let fs = fns
  let ctx = C(fs, 8)
  return emit_fns(fs, 8, ctx)
}

// Dual-surface native ADT: clay_to_ir maps Num/Add/Sub/Var/Let/Eq/Lt/If/Arg/Call0–3/Peek/P/M/F* → these (not H*), so
// self-apply mains construct codegen Expr/Prog/Fn tags (Num=13..Call3=25, Peek=26, P=0, M=1, …).
// Bases via 25000*k (same pattern as parse_expr). 500000 = 20*25000 — above plant IR (~350k).
fn native_base() {
  let a = 25000
  let b = a + a + a + a
  return native_base2(b)
}

fn native_base2(b: Int) {
  // b = 100000; 5*b = 500000
  let c = b + b
  return native_base3(c, b)
}

fn native_base3(c: Int, b: Int) {
  let d = c + c
  return d + b
}

fn native_init() {
  let b = native_base()
  let _s = poke(b, 0, b + 8)
  return 0
}

fn native_alloc(n: Int) {
  let p = peek(native_base(), 0)
  let _u = poke(native_base(), 0, p + n)
  return p
}

fn native_num(v: Int) {
  let _t = set_emit_tag(13)
  return native_tag1(v)
}

fn native_var(id: Int) {
  let _t = set_emit_tag(16)
  return native_tag1(id)
}

fn native_arg(i: Int) {
  let _t = set_emit_tag(21)
  return native_tag1(i)
}

fn native_call0(fid: Int) {
  let _t = set_emit_tag(22)
  return native_tag1(fid)
}

fn native_tag1(v: Int) {
  let p = native_alloc(16)
  return native_tag1_store(p, v)
}

fn native_tag1_store(p: Int, v: Int) {
  let _t = poke(p, 0, get_emit_tag())
  let _v = poke(p, 8, v)
  return p
}

fn native_add(l: Expr, r: Expr) {
  let _t = set_emit_tag(14)
  return native_bin(l, r)
}

fn native_sub(l: Expr, r: Expr) {
  let _t = set_emit_tag(15)
  return native_bin(l, r)
}

fn native_eq(l: Expr, r: Expr) {
  let _t = set_emit_tag(18)
  return native_bin(l, r)
}

fn native_lt(l: Expr, r: Expr) {
  let _t = set_emit_tag(19)
  return native_bin(l, r)
}

fn native_call1(fid: Int, a0: Expr) {
  let _t = set_emit_tag(23)
  return native_call1b(fid, a0)
}

fn native_call1b(fid: Int, a0: Expr) {
  let p = native_alloc(24)
  return native_bin_fill(p, fid, a0)
}

fn native_call2(fid: Int, a0: Expr, a1: Expr) {
  let _s = set_emit_tag(a1)
  return native_call2b(fid, a0)
}

fn native_call2b(fid: Int, a0: Expr) {
  let p = native_alloc(32)
  return native_call2c(p, fid, a0)
}

fn native_call2c(p: Int, fid: Int, a0: Expr) {
  let _t = poke(p, 0, 24)
  let _f = poke(p, 8, fid)
  let _a = poke(p, 16, a0)
  return native_tri_tail(p)
}

// Call3 ADT: clay Let(set_emit_ctx(a2), Call3(native_call3, fid, a0, a1)).
// a1 parked in tag (like Call2); a2 stays in ctx (native_num only touches tag).
fn native_call3(fid: Int, a0: Expr, a1: Expr) {
  let _s = set_emit_tag(a1)
  return native_call3b(fid, a0)
}

fn native_call3b(fid: Int, a0: Expr) {
  let p = native_alloc(40)
  return native_call3c(p, fid, a0)
}

fn native_call3c(p: Int, fid: Int, a0: Expr) {
  let _t = poke(p, 0, 25)
  let _f = poke(p, 8, fid)
  let _a = poke(p, 16, a0)
  return native_call3_tail(native_tri_tail(p))
}

fn native_call3_tail(p: Int) {
  let a2 = get_emit_ctx()
  let _2 = poke(p, 32, a2)
  return p
}

fn native_peek(base: Expr, off: Int) {
  let _s = set_emit_tag(off)
  return native_peek2(base)
}

fn native_peek2(base: Expr) {
  let p = native_alloc(24)
  let o = get_emit_tag()
  return native_peek4(p, base, o)
}

fn native_peek4(p: Int, base: Expr, off: Int) {
  let _t = poke(p, 0, 26)
  let _b = poke(p, 8, base)
  let _o = poke(p, 16, off)
  return p
}


// If/Let are 3 kids — stash last in emit_tag_slot, then fill (Call3 max).
fn native_if(c: Expr, t: Expr, f: Expr) {
  let _s = set_emit_tag(f)
  return native_if2(c, t)
}

fn native_if2(c: Expr, t: Expr) {
  let p = native_alloc(32)
  return native_if3(p, c, t)
}

fn native_if3(p: Int, c: Expr, t: Expr) {
  let _t = poke(p, 0, 20)
  let _c = poke(p, 8, c)
  let _k = poke(p, 16, t)
  return native_tri_tail(p)
}

fn native_let(id: Int, val: Expr, body: Expr) {
  let _s = set_emit_tag(body)
  return native_let2(id, val)
}

fn native_let2(id: Int, val: Expr) {
  let p = native_alloc(32)
  return native_let3(p, id, val)
}

fn native_let3(p: Int, id: Int, val: Expr) {
  let _t = poke(p, 0, 17)
  let _i = poke(p, 8, id)
  let _v = poke(p, 16, val)
  return native_tri_tail(p)
}

fn native_tri_tail(p: Int) {
  let x = get_emit_tag()
  let _x = poke(p, 24, x)
  return p
}

fn native_bin(l: Expr, r: Expr) {
  let ll = l
  let rr = r
  let p = native_alloc(24)
  return native_bin_fill(p, ll, rr)
}

fn native_bin_fill(p: Int, l: Expr, r: Expr) {
  let _t = poke(p, 0, get_emit_tag())
  let _l = poke(p, 8, l)
  let _r = poke(p, 16, r)
  return p
}

fn native_p(body: Expr) {
  let _t = set_emit_tag(0)
  return native_tag1(body)
}

// Prog M / Fn / Fns — dual-surface module construction (tags Prog M=1, Fn F=0, Fns 0/1).
fn native_m(entry: Int, fns: Fns) {
  let _t = set_emit_tag(1)
  return native_bin(entry, fns)
}

fn native_f(id: Int, arity: Int, body: Expr) {
  let _s = set_emit_tag(body)
  return native_f2(id, arity)
}

fn native_f2(id: Int, arity: Int) {
  let p = native_alloc(32)
  return native_f3(p, id, arity)
}

fn native_f3(p: Int, id: Int, arity: Int) {
  let _t = poke(p, 0, 0)
  let _i = poke(p, 8, id)
  let _a = poke(p, 16, arity)
  return native_tri_tail(p)
}

fn native_fnil() {
  let p = native_alloc(8)
  let _t = poke(p, 0, 0)
  return p
}

fn native_fcons(hd: Fn, tl: Fns) {
  let _t = set_emit_tag(1)
  return native_bin(hd, tl)
}

fn native_c(fns: Fns, base: Int) {
  let _t = set_emit_tag(0)
  return native_bin(fns, base)
}

// Fake ctx: Add/Num emit ignore ctx; C/Fnil lower to HC/HFnil (wrong tags).
fn compile_p(body: Expr) {
  let b = body
  return finish(compile_expr(b, 0, b))
}

fn compile_prog(p: Prog) {
  return match p {
    P(body) => compile_p(body),
    M(entry, fns) => compile_module(entry, fns)
  }
}
