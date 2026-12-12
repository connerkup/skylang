# Golden scout harness v0.1

**Status:** **scout sprint complete** (2026-08-17)  
**Subject:** Medusa queue #1 · G1–G3  

Companions: [`GOLDEN_SUBJECT_V0.1.md`](GOLDEN_SUBJECT_V0.1.md) · [`GOLDEN_KERNEL_MEDUSA.md`](GOLDEN_KERNEL_MEDUSA.md) · fixture [`../examples/golden_medusa/`](../examples/golden_medusa/)

---

## What this harness is

A **stable cell** for dual-plane golden work — with a **schema-model field inventory** over pin oracle excerpts (not a full Medusa product diff).

| Artifact | Role |
|---|---|
| `examples/golden_medusa/pin.json` | Upstream pin + oracle file list |
| `examples/golden_medusa/gap_catalog.json` | Required/closed gaps + covered checks + field_inventory |
| `examples/golden_medusa/oracle/` | Vendored MIT model excerpts (inventory, cart, product, stock-location, **order**) |
| `examples/golden_medusa/golden.lx` | Thin Loom spine |
| `tooling/golden_scout.py` | Scout → md/json; auto field inventory |
| `tests/test_golden_scout_harness.py` | Integrity tests |
| `tests/test_golden_medusa_g2.py` | Loom compile / emit witness |

### Diff posture (honest)

**Includes:** every `model.*` field on pin oracle models vs `golden.lx`.  
**Does not include:** workflows, HTTP/API, admin/UI, live runtime, Enterprise packages.

### Commands

```bash
cd ~/skylang
python tooling/golden_scout.py           # regenerate reports
python tooling/golden_scout.py --check   # + compile golden.lx
PYTHONPATH=src python -m pytest \
  tests/test_golden_medusa_g2.py \
  tests/test_golden_scout_harness.py -q
```

### Posture (locked)

- Catalogued **gaps do not fail** the scout.
- Hard-fail only: missing pin/oracle/catalog, scout integrity, or compile halt under `--check`.
- **Medusa parity is not claimed.**

---

## Scout sprint — done means

1. Queue locked (Medusa → Saleor → Cal.com → pretix)  
2. Medusa G1 pin + G2 `golden.lx` + G3 scout harness  
3. Reports regeneratable from catalog (SDK-ready inputs)  
4. Living maps point here; G4 + autofab v0.1 **landed**  

---

## Handoff to autofab

**Landed:** [`GOLDEN_AUTOFAB_V0.1.md`](GOLDEN_AUTOFAB_V0.1.md) · `tooling/golden_autofab.py`

```bash
PYTHONPATH=src python tooling/golden_autofab.py pick
PYTHONPATH=src python tooling/golden_autofab.py apply --gap <kind>   # or: run --gap <kind>
PYTHONPATH=src python tooling/golden_autofab.py verify
```

---

## Non-goals (this sprint)

- Live Medusa service differentials  
- Saleor/Cal/pretix pins  
- Floor 11 / UI densify  

(G4 Plane A ELF seal: [`GOLDEN_MEDUSA_G4.md`](GOLDEN_MEDUSA_G4.md). Autofab SDK loop: landed.)
