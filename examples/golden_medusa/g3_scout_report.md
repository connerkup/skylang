# Medusa golden G3 scout report

**Pin:** `v2.18.0` / `b574ef20cbd58bc6a3361a3da969070e6ca97846`
**Loom:** `examples/golden_medusa/golden.lx`
**Diff posture:** `schema-model-excerpts` (model field inventory; not workflows/API/runtime)

Status: **scout** — gaps are expected; they do not abort the golden spine.
Hard failures: missing pin/oracle/catalog, scout integrity, or compile halt (`--check`).
Machine-readable twin: `g3_scout_report.json` (for autofab / Cursor SDK).

## Covered (thin mappings)

- InventoryLevel.stockedQuantity ↔ stocked_quantity
- InventoryLevel.reservedQuantity ↔ reserved_quantity
- available ≈ stocked - reserved (Medusa computed available_quantity; Loom enforces via ensure, not a stored field)
- Reservation.quantity ↔ ReservationItem.quantity
- CartLine.quantity ↔ cart LineItem.quantity
- Variant.sku ↔ ProductVariant.sku
- Reservation.cartLineId ↔ ReservationItem.line_item_id
- Variant.allowBackorder ↔ ProductVariant.allow_backorder (fields; bypass held)
- Reservation.allowBackorder ↔ ReservationItem.allow_backorder (fields; bypass held)
- InventoryItem entity ↔ Medusa InventoryItem module model
- InventoryLevel.inventoryItemId ↔ InventoryLevel.inventory_item
- StockLocation + level.locationId ↔ InventoryLevel.location_id
- Variant.deleted ↔ soft-delete deleted_at posture (thin Int bit)
- InventoryLevel.metadata ↔ oracle metadata (String stand-in for JSON)
- Reservation.metadata ↔ ReservationItem.metadata (String stand-in)
- InventoryLevel stocked/reserved Quantity ↔ Medusa bigNumber stock counts (Currency covers money)
- StockLocation entity ↔ stock-location module StockLocation model
- Order model oracle vendored (loom still reserve-only — expressiveness hold)

## Closed gaps (autofab / deliberate)

- **reservation_line_link:** Reservation.cartLineId persisted; maps Medusa ReservationItem.line_item_id
- **backorder_flag:** Variant/Reservation.allowBackorder Int(0|1) mapped; INSUFFICIENT_AVAILABLE still fail-closed (behavioral soft-OR held — proof gate)
- **inventory_item_indirection:** InventoryLevel.inventoryItemId → InventoryItem.variantId (Medusa item indirection)
- **location_model:** StockLocation entity; ReserveStock resolves InventoryLevel.locationId
- **soft_delete:** Variant.deleted Int(0|1); ReserveStock rejects deleted variants (thin deleted_at)
- **metadata_json:** metadata: String on InventoryLevel + Reservation (thin JSON stand-in)
- **money_bignumber:** Currency (money) already in tower; Quantity landed for Medusa bigNumber stock counts — golden.lx uses Quantity for stocked/reserved/line qty

## Field inventory (schema-model diff)

**Totals:** 39/141 mapped · 102 unmapped across 8 oracle models.

- `inventory/inventory-level.ts`: 6/7 mapped
  - unmapped: incoming_quantity
- `inventory/reservation-item.ts`: 5/9 mapped
  - unmapped: created_by, description, external_id, raw_quantity
- `inventory/inventory-item.ts`: 5/18 mapped
  - unmapped: description, height, hs_code, location_levels, material, mid_code, origin_country, requires_shipping, reservation_items, thumbnail, title, weight, width
- `cart/line-item.ts`: 8/39 mapped
  - unmapped: adjustments, compare_at_unit_price, discount_tax_total, discount_total, is_custom_price, is_discountable, is_giftcard, is_tax_inclusive, item_subtotal, item_tax_total, item_total, original_subtotal, original_tax_total, original_total, product_collection, product_description, product_handle, product_id, product_subtitle, product_title, product_type, product_type_id, requires_shipping, subtitle, tax_lines, tax_total, thumbnail, title, variant_barcode, variant_option_values, variant_title
- `product/product-variant.ts`: 5/20 mapped
  - unmapped: barcode, height, hs_code, images, manage_inventory, material, mid_code, options, origin_country, thumbnail, title, upc, variant_rank, weight, width
- `stock-location/stock-location.ts`: 2/2 mapped
- `order/order.ts`: 4/20 mapped
  - unmapped: canceled_at, credit_lines, currency_code, custom_display_id, customer_id, display_id, is_draft_order, locale, no_notification, region_id, returns, sales_channel_id, shipping_methods, summary, transactions, version
- `order/line-item.ts`: 4/26 mapped
  - unmapped: adjustments, compare_at_unit_price, is_custom_price, is_discountable, is_giftcard, is_tax_inclusive, product_collection, product_description, product_handle, product_id, product_subtitle, product_title, product_type, product_type_id, requires_shipping, subtitle, tax_lines, thumbnail, title, variant_barcode, variant_option_values, variant_title

## Gaps (expected / informational)

- **cart_surface_area** _expressiveness_: Expressiveness: Medusa LineItem (unit_price, tax, adjustments, snapshots) vs CartLine qty+variant — needs richer Loom entity/contract surface for 1-1.
- **order_module** _expressiveness_: Expressiveness: pinned order module vs reserve-only spine — Order/OrderLineItem oracle models vendored; needs Order/placement vocabulary Loom can say and emit/seal honestly for 1-1. (oracle order models present: True)
- **oracle_fields_unmapped** _probe_: inventory/inventory-level.ts: unmapped model fields (1/7): incoming_quantity
- **oracle_fields_unmapped** _probe_: inventory/reservation-item.ts: unmapped model fields (4/9): created_by, description, external_id, raw_quantity
- **oracle_fields_unmapped** _probe_: inventory/inventory-item.ts: unmapped model fields (13/18): description, height, hs_code, location_levels, material, mid_code, origin_country, requires_shipping, reservation_items, thumbnail, title, weight, width
- **oracle_fields_unmapped** _probe_: cart/line-item.ts: unmapped model fields (31/39): adjustments, compare_at_unit_price, discount_tax_total, discount_total, is_custom_price, is_discountable, is_giftcard, is_tax_inclusive, item_subtotal, item_tax_total, item_total, original_subtotal, original_tax_total, original_total, product_collection, product_description, product_handle, product_id, product_subtitle, product_title, product_type, product_type_id, requires_shipping, subtitle, tax_lines, tax_total, thumbnail, title, variant_barcode, variant_option_values, variant_title
- **oracle_fields_unmapped** _probe_: product/product-variant.ts: unmapped model fields (15/20): barcode, height, hs_code, images, manage_inventory, material, mid_code, options, origin_country, thumbnail, title, upc, variant_rank, weight, width
- **oracle_fields_unmapped** _probe_: order/order.ts: unmapped model fields (16/20): canceled_at, credit_lines, currency_code, custom_display_id, customer_id, display_id, is_draft_order, locale, no_notification, region_id, returns, sales_channel_id, shipping_methods, summary, transactions, version
- **oracle_fields_unmapped** _probe_: order/line-item.ts: unmapped model fields (22/26): adjustments, compare_at_unit_price, is_custom_price, is_discountable, is_giftcard, is_tax_inclusive, product_collection, product_description, product_handle, product_id, product_subtitle, product_title, product_type, product_type_id, requires_shipping, subtitle, tax_lines, thumbnail, title, variant_barcode, variant_option_values, variant_title
