// Floor 11 — Language X parser in Language Y (declared thin subset).
// Host-oracle fingerprint:
//   name_len + 100*n_entity + 1000*n_contract + 10000*n_seam + 100000*n_patch
//   + 1000000*n_stitch + 10000000*n_stream + 100000000*n_invoke
//   + 1000000000*n_surface
// Declared subset (F11a–F11n densify):
//   system Ident { store Ident : Type | stream Ident : Type | entity Ident { field: Type* }
//     | contract Ident(){ onExecute{} }* | seam Ident { onRun{ invoke Ident() }* }*
//     | stitch Ident { Ident() }* | import patch Ident { Ident STRING }*
//     | surface Ident : Ident { }* }
// Structural digest (F11e/h/l/m/n): ordered kind-tag words via scratch+5040.. (mode@6000):
//   1=system+name_len, 2=entity+name_len, 3=contract+name_len, 4=seam+name_len,
//   5=patch+name_len, 6=store+name_len+type_len, 7=field+name_len+type_len,
//   8=stitch+name_len (+ optional 9=stitch_item+name_len),
//   10=stream+name_len+type_len (store-shaped; tag 10 avoids 1–9),
//   11=invoke+name_len (inside seam onRun; tag 11 avoids 1–10),
//   12=surface+name_len+media_len (empty props; tag 12 avoids 1–11).
// Sealed Y IR (F11f): parse_lx_ir prints magic 11011, fingerprint, then structural
//   words — witness path is frozen expected dump; host Lark not required.
// Emit surface (F11g): parse_lx_emit_surface prints magic 11012, n_store, n_entity,
//   then store/entity/field structural words only — thin state-surface stub.
// Clay IR (F11i): parse_lx_clay_ir prints magic 11013 + (20+kind) clay tags + lens.
// TS stitch surface (F11j): parse_lx_ts_stitch_surface prints magic 11014 + stitch slice.
// Counts live at scratch+5000..5024; n_stitch@6016; n_stream@6024; n_invoke@6032;
//   n_surface@6040;
//   struct cursor@5032, buffer@5040..
//   (mode@6000). clay_to_ir-clean: ≤3 locals/params; add-chain muls; recursion (no while).

type LXProg = LXP(fp: Int)

fn lx_mul2(x: Int) {
  return x + x
}

fn lx_mul10(x: Int) {
  let a = lx_mul2(x)
  let b = lx_mul2(a)
  return b + b + a
}

fn lx_mul100(x: Int) {
  let t = lx_mul10(x)
  return lx_mul10(t)
}

fn lx_mul1000(x: Int) {
  let t = lx_mul100(x)
  return lx_mul10(t)
}

fn lx_mul10000(x: Int) {
  let t = lx_mul1000(x)
  return lx_mul10(t)
}

fn lx_mul100000(x: Int) {
  let t = lx_mul10000(x)
  return lx_mul10(t)
}

fn lx_mul1000000(x: Int) {
  let t = lx_mul100000(x)
  return lx_mul10(t)
}

fn lx_mul10000000(x: Int) {
  let t = lx_mul1000000(x)
  return lx_mul10(t)
}

fn lx_mul100000000(x: Int) {
  let t = lx_mul10000000(x)
  return lx_mul10(t)
}

fn lx_mul1000000000(x: Int) {
  let t = lx_mul100000000(x)
  return lx_mul10(t)
}

fn lx_counts_reset() {
  return lx_counts_reset2(scratch())
}

fn lx_counts_reset2(s: Int) {
  let _a = poke(s, 5000, 0)
  let _b = poke(s, 5008, 0)
  return lx_counts_reset3(s)
}

fn lx_counts_reset3(s: Int) {
  let _c = poke(s, 5016, 0)
  let _d = poke(s, 5024, 0)
  return lx_counts_reset4(s)
}

fn lx_counts_reset4(s: Int) {
  let _e = poke(s, 6016, 0)
  return lx_counts_reset5(s)
}

fn lx_counts_reset5(s: Int) {
  let _f = poke(s, 6024, 0)
  return lx_counts_reset6(s)
}

