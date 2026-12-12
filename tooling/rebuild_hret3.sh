#!/bin/sh
# Mouth A5 / H3 — rebuild n1d eval-42 ELF via native elf_gen seed (no aot_compiler).
#
# Uses prebuilt bootstrap/y0/artifacts/elf_gen_seed.elf (host-built once historically).
# Witness path: OS-exec seed → stdout ELF → write artifact. No aot_compiler.py.
# Honesty: seed binary itself was still host-AOT'd once; not S1==S0 of elf_gen;
# not full H-ret2 suite rebuild; not TCB MVP W.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
SEED="$ROOT/bootstrap/y0/artifacts/elf_gen_seed.elf"
OUT="$ROOT/bootstrap/y0/artifacts/hret3_n1d_eval42.elf"
if [ ! -x "$SEED" ]; then
  echo "hret3: missing native seed $SEED (build once via tooling/build_elf_gen_seed.py)" >&2
  exit 2
fi
"$SEED" > "$OUT"
chmod +x "$OUT"
# Smoke: native exit 42
rc=0
"$OUT" >/dev/null 2>&1 || rc=$?
if [ "$rc" -ne 42 ]; then
  echo "hret3: rebuilt ELF exit $rc (want 42)" >&2
  exit 1
fi
echo "hret3: wrote $OUT (native seed rebuild; no aot_compiler on this path)"
exit 0
