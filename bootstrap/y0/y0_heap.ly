// Y0 heap-tag codegen (M6f-A / M6g-B): subject + H* IR via peek dispatch.
// No main — tests append main via _heap_driver.
// Subject tags: Num=0 … Call3=12 Peek=13 Print=14 EncI=15 EncR=16
// H* IR tags (allocate subject cells): HNum=17 … HEncR=33 — append only;
// do not renumber. Full HH* self-apply on host codegen (HHNum…HHEncR).
// M6g-B-c: Assert=34, HNumDyn=35 (heap ADT tags; emit words match codegen).
// M6g-B-d: Poke=36.
// M6g-B-e: HF=37, HFnil=38, HFcons=39.
// M6g-B-f: HAssert=40 (meta-alloc Assert cell tag 34; emit matches codegen HAssert).
// M6g-B-g: HPoke=41 (meta-alloc Poke tag 36); HHNumDyn=42 (meta-alloc HNumDyn tag 35).
// M6g-B-h: HHAssert=43 (meta-alloc HAssert cell tag 40; emit matches codegen HHAssert).
// M6g-B-i: HHPoke=44 (meta-alloc HPoke cell tag 41; emit matches codegen HHPoke).
// M6g-B-j: HHHNumDyn=45 (meta-alloc HHNumDyn cell tag 42).
// M6g-B-k: HHF=46 / HHFnil=47 / HHFcons=48 (meta-alloc HF*/37–39).
// M6g-B-l: HHHAssert=49 (meta-alloc HHAssert cell tag 43).
// M6g-B-m: HHHPoke=50 (meta-alloc HHPoke cell tag 44).
// M6g-B-n: HHHHNumDyn=51 (meta-alloc HHHNumDyn cell tag 45).
// Shrink: packs + dispatch inline; dynamic enc_i push/pop/move; print_halloc(sz).
// Module (no Ctx): Fn / Fns separate ADTs; compile_module uses high-memory
// scratch slot for fns ptr (host-safe stand-in for emission-time r11).

type Expr =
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
  | Assert(c: Expr, code: Int)
  | HNumDyn(v: Expr)
  | Poke(base: Expr, off: Int, val: Expr)
  | HF(id: Int, arity: Int, body: Expr)
  | HFnil()
  | HFcons(hd: Expr, tl: Expr)
  | HAssert(c: Expr, code: Int)
  | HPoke(base: Expr, off: Int, val: Expr)
  | HHNumDyn(v: Expr)
  | HHAssert(c: Expr, code: Int)
  | HHPoke(base: Expr, off: Int, val: Expr)
  | HHHNumDyn(v: Expr)
  | HHF(id: Int, arity: Int, body: Expr)
  | HHFnil()
  | HHFcons(hd: Expr, tl: Expr)
  | HHHAssert(c: Expr, code: Int)
  | HHHPoke(base: Expr, off: Int, val: Expr)
  | HHHHNumDyn(v: Expr)

type Fn =
  | F(id: Int, arity: Int, body: Expr)

type Fns =
  | Fnil()
  | Fcons(hd: Fn, tl: Fns)

fn print_load_imm_r5(v: Int) {
  let w = enc_i(2, 5, 0, v)
  let _p = print(w)
  return 0
}

// Dynamic rs (clay_to_ir EncI rd/rs ladder). Shrinks per-reg move helpers.
fn print_move_r5_from(rs: Int) {
  let w = enc_i(17, 5, rs, 0)
  let _p = print(w)
  return 0
}

fn emit_num(v: Int, pc: Int) {
  let _w = print_load_imm_r5(v)
  return pc + 1
}

fn emit_var(id: Int, pc: Int) {
  let rd = 8 + id
  let _w = print_move_r5_from(rd)
  return pc + 1
}

fn emit_arg(i: Int, pc: Int) {
  let rs = 1 + i
  let _w = print_move_r5_from(rs)
  return pc + 1
}

fn print_move_r7() {
  let m = enc_i(17, 7, 5, 0)
  let _p = print(m)
  return 0
}

fn print_add_insn() {
  let a = enc_r(16, 5, 7, 5)
  let _p = print(a)
  return 0
}

fn print_sub_insn() {
  let a = enc_r(18, 5, 7, 5)
  let _p = print(a)
  return 0
}

fn compile_bin_left(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 8), pc)
  let _x = print_move_r7()
  return pc1 + 1
}

fn emit_add(e: Int, pc: Int) {
  let base = e
  let pc1 = compile_bin_left(base, pc)
  return emit_add_right(base, pc1)
}

fn emit_add_right(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 16), pc1)
  let _y = print_add_insn()
  return pc2 + 1
}

fn emit_sub(e: Int, pc: Int) {
  let base = e
  let pc1 = compile_bin_left(base, pc)
  return emit_sub_right(base, pc1)
}

fn emit_sub_right(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 16), pc1)
  let _y = print_sub_insn()
  return pc2 + 1
}

fn print_jeq_r7_r5(target: Int) {
  let jtrue = enc_i(33, 7, 5, target)
  let _p2 = print(jtrue)
  return 0
}

fn print_load0_r5() {
  let z = enc_i(2, 5, 0, 0)
  let _p3 = print(z)
  return 0
}

fn print_jmp(target: Int) {
  let jend = enc_i(32, 0, 0, target)
  let _p4 = print(jend)
  return 0
}

fn print_load1_r5() {
  let one = enc_i(2, 5, 0, 1)
  let _p5 = print(one)
  return 0
}

fn emit_eq_tail(pc2: Int) {
  let _p2 = print_jeq_r7_r5(pc2 + 3)
  return emit_eq_tail2(pc2)
}

fn emit_eq_tail2(pc2: Int) {
  let _p3 = print_load0_r5()
  return emit_eq_tail3(pc2)
}

fn emit_eq_tail3(pc2: Int) {
  let _p4 = print_jmp(pc2 + 4)
  return emit_eq_tail4(pc2)
}

fn emit_eq_tail4(pc2: Int) {
  let _p5 = print_load1_r5()
  return pc2 + 4
}

fn emit_eq(e: Int, pc: Int) {
  let base = e
  let pc1 = compile_bin_left(base, pc)
  return emit_eq_right(base, pc1)
}

fn emit_eq_right(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 16), pc1)
  return emit_eq_tail(pc2)
}

fn emit_lt(e: Int, pc: Int) {
  let base = e
  let pc1 = compile_bin_left(base, pc)
  return emit_lt_right(base, pc1)
}

fn emit_lt_right(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 16), pc1)
  return emit_lt_tail(pc2)
}

fn print_sub_r6_r7_r5() {
  let d = enc_r(18, 6, 7, 5)
  let _p2 = print(d)
  return 0
}

fn emit_lt_tail(pc2: Int) {
  let _p2 = print_sub_r6_r7_r5()
  return emit_lt_tail2(pc2)
}

fn print_move_r1_r6() {
  let mv = enc_i(17, 1, 6, 0)
  let _p3 = print(mv)
  return 0
}

fn emit_lt_tail2(pc2: Int) {
  let _p3 = print_move_r1_r6()
  return emit_lt_tail3(pc2)
}

fn print_sys_isneg() {
  let sy = enc_i(127, 0, 0, 6)
  let _p4 = print(sy)
  return 0
}

fn emit_lt_tail3(pc2: Int) {
  let _p4 = print_sys_isneg()
  return emit_lt_tail4(pc2)
}

fn emit_lt_tail4(pc2: Int) {
  let _p5 = print_move_r5_from(0)
  return pc2 + 4
}

fn emit_let(e: Int, pc: Int) {
  let base = e
  let val = peek(base, 16)
  return emit_let_go(base, val, pc)
}

fn emit_let_go(base: Int, val: Int, pc: Int) {
  let b = base
  let pc1 = compile_expr(val, pc)
  return emit_let_after(b, pc1)
}

fn emit_let_after(e: Int, pc1: Int) {
  let id = peek(e, 8)
  return emit_let_after_body(e, id, pc1)
}

fn emit_let_after_body(e: Int, id: Int, pc1: Int) {
  let body = peek(e, 24)
  return emit_let_store(id, body, pc1)
}

fn print_store_r8() {
  let m = enc_i(17, 8, 5, 0)
  let _p1 = print(m)
  return 0
}

fn print_store_r9() {
  let m = enc_i(17, 9, 5, 0)
  let _p1 = print(m)
  return 0
}

fn print_store_r10() {
  let m = enc_i(17, 10, 5, 0)
  let _p1 = print(m)
  return 0
}

fn emit_let_store(id: Int, body: Int, pc1: Int) {
  let _w = match id == 0 {
    1 => print_store_r8(),
    0 => match id == 1 {
      1 => print_store_r9(),
      0 => print_store_r10()
    }
  }
  return compile_expr(body, pc1 + 1)
}