fn lx_counts_reset6(s: Int) {
  let _g = poke(s, 6032, 0)
  return lx_counts_reset7(s)
}

fn lx_counts_reset7(s: Int) {
  let _h = poke(s, 6040, 0)
  return 0
}

fn lx_inc_ent() {
  let s = scratch()
  return poke(s, 5000, peek(s, 5000) + 1)
}

fn lx_inc_con() {
  let s = scratch()
  return poke(s, 5008, peek(s, 5008) + 1)
}

fn lx_inc_seam() {
  let s = scratch()
  return poke(s, 5016, peek(s, 5016) + 1)
}

fn lx_inc_patch() {
  let s = scratch()
  return poke(s, 5024, peek(s, 5024) + 1)
}

fn lx_inc_stitch() {
  let s = scratch()
  return poke(s, 6016, peek(s, 6016) + 1)
}

fn lx_inc_stream() {
  let s = scratch()
  return poke(s, 6024, peek(s, 6024) + 1)
}

fn lx_inc_invoke() {
  let s = scratch()
  return poke(s, 6032, peek(s, 6032) + 1)
}

fn lx_inc_surface() {
  let s = scratch()
  return poke(s, 6040, peek(s, 6040) + 1)
}

fn lx_struct_mode_on() {
  return poke(scratch(), 6000, 1)
}

fn lx_struct_mode_off() {
  return poke(scratch(), 6000, 0)
}

fn lx_struct_reset() {
  let s = scratch()
  let _a = poke(s, 6000, 0)
  let _b = poke(s, 5032, 5040)
  return 0
}

fn lx_struct_push1(w: Int) {
  let s = scratch()
  let off = peek(s, 5032)
  let _a = poke(s, off, w)
  let _b = poke(s, 5032, off + 8)
  return 0
}

fn lx_struct_push(w: Int) {
  return match peek(scratch(), 6000) == 1 {
    1 => lx_struct_push1(w),
    0 => 0
  }
}

fn lx_struct_print_from(off: Int) {
  return match off >= peek(scratch(), 5032) {
    1 => 0,
    0 => lx_struct_print_step(off)
  }
}

fn lx_struct_print_step(off: Int) {
  let w = peek(scratch(), off)
  let _p = print(w)
  return lx_struct_print_from(off + 8)
}

fn lx_fp_tail(nlen: Int, a: Int, b: Int) {
  let s = scratch()
  let c = lx_mul10000(peek(s, 5016))
  let d = lx_mul100000(peek(s, 5024))
  return lx_fp_stitch(nlen + a + b + c + d)
}

fn lx_fp_stitch(base: Int) {
  let s = scratch()
  let e = lx_mul1000000(peek(s, 6016))
  return lx_fp_stream(base + e)
}

fn lx_fp_stream(base: Int) {
  let s = scratch()
  let f = lx_mul10000000(peek(s, 6024))
  return lx_fp_invoke(base + f)
}

fn lx_fp_invoke(base: Int) {
  let s = scratch()
  let g = lx_mul100000000(peek(s, 6032))
  return lx_fp_surface(base + g)
}

fn lx_fp_surface(base: Int) {
  let s = scratch()
  let h = lx_mul1000000000(peek(s, 6040))
  return base + h
}

fn lx_fp(nlen: Int) {
  let s = scratch()
  let a = lx_mul100(peek(s, 5000))
  let b = lx_mul1000(peek(s, 5008))
  return lx_fp_tail(nlen, a, b)
}

fn lx_assert_ch(ch: Int) {
  let _a = assert(peek_ch() == ch, 20)
  return bump()
}

fn lx_expect_ident_start() {
  let _a = assert(is_ident_start(peek_ch()) == 1, 21)
  return 0
}

fn lx_ident_len_cont(n: Int) {
  return match is_ident_cont(peek_ch()) {
    1 => lx_ident_len_bump(n),
    0 => n
  }
}

fn lx_ident_len_bump(n: Int) {
  let _b = bump()
  return lx_ident_len_cont(n + 1)
}

fn lx_parse_ident_len() {
  let _e = lx_expect_ident_start()
  let _b = bump()
  return lx_ident_len_cont(1)
}

