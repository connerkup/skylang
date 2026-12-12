"""Proof-potent emit V2 — OpenAPI boundary aligned with TS router.

See docs/PROOF_POTENT_EMIT_V0.1.md · examples/proof_potent_v1/.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "proof_potent_v1" / "ProofPotentV1.lx"
DOC = ROOT / "docs" / "PROOF_POTENT_EMIT_V0.1.md"


def _compile():
    return compile_source(
        FIXTURE.read_text(encoding="utf-8"),
        source_dir=FIXTURE.parent,
        run_surfaces=False,
    )


def test_v2_doc_marks_api_boundary():
    text = DOC.read_text(encoding="utf-8")
    assert "V2" in text
    assert "OpenAPI" in text or "API boundary" in text


def test_v2_compile_emits_openapi_json():
    result = _compile()
    assert not result.halted, result.diagnostics
    assert "openapi" in result.emissions
    doc = json.loads(result.emissions["openapi"])
    assert doc["openapi"].startswith("3.")
    assert "/reserve" in doc["paths"]
    post = doc["paths"]["/reserve"]["post"]
    assert post["operationId"] == "Reserve"
    props = post["requestBody"]["content"]["application/json"]["schema"]["properties"]
    assert set(props) == {"requestId", "itemId", "qty"}
    assert props["requestId"]["format"] == "uuid"
    assert props["qty"]["type"] == "integer"
    assert "ExactlyOnce" in post["x-lx-guarantees"]
    assert post["x-lx-idempotency"] == "requestId"
    err_enum = post["responses"]["400"]["content"]["application/json"]["schema"][
        "properties"
    ]["error"]["enum"]
    assert "INSUFFICIENT_STOCK" in err_enum
    assert "ITEM_NOT_FOUND" in err_enum


def test_v2_openapi_path_matches_typescript_router():
    result = _compile()
    assert not result.halted, result.diagnostics
    doc = json.loads(result.emissions["openapi"])
    ts = result.emissions["typescript"]
    for path in doc["paths"]:
        # Express: router.post("/reserve", ...)
        assert re.search(rf'\.post\("{re.escape(path)}"', ts), path
    assert "reserveRouter" in ts


def test_v2_openapi_params_match_contract_and_router_body_destructure():
    result = _compile()
    doc = json.loads(result.emissions["openapi"])
    ts = result.emissions["typescript"]
    props = set(
        doc["paths"]["/reserve"]["post"]["requestBody"]["content"]["application/json"][
            "schema"
        ]["properties"]
    )
    # Router: const { requestId, itemId, qty } = req.body;
    m = re.search(r"const \{\s*([^}]+)\s*\} = req\.body", ts)
    assert m, ts
    destructured = {p.strip() for p in m.group(1).split(",")}
    assert props == destructured


def test_v2_still_emits_v1_sql_outbox_typescript():
    result = _compile()
    assert "sql" in result.emissions and "lx_outbox" in result.emissions["sql"]
    assert "dispatcher" in result.emissions
    assert "typescript" in result.emissions
