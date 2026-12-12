# Mouth D — Forge without host `z_to_y`, then full grammar

**Status:** **D1 landed** (2026-08-16). Load-bearing lower feeds compile; host `z_to_y` remains oracle-only.

**Exit:** a sealed `.z` is parsed and lowered by Y into Clay that Mouth B compiles; [`src/language_x/lowering/z_to_y.py`](../src/language_x/lowering/z_to_y.py) is not on the witness path.

Z4/Z5 already avoid host Lark / IR plant for **sealed word dumps**. **D1** closes the gap: sealed lower shape **feeds** Clay compile (via `z_clay_emit.ly`).

| Rung | Witness | Status |
|---|---|---|
| **D0** | Z4 sealed lower words exist; product path still `lower_z_to_y` | `tests/test_mouth_d_forge_feed.py` |
| **D1** | `mvp.z` → parse → lower → Clay; G1 host-differential `f1(a0,a1)` | **landed** `test_g1_z_clay_emit_fast_add_matches_host` |
| **D2 / G2** | Native `fast_add(20,22)` / `f1(20, 22)` Call2 through elf_gen exit 42 | **landed** `test_g2_fast_add_call2_elf_eval42` |
| **D-end** | Host `z_to_y` retired | not landed |

**D1 / G1 honesty:** `z_clay_emit` emits host-differential `fn f1(a0, a1) { return (a0 + a1) }` (`test_g1_z_clay_emit_fast_add_matches_host`). Not canned n1d `main { return 20 + 22 }`. **G2 landed:** named harness Call2 through elf_gen exits 42 (`test_g2_fast_add_call2_elf_eval42`). Host still `parse_clay` for forge/elf_gen drivers. Not TCB MVP witnessed.
