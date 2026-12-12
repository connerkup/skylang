// M7d — widened Y0 parser in Y (expressions, args, calls, functions, modules).
// Source bytes planted by host as i64 char codes at src_region() (stride 8).
// Parses Num, Add, Sub, Var(v0..v9), Let, Eq(==), Lt(<), If(if..then..else),
// match 0/1 → If (C1b), peek/poke (C1c/C1d), Num/Add match + type-skip (C1e),
// named binders pc/e/_p → Arg/Var/Let slots (C1f), print/enc_i/enc_r literals (C1g),
// dynamic enc_i rd or rs → Eq/If ladder (C1h),
// param annots :Expr/:Ctx/:Prog/:Fns (C1i), explicit Num/Add ctors (C1j),
// type decl → skip (C1e); hardwired Fns Fnil/Fcons match → Peek/tag If (C1k),
// dual Expr match subset Num…Call3/Peek/Poke/Print/EncI/EncR (C1l),
// H* match subset HNum…HCall3/HPeek/HPoke/HPrint/HEncI/HEncR (C1m1),
// HH* match subset HHNum…HHCall3/HHPeek/HHPoke/HHPrint/HHEncI/HHEncR (C1m2),
// C1n named fn decl + z-zero call; C1o print_move_* via fn registry (not hardcoded fid);
// Arg(a0..a2), Call0..3(f0..f9),
// Fn declarations, and M(entry, fns) modules.
// Host-staged parse+codegen: constructor *names* resolve to codegen dual tags
// (bytecode ADT registry last-wins) — do not pad parse tags to HPeek.
// clay_to_ir-clean: recursion (no while), add-chain mul10 (no *), assert(cond, code),
// ≤3 locals / ≤3 params per fn. Fail-closed via Assert IR / host assert builtin.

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
  | Poke(base: Expr, off: Int, val: Expr)
  | Print(v: Expr)
  | EncI(op: Int, rd: Int, rs: Int, imm: Expr)
  | EncR(op: Int, rd: Int, rs: Int, rt: Int)

type Fn = F(id: Int, arity: Int, body: Expr)
type Fns = Fnil | Fcons(hd: Fn, tl: Fns)
type Prog = P(body: Expr) | M(entry: Int, fns: Fns)

fn k25000() {
  return 25000
}

fn k100000() {
  let a = k25000()
  return a + a + a + a
}

fn k300000() {
  let b = k100000()
  return b + b + b
}

fn scratch() {
  // 1500000 = 60 * 25000 — above src plant and host SYS_ALLOC heap growth.
  let c = k300000()
  let d = c + c // 600000
  return d + d + c // 1500000
}

fn src_region() {
  // 1000000 = 40 * 25000 — above typical parse heap; below scratch.
  let b = k100000()
  let c = b + b // 200000
  return c + c + c + c + c // 1000000
}

fn src_base() {
  return peek(scratch(), 0)
}

fn src_end() {
  return peek(scratch(), 8)
}

fn cur() {
  return peek(scratch(), 16)
}

fn set_cur(off: Int) {
  let s = scratch()
  let _p = poke(s, 16, off)
  return 0
}

fn init_parse_poke(s: Int, base: Int, end_off: Int) {
  let _a = poke(s, 0, base)
  let _b = poke(s, 8, end_off)
  let _c = poke(s, 16, 0)
  return 0
}

fn init_parse(end_off: Int) {
  let s = scratch()
  let base = src_region()
  return init_parse_poke(s, base, end_off)
}

// C1u: discover src_end by scanning subject ASCII until trailing NUL word
// (avoids 16-bit LOAD_IMM for full y0_codegen end_off; no host plant_parse_src_end).
// Chunked scan: coarse stride 4096 bytes (~512 chars) then fine step 8 — deep
// char-by-char recursion corrupts low memory via the downward call stack.
// C1v: subject base is LXB static_data (host plants address at scratch+24), not
// a post-load plant_ascii_char_words loop at src_region().
fn k512() {
  let a = k64()
  return a + a + a + a + a + a + a + a
}

fn k64() {
  return 64
}

fn k4096() {
  let a = k512()
  return a + a + a + a + a + a + a + a
}

fn scan_src_end_fine(base: Int, off: Int) {
  return match peek(base + off, 0) == 0 {
    1 => off,
    0 => scan_src_end_fine(base, off + 8)
  }
}

fn scan_src_end_coarse_step(base: Int, off: Int, step: Int) {
  return match peek(base + off + step, 0) == 0 {
    1 => scan_src_end_fine(base, off),
    0 => scan_src_end_coarse(base, off + step)
  }
}

fn scan_src_end_coarse(base: Int, off: Int) {
  return match peek(base + off, 0) == 0 {
    1 => off,
    0 => scan_src_end_coarse_step(base, off, k4096())
  }
}

fn init_parse_planted() {
  let s = scratch()
  let base = peek(s, 24)
  let _a = assert(base != 0, 22)
  return init_parse_planted2(s, base)
}

fn init_parse_planted2(s: Int, base: Int) {
  let end_off = scan_src_end_coarse(base, 0)
  return init_parse_poke(s, base, end_off)
}

fn bump() {
  let i = cur()
  let _p = set_cur(i + 8)
  return 0
}

fn at_end() {
  return match cur() < src_end() {
    1 => 0,
    0 => 1
  }
}

fn peek_ch() {
  // Peek IR requires literal byte offset; fold cursor into base.
  return peek(src_base() + cur(), 0)
}

fn is_digit(c: Int) {
  return match c < 48 {
    1 => 0,
    0 => match c < 58 {
      1 => 1,
      0 => 0
    }
  }
}

fn is_ws(c: Int) {
  return match c == 32 {
    1 => 1,
    0 => match c == 9 {
      1 => 1,
      0 => match c == 10 {
        1 => 1,
        0 => match c == 13 {
          1 => 1,
          0 => 0
        }
      }
    }
  }
}

fn digit_ready() {
  return match at_end() {
    1 => 0,
    0 => is_digit(peek_ch())
  }
}

fn ws_ready() {
  return match at_end() {
    1 => 0,
    0 => is_ws(peek_ch())
  }
}

fn skip_ws_bump() {
  let _b = bump()
  return skip_ws()
}

fn slash_ready() {
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 47 { // '/'
      1 => 1,
      0 => 0
    }
  }
}

fn comment_ready() {
  // '//' — second slash at cur+8 (char cells are 8-byte words).
  return match slash_ready() {
    1 => match peek(src_base() + cur(), 8) == 47 {
      1 => 1,
      0 => 0
    },
    0 => 0
  }
}

fn skip_comment_char() {
  let _b = bump()
  return skip_comment_line()
}

fn skip_comment_line() {
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 10 { // '\n'
      1 => bump(),
      0 => match peek_ch() == 13 { // '\r'
        1 => bump(),
        0 => skip_comment_char()
      }
    }
  }
}

fn skip_comment_then_ws() {
  let _c = skip_comment_line()
  return skip_ws()
}

fn skip_ws() {
  return match ws_ready() {
    1 => skip_ws_bump(),
    0 => match comment_ready() {
      1 => skip_comment_then_ws(),
      0 => 0
    }
  }
}

fn skip_type_annot_int2() {
  let _n = assert_ch6(110) // 'n'
  let _t = assert_ch6(116) // 't'
  return 0
}

fn skip_type_annot_int() {
  let _I = assert_ch6(73) // 'I'
  return skip_type_annot_int2()
}

fn skip_type_annot_expr3() {
  let _r = assert_ch6(114) // 'r'
  return 0
}

fn skip_type_annot_expr2() {
  let _p = assert_ch6(112) // 'p'
  return skip_type_annot_expr3()
}

fn skip_type_annot_expr() {
  let _E = assert_ch6(69) // 'E'
  let _x = assert_ch6(120) // 'x'
  return skip_type_annot_expr2()
}

fn skip_type_annot_ctx2() {
  let _x = assert_ch6(120) // 'x'
  return 0
}

fn skip_type_annot_ctx() {
  let _C = assert_ch6(67) // 'C'
  let _t = assert_ch6(116) // 't'
  return skip_type_annot_ctx2()
}

fn skip_type_annot_prog3() {
  let _g = assert_ch6(103) // 'g'
  return 0
}

fn skip_type_annot_prog2() {
  let _o = assert_ch6(111) // 'o'
  return skip_type_annot_prog3()
}

fn skip_type_annot_prog() {
  let _P = assert_ch6(80) // 'P'
  let _r = assert_ch6(114) // 'r'
  return skip_type_annot_prog2()
}

fn skip_type_annot_fns2() {
  let _s = assert_ch6(115) // 's'
  return 0
}

fn skip_type_annot_f_or_fns() {
  let _F = assert_ch6(70) // 'F'
  let _n = assert_ch6(110) // 'n'
  return match peek_ch() == 115 { // 's' → Fns
    1 => skip_type_annot_fns2(),
    0 => 0
  }
}

fn skip_type_annot_fns() {
  return skip_type_annot_f_or_fns()
}

fn skip_type_annot_name() {
  return match peek_ch() == 73 { // 'I' → Int
    1 => skip_type_annot_int(),
    0 => match peek_ch() == 69 { // 'E' → Expr
      1 => skip_type_annot_expr(),
      0 => match peek_ch() == 67 { // 'C' → Ctx
        1 => skip_type_annot_ctx(),
        0 => match peek_ch() == 80 { // 'P' → Prog
          1 => skip_type_annot_prog(),
          0 => match peek_ch() == 70 { // 'F' → Fns
            1 => skip_type_annot_fns(),
            0 => 0
          }
        }
      }
    }
  }
}

fn skip_type_annot2() {
  let _colon = bump() // ':'
  let _s = skip_ws()
  return skip_type_annot_name()
}

fn skip_type_annot() {
  // Optional ``: Int`` / ``: Expr`` / ``: Ctx`` / ``: Prog`` / ``: Fns`` (C1i).
  let _s = skip_ws()
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 58 { // ':'
      1 => skip_type_annot2(),
      0 => 0
    }
  }
}

fn mul10_from4(t2: Int, t4: Int) {
  let t8 = t4 + t4
  return t8 + t2
}

fn mul10_from2(t2: Int) {
  let t2_2 = t2 + t2
  return mul10_from4(t2, t2_2)
}

fn mul10(v: Int) {
  let t2 = v + v
  return mul10_from2(t2)
}

fn accum_digit(v: Int, d: Int) {
  let t = mul10(v)
  return t + d
}

fn parse_int_step(v: Int) {
  let d = peek_ch() - 48
  let _b = bump()
  return parse_int_go(accum_digit(v, d))
}

fn parse_int_go(v: Int) {
  return match digit_ready() {
    1 => parse_int_step(v),
    0 => v
  }
}

fn parse_int2() {
  let _a = assert(digit_ready() == 1, 1)
  return parse_int_go(0)
}

fn parse_int() {
  let _s = skip_ws()
  return parse_int2()
}

