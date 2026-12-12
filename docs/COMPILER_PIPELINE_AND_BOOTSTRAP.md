# Skyscraper Compiler Pipeline & Bootstrap Specification

Pipeline as it **actually runs today** for SkyLang (Loom X / Clay Y / Forge Z).
Honesty: [`SKYLANG_STACK_IDENTITY.md`](SKYLANG_STACK_IDENTITY.md) · Plan: [`BOOTSTRAP_V0.1.md`](BOOTSTRAP_V0.1.md)

**Product path (locked):** `.lx` → `.z` → `.ly` / Y0 trees → ELF → tiny kernel. LXB and Z3 are host scaffolds.

---

## 1. Compiler Execution Flow

**Product (locked):**

```text
Language X (.lx)  ──►  Language Z (.z)  ──►  Language Y / Y0 trees  ──►  ELF  ──►  kernel
```

**Host today (scaffold — what actually runs):**

```text
Language X Source (.lx) ────► Lark LALR Parser ────► AST (Python)
                                                          │
                                                          ▼
                                                  Semantic Analyzer  (+ host Z3 oracle)
                                                          │
                                                          ▼
Language Z Patch (.z)  ────► Lark Parser_Z ──────► Patch Engine (Python)
                                                          │
                                                          ▼
                                                   Lowerer (z_to_y.py)   ← host, not self-hosted
                                                          │
                                                          ▼
                                                  Language Y / Clay IR
                                                          │
                     ┌────────────────────────────────────┴────────────────────────┐
                     ▼                                                             ▼
              Host bytecode / y0 path                                      AOT (aot_compiler.py)
              (clay_to_ir → y0c / y0_heap self-apply)                      │  LXB → ELF scaffold
                     │                                                             ▼
                     ▼                                                      Native ELF (.elf)
              Python LXBVM (interpreter.py)  ← host scaffold
```

Self-host eval today means: **Clay sources compiled/applied inside the Python-hosted VM**, not “no Python.” Product aim is Clay → machine without LXB as a floor.

---

## 2. Parsing Architecture

* **Language X**: `grammar/language_x.lark` (+ design EBNF) — host Lark
* **Language Z**: `grammar/language_z.lark` — host Lark
* **Clay**: host `parse_clay` / Lark clay entry for bootstrap drivers

`bootstrap/y0/lx_parser.ly` is a **Floor 11 stub** (first keyword character checks). It does **not** replace the host LX parser.

---

## 3. Thin Language Y Core Lock

To keep the Y0 climb register-predictable, Language Y enforces a **Thin Parameter Lock**:

1. **Parameter ceiling (≤ 3):** `a0`/`a1`/`a2` → `R1`/`R2`/`R3`.
2. **Multi-parameter desugar:** host `z_to_y.py` packs extras into `_z_extra_args` peeks.
3. **Rejected:** Call4 / IR fattening (thin lock; `test_m6g_y0_codegen_thin_lock_clay_to_ir` witnesses full codegen under Call0–3).

---

## 4. Y0 loop (honest)

| Artifact | Role today |
|---|---|
| `y0_heap.ly` | Thin self-apply subject (witnessed host-diff + self-apply) |
| `y0_codegen.ly` | Host-compiled ADT→words consumer; thin lock; dual-surface Call3 + frozen seeds/plant-IR (`bootstrap/y0/artifacts/`) — still host-booted for seed **build** |
| `y0_parse_expr.ly` | Thin ASCII expr parse-in-Y (slice) |
| `lx_parser.ly` | Floor 11 declared subset (F11a–F11d fingerprint join; host-staged) |

```python
from language_x.bootstrap.ir_builder import run_y0_self_host_module_pipeline_eval

clay_src = "fn f0() { return f1(20, 22) } fn f1(a0, a1) { return (a0 + a1) }"
result = run_y0_self_host_module_pipeline_eval(clay_src, entry_fid=0)
# Returns 42 — via Python host harness + LXBVM
```

---

## 5. Native AOT ELF

`src/language_x/vm/aot_compiler.py` (host) synthesizes aarch64 / x86_64 ELF from bytecode. Y-side `y0_elf_gen.ly` experiments still sit behind the host harness.