fn lx_kw_system() {
  let _s = lx_assert_ch(115)
  let _y = lx_assert_ch(121)
  let _s2 = lx_assert_ch(115)
  let _t = lx_assert_ch(116)
  let _e = lx_assert_ch(101)
  let _m = lx_assert_ch(109)
  return 0
}

fn lx_kw_entity() {
  let _e = lx_assert_ch(101)
  let _n = lx_assert_ch(110)
  let _t = lx_assert_ch(116)
  let _i = lx_assert_ch(105)
  let _t2 = lx_assert_ch(116)
  let _y = lx_assert_ch(121)
  return 0
}

fn lx_kw_store() {
  let _s = lx_assert_ch(115)
  let _t = lx_assert_ch(116)
  let _o = lx_assert_ch(111)
  let _r = lx_assert_ch(114)
  let _e = lx_assert_ch(101)
  return 0
}

fn lx_kw_stream() {
  let _s = lx_assert_ch(115)
  let _t = lx_assert_ch(116)
  let _r = lx_assert_ch(114)
  let _e = lx_assert_ch(101)
  let _a = lx_assert_ch(97)
  let _m = lx_assert_ch(109)
  return 0
}

fn lx_kw_contract() {
  let _c = lx_assert_ch(99)
  let _o = lx_assert_ch(111)
  let _n = lx_assert_ch(110)
  let _t = lx_assert_ch(116)
  let _r = lx_assert_ch(114)
  let _a = lx_assert_ch(97)
  let _c2 = lx_assert_ch(99)
  let _t2 = lx_assert_ch(116)
  return 0
}

fn lx_kw_seam() {
  let _s = lx_assert_ch(115)
  let _e = lx_assert_ch(101)
  let _a = lx_assert_ch(97)
  let _m = lx_assert_ch(109)
  return 0
}

fn lx_kw_import() {
  let _i = lx_assert_ch(105)
  let _m = lx_assert_ch(109)
  let _p = lx_assert_ch(112)
  let _o = lx_assert_ch(111)
  let _r = lx_assert_ch(114)
  let _t = lx_assert_ch(116)
  return 0
}

fn lx_kw_patch() {
  let _p = lx_assert_ch(112)
  let _a = lx_assert_ch(97)
  let _t = lx_assert_ch(116)
  let _c = lx_assert_ch(99)
  let _h = lx_assert_ch(104)
  return 0
}

fn lx_kw_on_execute() {
  let _o = lx_assert_ch(111)
  let _n = lx_assert_ch(110)
  let _e = lx_assert_ch(69)
  let _x = lx_assert_ch(120)
  let _e2 = lx_assert_ch(101)
  let _c = lx_assert_ch(99)
  let _u = lx_assert_ch(117)
  let _t = lx_assert_ch(116)
  let _e3 = lx_assert_ch(101)
  return 0
}

fn lx_kw_on_run() {
  let _o = lx_assert_ch(111)
  let _n = lx_assert_ch(110)
  let _r = lx_assert_ch(82)
  let _u = lx_assert_ch(117)
  let _n2 = lx_assert_ch(110)
  return 0
}

fn lx_kw_stitch() {
  let _s = lx_assert_ch(115)
  let _t = lx_assert_ch(116)
  let _i = lx_assert_ch(105)
  let _t2 = lx_assert_ch(116)
  let _c = lx_assert_ch(99)
  let _h = lx_assert_ch(104)
  return 0
}

fn lx_kw_invoke() {
  let _i = lx_assert_ch(105)
  let _n = lx_assert_ch(110)
  let _v = lx_assert_ch(118)
  let _o = lx_assert_ch(111)
  let _k = lx_assert_ch(107)
  let _e = lx_assert_ch(101)
  return 0
}

fn lx_kw_surface() {
  let _s = lx_assert_ch(115)
  let _u = lx_assert_ch(117)
  let _r = lx_assert_ch(114)
  let _f = lx_assert_ch(102)
  let _a = lx_assert_ch(97)
  let _c = lx_assert_ch(99)
  let _e = lx_assert_ch(101)
  return 0
}