// C1f: named binders — scratch 24=nparams, 32..72 param name, 80=nlocals, 88..128 local name.
fn is_ident_start(c: Int) {
  return match c == 95 { // '_'
    1 => 1,
    0 => match c < 65 {
      1 => 0,
      0 => match c < 91 {
        1 => 1,
        0 => match c < 97 {
          1 => 0,
          0 => match c < 123 {
            1 => 1,
            0 => 0
          }
        }
      }
    }
  }
}

fn is_ident_cont(c: Int) {
  return match is_ident_start(c) {
    1 => 1,
    0 => is_digit(c)
  }
}

fn consume_ident_cont() {
  return match at_end() {
    1 => 0,
    0 => match is_ident_cont(peek_ch()) {
      1 => consume_ident_cont_bump(),
      0 => 0
    }
  }
}

fn consume_ident_cont_bump() {
  let _b = bump()
  return consume_ident_cont()
}

fn consume_ident() {
  let _a = assert(is_ident_start(peek_ch()) == 1, 13)
  let _b = bump()
  return consume_ident_cont()
}

fn ident_eq_chars(start_a: Int, start_b: Int, rem: Int) {
  return match rem == 0 {
    1 => 1,
    0 => ident_eq_chars_step(start_a, start_b, rem)
  }
}

fn ident_eq_chars_step(start_a: Int, start_b: Int, rem: Int) {
  let ca = peek(src_base() + start_a, 0)
  let cb = peek(src_base() + start_b, 0)
  return match ca == cb {
    1 => ident_eq_chars(start_a + 8, start_b + 8, rem - 8),
    0 => 0
  }
}

fn ident_eq_stored(name_start: Int, stored_start: Int, stored_len: Int) {
  let la = cur() - name_start
  return match la == stored_len {
    1 => ident_eq_chars(name_start, stored_start, la),
    0 => 0
  }
}

fn binder_reset() {
  let s = scratch()
  let _p = poke(s, 24, 0)
  let _l = poke(s, 80, 0)
  return 0
}

fn binder_add_param2(s: Int, name_start: Int) {
  let _p0 = poke(s, 64, name_start)
  let _p1 = poke(s, 72, cur() - name_start)
  let _n = poke(s, 24, 3)
  return 0
}

fn binder_add_param1(s: Int, name_start: Int) {
  let _p0 = poke(s, 48, name_start)
  let _p1 = poke(s, 56, cur() - name_start)
  let _n = poke(s, 24, 2)
  return 0
}

fn binder_add_param0(s: Int, name_start: Int) {
  let _p0 = poke(s, 32, name_start)
  let _p1 = poke(s, 40, cur() - name_start)
  let _n = poke(s, 24, 1)
  return 0
}

fn binder_add_param(name_start: Int) {
  let s = scratch()
  let n = peek(s, 24)
  let _a = assert(n < 3, 13)
  return match n == 0 {
    1 => binder_add_param0(s, name_start),
    0 => match n == 1 {
      1 => binder_add_param1(s, name_start),
      0 => binder_add_param2(s, name_start)
    }
  }
}

fn binder_add_local2(s: Int, name_start: Int) {
  let _p0 = poke(s, 120, name_start)
  let _p1 = poke(s, 128, cur() - name_start)
  let _n = poke(s, 80, 3)
  return 2
}

fn binder_add_local1(s: Int, name_start: Int) {
  let _p0 = poke(s, 104, name_start)
  let _p1 = poke(s, 112, cur() - name_start)
  let _n = poke(s, 80, 2)
  return 1
}

fn binder_add_local0(s: Int, name_start: Int) {
  let _p0 = poke(s, 88, name_start)
  let _p1 = poke(s, 96, cur() - name_start)
  let _n = poke(s, 80, 1)
  return 0
}

fn binder_add_local(name_start: Int) {
  let s = scratch()
  let n = peek(s, 80)
  let _a = assert(n < 3, 13)
  return match n == 0 {
    1 => binder_add_local0(s, name_start),
    0 => match n == 1 {
      1 => binder_add_local1(s, name_start),
      0 => binder_add_local2(s, name_start)
    }
  }
}

fn parse_ident_fail() {
  let _a = assert(0 == 1, 13)
  return Var(0)
}

fn binder_lookup_p2(name_start: Int) {
  let s = scratch()
  return match peek(s, 24) {
    3 => match ident_eq_stored(name_start, peek(s, 64), peek(s, 72)) {
      1 => Arg(2),
      0 => parse_ident_fail()
    },
    0 => parse_ident_fail(),
    _ => binder_lookup_p2b(name_start)
  }
}

fn binder_lookup_p2b(name_start: Int) {
  let s = scratch()
  return match ident_eq_stored(name_start, peek(s, 64), peek(s, 72)) {
    1 => Arg(2),
    0 => parse_ident_fail()
  }
}

fn binder_lookup_p1(name_start: Int) {
  let s = scratch()
  return match peek(s, 24) {
    1 => binder_lookup_p2(name_start),
    0 => parse_ident_fail(),
    _ => binder_lookup_p1b(name_start)
  }
}

fn binder_lookup_p1b(name_start: Int) {
  let s = scratch()
  return match ident_eq_stored(name_start, peek(s, 48), peek(s, 56)) {
    1 => Arg(1),
    0 => binder_lookup_p2(name_start)
  }
}

fn binder_lookup_p0(name_start: Int) {
  let s = scratch()
  return match peek(s, 24) {
    0 => parse_ident_fail(),
    _ => match ident_eq_stored(name_start, peek(s, 32), peek(s, 40)) {
      1 => Arg(0),
      0 => binder_lookup_p1(name_start)
    }
  }
}

fn binder_lookup_l2(name_start: Int) {
  // Only probe slot2 when locals==3 — stale names after pat_binder_reset.
  let s = scratch()
  return match peek(s, 80) == 3 {
    1 => match ident_eq_stored(name_start, peek(s, 120), peek(s, 128)) {
      1 => Var(2),
      0 => binder_lookup_p0(name_start)
    },
    0 => binder_lookup_p0(name_start)
  }
}

fn binder_lookup_l1(name_start: Int) {
  // locals==1: l0 already missed → params (do not probe stale slot1/2).
  // locals>=2: walk l1 then l2.
  let s = scratch()
  return match peek(s, 80) == 1 {
    1 => binder_lookup_p0(name_start),
    0 => match peek(s, 80) == 0 {
      1 => binder_lookup_p0(name_start),
      0 => binder_lookup_l1b(name_start)
    }
  }
}

fn binder_lookup_l1b(name_start: Int) {
  let s = scratch()
  return match ident_eq_stored(name_start, peek(s, 104), peek(s, 112)) {
    1 => Var(1),
    0 => binder_lookup_l2(name_start)
  }
}

fn binder_lookup_l0(name_start: Int) {
  let s = scratch()
  return match peek(s, 80) {
    0 => binder_lookup_p0(name_start),
    _ => match ident_eq_stored(name_start, peek(s, 88), peek(s, 96)) {
      1 => Var(0),
      0 => binder_lookup_l1(name_start)
    }
  }
}

fn binder_lookup(name_start: Int) {
  return binder_lookup_l0(name_start)
}

fn parse_ident_ref_from(name_start: Int) {
  let _c = consume_ident_cont()
  return parse_ident_after_consume(name_start)
}

fn parse_ident_ref() {
  let name_start = cur()
  let _c = consume_ident()
  return parse_ident_after_consume(name_start)
}

fn parse_param_ident() {
  let name_start = cur()
  let _c = consume_ident()
  let _slot = binder_add_param(name_start)
  let _t = skip_type_annot()
  return 0
}

fn parse_var_digit(d: Int) {
  let _b = bump()
  return match d == 48 { // '0'
    1 => Var(0),
    0 => match d == 49 { // '1'
      1 => Var(1),
      0 => match d == 50 { // '2'
        1 => Var(2),
        0 => Var(0)
      }
    }
  }
}

fn parse_var_id() {
  let d = peek_ch()
  return parse_var_digit(d)
}

fn parse_var2() {
  let _a = assert(digit_ready() == 1, 5)
  return parse_var_id()
}

fn parse_var() {
  let name_start = cur()
  let _b = bump()
  return match digit_ready() {
    1 => parse_var2(),
    0 => parse_ident_ref_from(name_start)
  }
}

fn parse_arg_digit_val(d: Int) {
  return match d == 48 { // '0'
    1 => Arg(0),
    0 => match d == 49 { // '1'
      1 => Arg(1),
      0 => match d == 50 { // '2'
        1 => Arg(2),
        0 => Arg(0)
      }
    }
  }
}

fn parse_arg_digit(d: Int) {
  let _b = bump()
  return parse_arg_digit_val(d)
}

fn parse_arg_id() {
  let d = peek_ch()
  return parse_arg_digit(d)
}

fn parse_arg2() {
  let _a = assert(digit_ready() == 1, 10)
  return parse_arg_id()
}

// Soft binder hit for ``a0``/``a1``/``a2`` (999 = miss).
// Match locals → Var; params named a2 (not at index 2) → Arg(param_i);
// only then legacy digit→Arg sugar (free a0 in expr fixtures).
fn binder_local_slot_l2(name_start: Int) {
  let s = scratch()
  return match peek(s, 80) {
    3 => match ident_eq_stored(name_start, peek(s, 120), peek(s, 128)) {
      1 => 2,
      0 => 999
    },
    _ => 999
  }
}

fn binder_local_slot_l1(name_start: Int) {
  let s = scratch()
  return match peek(s, 80) {
    0 => 999,
    1 => 999,
    _ => match ident_eq_stored(name_start, peek(s, 104), peek(s, 112)) {
      1 => 1,
      0 => binder_local_slot_l2(name_start)
    }
  }
}

fn binder_local_slot(name_start: Int) {
  let s = scratch()
  return match peek(s, 80) {
    0 => 999,
    _ => match ident_eq_stored(name_start, peek(s, 88), peek(s, 96)) {
      1 => 0,
      0 => binder_local_slot_l1(name_start)
    }
  }
}

fn binder_param_slot_p2(name_start: Int) {
  let s = scratch()
  return match peek(s, 24) {
    3 => match ident_eq_stored(name_start, peek(s, 64), peek(s, 72)) {
      1 => 2,
      0 => 999
    },
    _ => 999
  }
}

fn binder_param_slot_p1(name_start: Int) {
  let s = scratch()
  return match peek(s, 24) {
    0 => 999,
    1 => 999,
    _ => match ident_eq_stored(name_start, peek(s, 48), peek(s, 56)) {
      1 => 1,
      0 => binder_param_slot_p2(name_start)
    }
  }
}

fn binder_param_slot(name_start: Int) {
  let s = scratch()
  return match peek(s, 24) {
    0 => 999,
    _ => match ident_eq_stored(name_start, peek(s, 32), peek(s, 40)) {
      1 => 0,
      0 => binder_param_slot_p1(name_start)
    }
  }
}

fn parse_arg_digit_or_param(name_start: Int, d: Int) {
  let slot = binder_param_slot(name_start)
  return match slot == 999 {
    1 => parse_arg_digit_val(d),
    0 => Arg(slot)
  }
}

