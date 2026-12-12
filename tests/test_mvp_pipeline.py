from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from skylang.loom.compile import compile_path
from skylang.loom.dof.linter import analyze_program
from skylang.loom.parser import parse_file


REF = ROOT / "examples" / "ecommerce" / "ECommerceStore.lx"


def test_parse_reference_program():
    program = parse_file(REF)
    system = program.first_system()
    assert system.name == "ECommerceStore"
    assert {e.name for e in system.entities} == {"Product", "Order"}
    assert system.stores[0].name == "StoreDb"
    assert system.streams[0].name == "OrderFulfillmentQueue"
    assert system.contracts[0].name == "Checkout"
    assert system.views[0].binds == "Checkout"
    assert system.views[0].layout == "ResponsiveCard"


def test_reference_program_is_deterministically_locked():
    program = parse_file(REF)
    report = analyze_program(program)
    assert report.H == 0
    assert report.band == "deterministic_lock"


def test_compile_emits_sql_ts_terraform():
    result = compile_path(REF)
    assert not result.halted
    assert "CREATE TABLE products" in result.emissions["sql"]
    assert "CHECK (stock >= 0)" in result.emissions["sql"]
    assert "checkoutRouter" in result.emissions["typescript"]
    assert "aws_sqs_queue" in result.emissions["terraform"]
    assert any(n.kind == "contract" for n in result.graph.nodes)


def test_missing_layout_is_structural_hint_not_emission_halt():
    source = REF.read_text(encoding="utf-8").replace(
        "layout: ResponsiveCard", ""
    )
    from skylang.loom.compile import compile_source

    result = compile_source(source, source_dir=REF.parent, run_surfaces=False)
    assert result.dof.H >= 1
    assert any(f.kind == "unassigned_layout" for f in result.dof.findings)
    # Structural freedom is not an adjudication failure; backend still emits.
    assert not result.halted
    assert result.emissions
    assert "structural_hints" in result.as_dict()
