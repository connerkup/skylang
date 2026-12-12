#!/usr/bin/env python3
"""Golden scout harness — Medusa (extensible) dual-plane gap scout.

  python tooling/golden_scout.py              # write reports, exit 0 if integrity ok
  python tooling/golden_scout.py --check      # also require golden.lx compile
  python tooling/golden_scout.py --json-only

Scout posture: catalogued gaps are expected; they do not fail the run.
Hard-fail: missing pin/oracle/catalog, scout_integrity, or (--check) compile halt.

Field inventory: every ``model.`` field in pin oracle files is listed as
mapped/unmapped vs golden.lx (schema-model diff, not workflows/API/runtime).

Autofab: ``tooling/golden_autofab.py`` — see docs/GOLDEN_AUTOFAB_V0.1.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "examples" / "golden_medusa"
PIN_PATH = GOLDEN / "pin.json"
CATALOG_PATH = GOLDEN / "gap_catalog.json"
ORACLE = GOLDEN / "oracle"
REPORT_MD = GOLDEN / "g3_scout_report.md"
REPORT_JSON = GOLDEN / "g3_scout_report.json"

# Medusa model field: `name: model.` at line start (inside define body).
_MODEL_FIELD_RE = re.compile(r"(?m)^\s*([a-z][a-z0-9_]*)\s*:\s*model\.")


@dataclass
class Gap:
    kind: str
    detail: str
    gap_class: str = "spine"


@dataclass
class ScoutResult:
    subject: str
    pin_tag: str
    pin_commit: str
    covered: list[str] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    integrity_errors: list[str] = field(default_factory=list)
    field_inventory: list[dict] = field(default_factory=list)

    def add_gap(self, kind: str, detail: str, gap_class: str = "spine") -> None:
        self.gaps.append(Gap(kind, detail, gap_class))

    def add_covered(self, detail: str) -> None:
        self.covered.append(detail)

    @property
    def ok(self) -> bool:
        return not self.integrity_errors


def load_pin() -> dict:
    assert PIN_PATH.is_file(), f"missing {PIN_PATH}"
    return json.loads(PIN_PATH.read_text(encoding="utf-8"))


def load_catalog() -> dict:
    assert CATALOG_PATH.is_file(), f"missing {CATALOG_PATH}"
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def _oracle_text(parts: list[str]) -> str:
    path = ORACLE.joinpath(*parts)
    assert path.is_file(), f"missing oracle {path}"
    return path.read_text(encoding="utf-8")


def _loom_norm(lx: str) -> str:
    return re.sub(r"[^a-z0-9]", "", lx.lower())


def extract_oracle_fields(text: str) -> list[str]:
    """Return declared model field names from a Medusa model excerpt."""
    return sorted(set(_MODEL_FIELD_RE.findall(text)))


def _field_mapped(field_name: str, lx_n: str, covered_tokens: set[str]) -> bool:
    if field_name in covered_tokens:
        return True
    camel = field_name.replace("_", "")
    if camel in covered_tokens:
        return True
    return camel in lx_n


def run_scout() -> ScoutResult:
    pin = load_pin()
    catalog = load_catalog()
    lx_path = ROOT / pin["loom"]
    assert lx_path.is_file(), f"missing loom {lx_path}"
    lx = lx_path.read_text(encoding="utf-8")
    lx_n = _loom_norm(lx)

    out = ScoutResult(
        subject=pin["subject"],
        pin_tag=pin["tag"],
        pin_commit=pin["commit"],
    )

    for rel in pin["oracle_files"]:
        if not (ORACLE / rel).is_file():
            out.integrity_errors.append(f"missing oracle file {rel}")

    readme = ORACLE / "README.md"
    if readme.is_file():
        text = readme.read_text(encoding="utf-8")
        if pin["commit"] not in text or pin["tag"] not in text:
            out.integrity_errors.append("oracle README pin tag/commit mismatch")
    else:
        out.integrity_errors.append("missing oracle README.md")

    for check in catalog["covered_checks"]:
        otext = _oracle_text(check["oracle"])
        if check["oracle_token"] in otext and check["loom_token"] in lx:
            out.add_covered(check["detail"])
        else:
            out.integrity_errors.append(
                f"covered check failed: {check['id']} "
                f"(oracle_token={check['oracle_token']!r} loom_token={check['loom_token']!r})"
            )

    closed_kinds = {c["kind"] for c in catalog.get("closed_gaps", [])}
    kind_class = catalog.get("gap_kind_class", {})
    for kind in catalog["required_gap_kinds"]:
        if kind in closed_kinds:
            out.integrity_errors.append(
                f"gap {kind} listed in both required_gap_kinds and closed_gaps"
            )
            continue
        detail = catalog["gap_templates"][kind]
        if kind == "inventory_item_indirection":
            item = _oracle_text(["inventory", "inventory-item.ts"])
            detail = (
                detail
                + f" (oracle InventoryItem present: {('InventoryItem' in item)})"
            )
        if kind == "order_module":
            detail = detail + (
                f" (oracle order models present: "
                f"{(ORACLE / 'order' / 'order.ts').is_file()})"
            )
        out.add_gap(kind, detail, kind_class.get(kind, "spine"))

    covered_token_names = {c["oracle_token"] for c in catalog["covered_checks"]}
    covered_token_names |= {
        t.replace("_", "") for t in list(covered_token_names) if isinstance(t, str)
    }

    inv_cfg = catalog.get("field_inventory", {"enabled": True})
    ignore = set(inv_cfg.get("ignore_fields", ["id"]))
    if inv_cfg.get("enabled", True):
        for rel in pin["oracle_files"]:
            parts = rel.split("/")
            text = _oracle_text(parts)
            fields = [f for f in extract_oracle_fields(text) if f not in ignore]
            mapped = [
                f for f in fields if _field_mapped(f, lx_n, covered_token_names)
            ]
            unmapped = [f for f in fields if f not in mapped]
            out.field_inventory.append(
                {
                    "oracle": rel,
                    "field_count": len(fields),
                    "mapped_count": len(mapped),
                    "unmapped_count": len(unmapped),
                    "mapped": mapped,
                    "unmapped": unmapped,
                }
            )
            if unmapped:
                out.add_gap(
                    "oracle_fields_unmapped",
                    f"{rel}: unmapped model fields "
                    f"({len(unmapped)}/{len(fields)}): {', '.join(unmapped)}",
                    kind_class.get("oracle_fields_unmapped", "probe"),
                )

    kinds = {g.kind for g in out.gaps}
    for kind in catalog["required_gap_kinds"]:
        if kind in closed_kinds:
            continue
        if kind not in kinds:
            out.integrity_errors.append(f"missing required gap kind {kind}")

    return out


def write_reports(result: ScoutResult) -> None:
    pin = load_pin()
    payload = {
        "subject": result.subject,
        "pin_tag": result.pin_tag,
        "pin_commit": result.pin_commit,
        "loom": pin["loom"],
        "posture": "scout",
        "diff_posture": pin.get("diff_posture", "schema-model-excerpts"),
        "parity_claimed": False,
        "gaps_abort_spine": False,
        "ok": result.ok,
        "covered": list(result.covered),
        "closed_gaps": load_catalog().get("closed_gaps", []),
        "field_inventory": list(result.field_inventory),
        "gaps": [asdict(g) for g in result.gaps],
        "integrity_errors": list(result.integrity_errors),
    }
    REPORT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Medusa golden G3 scout report",
        "",
        f"**Pin:** `{result.pin_tag}` / `{result.pin_commit}`",
        f"**Loom:** `{pin['loom']}`",
        f"**Diff posture:** `{pin.get('diff_posture', 'schema-model-excerpts')}` "
        "(model field inventory; not workflows/API/runtime)",
        "",
        "Status: **scout** — gaps are expected; they do not abort the golden spine.",
        "Hard failures: missing pin/oracle/catalog, scout integrity, or compile halt (`--check`).",
        "Machine-readable twin: `g3_scout_report.json` (for autofab / Cursor SDK).",
        "",
        "## Covered (thin mappings)",
        "",
    ]
    for c in result.covered:
        lines.append(f"- {c}")
    closed = load_catalog().get("closed_gaps", [])
    if closed:
        lines.extend(["", "## Closed gaps (autofab / deliberate)", ""])
        for c in closed:
            lines.append(f"- **{c['kind']}:** {c.get('note', '')}")

    if result.field_inventory:
        lines.extend(["", "## Field inventory (schema-model diff)", ""])
        total_f = sum(i["field_count"] for i in result.field_inventory)
        total_m = sum(i["mapped_count"] for i in result.field_inventory)
        total_u = sum(i["unmapped_count"] for i in result.field_inventory)
        lines.append(
            f"**Totals:** {total_m}/{total_f} mapped · {total_u} unmapped "
            f"across {len(result.field_inventory)} oracle models."
        )
        lines.append("")
        for inv in result.field_inventory:
            lines.append(
                f"- `{inv['oracle']}`: {inv['mapped_count']}/{inv['field_count']} mapped"
            )
            if inv["unmapped"]:
                lines.append(f"  - unmapped: {', '.join(inv['unmapped'])}")

    lines.extend(["", "## Gaps (expected / informational)", ""])
    for g in result.gaps:
        klass = getattr(g, "gap_class", "spine")
        lines.append(f"- **{g.kind}** _{klass}_: {g.detail}")
    if result.integrity_errors:
        lines.extend(["", "## Scout integrity issues", ""])
        for err in result.integrity_errors:
            lines.append(f"- {err}")
    lines.append("")
    REPORT_MD.write_text("\n".join(lines), encoding="utf-8")


def check_compile() -> list[str]:
    sys.path.insert(0, str(ROOT / "src"))
    from skylang.loom.compile import compile_source

    pin = load_pin()
    lx_path = ROOT / pin["loom"]
    result = compile_source(
        lx_path.read_text(encoding="utf-8"),
        source_dir=lx_path.parent,
        run_surfaces=False,
    )
    if result.halted:
        return [f"golden.lx compile halted: {result.diagnostics[:3]}"]
    missing = [k for k in ("sql", "typescript", "openapi") if k not in result.emissions]
    if missing:
        return [f"golden.lx missing emissions: {missing}"]
    return []


def main() -> int:
    ap = argparse.ArgumentParser(description="Golden Medusa scout harness")
    ap.add_argument("--check", action="store_true", help="also compile golden.lx")
    ap.add_argument("--json-only", action="store_true", help="print JSON report to stdout")
    args = ap.parse_args()

    result = run_scout()
    if args.check:
        result.integrity_errors.extend(check_compile())
    write_reports(result)

    if args.json_only:
        print(REPORT_JSON.read_text(encoding="utf-8"))
    else:
        print(f"wrote {REPORT_MD.relative_to(ROOT)}")
        print(f"wrote {REPORT_JSON.relative_to(ROOT)}")
        inv = result.field_inventory
        if inv:
            total_f = sum(i["field_count"] for i in inv)
            total_m = sum(i["mapped_count"] for i in inv)
            print(
                f"covered={len(result.covered)} gaps={len(result.gaps)} "
                f"fields={total_m}/{total_f} mapped ok={result.ok}"
            )
        else:
            print(
                f"covered={len(result.covered)} gaps={len(result.gaps)} ok={result.ok}"
            )
        if result.integrity_errors:
            for err in result.integrity_errors:
                print(f"integrity: {err}", file=sys.stderr)

    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
