"""Proof-potent emit V1 — SQL + outbox + TypeScript (no view).

See docs/PROOF_POTENT_EMIT_V0.1.md · examples/proof_potent_v1/.
"""

from __future__ import annotations

from pathlib import Path

from skylang.loom.compile import compile_source

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "proof_potent_v1" / "ProofPotentV1.lx"
DOC = ROOT / "docs" / "PROOF_POTENT_EMIT_V0.1.md"


def _source() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def test_v1_doc_locks_ts_and_api_in_v2():
    text = DOC.read_text(encoding="utf-8")
    assert "TypeScript" in text
    assert "API boundary" in text and "V2" in text
    assert "Quarantined" in text or "quarantined" in text
    assert "**V1**" in text or "V1" in text


def test_v1_fixture_has_no_view_declares_typescript_fabric():
    src = _source()
    assert "\n  view " not in src and not src.strip().startswith("view ")
    assert "\n  surface " not in src
    assert "fabrics TypeScript" in src
    assert "guarantee: Atomic, ExactlyOnce" in src
    assert "idempotency: requestId" in src


def test_v1_compiles_sql_outbox_typescript_join():
    result = compile_source(_source(), source_dir=FIXTURE.parent, run_surfaces=False)
    assert not result.halted, result.diagnostics
    assert result.verify.passed
    assert result.guarantees.passed

    assert "sql" in result.emissions
    assert "typescript" in result.emissions
    assert "dispatcher" in result.emissions

    sql = result.emissions["sql"]
    assert "CREATE TABLE" in sql
    assert "non_negative_stock" in sql
    assert "CHECK" in sql
    assert "lx_outbox" in sql
    assert "lx_contract_executions" in sql

    ts = result.emissions["typescript"]
    assert "requestId" in ts
    assert "Reserve" in ts or "reserve" in ts

    disp = result.emissions["dispatcher"]
    assert "lx_outbox" in disp


def test_v1_claim_categories_separate_proof_from_execution():
    result = compile_source(_source(), source_dir=FIXTURE.parent, run_surfaces=False)
    assert not result.halted, result.diagnostics
    categories = result.guarantees.as_dict()["claim_categories"]
    assert categories["proof"]["enforcement"] == "proof"
    execution = categories["execution"]
    assert execution["Atomic"]["enforcement"] == "execution"
    assert execution["ExactlyOnce"]["enforcement"] == "execution"
    assert "not by Z3" in execution["Atomic"]["meaning"]
    assert "idempotency" in execution["ExactlyOnce"]["meaning"].lower()


def test_v1_invariant_proof_gate_fail_closed():
    """Removing stock guard makes decrement violate NonNegativeStock — Z3 fail-closed."""
    src = _source().replace(
        '      ensure item.stock >= qty else reject("INSUFFICIENT_STOCK")\n',
        "",
    )
    result = compile_source(src, source_dir=FIXTURE.parent, run_surfaces=False)
    assert result.halted
    assert not result.emissions
    assert result.verify.passed is False
    assert any(d.get("code") == "LXV001" for d in result.diagnostics)


def test_v1_exactly_once_without_idempotency_fail_closed():
    src = _source().replace("    idempotency: requestId\n", "")
    result = compile_source(src, source_dir=FIXTURE.parent, run_surfaces=False)
    assert result.halted
    message = " ".join(d.get("message") or "" for d in result.diagnostics).lower()
    assert "idempotency" in message or any(
        d.get("code", "").startswith("LX") for d in result.diagnostics
    )


def test_v1_readme_honesty_bounds():
    readme = (FIXTURE.parent / "README.md").read_text(encoding="utf-8")
    assert "not** Z3" in readme or "not Z3" in readme
    assert "V2" in readme
    assert "TCB" in readme or "W" in readme
    assert "view" in readme.lower()