fn lx_skip_braced_body(depth: Int) {
  return match depth == 0 {
    1 => 0,
    0 => match at_end() {
      1 => 0,
      0 => lx_skip_braced_step(depth)
    }
  }
}

fn lx_skip_braced_open(depth: Int) {
  let _b = bump()
  return lx_skip_braced_body(depth + 1)
}

fn lx_skip_braced_close(depth: Int) {
  let _b = bump()
  return lx_skip_braced_body(depth - 1)
}

fn lx_skip_braced_bump(depth: Int) {
  let _b = bump()
  return lx_skip_braced_body(depth)
}

fn lx_skip_braced_step(depth: Int) {
  return match peek_ch() == 123 {
    1 => lx_skip_braced_open(depth),
    0 => match peek_ch() == 125 {
      1 => lx_skip_braced_close(depth),
      0 => lx_skip_braced_bump(depth)
    }
  }
}

fn lx_skip_braced() {
  let _o = lx_assert_ch(123)
  return lx_skip_braced_body(1)
}

fn lx_skip_string_bump() {
  let _b = bump()
  return lx_skip_string_body()
}

fn lx_skip_string_body() {
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 34 {
      1 => bump(),
      0 => lx_skip_string_bump()
    }
  }
}

fn lx_skip_string() {
  let _q = lx_assert_ch(34)
  return lx_skip_string_body()
}

fn lx_parse_entity_field_push(nlen: Int, tlen: Int) {
  let _a = lx_struct_push(7)
  let _b = lx_struct_push(nlen)
  let _c = lx_struct_push(tlen)
  return lx_parse_entity_body()
}

fn lx_parse_entity_field_type(nlen: Int) {
  let _s = skip_ws()
  let tlen = lx_parse_ident_len()
  return lx_parse_entity_field_push(nlen, tlen)
}

fn lx_parse_entity_field_colon(nlen: Int) {
  let _s = skip_ws()
  let _c = lx_assert_ch(58)
  return lx_parse_entity_field_type(nlen)
}

fn lx_parse_entity_field() {
  let nlen = lx_parse_ident_len()
  return lx_parse_entity_field_colon(nlen)
}

fn lx_parse_entity_body() {
  let _s = skip_ws()
  return match peek_ch() == 125 {
    1 => 0,
    0 => lx_parse_entity_field()
  }
}

fn lx_parse_entity_open(nlen: Int) {
  let _a = lx_struct_push(2)
  let _b = lx_struct_push(nlen)
  return lx_parse_entity_body_open()
}

fn lx_parse_entity_body_open() {
  let _s = skip_ws()
  let _o = lx_assert_ch(123)
  return lx_parse_entity_body()
}

fn lx_parse_entity_close() {
  let _s = skip_ws()
  let _c = lx_assert_ch(125)
  let _i = lx_inc_ent()
  return lx_parse_items()
}

fn lx_parse_entity_tail(nlen: Int) {
  let _b = lx_parse_entity_open(nlen)
  return lx_parse_entity_close()
}

fn lx_parse_entity() {
  let _k = lx_kw_entity()
  let _s = skip_ws()
  let nlen = lx_parse_ident_len()
  return lx_parse_entity_tail(nlen)
}

fn lx_parse_store_push(nlen: Int, tlen: Int) {
  let _a = lx_struct_push(6)
  let _b = lx_struct_push(nlen)
  let _c = lx_struct_push(tlen)
  return lx_parse_items()
}

fn lx_parse_store_type(nlen: Int) {
  let _s = skip_ws()
  let tlen = lx_parse_ident_len()
  return lx_parse_store_push(nlen, tlen)
}

fn lx_parse_store_colon(nlen: Int) {
  let _s = skip_ws()
  let _c = lx_assert_ch(58)
  return lx_parse_store_type(nlen)
}

fn lx_parse_store() {
  let _k = lx_kw_store()
  let _s = skip_ws()
  let nlen = lx_parse_ident_len()
  return lx_parse_store_colon(nlen)
}

fn lx_parse_stream_push(nlen: Int, tlen: Int) {
  let _a = lx_struct_push(10)
  let _b = lx_struct_push(nlen)
  let _c = lx_struct_push(tlen)
  return lx_parse_items()
}