fn parse_arg_digit_or_binder(name_start: Int) {
  let d = peek_ch()
  let _b = bump() // digit — ident length is now cur()-name_start
  let slot = binder_local_slot(name_start)
  return match slot == 999 {
    1 => parse_arg_digit_or_param(name_start, d),
    0 => Var(slot)
  }
}

fn parse_arg() {
  let name_start = cur()
  let _b = bump() // 'a'
  return match digit_ready() {
    1 => parse_arg_digit_or_binder(name_start),
    0 => parse_ident_ref_from(name_start)
  }
}

fn make_call0(fid: Int) {
  return Call0(fid)
}

fn make_call1(fid: Int, a0: Expr) {
  return Call1(fid, a0)
}

fn make_call2(fid: Int, a0: Expr, a1: Expr) {
  return Call2(fid, a0, a1)
}



fn parse_call_args2(fid: Int, a0: Expr) {
  let _s = skip_ws()
  return match peek_ch() == 41 { // ')'
    1 => parse_call_rp1(fid, a0),
    0 => parse_call_args_more(fid, a0)
  }
}

fn parse_call_rp1(fid: Int, a0: Expr) {
  let _b = bump()
  return make_call1(fid, a0)
}

fn parse_call_args_more(fid: Int, a0: Expr) {
  let _a = assert_ch11(44) // ','
  let a1 = parse_expr()
  return parse_call_args3(fid, a0, a1)
}

fn parse_call_args3(fid: Int, a0: Expr, a1: Expr) {
  let _s = skip_ws()
  return match peek_ch() == 41 { // ')'
    1 => parse_call_rp2(fid, a0, a1),
    0 => parse_call_args3_more(fid, a0, a1)
  }
}

fn parse_call_rp2(fid: Int, a0: Expr, a1: Expr) {
  let _b = bump()
  return make_call2(fid, a0, a1)
}

fn parse_call_args3_finish(fid: Int, a0: Expr, a1: Expr) {
  let a2 = parse_expr()
  let _s = skip_ws()
  let _b = assert_ch11(41) // ')'
  return Call3(fid, a0, a1, a2)
}

fn parse_call_args3_more(fid: Int, a0: Expr, a1: Expr) {
  let _a = assert_ch11(44) // ','
  return parse_call_args3_finish(fid, a0, a1)
}

fn parse_call_args(fid: Int) {
  let _b = bump() // '('
  let _s = skip_ws()
  return match peek_ch() == 41 { // ')'
    1 => parse_call_rp0(fid),
    0 => parse_call_args_nonempty(fid)
  }
}

fn parse_call_rp0(fid: Int) {
  let _b = bump()
  return make_call0(fid)
}

fn parse_call_args_nonempty(fid: Int) {
  let a0 = parse_expr()
  return parse_call_args2(fid, a0)
}

fn parse_f_call(fid: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 40, 11) // '('
  return parse_call_args(fid)
}

fn parse_f_dispatch2(fid: Int) {
  let _b = bump()
  return parse_f_call(fid)
}

fn parse_f_dispatch() {
  let name_start = cur()
  let _b = bump() // 'f'
  return match digit_ready() {
    1 => parse_f_dispatch2(peek_ch() - 48),
    0 => parse_ident_ref_from(name_start)
  }
}

fn assert_ch6(ch: Int) {
  let _a = assert(peek_ch() == ch, 6)
  return bump()
}

fn assert_ch7(ch: Int) {
  let _a = assert(peek_ch() == ch, 7)
  return bump()
}

fn assert_ch8(ch: Int) {
  let _a = assert(peek_ch() == ch, 8)
  return bump()
}

fn assert_ch9(ch: Int) {
  let _a = assert(peek_ch() == ch, 9)
  return bump()
}

fn assert_ch11(ch: Int) {
  let _a = assert(peek_ch() == ch, 11)
  return bump()
}

fn expect_then_kw2() {
  let _c = assert_ch6(101) // 'e'
  return assert_ch6(110)   // 'n'
}

fn expect_then_kw() {
  let _a = assert_ch6(116) // 't'
  let _b = assert_ch6(104) // 'h'
  return expect_then_kw2()
}

fn expect_else_kw2() {
  let _c = assert_ch7(115) // 's'
  return assert_ch7(101)   // 'e'
}

fn expect_else_kw() {
  let _a = assert_ch7(101) // 'e'
  let _b = assert_ch7(108) // 'l'
  return expect_else_kw2()
}

// C1b: ``match <expr> { 0 => t, 1 => e }`` → If (clay_to_ir literal match).
// C1e: fixed ``Num(v0) / Add(l0,r0)`` → Peek/tag If chains (clay_to_ir ADT match).

fn expect_match_kw2() {
  let _c = assert_ch8(99)  // 'c'
  return assert_ch8(104)   // 'h'
}

fn expect_match_kw() {
  let _a = assert_ch8(97)  // 'a'
  let _b = assert_ch8(116) // 't'
  return expect_match_kw2()
}

fn parse_match_arm_rest2() {
  let _s = skip_ws()
  return parse_expr()
}

fn parse_match_arm_rest() {
  let _s = skip_ws()
  let _eq = assert_ch9(61) // '='
  let _gt = assert_ch9(62) // '>'
  return parse_match_arm_rest2()
}

fn close_match_brace2(e: Expr) {
  let _a = assert(peek_ch() == 125, 12) // '}'
  let _b = bump()
  return e
}

fn close_match_brace(e: Expr) {
  let _s = skip_ws()
  return close_match_brace2(e)
}

fn parse_match_second_body(cond: Expr, p0: Int, e0: Expr) {
  let e1 = parse_match_arm_rest()
  return match p0 == 1 {
    1 => close_match_brace(If(cond, e0, e1)),
    0 => close_match_brace(If(cond, e1, e0))
  }
}

fn parse_match_second_pat(cond: Expr, p0: Int, e0: Expr) {
  let p1 = parse_int()
  let _a = assert(p0 + p1 == 1, 12)
  return parse_match_second_body(cond, p0, e0)
}

fn parse_match_after_comma(cond: Expr, p0: Int, e0: Expr) {
  let _s = skip_ws()
  return parse_match_second_pat(cond, p0, e0)
}

fn parse_match_comma(cond: Expr, p0: Int, e0: Expr) {
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_match_after_comma(cond, p0, e0)
}

fn parse_match_after_first(cond: Expr, p0: Int, e0: Expr) {
  let _s = skip_ws()
  return parse_match_comma(cond, p0, e0)
}

fn parse_match_first_lit2(cond: Expr, p0: Int) {
  let _a = assert(p0 < 2, 12)
  let e0 = parse_match_arm_rest()
  return parse_match_after_first(cond, p0, e0)
}

fn parse_match_first_lit(cond: Expr) {
  let p0 = parse_int()
  return parse_match_first_lit2(cond, p0)
}

// C1k: hardwired Fns ADT (Fnil@0 / Fcons@1) + generic pat binders / ``_`` wildcard.
fn adt_fcons_arm(base: Expr, body: Expr) {
  return If(Eq(Peek(base, 0), Num(1)), body, Num(0))
}

fn adt_fnil_arm(base: Expr, body: Expr, rest: Expr) {
  return If(Eq(Peek(base, 0), Num(0)), body, rest)
}

fn ident_is_fnil_chars(ns: Int) {
  let s = src_base() + ns
  return match peek(s, 0) == 70 { // 'F'
    1 => match peek(s, 8) == 110 { // 'n'
      1 => match peek(s, 16) == 105 { // 'i'
        1 => match peek(s, 24) == 108 { // 'l'
          1 => 1,
          0 => 0
        },
        0 => 0
      },
      0 => 0
    },
    0 => 0
  }
}

fn ident_is_fnil(name_start: Int) {
  let la = cur() - name_start
  return match la == 32 {
    1 => ident_is_fnil_chars(name_start),
    0 => 0
  }
}

fn ident_is_fcons_chars(ns: Int) {
  let s = src_base() + ns
  return match peek(s, 0) == 70 { // 'F'
    1 => match peek(s, 8) == 99 { // 'c'
      1 => match peek(s, 16) == 111 { // 'o'
        1 => match peek(s, 24) == 110 { // 'n'
          1 => match peek(s, 32) == 115 { // 's'
            1 => 1,
            0 => 0
          },
          0 => 0
        },
        0 => 0
      },
      0 => 0
    },
    0 => 0
  }
}

fn ident_is_fcons(name_start: Int) {
  let la = cur() - name_start
  return match la == 40 {
    1 => ident_is_fcons_chars(name_start),
    0 => 0
  }
}

fn pat_binder_reset() {
  let s = scratch()
  let _p = poke(s, 292, 0)
  let _l = poke(s, 80, 0)
  return 0
}

fn parse_pat_wild_slot0() {
  let _b = bump()
  let _p = poke(scratch(), 264, 999)
  return 0
}

fn parse_pat_bind_slot0() {
  let ns = cur()
  let _i = consume_ident()
  let slot = binder_add_local(ns)
  let _p = poke(scratch(), 264, slot)
  return 0
}

fn parse_pat_slot0() {
  let _s = skip_ws()
  return match peek_ch() == 95 { // '_'
    1 => parse_pat_wild_slot0(),
    0 => parse_pat_bind_slot0()
  }
}

fn parse_pat_wild_slot1() {
  let _b = bump()
  let _p = poke(scratch(), 272, 999)
  return 0
}

fn parse_pat_bind_slot1() {
  let ns = cur()
  let _i = consume_ident()
  let slot = binder_add_local(ns)
  let _p = poke(scratch(), 272, slot)
  return 0
}

fn parse_pat_slot1() {
  let _s = skip_ws()
  return match peek_ch() == 95 { // '_'
    1 => parse_pat_wild_slot1(),
    0 => parse_pat_bind_slot1()
  }
}

fn adt_fcons_apply_binds1(base: Expr, body: Expr) {
  let s0 = peek(scratch(), 264)
  return match s0 == 999 {
    1 => body,
    0 => Let(s0, Peek(base, 8), body)
  }
}

fn adt_fcons_apply_binds2(base: Expr, body: Expr) {
  let s0 = peek(scratch(), 264)
  let s1 = peek(scratch(), 272)
  return match s1 == 999 {
    1 => adt_fcons_apply_binds1(base, body),
    0 => match s0 == 999 {
      1 => Let(s1, Peek(base, 16), body),
      0 => Let(s0, Peek(base, 8), Let(s1, Peek(base, 16), body))
    }
  }
}

fn parse_match_pat_nil_parens() {
  let _lp = assert_ch9(40) // '('
  let _s = skip_ws()
  let _rp = assert_ch9(41) // ')'
  return 0
}

fn parse_match_pat_nil() {
  let _s = skip_ws()
  return match peek_ch() == 40 { // '('
    1 => parse_match_pat_nil_parens(),
    0 => 0
  }
}

