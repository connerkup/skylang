import json
from pathlib import Path

import pytest

from skylang.cli import main
from skylang.loom.compile import compile_source


FIXTURE = Path(__file__).parent / "fixtures" / "screens" / "payout_console.lx"


@pytest.fixture(scope="module")
def payout():
    return FIXTURE.read_text(encoding="utf-8")


def test_payout_console_verifies_and_reports_server_checks(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SKYLANG_CACHE_DIR", str(tmp_path / "cache"))
    assert main(["check", str(FIXTURE), "--json", "--out", str(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    ir = json.loads((tmp_path / "ui_ir.json").read_text(encoding="utf-8"))
    assert report["ui_ir"] == ir
    verification = ir["verification"]
    assert verification["status"] == "passed"
    assert {item["code"] for item in verification["diagnostics"]} == {"LXU204"}
    funds, = [item for item in verification["server_checked"] if item["reject_code"] == "INSUFFICIENT_FUNDS"]
    assert funds["contract"] == "PayPayout"
    assert funds["expression"] == "(row.amount <= row.available_funds)"
    assert "ensure row.amount <= row.available_funds" in FIXTURE.read_text().splitlines()[funds["span"]["line"] - 1]


def _mutant(source, old, new, code):
    assert old in source
    result = compile_source(source.replace(old, new, 1), use_cache=False)
    assert result.halted
    assert result.ui_ir["verification"]["status"] == "failed"
    return next(item for item in result.diagnostics if item["code"] == code)


def test_create_requires_single_flight_guard(payout):
    result = _mutant(payout, " && can_confirm && !creating", " && can_confirm", "LXU206")
    assert [step["event"] for step in result["trace"]][-2:] == ["Create", "Create"]


def test_unguarded_deep_link_violates_invariant(payout, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SKYLANG_CACHE_DIR", str(tmp_path / "cache"))
    source = tmp_path / "navigation.lx"
    source.write_text(payout.replace('      ensure t != Confirm || can_confirm else reject("NOT_READY")\n', ""),
                      encoding="utf-8")
    assert main(["check", str(source), "--json", "--out", str(tmp_path)]) == 2
    report = json.loads(capsys.readouterr().out)
    ir = json.loads((tmp_path / "ui_ir.json").read_text(encoding="utf-8"))
    assert ir["verification"]["status"] == "failed"
    result, = [item for item in report["diagnostics"] if item["code"] == "LXU201"]
    assert result["trace"] == [{"event": "navigate", "kind": "navigate", "args": {"t": "Confirm"}}]


def test_send_checks_amount_at_send_site(payout):
    result = _mutant(payout, "send CreatePayout(amount: amount", "send CreatePayout(amount: amount + 10000", "LXU203")
    assert result["trace"][-1]["event"] == "Create"
    assert "amount" in result["message"]


def test_reject_code_path_must_preserve_invariant(payout):
    result = _mutant(
        payout, "on reject CreatePayout(code) {\n      creating = false",
        'on reject CreatePayout(code) {\n      if code != "BAD_MODE" { creating = false }\n      step = List',
        "LXU205",
    )
    assert result["reject_code"] == "BAD_MODE"
    assert result["trace"][-1] == {
        "event": "reject CreatePayout", "kind": "reject", "args": {"code": "BAD_MODE"},
    }


def test_reject_handler_cannot_refuse_a_reachable_code(payout):
    result = _mutant(
        payout, "on reject PayPayout(code) {",
        'on reject PayPayout(code) { ensure code != "NOT_FOUND" else reject("UNHANDLED")',
        "LXU205",
    )
    assert result["reject_code"] == "NOT_FOUND"
    assert [step["event"] for step in result["trace"]] == ["Pay", "reject PayPayout"]


def test_ensure_rolls_back_and_unreachable_reject_code_is_excluded():
    result = compile_source("""
    system Test {
      contract Submit(value: Int) {
        onExecute {
          ensure value >= 0 else reject("NEGATIVE")
          if value < 0 { ensure false else reject("UNREACHABLE") }
        }
      }
      stitch Actions { SubmitIt() Abort() }
      screen Console via Actions {
        state busy: Bool = false
        state count: Int = 0
        invariant Nonnegative: count >= 0
        on SubmitIt() {
          ensure !busy else reject("BUSY")
          busy = true
          send Submit(value: count)
        }
        on Abort() {
          busy = false
          count = -1
          ensure false else reject("ABORTED")
        }
        on accept Submit() { busy = false }
        on reject Submit(code) {
          ensure code == "NEGATIVE" else reject("UNKNOWN")
          busy = false
        }
      }
    }
    """, use_cache=False)
    assert not result.halted
    assert result.ui_ir["verification"]["status"] == "passed"


def test_noninductive_invariant_without_bounded_witness_is_undecided():
    result = compile_source("""
    system Test {
      stitch Actions { Tick() }
      screen Console via Actions {
        state ticks: Int = 0
        invariant AtMostNine: ticks <= 9
        on Tick() { ticks = ticks + 1 }
      }
    }
    """, use_cache=False)
    assert not result.halted
    assert result.ui_ir["verification"]["status"] == "undecided"
    assert [item["code"] for item in result.diagnostics] == ["LXU202"]


def test_initial_state_must_satisfy_invariant():
    result = compile_source("""
    system Test {
      stitch Actions {}
      screen Console via Actions {
        state count: Int = -1
        invariant Nonnegative: count >= 0
      }
    }
    """, use_cache=False)
    diagnostic, = result.diagnostics
    assert result.halted
    assert diagnostic["code"] == "LXU201"
    assert diagnostic["trace"] == []