fn lx_parse_stream_type(nlen: Int) {
  let _s = skip_ws()
  let tlen = lx_parse_ident_len()
  return lx_parse_stream_push(nlen, tlen)
}

fn lx_parse_stream_colon(nlen: Int) {
  let _s = skip_ws()
  let _c = lx_assert_ch(58)
  return lx_parse_stream_type(nlen)
}

fn lx_parse_stream() {
  let _k = lx_kw_stream()
  let _s = skip_ws()
  let nlen = lx_parse_ident_len()
  let _p = lx_parse_stream_colon(nlen)
  let _i = lx_inc_stream()
  return _p
}

fn lx_parse_surface_body_empty() {
  let _s = skip_ws()
  let _rb = lx_assert_ch(125)
  return 0
}

fn lx_parse_surface_open(nlen: Int, mlen: Int) {
  let _a = lx_struct_push(12)
  let _b = lx_struct_push(nlen)
  let _c = lx_struct_push(mlen)
  let _s = skip_ws()
  let _lb = lx_assert_ch(123)
  return lx_parse_surface_body_empty()
}

fn lx_parse_surface_media(nlen: Int) {
  let _s = skip_ws()
  let mlen = lx_parse_ident_len()
  return lx_parse_surface_open(nlen, mlen)
}

fn lx_parse_surface_colon(nlen: Int) {
  let _s = skip_ws()
  let _c = lx_assert_ch(58)
  return lx_parse_surface_media(nlen)
}

fn lx_parse_surface() {
  let _k = lx_kw_surface()
  let _s = skip_ws()
  let nlen = lx_parse_ident_len()
  let _b = lx_parse_surface_colon(nlen)
  let _i = lx_inc_surface()
  return lx_parse_items()
}

fn lx_parse_contract() {
  let _k = lx_kw_contract()
  let _s = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(3)
  let _b = lx_struct_push(nlen)
  let _s2 = skip_ws()
  let _lp = lx_assert_ch(40)
  let _s3 = skip_ws()
  let _rp = lx_assert_ch(41)
  let _s4 = skip_ws()
  let _lb = lx_assert_ch(123)
  let _s5 = skip_ws()
  let _oe = lx_kw_on_execute()
  let _s6 = skip_ws()
  let _body = lx_skip_braced()
  let _s7 = skip_ws()
  let _rb = lx_assert_ch(125)
  let _i = lx_inc_con()
  return lx_parse_items()
}

fn lx_parse_seam_on_run_body() {
  let _s = skip_ws()
  return match peek_ch() == 125 {
    1 => 0,
    0 => lx_parse_seam_invoke()
  }
}

fn lx_parse_seam_invoke() {
  let _k = lx_kw_invoke()
  let _s = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(11)
  let _b = lx_struct_push(nlen)
  let _s2 = skip_ws()
  let _lp = lx_assert_ch(40)
  let _s3 = skip_ws()
  let _rp = lx_assert_ch(41)
  let _i = lx_inc_invoke()
  return lx_parse_seam_on_run_body()
}

fn lx_parse_seam() {
  let _k = lx_kw_seam()
  let _s = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(4)
  let _b = lx_struct_push(nlen)
  let _s2 = skip_ws()
  let _lb = lx_assert_ch(123)
  let _s3 = skip_ws()
  let _or = lx_kw_on_run()
  let _s4 = skip_ws()
  let _ob = lx_assert_ch(123)
  let _body = lx_parse_seam_on_run_body()
  let _s5 = skip_ws()
  let _crb = lx_assert_ch(125)
  let _s6 = skip_ws()
  let _rb = lx_assert_ch(125)
  let _i = lx_inc_seam()
  return lx_parse_items()
}

fn lx_parse_patch_fabric() {
  let _n = lx_parse_ident_len()
  let _s = skip_ws()
  return lx_skip_string()
}

fn lx_parse_import_patch() {
  let _i = lx_kw_import()
  let _s = skip_ws()
  let _p = lx_kw_patch()
  let _s2 = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(5)
  let _b = lx_struct_push(nlen)
  let _s3 = skip_ws()
  let _lb = lx_assert_ch(123)
  let _s4 = skip_ws()
  let _f = lx_parse_patch_fabric()
  let _s5 = skip_ws()
  let _rb = lx_assert_ch(125)
  let _i2 = lx_inc_patch()
  return lx_parse_items()
}

