import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skylang.loom.compile import compile_source
from skylang.loom.ir.contract_ir import canonical_json, contract_ir
from skylang.loom.parser import parse_file, parse_source
from skylang.loom.semantics import resolve_program
from skylang.repair import build_check_repair


FIXTURE = Path(__file__).parent / "fixtures" / "screens" / "payout_console.lx"
ROOT = Path(__file__).resolve().parents[1]


def test_payout_console_parses():
    system = parse_file(FIXTURE).first_system()
    screen, = system.screens
    assert screen.name == "PayoutConsole"
    assert screen.stitch == system.stitches[0].name
    assert len(screen.handlers) == 13
    assert screen.routes[0].field == "step"


@pytest.mark.parametrize(
    "old,new,code",
    [
        ("via PayoutConsoleUI", "via CreatePayout", "LXU101"),
        ("on Cancel()", "on Cancel(x)", "LXU101"),
        ("on Cancel()", "on OpenNew()", "LXU101"),
        ("on Cancel() {\n      ensure !creating else reject(\"BUSY\")\n      step = List\n    }", "", "LXU101"),
        ("on Cancel()", "on Unknown()", "LXU102"),
        ("on reject PayPayout(code)", "on reject CreatePayout(code)", "LXU103"),
        ("on reject PayPayout(code) {\n      paying = false\n      error = code\n    }", "", "LXU103"),
        ("on accept PayPayout() {\n      paying = false\n    }", "", "LXU103"),
        ("state paying: Bool = false", "state paying: Bool = Db.test()", "LXU104"),
        ("on Pay(payout) {", "on Pay(payout) { if Db.test() {}", "LXU104"),
        ("state step: Enum(List, Vendor, Amount, Confirm) = List", "state step: UUID = UUID.generate()", "LXU105"),
        ("state amount: Int = 0", 'state amount: Optional<String> = none', "LXU105"),
        ("step = t", "can_confirm = true", "LXU105"),
        ("step = t", "step = 1", "LXU105"),
        ('List => "#/payouts"', 'Vendor => "#/payouts"', "LXU105"),
        ('List => "#/payouts"', 'Unknown => "#/payouts"', "LXU105"),
        ("route step {", "route step { List => \"\" } route step {", "LXU105"),
        ("    route step {\n", "    route tenant {\n", "LXU105"),
        ("send CreatePayout", "send Unknown", "LXU105"),
        ("send CreatePayout(amount: amount", "send CreatePayout(amount: true", "LXU105"),
        ("send CreatePayout(amount: amount", "send CreatePayout(amount: amount, amount: amount", "LXU105"),
        ("error = code", "error = code + code", "LXU105"),
        ("error = code", "error = if code < tenant then code else tenant", "LXU105"),
        ("vendor_set && amount >= 1 && amount <= 10000", "can_confirm", "LXU105"),
    ],
)
def test_screen_resolution_errors(old, new, code):
    source = FIXTURE.read_text(encoding="utf-8")
    assert old in source
    result = compile_source(source.replace(old, new, 1))
    assert result.halted
    diagnostic, = result.diagnostics
    assert diagnostic["code"] == code
    assert diagnostic["stage"] == "resolve"
    assert diagnostic["span"]["line"] > 0
    repair = build_check_repair(result, target=FIXTURE)
    assert repair["schema"] == "skylang.repair.v1"
    assert repair["items"][0]["code"] == code
    assert repair["items"][0]["hint"]


def test_screen_keywords_and_optional_state():
    resolve_program(parse_source("""
    system Keywords {
      contract navigate(state: Int, route: Bool, derive: Int, send: Int) { onExecute {} }
      stitch Actions { Go(state: Int) }
      screen Console via Actions {
        state send: Optional<Enum(Open, Closed)> = some(Open)
        state state: Int = 0
        state route: Enum(Open, Closed) = Closed
        derive derive: Int = state + 1
        state navigate: Bool = false
        route route { Open => "/" Closed => "/closed" }
        on Go(value) {
          state = value
          send = none
          send navigate(state: state, route: navigate, derive: derive, send: 0)
        }
        on navigate(next) { route = next }
        on accept navigate() {}
        on reject navigate(navigate) { ensure navigate == "BAD" else reject("UNKNOWN") }
      }
    }
    """))


