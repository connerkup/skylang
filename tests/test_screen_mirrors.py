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


QTY_CURRENCY_SPEC = """system BillingConsole {
  entity Account {
    id: UUID
    balance_cents: Quantity
    fee: Currency(USD)
    invariant NonNegativeBalance: balance_cents >= 0
    invariant NonNegativeFee: fee >= 0.00
  }
  store Db: Relational<Account>

  contract Debit(accountId: UUID, amount_cents: Quantity, min_fee: Currency(USD)) {
    guarantee: Atomic
    onExecute {
      account = Db.get(Account, accountId) else reject("NOT_FOUND")
      ensure amount_cents > 0 else reject("BAD_AMOUNT")
      ensure account.balance_cents >= amount_cents else reject("INSUFFICIENT_BALANCE")
      ensure account.fee >= min_fee else reject("FEE_TOO_LOW")
      account.balance_cents -= amount_cents
      Db.save(account)
    }
  }

  stitch Actions {
    Submit(accountId: UUID, amount_cents: Quantity, min_fee: Currency(USD))
  }

  screen Console via Actions {
    state balance_cents: Quantity = 0 mirrors Account.balance_cents
    state budget: Optional<Quantity> = some(0)
    state fee: Currency(USD) = 0.00 mirrors Account.fee
    state fee_cap: Optional<Currency(USD)> = some(10.00)
    state busy: Bool = false
    state last_error: String = ""

    on Submit(accountId, amount_cents, min_fee) {
      ensure !busy else reject("BUSY")
      ensure amount_cents > 0 else reject("BAD_AMOUNT")
      ensure balance_cents >= amount_cents else reject("INSUFFICIENT_BALANCE")
      ensure fee >= min_fee else reject("FEE_TOO_LOW")
      busy = true
      send Debit(accountId: accountId, amount_cents: amount_cents, min_fee: min_fee)
    }
    on accept Debit(result) {
      busy = false
      last_error = ""
    }
    on reject Debit(code) {
      busy = false
      last_error = code
    }
  }
}
"""


def test_quantity_and_currency_mirrors_verify_and_emit_ts():
    result = compile_source(QTY_CURRENCY_SPEC, use_cache=False)
    assert not result.halted, result.diagnostics
    assert result.ui_ir["verification"]["status"] == "passed"
    assert {item["code"] for item in result.diagnostics} == {"LXU204"}
    assert {item["reject_code"] for item in result.ui_ir["verification"]["server_checked"]} == {"NOT_FOUND"}
    state = {field["name"]: field for field in result.ui_ir["screens"][0]["state"]}
    assert state["balance_cents"]["type"] == "Quantity"
    assert state["budget"]["type"] == "Optional<Quantity>"
    assert state["fee"]["type"] == "Currency"
    assert state["fee_cap"]["type"] == "Optional<Currency>"


@pytest.mark.parametrize(("removed_guard", "expected_msg"), [
    ('      ensure balance_cents >= amount_cents else reject("INSUFFICIENT_BALANCE")\n', "account.balance_cents >= amount_cents"),
    ('      ensure fee >= min_fee else reject("FEE_TOO_LOW")\n', "account.fee >= min_fee"),
])
def test_quantity_and_currency_unguarded_send_fails_lxu203(removed_guard, expected_msg):
    result = compile_source(QTY_CURRENCY_SPEC.replace(removed_guard, ""), use_cache=False)
    assert result.halted
    errors = [item for item in result.diagnostics if item["code"] == "LXU203"]
    assert errors and any(expected_msg in err["message"] for err in errors), result.diagnostics


def test_quantity_mirror_type_mismatch_fails_lxu106():
    bad = QTY_CURRENCY_SPEC.replace(
        "state balance_cents: Quantity = 0 mirrors Account.balance_cents",
        "state balance_cents: Int = 0 mirrors Account.balance_cents",
    )
    result = compile_source(bad, use_cache=False)
    assert result.halted
    assert any(d["code"] == "LXU106" and "must match the type" in d["message"] for d in result.diagnostics)

