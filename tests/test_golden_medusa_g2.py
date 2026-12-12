"""Golden Medusa G2 — thin golden.lx compiles on emit track.

See docs/GOLDEN_KERNEL_MEDUSA.md · examples/golden_medusa/.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "golden_medusa" / "golden.lx"
PIN = ROOT / "docs" / "GOLDEN_KERNEL_MEDUSA.md"
SUBJECT = ROOT / "docs" / "GOLDEN_SUBJECT_V0.1.md"


def _compile():
    return compile_source(
        FIXTURE.read_text(encoding="utf-8"),
        source_dir=FIXTURE.parent,
        run_surfaces=False,
    )


def test_g2_pin_doc_names_medusa_sha():
    text = PIN.read_text(encoding="utf-8")
    assert "b574ef20cbd58bc6a3361a3da969070e6ca97846" in text
    assert "v2.18.0" in text
    assert "packages/modules/inventory/" in text


def test_g2_queue_lists_medusa_first():
    text = SUBJECT.read_text(encoding="utf-8")
    assert "Medusa" in text and "Saleor" in text
    assert "G2" in text or "golden.lx" in text


def test_g2_golden_lx_has_no_view_declares_fabric():
    src = FIXTURE.read_text(encoding="utf-8")
    assert "\n  view " not in src
    assert "\n  surface " not in src
    assert "fabrics TypeScript" in src
    assert "ReserveStock" in src
    assert "guarantee: Atomic, ExactlyOnce" in src
    assert "INSUFFICIENT_AVAILABLE" in src


def test_g2_compiles_sql_outbox_ts_openapi():
    result = _compile()
    assert not result.halted, result.diagnostics
    assert result.verify.passed
    assert result.guarantees.passed
    assert "sql" in result.emissions and "lx_outbox" in result.emissions["sql"]
    assert "typescript" in result.emissions and "reserveStockRouter" in result.emissions["typescript"]
    assert "dispatcher" in result.emissions
    doc = json.loads(result.emissions["openapi"])
    assert "/reservestock" in doc["paths"]
    post = doc["paths"]["/reservestock"]["post"]
    assert post["operationId"] == "ReserveStock"
    props = post["requestBody"]["content"]["application/json"]["schema"]["properties"]
    assert set(props) >= {"requestId", "inventoryLevelId", "cartLineId", "quantity"}


def test_g2_openapi_path_matches_router():
    result = _compile()
    doc = json.loads(result.emissions["openapi"])
    ts = result.emissions["typescript"]
    for path in doc["paths"]:
        assert re.search(rf'\.post\("{re.escape(path)}"', ts), path


def test_g2_proof_gate_fail_closed_without_availability_ensure():
    src = FIXTURE.read_text(encoding="utf-8").replace(
        '      ensure (level.stockedQuantity - level.reservedQuantity) >= quantity else reject("INSUFFICIENT_AVAILABLE")\n',
        "",
    )
    result = compile_source(src, source_dir=FIXTURE.parent, run_surfaces=False)
    assert result.halted
    assert not result.emissions
    assert any(d.get("code") == "LXV001" for d in result.diagnostics)