fn parse_match_fcons_pat2() {
  let _p0 = parse_pat_slot0()
  let _c = assert_ch9(44) // ','
  let _p1 = parse_pat_slot1()
  let _s = skip_ws()
  let _rp = assert_ch9(41) // ')'
  return 0
}

fn parse_match_fcons_pat() {
  let _s = skip_ws()
  let _lp = assert_ch9(40) // '('
  return parse_match_fcons_pat2()
}

fn parse_match_fcons_arm3(base: Expr, fnil_body: Expr) {
  let fcons_body = parse_match_arm_rest()
  let bound = adt_fcons_apply_binds2(base, fcons_body)
  return close_match_brace(adt_fnil_arm(base, fnil_body, adt_fcons_arm(base, bound)))
}

fn parse_match_fcons_arm2(base: Expr, fnil_body: Expr) {
  let _r = pat_binder_reset()
  let _p = parse_match_fcons_pat()
  return parse_match_fcons_arm3(base, fnil_body)
}

fn parse_match_fcons_arm(base: Expr, fnil_body: Expr) {
  let _s = skip_ws()
  let ns = cur()
  let _i = consume_ident()
  let _a = assert(ident_is_fcons(ns), 12)
  return parse_match_fcons_arm2(base, fnil_body)
}

fn parse_match_fns_after_fnil(base: Expr, fnil_body: Expr) {
  let _s = skip_ws()
  let _c = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_match_fcons_arm(base, fnil_body)
}

fn parse_match_fns(base: Expr) {
  let _p = parse_match_pat_nil()
  let fnil_body = parse_match_arm_rest()
  return parse_match_fns_after_fnil(base, fnil_body)
}

// C1l: hardwired dual Expr ADT (tags 0..17) — compact; same Peek/tag If as clay_to_ir.
fn adt_expr_arm(base: Expr, tag: Int, body: Expr, rest: Expr) {
  return If(Eq(Peek(base, 0), Num(tag)), body, rest)
}

