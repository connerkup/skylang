#!/bin/sh
# H-ret3-shaped rebuild: regenerate sealed ELFs (host AOT) + C kernel (cc).
# Prefer tooling/build_hret2_flex.sh for off-box AOT (aarch64).
# Witnessed catastrophe-adjacent story for the *sealed subset only*.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

if [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi

DRIVER="$ROOT/bootstrap/y0/artifacts/y0c_module_closed_loop.lxb"
if [ ! -f "$DRIVER" ]; then
  "$PY" "$ROOT/tooling/build_module_closed_loop_driver.py"
fi

"$PY" "$ROOT/tooling/build_hret2_sealed_elf.py"
cc -O1 -Wall -Wextra -o "$ROOT/kernel/hret2_run" "$ROOT/kernel/hret2_run.c"
chmod +x "$ROOT/tooling/skylang_hret2" "$ROOT/kernel/hret2_run" "$ROOT/tooling/build_hret2_flex.sh"
echo "hret2 rebuild ok (tiny + n1d + n2b + c1o + codegen + f11 + zparse + z4)"