fn lx_parse_stitch_item() {
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(9)
  let _b = lx_struct_push(nlen)
  let _s = skip_ws()
  let _lp = lx_assert_ch(40)
  let _s2 = skip_ws()
  let _rp = lx_assert_ch(41)
  return lx_parse_stitch_body()
}

fn lx_parse_stitch_body() {
  let _s = skip_ws()
  return match peek_ch() == 125 {
    1 => 0,
    0 => lx_parse_stitch_item()
  }
}

fn lx_parse_stitch() {
  let _k = lx_kw_stitch()
  let _s = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(8)
  let _b = lx_struct_push(nlen)
  let _s2 = skip_ws()
  let _lb = lx_assert_ch(123)
  let _b2 = lx_parse_stitch_body()
  let _s3 = skip_ws()
  let _rb = lx_assert_ch(125)
  let _i = lx_inc_stitch()
  return lx_parse_items()
}

fn lx_peek_ch2() {
  return peek(src_base() + cur() + 8, 0)
}

fn lx_peek_ch3() {
  return peek(src_base() + cur() + 16, 0)
}

fn lx_parse_item_st_dispatch() {
  return match lx_peek_ch3() == 111 {
    1 => lx_parse_store(),
    0 => match lx_peek_ch3() == 114 {
      1 => lx_parse_stream(),
      0 => lx_parse_stitch()
    }
  }
}

fn lx_parse_item_s_dispatch() {
  return match lx_peek_ch2() == 117 {
    1 => lx_parse_surface(),
    0 => match lx_peek_ch2() == 116 {
      1 => lx_parse_item_st_dispatch(),
      0 => lx_parse_seam()
    }
  }
}

fn lx_parse_item_dispatch() {
  return match peek_ch() == 101 {
    1 => lx_parse_entity(),
    0 => match peek_ch() == 99 {
      1 => lx_parse_contract(),
      0 => match peek_ch() == 115 {
        1 => lx_parse_item_s_dispatch(),
        0 => match peek_ch() == 105 {
          1 => lx_parse_import_patch(),
          0 => 0
        }
      }
    }
  }
}

fn lx_parse_items() {
  let _s = skip_ws()
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 125 {
      1 => 0,
      0 => lx_parse_item_dispatch()
    }
  }
}

fn lx_parse_system_body(nlen: Int) {
  let _s = skip_ws()
  let _lb = lx_assert_ch(123)
  let _i = lx_parse_items()
  let _s2 = skip_ws()
  let _rb = lx_assert_ch(125)
  return lx_fp(nlen)
}

fn parse_lx_fingerprint() {
  let _z = lx_counts_reset()
  let _s = skip_ws()
  let _k = lx_kw_system()
  let _s2 = skip_ws()
  let nlen = lx_parse_ident_len()
  return lx_parse_system_body(nlen)
}

fn parse_lx_program() {
  let fp = parse_lx_fingerprint()
  return LXP(fp)
}

fn parse_lx_structural() {
  let _z = lx_counts_reset()
  let _r = lx_struct_reset()
  let _m = lx_struct_mode_on()
  let _s = skip_ws()
  let _k = lx_kw_system()
  let _s2 = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(1)
  let _b = lx_struct_push(nlen)
  let _fp = lx_parse_system_body(nlen)
  let _p = lx_struct_print_from(5040)
  let _off = lx_struct_mode_off()
  return _fp
}

fn parse_lx_ir() {
  let _z = lx_counts_reset()
  let _r = lx_struct_reset()
  let _m = lx_struct_mode_on()
  let _s = skip_ws()
  let _k = lx_kw_system()
  let _s2 = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(1)
  let _b = lx_struct_push(nlen)
  let fp = lx_parse_system_body(nlen)
  let _h = print(11011)
  let _f = print(fp)
  let _p = lx_struct_print_from(5040)
  let _off = lx_struct_mode_off()
  return fp
}

