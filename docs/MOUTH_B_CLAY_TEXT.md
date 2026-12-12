# Mouth B — Clay text → ELF without the host harness

**Status:** peel through **H1 / B2** + **B3-lite** (2026-08-17). Full exit (no host parse_clay / AOT on any path) not landed.

**Exit:** a sealed `.ly` on disk is parsed, compiled, AOT'd, and run with no Python Lark / `clay_to_ir` / LXBVM / `aot_compiler.py` on the witness path.

Depends on Mouth A. Today closed-loop still has host plant-ASCII and `attach_module_subject_static_data` ([`CLOSED_LOOP_C1.md`](CLOSED_LOOP_C1.md)).

| Rung | Witness | Status |
|---|---|---|
| **B0** | `module_subject_static_data_from_path` == in-memory attach | **landed** `tests/test_mouth_b_clay_text.py` |
| **B1** | Sealed `.ly` from disk → Y module pipeline → elf_gen OS-exec **42** (no host `parse_clay` on subject) | **landed** `test_b1_sealed_ly_feeds_mouth_a_without_host_parse_clay` |
| **B2 / H1** | sealed insn words → native elf_gen seed → ELF (no LXBVM on elf_gen exec) | **landed** `test_h1_*` |
| **B3-lite** | named `mvp_compile_seed.elf` for sealed G2; fail-closed words hash; no fresh AOT on H2/W | **landed** `test_b3_lite_*` |
| **B3** | Host `parse_clay` off *all* TCB `.ly` witness paths | not landed |

Widen Y parse only when the next TCB `.ly` (elf_gen, heap, codegen, lx_parser, z_parse) cannot be expressed.
