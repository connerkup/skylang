// Forge-in-Y thin Z text parser (Z3/Z4/Z5) — declared Z0/Z1b subset only.
// Reads planted ASCII at src_base(); prints sealed Z IR tag words on stdout:
//   magic 12001, n_fns=1, kind=1 (fn), n_params, body_kind
//     body_kind 1 = return a+b (z_subset_add.z)  [Z3]
//     body_kind 2 = region Frame + return 0 (z_subset_region.z)  [Z5]
// Witness path: frozen dump diff — host Lark not required (mirror F11f).
// clay_to_ir-clean: ≤3 locals/params; add-chain constants; recursion (no while).

fn z_assert_ch(ch: Int) {
  let _a = assert(peek_ch() == ch, 40)
  return bump()
}

fn z_skip_ident_cont() {
  return match is_ident_cont(peek_ch()) {
    1 => z_skip_ident_bump(),
    0 => 0
  }
}

fn z_skip_ident_bump() {
  let _b = bump()
  return z_skip_ident_cont()
}

fn z_skip_ident() {
  let _a = assert(is_ident_start(peek_ch()) == 1, 41)
  let _b = bump()
  return z_skip_ident_cont()
}

fn z_skip_dot_ident() {
  let _d = z_assert_ch(46)
  return z_skip_ident()
}

fn z_skip_dotted_ident() {
  let _i = z_skip_ident()
  return match peek_ch() == 46 {
    1 => z_skip_dot_ident(),
    0 => 0
  }
}

fn z_kw_module() {
  let _m = z_assert_ch(109)
  let _o = z_assert_ch(111)
  return z_kw_module_tail()
}

fn z_kw_module_tail() {
  let _d = z_assert_ch(100)
  let _u = z_assert_ch(117)
  let _l = z_assert_ch(108)
  let _e = z_assert_ch(101)
  return 0
}

fn z_kw_pub() {
  let _p = z_assert_ch(112)
  let _u = z_assert_ch(117)
  let _b = z_assert_ch(98)
  return 0
}

fn z_kw_fn() {
  let _f = z_assert_ch(102)
  let _n = z_assert_ch(110)
  return 0
}

fn z_kw_return() {
  let _r = z_assert_ch(114)
  let _e = z_assert_ch(101)
  return z_kw_return_tail()
}

fn z_kw_return_tail() {
  let _t = z_assert_ch(116)
  let _u = z_assert_ch(117)
  let _r2 = z_assert_ch(114)
  let _n = z_assert_ch(110)
  return 0
}

fn z_bump_u64_annot() {
  let _c = z_assert_ch(58)
  let _s = skip_ws()
  return z_bump_u64_tail()
}

fn z_bump_u64_tail() {
  let _u = z_assert_ch(117)
  let _6 = z_assert_ch(54)
  let _4 = z_assert_ch(52)
  return 0
}

fn z_param_scan_comma(n: Int) {
  let _c = z_assert_ch(44)
  return z_param_scan(n)
}

fn z_param_scan_after_ann(n: Int) {
  let _a = z_bump_u64_annot()
  let _s = skip_ws()
  return match peek_ch() == 44 {
    1 => z_param_scan_comma(n + 1),
    0 => z_param_scan(n + 1)
  }
}

fn z_param_scan_bump(n: Int) {
  let _b = bump()
  return z_param_scan(n)
}

fn z_param_scan_step(n: Int) {
  return match peek_ch() == 58 {
    1 => z_param_scan_after_ann(n),
    0 => z_param_scan_bump(n)
  }
}

fn z_param_scan(n: Int) {
  let _s = skip_ws()
  return match peek_ch() == 41 {
    1 => n,
    0 => z_param_scan_step(n)
  }
}

fn z_skip_u64_tail() {
  let _6 = z_assert_ch(54)
  let _4 = z_assert_ch(52)
  return 0
}

fn z_skip_u64_type() {
  let _s = skip_ws()
  let _u = z_assert_ch(117)
  return z_skip_u64_tail()
}

fn z_skip_gt_u64() {
  let _g = z_assert_ch(62)
  return z_skip_u64_type()
}