fn dual_expr_nfields(tag: Int) {
  return match tag == 0 {
    1 => 1,
    0 => match tag == 1 {
      1 => 2,
      0 => match tag == 2 {
        1 => 2,
        0 => match tag == 3 {
          1 => 1,
          0 => match tag == 4 {
            1 => 3,
            0 => match tag == 5 {
              1 => 2,
              0 => match tag == 6 {
                1 => 2,
                0 => match tag == 7 {
                  1 => 3,
                  0 => match tag == 8 {
                    1 => 1,
                    0 => match tag == 9 {
                      1 => 1,
                      0 => match tag == 10 {
                        1 => 2,
                        0 => match tag == 11 {
                          1 => 3,
                          0 => match tag == 12 {
                            1 => 4,
                            0 => match tag == 13 {
                              1 => 2,
                              0 => match tag == 14 {
                                1 => 3,
                                0 => match tag == 15 {
                                  1 => 1,
                                  0 => match tag == 16 {
                                    1 => 4,
                                    0 => 4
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

fn dual_expr_tag_c(ns: Int, la: Int) {
  let s = src_base() + ns
  return match la == 40 {
    1 => match peek(s, 32) == 48 {
      1 => 9,
      0 => match peek(s, 32) == 49 {
        1 => 10,
        0 => match peek(s, 32) == 50 {
          1 => 11,
          0 => match peek(s, 32) == 51 { 1 => 12, 0 => 99 }
        }
      }
    },
    0 => 99
  }
}

fn dual_expr_tag_e(ns: Int, la: Int) {
  let s = src_base() + ns
  return match la == 16 {
    1 => 5,
    0 => match la == 32 {
      1 => match peek(s, 24) == 73 { 1 => 16, 0 => 17 },
      0 => 99
    }
  }
}

fn dual_expr_tag_a(ns: Int, la: Int) {
  let s = src_base() + ns
  return match la == 24 {
    1 => match peek(s, 8) == 100 {
      1 => 1,
      0 => match peek(s, 8) == 114 { 1 => 8, 0 => 99 }
    },
    0 => 99
  }
}

fn dual_expr_tag_l(ns: Int, la: Int) {
  let s = src_base() + ns
  return match la == 24 {
    1 => 4,
    0 => match la == 16 {
      1 => match peek(s, 8) == 116 { 1 => 6, 0 => 99 },
      0 => 99
    }
  }
}

fn dual_expr_tag_p(ns: Int, la: Int) {
  let s = src_base() + ns
  return match la == 32 {
    1 => match peek(s, 8) == 101 {
      1 => 13,
      0 => match peek(s, 8) == 111 { 1 => 14, 0 => 99 }
    },
    0 => match la == 40 {
      1 => 15,
      0 => 99
    }
  }
}

fn dual_expr_tag_c0(c0: Int, ns: Int, la: Int) {
  return match c0 == 78 {
    1 => match la == 24 { 1 => 0, 0 => 99 },
    0 => match c0 == 65 {
      1 => dual_expr_tag_a(ns, la),
      0 => match c0 == 83 {
        1 => match la == 24 { 1 => 2, 0 => 99 },
        0 => match c0 == 86 {
          1 => match la == 24 { 1 => 3, 0 => 99 },
          0 => match c0 == 76 {
            1 => dual_expr_tag_l(ns, la),
            0 => match c0 == 69 {
              1 => dual_expr_tag_e(ns, la),
              0 => match c0 == 73 {
                1 => match la == 16 { 1 => 7, 0 => 99 },
                0 => match c0 == 67 {
                  1 => dual_expr_tag_c(ns, la),
                  0 => match c0 == 80 {
                    1 => dual_expr_tag_p(ns, la),
                    0 => 99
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

fn dual_expr_tag(ns: Int) {
  let la = cur() - ns
  let c0 = peek(src_base() + ns, 0)
  return dual_expr_tag_c0(c0, ns, la)
}

fn parse_pat_slot2() {
  let _s = skip_ws()
  return match peek_ch() == 95 {
    1 => parse_pat_wild_slot2(),
    0 => parse_pat_bind_slot2()
  }
}

fn parse_pat_wild_slot2() {
  let _b = bump()
  let _p = poke(scratch(), 280, 999)
  return 0
}

fn parse_pat_bind_slot2() {
  let ns = cur()
  let _i = consume_ident()
  let slot = binder_add_local(ns)
  let _p = poke(scratch(), 280, slot)
  return 0
}

fn parse_pat_slot3() {
  let _s = skip_ws()
  return match peek_ch() == 95 {
    1 => parse_pat_wild_slot3(),
    0 => parse_pat_bind_slot3()
  }
}

fn parse_pat_wild_slot3() {
  let _b = bump()
  let _p = poke(scratch(), 288, 999)
  return 0
}

fn parse_pat_bind_slot3() {
  let ns = cur()
  let _i = consume_ident()
  let slot = binder_add_local(ns)
  let _p = poke(scratch(), 288, slot)
  return 0
}

fn adt_expr_bind1(base: Expr, body: Expr, off: Int, slot: Int) {
  return match slot == 999 {
    1 => body,
    0 => Let(slot, Peek(base, off), body)
  }
}

fn adt_expr_apply_binds1(base: Expr, body: Expr) {
  return adt_expr_bind1(base, body, 8, peek(scratch(), 264))
}

fn adt_expr_apply_binds2(base: Expr, body: Expr) {
  let b1 = adt_expr_bind1(base, body, 16, peek(scratch(), 272))
  return adt_expr_bind1(base, b1, 8, peek(scratch(), 264))
}

fn adt_expr_apply_binds3(base: Expr, body: Expr) {
  let b2 = adt_expr_bind1(base, body, 24, peek(scratch(), 280))
  let b1 = adt_expr_bind1(base, b2, 16, peek(scratch(), 272))
  return adt_expr_bind1(base, b1, 8, peek(scratch(), 264))
}

fn adt_expr_apply_binds4(base: Expr, body: Expr) {
  let b3 = adt_expr_bind1(base, body, 32, peek(scratch(), 288))
  let b2 = adt_expr_bind1(base, b3, 24, peek(scratch(), 280))
  let b1 = adt_expr_bind1(base, b2, 16, peek(scratch(), 272))
  return adt_expr_bind1(base, b1, 8, peek(scratch(), 264))
}

fn adt_expr_apply_binds(base: Expr, body: Expr, nf: Int) {
  // nf==0 (HFnil/HHFnil/…) must not fall through to binds4.
  return match nf == 0 {
    1 => body,
    0 => match nf == 1 {
      1 => adt_expr_apply_binds1(base, body),
      0 => match nf == 2 {
        1 => adt_expr_apply_binds2(base, body),
        0 => match nf == 3 {
          1 => adt_expr_apply_binds3(base, body),
          0 => adt_expr_apply_binds4(base, body)
        }
      }
    }
  }
}

fn parse_match_ctor_pat1() {
  let _p0 = parse_pat_slot0()
  let _s = skip_ws()
  let _rp = assert_ch9(41)
  return 0
}

fn parse_match_ctor_pat2() {
  let _p0 = parse_pat_slot0()
  let _c = assert_ch9(44)
  let _p1 = parse_pat_slot1()
  let _s = skip_ws()
  let _rp = assert_ch9(41)
  return 0
}

fn parse_match_ctor_pat3() {
  let _p0 = parse_pat_slot0()
  let _c1 = assert_ch9(44)
  let _p1 = parse_pat_slot1()
  let _c2 = assert_ch9(44)
  let _p2 = parse_pat_slot2()
  let _s = skip_ws()
  let _rp = assert_ch9(41)
  return 0
}

fn parse_match_ctor_pat4() {
  let _p0 = parse_pat_slot0()
  let _c1 = assert_ch9(44)
  let _p1 = parse_pat_slot1()
  let _c2 = assert_ch9(44)
  let _p2 = parse_pat_slot2()
  let _c3 = assert_ch9(44)
  let _p3 = parse_pat_slot3()
  let _s = skip_ws()
  let _rp = assert_ch9(41)
  return 0
}

fn parse_match_ctor_pat0() {
  let _s = skip_ws()
  let _rp = assert_ch9(41)
  return 0
}

fn parse_match_ctor_pat(nf: Int) {
  let _s = skip_ws()
  let _lp = assert_ch9(40)
  return match nf == 0 {
    1 => parse_match_ctor_pat0(),
    0 => match nf == 1 {
      1 => parse_match_ctor_pat1(),
      0 => match nf == 2 {
        1 => parse_match_ctor_pat2(),
        0 => match nf == 3 {
          1 => parse_match_ctor_pat3(),
          0 => parse_match_ctor_pat4()
        }
      }
    }
  }
}

fn parse_match_dual_cont(base: Expr, tag: Int, bound: Expr) {
  let _s = skip_ws()
  return match peek_ch() == 44 {
    1 => parse_match_dual_next(base, tag, bound),
    0 => close_match_brace(adt_expr_arm(base, tag, bound, Num(0)))
  }
}

fn parse_match_dual_next(base: Expr, tag: Int, bound: Expr) {
  let _b = bump()
  let _s = skip_ws()
  let rest = parse_match_adt_arm(base)
  return adt_expr_arm(base, tag, bound, rest)
}

fn parse_match_dual_arm_body(base: Expr, tag: Int, nf: Int) {
  let _r = pat_binder_reset()
  let _p = parse_match_ctor_pat(nf)
  let body = parse_match_arm_rest()
  let bound = adt_expr_apply_binds(base, body, nf)
  return parse_match_dual_cont(base, tag, bound)
}

fn parse_match_adt_arm_body2(base: Expr, ns: Int) {
  return match peek(src_base() + ns, 0) == 72 {
    1 => parse_match_hstar_body2(base, ns),
    0 => parse_match_dual_body2(base, ns)
  }
}

fn parse_match_dual_body2(base: Expr, ns: Int) {
  let tag = dual_expr_tag(ns)
  let _b = assert(tag < 18, 12)
  let nf = dual_expr_nfields(tag)
  return parse_match_dual_arm_body(base, tag, nf)
}

fn parse_match_hstar_body2(base: Expr, ns: Int) {
  let tag = hstar_expr_tag(ns)
  let _b = assert(tag != 99, 12)
  let nf = hstar_nfields(tag)
  return parse_match_dual_arm_body(base, tag, nf)
}

fn parse_match_adt_arm(base: Expr) {
  let ns = cur()
  let _a = assert(is_ident_start(peek_ch()) == 1, 12)
  let _i = consume_ident()
  // Must honor y0cg planted tags on arm 2+ (not only the first arm).
  return parse_match_y0cg_or_dual(base, ns)
}

// C1m1/C1m2: H*/HH* — sk=8 or 16 from double-H; dual suffix 0..12; wedge tags 13..17 for heap ctors.
fn dual_expr_tag_h(ns: Int) {
  let s = src_base() + ns
  let sk = match peek(s, 8) == 72 { 1 => 16, 0 => 8 }
  let la = cur() - ns - sk
  let c0 = peek(s, sk)
  return dual_expr_tag_c0(c0, ns + sk, la)
}

fn hstar_nfields(tag: Int) {
  return match tag == 14 {
    1 => 1,
    0 => match tag == 15 {
      1 => 4,
      0 => match tag == 17 { 1 => 3, 0 => dual_expr_nfields(tag) }
    }
  }
}

fn hstar_tag_p(ns: Int, la: Int) {
  let s = src_base() + ns
  let sk = match peek(s, 8) == 72 { 1 => 16, 0 => 8 }
  let pe = sk + 8
  return match la == sk + 40 {
    1 => 14,
    0 => match la == sk + 32 {
      1 => match peek(s, pe) == 101 {
        1 => 13,
        0 => match peek(s, pe) == 111 { 1 => 17, 0 => 99 }
      },
      0 => 99
    }
  }
}

fn hstar_tag_enc(ns: Int, la: Int) {
  let s = src_base() + ns
  let sk = match peek(s, 8) == 72 { 1 => 16, 0 => 8 }
  let ioff = sk + 24
  return match peek(s, ioff) == 73 {
    1 => 15,
    0 => match peek(s, ioff) == 82 { 1 => 16, 0 => 99 }
  }
}

fn hstar_expr_tag_h(ns: Int) {
  let la = cur() - ns
  let s = src_base() + ns
  let sk = match peek(s, 8) == 72 { 1 => 16, 0 => 8 }
  let cx = peek(s, sk)
  return match cx == 80 {
    1 => hstar_tag_p(ns, la),
    0 => match cx == 69 {
      1 => match la == sk + 32 { 1 => hstar_tag_enc(ns, la), 0 => dual_expr_tag_h(ns) },
      0 => dual_expr_tag_h(ns)
    }
  }
}

fn hstar_expr_tag(ns: Int) {
  let la = cur() - ns
  let s = src_base() + ns
  return match peek(s, 0) == 72 {
    1 => match la == 16 {
      1 => 99,
      0 => match peek(s, 8) == 72 {
        1 => match la == 24 { 1 => 99, 0 => hstar_expr_tag_h(ns) },
        0 => hstar_expr_tag_h(ns)
      }
    },
    0 => 99
  }
}

fn parse_match_adt_dispatch(base: Expr) {
  let ns = cur()
  let _a = assert(is_ident_start(peek_ch()) == 1, 12)
  let _i = consume_ident()
  return match ident_is_fnil(ns) {
    1 => parse_match_fns(base),
    0 => parse_match_y0cg_or_dual(base, ns)
  }
}

fn parse_match_first(cond: Expr) {
  let _s = skip_ws()
  return match is_digit(peek_ch()) {
    1 => parse_match_first_lit(cond),
    0 => parse_match_adt_dispatch(cond)
  }
}

fn parse_match_lbrace(cond: Expr) {
  let _a = assert(peek_ch() == 123, 12) // '{'
  let _b = bump()
  return parse_match_first(cond)
}

fn parse_match_arms(cond: Expr) {
  let _s = skip_ws()
  return parse_match_lbrace(cond)
}

fn parse_match() {
  let name_start = cur()
  let _b1 = bump() // 'm'
  return match peek_ch() == 97 { // 'a' of match
    1 => parse_match_kw(),
    0 => parse_ident_ref_from(name_start)
  }
}

fn parse_match_kw_body() {
  let cond = parse_expr()
  return parse_match_arms(cond)
}

fn parse_match_kw() {
  let _k = expect_match_kw()
  return parse_match_kw_body()
}

fn parse_kw_if_then2(cond: Expr) {
  let t_expr = parse_expr()
  return parse_kw_if_else(cond, t_expr)
}

fn parse_kw_if_then(cond: Expr) {
  let _s = skip_ws()
  let _k = expect_then_kw()
  return parse_kw_if_then2(cond)
}

fn parse_kw_if_else2(cond: Expr, t_expr: Expr) {
  let f_expr = parse_expr()
  return If(cond, t_expr, f_expr)
}

fn parse_kw_if_else(cond: Expr, t_expr: Expr) {
  let _s = skip_ws()
  let _k = expect_else_kw()
  return parse_kw_if_else2(cond, t_expr)
}

fn parse_if() {
  let name_start = cur()
  let _b1 = bump() // 'i'
  return match peek_ch() == 102 { // 'f'
    1 => parse_if_kw(),
    0 => parse_ident_ref_from(name_start)
  }
}

fn parse_if_kw() {
  let _a = assert_ch8(102) // 'f'
  let cond = parse_expr()
  return parse_kw_if_then(cond)
}

fn parse_paren_rp2(e: Expr) {
  let _a = assert(peek_ch() == 41, 2)
  let _b = bump()
  return e
}

fn parse_paren_rp(e: Expr) {
  let _a = assert(at_end() == 0, 2)
  return parse_paren_rp2(e)
}

fn parse_paren_close(e: Expr) {
  let _s = skip_ws()
  return parse_paren_rp(e)
}

fn parse_paren2() {
  let e = parse_expr()
  return parse_paren_close(e)
}

fn parse_paren() {
  let _b = bump()
  return parse_paren2()
}

// C1c: ``peek(<expr>, <lit>)`` → Peek. Literal off ladder (clay_to_ir requires
// Peek off immediates). Name ``Peek`` joins codegen dual Peek under host staging.

fn expect_peek_kw2() {
  let _e2 = assert_ch8(101) // 'e'
  return assert_ch8(107)    // 'k'
}

fn expect_peek_kw() {
  let _e1 = assert_ch8(101) // 'e'
  return expect_peek_kw2()
}

fn make_peek_24(base: Expr, off: Int) {
  return match off == 24 {
    1 => Peek(base, 24),
    0 => match off == 32 {
      1 => Peek(base, 32),
      0 => match off == 40 {
        1 => Peek(base, 40),
        0 => make_peek_reject(base, off)
      }
    }
  }
}

fn make_peek_reject(base: Expr, off: Int) {
  let _a = assert(0 == 1, 12)
  return Peek(base, 0)
}

fn make_peek_16(base: Expr, off: Int) {
  return match off == 16 {
    1 => Peek(base, 16),
    0 => make_peek_24(base, off)
  }
}

fn make_peek(base: Expr, off: Int) {
  return match off == 0 {
    1 => Peek(base, 0),
    0 => match off == 8 {
      1 => Peek(base, 8),
      0 => make_peek_16(base, off)
    }
  }
}

fn parse_peek_rp(base: Expr, off: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 12) // ')'
  let _b = bump()
  return make_peek(base, off)
}

fn parse_peek_off(base: Expr) {
  let _s = skip_ws()
  let off = parse_int()
  return parse_peek_rp(base, off)
}

fn parse_peek_comma(base: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_peek_off(base)
}

fn parse_peek_args2() {
  let base = parse_expr()
  return parse_peek_comma(base)
}

fn parse_peek_args() {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 40, 12) // '('
  let _b = bump()
  return parse_peek_args2()
}

fn parse_peek_after_p() {
  let _k = expect_peek_kw() // 'eek'
  return parse_peek_args()
}

// C1d: ``poke(<expr>, <lit>, <expr>)`` → Poke (literal off ladder).

fn expect_poke_kw2() {
  let _k = assert_ch8(107) // 'k'
  return assert_ch8(101)   // 'e'
}

fn expect_poke_kw() {
  let _o = assert_ch8(111) // 'o'
  return expect_poke_kw2()
}

fn make_poke_24(base: Expr, off: Int, val: Expr) {
  return match off == 24 {
    1 => Poke(base, 24, val),
    0 => match off == 32 {
      1 => Poke(base, 32, val),
      0 => match off == 40 {
        1 => Poke(base, 40, val),
        0 => make_poke_reject(base, off, val)
      }
    }
  }
}

fn make_poke_reject(base: Expr, off: Int, val: Expr) {
  let _a = assert(0 == 1, 12)
  return Poke(base, 0, val)
}

fn make_poke_16(base: Expr, off: Int, val: Expr) {
  return match off == 16 {
    1 => Poke(base, 16, val),
    0 => make_poke_24(base, off, val)
  }
}

fn make_poke(base: Expr, off: Int, val: Expr) {
  return match off == 0 {
    1 => Poke(base, 0, val),
    0 => match off == 8 {
      1 => Poke(base, 8, val),
      0 => make_poke_16(base, off, val)
    }
  }
}

fn parse_poke_rp(base: Expr, off: Int, val: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 12) // ')'
  let _b = bump()
  return make_poke(base, off, val)
}

fn parse_poke_val(base: Expr, off: Int) {
  let _s = skip_ws()
  let val = parse_expr()
  return parse_poke_rp(base, off, val)
}

fn parse_poke_comma2(base: Expr, off: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_poke_val(base, off)
}

fn parse_poke_off(base: Expr) {
  let _s = skip_ws()
  let off = parse_int()
  return parse_poke_comma2(base, off)
}

fn parse_poke_comma1(base: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_poke_off(base)
}

fn parse_poke_args2() {
  let base = parse_expr()
  return parse_poke_comma1(base)
}

fn parse_poke_args() {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 40, 12) // '('
  let _b = bump()
  return parse_poke_args2()
}

fn parse_poke_after_p() {
  let _k = expect_poke_kw() // 'oke'
  return parse_poke_args()
}

// C1g: ``print(<expr>)`` → Print. Name ``Print`` joins codegen dual Print.

fn expect_print_kw3() {
  return assert_ch8(116) // 't'
}

fn expect_print_kw2() {
  let _n = assert_ch8(110) // 'n'
  return expect_print_kw3()
}

fn expect_print_kw() {
  let _r = assert_ch8(114) // 'r'
  let _i = assert_ch8(105) // 'i'
  return expect_print_kw2()
}

fn parse_print_args() {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 40, 12) // '('
  let _b = bump()
  let val = parse_expr()
  let _s2 = skip_ws()
  let _a2 = assert(peek_ch() == 41, 12) // ')'
  let _b2 = bump()
  return Print(val)
}

fn parse_print_plain() {
  let _k = expect_print_kw() // 'rint'
  return parse_print_args()
}

fn parse_print_after_pr(name_start: Int) {
  // ``print_*`` helpers (print_move_*, print_call, …) → fn registry.
  // Not Call1(1): that only matched the C1o slice where print_move was fid 1.
  return match peek(src_base() + name_start, 40) == 95 {
    1 => parse_ident_ref_from(name_start),
    0 => parse_print_plain()
  }
}

// C1g: ``enc_i(op, rd, rs, imm)`` / ``enc_r(op, rd, rs, rt)`` — literal regs.
// C1h: one dynamic rd or rs → Eq/If ladder (regs 0..12, same as clay_to_ir).
// Scratch: 104=op, 108=rd|rs (int only — never store Expr in binder scratch).

fn enc_i_rs_ladder_init(op: Int, rd: Int) {
  let s = scratch()
  let _1 = poke(s, 104, op)
  let _2 = poke(s, 108, rd)
  return 0
}

fn enc_i_rs_ladder_go(rs_ir: Expr, imm: Expr) {
  return enc_i_rs_if0(rs_ir, imm)
}

fn enc_i_rs_if11(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(11)), EncI(op, rd, 11, imm), EncI(op, rd, 12, imm))
}

fn enc_i_rs_if10(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(10)), EncI(op, rd, 10, imm), enc_i_rs_if11(rs_ir, imm))
}

fn enc_i_rs_if9(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(9)), EncI(op, rd, 9, imm), enc_i_rs_if10(rs_ir, imm))
}

fn enc_i_rs_if8(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(8)), EncI(op, rd, 8, imm), enc_i_rs_if9(rs_ir, imm))
}

fn enc_i_rs_if7(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(7)), EncI(op, rd, 7, imm), enc_i_rs_if8(rs_ir, imm))
}

fn enc_i_rs_if6(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(6)), EncI(op, rd, 6, imm), enc_i_rs_if7(rs_ir, imm))
}

fn enc_i_rs_if5(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(5)), EncI(op, rd, 5, imm), enc_i_rs_if6(rs_ir, imm))
}

fn enc_i_rs_if4(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(4)), EncI(op, rd, 4, imm), enc_i_rs_if5(rs_ir, imm))
}

fn enc_i_rs_if3(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(3)), EncI(op, rd, 3, imm), enc_i_rs_if4(rs_ir, imm))
}

fn enc_i_rs_if2(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(2)), EncI(op, rd, 2, imm), enc_i_rs_if3(rs_ir, imm))
}

fn enc_i_rs_if1(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(1)), EncI(op, rd, 1, imm), enc_i_rs_if2(rs_ir, imm))
}

fn enc_i_rs_if0(rs_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rd = peek(s, 108)
  return If(Eq(rs_ir, Num(0)), EncI(op, rd, 0, imm), enc_i_rs_if1(rs_ir, imm))
}

fn enc_i_rd_ladder_init(op: Int, rs: Int) {
  let s = scratch()
  let _1 = poke(s, 104, op)
  let _2 = poke(s, 108, rs)
  return 0
}

fn enc_i_rd_ladder_go(rd_ir: Expr, imm: Expr) {
  return enc_i_rd_if0(rd_ir, imm)
}

fn enc_i_rd_if11(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(11)), EncI(op, 11, rs, imm), EncI(op, 12, rs, imm))
}

