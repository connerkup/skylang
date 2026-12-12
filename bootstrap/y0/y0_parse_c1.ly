// C1 module-only parser helpers (concatenated by host for closed-loop module driver).
// clay_to_ir-clean: no `*` / `/` — scale via add-chains (≤3 locals).

fn mul2(x: Int) {
  return x + x
}

fn mul4(x: Int) {
  let t = mul2(x)
  return mul2(t)
}

fn mul8(x: Int) {
  let t = mul4(x)
  return mul2(t)
}

fn mul16(x: Int) {
  let t = mul8(x)
  return mul2(t)
}

fn mul24(x: Int) {
  let a = mul16(x)
  let b = mul8(x)
  return a + b
}

fn mul32(x: Int) {
  let t = mul16(x)
  return mul2(t)
}

fn y0cg_mode() {
  // Aligned host-planted flag (scratch+1960). Not 140 — that overlaps fid@136.
  return peek(scratch(), 1960)
}

fn fn_reg_add_maybe(name_start: Int, fid: Int) {
  // In y0cg mode scan_fn_registry() already filled scratch@4600; skip decl-order
  // writes so they cannot stomp ctor plants @2000 or the scanned fn table.
  return match y0cg_mode() == 1 {
    1 => 0,
    0 => fn_reg_add(name_start, fid)
  }
}

// C1s: Y pre-scan of planted subject → same layout as former host plant_y0cg_fn_registry.

fn is_fn_kw_boundary() {
  return match cur() == 0 {
    1 => 1,
    0 => match is_ident_cont(peek(src_base() + cur() - 8, 0)) {
      1 => 0,
      0 => 1
    }
  }
}

fn is_fn_kw() {
  return match peek_ch() == 102 {
    1 => match peek(src_base() + cur(), 8) == 110 {
      1 => match is_ident_cont(peek(src_base() + cur(), 16)) {
        1 => 0,
        0 => is_fn_kw_boundary()
      },
      0 => 0
    },
    0 => 0
  }
}

fn scan_fn_reg_store_tail(base: Int, name_len: Int, fid: Int) {
  let _p1 = poke(base, 8, name_len)
  let _p2 = poke(base, 16, fid)
  return 0
}

fn scan_fn_reg_store(name_start: Int, name_len: Int, fid: Int) {
  let base = fn_reg_planted_entry(fid)
  let _p0 = poke(base, 0, name_start)
  return scan_fn_reg_store_tail(base, name_len, fid)
}

fn scan_fn_reg_put(name_start: Int, name_len: Int, fid: Int) {
  let _a = assert(fid < 240, 14)
  let _e = scan_fn_reg_store(name_start, name_len, fid)
  let _n = poke(scratch(), 4600, fid + 1)
  return 0
}

fn scan_fn_reg_take2(name_start: Int) {
  let _c = consume_ident()
  let name_len = cur() - name_start
  let fid = fn_reg_planted_count()
  return scan_fn_reg_put(name_start, name_len, fid)
}

fn scan_fn_reg_take() {
  let _f = bump()
  let _n = bump()
  let _s = skip_ws()
  let name_start = cur()
  return scan_fn_reg_take2(name_start)
}

// Skip to after EOL (does not recurse into the scanner — bounds stack).
fn scan_fn_reg_skip_line_bump() {
  let _b = bump()
  return scan_fn_reg_skip_line_only()
}

fn scan_fn_reg_skip_line_only() {
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 10 {
      1 => bump(),
      0 => scan_fn_reg_skip_line_bump()
    }
  }
}

// Process up to n lines per call so full-file scan cannot smash the VM stack
// into scratch (which was corrupting src_end).
fn scan_fn_registry_fuel_take(n: Int) {
  let _t = scan_fn_reg_take()
  return scan_fn_registry_fuel(n - 1)
}

fn scan_fn_registry_fuel_skip(n: Int) {
  let _k = scan_fn_reg_skip_line_only()
  return scan_fn_registry_fuel(n - 1)
}

fn scan_fn_registry_fuel_body(n: Int) {
  let _s = skip_ws()
  return match at_end() {
    1 => 0,
    0 => match is_fn_kw() {
      1 => scan_fn_registry_fuel_take(n),
      0 => scan_fn_registry_fuel_skip(n)
    }
  }
}

