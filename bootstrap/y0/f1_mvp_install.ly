// Mouth F1 — MVP install manifest (sealed component tags for tarball layout).
// Magic 13001 + n_components + ordered tags:
//   1=kernel  2=seed  3=cli  4=mvp_lx  5=mvp_z  6=clay_sources  7=sealed_elf
// clay_to_ir-clean: ≤3 locals/params.

fn f1_install_magic() {
  return 13001
}

fn f1_install_manifest() {
  let _m = print(f1_install_magic())
  let _n = print(7)
  let _k = print(1)
  let _s = print(2)
  let _c = print(3)
  let _lx = print(4)
  let _z = print(5)
  let _y = print(6)
  let _e = print(7)
  return 0
}

fn main() {
  return f1_install_manifest()
}
