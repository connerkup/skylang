# Mouth F — Zero-Python install (sketch)

**Status:** sketch (2026-08-15) · **Not witnessed.** Do not claim a zero-Python install exists.

Depends on Mouth A–E. Destination locked: collaborator uses SkyLang without CPython; Studio included as a **client**.

## Layout (tarball / equivalent)

```text
skylang-<ver>/
  kernel/hret2_run          # tiny C kernel (cc); exec sealed ELF, decode prints
  bin/skylang               # not CPython — wrapper around kernel + elf_gen
  bin/elf_gen.elf           # Mouth A seed / self-built AOT image
  src/                      # Clay / Loom / Forge sources for rebuild
  fixtures/                 # sealed H-ret2 ELFs (optional cache)
  README                    # honesty: what this install can compile
```

`pip install language-x` may remain as an **optional host-oracle SDK**. It must not be required.

## Studio

Studio is a **client, not TCB**. It invokes the retired-host compiler and displays artifacts. Putting the UI into the TCB is a race to the top.

“Studio included” means the zero-Python compiler can feed Studio (Html/CSS/Js emitters re-host after Mouth C). It does **not** mean Electron/Python Studio is trusted.

## Kernel bound

Keep [`kernel/hret2_run.c`](../kernel/hret2_run.c) tiny: exec sealed ELF, decode `SYS_PRINT` words. Do not grow the kernel into a compiler.

## Honesty

- This document ≠ an installer.
- H-ret2 `skylang_hret2` is a sealed **run** path, not this install.
- `view` / frontend emission target remains an open design call.