fn lx_emit_surface_print_from(off: Int) {
  return match off >= peek(scratch(), 5032) {
    1 => 0,
    0 => lx_emit_surface_print_step(off)
  }
}

fn lx_emit_surface_print_store(off: Int) {
  let s = scratch()
  let _p1 = print(peek(s, off))
  let _p2 = print(peek(s, off + 8))
  let _p3 = print(peek(s, off + 16))
  return lx_emit_surface_print_from(off + 24)
}

fn lx_emit_surface_print_entity(off: Int) {
  let s = scratch()
  let _p1 = print(peek(s, off))
  let _p2 = print(peek(s, off + 8))
  return lx_emit_surface_print_from(off + 16)
}

fn lx_emit_surface_print_field(off: Int) {
  let s = scratch()
  let _p1 = print(peek(s, off))
  let _p2 = print(peek(s, off + 8))
  let _p3 = print(peek(s, off + 16))
  return lx_emit_surface_print_from(off + 24)
}

fn lx_emit_surface_skip(off: Int) {
  let k = peek(scratch(), off)
  return match k == 6 {
    1 => lx_emit_surface_print_from(off + 24),
    0 => match k == 10 {
      1 => lx_emit_surface_print_from(off + 24),
      0 => match k == 7 {
        1 => lx_emit_surface_print_from(off + 24),
        0 => match k == 9 {
          1 => lx_emit_surface_print_from(off + 16),
          0 => lx_emit_surface_print_from(off + 16)
        }
      }
    }
  }
}

fn lx_emit_surface_print_step(off: Int) {
  let k = peek(scratch(), off)
  return match k == 6 {
    1 => lx_emit_surface_print_store(off),
    0 => match k == 2 {
      1 => lx_emit_surface_print_entity(off),
      0 => match k == 7 {
        1 => lx_emit_surface_print_field(off),
        0 => lx_emit_surface_skip(off)
      }
    }
  }
}

fn lx_emit_surface_count_from(off: Int, ns: Int) {
  return match off >= peek(scratch(), 5032) {
    1 => ns,
    0 => lx_emit_surface_count_step(off, ns)
  }
}

fn lx_emit_surface_count_step(off: Int, ns: Int) {
  let k = peek(scratch(), off)
  return match k == 6 {
    1 => lx_emit_surface_count_from(off + 24, ns + 1),
    0 => match k == 10 {
      1 => lx_emit_surface_count_from(off + 24, ns),
      0 => match k == 7 {
        1 => lx_emit_surface_count_from(off + 24, ns),
        0 => match k == 9 {
          1 => lx_emit_surface_count_from(off + 16, ns),
          0 => lx_emit_surface_count_from(off + 16, ns)
        }
      }
    }
  }
}

fn parse_lx_emit_surface() {
  let _z = lx_counts_reset()
  let _r = lx_struct_reset()
  let _m = lx_struct_mode_on()
  let _s = skip_ws()
  let _k = lx_kw_system()
  let _s2 = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(1)
  let _b = lx_struct_push(nlen)
  let fp = lx_parse_system_body(nlen)
  let ns = lx_emit_surface_count_from(5040, 0)
  let _h = print(11012)
  let _ns = print(ns)
  let _ne = print(peek(scratch(), 5000))
  let _p = lx_emit_surface_print_from(5040)
  let _off = lx_struct_mode_off()
  return fp
}

fn lx_clay_print_from(off: Int) {
  return match off >= peek(scratch(), 5032) {
    1 => 0,
    0 => lx_clay_print_step(off)
  }
}

fn lx_clay_print_store(off: Int) {
  let s = scratch()
  let _t = print(26)
  let _p1 = print(peek(s, off + 8))
  let _p2 = print(peek(s, off + 16))
  return lx_clay_print_from(off + 24)
}

fn lx_clay_print_stream(off: Int) {
  let s = scratch()
  let _t = print(30)
  let _p1 = print(peek(s, off + 8))
  let _p2 = print(peek(s, off + 16))
  return lx_clay_print_from(off + 24)
}

fn lx_clay_print_field(off: Int) {
  let s = scratch()
  let _t = print(27)
  let _p1 = print(peek(s, off + 8))
  let _p2 = print(peek(s, off + 16))
  return lx_clay_print_from(off + 24)
}