fn enc_i_rd_if10(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(10)), EncI(op, 10, rs, imm), enc_i_rd_if11(rd_ir, imm))
}

fn enc_i_rd_if9(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(9)), EncI(op, 9, rs, imm), enc_i_rd_if10(rd_ir, imm))
}

fn enc_i_rd_if8(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(8)), EncI(op, 8, rs, imm), enc_i_rd_if9(rd_ir, imm))
}

fn enc_i_rd_if7(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(7)), EncI(op, 7, rs, imm), enc_i_rd_if8(rd_ir, imm))
}

fn enc_i_rd_if6(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(6)), EncI(op, 6, rs, imm), enc_i_rd_if7(rd_ir, imm))
}

fn enc_i_rd_if5(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(5)), EncI(op, 5, rs, imm), enc_i_rd_if6(rd_ir, imm))
}

fn enc_i_rd_if4(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(4)), EncI(op, 4, rs, imm), enc_i_rd_if5(rd_ir, imm))
}

fn enc_i_rd_if3(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(3)), EncI(op, 3, rs, imm), enc_i_rd_if4(rd_ir, imm))
}

fn enc_i_rd_if2(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(2)), EncI(op, 2, rs, imm), enc_i_rd_if3(rd_ir, imm))
}

fn enc_i_rd_if1(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(1)), EncI(op, 1, rs, imm), enc_i_rd_if2(rd_ir, imm))
}

fn enc_i_rd_if0(rd_ir: Expr, imm: Expr) {
  let s = scratch()
  let op = peek(s, 104)
  let rs = peek(s, 108)
  return If(Eq(rd_ir, Num(0)), EncI(op, 0, rs, imm), enc_i_rd_if1(rd_ir, imm))
}

fn expect_enc_underscore() {
  let _c = assert_ch8(99) // 'c'
  return assert_ch8(95)   // '_'
}

fn parse_enc_i_args() {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 40, 12) // '('
  let _b = bump()
  return parse_enc_i_op()
}

fn parse_enc_i_rp(op: Int, rd: Int, rs: Int, imm: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 12) // ')'
  let _b = bump()
  return EncI(op, rd, rs, imm)
}

fn parse_enc_i_imm(op: Int, rd: Int, rs: Int) {
  let _s = skip_ws()
  let imm = parse_expr()
  return parse_enc_i_rp(op, rd, rs, imm)
}

fn parse_enc_i_comma3(op: Int, rd: Int, rs: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_enc_i_imm(op, rd, rs)
}

fn parse_enc_i_rs_lit(op: Int, rd: Int) {
  let rs = parse_int()
  return parse_enc_i_comma3(op, rd, rs)
}

fn parse_enc_i_comma3_dyn_rs(rs_ir: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_enc_i_imm_dyn_rs(rs_ir)
}

fn parse_enc_i_imm_dyn_rs(rs_ir: Expr) {
  let imm = parse_expr()
  return parse_enc_i_rp_dyn_rs(rs_ir, imm)
}

fn parse_enc_i_rp_dyn_rs(rs_ir: Expr, imm: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 12) // ')'
  let _b = bump()
  return enc_i_rs_ladder_go(rs_ir, imm)
}

fn parse_enc_i_rs_dyn(op: Int, rd: Int) {
  let rs_ir = parse_ident_ref()
  let _i = enc_i_rs_ladder_init(op, rd)
  return parse_enc_i_comma3_dyn_rs(rs_ir)
}

fn parse_enc_i_rs(op: Int, rd: Int) {
  let _s = skip_ws()
  return match digit_ready() {
    1 => parse_enc_i_rs_lit(op, rd),
    0 => parse_enc_i_rs_dyn(op, rd)
  }
}

fn parse_enc_i_comma2(op: Int, rd: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_enc_i_rs(op, rd)
}

fn parse_enc_i_rd_lit(op: Int) {
  let rd = parse_int()
  return parse_enc_i_comma2(op, rd)
}

fn parse_enc_i_comma2_dyn_rd(op: Int, rd_ir: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  let rs = parse_int()
  let _i = enc_i_rd_ladder_init(op, rs)
  return parse_enc_i_comma3_dyn_rd(rd_ir)
}

fn parse_enc_i_comma3_dyn_rd(rd_ir: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_enc_i_imm_dyn_rd(rd_ir)
}

fn parse_enc_i_imm_dyn_rd(rd_ir: Expr) {
  let imm = parse_expr()
  return parse_enc_i_rp_dyn_rd(rd_ir, imm)
}

fn parse_enc_i_rp_dyn_rd(rd_ir: Expr, imm: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 12) // ')'
  let _b = bump()
  return enc_i_rd_ladder_go(rd_ir, imm)
}

fn parse_enc_i_rd_dyn(op: Int) {
  let rd_ir = parse_ident_ref()
  return parse_enc_i_comma2_dyn_rd(op, rd_ir)
}

fn parse_enc_i_rd(op: Int) {
  let _s = skip_ws()
  return match digit_ready() {
    1 => parse_enc_i_rd_lit(op),
    0 => parse_enc_i_rd_dyn(op)
  }
}

fn parse_enc_i_comma1(op: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_enc_i_rd(op)
}

fn parse_enc_i_op() {
  let op = parse_int()
  return parse_enc_i_comma1(op)
}

fn parse_enc_i_after_i() {
  let _b = bump() // 'i'
  return parse_enc_i_args()
}

fn parse_enc_r_args() {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 40, 12) // '('
  let _b = bump()
  return parse_enc_r_op()
}

fn parse_enc_r_rp(op: Int, rd: Int, rs: Int, rt: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 12) // ')'
  let _b = bump()
  return EncR(op, rd, rs, rt)
}

fn parse_enc_r_rt(op: Int, rd: Int, rs: Int) {
  let _s = skip_ws()
  let rt = parse_int()
  return parse_enc_r_rp(op, rd, rs, rt)
}

fn parse_enc_r_comma3(op: Int, rd: Int, rs: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_enc_r_rt(op, rd, rs)
}

fn parse_enc_r_rs(op: Int, rd: Int) {
  let _s = skip_ws()
  let rs = parse_int()
  return parse_enc_r_comma3(op, rd, rs)
}

fn parse_enc_r_comma2(op: Int, rd: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_enc_r_rs(op, rd)
}

fn parse_enc_r_rd(op: Int) {
  let _s = skip_ws()
  let rd = parse_int()
  return parse_enc_r_comma2(op, rd)
}

fn parse_enc_r_comma1(op: Int) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 12) // ','
  let _b = bump()
  return parse_enc_r_rd(op)
}

fn parse_enc_r_op() {
  let op = parse_int()
  return parse_enc_r_comma1(op)
}

fn parse_enc_r_after_r() {
  let _b = bump() // 'r'
  return parse_enc_r_args()
}

