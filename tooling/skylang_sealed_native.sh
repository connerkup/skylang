#!/usr/bin/env bash
# P3b: wrapper for sealed native closed-loop path without an interactive pip session.
# Uses the repo venv if present; otherwise falls back to python3 on PATH.
# Not H-ret2 (still may invoke Python to AOT); collaborator entry only.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi
exec "$PY" "$ROOT/tooling/run_sealed_closed_loop_native.py" "$@"