fn lx_clay_print_pair(off: Int, tag: Int) {
  let s = scratch()
  let _t = print(tag)
  let _p1 = print(peek(s, off + 8))
  return lx_clay_print_from(off + 16)
}

fn lx_clay_print_step(off: Int) {
  let k = peek(scratch(), off)
  return match k == 6 {
    1 => lx_clay_print_store(off),
    0 => match k == 10 {
      1 => lx_clay_print_stream(off),
      0 => match k == 7 {
        1 => lx_clay_print_field(off),
        0 => lx_clay_print_pair(off, k + 20)
      }
    }
  }
}

fn parse_lx_clay_ir() {
  let _z = lx_counts_reset()
  let _r = lx_struct_reset()
  let _m = lx_struct_mode_on()
  let _s = skip_ws()
  let _k = lx_kw_system()
  let _s2 = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(1)
  let _b = lx_struct_push(nlen)
  let fp = lx_parse_system_body(nlen)
  let _h = print(11013)
  let _f = print(fp)
  let _p = lx_clay_print_from(5040)
  let _off = lx_struct_mode_off()
  return fp
}

fn lx_ts_stitch_print_from(off: Int) {
  return match off >= peek(scratch(), 5032) {
    1 => 0,
    0 => lx_ts_stitch_print_step(off)
  }
}

fn lx_ts_stitch_print_step(off: Int) {
  let k = peek(scratch(), off)
  return match k == 8 {
    1 => lx_ts_stitch_print_stitch(off),
    0 => match k == 9 {
      1 => lx_ts_stitch_print_item(off),
      0 => match k == 6 {
        1 => lx_ts_stitch_print_from(off + 24),
        0 => match k == 10 {
          1 => lx_ts_stitch_print_from(off + 24),
          0 => match k == 7 {
            1 => lx_ts_stitch_print_from(off + 24),
            0 => lx_ts_stitch_print_from(off + 16)
          }
        }
      }
    }
  }
}

fn lx_ts_stitch_print_stitch(off: Int) {
  let s = scratch()
  let _p1 = print(peek(s, off))
  let _p2 = print(peek(s, off + 8))
  return lx_ts_stitch_print_from(off + 16)
}

fn lx_ts_stitch_print_item(off: Int) {
  let s = scratch()
  let _p1 = print(peek(s, off))
  let _p2 = print(peek(s, off + 8))
  return lx_ts_stitch_print_from(off + 16)
}

fn lx_ts_stitch_count_from(off: Int, ns: Int) {
  return match off >= peek(scratch(), 5032) {
    1 => ns,
    0 => lx_ts_stitch_count_step(off, ns)
  }
}

fn lx_ts_stitch_count_step(off: Int, ns: Int) {
  let k = peek(scratch(), off)
  return match k == 8 {
    1 => lx_ts_stitch_count_from(off + 16, ns + 1),
    0 => match k == 9 {
      1 => lx_ts_stitch_count_from(off + 16, ns),
      0 => match k == 6 {
        1 => lx_ts_stitch_count_from(off + 24, ns),
        0 => match k == 10 {
          1 => lx_ts_stitch_count_from(off + 24, ns),
          0 => match k == 7 {
            1 => lx_ts_stitch_count_from(off + 24, ns),
            0 => lx_ts_stitch_count_from(off + 16, ns)
          }
        }
      }
    }
  }
}

fn parse_lx_ts_stitch_surface() {
  let _z = lx_counts_reset()
  let _r = lx_struct_reset()
  let _m = lx_struct_mode_on()
  let _s = skip_ws()
  let _k = lx_kw_system()
  let _s2 = skip_ws()
  let nlen = lx_parse_ident_len()
  let _a = lx_struct_push(1)
  let _b = lx_struct_push(nlen)
  let fp = lx_parse_system_body(nlen)
  let ns = lx_ts_stitch_count_from(5040, 0)
  let _h = print(11014)
  let _ns = print(ns)
  let _p = lx_ts_stitch_print_from(5040)
  let _off = lx_struct_mode_off()
  return fp
}
