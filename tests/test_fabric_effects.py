"""Compile-time placement rules for effect fabric calls."""

import json

import pytest

from skylang.cli import main as cli_main
from skylang.loom.compile import compile_source
from skylang.loom.parser import parse_source


FABRIC = """
  fabric Payments (python) from "payments.py" {
    effect fn charge(amount: Int) -> Int
    fn quote(amount: Int) -> Int requires amount >= 0 ensures result >= 0
  }
"""


@pytest.fixture
def payments(tmp_path):
    (tmp_path / "payments.py").write_text(
        "def charge(amount: int) -> int:\n    return amount\n"
        "def quote(amount: int) -> int:\n    return amount\n",
        encoding="utf-8",
    )
    return tmp_path


def _system(declarations):
    return f"""system Shop {{
  entity Order {{ id: UUID total: Int invariant nonnegative: total >= 0 }}
  store Db: Relational<Order>
  {FABRIC}
  {declarations}
}}
"""


def _contract(body):
    return f"""contract Place(id: UUID, amount: Int) {{
  guarantee: Atomic
  onExecute {{
    {body}
  }}
}}"""


@pytest.mark.parametrize(
    "body",
    [
        "let paid = Payments.charge(amount)",
        "if amount > 0 { let paid = Payments.charge(amount) }",
        "if amount > 0 {} else { let paid = Payments.charge(amount) }",
        "for n in amounts { let paid = Payments.charge(n) }",
        "while amount > 0 { let paid = Payments.charge(amount) }",
        'ensure Payments.charge(amount) >= 0 else reject("FAILED")',
        "o = Order(id: id, total: Payments.charge(amount))",
    ],
)
def test_effect_call_in_contract_halts(payments, body):
    result = compile_source(_system(_contract(body)), source_dir=payments, run_surfaces=False)
    assert result.halted
    diag = next(d for d in result.diagnostics if d["code"] == "LXF003")
    assert diag["span"]["line"] > 0
    assert "; hint: effect fabric function Payments.charge cannot run inside contract Place (Atomic transaction)" in diag["message"]
    assert diag["message"].endswith("'s: call Payments.charge(...) -> r'")


@pytest.mark.parametrize(
    "declaration",
    [
        "query Read(amount: Int) -> Int { return Payments.charge(amount) }",
        "def Helper(amount: Int) -> Int { Payments.charge(amount) }",
        "entity Invoice { id: UUID invariant Check: Payments.charge(0) >= 0 }",
        "policy Check on Order: Payments.charge(0) >= 0",
        "relation Check on Order(id -> Order): Payments.charge(0) >= 0",
    ],
)
def test_effect_call_in_other_loom_declarations_halts(payments, declaration):
    result = compile_source(_system(declaration), source_dir=payments, run_surfaces=False)
    assert result.halted
    assert any(d["code"] == "LXF003" for d in result.diagnostics), result.diagnostics


def test_pure_fabric_call_preserves_rely_guarantee(payments):
    save = "o = Order(id: id, total: Payments.quote(amount))\n    Db.save(o)"
    guard = 'ensure amount >= 0 else reject("NEGATIVE")\n    '
    good = compile_source(
        _system(_contract(guard + save)), source_dir=payments, run_surfaces=False, use_cache=False,
    )
    assert not good.halted, good.diagnostics
    assert any(o.invariant == "nonnegative" and o.status == "unsat" for o in good.verify.obligations)

    bad = compile_source(
        _system(_contract(save)), source_dir=payments, run_surfaces=False, use_cache=False,
    )
    assert bad.halted
    assert any(d["code"] == "LXV001" for d in bad.diagnostics), bad.diagnostics


def test_effect_call_allowed_in_seam(payments):
    src = _system("seam Checkout(amount: Int) { onRun { let paid = Payments.charge(amount) } }")
    result = compile_source(src, source_dir=payments, run_surfaces=False, use_cache=False)
    assert not result.halted, result.diagnostics


def test_effect_modifier_rejected_in_forge_joint(tmp_path):
    src = """system Shop {
  forge Payments from "payments.z" { effect fn charge(amount: Int) -> Int }
}
"""
    result = compile_source(src, source_dir=tmp_path, run_surfaces=False)
    assert result.halted
    diag = next(d for d in result.diagnostics if d["code"] == "LXF001")
    assert diag["message"].startswith("effect functions are only allowed in fabric declarations; hint: ")


@pytest.mark.parametrize(
    "src",
    [
        f"system Shop {{ {FABRIC} }}",
        """system Shop:
  fabric Payments (python) from "payments.py":
    unbounded effect fn charge(amount: Int) -> Int
    fn quote(amount: Int) -> Int
""",
    ],
    ids=["brace", "pythonic"],
)
def test_effect_fabric_syntax(src):
    charge, quote = parse_source(src).first_system().fabric_decls[0].functions
    assert charge.is_effect
    assert charge.is_unbounded == ("unbounded effect" in src)
    assert not quote.is_effect


def test_effect_diagnostic_in_check_repair_payload(payments, capsys):
    src = """system Shop:
  fabric Payments (python) from "payments.py":
    effect fn charge(amount: Int) -> Int
  contract Place(amount: Int):
    guarantee: Atomic
    if amount > 0:
      let paid = 0
    elif amount < 0:
      let paid = Payments.charge(amount)
"""
    file = payments / "shop.lx"
    file.write_text(src, encoding="utf-8")
    assert cli_main(["check", str(file), "--json"]) == 2
    repair = json.loads(capsys.readouterr().out)["repair"]
    assert repair["schema"] == "skylang.repair.v1"
    item = next(i for i in repair["items"] if i["code"] == "LXF003")
    assert item["hint"] == (
        "effect fabric function Payments.charge cannot run inside contract Place (Atomic transaction); "
        "call it from a workflow step: 's: call Payments.charge(...) -> r'"
    )
