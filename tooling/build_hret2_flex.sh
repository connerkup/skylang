#!/bin/sh
# H-ret2 AOT rebuild on skylang-flex (aarch64 builder).
# Default SkyLang CPU pipe. Does not resize local host. Modal is x86_64 escape hatch.
#
#   tooling/build_hret2_flex.sh
#   tooling/build_hret2_flex.sh --up 8 48 --down
#   tooling/build_hret2_flex.sh --subject n2b,c1o
#   tooling/build_hret2_flex.sh --ly bootstrap/y0/native_wedge_n2b.ly --entry-fid 2
#
# Syncs the builder + frozen driver to flex (--no-sync git), runs AOT, pulls artifacts.
# --up / --down are flex resize flags (default 8 OCPU / 48 GB); remaining args go to the AOT builder.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
FLEX="${HOME}/bin/skylang_flex_run.sh"
HOST="${SKYLANG_FLEX_HOST:-skylang-flex}"
ART="$ROOT/bootstrap/y0/artifacts"
DRIVER="$ART/y0c_module_closed_loop.lxb"
FLEX_FLAGS=""

if [ ! -x "$FLEX" ]; then
  echo "build_hret2_flex: missing $FLEX" >&2
  exit 127
fi

while [ $# -gt 0 ]; do
  case "$1" in
    --up)
      FLEX_FLAGS="$FLEX_FLAGS --up"
      shift
      if [ $# -gt 0 ]; then
        case "$1" in
          ''|*[!0-9.]*) ;;
          *)
            FLEX_FLAGS="$FLEX_FLAGS $1"
            shift
            if [ $# -gt 0 ]; then
              case "$1" in
                ''|*[!0-9.]*) ;;
                *)
                  FLEX_FLAGS="$FLEX_FLAGS $1"
                  shift
                  ;;
              esac
            fi
            ;;
        esac
      fi
      ;;
    --down)
      FLEX_FLAGS="$FLEX_FLAGS --down"
      shift
      ;;
    *)
      break
      ;;
  esac
done

# Extra args forwarded to build_hret2_sealed_elf.py
BUILD_ARGS="${*:-}"

ssh -o BatchMode=yes -o ConnectTimeout=20 "$HOST" 'mkdir -p ~/skylang/tooling ~/skylang/bootstrap/y0/artifacts ~/skylang/src'
rsync -az "$ROOT/tooling/build_hret2_sealed_elf.py" "$HOST:~/skylang/tooling/build_hret2_sealed_elf.py"
# Sync local src (AOT/attach) — flex git tip may lag.
rsync -az "$ROOT/src/skylang/" "$HOST:~/skylang/src/skylang/"
if [ -f "$DRIVER" ]; then
  rsync -az "$DRIVER" "$HOST:~/skylang/bootstrap/y0/artifacts/y0c_module_closed_loop.lxb"
fi
# Push known subjects so flex AOT can attach them even if git tip lags.
for f in native_wedge_n1d.ly native_wedge_n2b.ly closed_loop_wedge_c1o_slice.ly y0_codegen.ly closed_loop_wedge_f11h.ly lx_parser.ly z_parse.ly z_subset_add.z y0_parse_expr.ly y0_parse_c1.ly; do
  if [ -f "$ROOT/bootstrap/y0/$f" ]; then
    rsync -az "$ROOT/bootstrap/y0/$f" "$HOST:~/skylang/bootstrap/y0/$f"
  fi
done

# If --ly PATH is in args, also push that file.
ly=""
prev=""
for a in "$@"; do
  if [ "$prev" = "--ly" ]; then
    ly="$a"
  fi
  prev="$a"
done
if [ -n "$ly" ]; then
  case "$ly" in
    /*) src="$ly" ;;
    *) src="$ROOT/$ly" ;;
  esac
  if [ -f "$src" ]; then
    rsync -az "$src" "$HOST:~/skylang/$(echo "$ly" | sed "s#^$ROOT/##")"
  fi
fi

# Pull only H-ret2 products so we do not clobber seed README / other artifacts.
PULL_DIR="$ROOT/bootstrap/y0/artifacts/.flex_pull"
rm -rf "$PULL_DIR"
mkdir -p "$PULL_DIR"
# shellcheck disable=SC2086
"$FLEX" --no-sync $FLEX_FLAGS \
  --pull bootstrap/y0/artifacts "$PULL_DIR" -- \
  "python tooling/build_hret2_sealed_elf.py $BUILD_ARGS"
rc=$?
if [ "$rc" -eq 0 ]; then
  rsync -az --include 'hret2_*' --exclude '*' "$PULL_DIR/" "$ART/"
fi
rm -rf "$PULL_DIR"
exit "$rc"