fn z_skip_arrow() {
  let _s = skip_ws()
  let _a = z_assert_ch(45)
  return z_skip_gt_u64()
}

fn z_skip_fn_close_paren() {
  let _s = skip_ws()
  let _r = z_assert_ch(41)
  return z_skip_arrow()
}

fn z_parse_return_rbrace() {
  let _s = skip_ws()
  let _r = z_assert_ch(125)
  return 0
}

fn z_parse_return_close() {
  let _s = skip_ws()
  let _sc = z_assert_ch(59)
  return z_parse_return_rbrace()
}

fn z_skip_region_let_le() {
  let _l = z_assert_ch(108)
  let _e = z_assert_ch(101)
  return z_skip_region_let_t()
}

fn z_skip_region_let_t() {
  let _t = z_assert_ch(116)
  let _s = skip_ws()
  return z_skip_region_mut()
}

fn z_skip_region_mut() {
  let _m = z_assert_ch(109)
  let _u = z_assert_ch(117)
  return z_skip_region_mut_t()
}

fn z_skip_region_mut_t() {
  let _t = z_assert_ch(116)
  let _s = skip_ws()
  return z_skip_region_ptr()
}

fn z_skip_region_ptr() {
  let _p = z_assert_ch(112)
  let _t = z_assert_ch(116)
  let _r = z_assert_ch(114)
  return z_skip_region_ptr_type()
}

fn z_skip_region_ptr_type() {
  let _c = z_assert_ch(58)
  let _s = skip_ws()
  return z_skip_region_star_u8()
}

fn z_skip_region_star_u8() {
  let _star = z_assert_ch(42)
  let _u = z_assert_ch(117)
  return z_skip_region_u8_eq()
}

fn z_skip_region_u8_eq() {
  let _8 = z_assert_ch(56)
  let _s = skip_ws()
  return z_skip_region_eq_zero()
}

fn z_skip_region_eq_zero() {
  let _eq = z_assert_ch(61)
  let _s = skip_ws()
  return z_skip_region_zero_semi()
}

fn z_skip_region_zero_semi() {
  let _0 = z_assert_ch(48)
  let _sc = z_assert_ch(59)
  return 0
}

fn z_skip_region_let_stmt() {
  return z_skip_region_let_le()
}

fn z_ir_store_base() {
  return 7000
}

fn z_ir_store(off: Int, w: Int) {
  return poke(scratch(), z_ir_store_base() + off, w)
}

fn z_ir_store_mode_on() {
  return poke(scratch(), 7096, 1)
}

fn parse_z_ir_print_emit2(nparams: Int, body_kind: Int) {
  let _k = print(1)
  let _np = print(nparams)
  let _bk = print(body_kind)
  return nparams
}

fn parse_z_ir_print_emit(nparams: Int, body_kind: Int) {
  let _h = print(12001)
  let _n = print(1)
  return parse_z_ir_print_emit2(nparams, body_kind)
}

fn parse_z_ir_store_emit2(nparams: Int, body_kind: Int) {
  let _k = z_ir_store(16, 1)
  let _np = z_ir_store(24, nparams)
  let _bk = z_ir_store(32, body_kind)
  return nparams
}

fn parse_z_ir_store_emit(nparams: Int, body_kind: Int) {
  let _h = z_ir_store(0, 12001)
  let _n = z_ir_store(8, 1)
  return parse_z_ir_store_emit2(nparams, body_kind)
}

fn parse_z_ir_emit(nparams: Int, body_kind: Int) {
  return match peek(scratch(), 7096) == 1 {
    1 => parse_z_ir_store_emit(nparams, body_kind),
    0 => parse_z_ir_print_emit(nparams, body_kind)
  }
}

fn parse_z_ir_add_after_re(nparams: Int) {
  let _t = z_assert_ch(116)
  let _u = z_assert_ch(117)
  return parse_z_ir_add_return(nparams)
}

fn parse_z_ir_add_return(nparams: Int) {
  let _r2 = z_assert_ch(114)
  let _n = z_assert_ch(110)
  let _s = skip_ws()
  return parse_z_ir_add_ab(nparams)
}

fn parse_z_ir_add_ab(nparams: Int) {
  let _a = z_assert_ch(97)
  let _s2 = skip_ws()
  let _p = z_assert_ch(43)
  return parse_z_ir_add_b(nparams)
}