fn scan_fn_registry_fuel(n: Int) {
  return match n == 0 {
    1 => 0,
    0 => match at_end() {
      1 => 0,
      0 => scan_fn_registry_fuel_body(n)
    }
  }
}

fn scan_fn_registry_continue() {
  let _f = scan_fn_registry_fuel(32)
  return match at_end() {
    1 => 0,
    0 => scan_fn_registry_continue()
  }
}

fn scan_fn_registry() {
  let _z = poke(scratch(), 4600, 0)
  let _c = set_cur(0)
  return scan_fn_registry_continue()
}

fn scan_fn_registry_maybe() {
  return match y0cg_mode() == 1 {
    1 => scan_fn_registry(),
    0 => 0
  }
}

// C1t: Y pre-scan of type Expr variants → same layout as former plant_y0cg_ctor_table.
// Dual-surface gate: both `| HNum(` and `| Num(` (C1m1 H*-only must not enable mode).
// Scratch 1976/1984 hold dual-detect flags (below mode@1960; above table@2000).

fn scan_ctor_is_pipe_hnum() {
  // `| HNum(` — cur at '|'
  return match peek_ch() == 124 {
    1 => match peek(src_base() + cur(), 8) == 32 {
      1 => match peek(src_base() + cur(), 16) == 72 {
        1 => match peek(src_base() + cur(), 24) == 78 {
          1 => match peek(src_base() + cur(), 32) == 117 {
            1 => match peek(src_base() + cur(), 40) == 109 {
              1 => match peek(src_base() + cur(), 48) == 40 {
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
      },
      0 => 0
    },
    0 => 0
  }
}

fn scan_ctor_is_pipe_num() {
  // `| Num(` — N immediately after `| ` (not HNum/HHNum).
  return match peek_ch() == 124 {
    1 => match peek(src_base() + cur(), 8) == 32 {
      1 => match peek(src_base() + cur(), 16) == 78 {
        1 => match peek(src_base() + cur(), 24) == 117 {
          1 => match peek(src_base() + cur(), 32) == 109 {
            1 => match peek(src_base() + cur(), 40) == 40 {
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
    },
    0 => 0
  }
}

fn scan_ctor_dual_mark_hnum() {
  let _p = poke(scratch(), 1976, 1)
  let _b = bump()
  return 0
}

fn scan_ctor_dual_mark_num() {
  let _p = poke(scratch(), 1984, 1)
  let _b = bump()
  return 0
}

fn scan_ctor_dual_fuel_body(n: Int) {
  return match scan_ctor_is_pipe_hnum() {
    1 => scan_ctor_dual_fuel_after_hnum(n),
    0 => match scan_ctor_is_pipe_num() {
      1 => scan_ctor_dual_fuel_after_num(n),
      0 => scan_ctor_dual_fuel_after_bump(n)
    }
  }
}

fn scan_ctor_dual_fuel_after_hnum(n: Int) {
  let _m = scan_ctor_dual_mark_hnum()
  return scan_ctor_dual_fuel(n - 1)
}

fn scan_ctor_dual_fuel_after_num(n: Int) {
  let _m = scan_ctor_dual_mark_num()
  return scan_ctor_dual_fuel(n - 1)
}

fn scan_ctor_dual_fuel_after_bump(n: Int) {
  let _b = bump()
  return scan_ctor_dual_fuel(n - 1)
}

fn scan_ctor_dual_fuel(n: Int) {
  return match n == 0 {
    1 => 0,
    0 => match at_end() {
      1 => 0,
      0 => match peek(scratch(), 1976) == 1 {
        1 => match peek(scratch(), 1984) == 1 {
          1 => 1,
          0 => scan_ctor_dual_fuel_body(n)
        },
        0 => scan_ctor_dual_fuel_body(n)
      }
    }
  }
}

fn scan_ctor_dual_continue() {
  let r = scan_ctor_dual_fuel(4096)
  return match r == 1 {
    1 => 1,
    0 => match at_end() {
      1 => match peek(scratch(), 1976) == 1 {
        1 => peek(scratch(), 1984),
        0 => 0
      },
      0 => scan_ctor_dual_continue()
    }
  }
}

fn scan_ctor_detect_dual() {
  let _a = poke(scratch(), 1976, 0)
  let _b = poke(scratch(), 1984, 0)
  let _c = set_cur(0)
  return scan_ctor_dual_continue()
}

fn scan_ctor_store_tail(base: Int, name_len: Int, tag: Int, nf: Int) {
  let _p1 = poke(base, 8, name_len)
  let _p2 = poke(base, 16, tag)
  let _p3 = poke(base, 24, nf)
  return 0
}

fn scan_ctor_store(name_start: Int, name_len: Int, tag: Int, nf: Int) {
  let base = y0cg_table_entry(tag)
  let _p0 = poke(base, 0, name_start)
  return scan_ctor_store_tail(base, name_len, tag, nf)
}

fn scan_ctor_put(name_start: Int, name_len: Int, nf: Int) {
  let tag = peek(scratch(), 2000)
  let _a = assert(tag < 240, 14)
  let _e = scan_ctor_store(name_start, name_len, tag, nf)
  let _n = poke(scratch(), 2000, tag + 1)
  return 0
}

fn scan_ctor_skip_field_bump() {
  let _b = bump()
  return scan_ctor_skip_field()
}

fn scan_ctor_skip_field() {
  // Skip one field body until ',' or ')'.
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 44 {
      1 => 0,
      0 => match peek_ch() == 41 {
        1 => 0,
        0 => scan_ctor_skip_field_bump()
      }
    }
  }
}

fn scan_ctor_fields_close(n: Int) {
  let _b = bump()
  return n
}

fn scan_ctor_fields_more(n: Int) {
  let _c = assert_ch6(44)
  let _s = skip_ws()
  let _k = scan_ctor_skip_field()
  return scan_ctor_fields_after(n + 1)
}

fn scan_ctor_fields_after(n: Int) {
  let _s = skip_ws()
  return match peek_ch() == 41 {
    1 => scan_ctor_fields_close(n),
    0 => scan_ctor_fields_more(n)
  }
}

fn scan_ctor_fields_nonempty() {
  let _k = scan_ctor_skip_field()
  return scan_ctor_fields_after(1)
}

fn scan_ctor_fields_body() {
  // cur just after '('
  let _s = skip_ws()
  return match peek_ch() == 41 {
    1 => scan_ctor_fields_close(0),
    0 => scan_ctor_fields_nonempty()
  }
}

fn scan_ctor_count_fields() {
  let _lp = assert_ch6(40)
  return scan_ctor_fields_body()
}

fn scan_ctor_take_variant2(name_start: Int) {
  let _c = consume_ident()
  let name_len = cur() - name_start
  let _s = skip_ws()
  let nf = scan_ctor_count_fields()
  return scan_ctor_put(name_start, name_len, nf)
}

fn scan_ctor_take_variant() {
  let _p = bump()
  let _s = skip_ws()
  let name_start = cur()
  return scan_ctor_take_variant2(name_start)
}

fn scan_ctor_is_type_kw() {
  return match peek_ch() == 116 {
    1 => match peek(src_base() + cur(), 8) == 121 {
      1 => match peek(src_base() + cur(), 16) == 112 {
        1 => match peek(src_base() + cur(), 24) == 101 {
          1 => match is_ident_cont(peek(src_base() + cur(), 32)) {
            1 => 0,
            0 => 1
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

fn scan_ctor_is_type_expr() {
  return match scan_ctor_is_type_kw() {
    1 => match peek(src_base() + cur(), 40) == 69 {
      1 => match peek(src_base() + cur(), 48) == 120 {
        1 => match peek(src_base() + cur(), 56) == 112 {
          1 => match peek(src_base() + cur(), 64) == 114 {
            1 => match is_ident_cont(peek(src_base() + cur(), 72)) {
              1 => 0,
              0 => 1
            },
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

fn scan_ctor_skip_to_eq_bump() {
  let _b = bump()
  return scan_ctor_skip_to_eq()
}

fn scan_ctor_skip_to_eq() {
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 61 {
      1 => bump(),
      0 => scan_ctor_skip_to_eq_bump()
    }
  }
}

fn scan_ctor_find_expr_bump() {
  let _b = bump()
  return scan_ctor_find_expr()
}

fn scan_ctor_find_expr() {
  return match at_end() {
    1 => 0,
    0 => match scan_ctor_is_type_expr() {
      1 => scan_ctor_skip_to_eq(),
      0 => scan_ctor_find_expr_bump()
    }
  }
}

fn scan_ctor_variants_fuel_take(n: Int) {
  let _t = scan_ctor_take_variant()
  return scan_ctor_variants_fuel(n - 1)
}

fn scan_ctor_variants_fuel_skip(n: Int) {
  let _k = scan_fn_reg_skip_line_only()
  return scan_ctor_variants_fuel(n - 1)
}

fn scan_ctor_variants_fuel_stop(n: Int) {
  return 0
}

fn scan_ctor_variants_fuel_body(n: Int) {
  let _s = skip_ws()
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 124 {
      1 => scan_ctor_variants_fuel_take(n),
      0 => match scan_ctor_is_type_kw() {
        1 => scan_ctor_variants_fuel_stop(n),
        0 => match is_fn_kw() {
          1 => scan_ctor_variants_fuel_stop(n),
          0 => scan_ctor_variants_fuel_skip(n)
        }
      }
    }
  }
}

fn scan_ctor_variants_fuel(n: Int) {
  return match n == 0 {
    1 => 0,
    0 => match at_end() {
      1 => 0,
      0 => scan_ctor_variants_fuel_body(n)
    }
  }
}

fn scan_ctor_variants_continue() {
  let _f = scan_ctor_variants_fuel(32)
  return match at_end() {
    1 => 0,
    0 => match peek_ch() == 124 {
      1 => scan_ctor_variants_continue(),
      0 => match scan_ctor_is_type_kw() {
        1 => 0,
        0 => match is_fn_kw() {
          1 => 0,
          0 => scan_ctor_variants_continue()
        }
      }
    }
  }
}

fn scan_ctor_fill_expr() {
  let _c = set_cur(0)
  let _f = scan_ctor_find_expr()
  return scan_ctor_variants_continue()
}

fn scan_ctor_table_enable() {
  let _m = poke(scratch(), 1960, 1)
  let _z = poke(scratch(), 2000, 0)
  return scan_ctor_fill_expr()
}

fn scan_ctor_table() {
  // Clear mode + count; enable only on dual-surface subjects.
  let _m = poke(scratch(), 1960, 0)
  let _z = poke(scratch(), 2000, 0)
  let d = scan_ctor_detect_dual()
  return match d == 1 {
    1 => scan_ctor_table_enable(),
    0 => 0
  }
}

fn y0cg_table_entry(i: Int) {
  let t = mul32(i)
  return scratch() + 2008 + t
}

fn y0cg_expr_tag_scan(ns: Int, i: Int) {
  let n = peek(scratch(), 2000)
  return match i == n {
    1 => 99,
    0 => y0cg_expr_tag_at(ns, i)
  }
}

fn y0cg_expr_tag_at(ns: Int, i: Int) {
  let tb = y0cg_table_entry(i)
  let stored = peek(tb, 0)
  let len = peek(tb, 8)
  return match ident_eq_stored(ns, stored, len) {
    1 => peek(tb, 16),
    0 => y0cg_expr_tag_scan(ns, i + 1)
  }
}

fn y0cg_expr_tag(ns: Int) {
  return y0cg_expr_tag_scan(ns, 0)
}

fn y0cg_expr_nfields_scan(tag: Int, i: Int) {
  let n = peek(scratch(), 2000)
  return match i == n {
    1 => 0,
    0 => y0cg_expr_nfields_at(tag, i)
  }
}

fn y0cg_expr_nfields_at(tag: Int, i: Int) {
  let tb = y0cg_table_entry(i)
  return match peek(tb, 16) == tag {
    1 => peek(tb, 24),
    0 => y0cg_expr_nfields_scan(tag, i + 1)
  }
}

fn y0cg_expr_nfields(tag: Int) {
  return y0cg_expr_nfields_scan(tag, 0)
}

fn fn_reg_entry(n: Int) {
  let t = mul24(n)
  return 152 + t
}

fn fn_reg_add(name_start: Int, fid: Int) {
  let s = scratch()
  let n = peek(s, 144)
  let _a = assert(n < 240, 14)
  let base = fn_reg_entry(n)
  let _p0 = poke(s, base, name_start)
  let _p1 = poke(s, base + 8, cur() - name_start)
  let _p2 = poke(s, base + 16, fid)
  let _n = poke(s, 144, n + 1)
  return 0
}

fn fn_reg_planted_count() {
  return peek(scratch(), 4600)
}

fn fn_reg_planted_entry(i: Int) {
  let t = mul24(i)
  return scratch() + 4608 + t
}

fn fn_reg_planted_try_at(name_start: Int, i: Int) {
  let base = fn_reg_planted_entry(i)
  let stored = peek(base, 0)
  let len = peek(base, 8)
  return match ident_eq_stored(name_start, stored, len) {
    1 => peek(base, 16),
    0 => fn_reg_planted_try_scan(name_start, i + 1)
  }
}

fn fn_reg_planted_try_scan(name_start: Int, i: Int) {
  let n = fn_reg_planted_count()
  return match i == n {
    1 => 9999,
    0 => fn_reg_planted_try_at(name_start, i)
  }
}

fn fn_reg_try_at(name_start: Int, i: Int) {
  let s = scratch()
  let base = fn_reg_entry(i)
  return match ident_eq_stored(name_start, peek(s, base), peek(s, base + 8)) {
    1 => peek(s, base + 16),
    0 => fn_reg_try_scan(name_start, i + 1)
  }
}

fn fn_reg_try_scan(name_start: Int, i: Int) {
  let n = peek(scratch(), 144)
  return match i == n {
    1 => 9999,
    0 => fn_reg_try_at(name_start, i)
  }
}

fn fn_reg_try_lookup(name_start: Int) {
  return match y0cg_mode() == 1 {
    1 => fn_reg_planted_try_scan(name_start, 0),
    0 => fn_reg_try_scan(name_start, 0)
  }
}

fn fn_reg_planted_scan(name_start: Int, i: Int) {
  let n = fn_reg_planted_count()
  return match i == n {
    1 => parse_ident_fail(),
    0 => fn_reg_planted_at(name_start, i)
  }
}

fn fn_reg_planted_at(name_start: Int, i: Int) {
  let base = fn_reg_planted_entry(i)
  let stored = peek(base, 0)
  let len = peek(base, 8)
  return match ident_eq_stored(name_start, stored, len) {
    1 => peek(base, 16),
    0 => fn_reg_planted_scan(name_start, i + 1)
  }
}

fn fn_reg_planted_lookup(name_start: Int) {
  return fn_reg_planted_scan(name_start, 0)
}

fn fn_reg_scan(name_start: Int, i: Int) {
  let n = peek(scratch(), 144)
  return match i == n {
    1 => parse_ident_fail(),
    0 => fn_reg_at(name_start, i)
  }
}

fn fn_reg_at(name_start: Int, i: Int) {
  let s = scratch()
  let base = fn_reg_entry(i)
  return match ident_eq_stored(name_start, peek(s, base), peek(s, base + 8)) {
    1 => peek(s, base + 16),
    0 => fn_reg_scan(name_start, i + 1)
  }
}

fn fn_reg_lookup(name_start: Int) {
  return match y0cg_mode() == 1 {
    1 => fn_reg_planted_lookup(name_start),
    0 => fn_reg_scan(name_start, 0)
  }
}

fn parse_fn_reg_call(name_start: Int) {
  let fid = fn_reg_lookup(name_start)
  return parse_f_call(fid)
}

fn parse_fn_reg_call_soft(name_start: Int) {
  let fid = fn_reg_try_lookup(name_start)
  return match fid == 9999 {
    1 => binder_lookup(name_start),
    0 => parse_f_call(fid)
  }
}

fn parse_ident_paren(name_start: Int) {
  return match y0cg_mode() == 1 {
    1 => parse_fn_reg_call(name_start),
    0 => parse_fn_reg_call_soft(name_start)
  }
}

fn parse_ident_after_consume(name_start: Int) {
  return match y0cg_mode() == 1 {
    1 => parse_ident_call_check(name_start),
    0 => match peek(scratch(), 144) == 0 {
      1 => binder_lookup(name_start),
      0 => parse_ident_call_check(name_start)
    }
  }
}

fn parse_ident_binder_at(name_start: Int, id_end: Int) {
  // Rewind so ident_eq_stored length is name-only (not ws eaten before non-'(').
  let _c = set_cur(id_end)
  return binder_lookup(name_start)
}

fn parse_ident_paren_at(name_start: Int, id_end: Int) {
  // Rewind for fn-reg name length; parse_f_call skip_ws back to '('.
  let _c = set_cur(id_end)
  return parse_ident_paren(name_start)
}

fn parse_ident_call_check2(name_start: Int, id_end: Int) {
  let _s = skip_ws()
  return match peek_ch() == 40 {
    1 => parse_ident_paren_at(name_start, id_end),
    0 => parse_ident_binder_at(name_start, id_end)
  }
}

fn parse_ident_call_check(name_start: Int) {
  // Capture ident end before skip_ws — y0cg `match e {` has space before '{'.
  let id_end = cur()
  return parse_ident_call_check2(name_start, id_end)
}

fn parse_c_call() {
  // Dual-surface C(fns, base) → Call2(native_c, …) — fid 233 in y0_codegen.ly.
  // Not HC(…); clay_to_ir uses native_c for bit-match (see CLOSED_LOOP_C1.md).
  let _s = skip_ws()
  let _lp = assert_ch6(40)
  let fns = parse_expr()
  let _c = assert_ch6(44)
  let base = parse_expr()
  let _s2 = skip_ws()
  let _rp = assert_ch6(41)
  return Call2(233, fns, base)
}

fn parse_c_dispatch() {
  let name_start = cur()
  let _b = bump()
  return match peek_ch() == 40 {
    1 => parse_c_call(),
    0 => parse_ident_ref_from(name_start)
  }
}

fn parse_match_y0cg_body2(base: Expr, ns: Int) {
  let la = cur() - ns
  return match la == 8 {
    1 => parse_match_y0cg_short(base, ns),
    0 => parse_match_y0cg_expr(base, ns)
  }
}

fn parse_match_short_else(base: Expr, ns: Int) {
  // Unknown 1-char ctor: y0cg table when planted; else dual/H* (fail-closed).
  return match y0cg_mode() == 1 {
    1 => parse_match_y0cg_expr(base, ns),
    0 => parse_match_adt_arm_body2(base, ns)
  }
}

fn parse_match_y0cg_short(base: Expr, ns: Int) {
  // C1q: hardwired Fn/Ctx/Prog — F@0/3, C@0/2, P@0/1, M@1/2 (per-ADT tags).
  let c0 = peek(src_base() + ns, 0)
  return match c0 == 70 {
    1 => parse_match_dual_arm_body(base, 0, 3),
    0 => match c0 == 67 {
      1 => parse_match_dual_arm_body(base, 0, 2),
      0 => match c0 == 80 {
        1 => parse_match_dual_arm_body(base, 0, 1),
        0 => match c0 == 77 {
          1 => parse_match_dual_arm_body(base, 1, 2),
          0 => parse_match_short_else(base, ns)
        }
      }
    }
  }
}

fn parse_match_y0cg_expr(base: Expr, ns: Int) {
  let tag = y0cg_expr_tag(ns)
  let _b = assert(tag != 99, 12)
  let nf = y0cg_expr_nfields(tag)
  return parse_match_dual_arm_body(base, tag, nf)
}

fn parse_match_y0cg_or_dual(base: Expr, ns: Int) {
  // F/C/P/M one-char arms must work with y0cg_mode=0 (no Expr ctor table).
  let la = cur() - ns
  return match la == 8 {
    1 => parse_match_y0cg_short(base, ns),
    0 => match y0cg_mode() == 1 {
      1 => parse_match_y0cg_expr(base, ns),
      0 => parse_match_adt_arm_body2(base, ns)
    }
  }
}
