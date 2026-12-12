# Medusa G4 — Plane A sealed slice

**Status:** landed (W-class Call2) · dual-plane with `../golden.lx`

## What is sealed

| Artifact | Role |
|---|---|
| `available_call2.ly` | Call2 Clay: `available(stocked, reserved) = stocked - reserved`; harness `available(50, 8)` → **42** |
| `available_call2_insn_words.json` | Sealed insn words |
| `g4_available_compile_seed.elf` | Named compile seed (oracle-built once) |
| `reserve_hinge.lx` | Floor-11-shaped Loom **name** only (not product Clay) |
| `g4_seal.json` | Correspondence + honesty locks |

Critical joint from `ReserveStock`: available quantity = `stockedQuantity - reservedQuantity`.

## Witness

```bash
cd ~/skylang
PYTHONPATH=src python -m pytest tests/test_golden_medusa_g4_seal.py -q
# regen (oracle once; host AOT):
PYTHONPATH=src python tooling/seal_golden_medusa_g4.py
```

Witness path OS-execs the named seed only — no fresh AOT, no LXBVM, no `parse_clay`.

## Does not claim

- `golden.lx` on the machine path / Floor 11 densify  
- Medusa product parity  
- Replacing `mvp_compile_seed` / W sealed mvp  

Same creature, two measurements: Plane B emit spine + this Plane A construction slice.
