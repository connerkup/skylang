import json
from pathlib import Path

import pytest

from skylang.cli import main
from skylang.loom.compile import compile_source
from skylang.loom.ir.contract_ir import canonical_json, contract_ir
from skylang.loom.parser import parse_source
from skylang.repair import build_check_repair


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (Path(__file__).parent / "fixtures" / "screens" / "payout_console.lx").read_text(encoding="utf-8")
MIRRORED = SOURCE.replace(
    '    state error: String = ""',
    '    state error: String = ""\n'
    '    state payout_amount: Int = 1 mirrors Payout.amount\n'
    '    state funds: Int = 0 mirrors Payout.available_funds',
)
GUARDED = MIRRORED.replace("state funds: Int = 0", "state funds: Int = 1").replace(
    "      paying = true",
    '      ensure payout_amount <= funds else reject("INSUFFICIENT_FUNDS")\n      paying = true',
)


def test_mirrors_emit_ui_ir_and_preserve_contract_ir(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SKYLANG_CACHE_DIR", str(tmp_path / "cache"))
    source = tmp_path / "mirrors.lx"
    source.write_text(GUARDED, encoding="utf-8")
    assert main(["check", str(source), "--json", "--out", str(tmp_path)]) == 0
    capsys.readouterr()
    ir = json.loads((tmp_path / "ui_ir.json").read_text(encoding="utf-8"))
    assert ir["schema"] == "skylang.ui_ir.v0.1"
    state = {field["name"]: field for field in ir["screens"][0]["state"]}
    assert state["funds"]["mirrors"] == {"entity": "Payout", "field": "available_funds"}
    assert state["payout_amount"]["mirrors"] == {"entity": "Payout", "field": "amount"}
    assert "mirrors" not in state["amount"]
    assert canonical_json(contract_ir(parse_source(GUARDED))) == canonical_json(contract_ir(parse_source(SOURCE)))
    assert (ROOT / "grammar/loom.lark").read_bytes() == (ROOT / "src/skylang/loom/grammar/loom.lark").read_bytes()


@pytest.mark.parametrize(("declaration", "message"), [
    ("Int = 0 mirrors Unknown.available_funds", "unknown mirrored entity"),
    ("Int = 0 mirrors Payout.unknown", "unknown mirrored field"),
    ("Bool = false mirrors Payout.available_funds", "must match the type"),
])
def test_invalid_mirror_has_repair_hint(declaration, message):
    source = MIRRORED.replace("Int = 0 mirrors Payout.available_funds", declaration)
    result = compile_source(source, use_cache=False)
    assert result.halted
    diagnostic, = result.diagnostics
    assert diagnostic["code"] == "LXU106"
    assert diagnostic["stage"] == "resolve"
    assert message in diagnostic["message"]
    repair, = build_check_repair(result)["items"]
    assert "`mirrors Entity.field`" in repair["hint"]


@pytest.mark.parametrize("source", [
    MIRRORED,
    GUARDED.replace("      paying = true", "      funds = payout_amount - 1\n      paying = true"),
])
def test_fully_mirrored_precondition_must_hold_at_send(source):
    result = compile_source(source, use_cache=False)
    assert result.halted
    error, = [item for item in result.diagnostics if item["code"] == "LXU203"]
    assert error["severity"] == "error"
    assert "row.amount <= row.available_funds" in error["message"]
    assert error["trace"][-1]["event"] == "Pay"


def test_guarded_precondition_passes_and_unmirrored_checks_still_warn():
    result = compile_source(GUARDED, use_cache=False)
    assert not result.halted
    verification = result.ui_ir["verification"]
    assert verification["status"] == "passed"
    assert {item["code"] for item in result.diagnostics} == {"LXU204"}
    assert {item["reject_code"] for item in verification["server_checked"]} == {"NOT_FOUND", "ALREADY_PAID"}

    result = compile_source(MIRRORED.replace(" mirrors Payout.amount", ""), use_cache=False)
    assert not result.halted
    verification = result.ui_ir["verification"]
    funds, = [item for item in verification["server_checked"] if item["reject_code"] == "INSUFFICIENT_FUNDS"]
    assert funds["code"] == "LXU204"
    assert funds["severity"] == "warning"
