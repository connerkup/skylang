# Golden Medusa — thin Loom spine

**Status:** scout + G4 + **autofab v0.1** · [`docs/GOLDEN_AUTOFAB_V0.1.md`](../../docs/GOLDEN_AUTOFAB_V0.1.md)

## Layout

| Path | Role |
|---|---|
| `pin.json` | Upstream pin |
| `gap_catalog.json` | Required / closed gaps + covered checks |
| `autofab_policy.json` | Gap priority + holds |
| `golden.lx` | Thin Loom (`ReserveStock`) |
| `oracle/` | MIT Medusa model excerpts |
| `g3_scout_report.md` / `.json` | Scout output |
| `plane_a/` | G4 W-class Call2 seal |
| `autofab/` | Last pick / prompt / run |

## Commands

```bash
python tooling/golden_scout.py --check
PYTHONPATH=src python tooling/golden_autofab.py pick
PYTHONPATH=src python tooling/golden_autofab.py verify
PYTHONPATH=src python -m pytest \
  tests/test_golden_medusa_g2.py \
  tests/test_golden_scout_harness.py \
  tests/test_golden_medusa_g4_seal.py \
  tests/test_golden_autofab.py -q
```

## Honesty

Thin reserve spine ≠ Medusa port/parity. Gaps expected; one autofab gap per loop. G4 seals one Call2 joint — not `golden.lx` on the machine path.