fn parse_z_ir_add_b(nparams: Int) {
  let _s3 = skip_ws()
  let _b = z_assert_ch(98)
  let _c = z_parse_return_close()
  return parse_z_ir_emit(nparams, 1)
}

fn parse_z_ir_region_gion(nparams: Int) {
  let _g = z_assert_ch(103)
  let _i = z_assert_ch(105)
  let _o = z_assert_ch(111)
  return parse_z_ir_region_name(nparams)
}

fn parse_z_ir_region_name(nparams: Int) {
  let _n = z_assert_ch(110)
  let _s = skip_ws()
  let _id = z_skip_ident()
  return parse_z_ir_region_open(nparams)
}

fn parse_z_ir_region_open(nparams: Int) {
  let _s2 = skip_ws()
  let _l = z_assert_ch(123)
  let _s3 = skip_ws()
  return parse_z_ir_region_stmt(nparams)
}

fn parse_z_ir_region_stmt(nparams: Int) {
  let _stmt = z_skip_region_let_stmt()
  let _s4 = skip_ws()
  let _rbrace = z_assert_ch(125)
  return parse_z_ir_region_ret(nparams)
}

fn parse_z_ir_region_ret(nparams: Int) {
  let _s5 = skip_ws()
  let _r = z_assert_ch(114)
  let _e = z_assert_ch(101)
  return parse_z_ir_region_ret_turn(nparams)
}

fn parse_z_ir_region_ret_turn(nparams: Int) {
  let _t = z_assert_ch(116)
  let _u = z_assert_ch(117)
  return parse_z_ir_region_ret_rn(nparams)
}

fn parse_z_ir_region_ret_rn(nparams: Int) {
  let _r2 = z_assert_ch(114)
  let _n2 = z_assert_ch(110)
  let _s6 = skip_ws()
  return parse_z_ir_region_ret0(nparams)
}

fn parse_z_ir_region_ret0(nparams: Int) {
  let _z = z_assert_ch(48)
  let _c = z_parse_return_close()
  return parse_z_ir_emit(nparams, 2)
}

fn parse_z_ir_region_after_re(nparams: Int) {
  return parse_z_ir_region_gion(nparams)
}

fn parse_z_ir_body_after_re(nparams: Int) {
  return match peek_ch() == 116 {
    1 => parse_z_ir_add_after_re(nparams),
    0 => parse_z_ir_region_after_re(nparams)
  }
}

fn parse_z_ir_body_after_brace(nparams: Int) {
  let _s = skip_ws()
  let _r = z_assert_ch(114)
  let _e = z_assert_ch(101)
  return parse_z_ir_body_after_re(nparams)
}

fn parse_z_ir_body(nparams: Int) {
  let _s = skip_ws()
  let _l = z_assert_ch(123)
  return parse_z_ir_body_after_brace(nparams)
}

fn parse_z_ir_after_params(nparams: Int) {
  let _s = skip_ws()
  let _a = z_skip_fn_close_paren()
  return parse_z_ir_body(nparams)
}

fn parse_z_ir_params_scan() {
  let nparams = z_param_scan(0)
  return parse_z_ir_after_params(nparams)
}

fn parse_z_ir_params() {
  let _s = skip_ws()
  let _lp = z_assert_ch(40)
  return parse_z_ir_params_scan()
}

fn parse_z_ir_fn_name() {
  let _s = skip_ws()
  let _fn = z_skip_ident()
  return parse_z_ir_params()
}

fn parse_z_ir_pub_fn2() {
  let _s = skip_ws()
  let _f = z_kw_fn()
  return parse_z_ir_fn_name()
}

fn parse_z_ir_pub_fn() {
  let _s = skip_ws()
  let _p = z_kw_pub()
  return parse_z_ir_pub_fn2()
}

fn parse_z_ir_after_module() {
  let _s = skip_ws()
  let _id = z_skip_dotted_ident()
  return parse_z_ir_pub_fn()
}

fn parse_z_ir() {
  let _s = skip_ws()
  let _m = z_kw_module()
  return parse_z_ir_after_module()
}
