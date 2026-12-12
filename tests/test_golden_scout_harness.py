"""Golden Medusa scout harness tests — spine integrity, not Medusa parity.

Uses tooling/golden_scout.py. Gaps are expected. See docs/GOLDEN_SCOUT_HARNESS_V0.1.md.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "examples" / "golden_medusa"
SCOUT = ROOT / "tooling" / "golden_scout.py"


def _run_scout(*extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCOUT), *extra],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )


def test_harness_pin_and_catalog_exist():
    pin = json.loads((GOLDEN / "pin.json").read_text(encoding="utf-8"))
    catalog = json.loads((GOLDEN / "gap_catalog.json").read_text(encoding="utf-8"))
    assert pin["commit"].startswith("b574ef20")
    assert pin["tag"] == "v2.18.0"
    closed = catalog.get("closed_gaps", [])
    assert len(catalog["required_gap_kinds"]) + len(closed) >= 8
    assert len(catalog["covered_checks"]) >= 4
    assert len(closed) >= 1


def test_harness_scout_exits_zero_and_writes_reports():
    proc = _run_scout()
    assert proc.returncode == 0, proc.stderr
    report_md = GOLDEN / "g3_scout_report.md"
    report_json = GOLDEN / "g3_scout_report.json"
    assert report_md.is_file()
    assert report_json.is_file()
    data = json.loads(report_json.read_text(encoding="utf-8"))
    assert data["parity_claimed"] is False
    assert data["gaps_abort_spine"] is False
    assert data["ok"] is True
    assert len(data["covered"]) >= 4
    kinds = {g["kind"] for g in data["gaps"]}
    assert "order_module" in kinds
    assert "cart_surface_area" in kinds
    assert "money_bignumber" not in kinds
    closed = {c["kind"] for c in json.loads((GOLDEN / "gap_catalog.json").read_text())["closed_gaps"]}
    assert "money_bignumber" in closed
    assert "field_inventory" in data
    assert len(data["field_inventory"]) >= 8
    assert any(i["oracle"].startswith("order/") for i in data["field_inventory"])
    assert "Field inventory" in report_md.read_text(encoding="utf-8")
    assert "do not abort" in report_md.read_text(encoding="utf-8").lower()


def test_harness_oracle_includes_order_and_stock_location():
    pin = json.loads((GOLDEN / "pin.json").read_text(encoding="utf-8"))
    assert "order/order.ts" in pin["oracle_files"]
    assert "stock-location/stock-location.ts" in pin["oracle_files"]
    for rel in ("order/order.ts", "order/line-item.ts", "stock-location/stock-location.ts"):
        assert (GOLDEN / "oracle" / rel).is_file()


def test_harness_scout_check_compiles_golden():
    proc = _run_scout("--check")
    assert proc.returncode == 0, proc.stderr + proc.stdout


def test_harness_docs_mark_scout_sprint_complete():
    harness = (ROOT / "docs" / "GOLDEN_SCOUT_HARNESS_V0.1.md").read_text(encoding="utf-8")
    assert "scout sprint" in harness.lower() or "Harness" in harness
    assert "autofab" in harness.lower()
    assert "parity" in harness.lower()
    kernel = (ROOT / "docs" / "GOLDEN_KERNEL_MEDUSA.md").read_text(encoding="utf-8")
    assert "G3" in kernel and "scout" in kernel.lower()
