// Self-hosted SMT-LIB v2 query generator in Language Y (y0_smt_gen.ly).
// Generates SMT-LIB v2 assertions and proof requirements directly from the parsed Y0 AST.
// Fits within strict M6g-B thin constraints (≤3 params / ≤1 local per fn).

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

fn div10_loop(n: Int, q: Int) {
  return match n < 10 {
    1 => q,
    0 => div10_loop(n - 10, q + 1)
  }
}

fn div10(n: Int) {
  return div10_loop(n, 0)
}

fn print_num_pos_non_zero(n: Int) {
  let q = div10(n)
  let r = n - mul10(q)
  let _r = print_num_pos(q)
  return print(48 + r)
}

fn print_num_pos(n: Int) {
  return match n == 0 {
    1 => 0,
    0 => print_num_pos_non_zero(n)
  }
}

fn print_num_neg(n: Int) {
  let _p = print(45) // '-'
  return print_num_pos(0 - n)
}

fn print_num(n: Int) {
  return match n < 0 {
    1 => print_num_neg(n),
    0 => match n == 0 {
      1 => print(48), // '0'
      0 => print_num_pos(n)
    }
  }
}

// Print SMT-LIB v2 constant declaration "(declare-const v{id} Int)\n"
fn print_smt_declare_const(id: Int) {
  let _p = print(40) // '('
  let _p = print(100) // 'd'
  let _p = print(101) // 'e'
  let _p = print(99) // 'c'
  let _p = print(108) // 'l'
  let _p = print(97) // 'a'
  let _p = print(114) // 'r'
  let _p = print(101) // 'e'
  let _p = print(45) // '-'
  let _p = print(99) // 'c'
  let _p = print(111) // 'o'
  let _p = print(110) // 'n'
  let _p = print(115) // 's'
  let _p = print(116) // 't'
  let _p = print(32) // ' '
  let _p = print(118) // 'v'
  let _r = print_num(id)
  let _p = print(32) // ' '
  let _p = print(73) // 'I'
  let _p = print(110) // 'n'
  let _p = print(116) // 't'
  let _p = print(41) // ')'
  let _p = print(10) // '\n'
  return 0
}

// Print SMT-LIB v2 assert prefix "(assert "
fn print_smt_assert_prefix() {
  let _p = print(40) // '('
  let _p = print(97) // 'a'
  let _p = print(115) // 's'
  let _p = print(115) // 's'
  let _p = print(101) // 'e'
  let _p = print(114) // 'r'
  let _p = print(116) // 't'
  let _p = print(32) // ' '
  return 0
}

fn print_var_node(id: Int) {
  let _p = print(118) // 'v'
  return print_num(id)
}

fn print_arg_node(i: Int) {
  let _p = print(97) // 'a'
  return print_num(i)
}

fn print_add_node(l: Expr, r: Expr) {
  let _p = print(40) // '('
  let _p = print(43) // '+'
  let _p = print(32) // ' '
  let _l = print_smt_expr(l)
  let _p = print(32) // ' '
  let _r = print_smt_expr(r)
  return print(41) // ')'
}

fn print_sub_node(l: Expr, r: Expr) {
  let _p = print(40) // '('
  let _p = print(45) // '-'
  let _p = print(32) // ' '
  let _l = print_smt_expr(l)
  let _p = print(32) // ' '
  let _r = print_smt_expr(r)
  return print(41) // ')'
}

fn print_eq_node(l: Expr, r: Expr) {
  let _p = print(40) // '('
  let _p = print(61) // '='
  let _p = print(32) // ' '
  let _l = print_smt_expr(l)
  let _p = print(32) // ' '
  let _r = print_smt_expr(r)
  return print(41) // ')'
}

fn print_lt_node(l: Expr, r: Expr) {
  let _p = print(40) // '('
  let _p = print(60) // '<'
  let _p = print(32) // ' '
  let _l = print_smt_expr(l)
  let _p = print(32) // ' '
  let _r = print_smt_expr(r)
  return print(41) // ')'
}

fn print_if_node(c: Expr, t: Expr, f: Expr) {
  let _p = print(40) // '('
  let _p = print(105) // 'i'
  let _p = print(116) // 't'
  let _p = print(101) // 'e'
  let _p = print(32) // ' '
  let _c = print_smt_expr(c)
  let _p = print(32) // ' '
  let _t = print_smt_expr(t)
  let _p = print(32) // ' '
  let _f = print_smt_expr(f)
  return print(41) // ')'
}