fn parse_enc_suffix() {
  return match peek_ch() == 105 { // 'i'
    1 => parse_enc_i_after_i(),
    0 => match peek_ch() == 114 { // 'r'
      1 => parse_enc_r_after_r(),
      0 => assert(0 == 1, 12)
    }
  }
}

fn parse_enc_after_en() {
  let _n = assert_ch8(110) // 'n'
  let _u = expect_enc_underscore()
  return parse_enc_suffix()
}

// Exact enc_i / enc_r — not end_*/entry_*/emit_* (prefix "en").
fn is_enc_kw_after_e() {
  return match peek_ch() == 110 {
    1 => match peek(src_base() + cur(), 8) == 99 {
      1 => match peek(src_base() + cur(), 16) == 95 {
        1 => 1,
        0 => 0
      },
      0 => 0
    },
    0 => 0
  }
}

fn parse_e_dispatch() {
  let name_start = cur()
  let _b1 = bump() // 'e'
  return match is_enc_kw_after_e() {
    1 => parse_enc_after_en(),
    0 => parse_ident_ref_from(name_start)
  }
}

// C1j: ``Num(<expr>)`` / ``Add(<l>, <r>)`` → dual Num/Add (codegen tags 13/14).
// Not Num@0→HNum (documented in CLOSED_LOOP_C1.md); name-join under host staging.

fn parse_num_lit_rp() {
  let v = parse_int()
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 14) // ')'
  let _b = bump()
  return Num(v)
}

fn parse_num_expr_rp() {
  let val = parse_expr()
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 14) // ')'
  let _b = bump()
  return Num(val)
}

fn parse_num_args2() {
  let _s = skip_ws()
  return match digit_ready() {
    1 => parse_num_lit_rp(),
    0 => parse_num_expr_rp()
  }
}

fn parse_num_args() {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 40, 14) // '('
  let _b = bump()
  return parse_num_args2()
}

fn parse_num_after_um() {
  let _m = assert_ch6(109) // 'm'
  return parse_num_args()
}

fn parse_num_after_nu() {
  let _u = assert_ch6(117) // 'u'
  return parse_num_after_um()
}

fn parse_n_dispatch() {
  let name_start = cur()
  let _b1 = bump() // 'N'
  return match peek_ch() == 117 { // 'u' → Num(
    1 => parse_num_after_nu(),
    0 => parse_ident_ref_from(name_start)
  }
}

fn parse_add_rp2(l: Expr, r: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 41, 15) // ')'
  let _b = bump()
  return Add(l, r)
}

fn parse_add_comma2(l: Expr) {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 44, 15) // ','
  let _b = bump()
  let r = parse_expr()
  return parse_add_rp2(l, r)
}

fn parse_add_args2() {
  let l = parse_expr()
  return parse_add_comma2(l)
}

fn parse_add_args() {
  let _s = skip_ws()
  let _a = assert(peek_ch() == 40, 15) // '('
  let _b = bump()
  return parse_add_args2()
}

fn parse_add_after_dd() {
  let _d = assert_ch6(100) // 'd'
  return parse_add_args()
}

fn parse_add_after_d() {
  let _d = assert_ch6(100) // 'd'
  return parse_add_after_dd()
}

fn parse_a_ctor_dispatch() {
  let name_start = cur()
  let _b1 = bump() // 'A'
  return match peek_ch() == 100 { // 'd' → Add(
    1 => parse_add_after_d(),
    0 => parse_ident_ref_from(name_start)
  }
}

fn parse_named_zero() {
  let _z = bump()
  let _e = assert_ch6(101)
  let _r = assert_ch6(114)
  let _o = assert_ch6(111)
  return parse_f_call(0)
}

// Exact keywords peek/poke/print — not pop_*/plant_*/print_move_* prefixes.
fn is_peek_kw_after_p() {
  return match peek_ch() == 101 {
    1 => match peek(src_base() + cur(), 8) == 101 {
      1 => match peek(src_base() + cur(), 16) == 107 {
        1 => match is_ident_cont(peek(src_base() + cur(), 24)) {
          1 => 0,
          0 => 1
        },
        0 => 0
      },
      0 => 0
    },
    0 => 0
  }
}

fn is_poke_kw_after_p() {
  return match peek_ch() == 111 {
    1 => match peek(src_base() + cur(), 8) == 107 {
      1 => match peek(src_base() + cur(), 16) == 101 {
        1 => match is_ident_cont(peek(src_base() + cur(), 24)) {
          1 => 0,
          0 => 1
        },
        0 => 0
      },
      0 => 0
    },
    0 => 0
  }
}

fn is_print_kw_after_p() {
  // After bumped 'p', need 'rint' as full keyword OR print_move_* (C1o).
  return match peek_ch() == 114 {
    1 => match peek(src_base() + cur(), 8) == 105 {
      1 => match peek(src_base() + cur(), 16) == 110 {
        1 => match peek(src_base() + cur(), 24) == 116 {
          1 => 1,
          0 => 0
        },
        0 => 0
      },
      0 => 0
    },
    0 => 0
  }
}

fn parse_p_dispatch() {
  let name_start = cur()
  let _b1 = bump() // 'p'
  return match is_peek_kw_after_p() {
    1 => parse_peek_after_p(),
    0 => match is_poke_kw_after_p() {
      1 => parse_poke_after_p(),
      0 => match is_print_kw_after_p() {
        1 => parse_print_after_pr(name_start),
        0 => parse_ident_ref_from(name_start)
      }
    }
  }
}

