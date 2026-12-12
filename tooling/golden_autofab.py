#!/usr/bin/env python3
"""Golden autofab — one-gap deepen/widen loop (Cursor SDK or local apply).

  PYTHONPATH=src python tooling/golden_autofab.py pick
  PYTHONPATH=src python tooling/golden_autofab.py verify
  PYTHONPATH=src python tooling/golden_autofab.py apply --gap reservation_line_link
  PYTHONPATH=src python tooling/golden_autofab.py run --gap reservation_line_link

See docs/GOLDEN_AUTOFAB_V0.1.md.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "examples" / "golden_medusa"
CATALOG_PATH = GOLDEN / "gap_catalog.json"
POLICY_PATH = GOLDEN / "autofab_policy.json"
REPORT_JSON = GOLDEN / "g3_scout_report.json"
LX_PATH = GOLDEN / "golden.lx"
AUTOFAB_DIR = GOLDEN / "autofab"
PICK_PATH = AUTOFAB_DIR / "last_pick.json"
PROMPT_PATH = AUTOFAB_DIR / "last_prompt.md"
RUN_PATH = AUTOFAB_DIR / "last_run.json"


def load_catalog() -> dict:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def save_catalog(catalog: dict) -> None:
    CATALOG_PATH.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")


def load_policy() -> dict:
    return json.loads(POLICY_PATH.read_text(encoding="utf-8"))


def open_gap_kinds(catalog: dict | None = None) -> list[str]:
    catalog = catalog or load_catalog()
    closed = {c["kind"] for c in catalog.get("closed_gaps", [])}
    return [k for k in catalog["required_gap_kinds"] if k not in closed]


def pick_gap(kind: str | None = None) -> dict:
    catalog = load_catalog()
    policy = load_policy()
    open_kinds = open_gap_kinds(catalog)
    hold = set(policy.get("hold", []))

    if kind:
        if kind not in catalog["gap_templates"]:
            raise SystemExit(f"unknown gap kind: {kind}")
        if kind not in open_kinds:
            raise SystemExit(f"gap not open (already closed or missing): {kind}")
        chosen = kind
    else:
        chosen = None
        for k in policy.get("priority", []):
            if k in open_kinds and k not in hold:
                chosen = k
                break
        if chosen is None:
            for k in open_kinds:
                if k not in hold:
                    chosen = k
                    break
        if chosen is None:
            raise SystemExit("no open gaps outside hold list")

    pick = {
        "picked_at": datetime.now(timezone.utc).isoformat(),
        "kind": chosen,
        "detail": catalog["gap_templates"][chosen],
        "hold_skipped": sorted(hold & set(open_kinds)),
        "open_remaining": [k for k in open_kinds if k != chosen],
        "rules": [
            "ONE gap only — do not close other gaps",
            "No view/surface/UI",
            "No Floor 11 / W densify unless gap explicitly claims Plane A",
            "Keep fabrics TypeScript; emit must still compile",
            "Update gap_catalog: remove from required_gap_kinds, append closed_gaps, add covered_checks if mapped",
            "Do not claim Medusa parity",
        ],
    }
    AUTOFAB_DIR.mkdir(parents=True, exist_ok=True)
    PICK_PATH.write_text(json.dumps(pick, indent=2) + "\n", encoding="utf-8")
    PROMPT_PATH.write_text(build_prompt(pick), encoding="utf-8")
    return pick


def build_prompt(pick: dict) -> str:
    report = ""
    if REPORT_JSON.is_file():
        report = REPORT_JSON.read_text(encoding="utf-8")[:4000]
    return f"""# Golden autofab — ONE gap only

You are deepening the Medusa golden Loom spine in the SkyLang repo (`cwd`).

## Gap to close (ONLY this one)

- **kind:** `{pick["kind"]}`
- **detail:** {pick["detail"]}

## Hard rules

{chr(10).join(f"- {r}" for r in pick["rules"])}

## Files