fn emit_if(e: Int, pc: Int) {
  let base = e
  let c = peek(base, 8)
  return emit_if_go_c(base, c, pc)
}

fn emit_if_go_c(base: Int, c: Int, pc: Int) {
  let b = base
  let pc1 = compile_expr(c, pc)
  return emit_if_tf(b, pc1)
}

fn emit_if_tf(e: Int, pc1: Int) {
  let t = peek(e, 16)
  let f = peek(e, 24)
  return emit_if_rest(t, f, pc1)
}

fn emit_if_rest(t: Int, f: Int, pc1: Int) {
  let tt = t
  let ff = f
  let p = pc1
  return emit_if_rest2(tt, ff, p)
}

fn emit_if_rest2(tt: Int, ff: Int, p: Int) {
  let else_pc = p + 2 + size_expr(tt) + 1
  return emit_if_jelse(tt, ff, else_pc)
}

fn print_zero_r6() {
  let z = enc_i(2, 6, 0, 0)
  let _pz = print(z)
  return 0
}

fn print_jelse(else_pc: Int) {
  let jelse = enc_i(33, 5, 6, else_pc)
  let _p1 = print(jelse)
  return 0
}

fn emit_if_jelse(t: Int, f: Int, else_pc: Int) {
  let tt = t
  let ff = f
  let ep = else_pc
  return emit_if_jelse_do(tt, ff, ep)
}

fn emit_if_jelse_do(tt: Int, ff: Int, ep: Int) {
  let _z = print_zero_r6()
  return emit_if_jelse_do2(tt, ff, ep)
}

fn emit_if_jelse_do2(tt: Int, ff: Int, ep: Int) {
  let a = tt
  let b = ff
  let c = ep
  return emit_if_jelse_do3(a, b, c)
}

fn emit_if_jelse_do3(a: Int, b: Int, c: Int) {
  let _j = print_jelse(c)
  return emit_if_go(a, b, c)
}

fn emit_if_go(t: Int, f: Int, else_pc: Int) {
  let tt = t
  let ff = f
  let ep = else_pc
  return emit_if_go_calc(tt, ff, ep)
}

fn emit_if_go_calc(tt: Int, ff: Int, ep: Int) {
  let then_pc = ep - 1 - size_expr(tt)
  return emit_if_go2(tt, ff, then_pc)
}

fn emit_if_go2(t: Int, f: Int, then_pc: Int) {
  let ff = f
  let pc2 = compile_expr(t, then_pc)
  return emit_if_after_then(ff, pc2)
}

fn emit_if_after_then(f: Int, pc2: Int) {
  let end_pc = pc2 + 1 + size_expr(f)
  return emit_if_else(f, pc2, end_pc)
}

fn emit_if_else(f: Int, pc2: Int, end_pc: Int) {
  let ff = f
  let pp = pc2
  let _p2 = print_jmp(end_pc)
  return compile_expr(ff, pp + 1)
}

// size_expr / size_dispatch*: single copy lives with the module path (below).
// Duplicate size_* chains formerly here bloated clay_to_ir CALL PC past int16.

fn push_adj() {
  let a = enc_i(19, 12, 12, 8)
  let _p1 = print(a)
  return 0
}

fn push_reg_store(r: Int) {
  let s = enc_i(3, 12, r, 0)
  let _p2 = print(s)
  return 0
}

fn push_reg(r: Int) {
  let _a = push_adj()
  return push_reg_store(r)
}

fn pop_adj() {
  let a = enc_i(17, 12, 12, 8)
  let _p2 = print(a)
  return 0
}

