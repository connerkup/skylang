# Medusa oracle excerpts (G3 scout)

**Pin source of truth:** [`../pin.json`](../pin.json)  
**Upstream:** https://github.com/medusajs/medusa  
**Tag:** `v2.18.0`  
**Commit:** `b574ef20cbd58bc6a3361a3da969070e6ca97846`  
**License:** MIT (Medusa OSS). Verbatim excerpts for differential reference only.

## Diff posture

**Schema-model excerpts** at the pin — inventory, cart line, product variant, stock-location, order (+ order line-item).

Scout auto-inventories every `model.*` field vs `golden.lx` (`field_inventory` in scout report).

**Does not include:** workflows/services, HTTP routes, module tests as oracle, admin/storefront, live runtime behavior.

Paths: `pin.json` → `oracle_files` / `upstream_oracle_paths`.

Harness: `python tooling/golden_scout.py` · docs: [`docs/GOLDEN_SCOUT_HARNESS_V0.1.md`](../../../docs/GOLDEN_SCOUT_HARNESS_V0.1.md).
