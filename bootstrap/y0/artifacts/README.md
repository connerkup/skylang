# Frozen y0_codegen seeds

- `y0c_codegen_call3.lxb` — dual-surface Call3 witness baked in `main`.
- `y0c_codegen_plant.lxb` — `compile_planted()`; host plants Prog at `plant_slot()`.
- `meta.json` — build stats (subject words / int16 headroom / sha256).

Build (local / flex): `python tooling/build_codegen_seed_local.py`  
Build (Modal escape): `modal run tooling/modal_build_codegen_seed.py`  
Host still **builds** these; pytest **runs** them without re-`clay_to_ir` of codegen.

**2026-08-08 frozen seeds (`meta.json`, local builder):** Call3 **31649** (+1119 headroom); plant **30976** (+1792).  
Corridor S0(IR(S0)): `test_call3_corridor_s0_ir_s0_fixed_point`.  
Plant-driver compiler-image S1==S0: `fixed_point_meta.json` (rebuild: `python tooling/build_codegen_fixed_point_local.py`).

**H-ret2 sealed native:** tiny word-print; n1d (14/42); n2b (137/30); C1o (315); full codegen (30938).  
Run (no CPython): `tooling/skylang_hret2 [tiny|n1d|n2b|c1o|codegen|<elf>]`.  
Rebuild on **skylang-flex** (aarch64, default): `tooling/build_hret2_flex.sh`.  
Local AOT: `python tooling/build_hret2_sealed_elf.py`.  
Modal CPU (`tooling/modal_build_hret2.py`) is an **x86_64 escape hatch** — do not exec those ELFs on aarch64.  
Frozen driver: `y0c_module_closed_loop.lxb` (rebuild `python tooling/build_module_closed_loop_driver.py`).
