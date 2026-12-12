# Native LXB ladder

SDK orchestrator for native AOT wedges, host peels, Floor 11, Forge-in-Y, H-ret peels, and **TCB MVP mouths**.  
Scout: [`docs/NATIVE_CLOSED_LOOP_SCOUT.md`](../../docs/NATIVE_CLOSED_LOOP_SCOUT.md) · Full path: [`docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md`](../../docs/FULL_ROADMAP_TO_HOST_RETIREMENT.md) · MVP spec: [`docs/TCB_MVP.md`](../../docs/TCB_MVP.md).

## Status (2026-08-16)

| Sprint | Status |
|---|---|
| N1a–N3d | Landed (Phase 1 exit) |
| P2a–P2c | Landed (Phase 2 exit) |
| F11e–F11n | Landed (Phase 3 declared subset + densify; **F11n** = surface empty props) |
| **Z0–Z5 / P3a–P3b** | **Landed** (Phase 4 thin Forge + peels + Z5 region parse); H-ret1-shaped |
| **H-ret2 / H-ret2b–h / H-ret3** | **Landed** — tiny + n1d + n2b + C1o + full codegen + **F11h lx_parser** + **Z3 z_parse** + **Z4 parse→lower** on C kernel; rebuild script |
| **Phase 6** | **Sealed** — H-ret2f + Z3 + **F11l** (`stream Ident : Type`) |
| **Phase 7** | **Sealed** — H-ret2g + Z4 + **F11m** (`invoke Ident()` name-only) |
| **Phase 8** | **Sealed** — H-ret2h + Z5 + **F11n** (`surface Ident : Ident { }` empty props) |
| **TCB MVP mouths** | **A-n1d → F1 landed**; **G1–G3** + **H1–H3** + **W landed** (sealed-mvp compiles). Not Phase 9 densify. |
| **Next** | Hold densify / full Lark / Z3-in-Y ([`docs/TCB_MVP.md`](../../docs/TCB_MVP.md)). Do not replay `A-n1d` → `F1`. |

Mechanical gate owns pass/fail (`pytest`); checker only honesty (`CHECKER: PASS/FAIL`).

## Usage

```bash
cd ~/skylang
set -a && source ~/.env && set +a   # CURSOR_API_KEY

# TCB MVP mouths are landed (replay is not Next)
.venv/bin/python tooling/native_lxb_ladder/orchestrator.py --dry-run --from A-n1d --to F1

# live replay only if a mouth regresses — Next is hold densify, not this range
# .venv/bin/python tooling/native_lxb_ladder/orchestrator.py \
#   --from A-n1d --to F1 --commit --no-flex
```

Results land under `~/results/skylang_native_lxb_ladder/<run_id>/`.

Phase 8 **sealed**. TCB MVP mouths **A–F** + produce/peel **G1–W landed** — [`docs/TCB_MVP.md`](../../docs/TCB_MVP.md). Do not claim full Loom-in-Y / CompCert / host-oracle retirement from W alone. F1 runs a prebuilt ELF; W **compiles** sealed mvp.

## Honesty

Still Python-staged for AOT rebuild. F11n densify ≠ full Loom-in-Y / not surface_prop bodies or view. F11m densify ≠ full Loom-in-Y / not invoke args or bodies. Z3/Z4/Z5 ≠ self-hosted Forge. Z4 witness avoids host IR plant; Z5 witness avoids host Lark; host still stages ASCII/driver. H-ret2g ≠ full `language_z.lark` / throw away the host for Forge parse. H-ret2h ≠ full `language_z.lark` / throw away the host for Forge parse→lower. A-n1d ≠ TCB MVP witnessed / host-staged elf_gen VM + parse_clay. A-seed ≠ TCB MVP witnessed / host still builds seed via Python AOT. B1 ≠ TCB MVP witnessed / host still stages elf_gen driver via parse_clay; subject avoids host parse_clay. D1 ≠ TCB MVP witnessed / host still stages forge+elf_gen drivers; `z_clay_emit` maps add IR to canned n1d main (not yet native `fast_add(20,22)` / Call2). Canned emit ≠ produce. F1 ≠ TCB MVP witnessed / host oracle builds tarball; run path is non-CPython shell CLI only; Studio not included. F1 runs ≠ W compiles.
