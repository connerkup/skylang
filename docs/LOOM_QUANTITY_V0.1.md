# Loom Quantity v0.1 — exact count in the numeric tower

**Status:** **landed** (2026-08-17) · Plane B / emit first · not Floor 11 / W densify  
**Doctrine:** [`DOCTRINE_V0.1.md`](DOCTRINE_V0.1.md) · max-unlock: [`GOLDEN_SUBJECT_V0.1.md`](GOLDEN_SUBJECT_V0.1.md)

## Why

Medusa `bigNumber` stock counts are not `Int` (int4). Money was already honest as **`Currency`**. The max-unlock Loom wedge for remaining bigNumber honesty is **`Quantity`**: scale-0 exact count beside Currency.

## Semantics

| | `Int` | `Quantity` | `Currency` |
|---|---|---|---|
| Meaning | int4 machine int | exact dimensionless count | exact minor units |
| Bound | ±2³¹−1 | ±(2⁵³−1) (JS safe integer) | NUMERIC(12,2) minor |
| SQL | `INT` | `NUMERIC(16,0)` | `NUMERIC(12,2)` |
| TS boundary | number | decimal string ↔ number | decimal string ↔ minor units |

Defined in `src/language_x/semantics/numeric.py`. `Currency * Quantity → Currency`. Counts may mix (`Int` widens to `Quantity`).

## Witness

- Golden Medusa: stocked/reserved/line/contract qty use `Quantity`
- Expressiveness gap `money_bignumber` **closed** (Currency + Quantity)
- Plane A G4 seal still Call2 Int — dual-witness: emit track first

## Does not claim

- Arbitrary-precision bigint / string bigint densify  
- Order / rich cart records (still expressiveness holds)  
- Forge/Clay densify for Quantity  