fn pop_reg_load(r: Int) {
  let l = enc_i(1, r, 12, 0)
  let _p1 = print(l)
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

fn print_call(fid: Int) {
  let c = enc_i(48, 0, 0, fid)
  let _p = print(c)
  return 0
}

// Module fns scratch (emission-time; not Ctx ADT). Mid-memory so we stay
// above ~40KB clay images and below the stack; 100000 = 25000*4 (16-bit imms).
fn mod_fns_slot() {
  let a = 25000
  return a + a + a + a
}

fn set_mod_fns(fns: Int) {
  let slot = mod_fns_slot()
  let _p = poke(slot, 0, fns)
  return 0
}

fn clear_mod_fns() {
  let slot = mod_fns_slot()
  let _p = poke(slot, 0, 0)
  return 0
}

fn get_mod_fns() {
  let slot = mod_fns_slot()
  return peek(slot, 0)
}

fn resolve_call_target(fid: Int) {
  let fns = get_mod_fns()
  return match fns == 0 {
    1 => fid,
    0 => lookup_pc(fns, fid, 8)
  }
}

fn print_call_resolved(fid: Int) {
  let target = resolve_call_target(fid)
  let _p = print_call(target)
  return 0
}

fn emit_call0(e: Int, pc: Int) {
  let fid = peek(e, 8)
  let _s = save_cross_call()
  return emit_call0_tail(fid, pc)
}

fn emit_call0_tail(fid: Int, pc: Int) {
  let _p = print_call_resolved(fid)
  return emit_call0_rest(pc)
}

fn emit_call0_rest(pc: Int) {
  let _r = restore_cross_call()
  let _po = print_move_r5_from(0)
  return pc + 34
}

fn emit_call1(e: Int, pc: Int) {
  let base = e
  let a0 = peek(base, 16)
  return emit_call1_v(base, a0, pc)
}

fn emit_call1_v(base: Int, a0: Int, pc: Int) {
  let b = base
  let pc1 = compile_expr(a0, pc)
  return emit_call1_after_arg(b, pc1)
}

fn emit_call2(e: Int, pc: Int) {
  let base = e
  let a0 = peek(base, 16)
  return emit_call2_v(base, a0, pc)
}

fn emit_call2_v(base: Int, a0: Int, pc: Int) {
  let b = base
  let pc1 = compile_expr(a0, pc)
  return emit_call2_after_a0(b, pc1)
}

fn print_move_arg_r1() {
  let m1 = enc_i(17, 1, 5, 0)
  let _p1 = print(m1)
  return 0
}

fn emit_call1_after_arg(e: Int, pc1: Int) {
  let fid = peek(e, 8)
  let _s = save_cross_call()
  return emit_call1_move(fid, pc1)
}

fn emit_call1_move(fid: Int, pc1: Int) {
  let _p1 = print_move_arg_r1()
  return emit_call1_tail(fid, pc1)
}

fn emit_call1_tail(fid: Int, pc1: Int) {
  let _p2 = print_call_resolved(fid)
  return emit_call1_rest(pc1)
}

fn emit_call1_rest(pc1: Int) {
  let _r = restore_cross_call()
  let _p3 = print_move_r5_from(0)
  return pc1 + 35
}

fn emit_call2_after_a0(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  let a1 = peek(e, 24)
  return emit_call2_a1(e, a1, pc1)
}

fn emit_call2_a1(e: Int, a1: Int, pc1: Int) {
  let pc2 = compile_expr(a1, pc1 + 2)
  return emit_call2_stage(e, pc2)
}

fn print_move_r6_r5() {
  let m = enc_i(17, 6, 5, 0)
  let _p = print(m)
  return 0
}

fn print_move_r2_r6() {
  let m = enc_i(17, 2, 6, 0)
  let _p = print(m)
  return 0
}

fn emit_call2_stage(e: Int, pc2: Int) {
  let _m = print_move_r6_r5()
  let _pop = pop_reg(5)
  return emit_call2_save(e, pc2)
}

fn emit_call2_save(e: Int, pc2: Int) {
  let fid = peek(e, 8)
  let _s = save_cross_call()
  return emit_call2_args(fid, pc2)
}

fn emit_call2_args(fid: Int, pc2: Int) {
  let _p1 = print_move_arg_r1()
  let _p2 = print_move_r2_r6()
  return emit_call2_call2(fid, pc2)
}

fn emit_call2_call2(fid: Int, pc2: Int) {
  let _p2 = print_call_resolved(fid)
  return emit_call2_rest(pc2)
}

fn emit_call2_rest(pc2: Int) {
  let _r = restore_cross_call()
  let _p3 = print_move_r5_from(0)
  return pc2 + 39
}

fn emit_call3(e: Int, pc: Int) {
  let base = e
  let a0 = peek(base, 16)
  return emit_call3_v(base, a0, pc)
}

fn emit_call3_v(base: Int, a0: Int, pc: Int) {
  let b = base
  let pc1 = compile_expr(a0, pc)
  return emit_call3_after_a0(b, pc1)
}

fn emit_call3_after_a0(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  let a1 = peek(e, 24)
  return emit_call3_a1(e, a1, pc1)
}

fn emit_call3_a1(e: Int, a1: Int, pc1: Int) {
  let pc2 = compile_expr(a1, pc1 + 2)
  return emit_call3_after_a1(e, pc2)
}

fn emit_call3_after_a1(e: Int, pc2: Int) {
  let _psh = push_reg(5)
  let a2 = peek(e, 32)
  return emit_call3_a2(e, a2, pc2)
}

fn emit_call3_a2(e: Int, a2: Int, pc2: Int) {
  let pc3 = compile_expr(a2, pc2 + 2)
  return emit_call3_stage(e, pc3)
}

fn print_move_r7() {
  let m = enc_i(17, 7, 5, 0)
  let _p = print(m)
  return 0
}

fn print_move_r3_r7() {
  let m = enc_i(17, 3, 7, 0)
  let _p = print(m)
  return 0
}

fn emit_call3_stage(e: Int, pc3: Int) {
  let _m = print_move_r7()
  let _pop1 = pop_reg(6)
  return emit_call3_pop0(e, pc3)
}

fn emit_call3_pop0(e: Int, pc3: Int) {
  let _pop0 = pop_reg(5)
  return emit_call3_save(e, pc3)
}

fn emit_call3_save(e: Int, pc3: Int) {
  let fid = peek(e, 8)
  let _s = save_cross_call()
  return emit_call3_args(fid, pc3)
}

fn emit_call3_args(fid: Int, pc3: Int) {
  let _p1 = print_move_arg_r1()
  let _p2 = print_move_r2_r6()
  return emit_call3_arg3(fid, pc3)
}

fn emit_call3_arg3(fid: Int, pc3: Int) {
  let _p3 = print_move_r3_r7()
  return emit_call3_call(fid, pc3)
}

fn emit_call3_call(fid: Int, pc3: Int) {
  let _p = print_call_resolved(fid)
  return emit_call3_rest(pc3)
}

fn emit_call3_rest(pc3: Int) {
  let _r = restore_cross_call()
  let _p3 = print_move_r5_from(0)
  return pc3 + 42
}

fn emit_peek(e: Int, pc: Int) {
  let base = peek(e, 8)
  let pc1 = compile_expr(base, pc)
  return emit_peek_load(e, pc1)
}

fn emit_peek_load(e: Int, pc1: Int) {
  let off = peek(e, 16)
  let w = enc_i(1, 5, 5, off)
  let _p = print(w)
  return pc1 + 1
}

fn emit_print(e: Int, pc: Int) {
  let v = peek(e, 8)
  let pc1 = compile_expr(v, pc)
  return emit_print_tail(pc1)
}

fn emit_print_tail(pc1: Int) {
  let _ps = push_reg(1)
  return emit_print_move(pc1)
}

fn emit_print_move(pc1: Int) {
  let _m = print_move_arg_r1()
  return emit_print_sys(pc1)
}

fn emit_print_sys(pc1: Int) {
  let _s = print_syscall1()
  return emit_print_restore(pc1)
}

fn emit_print_restore(pc1: Int) {
  let _pr = pop_reg(1)
  let _z = print_load_imm_r5(0)
  return pc1 + 7
}

fn emit_enci(e: Int, pc: Int) {
  let imm = peek(e, 32)
  let pc1 = compile_expr(imm, pc)
  return emit_enci_after(e, pc1)
}

// enc_i/print clobber arg regs (r1..r5). Factor encode+print into Call
// helpers so save_cross_call preserves `e`/`pc` across the helper chain.

fn print_enci_op(op: Int) {
  let w1 = enc_i(2, 1, 0, op)
  let _p1 = print(w1)
  return 0
}

fn print_enci_rd(rd: Int) {
  let w2 = enc_i(2, 2, 0, rd)
  let _p2 = print(w2)
  return 0
}

fn print_enci_rs(rs: Int) {
  let w3 = enc_i(2, 3, 0, rs)
  let _p3 = print(w3)
  return 0
}

fn print_encr_rt(rt: Int) {
  let w4 = enc_i(2, 4, 0, rt)
  let _p4 = print(w4)
  return 0
}

fn emit_enci_after(e: Int, pc1: Int) {
  let op = peek(e, 8)
  let _p1 = print_enci_op(op)
  return emit_enci_rd(e, pc1)
}

fn emit_enci_rd(e: Int, pc1: Int) {
  let rd = peek(e, 16)
  let _p2 = print_enci_rd(rd)
  return emit_enci_rs(e, pc1)
}

fn emit_enci_rs(e: Int, pc1: Int) {
  let rs = peek(e, 24)
  let _p3 = print_enci_rs(rs)
  return emit_enci_tail(pc1)
}

fn print_move_r4_r5() {
  let m = enc_i(17, 4, 5, 0)
  let _p = print(m)
  return 0
}

fn print_load_imm_r5_one() {
  let w = enc_i(2, 5, 0, 1)
  let _p = print(w)
  return 0
}

fn print_syscall_enc() {
  let sy = enc_i(127, 0, 0, 7)
  let _p = print(sy)
  return 0
}

fn emit_enci_tail(pc1: Int) {
  let _m = print_move_r4_r5()
  let _o = print_load_imm_r5_one()
  return emit_enci_sys(pc1)
}

fn emit_enci_sys(pc1: Int) {
  let _sy = print_syscall_enc()
  let _out = print_move_r5_from(0)
  return pc1 + 7
}

fn emit_encr(e: Int, pc: Int) {
  let op = peek(e, 8)
  let _p1 = print_enci_op(op)
  return emit_encr_rd(e, pc)
}

fn emit_encr_rd(e: Int, pc: Int) {
  let rd = peek(e, 16)
  let _p2 = print_enci_rd(rd)
  return emit_encr_rs(e, pc)
}

fn emit_encr_rs(e: Int, pc: Int) {
  let rs = peek(e, 24)
  let _p3 = print_enci_rs(rs)
  return emit_encr_rt(e, pc)
}

fn emit_encr_rt(e: Int, pc: Int) {
  let rt = peek(e, 32)
  let _p4 = print_encr_rt(rt)
  return emit_encr_tail(pc)
}

fn print_zero_r5_enc() {
  let w = enc_i(2, 5, 0, 0)
  let _p = print(w)
  return 0
}

fn print_zero_r0() {
  let z = enc_i(2, 0, 0, 0)
  let _p = print(z)
  return 0
}

fn emit_encr_tail(pc: Int) {
  let _z5 = print_zero_r5_enc()
  let _sy = print_syscall_enc()
  return emit_encr_out(pc)
}

fn emit_encr_out(pc: Int) {
  let _out = print_move_r5_from(0)
  let _z0 = print_zero_r0()
  return pc + 8
}

fn compile_expr_num(e: Int, pc: Int) {
  return emit_num(peek(e, 8), pc)
}

fn compile_expr_var(e: Int, pc: Int) {
  return emit_var(peek(e, 8), pc)
}

fn compile_expr_arg(e: Int, pc: Int) {
  return emit_arg(peek(e, 8), pc)
}

fn compile_expr(e: Int, pc: Int) {
  let tag = peek(e, 0)
  return compile_dispatch(tag, e, pc)
}

fn compile_dispatch(tag: Int, e: Int, pc: Int) {
  return match tag == 0 {
    1 => compile_expr_num(e, pc),
    0 => match tag == 1 {
      1 => emit_add(e, pc),
      0 => match tag == 2 {
        1 => emit_sub(e, pc),
        0 => match tag == 3 {
          1 => compile_expr_var(e, pc),
          0 => match tag == 4 {
            1 => emit_let(e, pc),
            0 => match tag == 5 {
              1 => emit_eq(e, pc),
              0 => match tag == 6 {
                1 => emit_lt(e, pc),
                0 => match tag == 7 {
                  1 => emit_if(e, pc),
                  0 => match tag == 8 {
                    1 => compile_expr_arg(e, pc),
                    0 => match tag == 9 {
                      1 => emit_call0(e, pc),
                      0 => match tag == 10 {
                        1 => emit_call1(e, pc),
                        0 => match tag == 11 {
                          1 => emit_call2(e, pc),
                          0 => match tag == 12 {
                            1 => emit_call3(e, pc),
                            0 => match tag == 13 {
                              1 => emit_peek(e, pc),
                              0 => match tag == 14 {
                                1 => emit_print(e, pc),
                                0 => match tag == 15 {
                                  1 => emit_enci(e, pc),
                                  0 => match tag == 16 {
                                    1 => emit_encr(e, pc),
                                    0 => compile_dispatch_ge17(tag, e, pc)
                                  }
                                }
                              }
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}

// Nested match (not Call3 ladder) keeps self-apply image under int16 CALL PC.
fn compile_dispatch_ge17(tag: Int, e: Int, pc: Int) {
  return match tag == 17 {
    1 => emit_hnum(peek(e, 8), pc),
    0 => match tag == 18 {
      1 => emit_hbin2(e, pc, 1),
      0 => match tag == 19 {
        1 => emit_hbin2(e, pc, 2),
        0 => match tag == 20 {
          1 => emit_htag1(peek(e, 8), 3, pc),
          0 => match tag == 21 {
            1 => emit_hlet(e, pc),
            0 => match tag == 22 {
              1 => emit_hbin2(e, pc, 5),
              0 => match tag == 23 {
                1 => emit_hbin2(e, pc, 6),
                0 => match tag == 24 {
                  1 => emit_hif(e, pc),
                  0 => match tag == 25 {
                    1 => emit_htag1(peek(e, 8), 8, pc),
                    0 => match tag == 26 {
                      1 => emit_htag1(peek(e, 8), 9, pc),
                      0 => match tag == 27 {
                        1 => emit_hcall1(e, pc),
                        0 => match tag == 28 {
                          1 => emit_hcall2(e, pc),
                          0 => match tag == 29 {
                            1 => emit_hcall3(e, pc),
                            0 => match tag == 30 {
                              1 => emit_hpeek(e, pc),
                              0 => match tag == 31 {
                                1 => emit_hchild16(e, pc, 14),
                                0 => match tag == 32 {
                                  1 => emit_henci(e, pc),
                                  0 => match tag == 33 {
                                    1 => emit_hencr(e, pc),
                                    0 => compile_dispatch_ge34(tag, e, pc)
                                  }
                                }
                              }
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}

fn compile_dispatch_ge34(tag: Int, e: Int, pc: Int) {
  return match tag == 34 {
    1 => emit_assert(e, pc),
    0 => match tag == 35 {
      1 => emit_hnum_dyn(e, pc),
      0 => match tag == 36 {
        1 => emit_poke(e, pc),
        0 => match tag == 37 {
          1 => emit_hf(e, pc),
          0 => match tag == 38 {
            1 => emit_hfnil_tag(pc, 0),
            0 => match tag == 39 {
              1 => emit_hbin2(e, pc, 1),
              0 => match tag == 40 {
                1 => emit_hassert(e, pc),
                0 => match tag == 41 {
                  1 => emit_hpoke(e, pc),
                  0 => match tag == 42 {
                    1 => emit_hchild16(e, pc, 35),
                    0 => match tag == 43 {
                      1 => emit_hhassert(e, pc),
                      0 => match tag == 44 {
                        1 => emit_hhpoke(e, pc),
                        0 => match tag == 45 {
                          1 => emit_hchild16(e, pc, 42),
                          0 => match tag == 46 {
                            1 => emit_hhf(e, pc),
                            0 => match tag == 47 {
                              1 => emit_hfnil_tag(pc, 38),
                              0 => match tag == 48 {
                                1 => emit_hbin2(e, pc, 39),
                                0 => match tag == 49 {
                                  1 => emit_hhhassert(e, pc),
                                  0 => match tag == 50 {
                                    1 => emit_hhhpoke(e, pc),
                                    0 => match tag == 51 {
                                      1 => emit_hchild16(e, pc, 45),
                                      0 => emit_hnum(0, pc)
                                    }
                                  }
                                }
                              }
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}

// --- M6g-B-e / M6g-B-k: HF* + HHF* (tagged pack) ---

fn emit_hf(e: Int, pc: Int) {
  let body = peek(e, 24)
  let pc1 = compile_expr(body, pc)
  return emit_hf_pack_tag(e, pc1, 0)
}

fn emit_hhf(e: Int, pc: Int) {
  let body = peek(e, 24)
  let pc1 = compile_expr(body, pc)
  return emit_hf_pack_tag(e, pc1, 37)
}

fn emit_hf_pack_tag(e: Int, pc1: Int, tag: Int) {
  let _m = print_move_r6_r5()
  let _a = print_hf_alloc_body()
  return emit_hf_tag_fields(e, pc1, tag)
}

fn print_hf_alloc_body() {
  let _a = print_halloc(32)
  let _b = print_sys_alloc()
  return print_move_r5_from(0)
}

fn emit_hf_tag_fields(e: Int, pc1: Int, tag: Int) {
  let _t = print_store_r8_tag_at0(tag)
  return emit_hf_fields(e, pc1)
}

fn emit_hf_fields(e: Int, pc1: Int) {
  let id = peek(e, 8)
  let _i = print_store_r8_id_at8(id)
  return emit_hf_arity(e, pc1)
}

fn emit_hf_arity(e: Int, pc1: Int) {
  let arity = peek(e, 16)
  let _a = print_store_r8_field(16, arity)
  return emit_hf_body(pc1)
}

fn emit_hf_body(pc1: Int) {
  let w = enc_i(3, 5, 6, 24)
  let _p = print(w)
  return pc1 + 11
}



fn emit_hfnil_tag(pc: Int, tag: Int) {
  let _a = print_hfnil_alloc()
  let _t = print_store_r6_tag_at0(tag)
  return pc + 5
}

fn print_hfnil_alloc() {
  let w1 = enc_i(2, 1, 0, 8)
  let _p1 = print(w1)
  return print_hfnil_sys()
}

fn print_hfnil_sys() {
  let _s = print_sys_alloc()
  return print_move_r5_from(0)
}

fn print_store_r6_tag_at0(tag: Int) {
  let w = enc_i(2, 6, 0, tag)
  let _p = print(w)
  return print_store_r6_at0()
}



// --- M6g-B-f: HAssert (alloc Assert cell tag 34) ---

fn emit_hassert(e: Int, pc: Int) {
  let c = peek(e, 8)
  let pc1 = compile_expr(c, pc)
  return emit_hassert_pack_tag(e, pc1, 34)
}

fn emit_hhassert(e: Int, pc: Int) {
  let c = peek(e, 8)
  let pc1 = compile_expr(c, pc)
  return emit_hassert_pack_tag(e, pc1, 40)
}

fn emit_hhhassert(e: Int, pc: Int) {
  let c = peek(e, 8)
  let pc1 = compile_expr(c, pc)
  return emit_hassert_pack_tag(e, pc1, 43)
}

fn emit_hassert_pack_tag(e: Int, pc1: Int, tag: Int) {
  let _psh = push_reg(5)
  let _a = print_hassert_alloc()
  return emit_hassert_fill_tag(e, pc1, tag)
}

fn print_hassert_alloc() {
  let _a = print_halloc(24)
  let _b = print_sys_alloc()
  return print_move_r5_from(0)
}

fn emit_hassert_fill_tag(e: Int, pc1: Int, tag: Int) {
  let _t = print_store_r8_tag_at0(tag)
  let _pop = pop_reg(6)
  return emit_hassert_code(e, pc1)
}

fn emit_hassert_code(e: Int, pc1: Int) {
  let _s = print_store_r6_at8()
  let code = peek(e, 16)
  return emit_hassert_imm(code, pc1)
}

fn emit_hassert_imm(code: Int, pc1: Int) {
  let _i = print_store_r8_field(16, code)
  return pc1 + 12
}

// --- M6g-B-g / B-i / B-m: HPoke / HHPoke / HHHPoke (tagged pack) ---

fn emit_hpoke(e: Int, pc: Int) {
  let base = peek(e, 8)
  let pc1 = compile_expr(base, pc)
  return emit_hpoke_after_base_tag(e, pc1, 36)
}

fn emit_hhpoke(e: Int, pc: Int) {
  let base = peek(e, 8)
  let pc1 = compile_expr(base, pc)
  return emit_hpoke_after_base_tag(e, pc1, 41)
}

fn emit_hhhpoke(e: Int, pc: Int) {
  let base = peek(e, 8)
  let pc1 = compile_expr(base, pc)
  return emit_hpoke_after_base_tag(e, pc1, 44)
}

fn emit_hpoke_after_base_tag(e: Int, pc1: Int, tag: Int) {
  let _psh0 = push_reg(5)
  return emit_hpoke_val_tag(e, pc1, tag)
}

fn emit_hpoke_val_tag(e: Int, pc1: Int, tag: Int) {
  let val = peek(e, 24)
  let pc2 = compile_expr(val, pc1 + 2)
  return emit_hpoke_pack_tag(e, pc2, tag)
}

fn emit_hpoke_pack_tag(e: Int, pc2: Int, tag: Int) {
  let _psh1 = push_reg(5)
  let _a = print_hf_alloc_body()
  return emit_hpoke_fill_tag(e, pc2, tag)
}

fn print_hf_alloc_body() {
  let _a = print_halloc(32)
  let _b = print_sys_alloc()
  return print_move_r5_from(0)
}

fn emit_hpoke_fill_tag(e: Int, pc2: Int, tag: Int) {
  let _t = print_store_r8_tag_at0(tag)
  let _popv = pop_reg(6)
  return emit_hpoke_ptrs(e, pc2)
}

fn emit_hpoke_ptrs(e: Int, pc2: Int) {
  let _sv = print_store_r6_at24()
  let _popb = pop_reg(6)
  return emit_hpoke_off(e, pc2)
}

fn emit_hpoke_off(e: Int, pc2: Int) {
  let _sb = print_store_r6_at8()
  let off = peek(e, 16)
  return emit_hpoke_off2(off, pc2)
}

fn emit_hpoke_off2(off: Int, pc2: Int) {
  let _i = print_store_r8_field(16, off)
  return pc2 + 15
}

// --- M6g-B-g: HHNumDyn (alloc HNumDyn cell tag 35) ---




// --- M6g-B-d: Poke ---

fn emit_poke(e: Int, pc: Int) {
  let base = peek(e, 8)
  let pc1 = compile_expr(base, pc)
  return emit_poke_after_base(e, pc1)
}

fn emit_poke_after_base(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  return emit_poke_val(e, pc1)
}

fn emit_poke_val(e: Int, pc1: Int) {
  let val = peek(e, 24)
  let pc2 = compile_expr(val, pc1 + 2)
  return emit_poke_store(e, pc2)
}

fn emit_poke_store(e: Int, pc2: Int) {
  let _m = print_move_r6_r5()
  return emit_poke_store2(e, pc2)
}

fn emit_poke_store2(e: Int, pc2: Int) {
  let off = peek(e, 16)
  let _pop = pop_reg(5)
  return emit_poke_store3(off, pc2)
}

fn emit_poke_store3(off: Int, pc2: Int) {
  let w = enc_i(3, 5, 6, off)
  let _p2 = print(w)
  let _z = print_load_imm_r5(0)
  return pc2 + 5
}

// --- M6g-B-c: Assert + HNumDyn ---

fn emit_assert(e: Int, pc: Int) {
  let c = peek(e, 8)
  let pc1 = compile_expr(c, pc)
  return emit_assert_tail(e, pc1)
}

fn emit_assert_tail(e: Int, pc1: Int) {
  let code = peek(e, 16)
  let _ps = push_reg(1)
  return emit_assert_sys(code, pc1)
}

fn emit_assert_sys(code: Int, pc1: Int) {
  let _m = print_move_arg_r1()
  return emit_assert_sys2(code, pc1)
}

fn emit_assert_sys2(code: Int, pc1: Int) {
  let w2 = enc_i(2, 2, 0, code)
  let _p2 = print(w2)
  return emit_assert_sys3(pc1)
}

fn emit_assert_sys3(pc1: Int) {
  let s = enc_i(127, 0, 0, 3)
  let _p3 = print(s)
  return emit_assert_done(pc1)
}

fn emit_assert_done(pc1: Int) {
  let _pr = pop_reg(1)
  let _z = print_load_imm_r5(0)
  return pc1 + 8
}

fn emit_hnum_dyn(e: Int, pc: Int) {
  let v = peek(e, 8)
  let pc1 = compile_expr(v, pc)
  return emit_hnum_dyn_tail(pc1)
}

fn emit_hnum_dyn_tail(pc1: Int) {
  let _psh = push_reg(5)
  return emit_hnum_dyn_alloc(pc1)
}

fn emit_hnum_dyn_alloc(pc1: Int) {
  let _a = print_halloc(16)
  let _b = print_sys_alloc()
  return emit_hnum_dyn_ptr(pc1)
}

fn emit_hnum_dyn_ptr(pc1: Int) {
  let _c = print_move_r5_from(0)
  let _d = print_loadi_r0_zero()
  return emit_hnum_dyn_tag(pc1)
}

fn emit_hnum_dyn_tag(pc1: Int) {
  let _t = print_store_tag0()
  return emit_hnum_dyn_val(pc1)
}

fn emit_hnum_dyn_val(pc1: Int) {
  let _pop = pop_reg(6)
  let _s = print_store_r6_at8()
  return pc1 + 11
}

// --- H* IR emitters (allocate subject Num/Add/Sub cells) ---




fn print_halloc(sz: Int) {
  let w1 = enc_i(2, 1, 0, sz)
  let _p1 = print(w1)
  return 0
}

fn print_sys_alloc() {
  let w2 = enc_i(127, 0, 0, 4)
  let _p2 = print(w2)
  return 0
}

fn print_loadi_r0_zero() {
  let w4 = enc_i(2, 0, 0, 0)
  let _p4 = print(w4)
  return 0
}

fn print_loadi_r6_zero() {
  let w5 = enc_i(2, 6, 0, 0)
  let _p5 = print(w5)
  return 0
}

fn print_store_r6_at0() {
  let w6 = enc_i(3, 5, 6, 0)
  let _p6 = print(w6)
  return 0
}

fn print_store_tag0() {
  let _a = print_loadi_r6_zero()
  let _b = print_store_r6_at0()
  return 0
}

fn print_loadi_r6_v(v: Int) {
  let w7 = enc_i(2, 6, 0, v)
  let _p7 = print(w7)
  return 0
}

fn print_store_r6_at8() {
  let w8 = enc_i(3, 5, 6, 8)
  let _p8 = print(w8)
  return 0
}

fn print_store_v8(v: Int) {
  let _a = print_loadi_r6_v(v)
  let _b = print_store_r6_at8()
  return 0
}

fn emit_hnum(v: Int, pc: Int) {
  let _a = print_halloc(16)
  let _b = print_sys_alloc()
  return emit_hnum_ptr(v, pc)
}

fn emit_hnum_ptr(v: Int, pc: Int) {
  let _c = print_move_r5_from(0)
  let _d = print_loadi_r0_zero()
  return emit_hnum_tag(v, pc)
}

fn emit_hnum_tag(v: Int, pc: Int) {
  let _e = print_store_tag0()
  let _f = print_store_v8(v)
  return pc + 8
}

fn print_move_r7() {
  let m = enc_i(17, 7, 5, 0)
  let _p = print(m)
  return 0
}

fn print_store_r8_at0() {
  let w6 = enc_i(3, 5, 8, 0)
  let _p6 = print(w6)
  return 0
}

fn print_store_r6_at8_child() {
  let w7 = enc_i(3, 5, 6, 8)
  let _p7 = print(w7)
  return 0
}

fn print_store_r7_at16() {
  let w8 = enc_i(3, 5, 7, 16)
  let _p8 = print(w8)
  return 0
}

fn print_store_l_r() {
  let _a = print_store_r6_at8_child()
  let _b = print_store_r7_at16()
  return 0
}

// HAdd/HSub: same packing as HEq/HLt via emit_hbin2 (subject tags 1 / 2).


// HVar / leaf H*: alloc 16 B, subject tag @0, payload @8 (same shape as HNum).
fn emit_htag1(v: Int, tag: Int, pc: Int) {
  let _a = print_halloc(16)
  let _b = print_sys_alloc()
  return emit_htag1_ptr(v, tag, pc)
}

fn emit_htag1_ptr(v: Int, tag: Int, pc: Int) {
  let _c = print_move_r5_from(0)
  let _d = print_loadi_r0_zero()
  return emit_htag1_stores(v, tag, pc)
}

fn emit_htag1_stores(v: Int, tag: Int, pc: Int) {
  let _e = print_store_htag(tag)
  let _f = print_store_v8(v)
  return pc + 8
}

fn print_loadi_r6_tag(tag: Int) {
  let w = enc_i(2, 6, 0, tag)
  let _p = print(w)
  return 0
}

fn print_store_htag(tag: Int) {
  let _a = print_loadi_r6_tag(tag)
  let _b = print_store_r6_at0()
  return 0
}




// HCall1: alloc 24 B, subject Call1=10 @0, fid @8, a0 @16. No r0 clear.
fn emit_hcall1(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 16), pc)
  return emit_hcall1_after(e, pc1)
}

fn emit_hcall1_after(e: Int, pc1: Int) {
  let _m = print_move_r6_r5()
  return emit_hcall1_alloc(e, pc1)
}

fn emit_hcall1_alloc(e: Int, pc1: Int) {
  let _a = print_halloc(24)
  let _b = print_sys_alloc()
  return emit_hcall1_fill(e, pc1)
}

fn emit_hcall1_fill(e: Int, pc1: Int) {
  let _c = print_move_r5_from(0)
  return emit_hcall1_stores(e, pc1)
}

fn emit_hcall1_stores(e: Int, pc1: Int) {
  let _t = print_store_r8_tag_at0(10)
  let _f = print_store_r8_id_at8(peek(e, 8))
  return emit_hcall1_ptr(pc1)
}

fn emit_hcall1_ptr(pc1: Int) {
  let _a = print_store_r6_at16()
  return pc1 + 10
}

// HCall2: alloc 32 B, Call2=11 @0, fid @8, a0 @16, a1 @24.
fn emit_hcall2(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 16), pc)
  return emit_hcall2_push(e, pc1)
}

fn emit_hcall2_push(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  return emit_hcall2_a1(e, pc1)
}

fn emit_hcall2_a1(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 24), pc1 + 2)
  return emit_hcall2_pack(e, pc2)
}

fn emit_hcall2_pack(e: Int, pc2: Int) {
  let _m = print_move_r7()
  let _pop = pop_reg(6)
  return emit_hcall2_alloc(e, pc2)
}

fn emit_hcall2_alloc(e: Int, pc2: Int) {
  let _a = print_halloc(32)
  let _b = print_sys_alloc()
  return emit_hcall2_fill(e, pc2)
}

fn emit_hcall2_fill(e: Int, pc2: Int) {
  let _c = print_move_r5_from(0)
  return emit_hcall2_stores(e, pc2)
}

fn emit_hcall2_stores(e: Int, pc2: Int) {
  let _t = print_store_r8_tag_at0(11)
  let _f = print_store_r8_id_at8(peek(e, 8))
  return emit_hcall2_ptrs(pc2)
}

fn emit_hcall2_ptrs(pc2: Int) {
  let _a = print_store_r6_at16()
  let _b = print_store_r7_at24()
  return pc2 + 12
}

// HCall3: alloc 40 B, Call3=12 @0 (via r9), fid @8, a0 @16, a1 @24, a2 @32.
fn emit_hcall3(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 16), pc)
  return emit_hcall3_push0(e, pc1)
}

fn emit_hcall3_push0(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  return emit_hcall3_a1(e, pc1)
}

fn emit_hcall3_a1(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 24), pc1 + 2)
  return emit_hcall3_push1(e, pc2)
}

fn emit_hcall3_push1(e: Int, pc2: Int) {
  let _psh = push_reg(5)
  return emit_hcall3_a2(e, pc2)
}

fn emit_hcall3_a2(e: Int, pc2: Int) {
  let pc3 = compile_expr(peek(e, 32), pc2 + 2)
  return emit_hcall3_pack(e, pc3)
}

fn emit_hcall3_pack(e: Int, pc3: Int) {
  let _m = print_move_r7()
  let _p1 = pop_reg(6)
  let _p2 = pop_reg(8)
  return emit_hcall3_alloc(e, pc3)
}


fn emit_hcall3_alloc(e: Int, pc3: Int) {
  let _a = print_halloc(40)
  let _b = print_sys_alloc()
  return emit_hcall3_fill(e, pc3)
}

fn emit_hcall3_fill(e: Int, pc3: Int) {
  let _c = print_move_r5_from(0)
  return emit_hcall3_stores(e, pc3)
}

fn print_loadi_r9(v: Int) {
  let w = enc_i(2, 9, 0, v)
  let _p = print(w)
  return 0
}

fn print_store_r9_at0() {
  let w = enc_i(3, 5, 9, 0)
  let _p = print(w)
  return 0
}

fn print_store_r9_tag_at0(tag: Int) {
  let _a = print_loadi_r9(tag)
  let _b = print_store_r9_at0()
  return 0
}

fn print_store_r9_id_at8(id: Int) {
  let _a = print_loadi_r9(id)
  let w = enc_i(3, 5, 9, 8)
  let _p = print(w)
  return 0
}

fn print_store_r8_at16() {
  let w = enc_i(3, 5, 8, 16)
  let _p = print(w)
  return 0
}

fn print_store_r6_at24() {
  let w = enc_i(3, 5, 6, 24)
  let _p = print(w)
  return 0
}

fn print_store_r7_at32() {
  let w = enc_i(3, 5, 7, 32)
  let _p = print(w)
  return 0
}

fn emit_hcall3_stores(e: Int, pc3: Int) {
  let _t = print_store_r9_tag_at0(12)
  let _f = print_store_r9_id_at8(peek(e, 8))
  return emit_hcall3_ptrs(pc3)
}

fn emit_hcall3_ptrs(pc3: Int) {
  let _a = print_store_r8_at16()
  let _b = print_store_r6_at24()
  return emit_hcall3_ptr2(pc3)
}

fn emit_hcall3_ptr2(pc3: Int) {
  let _c = print_store_r7_at32()
  return pc3 + 14
}

// HPeek: alloc 24 B, Peek=13 @0, base @8, off @16. Push base across alloc.
fn emit_hpeek(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 8), pc)
  return emit_hpeek_push(e, pc1)
}

fn emit_hpeek_push(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  return emit_hpeek_alloc(e, pc1)
}

fn emit_hpeek_alloc(e: Int, pc1: Int) {
  let _a = print_halloc(24)
  let _b = print_sys_alloc()
  return emit_hpeek_fill(e, pc1)
}

fn emit_hpeek_fill(e: Int, pc1: Int) {
  let _c = print_move_r5_from(0)
  return emit_hpeek_tag(e, pc1)
}

fn emit_hpeek_tag(e: Int, pc1: Int) {
  let _t = print_store_r8_tag_at0(13)
  let _pop = pop_reg(6)
  return emit_hpeek_stores(e, pc1)
}

fn emit_hpeek_stores(e: Int, pc1: Int) {
  let _b = print_store_r6_at8_ptr()
  return emit_hpeek_off(e, pc1)
}

fn print_store_off_at16(off: Int) {
  let _a = print_loadi_r8_tag(off)
  let w = enc_i(3, 5, 8, 16)
  let _p = print(w)
  return 0
}

fn emit_hpeek_off(e: Int, pc1: Int) {
  let _o = print_store_off_at16(peek(e, 16))
  return pc1 + 10
}

// HPrint / HHNumDyn: alloc 16 B, tag @0, child ptr @8.

fn emit_hchild16(e: Int, pc: Int, tag: Int) {
  let pc1 = compile_expr(peek(e, 8), pc)
  return emit_hchild16_after(pc1, tag)
}

fn emit_hchild16_after(pc1: Int, tag: Int) {
  let _m = print_move_r6_r5()
  return emit_hchild16_alloc(pc1, tag)
}

fn emit_hchild16_alloc(pc1: Int, tag: Int) {
  let _a = print_halloc(16)
  let _b = print_sys_alloc()
  return emit_hchild16_fill(pc1, tag)
}

fn emit_hchild16_fill(pc1: Int, tag: Int) {
  let _c = print_move_r5_from(0)
  let _t = print_store_r8_tag_at0(tag)
  return emit_hchild16_ptr(pc1)
}

fn emit_hchild16_ptr(pc1: Int) {
  let _v = print_store_r6_at8_ptr()
  return pc1 + 7
}

fn print_store_r8_field(off: Int, v: Int) {
  let _a = print_loadi_r8_tag(v)
  let w = enc_i(3, 5, 8, off)
  let _p = print(w)
  return 0
}

fn print_store_r6_at32() {
  let w = enc_i(3, 5, 6, 32)
  let _p = print(w)
  return 0
}

// HEncI: alloc 40 B, EncI=15 @0, op/rd/rs @8/16/24, imm @32.
fn emit_henci(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 32), pc)
  return emit_henci_push(e, pc1)
}

fn emit_henci_push(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  return emit_henci_alloc(e, pc1)
}

fn emit_henci_alloc(e: Int, pc1: Int) {
  let _a = print_halloc(40)
  let _b = print_sys_alloc()
  return emit_henci_fill(e, pc1)
}

fn emit_henci_fill(e: Int, pc1: Int) {
  let _c = print_move_r5_from(0)
  return emit_henci_tag(e, pc1)
}

fn emit_henci_tag(e: Int, pc1: Int) {
  let _t = print_store_r8_tag_at0(15)
  return emit_henci_op(e, pc1)
}

fn emit_henci_op(e: Int, pc1: Int) {
  let _o = print_store_r8_field(8, peek(e, 8))
  return emit_henci_rd(e, pc1)
}

fn emit_henci_rd(e: Int, pc1: Int) {
  let _r = print_store_r8_field(16, peek(e, 16))
  return emit_henci_rs(e, pc1)
}

fn emit_henci_rs(e: Int, pc1: Int) {
  let _s = print_store_r8_field(24, peek(e, 24))
  return emit_henci_imm(pc1)
}

fn emit_henci_imm(pc1: Int) {
  let _pop = pop_reg(6)
  let _i = print_store_r6_at32()
  return pc1 + 14
}

// HEncR: alloc 40 B, EncR=16 @0, op/rd/rs/rt @8/16/24/32.
fn emit_hencr(e: Int, pc: Int) {
  let _a = print_halloc(40)
  let _b = print_sys_alloc()
  return emit_hencr_fill(e, pc)
}

fn emit_hencr_fill(e: Int, pc: Int) {
  let _c = print_move_r5_from(0)
  return emit_hencr_tag(e, pc)
}

fn emit_hencr_tag(e: Int, pc: Int) {
  let _t = print_store_r8_tag_at0(16)
  return emit_hencr_op(e, pc)
}

fn emit_hencr_op(e: Int, pc: Int) {
  let _o = print_store_r8_field(8, peek(e, 8))
  return emit_hencr_rd(e, pc)
}

fn emit_hencr_rd(e: Int, pc: Int) {
  let _r = print_store_r8_field(16, peek(e, 16))
  return emit_hencr_rs(e, pc)
}

fn emit_hencr_rs(e: Int, pc: Int) {
  let _s = print_store_r8_field(24, peek(e, 24))
  return emit_hencr_rt(e, pc)
}

fn emit_hencr_rt(e: Int, pc: Int) {
  let _t = print_store_r8_field(32, peek(e, 32))
  return pc + 13
}


fn print_loadi_r8_tag(tag: Int) {
  let w = enc_i(2, 8, 0, tag)
  let _p = print(w)
  return 0
}

fn print_store_r8_tag_at0(tag: Int) {
  let _a = print_loadi_r8_tag(tag)
  let _b = print_store_r8_at0()
  return 0
}

fn print_store_r8_id_at8(id: Int) {
  let _a = print_loadi_r8_tag(id)
  let w = enc_i(3, 5, 8, 8)
  let _p = print(w)
  return 0
}

fn print_store_r6_at16() {
  let w = enc_i(3, 5, 6, 16)
  let _p = print(w)
  return 0
}

fn print_store_r7_at24() {
  let w = enc_i(3, 5, 7, 24)
  let _p = print(w)
  return 0
}

fn print_store_r6_at8_ptr() {
  let w = enc_i(3, 5, 6, 8)
  let _p = print(w)
  return 0
}

fn print_store_r7_at16_ptr() {
  let w = enc_i(3, 5, 7, 16)
  let _p = print(w)
  return 0
}

fn print_store_r9_at24() {
  let w = enc_i(3, 5, 9, 24)
  let _p = print(w)
  return 0
}

// HEq / HLt: same packing as HAdd/HSub with subject tags 5 / 6.


fn emit_hbin2(e: Int, pc: Int, tag: Int) {
  let pc1 = compile_expr(peek(e, 8), pc)
  return emit_hbin2_push(e, pc1, tag)
}

fn emit_hbin2_push(e: Int, pc1: Int, tag: Int) {
  let _psh = push_reg(5)
  return emit_hbin2_right(e, pc1, tag)
}

fn emit_hbin2_right(e: Int, pc1: Int, tag: Int) {
  let pc2 = compile_expr(peek(e, 16), pc1 + 2)
  return emit_hbin2_pack(pc2, tag)
}

fn emit_hbin2_pack(pc2: Int, tag: Int) {
  let _m = print_move_r7()
  let _pop = pop_reg(6)
  return emit_hbin2_alloc(pc2, tag)
}

fn emit_hbin2_alloc(pc2: Int, tag: Int) {
  let _a = print_halloc(24)
  let _b = print_sys_alloc()
  return emit_hbin2_fill(pc2, tag)
}

fn emit_hbin2_fill(pc2: Int, tag: Int) {
  let _c = print_move_r5_from(0)
  let _d = print_loadi_r0_zero()
  return emit_hbin2_stores(pc2, tag)
}

fn emit_hbin2_stores(pc2: Int, tag: Int) {
  let _t = print_store_r8_tag_at0(tag)
  let _s = print_store_l_r()
  return pc2 + 11
}

// HLet: alloc 32 B, tag 4 @0, id @8, val @16, body @24.
fn emit_hlet(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 16), pc)
  return emit_hlet_push(e, pc1)
}

fn emit_hlet_push(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  return emit_hlet_body(e, pc1)
}

fn emit_hlet_body(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 24), pc1 + 2)
  return emit_hlet_pack(e, pc2)
}

fn emit_hlet_pack(e: Int, pc2: Int) {
  let _m = print_move_r7()
  let _pop = pop_reg(6)
  return emit_hlet_alloc(e, pc2)
}

fn emit_hlet_alloc(e: Int, pc2: Int) {
  let _a = print_halloc(32)
  let _b = print_sys_alloc()
  return emit_hlet_fill(e, pc2)
}

fn emit_hlet_fill(e: Int, pc2: Int) {
  // SYS_ALLOC → r0; move into r5. No r0 clear (matches y0_codegen emit_hlet).
  let _c = print_move_r5_from(0)
  return emit_hlet_stores(e, pc2)
}

fn emit_hlet_stores(e: Int, pc2: Int) {
  let _t = print_store_r8_tag_at0(4)
  let _i = print_store_r8_id_at8(peek(e, 8))
  return emit_hlet_ptrs(pc2)
}

fn emit_hlet_ptrs(pc2: Int) {
  let _v = print_store_r6_at16()
  let _b = print_store_r7_at24()
  return pc2 + 12
}

// HIf: alloc 32 B, tag 7 @0, c @8, t @16, f @24.
fn emit_hif(e: Int, pc: Int) {
  let pc1 = compile_expr(peek(e, 8), pc)
  return emit_hif_push_c(e, pc1)
}

fn emit_hif_push_c(e: Int, pc1: Int) {
  let _psh = push_reg(5)
  return emit_hif_then(e, pc1)
}

fn emit_hif_then(e: Int, pc1: Int) {
  let pc2 = compile_expr(peek(e, 16), pc1 + 2)
  return emit_hif_push_t(e, pc2)
}

fn emit_hif_push_t(e: Int, pc2: Int) {
  let _psh = push_reg(5)
  return emit_hif_else(e, pc2)
}

fn emit_hif_else(e: Int, pc2: Int) {
  let pc3 = compile_expr(peek(e, 24), pc2 + 2)
  return emit_hif_pack(pc3)
}

fn print_move_r9_from_r5() {
  // r9 := r5 (codegen emit_hif pack)
  let m = enc_i(17, 9, 5, 0)
  let _p = print(m)
  return 0
}

fn emit_hif_pack(pc3: Int) {
  let _m = print_move_r9_from_r5()
  let _p1 = pop_reg(7)
  let _p2 = pop_reg(6)
  return emit_hif_alloc(pc3)
}

fn emit_hif_alloc(pc3: Int) {
  let _a = print_halloc(32)
  let _b = print_sys_alloc()
  return emit_hif_fill(pc3)
}

fn emit_hif_fill(pc3: Int) {
  let _c = print_move_r5_from(0)
  return emit_hif_stores(pc3)
}

fn emit_hif_stores(pc3: Int) {
  let _t = print_store_r8_tag_at0(7)
  let _c = print_store_r6_at8_ptr()
  return emit_hif_ptrs(pc3)
}

fn emit_hif_ptrs(pc3: Int) {
  let _t = print_store_r7_at16_ptr()
  let _f = print_store_r9_at24()
  return pc3 + 12
}

fn print_move_r1() {
  let m = enc_i(17, 1, 5, 0)
  let _p = print(m)
  return 0
}

fn print_syscall1() {
  let s1 = enc_i(127, 0, 0, 1)
  let _p = print(s1)
  return 0
}

fn print_zero_r1() {
  let z = enc_i(2, 1, 0, 0)
  let _p = print(z)
  return 0
}

fn print_syscall5() {
  let s2 = enc_i(127, 0, 0, 5)
  let _p = print(s2)
  return 0
}

fn finish_tail() {
  let _c = print_zero_r1()
  let _d = print_syscall5()
  return 0
}

fn finish(pc: Int) {
  let _a = print_move_r1()
  let _b = print_syscall1()
  let _t = finish_tail()
  return pc + 4
}

fn compile_prog(e: Int) {
  let _c = clear_mod_fns()
  return finish(compile_expr(e, 0))
}

// --- Module path (no Ctx): size / lookup / compile_module ---

fn size_expr(e: Int) {
  let tag = peek(e, 0)
  return size_dispatch(tag, e)
}

fn size_bin(e: Int) {
  let l = size_expr(peek(e, 8))
  let r = size_expr(peek(e, 16))
  return l + 1 + r + 1
}

fn size_let(e: Int) {
  let v = size_expr(peek(e, 16))
  let b = size_expr(peek(e, 24))
  return v + 1 + b
}

fn size_cmp(e: Int) {
  let l = size_expr(peek(e, 8))
  let r = size_expr(peek(e, 16))
  return l + 1 + r + 4
}

fn size_if(e: Int) {
  let c = size_expr(peek(e, 8))
  let t = size_expr(peek(e, 16))
  return size_if_f(c, t, peek(e, 24))
}

fn size_if_f(c: Int, t: Int, f: Int) {
  let fs = size_expr(f)
  return c + 2 + t + 1 + fs
}

fn size_call1(e: Int) {
  let a0 = size_expr(peek(e, 16))
  return a0 + 35
}

fn size_call2(e: Int) {
  let a0 = size_expr(peek(e, 16))
  let a1 = size_expr(peek(e, 24))
  return a0 + 2 + a1 + 39
}

fn size_call3(e: Int) {
  let a0 = size_expr(peek(e, 16))
  let a1 = size_expr(peek(e, 24))
  return size_call3_a2(a0, a1, peek(e, 32))
}

fn size_call3_a2(a0: Int, a1: Int, a2: Int) {
  let s2 = size_expr(a2)
  return a0 + 2 + a1 + 2 + s2 + 42
}

fn size_peek(e: Int) {
  let b = size_expr(peek(e, 8))
  return b + 1
}

fn size_print(e: Int) {
  let v = size_expr(peek(e, 8))
  return v + 7
}

fn size_enci(e: Int) {
  let imm = size_expr(peek(e, 32))
  return imm + 7
}

fn size_hbin(e: Int) {
  let l = size_expr(peek(e, 8))
  let r = size_expr(peek(e, 16))
  return l + 2 + r + 11
}

fn size_assert(e: Int) {
  let c = size_expr(peek(e, 8))
  return c + 8
}

fn size_hnum_dyn(e: Int) {
  let v = size_expr(peek(e, 8))
  return v + 11
}

fn size_dispatch(tag: Int, e: Int) {
  return match tag == 0 {
    1 => 1,
    0 => match tag == 1 {
      1 => size_bin(e),
      0 => match tag == 2 {
        1 => size_bin(e),
        0 => match tag == 3 {
          1 => 1,
          0 => match tag == 4 {
            1 => size_let(e),
            0 => match tag == 5 {
              1 => size_cmp(e),
              0 => match tag == 6 {
                1 => size_cmp(e),
                0 => match tag == 7 {
                  1 => size_if(e),
                  0 => match tag == 8 {
                    1 => 1,
                    0 => match tag == 9 {
                      1 => 34,
                      0 => match tag == 10 {
                        1 => size_call1(e),
                        0 => match tag == 11 {
                          1 => size_call2(e),
                          0 => match tag == 12 {
                            1 => size_call3(e),
                            0 => match tag == 13 {
                              1 => size_peek(e),
                              0 => match tag == 14 {
                                1 => size_print(e),
                                0 => match tag == 15 {
                                  1 => size_enci(e),
                                  0 => match tag == 16 {
                                    1 => 8,
                                    0 => match tag == 17 {
                                      1 => 8,
                                      0 => match tag == 18 {
                                        1 => size_hbin(e),
                                        0 => size_dispatch_ge34(tag, e)
                                      }
                                    }
                                  }
                                }
                              }
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}

fn size_poke(e: Int) {
  let b = size_expr(peek(e, 8))
  return size_poke_val(b, e)
}

fn size_poke_val(b: Int, e: Int) {
  let v = size_expr(peek(e, 24))
  return b + 2 + v + 5
}

fn size_hf(e: Int) {
  let body = size_expr(peek(e, 24))
  return body + 11
}

fn size_hassert_meta(e: Int) {
  let c = size_expr(peek(e, 8))
  return c + 12
}

fn size_hpoke_meta(e: Int) {
  let b = size_expr(peek(e, 8))
  return size_hpoke_meta_val(b, e)
}

fn size_hpoke_meta_val(b: Int, e: Int) {
  let v = size_expr(peek(e, 24))
  return b + 2 + v + 15
}


fn size_dispatch_ge34(tag: Int, e: Int) {
  return match tag == 34 {
    1 => size_assert(e),
    0 => match tag == 35 {
      1 => size_hnum_dyn(e),
      0 => match tag == 36 {
        1 => size_poke(e),
        0 => match tag == 37 {
          1 => size_hf(e),
          0 => match tag == 38 {
            1 => 5,
            0 => match tag == 39 {
              1 => size_hbin(e),
              0 => match tag == 40 {
                1 => size_hassert_meta(e),
                0 => match tag == 41 {
                  1 => size_hpoke_meta(e),
                  0 => match tag == 42 {
                    1 => size_print(e),
                    0 => match tag == 43 {
                      1 => size_hassert_meta(e),
                      0 => match tag == 44 {
                        1 => size_hpoke_meta(e),
                        0 => match tag == 45 {
                          1 => size_print(e),
                          0 => match tag == 46 {
                            1 => size_hf(e),
                            0 => match tag == 47 {
                              1 => 5,
                              0 => match tag == 48 {
                                1 => size_hbin(e),
                                0 => match tag == 49 {
                                  1 => size_hassert_meta(e),
                                  0 => match tag == 50 {
                                    1 => size_hpoke_meta(e),
                                    0 => match tag == 51 {
                                      1 => size_print(e),
                                      0 => size_hbin(e)
                                    }
                                  }
                                }
                              }
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}

fn size_fn(f: Int) {
  let body = peek(f, 24)
  let sz = size_expr(body)
  return sz + 2
}

fn lookup_pc(fns: Int, fid: Int, pc: Int) {
  return match fns == 0 {
    1 => pc,
    0 => lookup_pc_check(fns, fid, pc)
  }
}

fn lookup_pc_check(fns: Int, fid: Int, pc: Int) {
  let tag = peek(fns, 0)
  return match tag == 0 {
    1 => pc,
    0 => lookup_pc_cons(fns, fid, pc)
  }
}

fn lookup_pc_cons(fns: Int, fid: Int, pc: Int) {
  let hd = peek(fns, 8)
  let id = peek(hd, 8)
  return match id == fid {
    1 => pc,
    0 => lookup_pc_miss(fns, fid, pc)
  }
}

fn lookup_pc_miss(fns: Int, fid: Int, pc: Int) {
  let hd = peek(fns, 8)
  let sz = size_fn(hd)
  return lookup_pc_miss2(fns, fid, pc + sz)
}

fn lookup_pc_miss2(fns: Int, fid: Int, next_pc: Int) {
  let tl = peek(fns, 16)
  return lookup_pc(tl, fid, next_pc)
}

fn print_ret_move() {
  let mv = enc_i(17, 0, 5, 0)
  let _p1 = print(mv)
  return 0
}

fn print_ret_insn() {
  let rt = enc_r(49, 0, 0, 0)
  let _p2 = print(rt)
  return 0
}

fn emit_ret(pc: Int) {
  let _a = print_ret_move()
  let _b = print_ret_insn()
  return pc + 2
}

fn emit_fn_body(f: Int, pc: Int) {
  let body = peek(f, 24)
  let pc1 = compile_expr(body, pc)
  return emit_ret(pc1)
}

fn emit_fns(fns: Int, pc: Int) {
  let tag = peek(fns, 0)
  return match tag == 0 {
    1 => pc,
    0 => emit_fns_cons(fns, pc)
  }
}

fn emit_fns_cons(fns: Int, pc: Int) {
  let hd = peek(fns, 8)
  let pc1 = emit_fn_body(hd, pc)
  return emit_fns_cons_tl(fns, pc1)
}

fn emit_fns_cons_tl(fns: Int, pc1: Int) {
  let tl = peek(fns, 16)
  return emit_fns(tl, pc1)
}

fn print_prelude_call(entry_pc: Int) {
  let c = enc_i(48, 0, 0, entry_pc)
  let _p0 = print(c)
  return 0
}

fn print_prelude_save() {
  let save = enc_i(17, 6, 0, 0)
  let _p1 = print(save)
  return 0
}

fn print_prelude_z5() {
  let z = enc_i(2, 5, 0, 0)
  let _p2 = print(z)
  return 0
}

fn print_prelude_jskip() {
  let jskip = enc_i(33, 6, 5, 6)
  let _p3 = print(jskip)
  return 0
}

fn print_prelude_m1() {
  let m1 = enc_i(17, 1, 6, 0)
  let _p4 = print(m1)
  return 0
}

fn print_prelude_s1() {
  let s1 = enc_i(127, 0, 0, 1)
  let _p5 = print(s1)
  return 0
}

fn print_prelude_m2() {
  let m2 = enc_i(17, 1, 6, 0)
  let _p6 = print(m2)
  return 0
}

fn print_prelude_s2() {
  let s2 = enc_i(127, 0, 0, 5)
  let _p7 = print(s2)
  return 0
}

fn emit_prelude(entry_pc: Int) {
  let _a = print_prelude_call(entry_pc)
  let _b = print_prelude_save()
  return emit_prelude2()
}

fn emit_prelude2() {
  let _c = print_prelude_z5()
  let _d = print_prelude_jskip()
  return emit_prelude3()
}

fn emit_prelude3() {
  let _e = print_prelude_m1()
  let _f = print_prelude_s1()
  return emit_prelude4()
}

fn emit_prelude4() {
  let _g = print_prelude_m2()
  let _h = print_prelude_s2()
  return 8
}

fn compile_module(entry: Int, fns: Int) {
  let entry_pc = lookup_pc(fns, entry, 8)
  let _pre = emit_prelude(entry_pc)
  return compile_module_bodies(fns)
}

fn compile_module_bodies(fns: Int) {
  let _set = set_mod_fns(fns)
  let _b = emit_fns(fns, 8)
  return compile_module_done()
}

fn compile_module_done() {
  let _clr = clear_mod_fns()
  return 0
}
