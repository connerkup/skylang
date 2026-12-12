# Golden autofab — ONE gap only

You are deepening the Medusa golden Loom spine in the SkyLang repo (`cwd`).

## Gap to close (ONLY this one)

- **kind:** `money_bignumber`
- **detail:** Medusa uses bigNumber for stock/price fields; golden.lx uses Int quantities only.

## Hard rules

- ONE gap only — do not close other gaps
- No view/surface/UI
- No Floor 11 / W densify unless gap explicitly claims Plane A
- Keep fabrics TypeScript; emit must still compile
- Update gap_catalog: remove from required_gap_kinds, append closed_gaps, add covered_checks if mapped
- Do not claim Medusa parity

## Files

- Edit `examples/golden_medusa/golden.lx` as needed for THIS gap.
- Update `examples/golden_medusa/gap_catalog.json`:
  - remove `money_bignumber` from `required_gap_kinds`
  - append to `closed_gaps` with kind + note
  - add a `covered_checks` entry if you mapped an oracle token
- Do **not** edit Plane A `plane_a/` unless this gap requires a construction claim (it does not for thin Plane B field gaps).
- Do **not** touch Saleor/Cal/pretix.
- Do **not** expand Language X grammar / Floor 11.

## Verify before finishing

```bash
python tooling/golden_scout.py --check
PYTHONPATH=src python -m pytest tests/test_golden_medusa_g2.py tests/test_golden_scout_harness.py -q
```

Stop after this one gap. Summarize what changed in ≤5 bullets.

## Scout report excerpt (context)

```json
{
  "subject": "medusa",
  "pin_tag": "v2.18.0",
  "pin_commit": "b574ef20cbd58bc6a3361a3da969070e6ca97846",
  "loom": "examples/golden_medusa/golden.lx",
  "posture": "scout",
  "parity_claimed": false,
  "gaps_abort_spine": false,
  "ok": true,
  "covered": [
    "InventoryLevel.stockedQuantity \u2194 stocked_quantity",
    "InventoryLevel.reservedQuantity \u2194 reserved_quantity",
    "available \u2248 stocked - reserved (Medusa computed available_quantity; Loom enforces via ensure, not a stored field)",
    "Reservation.quantity \u2194 ReservationItem.quantity",
    "CartLine.quantity \u2194 cart LineItem.quantity",
    "Variant.sku \u2194 ProductVariant.sku",
    "Reservation.cartLineId \u2194 ReservationItem.line_item_id",
    "Variant.allowBackorder \u2194 ProductVariant.allow_backorder (fields; bypass held)",
    "Reservation.allowBackorder \u2194 ReservationItem.allow_backorder (fields; bypass held)",
    "InventoryItem entity \u2194 Medusa InventoryItem module model",
    "InventoryLevel.inventoryItemId \u2194 InventoryLevel.inventory_item",
    "StockLocation + level.locationId \u2194 InventoryLevel.location_id",
    "Variant.deleted \u2194 soft-delete deleted_at posture (thin Int bit)",
    "InventoryLevel.metadata \u2194 oracle metadata (String stand-in for JSON)",
    "Reservation.metadata \u2194 ReservationItem.metadata (String stand-in)"
  ],
  "closed_gaps": [
    {
      "kind": "reservation_line_link",
      "closed_at": "2026-08-17",
      "note": "Reservation.cartLineId persisted; maps Medusa ReservationItem.line_item_id"
    },
    {
      "kind": "backorder_flag",
      "closed_at": "2026-08-17",
      "note": "Variant/Reservation.allowBackorder Int(0|1) mapped; INSUFFICIENT_AVAILABLE still fail-closed (behavioral soft-OR held \u2014 proof gate)"
    },
    {
      "kind": "inventory_item_indirection",
      "closed_at": "2026-08-17",
      "note": "InventoryLevel.inventoryItemId \u2192 InventoryItem.variantId (Medusa item indirection)"
    },
    {
      "kind": "location_model",
      "closed_at": "2026-08-17",
      "note": "StockLocation entity; ReserveStock resolves InventoryLevel.locationId"
    },
    {
      "kind": "soft_delete",
      "closed_at": "2026-08-17",
      "note": "Variant.deleted Int(0|1); ReserveStock rejects deleted variants (thin deleted_at)"
    },
    {
      "kind": "metadata_json",
      "closed_at": "2026-08-17",
      "note": "metadata: String on InventoryLevel + Reservation (thin JSON stand-in)"
    }
  ],
  "gaps": [
    {
      "kind": "money_bignumber",
      "detail": "Medusa uses bigNumber for stock/price fields; golden.lx uses Int quantities only."
    },
    {
      "kind": "cart_surface_area",
      "detail": "Medusa LineItem carries unit_price, tax, adjustments, product snapshots; CartLine is qty+variant only."
    },
    {
      "kind": "order_module",
      "detail": "Kernel pin includes order module; golden.lx has no Order entity yet (reserve-only spine)."
    },
    {
      "kind": "oracle_fields_unmapped",
      "detail": "inventory-level: unmapped oracle fields (scout): incoming_quantity"
    },
    {
      "kind": "oracle_fields_unmapped",
      "detail": "reservation-item: unmapped oracle fields (scout): external_id"
    },
    {
      "kind": "oracle_fields_unmapped",
      "detail": "line-item: unmapped oracle fields (scout): unit_price, title, requires_shipping"
    },
    {
      "kind": "oracle_fields_unmapped",
      "detail": "product-variant: unmapped oracle fields (scout): manage_inventory, barcode"
    }
  ],
  "integrity_errors": []
}

```
