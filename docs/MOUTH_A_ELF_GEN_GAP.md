# Mouth A0 — `y0_elf_gen.ly` vs host `aot_compiler.py`

**Status:** scout (2026-08-15) · **Band:** Y elf_gen is **H1–H3** (runs inside Python LXBVM; OS-execs a tiny ELF). Host AOT is **H0** and is what N1a–N3d / H-ret2 actually use.

Companion: [`FULL_ROADMAP_TO_HOST_RETIREMENT.md`](FULL_ROADMAP_TO_HOST_RETIREMENT.md) Mouth A · [`NATIVE_CLOSED_LOOP_SCOUT.md`](NATIVE_CLOSED_LOOP_SCOUT.md)

Do not read this table as “rewrite `aot_compiler.py` in Y overnight.” Mouth A grows [`bootstrap/y0/y0_elf_gen.ly`](../bootstrap/y0/y0_elf_gen.ly) until a **seed** `elf_gen.elf` can replace host AOT on the rebuild path.

---

## What both already do

| Surface | Host `aot_compiler.py` | `y0_elf_gen.ly` |
|---|---|---|
| ELF64 PT_LOAD at `0x400000`, 120-byte headers | Yes | Yes (`emit_elf_headers`) |
| AArch64 + x86_64 | Yes | Yes (`is_arm`) |
| Opcode decode of 32-bit LXB words | Python `decode_instruction` | `decode_to_heap` |
| LOAD / STORE / LOAD_IMM / ADD / SUB / JUMP / JEQ / CALL / RET / SYSCALL | Yes (N3-grade) | Emitters exist (see honesty below) |
| SYS_PRINT / EXIT / ASSERT / ALLOC / ISNEG / FORK / EXECVE / WAITPID | Yes | Dyn emitters exist |
| Tiny `"OK"` 6-insn native run | [`tests/test_aot_compiler.py`](../tests/test_aot_compiler.py) | [`tests/test_y0_elf_gen.py`](../tests/test_y0_elf_gen.py) |
| PT_LOAD `p_memsz` ≥ ~3 MiB | `ELF_MEMSZ = 0x300000` | `const64(0, 48, 0, 0)` = 3 MiB |

---

## Gaps that block Python-free AOT (N1–N3 class)

| Gap | Host AOT | Y elf_gen today | Why it matters |
|---|---|---|---|
| **VM-linear image embed** | Inst bytes + `static_data` + `vm_plants` placed after native code at `vm_linear_base` | **No.** Output is headers + translated code only. Peek/poke in the *generated* ELF is not VM-linear. | N1a static_data; N1d/N2c pack_base peeks |
| **`SYS_ALLOC` bump** | `ELF_BUMP_SLOT` seeded past code+static (`heap_start_vm`) | `emit_arm64_sys_alloc_dyn` is a **4-byte stub** (not a bump allocator) | N1a two-alloc round-trip |
| **Address translation** | LOAD/STORE rewritten to `vm_linear_base + addr`; AArch64 `[r13±imm]` (N3a) | LOAD uses a fixed AArch64 LDR template; **no** `vm_linear_base`; **no** N3a negative FP spill fix | Frozen driver / C1 native |
| **Stack seed** | Prepends mov of `stack_top` into R12/R13 before translating user insts | **AArch64 G2:** mov x12/x13 to `0x6FFFF0`; CALL/RET use that x12 stack (host convention). **x86:** still no RSP seed | Nested Call2; x86 Call2 |
| **`sys_print_words`** | Opt-in 8-byte LE i64 `SYS_PRINT` | 1-byte stdout only (`emit_arm64_sys_print_dyn`) | H-ret2 word-print (300, 1000, 65536, 42); N1c+ |
| **`SYS_ENC`** | Packs insn word in-register | Unknown / not N1-witnessed | Module pipeline encode |
| **Subject plant vs addr 0** | `static_data` after inst bytes | Tests historically planted subject words at VM addr **0** (Python executes from `vm.instructions`, so this does not smash the compiler). Native AOT of elf_gen **cannot** use addr 0 (that is the inst-byte mirror). | A4 seed |
| **File I/O** | Python writes ELF to disk | Compiler writes ELF into VM memory; tests `read_memory` | A4/A5 rebuild without a host extractor |
| **Self-host seed** | n/a | elf_gen is host-`parse_clay` / `compile_to_bytecode`, **not** `clay_to_ir` (driver uses 4-arg `compile_bytecode_to_elf` — thin-lock Call4 would reject) | A4 uses host bytecode compiler + AOT, not clay_to_ir |

---

## Honesty

- `test_y0_elf_generator_executes_in_vm` ≠ host-AOT replacement.
- 3 MiB `p_memsz` ≠ VM-linear window with embedded `static_data`.
- Opcode `match` arms in elf_gen ≠ N3-correct translation (spills, vm_linear, SYS_ALLOC). **G2** AArch64 CALL/RET + stack seed ≠ N3 LXB parity / not host AOT replacement.
- A1 native-run match on `"OK"` is allowed; claiming N1d/N2b via Y elf_gen is **not** until A3 lands.

## Next rungs

Product aim (locked): Clay Y0 trees → ELF; LXB is a **host witness**, not a product floor. A1–A2 landed as host-staged elf_gen. **H1** peels LXBVM off the elf_gen *exec* step for sealed subjects (**W** uses that). Remaining: emit machine from Clay without treating N3-complete LXB AOT-in-Y as the destination; peel seed-build AOT later.
