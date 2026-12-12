# Golden subject G1 — Medusa kernel pin

**Status:** locked (2026-08-17) · Queue #1 · **G1–G4 + autofab v0.1** · more loops / G5 next  
**Parent:** [`GOLDEN_SUBJECT_V0.1.md`](GOLDEN_SUBJECT_V0.1.md) · Harness: [`GOLDEN_SCOUT_HARNESS_V0.1.md`](GOLDEN_SCOUT_HARNESS_V0.1.md) · G4: [`GOLDEN_MEDUSA_G4.md`](GOLDEN_MEDUSA_G4.md) · Autofab: [`GOLDEN_AUTOFAB_V0.1.md`](GOLDEN_AUTOFAB_V0.1.md)

G1: pin (`pin.json`). G2: [`../examples/golden_medusa/golden.lx`](../examples/golden_medusa/golden.lx).  
G3: `tooling/golden_scout.py` + `gap_catalog.json` + oracle/ — gaps expected.  
G4: Plane A W-class Call2 seal — `plane_a/available_call2.ly`.  
Autofab: `tooling/golden_autofab.py` — first closed gap `reservation_line_link`.

---

## Upstream pin

| Field | Value |
|---|---|
| Repo | https://github.com/medusajs/medusa |
| Tag | `v2.18.0` |
| Commit | `b574ef20cbd58bc6a3361a3da969070e6ca97846` |
| License (OSS core) | MIT — re-verify at re-pin; exclude Enterprise-only packages |

Re-pin only deliberately (new SHA + note in DEVLOG). Do not track `develop` floating.

---

## Kernel in (v0 extract)

Commerce **primitives** only — paths under the pinned tree:

| Area | Upstream path (approx.) | Role in Loom |
|---|---|---|
| Product | `packages/modules/product/` | Catalog entity (id, variants as needed) |
| Inventory | `packages/modules/inventory/` | Stock levels / reservations |
| Cart | `packages/modules/cart/` | Cart lines before order |
| Order | `packages/modules/order/` | Order placement / line items |

**v0 Loom target (sketch for G2):** thin entities + invariants (non-negative stock, positive qty) + one ExactlyOnce-shaped reserve/checkout-style contract — not full Medusa workflows.

Oracle surfaces for Plane B: module schemas + existing module tests in those packages (subset named in G3).

---

## Kernel out

- `packages/admin/`, design-system, storefront UIs  
- Payment provider plugins, notification, file, RBAC, analytics  
- Full Medusa “create a store” app scaffolding  
- Any `view` / Html surface in SkyLang  
- Enterprise-licensed materials  

---

## Dual-plane expectations

| Rung | Claim |
|---|---|
| **G2** | **Landed** — `examples/golden_medusa/golden.lx` (ReserveStock; no UI) |
| **G3** | **Complete (harness)** — `tooling/golden_scout.py`; gaps ≠ abort |
| **G4** | **Landed** — Plane A W-class Call2 `available(50,8)→42`; not `golden.lx` on machine path |
| **Autofab** | **v0.1 landed** — `reservation_line_link` closed; one gap/loop |
| **G5+** | Widen under dual-witness rule only |

### G3 scout posture

First differentials are **expected to look “bad”** relative to full Medusa. That is information
(map notes), not failure of the golden spine. Pytest hard-fails only on missing oracle/pin,
`golden.lx` compile halt, or scout-integrity (forgot to catalog a required gap kind).
Parity with Medusa is **not** claimed.

---

## Queue (locked)

See parent doc. Next after Medusa G3/G4 green: **Saleor → Cal.com → pretix**.