- Edit `examples/golden_medusa/golden.lx` as needed for THIS gap.
- Update `examples/golden_medusa/gap_catalog.json`:
  - remove `{pick["kind"]}` from `required_gap_kinds`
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
{report}
```
"""


def verify() -> int:
    policy = load_policy()
    scout = subprocess.run(
        [sys.executable, str(ROOT / "tooling" / "golden_scout.py"), "--check"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    print(scout.stdout, end="")
    if scout.stderr:
        print(scout.stderr, end="", file=sys.stderr)
    if scout.returncode != 0:
        print("verify: scout failed", file=sys.stderr)
        return scout.returncode

    tests = policy.get("verify", {}).get("pytest", [])
    pytest = subprocess.run(
        [sys.executable, "-m", "pytest", *tests, "-q"],
        cwd=str(ROOT),
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
    )
    print(pytest.stdout, end="")
    if pytest.stderr:
        print(pytest.stderr, end="", file=sys.stderr)
    if pytest.returncode != 0:
        print("verify: pytest failed", file=sys.stderr)
        return pytest.returncode
    print("verify: ok")
    return 0


def _close_gap_in_catalog(
    kind: str,
    *,
    note: str,
    covered: dict | None = None,
    extra_covered: list[dict] | None = None,
) -> None:
    catalog = load_catalog()
    if kind not in catalog["required_gap_kinds"]:
        raise SystemExit(f"gap {kind} not in required_gap_kinds")
    catalog["required_gap_kinds"] = [k for k in catalog["required_gap_kinds"] if k != kind]
    closed = catalog.setdefault("closed_gaps", [])
    if not any(c.get("kind") == kind for c in closed):
        closed.append(
            {
                "kind": kind,
                "closed_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "note": note,
            }
        )
    for entry in ([covered] if covered else []) + list(extra_covered or []):
        ids = {c["id"] for c in catalog["covered_checks"]}
        if entry["id"] not in ids:
            catalog["covered_checks"].append(entry)
        token = entry["oracle_token"]
        for probe in catalog.get("field_probes", []):
            if probe.get("oracle") == entry.get("oracle") and token in probe.get(
                "needles", []
            ):
                probe["needles"] = [n for n in probe["needles"] if n != token]
    save_catalog(catalog)


def apply_reservation_line_link() -> None:
    """Thin recipe: Reservation.cartLineId ↔ Medusa line_item_id."""
    src = LX_PATH.read_text(encoding="utf-8")
    needle = """  entity Reservation {
    id: UUID
    inventoryLevelId: UUID
    quantity: Int
    status: Enum(Open, Released)

    invariant PositiveQty: quantity > 0
  }"""
    replacement = """  entity Reservation {
    id: UUID
    inventoryLevelId: UUID
    cartLineId: UUID
    quantity: Int
    status: Enum(Open, Released)

    invariant PositiveQty: quantity > 0
  }"""
    res_block = src.split("entity Reservation")[1].split("entity ")[0]
    if "cartLineId: UUID" not in res_block:
        if needle not in src:
            raise SystemExit("apply: Reservation entity block not found for patch")
        src = src.replace(needle, replacement, 1)

    old_ctor = """      reservation = Reservation(
        id: UUID.generate(),
        inventoryLevelId: inventoryLevelId,
        quantity: quantity,
        status: Open
      )"""
    new_ctor = """      reservation = Reservation(
        id: UUID.generate(),
        inventoryLevelId: inventoryLevelId,
        cartLineId: cartLineId,
        quantity: quantity,
        status: Open
      )"""
    if "cartLineId: cartLineId" not in src:
        if old_ctor not in src:
            raise SystemExit("apply: Reservation constructor block not found")
        src = src.replace(old_ctor, new_ctor, 1)

    LX_PATH.write_text(src, encoding="utf-8")
    _close_gap_in_catalog(
        "reservation_line_link",
        note="Reservation.cartLineId persisted; maps Medusa ReservationItem.line_item_id",
        covered={
            "id": "reservation_line",
            "oracle": ["inventory", "reservation-item.ts"],
            "oracle_token": "line_item_id",
            "loom_token": "cartLineId",
            "detail": "Reservation.cartLineId ↔ ReservationItem.line_item_id",
        },
    )


def apply_backorder_flag() -> None:
    """Map allow_backorder fields; insufficient still fail-closed (proof gate)."""
    src = LX_PATH.read_text(encoding="utf-8")
    if "allowBackorder: Int" not in src.split("entity Variant")[1].split("entity ")[0]:
        old = """  entity Variant {
    id: UUID
    sku: String

    invariant SkuNonEmpty: sku != ""
  }"""
        new = """  entity Variant {
    id: UUID
    sku: String
    allowBackorder: Int

    invariant SkuNonEmpty: sku != ""
    invariant BackorderBit: allowBackorder >= 0
    invariant BackorderBitMax: allowBackorder <= 1
  }"""
        if old not in src:
            raise SystemExit("apply: Variant block not found")
        src = src.replace(old, new, 1)

    res_block = src.split("entity Reservation")[1].split("entity ")[0]
    if "allowBackorder: Int" not in res_block:
        # insert field before status
        if "    status: Enum(Open, Released)" not in res_block:
            raise SystemExit("apply: Reservation status field missing")
        src = src.replace(
            """  entity Reservation {
    id: UUID
    inventoryLevelId: UUID
    cartLineId: UUID
    quantity: Int
    status: Enum(Open, Released)

    invariant PositiveQty: quantity > 0
  }""",
            """  entity Reservation {
    id: UUID
    inventoryLevelId: UUID
    cartLineId: UUID
    quantity: Int
    allowBackorder: Int
    status: Enum(Open, Released)

    invariant PositiveQty: quantity > 0
    invariant ResBackorderBit: allowBackorder >= 0
    invariant ResBackorderBitMax: allowBackorder <= 1
  }""",
            1,
        )

    if "allowBackorder: variant.allowBackorder" not in src:
        old_ctor = """      reservation = Reservation(
        id: UUID.generate(),
        inventoryLevelId: inventoryLevelId,
        cartLineId: cartLineId,
        quantity: quantity,
        status: Open
      )"""
        new_ctor = """      variant = CommerceDb.get(Variant, line.variantId) else reject("VARIANT_NOT_FOUND")
      reservation = Reservation(
        id: UUID.generate(),
        inventoryLevelId: inventoryLevelId,
        cartLineId: cartLineId,
        quantity: quantity,
        allowBackorder: variant.allowBackorder,
        status: Open
      )"""
        if old_ctor not in src:
            raise SystemExit("apply: Reservation ctor not found for backorder")
        src = src.replace(old_ctor, new_ctor, 1)

    LX_PATH.write_text(src, encoding="utf-8")
    _close_gap_in_catalog(
        "backorder_flag",
        note=(
            "Variant/Reservation.allowBackorder Int(0|1) mapped; "
            "INSUFFICIENT_AVAILABLE still fail-closed "
            "(behavioral soft-OR held — proof gate)"
        ),
        covered={
            "id": "variant_backorder",
            "oracle": ["product", "product-variant.ts"],
            "oracle_token": "allow_backorder",
            "loom_token": "allowBackorder",
            "detail": "Variant.allowBackorder ↔ ProductVariant.allow_backorder (fields; bypass held)",
        },
        extra_covered=[
            {
                "id": "reservation_backorder",
                "oracle": ["inventory", "reservation-item.ts"],
                "oracle_token": "allow_backorder",
                "loom_token": "allowBackorder",
                "detail": "Reservation.allowBackorder ↔ ReservationItem.allow_backorder (fields; bypass held)",
            }
        ],
    )


def apply_inventory_item_indirection() -> None:
    """InventoryLevel → InventoryItem → Variant (Medusa shape)."""
    src = LX_PATH.read_text(encoding="utf-8")
    if "entity InventoryItem" not in src:
        old = """  // packages/modules/inventory — InventoryLevel quantities
  entity InventoryLevel {
    id: UUID
    variantId: UUID
    locationId: UUID
    stockedQuantity: Int
    reservedQuantity: Int

    invariant NonNegativeStocked: stockedQuantity >= 0
    invariant NonNegativeReserved: reservedQuantity >= 0
    // available ≈ stocked - reserved (Medusa computed available_quantity)
    invariant ReservedNotAboveStocked: reservedQuantity <= stockedQuantity
  }
"""
        new = """  // packages/modules/inventory — InventoryItem (level parent)
  entity InventoryItem {
    id: UUID
    variantId: UUID
    sku: String

    invariant ItemSkuNonEmpty: sku != ""
  }

  // packages/modules/inventory — InventoryLevel quantities
  entity InventoryLevel {
    id: UUID
    inventoryItemId: UUID
    locationId: UUID
    stockedQuantity: Int
    reservedQuantity: Int

    invariant NonNegativeStocked: stockedQuantity >= 0
    invariant NonNegativeReserved: reservedQuantity >= 0
    // available ≈ stocked - reserved (Medusa computed available_quantity)
    invariant ReservedNotAboveStocked: reservedQuantity <= stockedQuantity
  }
"""
        if old not in src:
            raise SystemExit("apply: InventoryLevel block not found for indirection")
        src = src.replace(old, new, 1)

    if "InventoryItem," not in src and "InventoryItem>" not in src:
        src = src.replace(
            "Relational<Variant, InventoryLevel, Reservation, CartLine>",
            "Relational<Variant, InventoryItem, InventoryLevel, Reservation, CartLine>",
            1,
        )
        # after StockLocation may already be present
        src = src.replace(
            "Relational<Variant, InventoryLevel, Reservation, CartLine, StockLocation>",
            "Relational<Variant, InventoryItem, InventoryLevel, Reservation, CartLine, StockLocation>",
            1,
        )

    if "level.inventoryItemId" not in src:
        old_ens = """      ensure level.variantId == line.variantId else reject("VARIANT_MISMATCH")
"""
        new_ens = """      item = CommerceDb.get(InventoryItem, level.inventoryItemId) else reject("ITEM_NOT_FOUND")
      ensure item.variantId == line.variantId else reject("VARIANT_MISMATCH")
"""
        if old_ens not in src:
            raise SystemExit("apply: VARIANT_MISMATCH ensure not found")
        src = src.replace(old_ens, new_ens, 1)

    LX_PATH.write_text(src, encoding="utf-8")
    _close_gap_in_catalog(
        "inventory_item_indirection",
        note="InventoryLevel.inventoryItemId → InventoryItem.variantId (Medusa item indirection)",
        covered={
            "id": "inventory_item",
            "oracle": ["inventory", "inventory-item.ts"],
            "oracle_token": "InventoryItem",
            "loom_token": "entity InventoryItem",
            "detail": "InventoryItem entity ↔ Medusa InventoryItem module model",
        },
        extra_covered=[
            {
                "id": "level_item_id",
                "oracle": ["inventory", "inventory-level.ts"],
                "oracle_token": "inventory_item",
                "loom_token": "inventoryItemId",
                "detail": "InventoryLevel.inventoryItemId ↔ InventoryLevel.inventory_item",
            }
        ],
    )


def apply_location_model() -> None:
    """StockLocation entity; ReserveStock resolves level.locationId."""
    src = LX_PATH.read_text(encoding="utf-8")
    if "entity StockLocation" not in src:
        anchor = "  // packages/modules/inventory — InventoryLevel quantities\n"
        if "entity InventoryItem" in src:
            anchor = "  // packages/modules/inventory — InventoryItem (level parent)\n"
        insert = """  // packages/modules/stock-location — thin location identity
  entity StockLocation {
    id: UUID
    name: String

    invariant LocationNameNonEmpty: name != ""
  }

"""
        if anchor not in src:
            raise SystemExit("apply: location insert anchor not found")
        src = src.replace(anchor, insert + anchor, 1)

    if "StockLocation>" not in src and ", StockLocation>" not in src:
        for old, new in [
            (
                "Relational<Variant, InventoryItem, InventoryLevel, Reservation, CartLine>",
                "Relational<Variant, InventoryItem, InventoryLevel, Reservation, CartLine, StockLocation>",
            ),
            (
                "Relational<Variant, InventoryLevel, Reservation, CartLine>",
                "Relational<Variant, InventoryLevel, Reservation, CartLine, StockLocation>",
            ),
        ]:
            if old in src:
                src = src.replace(old, new, 1)
                break
        else:
            raise SystemExit("apply: store Relational<> not found for StockLocation")

    if 'reject("LOC_NOT_FOUND")' not in src:
        old = """      level = CommerceDb.get(InventoryLevel, inventoryLevelId) else reject("LEVEL_NOT_FOUND")
      line = CommerceDb.get(CartLine, cartLineId) else reject("CART_LINE_NOT_FOUND")
"""
        new = """      level = CommerceDb.get(InventoryLevel, inventoryLevelId) else reject("LEVEL_NOT_FOUND")
      line = CommerceDb.get(CartLine, cartLineId) else reject("CART_LINE_NOT_FOUND")
      loc = CommerceDb.get(StockLocation, level.locationId) else reject("LOC_NOT_FOUND")
"""
        if old not in src:
            raise SystemExit("apply: ReserveStock gets not found for location")
        src = src.replace(old, new, 1)

    LX_PATH.write_text(src, encoding="utf-8")
    _close_gap_in_catalog(
        "location_model",
        note="StockLocation entity; ReserveStock resolves InventoryLevel.locationId",
        covered={
            "id": "stock_location",
            "oracle": ["inventory", "inventory-level.ts"],
            "oracle_token": "location_id",
            "loom_token": "entity StockLocation",
            "detail": "StockLocation + level.locationId ↔ InventoryLevel.location_id",
        },
    )


def apply_soft_delete() -> None:
    """Thin deleted Int(0|1) on Variant; reject soft-deleted variants."""
    src = LX_PATH.read_text(encoding="utf-8")
    var_block = src.split("entity Variant")[1].split("entity ")[0]
    if "deleted: Int" not in var_block:
        # Variant may already have allowBackorder
        if "allowBackorder: Int" in var_block:
            old = """  entity Variant {
    id: UUID
    sku: String
    allowBackorder: Int

    invariant SkuNonEmpty: sku != ""
    invariant BackorderBit: allowBackorder >= 0
    invariant BackorderBitMax: allowBackorder <= 1
  }"""
            new = """  entity Variant {
    id: UUID
    sku: String
    allowBackorder: Int
    deleted: Int

    invariant SkuNonEmpty: sku != ""
    invariant BackorderBit: allowBackorder >= 0
    invariant BackorderBitMax: allowBackorder <= 1
    invariant VariantDeletedBit: deleted >= 0
    invariant VariantDeletedBitMax: deleted <= 1
  }"""
        else:
            old = """  entity Variant {
    id: UUID
    sku: String

    invariant SkuNonEmpty: sku != ""
  }"""
            new = """  entity Variant {
    id: UUID
    sku: String
    deleted: Int

    invariant SkuNonEmpty: sku != ""
    invariant VariantDeletedBit: deleted >= 0
    invariant VariantDeletedBitMax: deleted <= 1
  }"""
        if old not in src:
            raise SystemExit("apply: Variant block not found for soft_delete")
        src = src.replace(old, new, 1)

    if 'reject("VARIANT_DELETED")' not in src:
        marker = 'line = CommerceDb.get(CartLine, cartLineId) else reject("CART_LINE_NOT_FOUND")\n'
        if 'reject("LOC_NOT_FOUND")' in src:
            marker = 'loc = CommerceDb.get(StockLocation, level.locationId) else reject("LOC_NOT_FOUND")\n'
        if marker not in src:
            raise SystemExit("apply: soft_delete insert marker not found")
        insert = (
            marker
            + '      liveVariant = CommerceDb.get(Variant, line.variantId) else reject("VARIANT_NOT_FOUND")\n'
            + '      ensure liveVariant.deleted == 0 else reject("VARIANT_DELETED")\n'
        )
        src = src.replace(marker, insert, 1)

    LX_PATH.write_text(src, encoding="utf-8")
    _close_gap_in_catalog(
        "soft_delete",
        note="Variant.deleted Int(0|1); ReserveStock rejects deleted variants (thin deleted_at)",
        covered={
            "id": "variant_deleted",
            "oracle": ["product", "product-variant.ts"],
            "oracle_token": "deleted_at",
            "loom_token": "deleted",
            "detail": "Variant.deleted ↔ soft-delete deleted_at posture (thin Int bit)",
        },
    )


def apply_metadata_json() -> None:
    """Thin metadata: String on InventoryLevel + Reservation."""
    src = LX_PATH.read_text(encoding="utf-8")
    level_block = src.split("entity InventoryLevel")[1].split("entity ")[0]
    if "metadata: String" not in level_block:
        # find reservedQuantity / invariants head
        if "incomingQuantity" in level_block:
            raise SystemExit("apply: unexpected incomingQuantity already present")
        old_frag = "    reservedQuantity: Int\n\n    invariant NonNegativeStocked:"
        new_frag = "    reservedQuantity: Int\n    metadata: String\n\n    invariant NonNegativeStocked:"
        if old_frag not in src:
            old_frag = "    reservedQuantity: Int\n\n    invariant NonNegativeStocked: stockedQuantity >= 0"
            new_frag = "    reservedQuantity: Int\n    metadata: String\n\n    invariant NonNegativeStocked: stockedQuantity >= 0"
        if old_frag not in src:
            raise SystemExit("apply: InventoryLevel reservedQuantity frag not found")
        src = src.replace(old_frag, new_frag, 1)

    res_block = src.split("entity Reservation")[1].split("entity ")[0]
    if "metadata: String" not in res_block:
        if "allowBackorder: Int" in res_block:
            old = """    quantity: Int
    allowBackorder: Int
    status: Enum(Open, Released)"""
            new = """    quantity: Int
    allowBackorder: Int
    metadata: String
    status: Enum(Open, Released)"""
        else:
            old = """    quantity: Int
    status: Enum(Open, Released)"""
            new = """    quantity: Int
    metadata: String
    status: Enum(Open, Released)"""
        if old not in src:
            raise SystemExit("apply: Reservation fields not found for metadata")
        src = src.replace(old, new, 1)

    if "metadata: \"\"" not in src and 'metadata: ""' not in src:
        # patch ctor — several possible shapes
        patterns = [
            (
                """        quantity: quantity,
        allowBackorder: variant.allowBackorder,
        status: Open""",
                """        quantity: quantity,
        allowBackorder: variant.allowBackorder,
        metadata: "",
        status: Open""",
            ),
            (
                """        quantity: quantity,
        status: Open""",
                """        quantity: quantity,
        metadata: "",
        status: Open""",
            ),
        ]
        for old, new in patterns:
            if old in src:
                src = src.replace(old, new, 1)
                break
        else:
            raise SystemExit("apply: Reservation ctor not found for metadata")

    LX_PATH.write_text(src, encoding="utf-8")
    _close_gap_in_catalog(
        "metadata_json",
        note="metadata: String on InventoryLevel + Reservation (thin JSON stand-in)",
        covered={
            "id": "level_metadata",
            "oracle": ["inventory", "inventory-level.ts"],
            "oracle_token": "metadata",
            "loom_token": "metadata",
            "detail": "InventoryLevel.metadata ↔ oracle metadata (String stand-in for JSON)",
        },
        extra_covered=[
            {
                "id": "reservation_metadata",
                "oracle": ["inventory", "reservation-item.ts"],
                "oracle_token": "metadata",
                "loom_token": "metadata",
                "detail": "Reservation.metadata ↔ ReservationItem.metadata (String stand-in)",
            }
        ],
    )


APPLY_RECIPES = {
    "reservation_line_link": apply_reservation_line_link,
    "backorder_flag": apply_backorder_flag,
    "inventory_item_indirection": apply_inventory_item_indirection,
    "location_model": apply_location_model,
    "soft_delete": apply_soft_delete,
    "metadata_json": apply_metadata_json,
}


def cmd_apply(kind: str) -> int:
    if kind not in APPLY_RECIPES:
        raise SystemExit(
            f"no local apply recipe for {kind!r}; use: {sorted(APPLY_RECIPES)}"
        )
    pick_gap(kind)
    APPLY_RECIPES[kind]()
    AUTOFAB_DIR.mkdir(parents=True, exist_ok=True)
    RUN_PATH.write_text(
        json.dumps(
            {
                "mode": "apply",
                "kind": kind,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "status": "applied",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"applied {kind}")
    return verify()


def cmd_loop(*, stop_after: int | None = None) -> int:
    """Apply remaining priority recipes one gap at a time with verify."""
    policy = load_policy()
    hold = set(policy.get("hold", []))
    applied: list[str] = []
    while True:
        open_kinds = open_gap_kinds()
        nxt = None
        for k in policy.get("priority", []):
            if k in open_kinds and k not in hold and k in APPLY_RECIPES:
                nxt = k
                break
        if nxt is None:
            print(f"loop done; applied={applied}")
            return 0
        print(f"--- autofab loop: {nxt} ---")
        rc = cmd_apply(nxt)
        if rc != 0:
            print(f"loop halted on {nxt} rc={rc}", file=sys.stderr)
            return rc
        applied.append(nxt)
        if stop_after is not None and len(applied) >= stop_after:
            print(f"loop stop_after={stop_after}; applied={applied}")
            return 0


def cmd_run(kind: str | None, model: str | None) -> int:
    pick = pick_gap(kind)
    policy = load_policy()
    model = model or policy.get("sdk", {}).get("model", "composer-2.5")
    api_key = os.environ.get("CURSOR_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("CURSOR_API_KEY not set (needed for run)")

    try:
        from cursor_sdk import Agent, AgentOptions, CursorAgentError, LocalAgentOptions
    except ImportError as exc:
        raise SystemExit(
            "cursor-sdk not installed; pip install cursor-sdk (or use apply/verify)"
        ) from exc

    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    print(f"autofab run kind={pick['kind']} model={model}")
    try:
        result = Agent.prompt(
            prompt,
            AgentOptions(
                api_key=api_key,
                model=model,
                local=LocalAgentOptions(cwd=str(ROOT)),
            ),
        )
    except CursorAgentError as err:
        print(
            f"startup failed: {err.message} retryable={err.is_retryable}",
            file=sys.stderr,
        )
        return 1

    status = getattr(result, "status", None)
    run_id = getattr(result, "id", None)
    AUTOFAB_DIR.mkdir(parents=True, exist_ok=True)
    RUN_PATH.write_text(
        json.dumps(
            {
                "mode": "sdk",
                "kind": pick["kind"],
                "model": model,
                "run_id": run_id,
                "status": status,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "result_text": (getattr(result, "result", None) or "")[:4000],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"sdk status={status} run_id={run_id}")
    if status == "error":
        return 2
    return verify()


def main() -> int:
    ap = argparse.ArgumentParser(description="Golden Medusa autofab")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_pick = sub.add_parser("pick", help="pick one gap and write prompt")
    p_pick.add_argument("--gap", default=None)

    sub.add_parser("verify", help="scout --check + golden pytest")

    p_apply = sub.add_parser("apply", help="apply local recipe for one gap")
    p_apply.add_argument("--gap", required=True)

    p_run = sub.add_parser("run", help="Cursor SDK Agent.prompt one-shot")
    p_run.add_argument("--gap", default=None)
    p_run.add_argument("--model", default=None)

    p_loop = sub.add_parser("loop", help="apply remaining priority recipes one-by-one")
    p_loop.add_argument("--stop-after", type=int, default=None)

    args = ap.parse_args()
    if args.cmd == "pick":
        pick = pick_gap(args.gap)
        print(f"picked {pick['kind']}")
        print(f"wrote {PICK_PATH.relative_to(ROOT)}")
        print(f"wrote {PROMPT_PATH.relative_to(ROOT)}")
        return 0
    if args.cmd == "verify":
        return verify()
    if args.cmd == "apply":
        return cmd_apply(args.gap)
    if args.cmd == "run":
        return cmd_run(args.gap, args.model)
    if args.cmd == "loop":
        return cmd_loop(stop_after=args.stop_after)
    raise SystemExit(f"unknown cmd {args.cmd}")


if __name__ == "__main__":
    raise SystemExit(main())