def test_screen_sends_query_and_consumes_accept_value():
    resolve_program(parse_source("""
    system Queries {
      query ReadValue(value: Int) -> Int { return value }
      stitch Actions { Go() }
      screen Console via Actions {
        state result: Int = 0
        on Go() { send ReadValue(value: result) }
        on accept ReadValue(value) { result = value }
        on reject ReadValue(code) {}
      }
    }
    """))


def test_screen_navigate_requires_route():
    result = compile_source("""
    system Navigation {
      stitch Events {}
      screen Console via Events { on navigate(target) {} }
    }
    """)
    assert result.halted
    assert result.diagnostics[0]["code"] == "LXU105"
    assert "on navigate requires a route" in result.diagnostics[0]["message"]


def test_screen_rejects_fabric_calls(tmp_path):
    (tmp_path / "helpers.py").write_text("def enabled() -> bool:\n    return True\n", encoding="utf-8")
    source = """
    system FabricScreen {
      fabric Helpers (python) from "helpers.py" { fn enabled() -> Bool }
      stitch Actions { Go() }
      screen Console via Actions {
        state enabled: Bool = false
        on Go() { enabled = Helpers.enabled() }
      }
    }
    """
    result = compile_source(source, source_dir=tmp_path)
    assert result.halted
    assert result.diagnostics[0]["code"] == "LXU104"


def test_screen_build_matches_golden_and_preserves_contract_artifacts(tmp_path):
    source = FIXTURE.read_text(encoding="utf-8")
    head, screen = source.split("  screen PayoutConsole", 1)
    screen = "  screen PayoutConsole" + screen.rsplit("}", 1)[0]
    baseline = tmp_path / "baseline.lx"
    baseline.write_text(head + "}\n", encoding="utf-8")
    # Move the screen ahead of the contracts to exercise shifted source spans.
    featured = tmp_path / "featured.lx"
    featured.write_text(head.replace("  entity Payout", screen + "\n  entity Payout", 1) + "}\n", encoding="utf-8")
    original = tmp_path / "original.lx"
    original.write_text(source, encoding="utf-8")

    before = canonical_json(contract_ir(parse_file(baseline))).encode("utf-8")
    after = canonical_json(contract_ir(parse_file(featured))).encode("utf-8")
    assert before == after

    baseline_out = tmp_path / "baseline"
    golden_out = tmp_path / "original"
    out = tmp_path / "screen"
    for path, destination in [(baseline, baseline_out), (original, golden_out), (featured, out)]:
        result = subprocess.run(
            [sys.executable, "-m", "skylang", "build", str(path), "--out", str(destination)],
            env={**os.environ, "SKYLANG_CACHE_DIR": str(tmp_path / f"{path.stem}_cache")},
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        assert result.returncode == 0, result.stderr + result.stdout
    assert not (baseline_out / "ui_ir.json").exists()
    actual = (golden_out / "ui_ir.json").read_bytes()
    assert actual == FIXTURE.with_name("ui_ir.json").read_bytes().replace(b"\r\n", b"\n")
    assert "ui_ir.json" in json.loads((out / "build_manifest.json").read_bytes())["files"]
    assert (out / "proof_cert.json").read_bytes() == (baseline_out / "proof_cert.json").read_bytes()


def test_native_check_fails_closed_on_screen(tmp_path):
    build = subprocess.run(
        ["cargo", "build", "--offline", "--manifest-path", str(ROOT / "rust" / "Cargo.toml"),
         "-p", "skylang-core", "--bin", "skylang-native", "--message-format=json"],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert build.returncode == 0, build.stderr
    messages = map(json.loads, build.stdout.splitlines())
    native = next(msg["executable"] for msg in messages if msg.get("executable"))
    multiline = tmp_path / "multiline.lx"
    multiline.write_text(
        FIXTURE.read_text(encoding="utf-8").replace(
            "screen PayoutConsole via PayoutConsoleUI {", "screen PayoutConsole\n    via PayoutConsoleUI\n  {",
        ).replace(
            "state amount: Int = 0",
            "scope tenant\n    scoped state amount: Int = 0 mirrors Payout.amount\n    collection rows: Payout",
        ),
        encoding="utf-8",
    )
    for fixture in (FIXTURE, multiline):
        checked = subprocess.run(
            [native, "check", str(fixture), "--json"], capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        assert checked.returncode != 0
        diagnostics = json.loads(checked.stdout)["diagnostics"]
        assert any(diag["code"] == "LXE303" and "screen `PayoutConsole`" in diag["message"] for diag in diagnostics)