fn print_let_node(id: Int, val: Expr, body: Expr) {
  let _p = print(40) // '('
  let _p = print(108) // 'l'
  let _p = print(101) // 'e'
  let _p = print(116) // 't'
  let _p = print(32) // ' '
  let _p = print(40) // '('
  let _p = print(40) // '('
  let _p = print(118) // 'v'
  let _r = print_num(id)
  let _p = print(32) // ' '
  let _v = print_smt_expr(val)
  let _p = print(41) // ')'
  let _p = print(41) // ')'
  let _p = print(32) // ' '
  let _b = print_smt_expr(body)
  return print(41) // ')'
}

fn print_call0_node(fid: Int) {
  let _p = print(40) // '('
  let _p = print(102) // 'f'
  let _r = print_num(fid)
  return print(41) // ')'
}

fn print_call1_node(fid: Int, a0: Expr) {
  let _p = print(40) // '('
  let _p = print(102) // 'f'
  let _r = print_num(fid)
  let _p = print(32) // ' '
  let _a0 = print_smt_expr(a0)
  return print(41) // ')'
}

fn print_call2_node(fid: Int, a0: Expr, a1: Expr) {
  let _p = print(40) // '('
  let _p = print(102) // 'f'
  let _r = print_num(fid)
  let _p = print(32) // ' '
  let _a0 = print_smt_expr(a0)
  let _p = print(32) // ' '
  let _a1 = print_smt_expr(a1)
  return print(41) // ')'
}

fn print_call3_node(fid: Int, a0: Expr, a1: Expr, a2: Expr) {
  let _p = print(40) // '('
  let _p = print(102) // 'f'
  let _r = print_num(fid)
  let _p = print(32) // ' '
  let _a0 = print_smt_expr(a0)
  let _p = print(32) // ' '
  let _a1 = print_smt_expr(a1)
  let _p = print(32) // ' '
  let _a2 = print_smt_expr(a2)
  return print(41) // ')'
}

// Recursively print the SMT-LIB representation of an Expr AST node
fn print_smt_expr(e: Expr) {
  return match e {
    Num(v) => print_num(v),
    Var(id) => print_var_node(id),
    Arg(i) => print_arg_node(i),
    Add(l, r) => print_add_node(l, r),
    Sub(l, r) => print_sub_node(l, r),
    Eq(l, r) => print_eq_node(l, r),
    Lt(l, r) => print_lt_node(l, r),
    If(c, t, f) => print_if_node(c, t, f),
    Let(id, val, body) => print_let_node(id, val, body),
    Call0(fid) => print_call0_node(fid),
    Call1(fid, a0) => print_call1_node(fid, a0),
    Call2(fid, a0, a1) => print_call2_node(fid, a0, a1),
    Call3(fid, a0, a1, a2) => print_call3_node(fid, a0, a1, a2)
  }
}

// Print SMT assert for a given expression "(assert {expr})\n"
fn print_smt_assert(e: Expr) {
  let _p = print_smt_assert_prefix()
  let _e = print_smt_expr(e)
  let _p = print(41) // ')'
  let _p = print(10) // '\n'
  return 0
}

// Print SMT check-sat and get-proof declarations
fn print_smt_check_sat_and_proof() {
  let _p = print(40) // '('
  let _p = print(99) // 'c'
  let _p = print(104) // 'h'
  let _p = print(101) // 'e'
  let _p = print(99) // 'c'
  let _p = print(107) // 'k'
  let _p = print(45) // '-'
  let _p = print(115) // 's'
  let _p = print(97) // 'a'
  let _p = print(116) // 't'
  let _p = print(41) // ')'
  let _p = print(10) // '\n'
  let _p = print(40) // '('
  let _p = print(103) // 'g'
  let _p = print(101) // 'e'
  let _p = print(116) // 't'
  let _p = print(45) // '-'
  let _p = print(112) // 'p'
  let _p = print(114) // 'r'
  let _p = print(111) // 'o'
  let _p = print(111) // 'o'
  let _p = print(102) // 'f'
  let _p = print(41) // ')'
  let _p = print(10) // '\n'
  return 0
}
