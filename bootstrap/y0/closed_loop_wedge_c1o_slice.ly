// C1o closed-loop wedge — contiguous slice of y0_codegen.ly (emit_num…emit_reg_move).
// main harness for module entry (not in y0_codegen.ly); entry fid 3.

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

fn main() {
  return 0
}