fn parse_prim_dispatch(c: Int) {
  return match c == 40 { // '('
    1 => parse_paren(),
    0 => match c == 78 { // 'N' — Num(
      1 => parse_n_dispatch(),
      0 => match c == 65 { // 'A' — Add(
        1 => parse_a_ctor_dispatch(),
        0 => match c == 118 { // 'v'
          1 => parse_var(),
          0 => match c == 97 { // 'a'
            1 => parse_arg(),
            0 => match c == 102 { // 'f'
              1 => parse_f_dispatch(),
              0 => match c == 109 { // 'm' — match
                1 => parse_match(),
                0 => match c == 112 { // 'p' — peek/poke/print
                  1 => parse_p_dispatch(),
                  0 => match c == 105 { // 'i'
                    1 => parse_if(),
                    0 => match c == 101 { // 'e' — enc_i/enc_r
                      1 => parse_e_dispatch(),
                      0 => match c == 67 {
                        1 => parse_c_dispatch(),
                        0 => match is_ident_start(c) {
                          1 => parse_ident_ref(),
                          0 => Num(parse_int())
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

fn parse_prim2() {
  let _a = assert(at_end() == 0, 3)
  let c = peek_ch()
  return match c == 122 { // z-prefix zero(
    1 => parse_named_zero(),
    0 => parse_prim_dispatch(c)
  }
}

fn parse_prim() {
  let _s = skip_ws()
  return parse_prim2()
}

fn parse_add(left: Expr) {
  let _b = bump()
  let right = parse_prim()
  return parse_expr_cont(Add(left, right))
}

fn parse_sub(left: Expr) {
  let _b = bump()
  let right = parse_prim()
  return parse_expr_cont(Sub(left, right))
}

fn parse_lt(left: Expr) {
  let _b = bump()
  let right = parse_prim()
  return parse_expr_cont(Lt(left, right))
}

fn parse_eq2(left: Expr) {
  let right = parse_prim()
  return parse_expr_cont(Eq(left, right))
}

fn parse_eq(left: Expr) {
  let _b1 = bump() // first '='
  let _a = assert_ch9(61) // second '='
  return parse_eq2(left)
}

fn parse_gt(left: Expr) {
  let _b = bump()
  let right = parse_prim()
  return parse_expr_cont(Lt(right, left))
}

fn parse_expr_op(left: Expr) {
  let c = peek_ch()
  return match c == 43 { // '+'
    1 => parse_add(left),
    0 => match c == 45 { // '-'
      1 => parse_sub(left),
      0 => match c == 60 { // '<'
        1 => parse_lt(left),
        0 => match c == 62 { // '>'
          1 => parse_gt(left),
          0 => match c == 61 { // '='
            1 => parse_eq(left),
            0 => left
          }
        }
      }
    }
  }
}

fn parse_expr_cont(left: Expr) {
  let _s = skip_ws()
  return match at_end() {
    1 => left,
    0 => parse_expr_op(left)
  }
}

fn parse_expr() {
  let left = parse_prim()
  return parse_expr_cont(left)
}

// clay_to_ir needs literal Let ids — dispatch 0..3 (thin local band).
fn make_let(id: Int, val: Expr, body: Expr) {
  return match id == 0 {
    1 => Let(0, val, body),
    0 => match id == 1 {
      1 => Let(1, val, body),
      0 => match id == 2 {
        1 => Let(2, val, body),
        0 => Let(3, val, body)
      }
    }
  }
}

fn parse_let_body(id: Int, val: Expr) {
  let body = parse_stmt()
  return make_let(id, val, body)
}

fn parse_let_val(id: Int) {
  let _s1 = skip_ws()
  let _eq = assert_ch6(61) // '='
  let val = parse_expr()
  return parse_let_body(id, val)
}

fn parse_let_named() {
  let name_start = cur()
  let _c = consume_ident()
  let id = binder_add_local(name_start)
  return parse_let_val(id)
}

fn parse_let_legacy() {
  let _a = assert_ch6(118) // 'v'
  let id = parse_int()
  return parse_let_val(id)
}

fn is_legacy_let_v() {
  // Legacy ``let v0`` only — not binder name ``v`` / ``val`` / ``var``.
  return match peek_ch() == 118 {
    1 => is_digit(peek(src_base() + cur(), 8)),
    0 => 0
  }
}

fn parse_let_stmt_et() {
  let _e = assert_ch6(101) // 'e'
  let _t = assert_ch6(116) // 't'
  let _s = skip_ws()
  return match is_legacy_let_v() {
    1 => parse_let_legacy(),
    0 => parse_let_named()
  }
}

fn parse_let_stmt() {
  let _b1 = bump() // 'l'
  return parse_let_stmt_et()
}

fn parse_return_rest2() {
  let _u = assert_ch6(117) // 'u'
  let _r = assert_ch6(114) // 'r'
  let _n = assert_ch6(110) // 'n'
  return parse_expr()
}

fn parse_return_stmt_et() {
  let _e = assert_ch6(101) // 'e'
  let _t = assert_ch6(116) // 't'
  let _s = skip_ws()
  return parse_return_rest2()
}

fn parse_return_stmt() {
  let _r = bump() // 'r'
  return parse_return_stmt_et()
}

fn parse_stmt_dispatch(c: Int) {
  return match c == 108 { // 'l'
    1 => parse_let_stmt(),
    0 => match c == 114 { // 'r'
      1 => parse_return_stmt(),
      0 => parse_expr()
    }
  }
}

fn parse_stmt() {
  let _s = skip_ws()
  return parse_stmt_dispatch(peek_ch())
}

// clay_to_ir needs literal F id/arity — fid 0..3 × arity 0..3.
fn parse_fn_body_open(fid: Int, arity: Int) {
  let _s1 = skip_ws()
  let _lb = assert_ch6(123) // '{'
  return parse_fn_body_stmt(fid, arity)
}

fn parse_fn_body_stmt(fid: Int, arity: Int) {
  let body = parse_stmt()
  return parse_fn_body_close(fid, arity, body)
}

fn parse_fn_body_close(fid: Int, arity: Int, body: Expr) {
  let _s2 = skip_ws()
  let _rb = assert_ch6(125) // '}'
  let _m = fn_max_update(fid)
  return F(fid, arity, body)
}

fn parse_fn_body(fid: Int, arity: Int) {
  return parse_fn_body_open(fid, arity)
}

fn parse_fn_params_rp(fid: Int, arity: Int) {
  let _rp = assert_ch6(41) // ')'
  return parse_fn_body(fid, arity)
}

fn parse_fn_params_more3c(fid: Int) {
  let _s2 = skip_ws()
  return parse_fn_params_rp(fid, 3)
}

fn parse_fn_params_more3b(fid: Int) {
  let _s1 = skip_ws()
  let _a2 = parse_param_ident()
  return parse_fn_params_more3c(fid)
}

fn parse_fn_params_more3(fid: Int) {
  let _comma = assert_ch6(44) // ','
  return parse_fn_params_more3b(fid)
}

fn parse_fn_params_check3(fid: Int) {
  let _s = skip_ws()
  let _c = peek_ch()
  return match _c == 41 { // ')'
    1 => parse_fn_params_rp(fid, 2),
    0 => parse_fn_params_more3(fid)
  }
}

fn parse_fn_params_more2c(fid: Int) {
  let _s2 = skip_ws()
  return parse_fn_params_check3(fid)
}

fn parse_fn_params_more2b(fid: Int) {
  let _s1 = skip_ws()
  let _a1 = parse_param_ident()
  return parse_fn_params_more2c(fid)
}

fn parse_fn_params_more2(fid: Int) {
  let _comma = assert_ch6(44) // ','
  return parse_fn_params_more2b(fid)
}

fn parse_fn_params_check2(fid: Int) {
  let _s = skip_ws()
  let _c = peek_ch()
  return match _c == 41 { // ')'
    1 => parse_fn_params_rp(fid, 1),
    0 => parse_fn_params_more2(fid)
  }
}

fn parse_fn_params_after_a0(fid: Int) {
  let _s2 = skip_ws()
  return parse_fn_params_check2(fid)
}

fn parse_fn_params_nonempty(fid: Int) {
  let _s1 = skip_ws()
  let _a0 = parse_param_ident()
  return parse_fn_params_after_a0(fid)
}

fn parse_fn_params2(fid: Int) {
  let _r = binder_reset()
  let _s = skip_ws()
  let _c = peek_ch()
  return match _c == 41 { // ')'
    1 => parse_fn_body_empty(fid),
    0 => parse_fn_params_nonempty(fid)
  }
}

fn parse_fn_body_empty(fid: Int) {
  let _rp = bump() // ')'
  return parse_fn_body(fid, 0)
}

fn parse_fn_decl_fid() {
  let _f2 = assert_ch6(102) // 'f'
  let fid = parse_int()
  return parse_fn_decl_params(fid)
}

fn parse_fn_decl_params(fid: Int) {
  let _s2 = skip_ws()
  let _lp = assert_ch6(40) // '('
  return parse_fn_params2(fid)
}

fn fn_max_update(fid: Int) {
  let s = scratch()
  let m = peek(s, 136)
  let next = fid + 1
  return match next > m {
    1 => poke(s, 136, next),
    0 => 0
  }
}

fn parse_fn_decl_main4() {
  let _n = assert_ch6(110) // 'n'
  return parse_fn_decl_params(peek(scratch(), 136))
}

fn parse_fn_decl_main3() {
  let _i = assert_ch6(105) // 'i'
  return parse_fn_decl_main4()
}

fn parse_fn_decl_main2() {
  let _a = assert_ch6(97) // 'a'
  return parse_fn_decl_main3()
}

fn parse_fn_decl_main() {
  let _m = bump() // 'm'
  return parse_fn_decl_main2()
}

fn parse_fn_decl() {
  let _f = bump() // 'f'
  let _n = assert_ch6(110) // 'n'
  return parse_fn_decl_after_fn()
}

fn parse_fn_decl_named() {
  let ns = cur()
  let _a = assert(is_ident_start(peek_ch()) == 1, 13)
  let _c = consume_ident()
  let s = scratch()
  let fid = peek(s, 136)
  let _p = poke(s, 136, fid + 1)
  let _r = fn_reg_add_maybe(ns, fid)
  return parse_fn_decl_params(fid)
}

// Exact ``main`` (not mul*/match*/…).
fn is_main_name() {
  return match peek(src_base() + cur(), 8) == 97 {
    1 => match peek(src_base() + cur(), 16) == 105 {
      1 => match peek(src_base() + cur(), 24) == 110 {
        1 => match is_ident_cont(peek(src_base() + cur(), 32)) {
          1 => 0,
          0 => 1
        },
        0 => 0
      },
      0 => 0
    },
    0 => 0
  }
}

// Legacy ``f0``..``f9`` only (not finish/fn_id_is/…).
fn is_legacy_fid_name() {
  return is_digit(peek(src_base() + cur(), 8))
}

fn parse_fn_decl_m_or_named() {
  return match is_main_name() {
    1 => parse_fn_decl_main(),
    0 => parse_fn_decl_named()
  }
}

fn parse_fn_decl_f_or_named() {
  return match is_legacy_fid_name() {
    1 => parse_fn_decl_fid(),
    0 => parse_fn_decl_named()
  }
}

fn parse_fn_decl_after_fn() {
  let _s = skip_ws()
  return match peek_ch() == 109 { // 'm'
    1 => parse_fn_decl_m_or_named(),
    0 => match peek_ch() == 102 { // 'f'
      1 => parse_fn_decl_f_or_named(),
      0 => parse_fn_decl_named()
    }
  }
}

// C1e: skip leading ``type ...`` decls until ``fn`` (crude char scan).
fn skip_until_fn_bump() {
  let _b = bump()
  return skip_until_fn()
}

fn skip_until_fn_at_f() {
  return match peek(src_base() + cur(), 8) == 110 { // 'n' of fn
    1 => match is_ident_cont(peek(src_base() + cur(), 16)) {
      1 => skip_until_fn_bump(),
      0 => 0
    },
    0 => skip_until_fn_bump()
  }
}

fn skip_until_fn() {
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 102 { // 'f'
      1 => skip_until_fn_at_f(),
      0 => skip_until_fn_bump()
    }
  }
}

fn skip_type_decls() {
  let _s = skip_ws()
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 116 { // 't' of type
      1 => skip_until_fn(),
      0 => 0
    }
  }
}

fn parse_fns() {
  let _s = skip_ws()
  let _t = skip_type_decls()
  let _s2 = skip_ws()
  return match at_end() {
    1 => Fnil(),
    0 => match peek_ch() == 125 { // '}'
      1 => Fnil(),
      0 => Fcons(parse_fn_decl(), parse_fns())
    }
  }
}

fn make_m(entry: Int, fns: Fns) {
  return M(entry, fns)
}

fn parse_module_fns(entry_fid: Int) {
  let _c = set_cur(0)
  let fns = parse_fns()
  return make_m(entry_fid, fns)
}

fn parse_module_after_scan(entry_fid: Int) {
  return parse_module_fns(entry_fid)
}

fn parse_module(entry_fid: Int) {
  // C1t: Y scan fills ctor table @2000 + mode@1960; C1s fills fn reg @4600.
  let _z = poke(scratch(), 136, 0)
  let _r = poke(scratch(), 144, 0)
  let _t = scan_ctor_table()
  let _s = scan_fn_registry_maybe()
  return parse_module_after_scan(entry_fid)
}

fn parse_all2(e: Expr) {
  let _s = skip_ws()
  let _a = assert(at_end() == 1, 4)
  return e
}

fn parse_all() {
  let e = parse_stmt()
  return parse_all2(e)
}

fn eval_call2(e: Expr) {
  let a0 = eval_expr(peek(e, 16))
  let a1 = eval_expr(peek(e, 24))
  return a0 + a1
}

fn eval_call3_arg2(a01: Int, e: Expr) {
  let a2 = eval_expr(peek(e, 32))
  return a01 + a2
}

fn eval_call3(e: Expr) {
  let a0 = eval_expr(peek(e, 16))
  let a1 = eval_expr(peek(e, 24))
  return eval_call3_arg2(a0 + a1, e)
}

fn eval_if_then(cond_v: Int, e: Expr) {
  return match cond_v == 0 {
    1 => eval_expr(peek(e, 24)),
    0 => eval_expr(peek(e, 16))
  }
}

fn eval_if(e: Expr) {
  let cond_v = eval_expr(peek(e, 8))
  return eval_if_then(cond_v, e)
}

fn eval_let(e: Expr) {
  return eval_expr(peek(e, 24))
}

fn eval_expr_tag(tag: Int, e: Expr) {
  return match tag == 11 { // Call2
    1 => eval_call2(e),
    0 => match tag == 12 { // Call3
      1 => eval_call3(e),
      0 => match tag == 7 { // If
        1 => eval_if(e),
        0 => match tag == 4 { // Let
          1 => eval_let(e),
          0 => eval_expr_op_simple(e)
        }
      }
    }
  }
}

fn eval_expr_op_simple(e: Expr) {
  return match e {
    Add(l, r) => eval_expr(l) + eval_expr(r),
    Sub(l, r) => eval_expr(l) - eval_expr(r),
    Eq(l, r) => eval_expr(l) == eval_expr(r),
    Lt(l, r) => eval_expr(l) < eval_expr(r),
    Num(v) => v,
    Var(id) => 0,
    Arg(i) => 0,
    Call0(fid) => 42,
    Call1(fid, a0) => eval_expr(a0) + 1,
    Peek(base, off) => eval_expr(base),
    Poke(base, off, val) => eval_expr(val),
    Print(v) => eval_expr(v),
    EncI(op, rd, rs, imm) => eval_expr(imm),
    EncR(op, rd, rs, rt) => op + rd + rs + rt
  }
}

fn eval_expr_op(e: Expr) {
  let tag = peek(e, 0)
  return eval_expr_tag(tag, e)
}

fn eval_expr(e: Expr) {
  let tag = peek(e, 0)
  return match tag == 0 { // Num
    1 => peek(e, 8),
    0 => match tag == 3 { // Var
      1 => match peek(e, 8) == 0 {
        1 => 10,
        0 => 20
      },
      0 => match tag == 8 { // Arg
        1 => match peek(e, 8) == 0 {
          1 => 10,
          0 => 20
        },
        0 => match tag == 9 { // Call0
          1 => 42,
          0 => match tag == 10 { // Call1
            1 => eval_expr(peek(e, 16)) + 1,
            0 => eval_expr_op(e)
          }
        }
      }
    }
  }
}
