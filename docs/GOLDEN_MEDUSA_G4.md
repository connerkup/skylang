# Golden Medusa G4 — Plane A seal

**Status:** **landed** (2026-08-17) · W-class Call2 · dual-plane with G2 `golden.lx`  
**Subject:** Medusa queue #1 · critical joint from `ReserveStock`

Companions: [`GOLDEN_KERNEL_MEDUSA.md`](GOLDEN_KERNEL_MEDUSA.md) · [`GOLDEN_SUBJECT_V0.1.md`](GOLDEN_SUBJECT_V0.1.md) · fixture [`../examples/golden_medusa/plane_a/`](../examples/golden_medusa/plane_a/)

---

## Claim

A sealed Call2 Clay joint for **available quantity** (`stocked − reserved`) compiles via a **named** native seed to an ELF that exits **42** — no fresh AOT, no LXBVM, no `parse_clay` on the witness.

Fixture: `available(50, 8) → 42` (same exit convention as W; different joint: Sub, not Add).

Correspondence: Plane B `ReserveStock` gates on `(stockedQuantity - reservedQuantity)`; Plane A seals that arithmetic as Call2.

---

## Artifacts

| Path | Role |
|---|---|
| `plane_a/available_call2.ly` | Product Clay (Call2 Sub) |
| `plane_a/available_call2_insn_words.json` | Sealed insn words |
| `plane_a/g4_available_compile_seed.elf` | Named compile seed (oracle once) |
| `plane_a/reserve_hinge.lx` | Floor-11-shaped **name** only |
| `plane_a/g4_seal.json` | Manifest + honesty |
| `tooling/golden_medusa_g4.py` | Loaders |
| `tooling/seal_golden_medusa_g4.py` | Regen (host AOT once) |
| `tests/test_golden_medusa_g4_seal.py` | Witness |

```bash
PYTHONPATH=src python -m pytest tests/test_golden_medusa_g4_seal.py -q
PYTHONPATH=src python tooling/seal_golden_medusa_g4.py   # oracle regen only
```

---

## Does not claim

- `golden.lx` through Floor 11 / W / `mvp_compile_seed`  
- Medusa product parity  
- Order/cart/full inventory in ELF  
- Forge Z subtract densify (Clay sealed directly)  
- Unlock autofab / Saleor queue advance by itself  

Widen under dual-witness rule only ([`GOLDEN_SUBJECT_V0.1.md`](GOLDEN_SUBJECT_V0.1.md)).
